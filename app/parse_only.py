"""Parse-only bot: python -m app.parse_only

No commands. Any message is scanned for all-digit tokens, and the bot replies
with the ids it extracted. When at least one id is found it looks each one up
and reports whether a user row exists for it.

**Read-only.** A single SELECT per message; nothing is ever written. This
stage exists to agree on the input format and confirm the numbers resolve to
real accounts before any write path is enabled.

BOT_TOKEN is required. Database settings are optional: without them the bot
still runs and the reply says the database is not configured.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from html import escape
from typing import Optional

from telegram import Update
from telegram.constants import ChatAction, ParseMode
from telegram.error import NetworkError
from telegram.ext import Application, ApplicationBuilder, ContextTypes, MessageHandler, filters

from app.config import ConfigError, load_config
from app.db.engine import create_engine_from_config
from app.dotenv import load_dotenv
from app.healthcheck import touch_heartbeat
from app.logging_setup import setup_logging
from app.models import BatchResult, Status
from app.parser import extract_ids
from app.services import unfreeze as service

log = logging.getLogger("app.parse_only")

# Telegram caps a message at 4096 characters; a very long paste could exceed
# that once echoed back, so the reply lists at most this many ids in full.
MAX_LISTED = 100


_ICON = {
    Status.FOUND: "✅",
    Status.NOT_FOUND: "❌",
    Status.AMBIGUOUS: "⚠️",
    Status.INVALID: "⚠️",
    Status.ERROR: "🔥",
}

_LABEL = {
    Status.NOT_FOUND: "查無使用者",
    Status.AMBIGUOUS: "對應到多筆使用者",
    Status.INVALID: "格式無效，未查詢",
    Status.ERROR: "查詢失敗",
}


def build_lookup_section(batch: Optional[BatchResult], config_error: Optional[str]) -> str:
    """One line per phone number: was a user found?"""
    if config_error is not None:
        return "🗄 <b>資料庫未設定</b>\n<i>{}</i>".format(escape(config_error))
    if batch is None:
        return ""

    lines = []
    for res in batch.results[:MAX_LISTED]:
        icon = _ICON.get(res.status, "•")
        if res.status is Status.FOUND and res.user is not None:
            lines.append(
                "{} <code>{}</code> → user_id <code>{}</code>（db: <code>{}</code>）".format(
                    icon, escape(res.raw), res.user.id, escape(res.user.phone_number)
                )
            )
        else:
            line = "{} <code>{}</code> → {}".format(
                icon, escape(res.raw), _LABEL.get(res.status, res.status.value)
            )
            if res.status in (Status.AMBIGUOUS, Status.ERROR) and res.detail:
                line += "\n    <i>{}</i>".format(escape(res.detail))
            lines.append(line)

    found = sum(1 for r in batch.results if r.status is Status.FOUND)
    missing = sum(1 for r in batch.results if r.status is Status.NOT_FOUND)
    summary = "查詢 {} 筆・找到 {}・查無 {}（{} ms）".format(
        len(batch.results), found, missing, batch.duration_ms
    )
    return "🗄 <b>{}</b>\n\n{}".format(summary, "\n".join(lines))


def build_reply(
    unfreeze_ids,
    batch: Optional[BatchResult] = None,
    config_error: Optional[str] = None,
) -> str:
    if not unfreeze_ids:
        return (
            "沒有解析到任何 id。\n\n"
            "請用空格或換行分隔，每個 id 必須是純數字，例如：\n"
            "<pre>727669645\n716801764</pre>"
        )

    listed = unfreeze_ids[:MAX_LISTED]
    body = "\n".join("<code>{}</code>".format(escape(i)) for i in listed)
    out = "解析出 <b>{}</b> 個 unfreeze_id：\n\n{}".format(len(unfreeze_ids), body)
    if len(unfreeze_ids) > MAX_LISTED:
        out += "\n\n…另有 {} 個未列出".format(len(unfreeze_ids) - MAX_LISTED)

    section = build_lookup_section(batch, config_error)
    if section:
        out += "\n\n" + section

    out += "\n\n<i>唯讀查詢，未修改任何資料</i>"
    return out


async def on_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    text = message.text or message.caption or ""
    user = update.effective_user

    unfreeze_ids = extract_ids(text)

    log.info(
        "user_id=%s parsed %d ids: %s",
        getattr(user, "id", None), len(unfreeze_ids), " ".join(unfreeze_ids) or "-",
    )

    batch = None
    config_error = context.application.bot_data.get("db_config_error")
    cfg = context.application.bot_data.get("db_config")
    engine = context.application.bot_data.get("db_engine")

    # Query only once something was actually parsed, and never when the reply
    # would be the "nothing found" help text.
    if unfreeze_ids and engine is not None:
        await message.reply_chat_action(ChatAction.TYPING)
        # The query blocks on a socket; keep it off the polling event loop.
        batch = await asyncio.to_thread(
            service.lookup, engine, cfg, unfreeze_ids, str(getattr(user, "id", "?"))
        )

    await message.reply_text(
        build_reply(unfreeze_ids, batch, config_error if unfreeze_ids else None),
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    err = context.error
    if isinstance(err, NetworkError):
        log.warning("transient network error, will retry: %s", err)
        return
    log.exception("unexpected error", exc_info=err)


async def _heartbeat_loop() -> None:
    """Refresh the file the container HEALTHCHECK stats. There is no port to
    probe, so the age of this file is what liveness means."""
    path = os.environ.get("HEARTBEAT_PATH", "/tmp/unfreeze-bot.heartbeat")
    try:
        interval = int(os.environ.get("HEARTBEAT_INTERVAL", "15"))
    except ValueError:
        interval = 15
    while True:
        try:
            touch_heartbeat(path)
        except Exception:
            log.exception("failed to write heartbeat to %s", path)
        await asyncio.sleep(interval)


def resolve_db_config():
    """Return (config, error_message). Database settings are optional here —
    the bot still runs without them and says so in the reply."""
    try:
        return load_config(require_telegram=False), None
    except ConfigError as exc:
        return None, str(exc)


async def _post_init(app: Application) -> None:
    app.bot_data["heartbeat_task"] = asyncio.create_task(_heartbeat_loop())
    # Drop any command menu previously registered by the command-based bot, so
    # typing "/" in the client no longer suggests anything.
    await app.bot.set_my_commands([])
    me = await app.bot.get_me()
    log.info("connected: @%s (id=%s) — commands cleared, parse-only mode", me.username, me.id)


async def _post_shutdown(app: Application) -> None:
    task: Optional[asyncio.Task] = app.bot_data.get("heartbeat_task")
    if task is not None:
        task.cancel()
    engine = app.bot_data.get("db_engine")
    if engine is not None:
        engine.dispose()


def main() -> int:
    load_dotenv()
    token = os.environ.get("BOT_TOKEN", "").strip()
    if not token:
        print(
            "BOT_TOKEN is not set.\n"
            "  export BOT_TOKEN=123456:AA...   or put it in .env (see .env.example)",
            file=sys.stderr,
        )
        return 2

    setup_logging(os.environ.get("LOG_LEVEL", "INFO"))

    cfg, config_error = resolve_db_config()
    engine = None
    if cfg is None:
        log.warning("database not configured, lookups disabled: %s", config_error)
    else:
        engine = create_engine_from_config(cfg)
        log.info(
            "database configured: %s:%s db=%s user=%s (read-only lookups)",
            cfg.db_host, cfg.db_port, cfg.db_name, cfg.db_user,
        )

    application = (
        ApplicationBuilder()
        .token(token)
        .post_init(_post_init)
        .post_shutdown(_post_shutdown)
        .build()
    )
    # No CommandHandler at all: every message goes through the same parser,
    # including one that happens to start with "/".
    application.bot_data["db_config"] = cfg
    application.bot_data["db_config_error"] = config_error
    application.bot_data["db_engine"] = engine
    application.add_handler(MessageHandler(filters.TEXT | filters.CAPTION, on_message))
    application.add_error_handler(on_error)

    application.run_polling(
        poll_interval=0.0,
        timeout=30,
        drop_pending_updates=True,
        allowed_updates=[Update.MESSAGE],
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
