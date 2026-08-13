from __future__ import annotations

from app.parse_only import MAX_LISTED, build_reply
from app.parser import extract_ids

SAMPLE = """727669645
716801764
704952728
798866436
748068283 他此前无限期关闭了账户，如今希望回归"""


def test_reply_lists_every_parsed_id():
    reply = build_reply(extract_ids(SAMPLE))
    assert "解析出 <b>5</b> 個" in reply
    for expected in ("727669645", "716801764", "704952728", "798866436", "748068283"):
        assert expected in reply
    assert "他此前无限期关闭了账户" not in reply
    assert "唯讀查詢，未修改任何資料" in reply


def test_empty_result_explains_the_format():
    reply = build_reply([])
    assert "沒有解析到任何 id" in reply
    assert "純數字" in reply


def test_long_list_is_truncated_and_says_so():
    ids = [str(700000000 + i) for i in range(MAX_LISTED + 25)]
    reply = build_reply(ids)
    assert "另有 25 個未列出" in reply
    assert len(reply) < 4096


def test_reply_escapes_html():
    reply = build_reply(["<b>1</b>"])
    assert "&lt;b&gt;" in reply
