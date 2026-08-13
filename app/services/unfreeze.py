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
from sqlalchemy.exc import SQLAlchemyError

from app.config import Config
from app.db import queries
from app.models import BatchResult, PhoneResult, Status, UserRow
from app.parser import lookup_variants, normalize

log = logging.getLogger(__name__)


def _resolve(conn, cfg: Config, raw: str) -> PhoneResult:
    """Normalise + look up one phone number. Shared prologue of both actions."""
    nsn = normalize(raw, cfg.country_code, cfg.nsn_length, cfg.nsn_prefixes)
    if nsn is None:
        return PhoneResult(raw=raw, status=Status.INVALID, detail="not a valid phone number")

    variants = lookup_variants(nsn, cfg.country_code, cfg.db_format)
    users = queries.find_users_by_phone(conn, cfg, variants)
    if not users:
        return PhoneResult(raw=raw, normalized=nsn, status=Status.NOT_FOUND)
    if len(users) > 1:
        return PhoneResult(
            raw=raw,
            normalized=nsn,
            status=Status.AMBIGUOUS,
            detail="matched {} user rows: {}".format(
                len(users), ", ".join(str(u.id) for u in users)
            ),
        )
    return PhoneResult(raw=raw, normalized=nsn, status=Status.FROZEN, user=users[0])


def lookup(engine: Engine, cfg: Config, phones: Sequence[str], actor: str) -> BatchResult:
    """Read-only: does a user row exist for each phone number?

    One SELECT for the whole batch, no writes, no follow-up queries. Each
    phone number comes back as FOUND (with the user row), NOT_FOUND, INVALID
    (never reached the database) or AMBIGUOUS (matched more than one row).
    """
    started = time.monotonic()
    results: List[PhoneResult] = []
    pending: List[PhoneResult] = []
    variants_of: List[List[str]] = []

    for raw in phones:
        nsn = normalize(raw, cfg.country_code, cfg.nsn_length, cfg.nsn_prefixes)
        if nsn is None:
            results.append(
                PhoneResult(raw=raw, status=Status.INVALID, detail="not a valid phone number")
            )
            continue
        res = PhoneResult(raw=raw, normalized=nsn, status=Status.NOT_FOUND)
        results.append(res)
        pending.append(res)
        variants_of.append(lookup_variants(nsn, cfg.country_code, cfg.db_format))

    if pending:
        try:
            with engine.connect() as conn:
                all_variants = sorted({v for variants in variants_of for v in variants})
                users = queries.find_users_by_phone(conn, cfg, all_variants)

                by_phone = {}
                for user in users:
                    by_phone.setdefault(user.phone_number, []).append(user)

                for res, variants in zip(pending, variants_of):
                    matches = [
                        user for variant in variants for user in by_phone.get(variant, [])
                    ]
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

                log.info(
                    "lookup actor=%s requested=%d found=%d variants_queried=%d",
                    actor, len(phones),
                    sum(1 for r in pending if r.status is Status.FOUND),
                    len(all_variants),
                )
        except SQLAlchemyError as exc:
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
        except SQLAlchemyError as exc:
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

    # --- step 1: normalise, off-database -----------------------------------
    # `results` stays in input order; `pending` holds references to the subset
    # that is worth a database round trip.
    pending: List[PhoneResult] = []
    variants_of: List[List[str]] = []
    for raw in phones:
        nsn = normalize(raw, cfg.country_code, cfg.nsn_length, cfg.nsn_prefixes)
        if nsn is None:
            results.append(
                PhoneResult(raw=raw, status=Status.INVALID, detail="not a valid phone number")
            )
            continue
        res = PhoneResult(raw=raw, normalized=nsn, status=Status.NOT_FOUND)
        results.append(res)
        pending.append(res)
        variants_of.append(lookup_variants(nsn, cfg.country_code, cfg.db_format))

    if not pending:
        return BatchResult(
            action="unfreeze", actor=actor, results=results,
            duration_ms=int((time.monotonic() - started) * 1000),
        )

    try:
        with engine.begin() as conn:
            # --- step 2: one lookup for the entire batch --------------------
            all_variants = sorted({v for variants in variants_of for v in variants})
            users = queries.find_users_by_phone(conn, cfg, all_variants)
            by_phone = {}
            for user in users:
                by_phone.setdefault(user.phone_number, []).append(user)

            target_phones: List[str] = []
            target_ids: List[int] = []
            not_found: List[str] = []

            for res, variants in zip(pending, variants_of):
                matches = [
                    user for variant in variants for user in by_phone.get(variant, [])
                ]
                if not matches:
                    res.status = Status.NOT_FOUND
                    not_found.append(res.raw)
                    continue
                if len(matches) > 1:
                    # Matching the UPDATE on phone_number would hit every one
                    # of these rows, so the whole token is held back.
                    res.status = Status.AMBIGUOUS
                    res.detail = "matched {} user rows: {}".format(
                        len(matches), ", ".join(str(u.id) for u in matches)
                    )
                    continue
                user = matches[0]
                res.user = user
                res.unfreeze_at_before = user.unfreeze_at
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
    except SQLAlchemyError as exc:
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
