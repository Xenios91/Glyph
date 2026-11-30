"""Tests for the dangerous function scanner against compiled-binary fixtures.

These tests exercise ``app.services.dangerous_function_scanner`` against
decompiled ground-truth fixtures that model vulnerable C code in which the
dangerous call is buried three function calls deep::

    main -> fn1 -> fn2 -> fn3   (sink inside fn3)

Group A — fixture integrity (always run, no compiler needed):
    the C sources exist, the decompiled JSONs parse with the exact
    function-dict shape the scanner consumes, the JSON function names match
    the C definitions (drift guard), and the depth-3 call chain is present
    in the decompiled tokens (depth guard).

Group B — scanner level (always run, no compiler needed):
    ``scan_functions`` / ``generate_report`` detect each sink attributed to
    the innermost function, resolve the correct catalog entry (category /
    severity / CWE), apply the word-boundary rule (``execvp(`` must not
    match the ``exec`` entry), the function-pointer fallback (``= strcpy``),
    and the string-literal false-positive suppression.

Group C — symbol-table cross-check (skipped when no C compiler is present):
    the fixture binaries are compiled with ``-O0 -fno-inline -no-pie`` and
    their dynamic import tables (the ELF ``.dynsym`` section, parsed directly
    from the binary bytes — equivalent to ``readelf --dyn-syms`` filtered to
    ``Ndx == UND``) are checked against the scanner's findings.
"""

from __future__ import annotations

import json
import re
import shutil
import struct
import subprocess
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from app.services.dangerous_function_scanner import (
    generate_report,
    scan_functions,
)
from app.services.dangerous_functions_catalog import (
    FUNCTION_LOOKUP,
    get_severity_order,
)

# ---------------------------------------------------------------------------
# Fixture locations and expectations
# ---------------------------------------------------------------------------

FIXTURES = Path(__file__).parent / "fixtures" / "binaries"
SOURCES = FIXTURES / "sources"
DECOMPILED = FIXTURES / "decompiled"

BINARY_NAMES = [
    "deep_strcpy",
    "deep_sprintf",
    "deep_gets",
    "deep_system",
    "deep_execvp",
    "funcptr_fallback",
    "string_fp_control",
    "clean_control",
]

# binary name -> (dangerous_fn, containing_fn, category, severity, cwe)
# Values verified against app/services/dangerous_functions_catalog.py
# (FUNCTION_LOOKUP; duplicate names resolve last-entry-wins, so "sprintf"
# resolves to the "Format String" / CWE-134 entry).
VULNERABLE: dict[str, tuple[str, str, str, str, str]] = {
    "deep_strcpy": ("strcpy", "store_record", "Buffer Overflow", "High", "CWE-120"),
    "deep_sprintf": ("sprintf", "render_summary", "Format String", "High", "CWE-134"),
    "deep_gets": ("gets", "capture_token", "Buffer Overflow", "Critical", "CWE-120"),
    "deep_system": ("system", "execute_task", "Command Injection", "Critical", "CWE-78"),
    "deep_execvp": ("execvp", "launch_child", "Command Injection", "High", "CWE-78"),
    "funcptr_fallback": ("strcpy", "dispatch_call", "Buffer Overflow", "High", "CWE-120"),
}

# binary name -> (main, fn1, fn2, fn3) depth-3 call chain
CALL_CHAINS: dict[str, tuple[str, str, str, str]] = {
    "deep_strcpy": ("main", "handle_request", "parse_payload", "store_record"),
    "deep_sprintf": ("main", "build_report", "format_line", "render_summary"),
    "deep_gets": ("main", "read_user_input", "buffer_line", "capture_token"),
    "deep_system": ("main", "process_command", "build_cmd", "execute_task"),
    "deep_execvp": ("main", "spawn_helper", "resolve_path", "launch_child"),
    "funcptr_fallback": ("main", "setup_dispatch", "bind_handler", "dispatch_call"),
    "string_fp_control": ("main", "log_event", "format_notice", "display_banner"),
    "clean_control": ("main", "init_config", "load_settings", "apply_defaults"),
}

# Dangerous names that must NOT appear in the false-positive control's
# dynamic import table (they exist only as .rodata string bytes).
FP_CONTROL_FORBIDDEN_IMPORTS = {"strcpy", "sprintf", "gets", "system"}

