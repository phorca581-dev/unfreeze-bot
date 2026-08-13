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

from telegram import BotCommand, Update
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CommandHandler,
    MessageHandler,
    filters,
)

from app import handlers
from app.config import Config
from app.db.engine import create_engine_from_config
from app.healthcheck import touch_heartbeat

log = logging.getLogger(__name__)

COMMANDS = [
    BotCommand("check", "查詢門號凍結狀態（唯讀）"),
    BotCommand("unfreeze", "解封門號"),
    BotCommand("ping", "確認 bot 活著"),
    BotCommand("help", "顯示說明"),
]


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
        await app.bot.set_my_commands(COMMANDS)
        me = await app.bot.get_me()
        log.info("bot online as @%s (id=%s)", me.username, me.id)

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

    # Whitelist is applied at the handler level, so a message from anyone else
    # matches nothing and is silently dropped — no reply, no log spam.
    allowed = filters.User(user_id=list(cfg.allowed_user_ids)) & filters.ChatType.PRIVATE

    application.add_handler(CommandHandler("start", handlers.help_command, filters=allowed))
    application.add_handler(CommandHandler("help", handlers.help_command, filters=allowed))
    application.add_handler(CommandHandler("ping", handlers.ping_command, filters=allowed))
    application.add_handler(CommandHandler("check", handlers.check_command, filters=allowed))
    application.add_handler(
        CommandHandler("unfreeze", handlers.unfreeze_command, filters=allowed)
    )
    application.add_handler(
        MessageHandler(allowed & filters.COMMAND, handlers.unknown_command)
    )
    application.add_error_handler(handlers.error_handler)

    return application


def run(cfg: Config) -> None:
    application = build_application(cfg)
    # drop_pending_updates: after downtime, a backlog of queued /unfreeze
    # commands must NOT all execute at startup.
    application.run_polling(
        poll_interval=0.0,
        timeout=30,
        drop_pending_updates=True,
        allowed_updates=[Update.MESSAGE],
    )
