"""Tests for the behavioral scanner against decompiled-binary fixtures.

These tests exercise ``app.services.behavioral_scanner`` against decompiled
ground-truth fixtures that model malware-like C code in which the behavior
sink is buried three function calls deep::

    main -> fn1 -> fn2 -> fn3   (sink inside fn3)

Group A — fixture integrity (always run, no compiler needed):
    the C sources exist, the decompiled JSONs parse with the exact
    function-dict shape the scanner consumes, the JSON function names match
    the C definitions (drift guard), and the depth-3 call chain is present
    in the decompiled tokens with the expected sink marker (depth guard).

Group B — scanner level (always run, no compiler needed):
    ``scan_functions`` / ``generate_report`` detect each sink attributed to
    the innermost function, resolve the correct catalog entry (signature id
    / category / severity / detection method), apply the function-pointer
    fallback (``= CreateRemoteThread`` with no call syntax), the
    string-literal false-positive suppression, the api_call self-name skip,
    and the clean-control zero-finding guarantee.

Unlike the dangerous-function suite there is no Group C symbol-table
cross-check: the behavioral signatures target Windows APIs
(IsDebuggerPresent, WriteProcessMemory, ...) that are not Linux dynamic
imports, so a compiled ELF ``.dynsym`` table would not contain them.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from app.services.behavioral_scanner import (
    generate_report,
    scan_functions,
)
from app.services.behavioral_signatures_catalog import get_severity_order

# ---------------------------------------------------------------------------
# Fixture locations and expectations
# ---------------------------------------------------------------------------

FIXTURES = Path(__file__).parent / "fixtures" / "behavioral_binaries"
SOURCES = FIXTURES / "sources"
DECOMPILED = FIXTURES / "decompiled"

BINARY_NAMES = [
    "deep_debugger",
    "deep_inject",
    "deep_vmcheck",
    "deep_c2url",
    "deep_timing",
    "deep_beacon",
    "funcptr_remote",
    "string_fp_control",
    "clean_control",
]

# binary name -> (signature_id, containing_fn, category, severity, method)
# Values verified against app/services/behavioral_signatures_catalog.py.
# One fixture per catalog detection method: 3 api_call (incl. the
# function-pointer fallback), 2 string_pattern, 2 code_heuristic.
VULNERABLE: dict[str, tuple[str, str, str, str, str]] = {
    "deep_debugger": (
        "BEHAV-001",
        "is_debugged",
        "Anti-Debugging",
        "Critical",
        "api_call",
    ),
    "deep_inject": (
        "BEHAV-009",
        "write_payload",
        "Process Injection",
        "Critical",
        "api_call",
    ),
    "deep_vmcheck": (
        "BEHAV-005",
        "check_vendor",
        "Anti-Sandbox / Anti-VM",
        "Medium",
        "string_pattern",
    ),
    "deep_c2url": (
        "BEHAV-015",
        "get_endpoint",
        "Network C2",
        "High",
        "string_pattern",
    ),
    "deep_timing": (
        "BEHAV-007",
        "measure",
        "Anti-Sandbox / Anti-VM",
        "Medium",
        "code_heuristic",
    ),
    "deep_beacon": (
        "BEHAV-016",
        "beacon",
        "Network C2",
        "High",
        "code_heuristic",
    ),
    "funcptr_remote": (
        "BEHAV-010",
        "spawn_thread",
        "Process Injection",
        "Critical",
        "api_call",
    ),
}

# binary name -> (main, fn1, fn2, fn3) depth-3 call chain
CALL_CHAINS: dict[str, tuple[str, str, str, str]] = {
    "deep_debugger": ("main", "env_probe", "flag_check", "is_debugged"),
    "deep_inject": ("main", "inject_stage", "alloc_remote", "write_payload"),
    "deep_vmcheck": ("main", "env_probe", "vm_detect", "check_vendor"),
    "deep_c2url": ("main", "net_stage", "c2_resolve", "get_endpoint"),
    "deep_timing": ("main", "env_probe", "time_check", "measure"),
    "deep_beacon": ("main", "net_stage", "socket_open", "beacon"),
    "funcptr_remote": ("main", "inject_stage", "bind_remote", "spawn_thread"),
    "string_fp_control": ("main", "log_event", "format_notice", "display_banner"),
    "clean_control": ("main", "init_config", "load_settings", "apply_defaults"),
}

# binary name -> marker that must appear in the innermost function's tokens
# (the sink, in whatever syntax the detection method requires).
SINK_MARKERS: dict[str, str] = {
    "deep_debugger": "IsDebuggerPresent(",
    "deep_inject": "WriteProcessMemory(",
    "deep_vmcheck": "VMware",
    "deep_c2url": "https://",
    "deep_timing": "GetTickCount(",
    "deep_beacon": "connect(",
    "funcptr_remote": "= CreateRemoteThread",
}

# Multiline pattern matching C function definitions at the start of a line
# (optionally with a ``char *`` pointer return type, e.g. ``const char *f(void)``).
_C_FUNC_DEF_RE = re.compile(
    r"^\s*(?:int|void|char|size_t|long|const)\s+(?:(?:const\s+)?char\s*\*\s*)?(\w+)\s*\(",
    re.MULTILINE,
)


def load_functions(name: str) -> list[dict[str, Any]]:
    """Load the decompiled ground-truth function list for a fixture binary."""
    path = DECOMPILED / f"{name}.json"
    with path.open(encoding="utf-8") as fh:
        data = json.load(fh)
    assert isinstance(data, list)
    return data


def _joined_tokens(func: dict[str, Any]) -> str:
    """Mirror the scanner's normalization: join tokens, collapse whitespace."""
    return re.sub(r"\s+", " ", " ".join(str(t) for t in func["tokenList"])).strip()


