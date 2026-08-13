"""Engine construction. Synchronous PyMySQL; callers wrap in asyncio.to_thread."""

from __future__ import annotations

import logging
from typing import Any, Dict

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine, URL, make_url

from app.config import Config

log = logging.getLogger(__name__)


def build_url(cfg: Config) -> URL:
    if cfg.db_url:
        return make_url(cfg.db_url)
    return URL.create(
        drivername="mysql+pymysql",
        username=cfg.db_user,
        password=cfg.db_password,
        host=cfg.db_host,
        port=cfg.db_port,
        database=cfg.db_name,
        query={"charset": "utf8mb4"},
    )


def build_connect_args(cfg: Config) -> Dict[str, Any]:
    args: Dict[str, Any] = {"connect_timeout": cfg.db_connect_timeout}
    if cfg.db_ssl_ca:
        # REQUIRE SSL on the account means the handshake must succeed; passing
        # the RDS CA bundle also gets us actual certificate verification rather
        # than opportunistic encryption.
        #
        # PyMySQL turns hostname checking on as soon as a CA is supplied, so
        # this has to be stated explicitly to survive a tunnelled connection.
        args["ssl"] = {
            "ca": cfg.db_ssl_ca,
            "check_hostname": cfg.db_ssl_check_hostname,
        }
    return args


def create_engine_from_config(cfg: Config) -> Engine:
    engine = create_engine(
        build_url(cfg),
        pool_size=cfg.db_pool_size,
        max_overflow=0,
        pool_pre_ping=True,       # RDS drops idle connections without warning
        pool_recycle=cfg.db_pool_recycle,
        future=True,
        connect_args=build_connect_args(cfg),
    )
    log.info(
        "db engine created host=%s port=%s db=%s user=%s ssl=%s verify_hostname=%s",
        cfg.db_host, cfg.db_port, cfg.db_name, cfg.db_user,
        bool(cfg.db_ssl_ca), cfg.db_ssl_check_hostname,
    )
    return engine
