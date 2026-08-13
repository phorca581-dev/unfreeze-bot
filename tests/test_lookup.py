"""Read-only lookup: does a user row exist for each phone number?"""

from __future__ import annotations

import dataclasses

import pytest
from sqlalchemy import event, text

from app.models import Status
from app.parse_only import build_lookup_section, build_reply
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
    batch = service.lookup(engine, cfg, ["2026", "garbage"], actor="t")
    assert [r.status for r in batch.results] == [Status.INVALID, Status.INVALID]
    assert sql_log == []


def test_stored_format_is_reported_back(engine, cfg):
    """User 4 is stored as 254…; the operator typed the local 0… spelling."""
    (res,) = service.lookup(engine, cfg, ["0721221622"], actor="t").results
    assert res.status is Status.FOUND
    assert res.raw == "0721221622"
    assert res.user.phone_number == "254721221622"


def test_ambiguous_match_is_flagged(engine, cfg):
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (id, phone_number, unfreeze_at, balance, status)"
                " VALUES (5, '254721221619', :ts, 1, 'active')"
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


class TestReply:
    def test_found_line_shows_user_id_and_stored_number(self, engine, cfg):
        batch = service.lookup(engine, cfg, ["0721221622"], actor="t")
        out = build_lookup_section(batch, None)
        assert "user_id" in out
        assert "254721221622" in out
        assert "找到 1" in out

    def test_missing_line_says_so(self, engine, cfg):
        batch = service.lookup(engine, cfg, ["0700000000"], actor="t")
        out = build_lookup_section(batch, None)
        assert "查無使用者" in out
        assert "查無 1" in out

    def test_summary_counts_every_outcome(self, engine, cfg):
        batch = service.lookup(
            engine, cfg, ["0721221619", "0700000000", "2026"], actor="t"
        )
        out = build_lookup_section(batch, None)
        assert "查詢 3 筆" in out
        assert "找到 1" in out
        assert "查無 1" in out
        assert "格式無效" in out

    def test_unconfigured_database_is_stated(self):
        out = build_lookup_section(None, "missing required environment variable: DB_HOST")
        assert "資料庫未設定" in out
        assert "DB_HOST" in out

    def test_full_reply_marks_itself_read_only(self, engine, cfg):
        batch = service.lookup(engine, cfg, ["0721221619"], actor="t")
        out = build_reply(["0721221619"], batch, None)
        assert "唯讀查詢，未修改任何資料" in out

    def test_no_section_when_nothing_parsed(self):
        out = build_reply([], None, None)
        assert "沒有解析到任何 id" in out
        assert "查詢" not in out
