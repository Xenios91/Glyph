"""Tests for the taint analysis service against compiled-binary fixtures.

These tests exercise ``app.services.taint_analysis_service`` against the same
decompiled ground-truth fixtures used by
``tests/test_dangerous_function_scanner_binaries.py``. Each vulnerable fixture
models a depth-3 call chain::

    main -> fn1 -> fn2 -> fn3   (dangerous call inside fn3, the sink)

The core assertion is the *trace-back*: starting from the vulnerable sink
(``fn3``, the function that calls the dangerous libc function), the taint
service must walk the call graph backward and report the full source -> sink
path whose first hop is ``main`` — the original function that receives the
taint (via ``fgets``/``gets``) and is the binary's entry point.

Group 1 — fixture -> function-object helpers (``_make_func_from_json``,
    ``load_taint_functions``).
Group 2 — trace-back tests: for each of the 6 vulnerable fixtures, the
    report's ``paths[0]`` equals the full main -> ... -> sink chain,
    ``main`` is the entry point (and input receiver, except ``deep_gets``),
    and ``main`` appears in ``tainted_callers`` at depth 3.
Group 3 — negative/edge: the two control binaries have no dangerous sink, so
    ``analyze`` raises ``TaintSinkNotFoundError``; a synthetic chain deeper
    than ``MAX_DEPTH`` proves the backward walk is bounded.
Group 4 — scanner <-> taint cross-check: the scanner's finding
    (``function_name`` + ``containing_function``) is fed directly into
    ``TaintAnalysisService.analyze`` and the resulting report traces back to
    ``main``.

NOTE (verified deviation for ``deep_gets``): the task brief predicted
``input_receivers_reaching_sink == ["capture_token"]`` for that fixture, but
the service's real behavior is ``[]``. ``detect_input_receivers`` does flag
``capture_token`` (its body calls ``gets``), yet the report filters input
receivers through the backward-reachability set (``input_receivers &
set(depths)``), and ``_backward_reachable`` deliberately excludes the sink
itself from ``depths``. Since the input function is called *inside the sink*,
the only input receiver is the sink, and it is therefore filtered out. These
tests assert the real behavior (``[]``) per the "assert the real value and
note it" instruction.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from app.services.dangerous_function_scanner import scan_functions
from app.services.taint_analysis_service import (
    MAX_DEPTH,
    TaintAnalysisService,
    TaintSinkNotFoundError,
)

from tests.test_dangerous_function_scanner_binaries import (
    CALL_CHAINS,
    VULNERABLE,
    load_functions,
)

# ---------------------------------------------------------------------------
# Group 1: fixture -> function-object helpers
# ---------------------------------------------------------------------------


def _make_func_from_json(fd: dict[str, Any]) -> MagicMock:
    """Convert a fixture function dict into a mock BinaryFunction-like object.

    The taint service and call-graph builder duck-type functions via
    ``function_name``, ``entrypoint`` and ``raw_code``. ``raw_code`` is the
    fixture's ``tokenList`` joined with spaces; the joined text contains the
    ``{`` that body extraction (``raw_code[raw_code.find("{"):]``) relies on.
    """
    func = MagicMock()
    func.function_name = fd["functionName"]
    func.entrypoint = fd["lowAddress"]
    func.raw_code = " ".join(fd["tokenList"])
    return func


def load_taint_functions(name: str) -> list[MagicMock]:
    """Load a fixture binary's functions as taint-service mock objects."""
    return [_make_func_from_json(fd) for fd in load_functions(name)]


def _expected_input_receivers(name: str) -> list[str]:
    """Expected ``input_receivers_reaching_sink`` for a fixture.

    ``main`` reads external input (``fgets``) in every vulnerable fixture
    except ``deep_gets``, where ``gets`` is called inside the sink itself.
    The service excludes the sink from the backward-reachability set, so for
    ``deep_gets`` the (only) input receiver — the sink — is filtered out of
    the report and the list is empty.
    """
    return [] if name == "deep_gets" else ["main"]


# ---------------------------------------------------------------------------
# Group 2: trace-back tests (the core ask)
# ---------------------------------------------------------------------------


class TestTaintTraceBack:
    """Group 2: taint traces from the vulnerable sink back to ``main``."""

    @pytest.mark.parametrize("name", sorted(VULNERABLE))
    async def test_taint_traces_back_to_original_taint_function(self, name: str) -> None:
        """The full source -> sink path starts at ``main`` and ends at the sink."""
        dangerous, sink, *_ = VULNERABLE[name]
        expected_path = list(CALL_CHAINS[name])
        funcs = load_taint_functions(name)
        with patch(
            "app.database.binary_repository.BinaryRepository.get_functions",
            new_callable=AsyncMock,
            return_value=funcs,
        ):
            report = await TaintAnalysisService.analyze(
                binary_id=1,
                function_name=dangerous,
                containing_function=sink,
            )

        # The report is anchored on the finding's sink and dangerous function.
        assert report.sink_function == sink
        assert report.dangerous_function == dangerous
        assert report.containing_function == sink

        # The ORIGINAL function that gets taint (main) is reached.
        assert report.entry_points_reaching_sink == ["main"]
        assert report.input_receivers_reaching_sink == _expected_input_receivers(name)

        # A linear depth-3 chain yields exactly one simple path, source first
        # and sink last, and it is the full main -> fn1 -> fn2 -> sink chain.
        assert len(report.paths) == 1
        assert report.paths[0] == expected_path
        assert report.paths[0][0] == "main"
        assert report.paths[0][-1] == sink

        # ``main`` is the depth-3 entry point in the tainted-callers list.
        main_caller = next(c for c in report.tainted_callers if c["function_name"] == "main")
        assert main_caller["is_entry_point"] is True
        assert main_caller["depth"] == 3

        # The sink is the seed, not a tainted caller: exactly the 3 upstream
        # functions (main, fn1, fn2) are reported.
        assert report.total_tainted_callers == 3
        assert {c["function_name"] for c in report.tainted_callers} == set(expected_path[:-1])

    async def test_deep_gets_main_is_entry_point_not_input_receiver(self) -> None:
        """For ``deep_gets`` the input function is in the sink, not in ``main``.

        ``gets`` is called inside ``capture_token`` (the sink), so ``main``
        reaches the sink purely via entry-point status and must NOT be
        reported as an input receiver. The sink itself is excluded from the
        backward-reachability set, so the report lists no input receivers.
        """
        funcs = load_taint_functions("deep_gets")
        with patch(
            "app.database.binary_repository.BinaryRepository.get_functions",
            new_callable=AsyncMock,
            return_value=funcs,
        ):
            report = await TaintAnalysisService.analyze(
                binary_id=1,
                function_name="gets",
                containing_function="capture_token",
            )
        assert report.entry_points_reaching_sink == ["main"]
        assert report.input_receivers_reaching_sink == []
        main_caller = next(c for c in report.tainted_callers if c["function_name"] == "main")
        assert main_caller["is_entry_point"] is True
        assert main_caller["is_input_receiver"] is False
        assert report.paths == [["main", "read_user_input", "buffer_line", "capture_token"]]


# ---------------------------------------------------------------------------
# Group 3: negative / edge cases
# ---------------------------------------------------------------------------


class TestTaintNegativeControls:
    """Group 3: control binaries and the MAX_DEPTH bound."""

    async def test_clean_control_no_sink(self) -> None:
        """A clean binary has no dangerous sink: analyze raises the typed error."""
        funcs = load_taint_functions("clean_control")
        with patch(
            "app.database.binary_repository.BinaryRepository.get_functions",
            new_callable=AsyncMock,
            return_value=funcs,
        ):
            with pytest.raises(TaintSinkNotFoundError) as exc_info:
                await TaintAnalysisService.analyze(
                    binary_id=1,
                    function_name="strcpy",
                    containing_function="strcpy",
                )
        assert exc_info.value.sink_function == "strcpy"
        assert exc_info.value.binary_id == 1

    async def test_string_fp_control_no_sink(self) -> None:
        """The string false-positive control has no real sink: analyze raises."""
        funcs = load_taint_functions("string_fp_control")
        with patch(
            "app.database.binary_repository.BinaryRepository.get_functions",
            new_callable=AsyncMock,
            return_value=funcs,
        ):
            with pytest.raises(TaintSinkNotFoundError) as exc_info:
                await TaintAnalysisService.analyze(
                    binary_id=1,
                    function_name="strcpy",
                    containing_function="strcpy",
                )
        assert exc_info.value.sink_function == "strcpy"
        assert exc_info.value.binary_id == 1

    async def test_trace_back_respects_depth_limit(self) -> None:
        """A chain deeper than MAX_DEPTH is not traced back to its entry point.

        Synthetic (not from fixtures): f0 -> f1 -> ... -> f19 -> sink, where
        f0 is the entry point. f0 sits at depth 20 > MAX_DEPTH (16), so the
        bounded backward walk must stop before reaching it.
        """
        n = MAX_DEPTH + 4  # 20 chain functions: f0..f19, then the sink.
        funcs = [
            _make_func_from_json(
                {
                    "functionName": f"f{i}",
                    "lowAddress": f"0x40{i:04x}",
                    "tokenList": [f"f{i}", "() {", f"f{i + 1}();", "}"]
                    if i + 1 < n
                    else [f"f{i}", "() {", "sink();", "}"],
                }
            )
            for i in range(n)
        ]
        funcs.append(
            _make_func_from_json(
                {
                    "functionName": "sink",
                    "lowAddress": "0x40ffff",
                    "tokenList": ["sink", "() {", "strcpy(b, s);", "}"],
                }
            )
        )
        with patch(
            "app.database.binary_repository.BinaryRepository.get_functions",
            new_callable=AsyncMock,
            return_value=funcs,
        ):
            report = await TaintAnalysisService.analyze(
                binary_id=1,
                function_name="strcpy",
                containing_function="sink",
            )
        # f0 is the entry point but lies beyond MAX_DEPTH: not reached.
        assert "f0" not in report.entry_points_reaching_sink
        assert "f0" not in {c["function_name"] for c in report.tainted_callers}
        # The walk is bounded: the deepest reported caller is at depth MAX_DEPTH.
        assert max(c["depth"] for c in report.tainted_callers) == MAX_DEPTH
        # No source is reachable within the bound, so no paths are enumerated.
        assert report.paths == []


# ---------------------------------------------------------------------------
# Group 4: scanner <-> taint cross-check
# ---------------------------------------------------------------------------


class TestScannerToTaintCrossCheck:
    """Group 4: scanner findings plug directly into taint analysis."""

    @pytest.mark.parametrize("name", sorted(VULNERABLE))
    async def test_scanner_finding_traces_back_to_main(self, name: str) -> None:
        """The scanner's (function_name, containing_function) drives taint analysis.

        Running the dangerous-function scanner on the fixture yields the
        finding; feeding that finding's fields into ``analyze`` must produce a
        report anchored on the same sink/dangerous function whose taint path
        traces back to the original taint function ``main``.
        """
        results = scan_functions(load_functions(name))
        assert len(results) == 1, f"{name}: expected exactly 1 scanner finding"
        finding = results[0]

        funcs = load_taint_functions(name)
        with patch(
            "app.database.binary_repository.BinaryRepository.get_functions",
            new_callable=AsyncMock,
            return_value=funcs,
        ):
            report = await TaintAnalysisService.analyze(
                binary_id=1,
                function_name=finding.function_name,
                containing_function=finding.containing_function,
            )

        # The taint report matches the scanner finding.
        assert report.sink_function == finding.containing_function
        assert report.dangerous_function == finding.function_name

        # ... and traces back to the original taint function.
        assert "main" in report.entry_points_reaching_sink
        assert report.paths, f"{name}: no taint paths enumerated"
        assert report.paths[0][0] == "main"
        assert report.paths[0][-1] == finding.containing_function
