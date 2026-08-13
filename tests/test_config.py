from __future__ import annotations

import pytest

from app.config import Config, ConfigError, load_config

BASE_ENV = {
    "BOT_TOKEN": "123:abc",
    "ALLOWED_USER_IDS": "111, 222;333",
    "DB_HOST": "db.example.com",
    "DB_USER": "unfreeze_bot",
    "DB_PASSWORD": "secret",
    "DB_NAME": "gta-kenya",
}


def _env(monkeypatch, **overrides):
    for key in list(BASE_ENV) + [
        "MAX_PHONES_PER_CMD", "PHONE_DB_FORMAT", "DB_SSL_CA", "DB_PORT",
        "EXCLUSIONS_USER_COLUMN", "DATABASE_URL",
    ]:
        monkeypatch.delenv(key, raising=False)
    for key, value in dict(BASE_ENV, **overrides).items():
        if value is not None:
            monkeypatch.setenv(key, value)


def test_load_config_parses_whitelist(monkeypatch):
    _env(monkeypatch)
    cfg = load_config()
    assert cfg.allowed_user_ids == frozenset({111, 222, 333})
    assert cfg.db_port == 3306
    assert cfg.db_format == "auto"


def test_missing_token_is_fatal(monkeypatch):
    _env(monkeypatch, BOT_TOKEN=None)
    with pytest.raises(ConfigError):
        load_config()


def test_empty_whitelist_is_refused(monkeypatch):
    """An unrestricted bot with UPDATE rights on production must not start."""
    _env(monkeypatch, ALLOWED_USER_IDS="")
    with pytest.raises(ConfigError):
        load_config()


def test_cli_mode_does_not_require_telegram_settings(monkeypatch):
    _env(monkeypatch, BOT_TOKEN=None, ALLOWED_USER_IDS=None)
    cfg = load_config(require_telegram=False)
    assert cfg.allowed_user_ids == frozenset()


def test_non_integer_user_id_is_rejected(monkeypatch):
    _env(monkeypatch, ALLOWED_USER_IDS="111,@johnny")
    with pytest.raises(ConfigError):
        load_config()


def test_unknown_phone_format_is_rejected(monkeypatch):
    _env(monkeypatch, PHONE_DB_FORMAT="e164")
    with pytest.raises(ConfigError):
        load_config()


class TestDatabaseUrl:
    """DATABASE_URL carries endpoint, credentials and database in one value."""

    URL = "mysql+pymysql://unfreeze_bot:s3cret@db.example.com:3306/gta-kenya"

    def test_url_supplies_every_connection_field(self, monkeypatch):
        _env(monkeypatch, DB_HOST=None, DB_USER=None, DB_PASSWORD=None, DB_NAME=None)
        monkeypatch.setenv("DATABASE_URL", self.URL)

        cfg = load_config()
        assert cfg.db_host == "db.example.com"
        assert cfg.db_port == 3306
        assert cfg.db_user == "unfreeze_bot"
        assert cfg.db_password == "s3cret"
        assert cfg.db_name == "gta-kenya"

    def test_url_wins_over_the_discrete_variables(self, monkeypatch):
        _env(monkeypatch)  # DB_HOST etc. all set to the BASE_ENV values
        monkeypatch.setenv("DATABASE_URL", self.URL)
        assert load_config().db_host == "db.example.com"

    def test_engine_url_round_trips(self, monkeypatch):
        from app.db.engine import build_url

        _env(monkeypatch)
        monkeypatch.setenv("DATABASE_URL", self.URL)
        url = build_url(load_config())

        assert url.drivername == "mysql+pymysql"
        assert url.host == "db.example.com"
        assert url.database == "gta-kenya"
        assert url.query.get("charset") == "utf8mb4"

    def test_password_is_not_exposed_when_rendered_for_logs(self, monkeypatch):
        from app.db.engine import build_url

        _env(monkeypatch)
        monkeypatch.setenv("DATABASE_URL", self.URL)
        rendered = build_url(load_config()).render_as_string(hide_password=True)
        assert "s3cret" not in rendered

    def test_percent_encoded_password_is_decoded(self, monkeypatch):
        """A password containing @ : / # must be percent-encoded in a URL."""
        _env(monkeypatch)
        monkeypatch.setenv(
            "DATABASE_URL",
            "mysql+pymysql://unfreeze_bot:p%40ss%2Fw%23rd@db.example.com/gta-kenya",
        )
        assert load_config().db_password == "p@ss/w#rd"

    def test_bare_mysql_scheme_is_normalised_to_the_installed_driver(self, monkeypatch):
        _env(monkeypatch)
        monkeypatch.setenv("DATABASE_URL", "mysql://u:p@db.example.com/gta-kenya")
        from app.db.engine import build_url

        assert build_url(load_config()).drivername == "mysql+pymysql"

    def test_port_defaults_when_absent(self, monkeypatch):
        _env(monkeypatch)
        monkeypatch.setenv("DATABASE_URL", "mysql://u:p@db.example.com/gta-kenya")
        assert load_config().db_port == 3306

    @pytest.mark.parametrize(
        "bad,reason",
        [
            ("postgresql://u:p@h/db", "wrong engine"),
            ("mysql+pymysql://u:p@/gta-kenya", "no host"),
            ("mysql+pymysql://u:p@db.example.com", "no database"),
            ("mysql+pymysql://db.example.com/gta-kenya", "no username"),
            ("not a url at all", "unparseable"),
        ],
    )
    def test_malformed_url_fails_at_startup(self, monkeypatch, bad, reason):
        _env(monkeypatch)
        monkeypatch.setenv("DATABASE_URL", bad)
        with pytest.raises(ConfigError):
            load_config()


def test_bad_identifier_cannot_reach_sql(monkeypatch):
    from app.db.queries import _ident

    with pytest.raises(ValueError):
        _ident("users; DROP TABLE users", "users table")
    assert _ident("users", "users table") == "`users`"
