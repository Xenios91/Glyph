"""LLM analysis service for Glyph.

Sends dangerous function findings to a user-configured OpenAI-compatible
chat completions endpoint and reports the results back to the caller.
"""

import asyncio
import re
import time
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlsplit

# httpx2 (pydantic/httpx2) is the intentional HTTP client for this project, not a
# typo of httpx: it is the next-generation client maintained by the Pydantic org.
import httpx2 as httpx
from loguru import logger

from app.config.settings import LLMConfig
from app.utils.ssrf_guard import assert_public_url, resolve_and_pin

TEST_PROMPT = "Reply with the single word: ok."


class LLMNotConfiguredError(Exception):
    """Raised when the LLM endpoint is disabled or missing required values."""


class LLMEndpointBlockedError(Exception):
    """Raised when the LLM endpoint is rejected by the SSRF guard (non-public host)."""


@dataclass
class LLMTestResult:
    """Result of a connection test against the configured LLM endpoint."""

    ok: bool
    model: str = ""
    elapsed_ms: int = 0
    error: str = ""


SYSTEM_PROMPT = (
    "You are a senior binary-analysis security engineer reviewing decompiled code for "
    "risky function usage. For the finding provided, answer in concise Markdown: "
    "1) Exploitability: is this usage plausibly exploitable given the taint paths and "
    "controls visible in the code? Explain what you see. "
    "2) Risk assessment: state your confidence and whether you agree or disagree with "
    "the catalog severity, with justification. "
    "If the provided code is insufficient to judge, say so explicitly instead of guessing. "
    "Your final line must be exactly in the form: "
    "VERDICT: VULNERABLE|NOT_VULNERABLE|UNCERTAIN (confidence: <low|medium|high>)"
)


@dataclass
class FindingAnalysis:
    """Outcome of analyzing a single finding against the configured LLM endpoint."""

    status: Literal["success", "error"]
    analysis: str = ""
    error: str = ""
    model: str = ""
    elapsed_ms: int = 0
    is_vulnerability: bool | None = None
    confidence: str = ""
    verdict: str = ""


# Regex for the final verdict line the model is asked to emit.
_VERDICT_RE = re.compile(
    r"VERDICT:\s*(VULNERABLE|NOT_VULNERABLE|UNCERTAIN)\s*\(\s*confidence:\s*(low|medium|high)\s*\)",
    re.IGNORECASE,
)


def parse_verdict(analysis: str) -> tuple[bool | None, str, str]:
    """Extract the (is_vulnerability, confidence, verdict) triple from an analysis.

    The model is instructed to end its answer with a line of the form
    ``VERDICT: VULNERABLE|NOT_VULNERABLE|UNCERTAIN (confidence: <low|medium|high>)``.
    This helper locates that line (case-insensitively) and maps it to structured
    fields. When the line is absent or malformed, a neutral result is returned so
    callers can fall back to the raw analysis text.

    Args:
        analysis: The raw LLM analysis text.

    Returns:
        A tuple of (is_vulnerability, confidence, verdict) where ``is_vulnerability``
        is True for VULNERABLE, False for NOT_VULNERABLE, and None for UNCERTAIN or
        when no verdict line is present.

    """
    if not analysis:
        return (None, "", "")
    match = _VERDICT_RE.search(analysis)
    if not match:
        return (None, "", "")
    verdict = match.group(1).upper()
    confidence = match.group(2).lower()
    if verdict == "VULNERABLE":
        return (True, confidence, verdict)
    if verdict == "NOT_VULNERABLE":
        return (False, confidence, verdict)
    return (None, confidence, verdict)


def build_endpoint_url(llm: LLMConfig) -> str:
    """Build the full URL of the chat completions endpoint.

    The base URL must be host-only (scheme, hostname, and optional port).
    The configured ``api_path`` is appended. When the configured port equals
    the scheme default it is omitted from the URL.

    Args:
        llm: The LLM configuration to build the URL from.

    Returns:
        The fully qualified endpoint URL.

    Raises:
        LLMNotConfiguredError: If the LLM feature is disabled or the base URL
            is missing or malformed.

    """
    if not llm.enabled:
        raise LLMNotConfiguredError("LLM analysis is disabled")

    base_url = llm.base_url.strip()
    if not base_url:
        raise LLMNotConfiguredError("LLM base URL is not configured")

    parts = urlsplit(base_url)
    if parts.scheme not in ("http", "https"):
        raise LLMNotConfiguredError(f"Unsupported URL scheme in base URL: {parts.scheme!r}")
    if not parts.hostname:
        raise LLMNotConfiguredError("LLM base URL has no hostname")

    try:
        url_port = parts.port
    except ValueError:
        raise LLMNotConfiguredError("LLM base URL contains an invalid port") from None

    scheme_default = 443 if parts.scheme == "https" else 80
    port = url_port if url_port is not None else llm.port
    if port is not None and port == scheme_default:
        port = None

    host = parts.hostname
    if ":" in host:
        host = f"[{host}]"
    host_part = f"{host}:{port}" if port is not None else host

    api_path = llm.api_path.strip()
    if api_path and not api_path.startswith("/"):
        api_path = f"/{api_path}"

    return f"{parts.scheme}://{host_part}{api_path}"


