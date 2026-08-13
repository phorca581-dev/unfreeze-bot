from __future__ import annotations

import pytest

from app.parser import format_display, lookup_variants, normalize, split_tokens


@pytest.mark.parametrize(
    "raw",
    [
        "0721221619",
        "721221619",
        "254721221619",
        "+254721221619",
        "00254721221619",
        "+254 721 221 619",
        "0721-221-619",
        "(0721) 221 619",
        "  0721221619  ",
    ],
)
def test_normalize_accepts_every_common_spelling(raw):
    assert normalize(raw) == "721221619"


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "abc",
        "07212216",          # too short
        "07212216199",       # too long
        "254721221",         # truncated: 9 digits, but not a valid NSN prefix
        "+1555123456",       # wrong country code, wrong length
        "072122161x",
        "0072122161",        # 00 prefix then a non-cc number
    ],
)
def test_normalize_rejects_garbage(raw):
    assert normalize(raw) is None


def test_normalize_only_strips_00_when_a_country_code_follows():
    # "00" is an IDD prefix; stripping it blindly would turn 00721221619 into a
    # different subscriber's number.
    assert normalize("00721221619") is None
    assert normalize("00254721221619") == "721221619"


def test_normalize_rejects_impossible_nsn_prefix():
    assert normalize("0921221619") is None       # 9x is not a Kenyan mobile range
    assert normalize("0121221619") == "121221619"  # 1x is


def test_nsn_prefix_check_can_be_disabled():
    assert normalize("0921221619", nsn_prefixes=()) == "921221619"


def test_split_tokens_handles_mixed_separators_and_dedupes():
    tokens = split_tokens("0721221619, 0721221620;0721221619\n+254721221621")
    assert tokens == ["0721221619", "0721221620", "+254721221621"]


def test_split_tokens_dedupes_across_formatting_differences():
    # Same number written two ways is one lookup, keeping the first spelling.
    assert split_tokens("0721-221-619 0721221619") == ["0721-221-619"]


def test_split_tokens_on_empty_input():
    assert split_tokens("") == []
    assert split_tokens(None) == []


def test_lookup_variants_auto_covers_all_storage_formats():
    assert lookup_variants("721221619") == [
        "0721221619",
        "721221619",
        "254721221619",
        "+254721221619",
    ]


@pytest.mark.parametrize(
    "fmt,expected",
    [
        ("local", "0721221619"),
        ("nsn", "721221619"),
        ("cc", "254721221619"),
        ("plus", "+254721221619"),
    ],
)
def test_lookup_variants_pinned_format_queries_exactly_one(fmt, expected):
    assert lookup_variants("721221619", db_format=fmt) == [expected]


def test_format_display():
    assert format_display("721221619") == "+254721221619"
