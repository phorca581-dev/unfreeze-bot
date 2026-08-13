"""A failure must always come back as a reportable result, never as a raise.

The bot answers a person who is waiting; an exception escaping the handler
leaves them with silence, which reads as "the bot is broken" rather than
"this specific thing went wrong".
"""

from __future__ import annotations

import pytest

from app import formatter
from app.config import ConfigError, load_config
from app.db import queries
from app.models import Status
from app.services import unfreeze as service

ENV = {
    "BOT_TOKEN": "t", "DB_HOST": "h",
    "DB_USER": "u", "DB_PASSWORD": "p", "DB_NAME": "d",
}


def _base_env(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    for key, value in ENV.items():
        monkeypatch.setenv(key, value)


class TestSslCaPath:
    """A CA path that is valid on the host but absent in the container was a
    FileNotFoundError raised mid-request, from deep inside the ssl module."""

    def test_missing_ca_file_is_rejected_at_startup(self, monkeypatch):
        _base_env(monkeypatch)
        monkeypatch.setenv("DB_SSL_CA", "/Users/someone/global-bundle.pem")

        with pytest.raises(ConfigError) as exc:
            load_config()

        # The message must name the path — the underlying OSError does not.
        assert "/Users/someone/global-bundle.pem" in str(exc.value)

    def test_existing_ca_file_is_accepted(self, monkeypatch, tmp_path):
        ca = tmp_path / "bundle.pem"
        ca.write_text("-----BEGIN CERTIFICATE-----\n")
        _base_env(monkeypatch)
        monkeypatch.setenv("DB_SSL_CA", str(ca))

        assert load_config().db_ssl_ca == str(ca)

    def test_unset_ca_is_still_allowed(self, monkeypatch):
        _base_env(monkeypatch)
        monkeypatch.delenv("DB_SSL_CA", raising=False)

        assert load_config().db_ssl_ca is None


class TestLookupNeverRaises:
    @pytest.mark.parametrize(
        "exc",
        [
            FileNotFoundError(2, "No such file or directory"),
            OSError("socket blew up"),
            RuntimeError("something nobody predicted"),
        ],
    )
    def test_non_database_exceptions_become_error_results(self, engine, cfg, monkeypatch, exc):
        def boom(conn, cfg_, variants):
            raise exc

        monkeypatch.setattr(queries, "find_users_by_phone", boom)

        batch = service.lookup(engine, cfg, ["0721221619"], actor="t")
        assert batch.results[0].status is Status.ERROR
        assert batch.results[0].detail

    def test_the_failure_reaches_the_reply(self, engine, cfg, monkeypatch):
        def boom(conn, cfg_, variants):
            raise FileNotFoundError(2, "No such file or directory")

        monkeypatch.setattr(queries, "find_users_by_phone", boom)

        batch = service.unfreeze(engine, cfg, ["0721221619"], actor="t")
        out = formatter.format_batch(batch)
        assert "未處理" in out
        assert "0721221619" in out


class TestUnfreezeNeverRaises:
    def test_non_database_exception_rolls_back_and_reports(self, engine, cfg, monkeypatch):
        def boom(conn, cfg_, user_ids):
            raise RuntimeError("unexpected")

        monkeypatch.setattr(queries, "delete_exclusions_for_users", boom)

        batch = service.unfreeze(engine, cfg, ["0721221619"], actor="t")
        assert batch.results[0].status is Status.ERROR
        assert batch.rows_updated == 0
