"""Behavioral scanner service.

Scans decompiled function data against the behavioral signature catalog to
identify malware-associated behaviors (anti-debugging, anti-sandbox/anti-VM,
process injection, credential harvesting, network C2, persistence, and
obfuscation/anti-analysis). Extracts usage context from decompiled tokens to
show how each detected behavior manifests in the code.

Pattern semantics per detection method:
    - ``api_call``: matches a real call (``name(``) plus a function-pointer
      fallback (``= name`` / ``&name`` outside string literals), mirroring the
      dangerous function scanner's matching approach.
    - ``string_pattern``: case-insensitive regex matched only against string
      literals (quoted segments) in the decompiled code.
    - ``code_heuristic``: compound regex over the normalized function body
      (e.g., two APIs co-occurring in one function).
    - ``import_check``: reserved; no v1 entries use it.
"""

import re
from dataclasses import dataclass, field
from typing import Any, Final

from loguru import logger

from app.services.behavioral_signatures_catalog import (
    BehavioralSignatureEntry,
    DetectionMethod,
    Severity,
    get_all_entries,
    get_severity_order,
)
from app.services.decompiled_code import (
    MAX_EVIDENCE_LENGTH,
    MAX_EVIDENCE_STATEMENTS,
    _dedupe_cap,
    _extract_string_literals,
    _extract_tokens,
    _is_outside_string_literal,
    _normalize_code_text,
    _split_statements,
    _truncate_statement,
)
from app.services.scan_catalog_base import severity_counts
from app.utils.common import format_full_function_code


@dataclass
class BehavioralScanResult:
    """A single result from a behavioral scan.

    Attributes:
        signature_id: Stable id of the matched signature (e.g., "BEHAV-001").
        behavior_name: Human-readable behavior name.
        category: Behavior category.
        severity: Risk level.
        detection_method: How the signature was detected.
        containing_function: Name of the function exhibiting the behavior.
        entrypoint: Memory address/offset of the containing function.
        mitre_technique: Optional MITRE ATT&CK technique id.
        description: What the behavior means and why it matters.
        matched_evidence: Decompiled statements that triggered the signature
            (capped at 10 statements, 300 chars each).
        containing_function_code: Full decompiled code of the containing function.

    """

    signature_id: str
    behavior_name: str
    category: str
    severity: Severity
    detection_method: DetectionMethod
    containing_function: str
    entrypoint: str
    mitre_technique: str
    description: str
    matched_evidence: list[str] = field(default_factory=lambda: list[str]())
    containing_function_code: str = ""


@dataclass
class BehavioralScanReport:
    """Aggregated report from scanning a set of functions.

    Attributes:
        model_name: Name of the model/binary scanned.
        total_functions_scanned: Total number of functions analyzed.
        total_found: Total behavioral matches.
        critical_count: Number of Critical severity matches.
        high_count: Number of High severity matches.
        medium_count: Number of Medium severity matches.
        low_count: Number of Low severity matches.
        results: Individual scan results sorted by severity.

    """

    model_name: str
    total_functions_scanned: int
    total_found: int
    critical_count: int
    high_count: int
    medium_count: int
    low_count: int
    results: list[BehavioralScanResult] = field(default_factory=lambda: list[BehavioralScanResult]())


@dataclass(frozen=True)
class _CompiledSignature:
    """A catalog entry with its patterns precompiled once at module import.

    Attributes:
        entry: The catalog entry this was compiled from.
        api_call_patterns: Compiled call patterns (``\\bname\\s*\\(``).
        api_ptr_patterns: Compiled function-pointer fallback patterns.
        string_patterns: Compiled case-insensitive string-literal regexes.
        heuristic_patterns: Compiled compound body regexes.

    """

    entry: BehavioralSignatureEntry
    api_call_patterns: tuple[re.Pattern[str], ...] = ()
    api_ptr_patterns: tuple[re.Pattern[str], ...] = ()
    string_patterns: tuple[re.Pattern[str], ...] = ()
    heuristic_patterns: tuple[re.Pattern[str], ...] = ()


