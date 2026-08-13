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
from app.config import Config, ConfigError
from app.db.engine import create_engine_from_config
from app.healthcheck import touch_heartbeat

log = logging.getLogger(__name__)

# The command a group message must start with. In a private chat with an
# owner a bare list of numbers is enough; in a group the intent has to be
# explicit, because everything else said there is ordinary conversation.
UNFREEZE_COMMAND = "unfreeze"

COMMANDS = [BotCommand(UNFREEZE_COMMAND, "解封門號，例如 /unfreeze 727669645 716801764")]


def build_audience_filters(cfg: Config):
    """Where the bot will act, as (owner_private, allowed_group).

    Built as filters rather than checks inside the handler so that a message
    from anywhere else matches nothing at all — no reply, and no code path
    that could act on it by mistake.
    """
    if not cfg.owner_user_ids and not cfg.allowed_chat_ids:
        raise ConfigError(
            "neither OWNER_USER_IDS nor ALLOWED_CHAT_IDS is set; "
            "the bot would ignore every message"
        )

    owner_private = None
    if cfg.owner_user_ids:
        owner_private = (
            filters.ChatType.PRIVATE & filters.User(user_id=list(cfg.owner_user_ids))
        )

    allowed_group = None
    if cfg.allowed_chat_ids:
        # ChatType.GROUPS covers both group and supergroup.
        allowed_group = (
            filters.ChatType.GROUPS & filters.Chat(chat_id=list(cfg.allowed_chat_ids))
        )

    return owner_private, allowed_group


def build_audience_filter(cfg: Config):
    """Everywhere the bot may act, as one filter. Used to spot the messages
    that belong to nobody, so they can be logged."""
    owner_private, allowed_group = build_audience_filters(cfg)
    if owner_private is None:
        return allowed_group
    if allowed_group is None:
        return owner_private
    return owner_private | allowed_group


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
        # Publish the command so typing "/" in a group offers it. Purely a
        # client-side hint: the handler is what actually enforces anything.
        await app.bot.set_my_commands(COMMANDS)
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

    # Two audiences, each with its own way of asking:
    #
    #   private chat, owner only  — a bare list of numbers is enough
    #   whitelisted group         — must start with /unfreeze
    #
    # The group rule is not just about noise. In a group the bot sees other
    # people's conversation, and a message that merely happens to contain
    # digits — an order number, an amount, a date — must never be read as an
    # instruction. Requiring the command makes the intent explicit.
    owner_private, allowed_group = build_audience_filters(cfg)

    if allowed_group is not None:
        # CommandHandler also matches /unfreeze@BotName, which is how Telegram
        # clients write it when several bots share a group.
        application.add_handler(
            CommandHandler(
                UNFREEZE_COMMAND, handlers.message_handler, filters=allowed_group
            )
        )

    if owner_private is not None:
        application.add_handler(
            MessageHandler(
                owner_private & (filters.TEXT | filters.CAPTION),
                handlers.message_handler,
            )
        )

    # Runs in a later group, so it sees what the handlers above refused, and
    # only for private chats: someone who found the bot and messaged it
    # directly is worth a line in the log.
    #
    # Groups are not logged at all. A group the bot has been added to but that
    # is not whitelisted is simply not its business, and inside a whitelisted
    # group the handler already logs every /unfreeze it acts on. The cost is
    # that a group's chat id can no longer be read out of the log — see the
    # README for how to obtain it.
    if owner_private is not None:
        application.add_handler(
            MessageHandler(
                filters.ChatType.PRIVATE & ~owner_private, handlers.log_denied
            ),
            group=1,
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
