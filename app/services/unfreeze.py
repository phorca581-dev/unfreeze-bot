"""Business logic. Knows nothing about Telegram.

Two operations, both batch-capable and both isolated per phone number so one
bad row cannot abort the rest of the batch:

  check(...)    read-only: is this account frozen, and why
  unfreeze(...) clears users.unfreeze_at and deletes user_self_exclusions rows

`unfreeze` is idempotent by construction (set NULL, DELETE), which is what
makes crash-restart replay of a Telegram update harmless.
"""

from __future__ import annotations

import logging
import time
from typing import List, Optional, Sequence

from sqlalchemy.engine import Engine

from app.config import Config
from app.db import queries
from app.models import BatchResult, PhoneResult, Status, UserRow
from app.parser import as_phone_number

log = logging.getLogger(__name__)


def _partition(phones: Sequence[str], results: List[PhoneResult]) -> List[PhoneResult]:
    """Split the input into results, returning the ones worth querying.

    A token is either a usable phone number — kept verbatim, leading zeros and
    all — or it is not, in which case it never reaches the database. Appends
    every token to `results` so input order is preserved.
    """
    pending: List[PhoneResult] = []
    for raw in phones:
        token = as_phone_number(raw)
        if token is None:
            results.append(
                PhoneResult(raw=raw, status=Status.INVALID, detail="not a digit string")
            )
            continue
        res = PhoneResult(raw=raw, phone_number=token, status=Status.NOT_FOUND)
        results.append(res)
        pending.append(res)
    return pending


def _index_by_phone(users) -> dict:
    by_phone: dict = {}
    for user in users:
        by_phone.setdefault(user.phone_number, []).append(user)
    return by_phone


def _assign(res: PhoneResult, matches: List[UserRow]) -> None:
    if not matches:
        res.status = Status.NOT_FOUND
    elif len(matches) > 1:
        res.status = Status.AMBIGUOUS
        res.detail = "matched {} user rows: {}".format(
            len(matches), ", ".join(str(u.id) for u in matches)
        )
    else:
        res.user = matches[0]
        res.unfreeze_at_before = matches[0].unfreeze_at
        res.status = Status.FOUND


def _resolve(conn, cfg: Config, raw: str) -> PhoneResult:
    """Look up one phone number. Shared prologue of the read-only actions."""
    token = as_phone_number(raw)
    if token is None:
        return PhoneResult(raw=raw, status=Status.INVALID, detail="not a digit string")

    users = queries.find_users_by_phone(conn, cfg, [token])
    res = PhoneResult(raw=raw, phone_number=token, status=Status.NOT_FOUND)
    _assign(res, users)
    if res.status is Status.FOUND:
        res.status = Status.FROZEN
    return res


def lookup(engine: Engine, cfg: Config, phones: Sequence[str], actor: str) -> BatchResult:
    """Read-only: does a user row exist for each phone number?

    One SELECT for the whole batch, no writes, no follow-up queries. Each
    phone number comes back as FOUND (with the user row), NOT_FOUND, INVALID
    (never reached the database) or AMBIGUOUS (matched more than one row).
    """
    started = time.monotonic()
    results: List[PhoneResult] = []
    pending = _partition(phones, results)

    if pending:
        try:
            with engine.connect() as conn:
                tokens = sorted({res.phone_number for res in pending})
                by_phone = _index_by_phone(queries.find_users_by_phone(conn, cfg, tokens))

                for res in pending:
                    _assign(res, by_phone.get(res.phone_number, []))

                log.info(
                    "lookup actor=%s requested=%d queried=%d found=%d",
                    actor, len(phones), len(tokens),
                    sum(1 for r in pending if r.status is Status.FOUND),
                )
        except Exception as exc:
            # Deliberately broad. Anything that goes wrong here has to come
            # back as a reportable result: a handler that raises leaves the
            # person who sent the message with no answer at all, which is the
            # worst possible outcome for a tool people use interactively.
            log.exception("lookup failed")
            detail = _db_error(exc)
            for res in pending:
                res.status = Status.ERROR
                res.detail = detail

    return BatchResult(
        action="lookup",
        actor=actor,
        results=results,
        duration_ms=int((time.monotonic() - started) * 1000),
    )