async def _resolve_llm_url(url: str) -> tuple[str, str | None]:
    """Validate ``url`` against SSRF and return ``(request_url, host_header)``.

    The host is resolved and every resolved address is checked to be public. For
    ``http`` the returned URL is *pinned* to the validated IP (with the original
    virtual host preserved via ``host_header``) so the connection cannot be
    redirected to a different address by DNS rebinding. For ``https`` the
    original URL is returned unchanged: TLS certificate validation already
    defeats rebinding (an attacker cannot present a valid certificate for a
    private IP matching the public hostname), and pinning the IP would break
    certificate validation.

    The LLM path permits *local* endpoints (loopback, ``localhost``, and RFC1918
    private LAN) via the guard's ``allow_local`` carve-out, so a local LLM such
    as Ollama on ``http://localhost:11434`` is usable. Link-local (incl. the
    cloud metadata endpoint ``169.254.169.254``) and all other non-public
    addresses remain blocked.

    Args:
        url: The fully qualified endpoint URL to validate.

    Returns:
        A tuple of (request_url, host_header). ``host_header`` is ``None`` for
        https (no Host override needed) and the original virtual host for http.

    Raises:
        ValueError: If the host is missing, does not resolve, or resolves to a
            non-public address.

    """
    if urlsplit(url).scheme == "http":
        pinned, host_header = await resolve_and_pin(url, allow_local=True)
        return pinned, host_header
    await assert_public_url(url, allow_local=True)
    return url, None


async def validate_llm_endpoint(llm: LLMConfig) -> None:
    """Validate the configured endpoint before any response has been started.

    Builds the endpoint URL and runs it through the SSRF guard. This is the
    fail-fast path used by the API layer so that a disabled or blocked endpoint
    is reported as a proper HTTP error *before* the streaming response (and its
    200 status) is created, rather than surfacing mid-stream as a broken, empty
    SSE response.

    Args:
        llm: The LLM configuration to validate.

    Raises:
        LLMNotConfiguredError: If the LLM feature is disabled or the base URL
            is missing or malformed.
        LLMEndpointBlockedError: If the endpoint host does not resolve to a
            public address (SSRF guard).

    """
    url = build_endpoint_url(llm)
    try:
        await _resolve_llm_url(url)
    except ValueError:
        # Generic message: do not reveal which address range matched.
        raise LLMEndpointBlockedError("LLM endpoint host is not a public address") from None


@dataclass
class _ChatCompletionOutcome:
    """Normalized result of a single chat completions HTTP exchange.

    Attributes:
        content: The model's response text, or None when the request failed.
        error: Human-readable failure reason, or None on success.
        model: The model that produced the response (falls back to config).
        elapsed_ms: Wall-clock duration of the request in milliseconds.

    """

    content: str | None = None
    error: str | None = None
    model: str = ""
    elapsed_ms: int = 0


