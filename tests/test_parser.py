"""A phone_number is an opaque digit string. Nothing about it is rewritten."""

from __future__ import annotations

import pytest

from app.parser import as_phone_number, extract_ids


class TestLeadingZeros:
    """The property this module exists to guarantee."""

    def test_leading_zero_survives_extraction(self):
        assert extract_ids("0724833070") == ["0724833070"]

    def test_leading_zero_survives_validation(self):
        assert as_phone_number("0724833070") == "0724833070"

    def test_multiple_leading_zeros_survive(self):
        assert as_phone_number("000724833070") == "000724833070"

    def test_zero_prefixed_and_bare_are_different_numbers(self):
        """Not two spellings of one number — two distinct values."""
        assert as_phone_number("0724833070") != as_phone_number("724833070")
        assert extract_ids("0724833070 724833070") == ["0724833070", "724833070"]

    def test_a_lone_zero_is_a_valid_token(self):
        assert as_phone_number("0") == "0"


class TestNoRewriting:
    @pytest.mark.parametrize(
        "token",
        [
            "727669645",       # 9 digits
            "0724833070",      # 10 digits, leading zero
            "254724833070",    # country-code-looking, still just digits
            "2026",            # short
            "1",               # single digit
            "9" * 40,          # absurdly long
            "0921221619",      # would have failed the old prefix rule
        ],
    )
    def test_every_digit_string_is_accepted_verbatim(self, token):
        assert as_phone_number(token) == token

    def test_surrounding_whitespace_is_trimmed(self):
        assert as_phone_number("  0724833070  ") == "0724833070"

    @pytest.mark.parametrize(
        "token",
        ["", "   ", "abc", "072-483-3070", "+254724833070", "07248330a0", "1.5"],
    )
    def test_anything_not_wholly_digits_is_refused(self, token):
        assert as_phone_number(token) is None


class TestExtraction:
    SAMPLE = """727669645
716801764
704952728
798866436
748068283 他此前无限期关闭了账户，如今希望回归"""

    def test_sample_message_from_the_field(self):
        assert extract_ids(self.SAMPLE) == [
            "727669645", "716801764", "704952728", "798866436", "748068283",
        ]

    def test_trailing_prose_after_a_number_is_ignored(self):
        assert extract_ids("748068283 他此前无限期关闭了账户") == ["748068283"]

    def test_spaces_newlines_and_tabs_all_separate(self):
        assert extract_ids("727669645 716801764\n704952728\t798866436") == [
            "727669645", "716801764", "704952728", "798866436",
        ]

    def test_full_width_space_separates(self):
        assert extract_ids("727669645　716801764") == ["727669645", "716801764"]

    def test_duplicates_are_dropped_keeping_order(self):
        assert extract_ids("727669645 716801764 727669645") == ["727669645", "716801764"]

    def test_only_wholly_numeric_tokens_are_taken(self):
        assert extract_ids("727669645,716801764") == []
        assert extract_ids("id=727669645") == []

    def test_prose_only_message_yields_nothing(self):
        assert extract_ids("請幫我解封這幾個帳號，謝謝") == []

    def test_empty_and_none_input(self):
        assert extract_ids("") == []
        assert extract_ids(None) == []
