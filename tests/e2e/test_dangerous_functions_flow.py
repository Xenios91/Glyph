# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false, reportUnknownArgumentType=false
"""Playwright end-to-end tests for the dangerous functions scan flow.

These tests exercise the full request -> scan -> render pipeline against
real database rows (unlike ``test_dangerous_functions_page.py``, which
drives the page's JavaScript with synthetic data):

1. A fresh user is registered and logged in per test (each Playwright
   page is a fresh browser context, so login state cannot be shared).
2. User-owned scan targets (models, a prediction task, and a binary)
   are seeded directly into the session data directory. Ownership
   columns are set on every row because access is deny-by-default:
   rows without an owner are invisible to every user.
3. The scanner page is used to select each target type, run a real
   scan, and verify the rendered summary cards, findings table,
   context modal, and client-side pagination.

Seed bodies use benign function names that *call* catalogued dangerous
functions, because the scanner only inspects function bodies (a
function named after a catalog entry is skipped by the body scanner).
"""

import io
import sqlite3
import uuid
from pathlib import Path
from typing import Any

import joblib
import pytest
from playwright.sync_api import expect

from tests.e2e.utils import BASE_URL, register_and_login

PAGE_URL = f"{BASE_URL}/getDangerousFunctions"

# ── Seed data ────────────────────────────────────────────────────────────────
# Benign-named function bodies that call catalogued dangerous functions.
# Expected catalog severities: gets/system = Critical, strcpy/sprintf/chmod =
# High, atoi = Medium.

CLEAN_FUNCTION_BODY = "undefined fn_clean(void) { int x = 1; x = x + 2; return x; }"

MODAL_FUNCTION_BODY = "undefined fn_modal(void) { char buf[64]; gets(buf); return 0; }"

BINARY_FUNCTIONS: dict[str, str] = {
    "fn_alpha": "undefined fn_alpha(char *input) { char buf[64]; strcpy(buf, input); return 0; }",
    "fn_beta": "undefined fn_beta(void) { char buf[64]; gets(buf); return 0; }",
    "fn_gamma": 'undefined fn_gamma(char *input) { char out[128]; sprintf(out, "%s", input); return 0; }',
    "fn_delta": "undefined fn_delta(char *input) { int value = atoi(input); return value; }",
    "fn_epsilon": "undefined fn_epsilon(void) { int x = 7; return x; }",
}

PREDICTION_FUNCTIONS: dict[str, str] = {
    "fn_sys": "undefined fn_sys(char *cmd) { system(cmd); return 0; }",
    "fn_perm": "undefined fn_perm(char *path) { chmod(path, 0777); return 0; }",
}

BIG_MODEL_FUNCTION_COUNT = 25


# ── Seeding helpers ──────────────────────────────────────────────────────────


def _db(data_dir: str, name: str) -> sqlite3.Connection:
    """Open one of the session server's per-purpose SQLite databases."""
    return sqlite3.connect(Path(data_dir) / name)


def _seed_model(data_dir: str, name: str, user_id: int) -> None:
    """Insert a model row owned by the test user."""
    conn = _db(data_dir, "models.db")
    try:
        conn.execute(
            "INSERT INTO models (model_name, user_id, model_data, label_encoder_data) "
            "VALUES (?, ?, x'00', x'00')",
            (name, user_id),
        )
        conn.commit()
    finally:
        conn.close()


def _seed_functions(data_dir: str, model_name: str, user_id: int, bodies: dict[str, str]) -> None:
    """Insert user-owned function rows (token text) for a model."""
    conn = _db(data_dir, "functions.db")
    try:
        for function_name, body in bodies.items():
            conn.execute(
                "INSERT INTO functions (model_name, user_id, function_name, entrypoint, tokens) "
                "VALUES (?, ?, ?, ?, ?)",
                (model_name, user_id, function_name, "0x401000", body),
            )
        conn.commit()
    finally:
        conn.close()


def _seed_prediction(
    data_dir: str, task_name: str, model_name: str, user_id: int, functions: dict[str, str]
) -> None:
    """Insert a user-owned prediction whose joblib payload holds the functions."""
    payload = [
        {"functionName": function_name, "lowAddress": "0x401000", "tokens": body}
        for function_name, body in functions.items()
    ]
    buffer = io.BytesIO()
    joblib.dump(payload, buffer)
    conn = _db(data_dir, "predictions.db")
    try:
        conn.execute(
            "INSERT INTO predictions (task_name, model_name, user_id, functions_data, function_count) "
            "VALUES (?, ?, ?, ?, ?)",
            (task_name, model_name, user_id, buffer.getvalue(), len(payload)),
        )
        conn.commit()
    finally:
        conn.close()


