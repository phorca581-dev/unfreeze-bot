"""Read-only lookup: does a user row exist for each phone number?"""

from __future__ import annotations

import dataclasses

import pytest
from sqlalchemy import event, text

from app.models import Status
from app.services import unfreeze as service
from tests.conftest import FROZEN_UNTIL


@pytest.fixture
def sql_log(engine):
    statements = []

    def before(conn, cursor, statement, parameters, context, executemany):
        statements.append(" ".join(statement.split()))

    event.listen(engine, "before_cursor_execute", before)
    yield statements
    event.remove(engine, "before_cursor_execute", before)


def test_found_and_not_found_are_reported_per_phone(engine, cfg):
    batch = service.lookup(
        engine, cfg, ["0721221619", "0700000000", "0721221620"], actor="t"
    )
    assert [r.status for r in batch.results] == [
        Status.FOUND,
        Status.NOT_FOUND,
        Status.FOUND,
    ]
    assert batch.results[0].user.id == 1
    assert batch.results[1].user is None


def test_lookup_issues_exactly_one_select_and_no_writes(engine, cfg, sql_log):
    service.lookup(engine, cfg, ["0721221619", "0721221620", "0721221621"], actor="t")

    assert len([s for s in sql_log if s.startswith("SELECT")]) == 1
    assert not [s for s in sql_log if s.startswith(("UPDATE", "DELETE", "INSERT"))]


def test_lookup_changes_nothing(engine, cfg):
    service.lookup(engine, cfg, ["0721221619"], actor="t")
    with engine.connect() as conn:
        row = conn.execute(text("SELECT unfreeze_at FROM users WHERE id = 1")).first()
        count = conn.execute(
            text("SELECT COUNT(*) FROM user_self_exclusions WHERE user_id = 1")
        ).first()
    assert row[0] is not None      # still frozen
    assert count[0] == 1           # exclusions untouched


def test_invalid_token_never_reaches_the_database(engine, cfg, sql_log):
    batch = service.lookup(engine, cfg, ["not-a-number", "garbage"], actor="t")
    assert [r.status for r in batch.results] == [Status.INVALID, Status.INVALID]
    assert sql_log == []


def test_a_different_spelling_is_a_different_number(engine, cfg):
    """User 4 is stored as 254721221622; nothing rewrites the input to match."""
    (res,) = service.lookup(engine, cfg, ["0721221622"], actor="t").results
    assert res.status is Status.NOT_FOUND


def test_ambiguous_match_is_flagged(engine, cfg):
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (id, phone_number, unfreeze_at, balance, status)"
                " VALUES (5, '0721221619', :ts, 1, 'active')"
            ),
            {"ts": FROZEN_UNTIL},
        )
    (res,) = service.lookup(engine, cfg, ["0721221619"], actor="t").results
    assert res.status is Status.AMBIGUOUS
    assert "5" in res.detail


def test_results_stay_in_input_order(engine, cfg):
    batch = service.lookup(engine, cfg, ["garbage", "0721221619", "0700000000"], actor="t")
    assert [r.raw for r in batch.results] == ["garbage", "0721221619", "0700000000"]


def test_connection_failure_is_reported_not_raised(engine, cfg, monkeypatch):
    from sqlalchemy.exc import OperationalError

    from app.db import queries

    def boom(conn, cfg_, variants):
        raise OperationalError("SELECT ...", {}, Exception("Can't connect (2003)"))

    monkeypatch.setattr(queries, "find_users_by_phone", boom)

    batch = service.lookup(engine, cfg, ["0721221619"], actor="t")
    assert batch.results[0].status is Status.ERROR
    assert "2003" in batch.results[0].detail


def test_lookup_reports_the_stored_row(engine, cfg):
    (res,) = service.lookup(engine, cfg, ["254721221622"], actor="t").results
    assert res.status is Status.FOUND
    assert res.raw == "254721221622"
    assert res.user.phone_number == "254721221622"