# Multiline pattern matching C function definitions at the start of a line.
_C_FUNC_DEF_RE = re.compile(
    r"^\s*(?:int|void|char|size_t|long)\s+(\w+)\s*\(",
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
            f"{name}: C definitions {sorted(c_names)} != JSON "
            f"functionNames {sorted(json_names)}"
        )

    @pytest.mark.parametrize("name", sorted(VULNERABLE))
    def test_depth3_chain_in_decompiled_tokens(self, name: str) -> None:
        """Depth guard: the main -> fn1 -> fn2 -> fn3 chain is in the tokens."""
        main, fn1, fn2, fn3 = CALL_CHAINS[name]
        dangerous = VULNERABLE[name][0]
        by_name = {func["functionName"]: func for func in load_functions(name)}
        assert set(by_name) == {main, fn1, fn2, fn3}

        main_text = _joined_tokens(by_name[main])
        fn1_text = _joined_tokens(by_name[fn1])
        fn2_text = _joined_tokens(by_name[fn2])
        fn3_text = _joined_tokens(by_name[fn3])

        assert f"{fn1}(" in main_text, f"{name}: main must call {fn1}()"
        assert f"{fn2}(" in fn1_text, f"{name}: {fn1} must call {fn2}()"
        assert f"{fn3}(" in fn2_text, f"{name}: {fn2} must call {fn3}()"
        if name == "funcptr_fallback":
            # Pointer reference only; no "strcpy(" call exists anywhere.
            assert f"= {dangerous}" in fn3_text
            assert f"{dangerous}(" not in fn3_text
        else:
            assert f"{dangerous}(" in fn3_text, (
                f"{name}: {fn3} must call {dangerous}()"
            )


# ---------------------------------------------------------------------------
# Group B: scanner level (always run, no compiler needed)
# ---------------------------------------------------------------------------


class TestScannerLevel:
    """Group B: scanner behavior against the decompiled fixtures."""

    @pytest.mark.parametrize("name", sorted(VULNERABLE))
    def test_vulnerable_sink_detected(self, name: str) -> None:
        """Each vulnerable binary yields exactly the expected finding."""
        dangerous, containing, category, severity, cwe = VULNERABLE[name]
        functions = load_functions(name)
        results = scan_functions(functions)
        assert len(results) == 1, (
            f"{name}: expected exactly 1 finding, got {len(results)}: "
            f"{[(r.function_name, r.containing_function) for r in results]}"
        )
        result = results[0]
        assert result.function_name == dangerous
        assert result.containing_function == containing
        assert result.category == category
        assert result.severity == severity
        assert result.cwe == cwe
        # The finding must carry the sink's entrypoint from the fixture.
        by_name = {func["functionName"]: func for func in functions}
        assert result.entrypoint == by_name[containing]["lowAddress"]

    def test_deep_sprintf_resolves_format_string(self) -> None:
        """sprintf must resolve to the Format String entry (catalog dedup)."""
        results = scan_functions(load_functions("deep_sprintf"))
        assert len(results) == 1
        assert results[0].function_name == "sprintf"
        assert results[0].category == "Format String"
        assert results[0].cwe == "CWE-134"

    def test_deep_execvp_word_boundary(self) -> None:
        """execvp( must be detected; the bare 'exec' entry must not match."""
        results = scan_functions(load_functions("deep_execvp"))
        names = {r.function_name for r in results}
        assert "execvp" in names
        assert "exec" not in names, (
            "the \\bexec\\s*\\( pattern must not match execvp("
        )

    def test_funcptr_fallback_pointer_assignment(self) -> None:
        """strcpy referenced only via '= strcpy' (no call) must be detected."""
        results = scan_functions(load_functions("funcptr_fallback"))
        assert len(results) == 1
        assert results[0].function_name == "strcpy"
        assert results[0].containing_function == "dispatch_call"
        # Document that the fixture contains no "strcpy(" call anywhere.
        joined = " ".join(
            " ".join(func["tokenList"]) for func in load_functions("funcptr_fallback")
        )
        assert "strcpy(" not in joined

    def test_string_fp_control_zero_findings(self) -> None:
        """Names inside a string literal must not produce findings."""
        assert scan_functions(load_functions("string_fp_control")) == []

    def test_clean_control_zero_findings(self) -> None:
        """A binary using only safe functions must produce no findings."""
        assert scan_functions(load_functions("clean_control")) == []

    @pytest.mark.parametrize("name", sorted(VULNERABLE))
    def test_depth3_sink_at_innermost_function(self, name: str) -> None:
        """Each depth-3 chain's sink is attributed to the innermost function."""
        dangerous, containing, *_ = VULNERABLE[name]
        main, fn1, fn2, fn3 = CALL_CHAINS[name]
        assert fn3 == containing
        results = scan_functions(load_functions(name))
        assert any(
            r.function_name == dangerous and r.containing_function == fn3
            for r in results
        ), f"{name}: sink {dangerous}() not attributed to {fn3}"
        # The sink must NOT be attributed to any outer frame.
        assert all(
            r.containing_function not in (main, fn1, fn2) for r in results
        ), f"{name}: finding attributed to an outer frame"

    def test_report_aggregation_all_vulnerable(self) -> None:
        """generate_report() over all 6 vulnerable binaries aggregates right."""
        all_functions: list[dict[str, Any]] = []
        for name in sorted(VULNERABLE):
            all_functions.extend(load_functions(name))
        report = generate_report("binaries-fixture", all_functions)
        assert report.total_functions_scanned == 24
        assert report.total_found == 6
        assert report.critical_count == 2  # gets + system
        assert report.high_count == 4  # strcpy, sprintf, execvp, strcpy (ptr)
        assert report.medium_count == 0
        assert report.low_count == 0
        # Results are severity-sorted: Critical first.
        orders = [get_severity_order(r.severity) for r in report.results]
        assert orders == sorted(orders)
        assert report.results[0].severity == "Critical"
        assert Counter(r.function_name for r in report.results) == Counter(
            {"gets": 1, "system": 1, "strcpy": 2, "sprintf": 1, "execvp": 1}
        )


