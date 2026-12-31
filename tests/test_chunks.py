import pytest
from dotlink.chunks import split_text


def test_news():
    text = "新" * 596 + "https://www.news.cn/" + "x" * 48
    assert len(text) == 664 and split_text(text) == [text]


@pytest.mark.parametrize(
    "text", ["字" * 4000, "💡" * 12000, "x" * 4001, "前" * 1300 + "\n\n" + "后" * 300]
)
def test_limits(text):
    parts = split_text(text)
    assert "".join(parts) == text
    assert all(0 < len(p.encode()) <= 4000 for p in parts)
    assert len(parts) == (
        4 if text == "字" * 4000 else (len(text.encode()) + 3999) // 4000
    )
    assert len(parts[-1]) > 100


def test_paragraph():
    assert split_text("a" * 2300 + "\n\n" + "b" * 2100) == [
        "a" * 2300 + "\n\n",
        "b" * 2100,
    ]


def test_url():
    url = "https://example.org/" + "x" * 2400
    parts = split_text("中" * 600 + url + "。" + "文" * 700)
    assert any(url in x for x in parts)
    with pytest.raises(ValueError):
        split_text(url + "a" * 2000)
