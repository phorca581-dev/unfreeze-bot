"""Extracting phone numbers from a free-form message.

A phone_number is an opaque string that happens to consist entirely of digits.
It carries no structure this code is entitled to interpret: no country code to
strip, no trunk prefix to remove, no length to enforce. In particular a
leading zero is *part of the value* — "0724833070" and "724833070" are two
different phone numbers, not two spellings of one.

So the only transformation applied is splitting the message into tokens.
Whatever a token is, it is matched against `users.phone_number` verbatim.
"""

from __future__ import annotations

import re
from typing import List, Optional

# Split a message on whitespace only: spaces, tabs, newlines, and the
# full-width space that arrives with CJK input.
_ALL_DIGITS_RE = re.compile(r"^\d+$")


def extract_ids(text: str) -> List[str]:
    """Pull every all-digit token out of a free-form message.

    Splits on whitespace, then keeps the tokens that are digits end to end.
    Anything else — prose, punctuation, a note appended after an id — is
    ignored, so a line like

        748068283 他此前无限期关闭了账户，如今希望回归

    yields just "748068283". Order is preserved and duplicates are dropped,
    keeping the first occurrence.

    A token is kept only if it is *entirely* digits: "727669645," with a
    trailing comma is not a phone number. That strictness is deliberate — the
    bot echoes back exactly what it parsed, so a mis-split is visible rather
    than silently acted upon.
    """
    ids: List[str] = []
    seen = set()
    for token in (text or "").split():
        if _ALL_DIGITS_RE.match(token) and token not in seen:
            seen.add(token)
            ids.append(token)
    return ids


def as_phone_number(raw: str) -> Optional[str]:
    """Return `raw` unchanged if it is usable as a phone number, else None.

    Usable means: entirely digits, at least one of them. Surrounding
    whitespace is trimmed because arguments arrive from a shell as well as
    from Telegram; nothing inside the token is touched, so leading zeros
    survive.
    """
    token = (raw or "").strip()
    if not token or not _ALL_DIGITS_RE.match(token):
        return None
    return token