def _compile_signature(entry: BehavioralSignatureEntry) -> _CompiledSignature:
    """Precompile the patterns of a single catalog entry.

    Args:
        entry: The catalog entry to compile.

    Returns:
        A _CompiledSignature with the patterns compiled per detection method.

    """
    if entry.detection_method == "api_call":
        call_patterns = tuple(
            re.compile(r"\b" + re.escape(pattern) + r"\s*\(", re.IGNORECASE) for pattern in entry.patterns
        )
        ptr_patterns = tuple(
            re.compile(r"(?:=\s*|&\s*)" + re.escape(pattern) + r"(?![a-zA-Z0-9_])", re.IGNORECASE)
            for pattern in entry.patterns
        )
        return _CompiledSignature(entry=entry, api_call_patterns=call_patterns, api_ptr_patterns=ptr_patterns)
    if entry.detection_method == "string_pattern":
        string_patterns = tuple(re.compile(pattern, re.IGNORECASE) for pattern in entry.patterns)
        return _CompiledSignature(entry=entry, string_patterns=string_patterns)
    if entry.detection_method == "code_heuristic":
        heuristic_patterns = tuple(re.compile(pattern, re.IGNORECASE) for pattern in entry.patterns)
        return _CompiledSignature(entry=entry, heuristic_patterns=heuristic_patterns)
    # import_check is reserved for a future version; no v1 entries use it.
    return _CompiledSignature(entry=entry)


# All signatures compiled once at module import.
_COMPILED_SIGNATURES: Final[tuple[_CompiledSignature, ...]] = tuple(
    _compile_signature(entry) for entry in get_all_entries()
)


def _match_api_call(compiled: _CompiledSignature, code_text: str) -> bool:
    """Match an api_call signature against a normalized function body.

    Primary: a real call (name followed by '('). Fallback: a function-pointer
    reference (``= name`` / ``&name``) that is not inside a quoted string.

    Args:
        compiled: The compiled signature.
        code_text: Whitespace-normalized decompiled code.

    Returns:
        True when any of the signature's API patterns is found.

    """
    for call_pattern in compiled.api_call_patterns:
        if call_pattern.search(code_text):
            return True

    for ptr_pattern in compiled.api_ptr_patterns:
        for m in ptr_pattern.finditer(code_text):
            # Only consider this a match if it looks like an assignment or
            # address-of and NOT inside a quoted string.
            if _is_outside_string_literal(code_text, m.start()):
                return True

    return False


def _match_string_pattern(compiled: _CompiledSignature, literals: list[str]) -> bool:
    """Match a string_pattern signature against string literals only.

    Args:
        compiled: The compiled signature.
        literals: Contents of the string literals in the function body.

    Returns:
        True when any pattern matches any string literal (case-insensitive).

    """
    for pattern in compiled.string_patterns:
        for literal in literals:
            if pattern.search(literal):
                return True
    return False


def _match_code_heuristic(compiled: _CompiledSignature, code_text: str) -> bool:
    """Match a code_heuristic signature over the normalized function body.

    Args:
        compiled: The compiled signature.
        code_text: Whitespace-normalized decompiled code.

    Returns:
        True when any compound pattern matches the body.

    """
    return any(pattern.search(code_text) for pattern in compiled.heuristic_patterns)


def _match_api_call_with_self_skip(
    compiled: _CompiledSignature, code_text: str, literals: list[str], func_name: str
) -> bool:
    """Match an api_call signature, skipping when the function IS the API.

    Mirrors the dangerous-function scanner's self-name skip: a function whose
    name equals one of the signature's patterns is not flagged for itself.
    """
    if any(func_name.lower() == pattern.lower() for pattern in compiled.entry.patterns):
        return False
    return _match_api_call(compiled, code_text)


