from __future__ import annotations

from sqlalchemy import text

from app.db import queries
from app.models import Status
from app.services import unfreeze as service
from tests.conftest import FROZEN_UNTIL


def _row(engine, sql, **params):
    with engine.connect() as conn:
        return conn.execute(text(sql), params).first()


def _unfreeze_at(engine, cfg, user_id):
    """Typed read, so SQLite hands back a datetime like MySQL would."""
    with engine.connect() as conn:
        return queries.get_unfreeze_at(conn, cfg, user_id)


def test_check_reports_frozen_without_changing_anything(engine, cfg):
    batch = service.check(engine, cfg, ["0721221619"], actor="test")
    (res,) = batch.results

    assert res.status is Status.FROZEN
    assert res.user.id == 1
    assert res.unfreeze_at_before == FROZEN_UNTIL
    assert len(res.exclusions_before) == 1

    assert _unfreeze_at(engine, cfg, 1) == FROZEN_UNTIL


def test_check_reports_clear_account(engine, cfg):
    (res,) = service.check(engine, cfg, ["0721221620"], actor="test").results
    assert res.status is Status.ALREADY_CLEAR
    assert res.exclusions_before == []


def test_check_flags_exclusion_only_freeze(engine, cfg):
    """unfreeze_at NULL but a self-exclusion row present still counts as frozen."""
    with engine.begin() as conn:
        conn.execute(text("UPDATE users SET unfreeze_at = NULL WHERE id = 3"))

    (res,) = service.check(engine, cfg, ["0721221621"], actor="test").results
    assert res.status is Status.FROZEN
    assert len(res.exclusions_before) == 1


def test_unfreeze_clears_column_and_deletes_exclusions(engine, cfg):
    batch = service.unfreeze(engine, cfg, ["0721221619"], actor="test")
    (res,) = batch.results

    assert res.status is Status.UNFROZEN
    assert res.unfreeze_at_before == FROZEN_UNTIL
    # Rowcounts live on the batch now — there are no per-row snapshots to
    # attribute them to.
    assert batch.rows_updated == 1
    assert batch.exclusions_deleted == 1

    assert _unfreeze_at(engine, cfg, 1) is None
    assert _row(
        engine, "SELECT COUNT(*) FROM user_self_exclusions WHERE user_id = 1"
    )[0] == 0


def test_unfreeze_does_not_touch_other_columns(engine, cfg):
    service.unfreeze(engine, cfg, ["0721221619"], actor="test")
    balance, status = _row(engine, "SELECT balance, status FROM users WHERE id = 1")
    assert balance == 5000
    assert status == "active"


def test_unfreeze_does_not_touch_other_users(engine, cfg):
    service.unfreeze(engine, cfg, ["0721221619"], actor="test")
    assert _unfreeze_at(engine, cfg, 3) == FROZEN_UNTIL
    assert _row(
        engine, "SELECT COUNT(*) FROM user_self_exclusions WHERE user_id = 3"
    )[0] == 1


def test_unfreeze_is_idempotent(engine, cfg):
    first = service.unfreeze(engine, cfg, ["0721221619"], actor="test").results[0]
    second = service.unfreeze(engine, cfg, ["0721221619"], actor="test").results[0]

    assert first.status is Status.UNFROZEN
    assert second.status is Status.ALREADY_CLEAR
    assert second.deleted_exclusions == 0
    assert _unfreeze_at(engine, cfg, 1) is None


def test_unfreeze_matches_regardless_of_stored_format(engine, cfg):
    """User 4 is stored as 254…; the caller typed the local 0… spelling."""
    (res,) = service.unfreeze(engine, cfg, ["0721221622"], actor="test").results
    assert res.status is Status.ALREADY_CLEAR
    assert res.user.id == 4


def test_unknown_number_is_not_found(engine, cfg):
    (res,) = service.unfreeze(engine, cfg, ["0700000000"], actor="test").results
    assert res.status is Status.NOT_FOUND
    assert res.user is None


def test_invalid_number_never_reaches_the_database(engine, cfg):
    (res,) = service.unfreeze(engine, cfg, ["not-a-phone"], actor="test").results
    assert res.status is Status.INVALID
    assert res.normalized is None


def test_ambiguous_match_is_refused(engine, cfg):
    """Same person stored twice in two formats: refuse rather than guess."""
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (id, phone_number, unfreeze_at, balance, status)"
                " VALUES (5, '254721221619', :ts, 1, 'active')"
            ),
            {"ts": FROZEN_UNTIL},
        )

    (res,) = service.unfreeze(engine, cfg, ["0721221619"], actor="test").results
    assert res.status is Status.AMBIGUOUS
    # Nothing was modified for either candidate row.
    assert _unfreeze_at(engine, cfg, 1) == FROZEN_UNTIL
    assert _unfreeze_at(engine, cfg, 5) == FROZEN_UNTIL


def test_batch_mixes_outcomes_and_counts_them(engine, cfg):
    batch = service.unfreeze(
        engine, cfg, ["0721221619", "0700000000", "garbage"], actor="test"
    )
    assert [r.status for r in batch.results] == [
        Status.UNFROZEN,
        Status.NOT_FOUND,
        Status.INVALID,
    ]
    assert batch.changed_count == 1
    assert batch.failed_count == 2


def test_pinned_db_format_only_matches_that_spelling(engine, cfg):
    import dataclasses

    pinned = dataclasses.replace(cfg, db_format="local")
    # User 4 is stored as 254…, so a "local"-pinned lookup must miss it.
    (res,) = service.check(engine, pinned, ["0721221622"], actor="test").results
    assert res.status is Status.NOT_FOUND