async def _post_chat_completion(
    llm: LLMConfig,
    messages: list[dict[str, str]],
    log_context: str,
) -> _ChatCompletionOutcome:
    """Send one chat completions request and normalize the outcome.

    Shared transport and error handling for the connection test and finding
    analysis: URL resolution (with SSRF guard), auth headers, payload build,
    the HTTP call with timeout/connection handling, status validation, and
    response parsing.

    Args:
        llm: The LLM configuration to send the request with.
        messages: The chat messages to send.
        log_context: Identifier included in log lines (e.g. "connection test"
            or the finding's function name).

    Returns:
        A _ChatCompletionOutcome. On success ``content`` is set and ``error``
        is None; on failure ``error`` is set and ``content`` is None.

    Raises:
        LLMNotConfiguredError: If the endpoint URL cannot be built from config.

    """
    url = build_endpoint_url(llm)

    try:
        request_url, host_header = await _resolve_llm_url(url)
    except ValueError:
        # Generic message: do not reveal which address range matched.
        logger.warning("LLM request rejected ({}): endpoint host is not a public address", log_context)
        return _ChatCompletionOutcome(error="Endpoint host is not a public address")

    headers: dict[str, str] = {"Content-Type": "application/json"}
    if llm.api_key:
        headers["Authorization"] = f"Bearer {llm.api_key}"

    payload: dict[str, Any] = {
        "model": llm.model.strip(),
        "temperature": llm.temperature,
        "messages": messages,
    }
    if llm.max_tokens is not None:
        payload["max_tokens"] = llm.max_tokens

    if host_header is not None:
        headers["Host"] = host_header

    start = time.perf_counter()
    async with httpx.AsyncClient(timeout=llm.timeout_seconds) as client:
        try:
            response = await client.post(request_url, json=payload, headers=headers)
        except httpx.TimeoutException:
            error = f"Request timed out after {llm.timeout_seconds:g}s"
            logger.warning("LLM request failed ({}): {}", log_context, error)
            return _ChatCompletionOutcome(error=error)
        except httpx.HTTPError as exc:
            error = f"Could not reach endpoint: {type(exc).__name__}"
            logger.warning("LLM request failed ({}): {} ({})", log_context, error, exc)
            return _ChatCompletionOutcome(error=error)

    elapsed_ms = int((time.perf_counter() - start) * 1000)

    if response.status_code != 200:
        # Reflect only the status code to the caller. The upstream body may be
        # sensitive (or, for an attacker-controlled endpoint, a reflected SSRF
        # read), so it is kept server-side in the log only.
        logger.warning(
            "LLM request failed ({}): HTTP {} body={}",
            log_context,
            response.status_code,
            response.text[:300],
        )
        return _ChatCompletionOutcome(error=f"Endpoint returned HTTP {response.status_code}")

    try:
        body = response.json()
        content = body["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        error = f"Unexpected response format from endpoint ({type(exc).__name__})"
        logger.warning("LLM request failed ({}): {}", log_context, error)
        return _ChatCompletionOutcome(error=error)

    if not isinstance(content, str) or not content.strip():
        logger.warning("LLM request failed ({}): endpoint returned empty content", log_context)
        return _ChatCompletionOutcome(error="Endpoint returned empty content")

    model = str(body.get("model") or llm.model)
    logger.info(
        "LLM request succeeded: url={} context={} status={} model={} elapsed_ms={}",
        url,
        log_context,
        response.status_code,
        model,
        elapsed_ms,
    )
    return _ChatCompletionOutcome(content=content, model=model, elapsed_ms=elapsed_ms)


async def test_llm_connection(llm: LLMConfig) -> LLMTestResult:
    """Send a minimal prompt to the configured endpoint to verify connectivity.

    Args:
        llm: The LLM configuration to test.

    Returns:
        LLMTestResult describing whether the endpoint responded correctly.

    Raises:
        LLMNotConfiguredError: If the endpoint URL cannot be built from config.

    """
    outcome = await _post_chat_completion(llm, [{"role": "user", "content": TEST_PROMPT}], "connection test")
    if outcome.error is not None:
        return LLMTestResult(ok=False, error=outcome.error)
    return LLMTestResult(ok=True, model=outcome.model, elapsed_ms=outcome.elapsed_ms)


def build_prompt(finding: dict[str, Any]) -> str:
    """Build the user message describing one scanner finding.

    Args:
        finding: Mapping of scanner finding fields: function_name, containing_function,
            entrypoint, category, severity, cwe, description, safe_alternative,
            usage_context, and containing_function_code.

    Returns:
        The user message text for the chat completions request.

    """
    lines: list[str] = [
        f"Dangerous function: {finding.get('function_name') or 'unknown'}",
        f"Containing function: {finding.get('containing_function') or 'unknown'}",
        f"Entrypoint: {finding.get('entrypoint') or 'unknown'}",
        f"Category: {finding.get('category') or 'unknown'}",
        f"Severity: {finding.get('severity') or 'unknown'}",
        f"CWE: {finding.get('cwe') or 'unknown'}",
    ]
    description = finding.get("description")
    if description:
        lines.append(f"Catalog description: {description}")
    safe_alternative = finding.get("safe_alternative")
    if safe_alternative:
        lines.append(f"Recommended safe alternative: {safe_alternative}")
    usage_context = finding.get("usage_context")
    if usage_context:
        lines.append("Call-site context (decompiled lines containing the call):")
        lines.extend(f"  {line}" for line in usage_context)
    code = finding.get("containing_function_code")
    if code:
        lines.append("Decompiled code of the containing function:")
        lines.append(str(code))
    lines.append("Analyze this call site and answer the three questions above.")
    return "\n".join(lines)


async def analyze_finding(llm: LLMConfig, finding: dict[str, Any]) -> FindingAnalysis:
    """Analyze a single finding with one chat completions call.

    Args:
        llm: The LLM configuration to send the request with.
        finding: Mapping of scanner finding fields (see build_prompt).

    Returns:
        FindingAnalysis with the model response, or an error status carrying the
        human-readable failure reason.

    Raises:
        LLMNotConfiguredError: If the endpoint URL cannot be built from config.

    """
    function_name = str(finding.get("function_name") or "unknown")

    outcome = await _post_chat_completion(
        llm,
        [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": build_prompt(finding)},
        ],
        function_name,
    )
    if outcome.error is not None or outcome.content is None:
        return FindingAnalysis(status="error", error=outcome.error or "Unexpected response format from endpoint")

    is_vulnerability, confidence, verdict = parse_verdict(outcome.content)
    logger.info(
        "LLM analysis succeeded: function={} model={} elapsed_ms={} verdict={}",
        function_name,
        outcome.model,
        outcome.elapsed_ms,
        verdict or "none",
    )
    return FindingAnalysis(
        status="success",
        analysis=outcome.content,
        model=outcome.model,
        elapsed_ms=outcome.elapsed_ms,
        is_vulnerability=is_vulnerability,
        confidence=confidence,
        verdict=verdict,
    )


async def _resolve_and_gate(llm: LLMConfig) -> asyncio.Semaphore:
    """Fail-fast URL resolution and concurrency-gate setup.

    Resolves and validates the LLM endpoint URL (SSRF guard) before any request
    is scheduled, then returns a semaphore that bounds in-flight requests to
    ``llm.max_concurrent``. Shared by :func:`analyze_findings` and
    :func:`stream_findings` so the fail-fast validation and gating stay in one
    place.

    Args:
        llm: The LLM configuration to send the requests with.

    Returns:
        A semaphore bounding in-flight requests to ``llm.max_concurrent``.

    Raises:
        LLMNotConfiguredError: If the endpoint URL cannot be built from config.

    """
    await _resolve_llm_url(build_endpoint_url(llm))
    return asyncio.Semaphore(llm.max_concurrent)


async def analyze_findings(
    llm: LLMConfig,
    findings: list[dict[str, Any]],
) -> list[FindingAnalysis]:
    """Analyze every finding, limiting in-flight requests to max_concurrent.

    Args:
        llm: The LLM configuration to send the requests with.
        findings: List of scanner finding mappings (see build_prompt).

    Returns:
        One FindingAnalysis per input finding, in the same order. Individual
        failures are reported in the corresponding result, never raised.

    Raises:
        LLMNotConfiguredError: If the endpoint URL cannot be built from config.

    """
    semaphore = await _resolve_and_gate(llm)

    if not findings:
        return []

    async def _bounded(finding: dict[str, Any]) -> FindingAnalysis:
        async with semaphore:
            return await analyze_finding(llm, finding)

    return list(await asyncio.gather(*(_bounded(finding) for finding in findings)))


async def stream_findings(
    llm: LLMConfig,
    findings: list[dict[str, Any]],
) -> AsyncGenerator[tuple[int, FindingAnalysis]]:
    """Analyze findings, yielding each result as soon as it completes.

    Unlike :func:`analyze_findings` (which waits for the whole batch and
    returns results in input order), this async generator yields ``(index,
    analysis)`` pairs in *completion* order so callers can forward results
    incrementally. In-flight requests are still bounded by
    ``llm.max_concurrent``.

    Args:
        llm: The LLM configuration to send the requests with.
        findings: List of scanner finding mappings (see build_prompt).

    Yields:
        Tuples of (zero-based index of the finding, its FindingAnalysis).
        Individual failures are reported in the corresponding result, never
        raised.

    Raises:
        LLMNotConfiguredError: If the endpoint URL cannot be built from config.

    """
    semaphore = await _resolve_and_gate(llm)

    if not findings:
        return

    async def _bounded(index: int, finding: dict[str, Any]) -> tuple[int, FindingAnalysis]:
        async with semaphore:
            return index, await analyze_finding(llm, finding)

    tasks = [asyncio.create_task(_bounded(index, finding)) for index, finding in enumerate(findings)]
    try:
        for done in asyncio.as_completed(tasks):
            yield await done
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