def _seed_binary(data_dir: str, user_id: int, name: str, functions: dict[str, str]) -> int:
    """Insert a binary owned by the test user plus its decompiled functions."""
    conn = _db(data_dir, "binaries.db")
    try:
        cursor = conn.execute(
            "INSERT INTO binaries (name, file_path, file_size, mime_type, uploaded_by) "
            "VALUES (?, ?, ?, ?, ?)",
            (name, f"/tmp/glyph-e2e-{name}", 100, "application/octet-stream", user_id),
        )
        binary_id = int(cursor.lastrowid or 0)
        for function_name, body in functions.items():
            conn.execute(
                "INSERT INTO binary_functions (binary_id, function_name, entrypoint, raw_code) "
                "VALUES (?, ?, ?, ?)",
                (binary_id, function_name, "0x401000", body),
            )
        conn.commit()
        return binary_id
    finally:
        conn.close()


# ── Cleanup helpers ──────────────────────────────────────────────────────────


def _delete_model(data_dir: str, name: str) -> None:
    try:
        conn = _db(data_dir, "models.db")
        conn.execute("DELETE FROM models WHERE model_name = ?", (name,))
        conn.commit()
        conn.close()
    except sqlite3.Error:
        pass


def _delete_functions(data_dir: str, model_name: str) -> None:
    try:
        conn = _db(data_dir, "functions.db")
        conn.execute("DELETE FROM functions WHERE model_name = ?", (model_name,))
        conn.commit()
        conn.close()
    except sqlite3.Error:
        pass


def _delete_prediction(data_dir: str, task_name: str) -> None:
    try:
        conn = _db(data_dir, "predictions.db")
        conn.execute("DELETE FROM predictions WHERE task_name = ?", (task_name,))
        conn.commit()
        conn.close()
    except sqlite3.Error:
        pass


def _delete_binary(data_dir: str, binary_id: int) -> None:
    try:
        conn = _db(data_dir, "binaries.db")
        conn.execute("DELETE FROM binary_functions WHERE binary_id = ?", (binary_id,))
        conn.execute("DELETE FROM binaries WHERE id = ?", (binary_id,))
        conn.commit()
        conn.close()
    except sqlite3.Error:
        pass


def _delete_scan_reports(data_dir: str, user_id: int) -> None:
    try:
        conn = _db(data_dir, "intelligence.db")
        conn.execute("DELETE FROM scan_reports WHERE user_id = ?", (user_id,))
        conn.commit()
        conn.close()
    except sqlite3.Error:
        pass


# ── Fixtures ─────────────────────────────────────────────────────────────────


@pytest.fixture()
def seeded(page: Any, data_dir: str) -> dict[str, Any]:
    """Register a fresh user and seed user-owned scan targets for one test.

    Function-scoped on purpose: each Playwright page is a fresh browser
    context (no shared cookies), and every seeded row must be owned by
    the test user because target access is deny-by-default. Target names
    are unique per test because ``models.model_name`` is globally unique.
    """
    username = register_and_login(page)

    conn = _db(data_dir, "auth.db")
    try:
        row = conn.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()
    finally:
        conn.close()
    assert row is not None, f"registered user {username!r} not found in auth.db"
    user_id = int(row[0])

    suffix = uuid.uuid4().hex[:8]
    clean_model = f"flow_clean_{suffix}"
    modal_model = f"flow_modal_{suffix}"
    big_model = f"flow_big_{suffix}"
    task_name = f"flow_task_{suffix}"
    binary_name = f"flow_binary_{suffix}.bin"

    _seed_model(data_dir, clean_model, user_id)
    _seed_functions(data_dir, clean_model, user_id, {"fn_clean": CLEAN_FUNCTION_BODY})

    _seed_model(data_dir, modal_model, user_id)
    _seed_functions(data_dir, modal_model, user_id, {"fn_modal": MODAL_FUNCTION_BODY})

    _seed_model(data_dir, big_model, user_id)
    _seed_functions(
        data_dir,
        big_model,
        user_id,
        {
            f"fn_loop_{index:02d}": (
                f"undefined fn_loop_{index:02d}(void) {{ char cmd[64]; system(cmd); return 0; }}"
            )
            for index in range(BIG_MODEL_FUNCTION_COUNT)
        },
    )

    _seed_prediction(data_dir, task_name, f"flow_pred_model_{suffix}", user_id, PREDICTION_FUNCTIONS)
    binary_id = _seed_binary(data_dir, user_id, binary_name, BINARY_FUNCTIONS)

    yield {
        "username": username,
        "user_id": user_id,
        "clean_model": clean_model,
        "modal_model": modal_model,
        "big_model": big_model,
        "task_name": task_name,
        "binary_name": binary_name,
        "binary_id": binary_id,
    }

    _delete_model(data_dir, clean_model)
    _delete_functions(data_dir, clean_model)
    _delete_model(data_dir, modal_model)
    _delete_functions(data_dir, modal_model)
    _delete_model(data_dir, big_model)
    _delete_functions(data_dir, big_model)
    _delete_prediction(data_dir, task_name)
    _delete_binary(data_dir, binary_id)
    _delete_scan_reports(data_dir, user_id)


