"""A full 100-number message is 10x the batch the code was first written for.

Two things scale with it: the IN clause of the single SELECT, and the length
of the reply, which Telegram caps at 4096 characters per message.
"""

from __future__ import annotations

import pytest
from sqlalchemy import event, text

from app import formatter
from app.models import Status
from app.services import unfreeze as service

BATCH = 100


@pytest.fixture
def many_users(engine):
    """100 frozen accounts, each with one self-exclusion row."""
    rows = []
    exclusions = []
    for i in range(BATCH):
        uid = 1000 + i
        rows.append("({}, '7{:08d}', '2027-01-01 12:00:00', 1, 'active')".format(uid, i))
        exclusions.append("({}, {}, 'self', '2026-01-01 00:00:00')".format(5000 + i, uid))
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO users (id, phone_number, unfreeze_at, balance, status) VALUES "
            + ",".join(rows)))
        conn.execute(text(
            "INSERT INTO user_self_exclusions (id, user_id, reason, created_at) VALUES "
            + ",".join(exclusions)))
    return ["7{:08d}".format(i) for i in range(BATCH)]


@pytest.fixture
def sql_log(engine):
    statements = []

    def before(conn, cursor, statement, parameters, context, executemany):
        statements.append(" ".join(statement.split()))

    event.listen(engine, "before_cursor_execute", before)
    yield statements
    event.remove(engine, "before_cursor_execute", before)


def test_hundred_numbers_still_take_three_statements(engine, cfg, many_users, sql_log):
    service.unfreeze(engine, cfg, many_users, actor="t")

    assert len([s for s in sql_log if s.startswith("SELECT")]) == 1
    assert len([s for s in sql_log if s.startswith("UPDATE")]) == 1
    assert len([s for s in sql_log if s.startswith("DELETE")]) == 1


def test_hundred_numbers_are_all_unfrozen(engine, cfg, many_users):
    batch = service.unfreeze(engine, cfg, many_users, actor="t")

    assert batch.rows_updated == BATCH
    assert batch.exclusions_deleted == BATCH
    assert all(r.status is Status.UNFROZEN for r in batch.results)

    with engine.connect() as conn:
        left = conn.execute(
            text("SELECT COUNT(*) FROM users WHERE unfreeze_at IS NOT NULL")
        ).first()
    # Only the base fixture's own frozen accounts (users 1 and 3) are left.
    assert left[0] == 2


def test_reply_is_split_into_valid_telegram_messages(engine, cfg, many_users):
    batch = service.unfreeze(engine, cfg, many_users, actor="t")
    parts = formatter.chunk(formatter.format_batch(batch))

    assert all(len(p) <= formatter.TELEGRAM_MAX for p in parts)
    # Every number must appear somewhere in the delivered messages.
    joined = "".join(parts)
    for phone in many_users:
        assert phone in joined


def test_mixed_hundred_batch_keeps_misses_separate(engine, cfg, many_users):
    tokens = many_users[:50] + ["7{:08d}".format(900 + i) for i in range(50)]
    batch = service.unfreeze(engine, cfg, tokens, actor="t")

    assert batch.rows_updated == 50
    assert len(batch.not_found_phones) == 50
