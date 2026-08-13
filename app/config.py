"""Configuration loaded from environment variables.

Everything the app needs comes from the process environment; nothing is read
from disk except the RDS CA bundle. Secrets (BOT_TOKEN, DB_PASSWORD) are
expected to be injected by Secrets Manager / ECS, never baked into the image.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import FrozenSet, Optional, Sequence

from sqlalchemy.engine import make_url


class ConfigError(RuntimeError):
    """Raised when a required setting is missing or malformed."""


# Only MySQL is supported; "mysql://" is accepted and normalised to the driver
# actually installed, so a URL copied from another tool still works.
_ALLOWED_DRIVERS = {"mysql", "mysql+pymysql"}


def _parse_database_url(raw: str):
    """Parse DATABASE_URL into a SQLAlchemy URL, failing loudly if unusable."""
    try:
        url = make_url(raw)
    except Exception as exc:  # ArgumentError and friends
        raise ConfigError("DATABASE_URL is not a valid connection URL: {}".format(exc))

    if url.drivername not in _ALLOWED_DRIVERS:
        raise ConfigError(
            "DATABASE_URL must use mysql:// or mysql+pymysql://, got {!r}".format(
                url.drivername
            )
        )
    url = url.set(drivername="mysql+pymysql")

    for part, label in ((url.host, "host"), (url.database, "database name"),
                        (url.username, "username")):
        if not part:
            raise ConfigError("DATABASE_URL is missing the {}".format(label))

    query = dict(url.query)
    query.setdefault("charset", "utf8mb4")
    return url.set(query=query)


def _required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ConfigError(f"missing required environment variable: {name}")
    return value


def _optional(name: str, default: str) -> str:
    value = os.environ.get(name)
    return default if value is None or not value.strip() else value.strip()


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw.strip())
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {raw!r}") from exc


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    value = raw.strip().lower()
    if value in ("1", "true", "yes", "on"):
        return True
    if value in ("0", "false", "no", "off"):
        return False
    raise ConfigError("{} must be a boolean, got {!r}".format(name, raw))


def _int_set(name: str, required: bool = True) -> FrozenSet[int]:
    raw = os.environ.get(name, "").strip()
    if not raw:
        if required:
            raise ConfigError(f"missing required environment variable: {name}")
        return frozenset()
    out = set()
    for chunk in raw.replace(";", ",").split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        try:
            out.add(int(chunk))
        except ValueError as exc:
            raise ConfigError(f"{name} contains a non-integer id: {chunk!r}") from exc
    if not out and required:
        raise ConfigError(f"{name} is empty; refusing to run an unrestricted bot")
    return frozenset(out)


@dataclass(frozen=True)
class Config:
    # --- Telegram ---
    bot_token: str
    allowed_user_ids: FrozenSet[int]
    max_phones_per_cmd: int = 10

    # --- Database ---
    # The full connection URL when DATABASE_URL is used. The discrete fields
    # below are always populated too — parsed out of the URL when there is one
    # — so logging, the CLI probe and the engine builder have one shape to
    # work with regardless of how the connection was configured.
    db_url: str = ""
    db_host: str = ""
    db_port: int = 3306
    db_user: str = ""
    db_password: str = ""
    db_name: str = ""
    db_ssl_ca: Optional[str] = None
    # Verify that the certificate's name matches the host we dialled. Must be
    # turned off when reaching RDS through an SSH tunnel or port forward: the
    # connection goes to 127.0.0.1 while the certificate names the RDS
    # endpoint. The CA chain is still verified either way — this is the
    # difference between mysql's VERIFY_IDENTITY and VERIFY_CA, not a switch
    # that disables TLS.
    db_ssl_check_hostname: bool = True
    db_pool_size: int = 3
    db_pool_recycle: int = 280
    db_connect_timeout: int = 10

    # Schema knobs. Defaults match the documented `gta-kenya` schema; they are
    # env-overridable so a staging copy with different naming still works.
    users_table: str = "users"
    exclusions_table: str = "user_self_exclusions"
    exclusions_user_column: str = "user_id"

    # --- Phone normalisation ---
    # Kenya: national significant number is 9 digits (7xxxxxxxx / 1xxxxxxxx).
    country_code: str = "254"
    nsn_length: int = 9
    # Leading digits a real subscriber number can start with. Empty = accept any.
    nsn_prefixes: Sequence[str] = ("1", "7")
    # When the stored format is confirmed, set PHONE_DB_FORMAT to one of
    # local / nsn / cc / plus to query exactly one variant instead of all four.
    db_format: str = "auto"

    # --- Runtime ---
    heartbeat_path: str = "/tmp/unfreeze-bot.heartbeat"
    heartbeat_interval: int = 15
    heartbeat_max_age: int = 90
    log_level: str = "INFO"

    def __post_init__(self) -> None:
        if self.max_phones_per_cmd < 1:
            raise ConfigError("MAX_PHONES_PER_CMD must be >= 1")
        if self.db_format not in _DB_FORMATS:
            raise ConfigError(
                f"PHONE_DB_FORMAT must be one of {sorted(_DB_FORMATS)}, got {self.db_format!r}"
            )


_DB_FORMATS = {"auto", "local", "nsn", "cc", "plus"}


def load_config(require_telegram: bool = True) -> Config:
    """Build a Config from the environment.

    `require_telegram=False` is used by the CLI, which talks to the database
    directly and needs no bot token or whitelist.
    """
    ssl_ca = os.environ.get("DB_SSL_CA", "").strip() or None

    raw_url = os.environ.get("DATABASE_URL", "").strip()
    if raw_url:
        url = _parse_database_url(raw_url)
        db_url = url.render_as_string(hide_password=False)
        db_host, db_port = url.host, url.port or 3306
        db_user, db_password = url.username, url.password or ""
        db_name = url.database
    else:
        db_url = ""
        db_host, db_port = _required("DB_HOST"), _int("DB_PORT", 3306)
        db_user, db_password = _required("DB_USER"), _required("DB_PASSWORD")
        db_name = _required("DB_NAME")

    return Config(
        bot_token=_required("BOT_TOKEN") if require_telegram else os.environ.get("BOT_TOKEN", ""),
        allowed_user_ids=_int_set("ALLOWED_USER_IDS", required=require_telegram),
        max_phones_per_cmd=_int("MAX_PHONES_PER_CMD", 10),
        db_url=db_url,
        db_host=db_host,
        db_port=db_port,
        db_user=db_user,
        db_password=db_password,
        db_name=db_name,
        db_ssl_ca=ssl_ca,
        db_ssl_check_hostname=_bool("DB_SSL_CHECK_HOSTNAME", True),
        db_pool_size=_int("DB_POOL_SIZE", 3),
        db_pool_recycle=_int("DB_POOL_RECYCLE", 280),
        db_connect_timeout=_int("DB_CONNECT_TIMEOUT", 10),
        users_table=_optional("USERS_TABLE", "users"),
        exclusions_table=_optional("EXCLUSIONS_TABLE", "user_self_exclusions"),
        exclusions_user_column=_optional("EXCLUSIONS_USER_COLUMN", "user_id"),
        country_code=_optional("PHONE_COUNTRY_CODE", "254"),
        nsn_length=_int("PHONE_NSN_LENGTH", 9),
        nsn_prefixes=tuple(
            p.strip() for p in _optional("PHONE_NSN_PREFIXES", "1,7").split(",") if p.strip()
        ),
        db_format=_optional("PHONE_DB_FORMAT", "auto").lower(),
        heartbeat_path=_optional("HEARTBEAT_PATH", "/tmp/unfreeze-bot.heartbeat"),
        heartbeat_interval=_int("HEARTBEAT_INTERVAL", 15),
        heartbeat_max_age=_int("HEARTBEAT_MAX_AGE", 90),
        log_level=_optional("LOG_LEVEL", "INFO").upper(),
    )
