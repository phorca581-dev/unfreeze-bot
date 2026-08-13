"""Parse-only bot: python -m app.parse_only

No commands. Any message is scanned for all-digit tokens, and the bot replies
with the ids it extracted. It performs **no database operation whatsoever** —
this stage exists to agree on the input format before anything can be written.

Needs BOT_TOKEN and nothing else.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from html import escape
from typing import Optional

from telegram import Update
from telegram.constants import ParseMode
from telegram.error import NetworkError
from telegram.ext import Application, ApplicationBuilder, ContextTypes, MessageHandler, filters

from app.dotenv import load_dotenv
from app.healthcheck import touch_heartbeat
from app.logging_setup import setup_logging
from app.parser import extract_ids

log = logging.getLogger("app.parse_only")

# Telegram caps a message at 4096 characters; a very long paste could exceed
# that once echoed back, so the reply lists at most this many ids in full.
MAX_LISTED = 100


def build_reply(unfreeze_ids) -> str:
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
    out += "\n\n<i>未執行任何資料庫操作</i>"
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

    await message.reply_text(
        build_reply(unfreeze_ids), parse_mode=ParseMode.HTML, disable_web_page_preview=True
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

    application = (
        ApplicationBuilder()
        .token(token)
        .post_init(_post_init)
        .post_shutdown(_post_shutdown)
        .build()
    )
    # No CommandHandler at all: every message goes through the same parser,
    # including one that happens to start with "/".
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