def _match_string_pattern_ctx(
    compiled: _CompiledSignature, code_text: str, literals: list[str], func_name: str
) -> bool:
    """Match a string_pattern signature against string literals only."""
    return _match_string_pattern(compiled, literals)


def _match_code_heuristic_ctx(
    compiled: _CompiledSignature, code_text: str, literals: list[str], func_name: str
) -> bool:
    """Match a code_heuristic signature over the normalized function body."""
    return _match_code_heuristic(compiled, code_text)


def _match_import_check(
    compiled: _CompiledSignature, code_text: str, literals: list[str], func_name: str
) -> bool:
    """import_check is reserved; never matches in v1."""
    return False


# Detection-method -> matcher. Replaces the per-entry if/elif chain so adding a
# method only requires a new matcher and one table entry.
_DETECTION_MATCHERS: Final[dict[DetectionMethod, Any]] = {
    "api_call": _match_api_call_with_self_skip,
    "string_pattern": _match_string_pattern_ctx,
    "code_heuristic": _match_code_heuristic_ctx,
    "import_check": _match_import_check,
}


def _evidence_for_api_call(statements: list[str], compiled: _CompiledSignature) -> list[str]:
    """Extract evidence statements for an api_call match.

    Prefers statements containing a real call; when only the function-pointer
    fallback matched, uses statements containing an out-of-string pointer
    reference.

    Args:
        statements: Statement-level fragments of the function body.
        compiled: The compiled signature.

    Returns:
        Evidence statements, capped and deduplicated.

    """
    matching: list[str] = []
    for stmt in statements:
        if any(p.search(stmt) for p in compiled.api_call_patterns):
            matching.append(_truncate_statement(stmt))

    if not matching:
        for stmt in statements:
            for p in compiled.api_ptr_patterns:
                m = p.search(stmt)
                if m is None:
                    continue
                if _is_outside_string_literal(stmt, m.start()):
                    matching.append(_truncate_statement(stmt))
                    break

    return _dedupe_cap(matching)


def _evidence_for_string_pattern(
    statements: list[str],
    literals: list[str],
    compiled: _CompiledSignature,
) -> list[str]:
    """Extract evidence statements for a string_pattern match.

    Args:
        statements: Statement-level fragments of the function body.
        literals: Contents of the string literals in the function body.
        compiled: The compiled signature.

    Returns:
        Statements containing a matching string literal, capped and deduplicated.

    """
    matched_literals: set[str] = set()
    for literal in literals:
        for pattern in compiled.string_patterns:
            if pattern.search(literal):
                matched_literals.add(literal.lower())

    matching: list[str] = []
    for stmt in statements:
        for lit in _extract_string_literals(stmt):
            if lit.lower() in matched_literals:
                matching.append(_truncate_statement(stmt))
                break

    return _dedupe_cap(matching)


def _evidence_for_code_heuristic(statements: list[str]) -> list[str]:
    """Extract evidence statements for a code_heuristic match.

    The compound pattern spans the whole body, so the function's own
    statements are the evidence.

    Args:
        statements: Statement-level fragments of the function body.

    Returns:
        The (truncated) statements, capped and deduplicated.

    """
    return _dedupe_cap([_truncate_statement(stmt) for stmt in statements])


def _extract_evidence(
    detection_method: DetectionMethod,
    statements: list[str],
    literals: list[str],
    compiled: _CompiledSignature,
) -> list[str]:
    """Dispatch evidence extraction to the per-method matcher.

    Args:
        detection_method: The signature's detection method.
        statements: Statement-level fragments of the function body.
        literals: Contents of the string literals in the function body.
        compiled: The compiled signature.

    Returns:
        Evidence statements (capped at 10 statements, 300 chars each).

    """
    if detection_method == "api_call":
        return _evidence_for_api_call(statements, compiled)
    if detection_method == "string_pattern":
        return _evidence_for_string_pattern(statements, literals, compiled)
    if detection_method == "code_heuristic":
        return _evidence_for_code_heuristic(statements)
    # import_check is reserved; no v1 entries use it.
    return []


