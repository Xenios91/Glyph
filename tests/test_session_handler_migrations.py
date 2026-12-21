"""Tests for migration identifier validation in ``app.database.session_handler``.

Covers the fail-closed identifier guard: f-string SQL in migration DDL must be
fail-closed — any identifier that is not a bare SQL name must raise
``ValueError`` before it can be interpolated into a DDL/PRAGMA statement.
"""

from __future__ import annotations

from typing import Any

import pytest
from app.database.session_handler import _ensure_columns, _validate_identifier
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine


class TestValidateIdentifier:
    """Unit tests for the ``_validate_identifier`` helper."""

    def test_valid_identifiers_pass_unchanged(self) -> None:
        for name in ("models", "user_id", "llm_analysis_results", "a", "_x", "col_1", "table_old"):
            assert _validate_identifier(name) == name

    def test_rejects_empty_string(self) -> None:
        with pytest.raises(ValueError, match="Invalid SQL identifier"):
            _validate_identifier("")

    def test_rejects_leading_digit(self) -> None:
        with pytest.raises(ValueError, match="Invalid SQL identifier"):
            _validate_identifier("1table")

    def test_rejects_sql_injection_attempt(self) -> None:
        with pytest.raises(ValueError, match="Invalid SQL identifier"):
            _validate_identifier("models; DROP TABLE users")

    def test_rejects_quoted_identifier(self) -> None:
        with pytest.raises(ValueError, match="Invalid SQL identifier"):
            _validate_identifier('models"')

    def test_rejects_dash_in_name(self) -> None:
        with pytest.raises(ValueError, match="Invalid SQL identifier"):
            _validate_identifier("my-table")

    def test_rejects_whitespace_only(self) -> None:
        with pytest.raises(ValueError, match="Invalid SQL identifier"):
            _validate_identifier("   ")


class TestEnsureColumnsFailClosed:
    """The migration path must refuse malformed identifiers before executing DDL."""

    async def test_invalid_table_name_raises_before_ddl(self, tmp_path: Any) -> None:
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
        try:
            with pytest.raises(ValueError, match="Invalid SQL identifier"):
                await _ensure_columns(engine, (("models; DROP TABLE users", "user_id", "INTEGER"),))
        finally:
            await engine.dispose()

    async def test_invalid_column_name_raises_before_ddl(self, tmp_path: Any) -> None:
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
        try:
            with pytest.raises(ValueError, match="Invalid SQL identifier"):
                await _ensure_columns(engine, (("models", "user_id) INTEGER; --", "INTEGER"),))
        finally:
            await engine.dispose()

    async def test_valid_migration_still_adds_column(self, tmp_path: Any) -> None:
        """Legitimate internal identifiers must keep working end-to-end."""
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
        try:
            async with engine.begin() as conn:
                await conn.execute(text("CREATE TABLE models (id INTEGER NOT NULL PRIMARY KEY)"))

            await _ensure_columns(engine, (("models", "user_id", "INTEGER"),))

            async with engine.connect() as conn:
                rows = (await conn.execute(text("PRAGMA table_info(models)"))).fetchall()
            cols = {row[1] for row in rows}
            assert "user_id" in cols
        finally:
            await engine.dispose()
