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
from app.config import Config, ConfigError
from app.db.engine import create_engine_from_config
from app.healthcheck import touch_heartbeat

log = logging.getLogger(__name__)

# No commands: the interface is a plain message containing phone numbers.


def build_audience_filter(cfg: Config):
    """Where the bot will act: owners in private, and specific groups.

    Built as a filter rather than checked inside the handler so that a message
    from anywhere else matches nothing at all — no reply, and no code path
    that could act on it by mistake.
    """
    clauses = []
    if cfg.owner_user_ids:
        clauses.append(
            filters.ChatType.PRIVATE & filters.User(user_id=list(cfg.owner_user_ids))
        )
    if cfg.allowed_chat_ids:
        # ChatType.GROUPS covers both group and supergroup.
        clauses.append(
            filters.ChatType.GROUPS & filters.Chat(chat_id=list(cfg.allowed_chat_ids))
        )
    if not clauses:
        raise ConfigError(
            "neither OWNER_USER_IDS nor ALLOWED_CHAT_IDS is set; "
            "the bot would ignore every message"
        )

    allowed = clauses[0]
    for clause in clauses[1:]:
        allowed = allowed | clause
    return allowed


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
            "bot online as @%s (id=%s) — private chat: %s | groups: %s",
            me.username, me.id,
            ",".join(str(i) for i in sorted(cfg.owner_user_ids)) or "nobody",
            ",".join(str(i) for i in sorted(cfg.allowed_chat_ids)) or "none",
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

    # Two independent permissions, combined with OR:
    #
    #   a private chat is allowed only for an owner
    #   a group is allowed by its chat id, and then to every member of it
    #
    # For group messages to arrive at all, BotFather's privacy mode must be
    # DISABLED (/setprivacy → Disable). With it on, a bot without commands
    # receives nothing in a group — and the change only applies to groups
    # joined afterwards, so an existing group needs the bot removed and added
    # again.
    allowed = build_audience_filter(cfg)

    application.add_handler(
        MessageHandler(allowed & (filters.TEXT | filters.CAPTION), handlers.message_handler)
    )
    # Runs in a later group, so it sees the updates the handler above refused.
    # Without it a wrong chat id is undiagnosable: the bot is silent either
    # way, and there is no other way to learn a group's id.
    application.add_handler(
        MessageHandler(~allowed, handlers.log_denied), group=1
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
