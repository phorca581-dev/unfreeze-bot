from __future__ import annotations

import dataclasses

import pytest

from app.config import Config, ConfigError, load_config
from app.db.engine import build_connect_args

BASE = dict(
    bot_token="t", allowed_user_ids=frozenset({1}),
    db_host="db.example.com", db_user="u", db_password="p", db_name="gta-kenya",
)


def test_no_ssl_section_without_a_ca():
    assert "ssl" not in build_connect_args(Config(**BASE))


def test_hostname_verification_is_on_by_default():
    cfg = Config(db_ssl_ca="/certs/rds.pem", **BASE)
    assert build_connect_args(cfg)["ssl"] == {
        "ca": "/certs/rds.pem",
        "check_hostname": True,
    }


def test_hostname_verification_can_be_disabled_for_a_tunnel():
    """Through an SSH tunnel the certificate names the RDS endpoint but the
    connection dials 127.0.0.1; the CA chain is still verified."""
    cfg = Config(db_ssl_ca="/certs/rds.pem", db_ssl_check_hostname=False, **BASE)
    ssl = build_connect_args(cfg)["ssl"]
    assert ssl["check_hostname"] is False
    assert ssl["ca"] == "/certs/rds.pem"  # verification is not switched off


@pytest.mark.parametrize("raw,expected", [
    ("false", False), ("FALSE", False), ("0", False), ("no", False), ("off", False),
    ("true", True), ("1", True), ("yes", True), ("on", True),
])
def test_boolean_env_parsing(monkeypatch, raw, expected):
    for key in ("DATABASE_URL", "DB_SSL_CHECK_HOSTNAME"):
        monkeypatch.delenv(key, raising=False)
    for key, value in (
        ("BOT_TOKEN", "t"), ("ALLOWED_USER_IDS", "1"), ("DB_HOST", "h"),
        ("DB_USER", "u"), ("DB_PASSWORD", "p"), ("DB_NAME", "d"),
    ):
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("DB_SSL_CHECK_HOSTNAME", raw)

    assert load_config().db_ssl_check_hostname is expected


def test_unparseable_boolean_is_rejected(monkeypatch):
    for key, value in (
        ("BOT_TOKEN", "t"), ("ALLOWED_USER_IDS", "1"), ("DB_HOST", "h"),
        ("DB_USER", "u"), ("DB_PASSWORD", "p"), ("DB_NAME", "d"),
    ):
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("DB_SSL_CHECK_HOSTNAME", "maybe")

    with pytest.raises(ConfigError):
        load_config()


def test_tunnelled_url_keeps_the_real_database_name(monkeypatch):
    """A tunnel changes host and port only."""
    monkeypatch.setenv("BOT_TOKEN", "t")
    monkeypatch.setenv("ALLOWED_USER_IDS", "1")
    monkeypatch.setenv(
        "DATABASE_URL", "mysql+pymysql://unfreeze_bot:p@127.0.0.1:3307/gta-kenya"
    )
    cfg = load_config()
    assert (cfg.db_host, cfg.db_port, cfg.db_name) == ("127.0.0.1", 3307, "gta-kenya")