# ---------------------------------------------------------------------------
# Group C: symbol-table cross-checks (require a C compiler + readelf)
# ---------------------------------------------------------------------------


def _find_compiler() -> str | None:
    """Return the first available C compiler path, or None."""
    for candidate in ("cc", "gcc", "clang"):
        path = shutil.which(candidate)
        if path:
            return path
    return None


def _compile_binaries(tmp_dir: Path) -> dict[str, tuple[Path | None, str]]:
    """Compile each fixture source into tmp_dir.

    Returns a mapping of binary name -> (output path or None, error detail).
    A None output path means that source failed to compile (e.g.
    deep_gets.c on toolchains where gets() is unavailable), in which case
    only that binary's symbol tests skip.
    """
    cc = _find_compiler()
    if cc is None:
        pytest.skip("No C compiler (cc/gcc/clang) found; skipping symbol-table tests")

    compiled: dict[str, tuple[Path | None, str]] = {}
    for name in BINARY_NAMES:
        src = SOURCES / f"{name}.c"
        out = tmp_dir / name
        proc = subprocess.run(
            [cc, "-O0", "-fno-inline", "-no-pie", "-o", str(out), str(src)],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if proc.returncode == 0:
            compiled[name] = (out, "")
        else:
            detail = (proc.stderr or proc.stdout).strip()
            compiled[name] = (None, detail)
    return compiled


@pytest.fixture(scope="session")
def compiled_binaries(
    tmp_path_factory: pytest.TempPathFactory,
) -> dict[str, tuple[Path | None, str]]:
    """Compile all fixture sources once per session into a temp directory."""
    tmp_dir = tmp_path_factory.mktemp("binary_fixtures")
    return _compile_binaries(tmp_dir)


def _require_binary(
    compiled: dict[str, tuple[Path | None, str]], name: str
) -> Path:
    """Return the compiled path for a binary, skipping if it failed to build."""
    path, error = compiled[name]
    if path is None:
        pytest.skip(f"{name}.c did not compile in this environment: {error[:300]}")
    return path


def _elf_cstr(data: bytes, offset: int) -> str:
    """Return the NUL-terminated C string at ``offset`` in ``data``."""
    if offset < 0 or offset >= len(data):
        return ""
    end = data.find(b"\x00", offset)
    if end == -1:
        end = len(data)
    return data[offset:end].decode("latin-1")


def _dynsym_imports(binary_path: Path) -> set[str]:
    """Return the set of undefined (imported) dynamic symbol names.

    Parses the ELF ``.dynsym`` section directly from the binary bytes
    (equivalent to ``readelf --dyn-syms`` filtered to ``Ndx == UND``), so
    the result is independent of any external tooling. Version suffixes
    (``@GLIBC_x.y``) are stripped.
    """
    data = binary_path.read_bytes()
    if len(data) < 64 or data[:4] != b"\x7fELF":
        return set()
    if data[4] != 2:  # ELFCLASS64 only
        return set()
    (e_shoff,) = struct.unpack_from("<Q", data, 40)
    (e_shentsize, e_shnum, e_shstrndx) = struct.unpack_from("<HHH", data, 58)

    shdrs: list[dict[str, int]] = []
    for i in range(e_shnum):
        off = e_shoff + i * e_shentsize
        if off + e_shentsize > len(data):
            break
        (sh_name, _sh_type, _sh_flags, _sh_addr, sh_offset, sh_size,
         sh_link, _sh_info, _sh_addralign, sh_entsize) = struct.unpack_from(
            "<IIQQQQIIQQ", data, off
        )
        shdrs.append(
            {
                "name": sh_name,
                "offset": sh_offset,
                "size": sh_size,
                "link": sh_link,
                "entsize": sh_entsize,
            }
        )
    if e_shstrndx >= len(shdrs):
        return set()
    shstr = shdrs[e_shstrndx]

    def section_name(index: int) -> str:
        return _elf_cstr(data, shstr["offset"] + shdrs[index]["name"])

    dynsym = next(
        (s for i, s in enumerate(shdrs) if section_name(i) == ".dynsym"), None
    )
    if dynsym is None or dynsym["link"] >= len(shdrs):
        return set()
    dynstr = shdrs[dynsym["link"]]
    entsize = dynsym["entsize"] or 24
    count = dynsym["size"] // entsize

    imports: set[str] = set()
    for i in range(count):
        off = dynsym["offset"] + i * entsize
        if off + entsize > len(data):
            break
        (st_name, _st_info, _st_other, st_shndx) = struct.unpack_from(
            "<IBBH", data, off
        )
        if st_shndx == 0:  # SHN_UNDEF
            name = _elf_cstr(data, dynstr["offset"] + st_name)
            if name:
                imports.add(name.split("@")[0])
    return imports


class TestSymbolTable:
    """Group C: cross-check scanner findings against the real ELF imports."""

    @pytest.mark.parametrize("name", sorted(VULNERABLE))
    def test_dangerous_function_is_dynamic_import(
        self,
        name: str,
        compiled_binaries: dict[str, tuple[Path | None, str]],
    ) -> None:
        """The dangerous function the scanner flags is a real dynamic import."""
        dangerous = VULNERABLE[name][0]
        binary = _require_binary(compiled_binaries, name)
        imports = _dynsym_imports(binary)
        assert dangerous in imports, (
            f"{name}: expected '{dangerous}' in dynamic imports, "
            f"got {sorted(imports)}"
        )

    def test_string_fp_control_names_not_imported(
        self,
        compiled_binaries: dict[str, tuple[Path | None, str]],
    ) -> None:
        """String-literal names exist as .rodata bytes, not as imports."""
        binary = _require_binary(compiled_binaries, "string_fp_control")
        imports = _dynsym_imports(binary)
        leaked = FP_CONTROL_FORBIDDEN_IMPORTS & imports
        assert not leaked, (
            f"string literal names must not be dynamic imports: {sorted(leaked)}"
        )
        # Document that the names DO exist as raw bytes in the binary.
        assert b"strcpy" in binary.read_bytes()

    def test_clean_control_imports_no_catalog_functions(
        self,
        compiled_binaries: dict[str, tuple[Path | None, str]],
    ) -> None:
        """The clean control's import table shares no catalog function names."""
        binary = _require_binary(compiled_binaries, "clean_control")
        imports = _dynsym_imports(binary)
        overlap = set(FUNCTION_LOOKUP) & imports
        assert not overlap, (
            f"clean control must not import catalog functions: {sorted(overlap)}"
        )
