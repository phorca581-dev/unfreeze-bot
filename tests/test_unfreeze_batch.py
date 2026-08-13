"""Tests for the batched unfreeze flow: one lookup, one UPDATE, one DELETE."""

from __future__ import annotations

import dataclasses

import pytest
from sqlalchemy import event, text

from app.db import queries
from app.models import Status
from app.services import unfreeze as service
from tests.conftest import FROZEN_UNTIL


@pytest.fixture
def sql_log(engine):
    """Capture every statement the service issues."""
    statements = []

    def before_cursor_execute(conn, cursor, statement, parameters, context, executemany):
        statements.append(" ".join(statement.split()))

    event.listen(engine, "before_cursor_execute", before_cursor_execute)
    yield statements
    event.remove(engine, "before_cursor_execute", before_cursor_execute)


def _unfreeze_at(engine, cfg, user_id):
    with engine.connect() as conn:
        return queries.get_unfreeze_at(conn, cfg, user_id)


def test_whole_batch_uses_one_select_one_update_one_delete(engine, cfg, sql_log):
    service.unfreeze(engine, cfg, ["0721221619", "0721221620", "0721221621"], actor="t")

    selects = [s for s in sql_log if s.startswith("SELECT")]
    updates = [s for s in sql_log if s.startswith("UPDATE")]
    deletes = [s for s in sql_log if s.startswith("DELETE")]

    assert len(selects) == 1, selects
    assert len(updates) == 1, updates
    assert len(deletes) == 1, deletes


def test_update_matches_on_phone_number_not_id(engine, cfg, sql_log):
    service.unfreeze(engine, cfg, ["0721221619"], actor="t")
    (update,) = [s for s in sql_log if s.startswith("UPDATE")]
    assert "phone_number IN" in update
    assert "WHERE id" not in update


def test_delete_matches_on_the_ids_collected_during_lookup(engine, cfg, sql_log):
    service.unfreeze(engine, cfg, ["0721221619"], actor="t")
    (delete,) = [s for s in sql_log if s.startswith("DELETE")]
    assert "user_id` IN" in delete


def test_no_snapshot_queries_are_issued(engine, cfg, sql_log):
    """SELECT * on the exclusions table was the snapshot; it must be gone."""
    service.unfreeze(engine, cfg, ["0721221619"], actor="t")
    assert not [s for s in sql_log if s.startswith("SELECT *")]


def test_phones_with_no_record_are_collected(engine, cfg):
    batch = service.unfreeze(
        engine, cfg, ["0721221619", "0700000000", "0700000001"], actor="t"
    )
    assert batch.not_found_phones == ["0700000000", "0700000001"]
    assert [r.status for r in batch.results] == [
        Status.UNFROZEN,
        Status.NOT_FOUND,
        Status.NOT_FOUND,
    ]


def test_only_matched_accounts_are_written(engine, cfg):
    batch = service.unfreeze(
        engine, cfg, ["0721221619", "0700000000", "garbage"], actor="t"
    )
    # One account matched and was frozen; the miss and the garbage change nothing.
    assert batch.rows_updated == 1
    assert batch.exclusions_deleted == 1
    assert _unfreeze_at(engine, cfg, 3) == FROZEN_UNTIL  # untouched account


def test_results_stay_in_input_order(engine, cfg):
    batch = service.unfreeze(
        engine, cfg, ["garbage", "0721221619", "0700000000"], actor="t"
    )
    assert [r.raw for r in batch.results] == ["garbage", "0721221619", "0700000000"]
    assert [r.status for r in batch.results] == [
        Status.INVALID,
        Status.UNFROZEN,
        Status.NOT_FOUND,
    ]


def test_multiple_accounts_unfrozen_in_one_pass(engine, cfg):
    batch = service.unfreeze(engine, cfg, ["0721221619", "0721221621"], actor="t")
    assert batch.rows_updated == 2
    assert batch.exclusions_deleted == 2
    assert _unfreeze_at(engine, cfg, 1) is None
    assert _unfreeze_at(engine, cfg, 3) is None


def test_ambiguous_token_is_held_back_from_the_write_set(engine, cfg):
    """Matching the UPDATE on phone_number would otherwise hit both rows."""
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (id, phone_number, unfreeze_at, balance, status)"
                " VALUES (5, '254721221619', :ts, 1, 'active')"
            ),
            {"ts": FROZEN_UNTIL},
        )

    batch = service.unfreeze(engine, cfg, ["0721221619"], actor="t")

    assert batch.results[0].status is Status.AMBIGUOUS
    assert batch.rows_updated == 0
    assert batch.exclusions_deleted == 0
    assert _unfreeze_at(engine, cfg, 1) == FROZEN_UNTIL
    assert _unfreeze_at(engine, cfg, 5) == FROZEN_UNTIL


def test_invalid_tokens_never_reach_the_database(engine, cfg, sql_log):
    batch = service.unfreeze(engine, cfg, ["garbage", "2026"], actor="t")
    assert [r.status for r in batch.results] == [Status.INVALID, Status.INVALID]
    assert sql_log == []


def test_already_clear_account_matches_but_updates_nothing(engine, cfg):
    batch = service.unfreeze(engine, cfg, ["0721221620"], actor="t")
    assert batch.results[0].status is Status.ALREADY_CLEAR
    assert batch.rows_updated == 0


def test_batch_is_one_transaction_and_rolls_back_together(engine, cfg, monkeypatch):
    """If the DELETE fails, the UPDATE must not survive."""
    from sqlalchemy.exc import OperationalError

    def boom(conn, cfg_, user_ids):
        raise OperationalError("DELETE ...", {}, Exception("permission denied"))

    monkeypatch.setattr(queries, "delete_exclusions_for_users", boom)

    batch = service.unfreeze(engine, cfg, ["0721221619"], actor="t")

    assert batch.results[0].status is Status.ERROR
    assert batch.rows_updated == 0
    # The UPDATE that had already run inside the transaction is rolled back.
    assert _unfreeze_at(engine, cfg, 1) == FROZEN_UNTIL


def test_pinned_format_still_batches_correctly(engine, cfg):
    pinned = dataclasses.replace(cfg, db_format="local")
    batch = service.unfreeze(engine, pinned, ["0721221619", "0721221622"], actor="t")
    # User 4 is stored as 254…, so a local-pinned lookup misses it.
    assert [r.status for r in batch.results] == [Status.UNFROZEN, Status.NOT_FOUND]
    assert batch.not_found_phones == ["0721221622"]
