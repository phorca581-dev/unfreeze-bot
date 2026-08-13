"""Plain data structures shared by the service layer, the CLI and the bot.

Nothing here imports SQLAlchemy or telegram — the service layer returns these
so both front-ends (Telegram, CLI) render the same facts.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional


class Status(str, enum.Enum):
    FOUND = "found"                # lookup: a user row matched this phone number
    UNFROZEN = "unfrozen"          # /unfreeze: something was actually changed
    ALREADY_CLEAR = "already_clear"  # nothing to do; account was not frozen
    FROZEN = "frozen"              # /check: account is currently frozen
    NOT_FOUND = "not_found"        # no user row matched the phone number
    AMBIGUOUS = "ambiguous"        # more than one user row matched
    INVALID = "invalid"            # the input is not a usable phone number
    ERROR = "error"                # database or unexpected failure


@dataclass(frozen=True)
class UserRow:
    id: int
    phone_number: str
    unfreeze_at: Optional[datetime]

    @property
    def is_frozen(self) -> bool:
        return self.unfreeze_at is not None


@dataclass
class PhoneResult:
    """Outcome for a single phone number in a batch."""

    raw: str
    status: Status
    # The token as it will be matched against users.phone_number: identical to
    # `raw` once it has been accepted, since nothing is rewritten.
    phone_number: Optional[str] = None
    user: Optional[UserRow] = None
    unfreeze_at_before: Optional[datetime] = None
    unfreeze_at_after: Optional[datetime] = None
    exclusions_before: List[Dict[str, Any]] = field(default_factory=list)
    exclusions_after: List[Dict[str, Any]] = field(default_factory=list)
    deleted_exclusions: int = 0
    detail: Optional[str] = None

    @property
    def changed(self) -> bool:
        return self.status is Status.UNFROZEN

    @property
    def ok(self) -> bool:
        return self.status in (
            Status.FOUND, Status.UNFROZEN, Status.ALREADY_CLEAR, Status.FROZEN
        )

    @property
    def found(self) -> bool:
        return self.user is not None


@dataclass
class BatchResult:
    action: str  # "check" | "unfreeze"
    actor: str
    results: List[PhoneResult] = field(default_factory=list)
    # Batch-level rowcounts. With the per-row snapshots removed, these are the
    # only measurement of what the writes actually did, so they cannot be
    # attributed back to individual accounts.
    rows_updated: int = 0
    exclusions_deleted: int = 0
    duration_ms: int = 0

    @property
    def changed_count(self) -> int:
        return sum(1 for r in self.results if r.changed)

    @property
    def failed_count(self) -> int:
        return sum(1 for r in self.results if not r.ok)

    @property
    def not_found_phones(self) -> List[str]:
        return [r.raw for r in self.results if r.status is Status.NOT_FOUND]
