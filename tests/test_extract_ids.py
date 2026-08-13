from __future__ import annotations

from app.parser import extract_ids

SAMPLE = """727669645
716801764
704952728
798866436
748068283 他此前无限期关闭了账户，如今希望回归"""


def test_sample_message_from_the_field():
    assert extract_ids(SAMPLE) == [
        "727669645",
        "716801764",
        "704952728",
        "798866436",
        "748068283",
    ]


def test_trailing_prose_after_an_id_is_ignored():
    assert extract_ids("748068283 他此前无限期关闭了账户，如今希望回归") == ["748068283"]


def test_spaces_newlines_and_tabs_all_separate():
    assert extract_ids("727669645 716801764\n704952728\t798866436") == [
        "727669645",
        "716801764",
        "704952728",
        "798866436",
    ]


def test_full_width_space_separates():
    assert extract_ids("727669645　716801764") == ["727669645", "716801764"]


def test_duplicates_are_dropped_keeping_order():
    assert extract_ids("727669645 716801764 727669645") == ["727669645", "716801764"]


def test_only_wholly_numeric_tokens_are_ids():
    # A trailing comma or any attached character disqualifies the token; the
    # reply shows what was parsed, so this is visible rather than silent.
    assert extract_ids("727669645,716801764") == []
    assert extract_ids("id=727669645") == []
    assert extract_ids("727669645abc") == []


def test_prose_only_message_yields_nothing():
    assert extract_ids("請幫我解封這幾個帳號，謝謝") == []


def test_empty_and_none_input():
    assert extract_ids("") == []
    assert extract_ids(None) == []


def test_leading_zero_ids_are_preserved_verbatim():
    """No normalisation here — an id is echoed back exactly as written."""
    assert extract_ids("0727669645") == ["0727669645"]
