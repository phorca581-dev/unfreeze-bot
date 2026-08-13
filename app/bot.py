"""Application assembly: handlers, whitelist, heartbeat, polling.

Long polling means the container needs no inbound port and no TLS certificate.
It also means exactly one instance may run: two processes calling getUpdates on
the same token get 409 Conflict and updates are split randomly between them.
Deploy stop-then-start, never rolling.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Optional

from telegram import Update
from telegram.ext import Application, ApplicationBuilder, MessageHandler, filters

from app import handlers
from app.config import Config
from app.db.engine import create_engine_from_config
from app.healthcheck import touch_heartbeat

log = logging.getLogger(__name__)

# No commands: the interface is a plain message containing phone numbers.


async def _heartbeat_loop(cfg: Config) -> None:
    while True:
        try:
            touch_heartbeat(cfg.heartbeat_path)
        except Exception:
            log.exception("failed to write heartbeat to %s", cfg.heartbeat_path)
        await asyncio.sleep(cfg.heartbeat_interval)


def build_application(cfg: Config) -> Application:
    engine = create_engine_from_config(cfg)

    async def post_init(app: Application) -> None:
        app.bot_data["heartbeat_task"] = asyncio.create_task(_heartbeat_loop(cfg))
        # Clear any command menu a previous version registered, so typing "/"
        # no longer suggests commands that do not exist.
        await app.bot.set_my_commands([])
        me = await app.bot.get_me()
        log.info(
            "bot online as @%s (id=%s) — open to all senders, groups included",
            me.username, me.id,
        )

    async def post_shutdown(app: Application) -> None:
        task: Optional[asyncio.Task] = app.bot_data.get("heartbeat_task")
        if task is not None:
            task.cancel()
        engine.dispose()
        log.info("shutdown complete")

    application = (
        ApplicationBuilder()
        .token(cfg.bot_token)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )

    application.bot_data["config"] = cfg
    application.bot_data["engine"] = engine

    # Every text message is handled, from anyone, in private chats and groups
    # alike. There is no sender whitelist: the bot acts on whatever it is
    # given. MAX_PHONES_PER_CMD is the only limit on a single message.
    #
    # For group messages to arrive at all, BotFather's privacy mode must be
    # DISABLED (/setprivacy → Disable). With it on, a bot without commands
    # receives nothing in a group.
    application.add_handler(
        MessageHandler(filters.TEXT | filters.CAPTION, handlers.message_handler)
    )
    application.add_error_handler(handlers.error_handler)

    return application


def run(cfg: Config) -> None:
    application = build_application(cfg)
    # drop_pending_updates: after downtime, a backlog of queued messages must
    # NOT all execute at startup — every one of them is a write.
    application.run_polling(
        poll_interval=0.0,
        timeout=30,
        drop_pending_updates=True,
        allowed_updates=[Update.MESSAGE],
    )
