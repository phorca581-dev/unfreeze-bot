"""Entry point: python -m app"""

from __future__ import annotations

import logging
import sys

from app.bot import run
from app.config import ConfigError, load_config
from app.dotenv import load_dotenv
from app.logging_setup import setup_logging


def main() -> int:
    load_dotenv()
    try:
        cfg = load_config(require_telegram=True)
    except ConfigError as exc:
        print("configuration error: {}".format(exc), file=sys.stderr)
        return 2

    setup_logging(cfg.log_level)
    log = logging.getLogger("app")
    log.info(
        "starting unfreeze-bot: db=%s@%s/%s allowed_users=%d max_phones=%d phone_format=%s",
        cfg.db_user, cfg.db_host, cfg.db_name,
        len(cfg.allowed_user_ids), cfg.max_phones_per_cmd, cfg.db_format,
    )
    run(cfg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