# ---------------------------------------------------------------------------
# Group A: fixture integrity (always run)
# ---------------------------------------------------------------------------


class TestFixtureIntegrity:
    """Group A: fixture files exist, parse, and stay in sync with the C."""

    @pytest.mark.parametrize("name", BINARY_NAMES)
    def test_source_exists_and_nonempty(self, name: str) -> None:
        """Each fixture has a non-empty C source file."""
        path = SOURCES / f"{name}.c"
        assert path.is_file(), f"missing C source: {path}"
        assert path.stat().st_size > 0, f"empty C source: {path}"

    @pytest.mark.parametrize("name", BINARY_NAMES)
    def test_decompiled_json_shape(self, name: str) -> None:
        """Each fixture has a JSON list of scanner-shaped function dicts."""
        path = DECOMPILED / f"{name}.json"
        assert path.is_file(), f"missing decompiled fixture: {path}"
        with path.open(encoding="utf-8") as fh:
            data = json.load(fh)
        assert isinstance(data, list) and data, f"expected non-empty list: {path}"
        for func in data:
            assert isinstance(func, dict)
            assert set(func) == {"functionName", "lowAddress", "tokenList"}
            assert isinstance(func["functionName"], str) and func["functionName"]
            assert isinstance(func["lowAddress"], str) and func["lowAddress"]
            assert isinstance(func["tokenList"], list) and func["tokenList"]
            assert all(isinstance(t, str) for t in func["tokenList"])

    @pytest.mark.parametrize("name", BINARY_NAMES)
    def test_function_names_match_c_source(self, name: str) -> None:
        """Drift guard: JSON functionNames must equal the C function defs."""
        source = (SOURCES / f"{name}.c").read_text(encoding="utf-8")
        c_names = set(_C_FUNC_DEF_RE.findall(source))
        json_names = {func["functionName"] for func in load_functions(name)}
        assert c_names == json_names, (
            f"{name}: C definitions {sorted(c_names)} != JSON functionNames {sorted(json_names)}"
        )

    @pytest.mark.parametrize("name", sorted(VULNERABLE))
    def test_depth3_chain_in_decompiled_tokens(self, name: str) -> None:
        """Depth guard: the main -> fn1 -> fn2 -> fn3 chain is in the tokens."""
        main, fn1, fn2, fn3 = CALL_CHAINS[name]
        marker = SINK_MARKERS[name]
        by_name = {func["functionName"]: func for func in load_functions(name)}
        assert set(by_name) == {main, fn1, fn2, fn3}

        main_text = _joined_tokens(by_name[main])
        fn1_text = _joined_tokens(by_name[fn1])
        fn2_text = _joined_tokens(by_name[fn2])
        fn3_text = _joined_tokens(by_name[fn3])

        assert f"{fn1}(" in main_text, f"{name}: main must call {fn1}()"
        assert f"{fn2}(" in fn1_text, f"{name}: {fn1} must call {fn2}()"
        assert f"{fn3}(" in fn2_text, f"{name}: {fn2} must call {fn3}()"
        assert marker in fn3_text, f"{name}: {fn3} must contain the sink {marker!r}"
        if name == "funcptr_remote":
            # Pointer reference only; no "CreateRemoteThread(" call exists.
            assert "CreateRemoteThread(" not in fn3_text


# ---------------------------------------------------------------------------
# Group B: scanner level (always run, no compiler needed)
# ---------------------------------------------------------------------------