def check(engine: Engine, cfg: Config, phones: Sequence[str], actor: str) -> BatchResult:
    started = time.monotonic()
    results: List[PhoneResult] = []

    for raw in phones:
        try:
            with engine.connect() as conn:
                res = _resolve(conn, cfg, raw)
                if res.user is not None:
                    user = res.user
                    res.unfreeze_at_before = user.unfreeze_at
                    res.exclusions_before = queries.select_exclusions(conn, cfg, user.id)
                    frozen = user.is_frozen or bool(res.exclusions_before)
                    res.status = Status.FROZEN if frozen else Status.ALREADY_CLEAR
        except Exception as exc:
            log.exception("check failed for %r", raw)
            res = PhoneResult(raw=raw, status=Status.ERROR, detail=_db_error(exc))
        results.append(res)

    return BatchResult(
        action="check",
        actor=actor,
        results=results,
        duration_ms=int((time.monotonic() - started) * 1000),
    )


def unfreeze(engine: Engine, cfg: Config, phones: Sequence[str], actor: str) -> BatchResult:
    """Batch unfreeze: one lookup, then one UPDATE and one DELETE.

    Step 1  normalise every token; unusable ones never reach the database
    Step 2  a single SELECT resolves the whole batch. Tokens with no matching
            row are recorded as NOT_FOUND; the ids of the ones that did match
            are carried forward to the DELETE
    Step 3  UPDATE users matched on phone_number
    Step 4  DELETE user_self_exclusions matched on the ids from step 2

    There are no before/after snapshots, so the two rowcounts are the only
    evidence of how much changed and they are reported at batch level. The
    whole batch is one transaction: any failure rolls back all of it.
    """
    started = time.monotonic()
    results: List[PhoneResult] = []
    rows_updated = 0
    exclusions_deleted = 0

    # --- step 1: sort usable tokens from unusable, off-database -------------
    # `results` stays in input order; `pending` holds references to the subset
    # that is worth a database round trip.
    pending = _partition(phones, results)

    if not pending:
        return BatchResult(
            action="unfreeze", actor=actor, results=results,
            duration_ms=int((time.monotonic() - started) * 1000),
        )

    try:
        with engine.begin() as conn:
            # --- step 2: one lookup for the entire batch --------------------
            tokens = sorted({res.phone_number for res in pending})
            by_phone = _index_by_phone(queries.find_users_by_phone(conn, cfg, tokens))

            target_phones: List[str] = []
            target_ids: List[int] = []
            not_found: List[str] = []

            for res in pending:
                # AMBIGUOUS is held back deliberately: matching the UPDATE on
                # phone_number would hit every one of those rows.
                _assign(res, by_phone.get(res.phone_number, []))
                if res.status is Status.NOT_FOUND:
                    not_found.append(res.raw)
                elif res.status is Status.FOUND:
                    user = res.user
                    res.status = Status.UNFROZEN if user.is_frozen else Status.ALREADY_CLEAR
                    target_phones.append(user.phone_number)
                    target_ids.append(user.id)

            # --- steps 3 & 4: the two writes --------------------------------
            rows_updated = queries.clear_unfreeze_at_by_phone(conn, cfg, target_phones)
            exclusions_deleted = queries.delete_exclusions_for_users(conn, cfg, target_ids)

            log.info(
                "unfreeze actor=%s requested=%d matched=%d rows_updated=%d "
                "exclusions_deleted=%d not_found=[%s] user_ids=[%s]",
                actor, len(phones), len(target_ids), rows_updated, exclusions_deleted,
                " ".join(not_found), " ".join(str(i) for i in target_ids),
            )
    except Exception as exc:
        log.exception("unfreeze batch failed, rolled back")
        detail = _db_error(exc)
        for res in pending:
            res.status = Status.ERROR
            res.detail = detail
            res.user = None
        rows_updated = 0
        exclusions_deleted = 0

    return BatchResult(
        action="unfreeze",
        actor=actor,
        results=results,
        rows_updated=rows_updated,
        exclusions_deleted=exclusions_deleted,
        duration_ms=int((time.monotonic() - started) * 1000),
    )


def _db_error(exc: Exception) -> str:
    """Short, non-leaky description of a database failure."""
    orig = getattr(exc, "orig", None)
    return "{}: {}".format(type(orig or exc).__name__, str(orig or exc))[:300]