def _scan_function_bodies(functions: list[dict[str, Any]]) -> list[BehavioralScanResult]:
    """Scan function bodies for malware-associated behaviors.

    Each function's decompiled token list is normalized once, and every
    signature in the catalog is matched against it using the signature's
    detection method.

    Args:
        functions: List of function dictionaries.

    Returns:
        BehavioralScanResults for all behavior matches found in bodies.

    """
    results: list[BehavioralScanResult] = []
    total_funcs = len(functions)
    funcs_with_tokens = 0
    funcs_with_match = 0

    for func_info in functions:
        func_name = func_info.get("functionName", "")
        tokens = _extract_tokens(func_info)
        if not tokens:
            continue
        funcs_with_tokens += 1

        # Normalize the function's code text once and run all signatures
        # against it.
        code_text = _normalize_code_text(tokens)
        if not code_text:
            continue
        statements = _split_statements(code_text)
        literals = _extract_string_literals(code_text)

        for compiled in _COMPILED_SIGNATURES:
            entry = compiled.entry
            found = _DETECTION_MATCHERS[entry.detection_method](compiled, code_text, literals, func_name)

            if found:
                funcs_with_match += 1
                results.append(
                    BehavioralScanResult(
                        signature_id=entry.signature_id,
                        behavior_name=entry.name,
                        category=entry.category,
                        severity=entry.severity,
                        detection_method=entry.detection_method,
                        containing_function=func_name,
                        entrypoint=func_info.get("lowAddress", "0x0"),
                        mitre_technique=entry.mitre_technique,
                        description=entry.description,
                        matched_evidence=_extract_evidence(
                            entry.detection_method, statements, literals, compiled
                        ),
                        containing_function_code=format_full_function_code(tokens),
                    )
                )
                logger.debug(
                    "Behavioral scan: found '{}' ({}) in function '{}' (entrypoint {})",
                    entry.name,
                    entry.signature_id,
                    func_name,
                    func_info.get("lowAddress", "0x0"),
                )

    logger.info(
        "Behavioral scan: found {} behavior matches in {} functions ({} had tokens, {} had matches)",
        len(results),
        total_funcs,
        funcs_with_tokens,
        funcs_with_match,
    )

    return results


def scan_functions(functions: list[dict[str, Any]]) -> list[BehavioralScanResult]:
    """Scan a list of decompiled functions for malware-associated behaviors.

    Scans each function's decompiled token list against the behavioral
    signature catalog.

    Args:
        functions: List of function dictionaries from Ghidra decompilation.
            Each dict should have keys: 'functionName', 'lowAddress', 'tokenList'.

    Returns:
        List of BehavioralScanResult sorted by severity (Critical first).

    """
    results = _scan_function_bodies(functions)

    # Sort by severity
    results.sort(key=lambda r: get_severity_order(r.severity))

    logger.info(
        "Scan complete: {} behaviors found across {} functions scanned",
        len(results),
        len(functions),
    )

    return results


def generate_report(
    model_name: str,
    functions: list[dict[str, Any]],
    scan_results: list[BehavioralScanResult] | None = None,
) -> BehavioralScanReport:
    """Generate a behavioral scan report from the scan results.

    Args:
        model_name: Name of the model/binary scanned.
        functions: Original list of functions scanned.
        scan_results: Pre-computed scan results. If None, scan is performed.

    Returns:
        BehavioralScanReport with aggregated counts and results.

    """
    if scan_results is None:
        scan_results = scan_functions(functions)

    counts = severity_counts(r.severity for r in scan_results)

    return BehavioralScanReport(
        model_name=model_name,
        total_functions_scanned=len(functions),
        total_found=len(scan_results),
        critical_count=counts["Critical"],
        high_count=counts["High"],
        medium_count=counts["Medium"],
        low_count=counts["Low"],
        results=scan_results,
    )
