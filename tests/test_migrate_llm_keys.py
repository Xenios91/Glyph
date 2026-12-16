"""Tests for ``scripts/migrate_llm_keys.py``.

Covers the one-time re-encryption migration for legacy plaintext LLM API keys
(SECURITY_AUDIT.md finding 14): plaintext rows must be re-encrypted at rest,
already-encrypted rows must be left untouched (idempotency), and a missing
database must be a no-op rather than an error.
"""

import sqlite3
from typing import Any

import pytest
from app.utils.secret_cipher import ENC_PREFIX, SecretCipher
from cryptography.fernet import Fernet
from scripts.migrate_llm_keys import main


@pytest.fixture
def key() -> str:
    """A valid Fernet key for the tests."""
    return Fernet.generate_key().decode()


@pytest.fixture
def fake_settings(monkeypatch: pytest.MonkeyPatch, key: str) -> None:
    """Point ``get_secret_cipher`` at a fixed test key."""

    class _FakeSettings:
        secret_cipher_key = key

    monkeypatch.setattr("app.config.settings.get_settings", lambda: _FakeSettings())


def _make_db(db_path: Any, rows: list[tuple[int, int, str]]) -> None:
    """Create an ``llm_user_configs`` table with the given rows."""
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "CREATE TABLE llm_user_configs (id INTEGER PRIMARY KEY, user_id INTEGER, api_key TEXT)"
        )
        conn.executemany(
            "INSERT INTO llm_user_configs (id, user_id, api_key) VALUES (?, ?, ?)",
            rows,
        )
        conn.commit()
    finally:
        conn.close()


def _read_keys(db_path: Any) -> dict[int, str]:
    """Return {row_id: stored api_key} for the table."""
    conn = sqlite3.connect(db_path)
    try:
        # id is the primary key, so rows are unique and dict() is safe.
        return dict(conn.execute("SELECT id, api_key FROM llm_user_configs"))
    finally:
        conn.close()


class TestMigrateLlmKeys:
    def test_plaintext_row_is_reencrypted(
        self, tmp_path: Any, monkeypatch: pytest.MonkeyPatch, key: str, fake_settings: None
    ) -> None:
        """A plaintext key must be stored with the enc1: prefix and round-trip."""
        db_path = tmp_path / "auth.db"
        _make_db(db_path, [(1, 10, "sk-plaintext")])
        monkeypatch.setenv("GLYPH_DATA_DIR", str(tmp_path))

        main()

        stored = _read_keys(db_path)[1]
        assert stored.startswith(ENC_PREFIX)
        assert SecretCipher(key).decrypt(stored) == "sk-plaintext"

    def test_already_encrypted_row_is_skipped(
        self, tmp_path: Any, monkeypatch: pytest.MonkeyPatch, key: str, fake_settings: None
    ) -> None:
        """Idempotency: prefixed rows are never re-encrypted, even on re-run."""
        db_path = tmp_path / "auth.db"
        token = SecretCipher(key).encrypt("sk-original")
        _make_db(db_path, [(1, 10, token)])
        monkeypatch.setenv("GLYPH_DATA_DIR", str(tmp_path))

        main()
        after_first = _read_keys(db_path)[1]
        main()
        after_second = _read_keys(db_path)[1]

        assert after_first == token
        assert after_second == token

    def test_empty_key_is_skipped(
        self, tmp_path: Any, monkeypatch: pytest.MonkeyPatch, fake_settings: None
    ) -> None:
        """Rows with an empty key are left untouched."""
        db_path = tmp_path / "auth.db"
        _make_db(db_path, [(1, 10, "")])
        monkeypatch.setenv("GLYPH_DATA_DIR", str(tmp_path))

        main()

        assert _read_keys(db_path)[1] == ""

    def test_missing_database_is_noop(
        self, tmp_path: Any, monkeypatch: pytest.MonkeyPatch, fake_settings: None
    ) -> None:
        """A missing auth database must not raise and must not create one."""
        monkeypatch.setenv("GLYPH_DATA_DIR", str(tmp_path / "no-such-dir"))

        main()  # must not raise

        assert not (tmp_path / "no-such-dir" / "auth.db").exists()

    def test_mixed_rows_only_plaintext_updated(
        self, tmp_path: Any, monkeypatch: pytest.MonkeyPatch, key: str, fake_settings: None
    ) -> None:
        """In a mixed table, only the plaintext rows are rewritten."""
        db_path = tmp_path / "auth.db"
        encrypted = SecretCipher(key).encrypt("sk-enc")
        _make_db(db_path, [(1, 10, encrypted), (2, 11, "sk-plain"), (3, 12, "")])
        monkeypatch.setenv("GLYPH_DATA_DIR", str(tmp_path))

        main()

        keys = _read_keys(db_path)
        assert keys[1] == encrypted
        assert keys[2].startswith(ENC_PREFIX)
        assert SecretCipher(key).decrypt(keys[2]) == "sk-plain"
        assert keys[3] == ""
