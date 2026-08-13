"""Minimal connectivity test: python -m app.hello

Needs BOT_TOKEN and nothing else — no database, no whitelist, no config file.
Its only job is to prove the pieces that have nothing to do with business
logic actually work:

  * the token is valid
  * outbound HTTPS to api.telegram.org is allowed from wherever this runs
  * long polling receives updates and replies land back in the chat

It also prints the numeric user id of whoever talks to it, which is the value
you need for ALLOWED_USER_IDS before running the real bot (`python -m app`).

Deliberately has no write access to anything.
"""

from __future__ import annotations

import logging
import os
import sys

from telegram import Update
from telegram.error import NetworkError
from telegram.ext import Application, ApplicationBuilder, ContextTypes, MessageHandler, filters

from app.dotenv import load_dotenv
from app.logging_setup import setup_logging

log = logging.getLogger("app.hello")


async def hello(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    chat = update.effective_chat
    text = (update.effective_message.text or "").strip()

    log.info(
        "message from user_id=%s username=%s chat_id=%s chat_type=%s text=%r",
        getattr(user, "id", None),
        getattr(user, "username", None),
        getattr(chat, "id", None),
        getattr(chat, "type", None),
        text,
    )

    await update.effective_message.reply_text(
        "hello 👋\n"
        "\n"
        "your user_id: {}\n"
        "chat_id: {}\n"
        "you said: {}".format(
            getattr(user, "id", "?"), getattr(chat, "id", "?"), text or "(nothing)"
        )
    )


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Keep transient connectivity blips to one line.

    A laptop waking from sleep fails DNS for a few seconds and polling raises
    NetworkError; PTB retries and recovers on its own. Without this handler
    every such blip dumps a full traceback, which buries the events that
    actually matter.
    """
    err = context.error
    if isinstance(err, NetworkError):
        log.warning("transient network error, will retry: %s", err)
        return
    log.exception("unexpected error", exc_info=err)


async def _post_init(app: Application) -> None:
    me = await app.bot.get_me()
    log.info("connected: @%s (id=%s) — send it any message", me.username, me.id)


def main() -> int:
    load_dotenv()
    token = os.environ.get("BOT_TOKEN", "").strip()
    if not token:
        print(
            "BOT_TOKEN is not set.\n"
            "  export BOT_TOKEN=123456:AA...   or put it in .env "
            "(see .env.example)",
            file=sys.stderr,
        )
        return 2

    setup_logging(os.environ.get("LOG_LEVEL", "INFO"))

    application = ApplicationBuilder().token(token).post_init(_post_init).build()
    application.add_handler(MessageHandler(filters.ALL, hello))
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
