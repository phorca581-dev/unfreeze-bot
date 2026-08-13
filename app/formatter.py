"""Render BatchResult into Telegram HTML (and plain text for the CLI)."""

from __future__ import annotations

from datetime import datetime
from html import escape
from typing import Any, Dict, List, Optional

from app.models import BatchResult, PhoneResult, Status

# Telegram rejects messages longer than 4096 characters.
TELEGRAM_MAX = 4096

_ICONS = {
    Status.UNFROZEN: "✅",
    Status.ALREADY_CLEAR: "☑️",
    Status.FROZEN: "🧊",
    Status.NOT_FOUND: "❓",
    Status.AMBIGUOUS: "⚠️",
    Status.INVALID: "⚠️",
    Status.ERROR: "❌",
}

_HEADLINES = {
    Status.UNFROZEN: "已解封",
    Status.ALREADY_CLEAR: "本來就沒有凍結",
    Status.FROZEN: "目前凍結中",
    Status.NOT_FOUND: "查無此門號",
    Status.AMBIGUOUS: "對應到多筆帳號，未動作",
    Status.INVALID: "門號格式無法解析",
    Status.ERROR: "資料庫錯誤",
}

# Columns worth showing from a user_self_exclusions row; anything else in the
# row is summarised as a count so the message stays readable.
_EXCLUSION_FIELDS = ("id", "type", "reason", "starts_at", "ends_at", "created_at")


def _fmt_dt(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    return str(value)


def _fmt_exclusion(row: Dict[str, Any]) -> str:
    parts = [
        "{}={}".format(k, _fmt_dt(row[k])) for k in _EXCLUSION_FIELDS if k in row
    ]
    if not parts:  # unknown schema — fall back to the whole row
        parts = ["{}={}".format(k, _fmt_dt(v)) for k, v in list(row.items())[:6]]
    return ", ".join(parts)


def format_result(res: PhoneResult, action: str) -> str:
    icon = _ICONS.get(res.status, "•")
    label = escape(res.raw)
    lines = ["{} <b>{}</b> — {}".format(icon, label, _HEADLINES[res.status])]

    if res.user is not None:
        lines.append(
            "   user_id=<code>{}</code>  db_phone=<code>{}</code>".format(
                res.user.id, escape(res.user.phone_number)
            )
        )

    if res.status in (Status.FROZEN, Status.ALREADY_CLEAR) and action == "check":
        lines.append("   unfreeze_at: <code>{}</code>".format(_fmt_dt(res.unfreeze_at_before)))
        if res.exclusions_before:
            lines.append("   self_exclusions: {} 筆".format(len(res.exclusions_before)))
            for row in res.exclusions_before[:3]:
                lines.append("     • <code>{}</code>".format(escape(_fmt_exclusion(row))))
            if len(res.exclusions_before) > 3:
                lines.append("     • …還有 {} 筆".format(len(res.exclusions_before) - 3))
        else:
            lines.append("   self_exclusions: 0 筆")

    if action == "unfreeze" and res.status in (Status.UNFROZEN, Status.ALREADY_CLEAR):
        # No after-snapshot is taken, so this reports the value the lookup saw
        # rather than claiming a verified end state.
        lines.append("   原 unfreeze_at: <code>{}</code>".format(_fmt_dt(res.unfreeze_at_before)))

    if res.detail:
        lines.append("   <i>{}</i>".format(escape(res.detail)))

    return "\n".join(lines)


def _phone_list(results) -> str:
    return "\n".join("<code>{}</code>".format(escape(r.raw)) for r in results)


def format_unfreeze(batch: BatchResult) -> str:
    """Two lists of phone numbers: the ones unfrozen, and the ones with no user.

    A phone number is "unfrozen" if a row was found in `users` — whether or not
    it was actually frozen at the time. Everything that resolved to no user at
    all, including tokens that are not usable phone numbers, is a miss.

    Tokens that were found but deliberately *not* written (an ambiguous match,
    or a failed batch) get a third section, shown only when it is non-empty.
    Folding them into either list above would misreport them.
    """
    unfrozen = [r for r in batch.results if r.status in (Status.UNFROZEN, Status.ALREADY_CLEAR)]
    missing = [r for r in batch.results if r.status in (Status.NOT_FOUND, Status.INVALID)]
    held = [r for r in batch.results if r.status in (Status.AMBIGUOUS, Status.ERROR)]

    sections = []
    if unfrozen:
        sections.append("🔓 <b>解封 {} 筆</b>\n{}".format(len(unfrozen), _phone_list(unfrozen)))
    if missing:
        sections.append(
            "❓ <b>找不到使用者 {} 筆</b>\n{}".format(len(missing), _phone_list(missing))
        )
    if held:
        sections.append(
            "⚠️ <b>未處理 {} 筆</b>\n{}".format(len(held), _phone_list(held))
        )
    if not sections:
        return "沒有可處理的門號。"
    return "\n\n".join(sections)


def format_batch(batch: BatchResult) -> str:
    if batch.action == "unfreeze":
        return format_unfreeze(batch)

    header = ["🔎 <b>查詢結果</b>"]
    body = "\n\n".join(format_result(r, batch.action) for r in batch.results)
    footer = "<i>{} ms</i>".format(batch.duration_ms)
    return "\n".join(header) + "\n\n" + body + "\n\n" + footer


def chunk(message: str, limit: int = TELEGRAM_MAX) -> List[str]:
    """Split on blank lines so no HTML tag is ever cut in half."""
    if len(message) <= limit:
        return [message]
    chunks: List[str] = []
    current = ""
    for block in message.split("\n\n"):
        candidate = block if not current else current + "\n\n" + block
        if len(candidate) <= limit:
            current = candidate
            continue
        if current:
            chunks.append(current)
        # A single block over the limit is hard-split as a last resort.
        while len(block) > limit:
            chunks.append(block[:limit])
            block = block[limit:]
        current = block
    if current:
        chunks.append(current)
    return chunks


def format_batch_plain(batch: BatchResult) -> str:
    """Tag-free rendering for the CLI and for logs."""
    import re

    return re.sub(r"</?(b|i|code|pre)>", "", format_batch(batch))
