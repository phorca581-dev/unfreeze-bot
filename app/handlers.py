"""Telegram message handling. Thin: parse → call service → format.

No commands. Any message from a whitelisted user is scanned for all-digit
tokens and every one of them is unfrozen.
"""

from __future__ import annotations

import asyncio
import logging

from telegram import Update
from telegram.constants import ChatAction, ParseMode
from telegram.error import NetworkError
from telegram.ext import ContextTypes

from app import formatter
from app.config import Config
from app.parser import extract_ids
from app.services import unfreeze as service

log = logging.getLogger(__name__)

HELP_NO_IDS = (
    "沒有解析到任何 id。\n\n"
    "請用空格或換行分隔，每個 id 必須是純數字，例如：\n"
    "<pre>727669645\n716801764</pre>\n"
    "id 後面接的說明文字會被忽略。"
)


def _actor(update: Update) -> str:
    user = update.effective_user
    if user is None:
        return "unknown"
    return "{}(@{})".format(user.id, user.username or "-")


async def _reply(update: Update, message: str) -> None:
    for part in formatter.chunk(message):
        await update.effective_message.reply_text(
            part, parse_mode=ParseMode.HTML, disable_web_page_preview=True
        )


async def message_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cfg: Config = context.application.bot_data["config"]
    engine = context.application.bot_data["engine"]

    message = update.effective_message
    text = message.text or message.caption or ""
    unfreeze_ids = extract_ids(text)
    actor = _actor(update)

    if not unfreeze_ids:
        log.info("no ids parsed from message by actor=%s", actor)
        await _reply(update, HELP_NO_IDS)
        return

    # A cap on one message is the last cheap guard before a write: a pasted
    # chat log full of numbers should be refused, not executed.
    if len(unfreeze_ids) > cfg.max_phones_per_cmd:
        log.warning(
            "refused oversized batch actor=%s count=%d limit=%d",
            actor, len(unfreeze_ids), cfg.max_phones_per_cmd,
        )
        await _reply(
            update,
            "一次最多 {} 個門號，這則訊息解析出 {} 個，未執行任何操作。".format(
                cfg.max_phones_per_cmd, len(unfreeze_ids)
            ),
        )
        return

    log.info("unfreeze requested actor=%s ids=%s", actor, " ".join(unfreeze_ids))
    await message.reply_chat_action(ChatAction.TYPING)

    # The database work blocks; keep it off the polling event loop.
    batch = await asyncio.to_thread(service.unfreeze, engine, cfg, unfreeze_ids, actor)
    await _reply(update, formatter.format_batch(batch))


async def log_denied(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Record a message the bot is not permitted to act on, and say nothing.

    Silence is the right response — replying would confirm the bot's presence
    to a chat that has no business with it — but silence is also impossible to
    debug, and a group's id cannot be discovered any other way. So the id
    needed to whitelist the chat is written to the log instead.
    """
    chat = update.effective_chat
    user = update.effective_user
    log.info(
        "ignored message: chat_id=%s chat_type=%s chat_title=%r user_id=%s username=%s",
        getattr(chat, "id", None), getattr(chat, "type", None),
        getattr(chat, "title", None), getattr(user, "id", None),
        getattr(user, "username", None),
    )


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Last line of defence: log the traceback, tell the user something broke."""
    # Transient connectivity blips (host asleep, DNS hiccup, Telegram 5xx) are
    # retried by PTB and recover on their own. Logging a full traceback for
    # each one buries the entries that need attention.
    if isinstance(context.error, NetworkError) and not isinstance(update, Update):
        log.warning("transient network error, will retry: %s", context.error)
        return

    log.exception("unhandled error while processing update", exc_info=context.error)
    if isinstance(update, Update) and update.effective_message is not None:
        try:
            await update.effective_message.reply_text(
                "❌ 處理時發生非預期錯誤，已記錄 log。請稍後再試。"
            )
        except Exception:  # replying can itself fail (blocked, chat gone)
            log.exception("failed to deliver error notice")