# ── UI helpers ───────────────────────────────────────────────────────────────


def _open_scanner_page(page: Any) -> None:
    page.goto(PAGE_URL)
    page.wait_for_load_state("networkidle")
    expect(page.locator("#scan-target-type")).to_be_visible()


def _select_target(page: Any, target_type: str, target_value: str) -> None:
    """Switch target type, pick the target, and wait for the scan button."""
    page.select_option("#scan-target-type", target_type)
    target_select = page.locator("#scan-target-select")
    expect(target_select).to_be_enabled(timeout=10_000)
    page.select_option("#scan-target-select", target_value)
    expect(page.locator("#scan-btn")).to_be_enabled(timeout=10_000)


def _run_scan(page: Any, expected_total: int) -> None:
    page.click("#scan-btn")
    expect(page.locator("#scan-summary")).to_be_visible(timeout=30_000)
    expect(page.locator("#total-count")).to_have_text(str(expected_total), timeout=30_000)


def _severity_counts(page: Any) -> dict[str, int]:
    return {
        key: int(page.locator(f"#{key}-count").inner_text())
        for key in ("critical", "high", "medium", "low", "total")
    }


def _visible_rows(page: Any) -> list[list[str]]:
    """Return [function, containing, severity] for each visible findings row.

    Pagination is client-side: all rows stay in the DOM and hidden pages
    are set to ``display: none``, so ``tr:visible`` yields the current page.
    """
    rows = page.locator("#scan-results-body tr:visible")
    count = rows.count()
    found: list[list[str]] = []
    for index in range(count):
        cells = rows.nth(index).locator("td")
        found.append(
            [
                cells.nth(0).inner_text().strip(),
                cells.nth(1).inner_text().strip(),
                cells.nth(2).inner_text().strip(),
            ]
        )
    return found


# ── Tests ────────────────────────────────────────────────────────────────────


