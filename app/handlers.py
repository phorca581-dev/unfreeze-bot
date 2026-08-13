"""Telegram command handlers. Thin: parse → call service → format."""

from __future__ import annotations

import asyncio
import logging
from typing import List

from telegram import Update
from telegram.constants import ChatAction, ParseMode
from telegram.error import NetworkError
from telegram.ext import ContextTypes

from app import formatter
from app.config import Config
from app.parser import split_tokens
from app.services import unfreeze as service

log = logging.getLogger(__name__)

HELP_TEXT = (
    "<b>unfreeze-bot</b>\n\n"
    "<code>/check &lt;門號&gt; [門號 …]</code>\n"
    "   唯讀查詢：unfreeze_at 與 self-exclusion 狀態\n\n"
    "<code>/unfreeze &lt;門號&gt; [門號 …]</code>\n"
    "   解封：清空 unfreeze_at、刪除 self-exclusion 紀錄\n\n"
    "<code>/ping</code>  確認 bot 活著（不碰資料庫）\n"
    "<code>/help</code>  顯示這則說明\n\n"
    "門號可用 <code>0721221619</code>、<code>254721221619</code>、"
    "<code>+254 721 221 619</code>，以空白或逗號分隔多筆。"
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


def _collect_phones(context: ContextTypes.DEFAULT_TYPE, cfg: Config):
    """Return (phones, error_message)."""
    phones: List[str] = split_tokens(" ".join(context.args or []))
    if not phones:
        return [], "請附上至少一個門號，例如 <code>/check 0721221619</code>"
    if len(phones) > cfg.max_phones_per_cmd:
        return [], "一次最多 {} 個門號，你給了 {} 個。".format(
            cfg.max_phones_per_cmd, len(phones)
        )
    return phones, None


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _reply(update, HELP_TEXT)


async def ping_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Liveness check that deliberately does not touch the database."""
    user = update.effective_user
    await _reply(
        update,
        "pong 🏓\nuser_id: <code>{}</code>\nchat_id: <code>{}</code>".format(
            getattr(user, "id", "?"), update.effective_chat.id
        ),
    )


async def check_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cfg: Config = context.application.bot_data["config"]
    engine = context.application.bot_data["engine"]

    phones, err = _collect_phones(context, cfg)
    if err:
        await _reply(update, err)
        return

    actor = _actor(update)
    log.info("check actor=%s phones=%s", actor, phones)
    await update.effective_chat.send_action(ChatAction.TYPING)

    batch = await asyncio.to_thread(service.check, engine, cfg, phones, actor)
    await _reply(update, formatter.format_batch(batch))


async def unfreeze_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cfg: Config = context.application.bot_data["config"]
    engine = context.application.bot_data["engine"]

    phones, err = _collect_phones(context, cfg)
    if err:
        await _reply(update, err)
        return

    actor = _actor(update)
    log.info("unfreeze requested actor=%s phones=%s", actor, phones)
    await update.effective_chat.send_action(ChatAction.TYPING)

    batch = await asyncio.to_thread(service.unfreeze, engine, cfg, phones, actor)
    await _reply(update, formatter.format_batch(batch))


async def unknown_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _reply(update, "不認得這個指令。/help 看可用指令。")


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
