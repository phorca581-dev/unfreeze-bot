"""The complete set of statements this service is allowed to run.

Every statement here maps 1:1 onto a grant held by the `unfreeze_bot` account
(see sql/grants.sql). If a query is added that needs a privilege not in that
file, the grant must be widened deliberately — not discovered at runtime.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import BigInteger, DateTime, String, bindparam, column, text
from sqlalchemy.engine import Connection

from app.config import Config
from app.models import UserRow

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")


def _ident(name: str, what: str) -> str:
    """Guard identifiers that come from env before they reach the SQL string."""
    if not _IDENT_RE.match(name or ""):
        raise ValueError("invalid {} identifier: {!r}".format(what, name))
    return "`{}`".format(name)


def find_users_by_phone(
    conn: Connection, cfg: Config, variants: Sequence[str]
) -> List[UserRow]:
    """SELECT (id, phone_number, unfreeze_at) — the only columns we may read."""
    users = _ident(cfg.users_table, "users table")
    stmt = (
        text(
            "SELECT id, phone_number, unfreeze_at "
            "FROM {users} WHERE phone_number IN :variants".format(users=users)
        )
        .bindparams(bindparam("variants", expanding=True))
        # Declaring result types makes the driver hand back real datetimes
        # instead of whatever the backend's default coercion produces.
        .columns(
            column("id", BigInteger),
            column("phone_number", String),
            column("unfreeze_at", DateTime),
        )
    )
    rows = conn.execute(stmt, {"variants": list(variants)}).mappings().all()
    return [
        UserRow(
            id=int(r["id"]),
            phone_number=str(r["phone_number"]),
            unfreeze_at=r["unfreeze_at"],
        )
        for r in rows
    ]


def get_unfreeze_at(conn: Connection, cfg: Config, user_id: int):
    users = _ident(cfg.users_table, "users table")
    stmt = text(
        "SELECT unfreeze_at FROM {users} WHERE id = :uid".format(users=users)
    ).columns(column("unfreeze_at", DateTime))
    row = conn.execute(stmt, {"uid": user_id}).first()
    return None if row is None else row[0]


def clear_unfreeze_at_by_phone(
    conn: Connection, cfg: Config, phone_numbers: Sequence[str]
) -> int:
    """UPDATE users SET unfreeze_at = NULL, matched on phone_number.

    `unfreeze_at IS NOT NULL` is kept in the predicate purely so the returned
    rowcount means "rows actually unfrozen" rather than "rows visited" —
    without the before/after snapshots, that count is the only evidence of how
    much the batch changed. Setting NULL where it is already NULL would be a
    no-op either way.
    """
    if not phone_numbers:
        return 0
    users = _ident(cfg.users_table, "users table")
    stmt = text(
        "UPDATE {users} SET unfreeze_at = NULL "
        "WHERE phone_number IN :phones AND unfreeze_at IS NOT NULL".format(users=users)
    ).bindparams(bindparam("phones", expanding=True))
    return conn.execute(stmt, {"phones": list(phone_numbers)}).rowcount


def select_exclusions(
    conn: Connection, cfg: Config, user_id: int
) -> List[Dict[str, Any]]:
    """Full-row snapshot, so the reply can show exactly what was removed."""
    tbl = _ident(cfg.exclusions_table, "exclusions table")
    col = _ident(cfg.exclusions_user_column, "exclusions user column")
    stmt = text(
        "SELECT * FROM {tbl} WHERE {col} = :uid".format(tbl=tbl, col=col)
    )
    return [dict(r) for r in conn.execute(stmt, {"uid": user_id}).mappings().all()]


def delete_exclusions(conn: Connection, cfg: Config, user_id: int) -> int:
    tbl = _ident(cfg.exclusions_table, "exclusions table")
    col = _ident(cfg.exclusions_user_column, "exclusions user column")
    stmt = text("DELETE FROM {tbl} WHERE {col} = :uid".format(tbl=tbl, col=col))
    return conn.execute(stmt, {"uid": user_id}).rowcount


def delete_exclusions_for_users(
    conn: Connection, cfg: Config, user_ids: Sequence[int]
) -> int:
    """Batch delete. Keyed on the ids collected during the lookup step —
    `user_self_exclusions` has no phone_number column to match on."""
    if not user_ids:
        return 0
    tbl = _ident(cfg.exclusions_table, "exclusions table")
    col = _ident(cfg.exclusions_user_column, "exclusions user column")
    stmt = text(
        "DELETE FROM {tbl} WHERE {col} IN :uids".format(tbl=tbl, col=col)
    ).bindparams(bindparam("uids", expanding=True))
    return conn.execute(stmt, {"uids": list(user_ids)}).rowcount


def ping(conn: Connection) -> None:
    conn.execute(text("SELECT 1"))
