"""Phone-number parsing and normalisation.

The canonical internal form is the NSN (national significant number) — for
Kenya that is 9 digits, e.g. 0721221619 / +254721221619 / 254 721 221 619 all
normalise to "721221619".

Because the storage format in `users.phone_number` is not yet confirmed, the
default lookup strategy is to query every plausible spelling of the same
number at once (see `lookup_variants`). Once the real format is known, set
PHONE_DB_FORMAT to pin it to a single variant.
"""

from __future__ import annotations

import re
from typing import List, Optional, Sequence

# Split a command argument blob on whitespace, commas and semicolons.
_SPLIT_RE = re.compile(r"[\s,;]+")
# Characters people paste that carry no information.
_NOISE_RE = re.compile(r"[()\-‐-―./_]")
_DIGITS_RE = re.compile(r"^\d+$")


def split_tokens(text: str) -> List[str]:
    """Split raw command arguments into candidate phone tokens, order-preserving.

    Duplicates are collapsed so `/unfreeze 0721221619 0721221619` does the work
    once, but the original spelling of the first occurrence is kept for echoing
    back to the user.
    """
    tokens: List[str] = []
    seen = set()
    for chunk in _SPLIT_RE.split(text or ""):
        chunk = chunk.strip()
        if not chunk:
            continue
        key = _strip_noise(chunk)
        if key in seen:
            continue
        seen.add(key)
        tokens.append(chunk)
    return tokens


def _strip_noise(raw: str) -> str:
    return _NOISE_RE.sub("", (raw or "").strip()).replace(" ", "")


_ALL_DIGITS_RE = re.compile(r"^\d+$")


def extract_ids(text: str) -> List[str]:
    """Pull every all-digit token out of a free-form message.

    Splits on whitespace only (spaces, tabs, newlines, and full-width spaces),
    then keeps the tokens that are digits end to end. Anything else — prose,
    punctuation, a note appended after an id — is ignored, so a line like

        748068283 他此前无限期关闭了账户，如今希望回归

    yields just "748068283". Order is preserved and duplicates are dropped,
    keeping the first occurrence.

    Note that a token is kept only if it is *entirely* digits: "727669645,"
    with a trailing comma is not an id. That strictness is deliberate — the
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


def normalize(
    raw: str,
    country_code: str = "254",
    nsn_length: int = 9,
    nsn_prefixes: Sequence[str] = ("1", "7"),
) -> Optional[str]:
    """Return the NSN for `raw`, or None if it is not a usable phone number.

    Accepted inputs (with arbitrary spaces, dashes, dots, parens):
      +254721221619 / 00254721221619 / 254721221619 / 0721221619 / 721221619

    `nsn_prefixes` are the leading digits a real subscriber number can start
    with (Kenya mobile: 7xxxxxxxx and 1xxxxxxxx). It is what lets a truncated
    paste like "254721221" be rejected instead of being read as a bare NSN.
    Pass an empty sequence to accept any leading digit.
    """
    cleaned = _strip_noise(raw)
    if not cleaned:
        return None

    if cleaned.startswith("+"):
        cleaned = cleaned[1:]
    elif cleaned.startswith("00" + country_code):
        # IDD prefix, and only when a country code actually follows it —
        # otherwise "00721221619" would silently lose two leading digits.
        cleaned = cleaned[2:]

    if not _DIGITS_RE.match(cleaned):
        return None

    if cleaned.startswith(country_code) and len(cleaned) == len(country_code) + nsn_length:
        nsn = cleaned[len(country_code):]
    elif cleaned.startswith("0") and len(cleaned) == nsn_length + 1:
        nsn = cleaned[1:]
    elif len(cleaned) == nsn_length:
        nsn = cleaned
    else:
        return None

    # A national number never starts with 0 once the trunk prefix is gone.
    if nsn.startswith("0"):
        return None
    if nsn_prefixes and not any(nsn.startswith(p) for p in nsn_prefixes):
        return None
    return nsn


def lookup_variants(
    nsn: str,
    country_code: str = "254",
    db_format: str = "auto",
) -> List[str]:
    """Every spelling of `nsn` that might be sitting in `users.phone_number`.

    `db_format`:
      auto  -> all four variants (safe default while the format is unconfirmed)
      local -> 0721221619
      nsn   -> 721221619
      cc    -> 254721221619
      plus  -> +254721221619
    """
    by_name = {
        "local": "0" + nsn,
        "nsn": nsn,
        "cc": country_code + nsn,
        "plus": "+" + country_code + nsn,
    }
    if db_format in by_name:
        return [by_name[db_format]]
    # Order matters only for readability of logs; the query is an IN (...).
    return [by_name["local"], by_name["nsn"], by_name["cc"], by_name["plus"]]


def format_display(nsn: str, country_code: str = "254") -> str:
    """Human-facing rendering used in bot replies."""
    return "+{}{}".format(country_code, nsn)
