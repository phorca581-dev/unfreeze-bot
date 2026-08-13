"""Telegram-free entry point.

    python -m app.cli check 0721221619
    python -m app.cli unfreeze 0721221619 0721221620
    python -m app.cli probe            # verify connectivity + grant boundaries

This is both the development harness (step 1 of the build plan: get the
business logic right against a test database before any bot exists) and the
fallback path when Telegram is unreachable.
"""

from __future__ import annotations

import argparse
import sys

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app import formatter
from app.config import ConfigError, load_config
from app.db.engine import create_engine_from_config
from app.dotenv import load_dotenv
from app.logging_setup import setup_logging
from app.parser import lookup_variants, normalize
from app.services import unfreeze as service


def _probe(engine, cfg) -> int:
    """Confirm the account can do exactly what it should, and nothing more."""
    ok = True

    def report(label: str, passed: bool, detail: str = "") -> None:
        nonlocal ok
        ok = ok and passed
        print("{} {}{}".format("PASS" if passed else "FAIL", label,
                               "  ({})".format(detail) if detail else ""))

    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        report("connect + TLS", True)
    except SQLAlchemyError as exc:
        report("connect + TLS", False, str(getattr(exc, "orig", exc))[:200])
        return 1

    with engine.connect() as conn:
        try:
            conn.execute(
                text("SELECT id, phone_number, unfreeze_at FROM `{}` LIMIT 1".format(
                    cfg.users_table))
            )
            report("SELECT allowed columns on users", True)
        except SQLAlchemyError as exc:
            report("SELECT allowed columns on users", False,
                   str(getattr(exc, "orig", exc))[:200])

        try:
            conn.execute(text("SELECT * FROM `{}` LIMIT 1".format(cfg.exclusions_table)))
            report("SELECT * on user_self_exclusions", True)
        except SQLAlchemyError as exc:
            report("SELECT * on user_self_exclusions", False,
                   str(getattr(exc, "orig", exc))[:200])

        # These MUST fail. A pass here means the grants are too wide.
        for label, sql in (
            ("users SELECT * is denied", "SELECT * FROM `{}` LIMIT 1".format(cfg.users_table)),
            ("users INSERT is denied",
             "INSERT INTO `{}` (id) VALUES (0)".format(cfg.users_table)),
            ("users DELETE is denied",
             "DELETE FROM `{}` WHERE id = -1".format(cfg.users_table)),
        ):
            try:
                with engine.connect() as probe_conn:
                    probe_conn.execute(text(sql))
                report(label, False, "statement was accepted — grants too wide")
            except SQLAlchemyError as exc:
                message = str(getattr(exc, "orig", exc))
                denied = "denied" in message.lower() or "command denied" in message.lower()
                report(label, denied, "" if denied else message[:200])

    return 0 if ok else 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="app.cli", description="unfreeze-bot CLI")
    parser.add_argument("--log-level", default=None)
    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser("check", help="read-only status lookup")
    p_check.add_argument("phones", nargs="+")

    p_unfreeze = sub.add_parser("unfreeze", help="clear unfreeze_at + self-exclusions")
    p_unfreeze.add_argument("phones", nargs="+")
    p_unfreeze.add_argument("--yes", action="store_true", help="skip the confirmation prompt")

    p_norm = sub.add_parser("normalize", help="show how a number is parsed (no DB access)")
    p_norm.add_argument("phones", nargs="+")

    sub.add_parser("probe", help="verify DB connectivity and grant boundaries")

    args = parser.parse_args(argv)
    load_dotenv()

    try:
        cfg = load_config(require_telegram=False)
    except ConfigError as exc:
        if args.command == "normalize":
            cfg = None
        else:
            print("configuration error: {}".format(exc), file=sys.stderr)
            return 2

    setup_logging(args.log_level or (cfg.log_level if cfg else "INFO"))

    if args.command == "normalize":
        cc = cfg.country_code if cfg else "254"
        length = cfg.nsn_length if cfg else 9
        fmt = cfg.db_format if cfg else "auto"
        prefixes = cfg.nsn_prefixes if cfg else ("1", "7")
        for raw in args.phones:
            nsn = normalize(raw, cc, length, prefixes)
            if nsn is None:
                print("{:>18}  -> INVALID".format(raw))
            else:
                print("{:>18}  -> {}  lookup: {}".format(
                    raw, nsn, ", ".join(lookup_variants(nsn, cc, fmt))))
        return 0

    engine = create_engine_from_config(cfg)
    try:
        if args.command == "probe":
            return _probe(engine, cfg)

        if args.command == "check":
            batch = service.check(engine, cfg, args.phones, actor="cli")
        else:
            if not args.yes:
                print("About to UNFREEZE: {}".format(", ".join(args.phones)))
                if input("Type 'yes' to proceed: ").strip().lower() != "yes":
                    print("aborted")
                    return 1
            batch = service.unfreeze(engine, cfg, args.phones, actor="cli")

        print(formatter.format_batch_plain(batch))
        return 1 if batch.failed_count else 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
