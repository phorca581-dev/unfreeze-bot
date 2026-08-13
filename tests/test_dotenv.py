from __future__ import annotations

from app.dotenv import load_dotenv


def test_loads_values(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text(
        "# a comment\n"
        "\n"
        "BOT_TOKEN=123456:AA-token\n"
        "export ALLOWED_USER_IDS=111,222\n"
        'DB_PASSWORD="quoted secret"\n'
        "DB_NAME='gta-kenya'\n"
    )
    for key in ("BOT_TOKEN", "ALLOWED_USER_IDS", "DB_PASSWORD", "DB_NAME"):
        monkeypatch.delenv(key, raising=False)

    assert load_dotenv(str(env)) == 4
    import os

    assert os.environ["BOT_TOKEN"] == "123456:AA-token"
    assert os.environ["ALLOWED_USER_IDS"] == "111,222"
    assert os.environ["DB_PASSWORD"] == "quoted secret"
    assert os.environ["DB_NAME"] == "gta-kenya"


def test_real_environment_wins(tmp_path, monkeypatch):
    """An injected secret must not be clobbered by a stale .env on the box."""
    env = tmp_path / ".env"
    env.write_text("BOT_TOKEN=from-file\n")
    monkeypatch.setenv("BOT_TOKEN", "from-secrets-manager")

    load_dotenv(str(env))
    import os

    assert os.environ["BOT_TOKEN"] == "from-secrets-manager"


def test_missing_file_is_not_an_error(tmp_path):
    assert load_dotenv(str(tmp_path / "nope")) == 0
