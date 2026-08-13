from __future__ import annotations

from datetime import datetime

from app import formatter
from app.models import BatchResult, PhoneResult, Status, UserRow
from app.services import unfreeze as service


def test_html_special_characters_in_user_input_are_escaped(engine, cfg):
    batch = service.check(engine, cfg, ["<b>0721221619</b>"], actor="test")
    out = formatter.format_batch(batch)
    assert "&lt;b&gt;" in out
    assert "<b>0721221619</b>" not in out


def test_unfreeze_reply_is_two_phone_number_lists(engine, cfg):
    batch = service.unfreeze(
        engine, cfg, ["0721221619", "0700000000", "0721221620"], actor="test"
    )
    out = formatter.format_batch(batch)

    assert "解封 2 筆" in out          # frozen one + already-clear one
    assert "找不到使用者 1 筆" in out
    assert "0721221619" in out
    assert "0721221620" in out
    assert "0700000000" in out
    # No per-account detail survives.
    assert "unfreeze_at" not in out
    assert "user_id" not in out


def test_invalid_tokens_count_as_no_user_found(engine, cfg):
    batch = service.unfreeze(engine, cfg, ["2026", "0721221619"], actor="test")
    out = formatter.format_batch(batch)
    assert "找不到使用者 1 筆" in out
    assert "2026" in out


def test_empty_sections_are_omitted(engine, cfg):
    out = formatter.format_batch(service.unfreeze(engine, cfg, ["0721221619"], actor="t"))
    assert "解封 1 筆" in out
    assert "找不到使用者" not in out


def test_held_back_matches_get_their_own_section(engine, cfg):
    """An ambiguous match is neither unfrozen nor missing — it must not be
    silently folded into either list."""
    from sqlalchemy import text
    from tests.conftest import FROZEN_UNTIL

    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (id, phone_number, unfreeze_at, balance, status)"
                " VALUES (5, '0721221619', :ts, 1, 'active')"
            ),
            {"ts": FROZEN_UNTIL},
        )

    out = formatter.format_batch(service.unfreeze(engine, cfg, ["0721221619"], actor="t"))
    assert "未處理 1 筆" in out
    assert "解封" not in out


def test_check_message_lists_exclusions(engine, cfg):
    out = formatter.format_batch(service.check(engine, cfg, ["0721221619"], actor="t"))
    assert "查詢結果" in out
    assert "self_exclusions: 1 筆" in out


def test_error_detail_is_rendered(engine, cfg):
    out = formatter.format_batch(service.check(engine, cfg, ["nope"], actor="t"))
    assert "門號格式無法解析" in out


def _big_batch(n: int) -> BatchResult:
    results = [
        PhoneResult(
            raw="07212216{:02d}".format(i),
            status=Status.UNFROZEN,
            phone_number="07212216{:02d}".format(i),
            user=UserRow(id=i, phone_number="07212216{:02d}".format(i), unfreeze_at=None),
            unfreeze_at_before=datetime(2027, 1, 1),
            deleted_exclusions=1,
        )
        for i in range(n)
    ]
    return BatchResult(action="unfreeze", actor="t", results=results)


def test_chunk_keeps_every_part_within_the_telegram_limit():
    message = formatter.format_batch(_big_batch(200))
    parts = formatter.chunk(message)
    assert len(parts) > 1
    assert all(len(p) <= formatter.TELEGRAM_MAX for p in parts)
    # No content is dropped.
    assert sum(len(p) for p in parts) >= len(message) - 2 * len(parts)


def test_chunk_leaves_short_messages_alone():
    assert formatter.chunk("hello") == ["hello"]


def test_plain_rendering_has_no_tags(engine, cfg):
    out = formatter.format_batch_plain(service.check(engine, cfg, ["0721221619"], actor="t"))
    assert "<b>" not in out and "<code>" not in out