class TestScannerLevel:
    """Group B: scanner behavior against the decompiled fixtures."""

    @pytest.mark.parametrize("name", sorted(VULNERABLE))
    def test_vulnerable_sink_detected(self, name: str) -> None:
        """Each vulnerable binary yields exactly the expected finding."""
        signature_id, containing, category, severity, method = VULNERABLE[name]
        functions = load_functions(name)
        results = scan_functions(functions)
        assert len(results) == 1, (
            f"{name}: expected exactly 1 finding, got {len(results)}: "
            f"{[(r.signature_id, r.containing_function) for r in results]}"
        )
        result = results[0]
        assert result.signature_id == signature_id
        assert result.containing_function == containing
        assert result.category == category
        assert result.severity == severity
        assert result.detection_method == method
        # The finding must carry the sink's entrypoint from the fixture.
        by_name = {func["functionName"]: func for func in functions}
        assert result.entrypoint == by_name[containing]["lowAddress"]
        # Evidence and full-function code must be populated.
        assert result.matched_evidence, f"{name}: matched_evidence is empty"
        assert result.containing_function_code, f"{name}: containing_function_code is empty"

    def test_funcptr_remote_pointer_assignment(self) -> None:
        """CreateRemoteThread via '= CreateRemoteThread' (no call) is detected."""
        results = scan_functions(load_functions("funcptr_remote"))
        assert len(results) == 1
        assert results[0].signature_id == "BEHAV-010"
        assert results[0].containing_function == "spawn_thread"
        # Document that the fixture contains no "CreateRemoteThread(" call.
        joined = " ".join(" ".join(func["tokenList"]) for func in load_functions("funcptr_remote"))
        assert "CreateRemoteThread(" not in joined

    def test_string_fp_control_zero_findings(self) -> None:
        """An API name inside a string literal must not produce findings."""
        assert scan_functions(load_functions("string_fp_control")) == []

    def test_clean_control_zero_findings(self) -> None:
        """A binary using only safe functions must produce no findings."""
        assert scan_functions(load_functions("clean_control")) == []

    def test_self_named_function_skipped(self) -> None:
        """api_call entries are skipped when the function name matches the pattern.

        A function literally named ``system`` whose body calls ``system(...)``
        must NOT be flagged: the self-name skip (mirroring the dangerous-function
        scanner) suppresses the BEHAV-025 entry entirely for that function.
        """
        functions = [
            {
                "functionName": "system",
                "lowAddress": "0x402000",
                "tokenList": [
                    "int",
                    "system(char",
                    "const",
                    "*",
                    "cmd)",
                    "{",
                    "system(cmd);",
                    "return",
                    "0;",
                    "}",
                ],
            }
        ]
        results = scan_functions(functions)
        assert results == []
        # Guard: the body really does contain a system( call, so an empty
        # result proves the self-name skip fired (not the absence of a call).
        joined = " ".join(" ".join(f["tokenList"]) for f in functions)
        assert "system(cmd);" in joined

    def test_system_call_detected_when_not_self_named(self) -> None:
        """A differently-named function calling system() is flagged (BEHAV-025)."""
        functions = [
            {
                "functionName": "run_it",
                "lowAddress": "0x402000",
                "tokenList": ["void", "run_it()", "{", "system(cmd);", "}"],
            }
        ]
        results = scan_functions(functions)
        assert len(results) == 1
        assert results[0].signature_id == "BEHAV-025"
        assert results[0].containing_function == "run_it"
        assert results[0].severity == "High"

    @pytest.mark.parametrize("name", sorted(VULNERABLE))
    def test_depth3_sink_at_innermost_function(self, name: str) -> None:
        """Each depth-3 chain's sink is attributed to the innermost function."""
        signature_id, containing, *_ = VULNERABLE[name]
        main, fn1, fn2, fn3 = CALL_CHAINS[name]
        assert fn3 == containing
        results = scan_functions(load_functions(name))
        assert any(r.signature_id == signature_id and r.containing_function == fn3 for r in results), (
            f"{name}: sink {signature_id} not attributed to {fn3}"
        )
        # The sink must NOT be attributed to any outer frame.
        assert all(r.containing_function not in (main, fn1, fn2) for r in results), (
            f"{name}: finding attributed to an outer frame"
        )

    def test_report_aggregation_all_vulnerable(self) -> None:
        """generate_report() over all 7 vulnerable binaries aggregates right."""
        all_functions: list[dict[str, Any]] = []
        for name in sorted(VULNERABLE):
            all_functions.extend(load_functions(name))
        report = generate_report("behavioral-binaries-fixture", all_functions)
        assert report.total_functions_scanned == 28  # 7 fixtures x 4 functions
        assert report.total_found == 7
        assert report.critical_count == 3  # IsDebuggerPresent, WPM, CreateRemoteThread
        assert report.high_count == 2  # C2 url, beacon
        assert report.medium_count == 2  # VMware string, timing heuristic
        assert report.low_count == 0
        # Results are severity-sorted: Critical first.
        orders = [get_severity_order(r.severity) for r in report.results]
        assert orders == sorted(orders)
        assert report.results[0].severity == "Critical"
        assert Counter(r.signature_id for r in report.results) == Counter(
            {
                "BEHAV-001": 1,
                "BEHAV-009": 1,
                "BEHAV-010": 1,
                "BEHAV-005": 1,
                "BEHAV-015": 1,
                "BEHAV-007": 1,
                "BEHAV-016": 1,
            }
        )