class TestDangerousFunctionsFlow:
    """Full pipeline: seeded target -> UI scan -> rendered results."""

    def test_s1_scan_clean_model_shows_no_findings(
        self, page: Any, server: Any, seeded: dict[str, Any]
    ) -> None:
        """A model whose functions call nothing dangerous yields zero findings."""
        _open_scanner_page(page)
        _select_target(page, "model", seeded["clean_model"])
        _run_scan(page, expected_total=0)

        assert page.locator("#scan-target-name").inner_text() == seeded["clean_model"]
        assert _severity_counts(page) == {"critical": 0, "high": 0, "medium": 0, "low": 0, "total": 0}
        assert page.locator("#total-scanned").inner_text() == "1"
        expect(page.locator("#no-results-message")).to_be_visible()
        expect(page.locator("#scan-results-container")).to_be_hidden()
        expect(page.locator("#scan-results-pagination")).to_be_hidden()

    def test_s2_scan_binary_detects_findings(self, page: Any, server: Any, seeded: dict[str, Any]) -> None:
        """A binary scan reports one finding per dangerous call, severity-sorted."""
        _open_scanner_page(page)
        _select_target(page, "binary", str(seeded["binary_id"]))
        _run_scan(page, expected_total=4)

        assert page.locator("#scan-target-name").inner_text() == seeded["binary_name"]
        assert _severity_counts(page) == {"critical": 1, "high": 2, "medium": 1, "low": 0, "total": 4}
        assert page.locator("#total-scanned").inner_text() == "5"
        expect(page.locator("#no-results-message")).to_be_hidden()

        rows = _visible_rows(page)
        assert [row[0] for row in rows] == ["gets", "strcpy", "sprintf", "atoi"]
        assert [row[1] for row in rows] == ["fn_beta", "fn_alpha", "fn_gamma", "fn_delta"]
        # The severity badge is rendered with CSS `text-transform: uppercase`,
        # so Playwright's inner_text() returns the upper-cased form.
        assert rows[0][2].lower() == "critical"

    def test_s3_scan_prediction_detects_findings(
        self, page: Any, server: Any, seeded: dict[str, Any]
    ) -> None:
        """A prediction task scan reports the dangerous calls in its functions."""
        _open_scanner_page(page)
        _select_target(page, "prediction", seeded["task_name"])
        _run_scan(page, expected_total=2)

        assert page.locator("#scan-target-name").inner_text() == seeded["task_name"]
        assert _severity_counts(page) == {"critical": 1, "high": 1, "medium": 0, "low": 0, "total": 2}
        assert page.locator("#total-scanned").inner_text() == "2"

        rows = _visible_rows(page)
        assert [row[0] for row in rows] == ["system", "chmod"]
        assert [row[1] for row in rows] == ["fn_sys", "fn_perm"]

    def test_s4_finding_row_opens_context_modal(
        self, page: Any, server: Any, seeded: dict[str, Any]
    ) -> None:
        """Clicking a findings row opens the context modal with full details."""
        _open_scanner_page(page)
        _select_target(page, "model", seeded["modal_model"])
        _run_scan(page, expected_total=1)

        page.locator("#scan-results-body tr[data-index='0']").click()
        expect(page.locator("#context-modal")).to_be_visible(timeout=10_000)

        assert page.locator("#modal-function-name").inner_text() == "gets"
        assert page.locator("#modal-containing-function").inner_text() == "fn_modal"

        severity_badge = page.locator("#modal-severity .severity-badge")
        assert severity_badge.count() == 1
        assert "critical" in (severity_badge.get_attribute("class") or "")
        # CSS `text-transform: uppercase` renders the badge upper-cased.
        assert severity_badge.inner_text().lower() == "critical"

        assert page.locator("#modal-cwe").inner_text().strip()
        assert page.locator("#modal-description").inner_text().strip()
        assert page.locator("#modal-safe-alternative").inner_text().strip()

        usage_context = page.locator("#modal-usage-context").inner_text()
        assert usage_context != "(No usage context available)"
        assert "gets" in usage_context

        expect(page.locator("#containing-code-section")).to_be_visible()
        assert page.locator("#modal-containing-code").inner_text().strip()

        page.locator("#modal-close-btn").click()
        expect(page.locator("#context-modal")).to_be_hidden(timeout=10_000)

    def test_s5_pagination_with_many_findings(self, page: Any, server: Any, seeded: dict[str, Any]) -> None:
        """25 findings paginate client-side: 10 / 10 / 5 rows across 3 pages."""
        _open_scanner_page(page)
        _select_target(page, "model", seeded["big_model"])
        _run_scan(page, expected_total=BIG_MODEL_FUNCTION_COUNT)

        expect(page.locator("#scan-results-pagination")).to_be_visible()
        # Pagination derives its id prefix from the selector
        # `#scan-results-pagination` by replacing every non-alphanumeric
        # character (including the leading `#`) with `_`, yielding
        # `_scan_results_pagination`.
        page_info = page.locator("#_scan_results_pagination_page-info")
        expect(page_info).to_have_text("Showing 1\u201310 of 25")
        assert page.locator("#scan-results-body tr:visible").count() == 10

        page_numbers = page.locator("#_scan_results_pagination_page-numbers")
        assert page_numbers.locator("button.page-number").count() == 3
        expect(page_numbers.locator("button.page-number.active")).to_have_text("1")

        page_numbers.locator("button.page-number", has_text="2").click()
        expect(page_info).to_have_text("Showing 11\u201320 of 25")
        assert page.locator("#scan-results-body tr:visible").count() == 10
        expect(page_numbers.locator("button.page-number.active")).to_have_text("2")

        page_numbers.locator("button.page-number", has_text="3").click()
        expect(page_info).to_have_text("Showing 21\u201325 of 25")
        assert page.locator("#scan-results-body tr:visible").count() == 5

        rows = _visible_rows(page)
        assert len(rows) == 5
        assert all(row[0] == "system" for row in rows)
