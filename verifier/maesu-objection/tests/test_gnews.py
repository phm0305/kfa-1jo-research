"""뉴스 검색 (구글 뉴스 RSS). 실제 구글은 부르지 않고 RSS 모양의 가짜 응답을 쓴다."""
import pytest

from tribunal.external.gnews import NewsError, build_query, parse, search

RSS = """<?xml version="1.0" encoding="UTF-8"?><rss><channel>
<item><title>코스피, 5천5백선 탈환 - YTN</title><link>https://news.google.com/rss/articles/A</link>
<pubDate>Thu, 03 Dec 2026 07:31:00 GMT</pubDate><description>&lt;ol&gt;&lt;li&gt;a&lt;/li&gt;&lt;li&gt;b&lt;/li&gt;&lt;li&gt;c&lt;/li&gt;&lt;/ol&gt;</description>
<source url="https://www.ytn.co.kr">YTN</source></item>
<item><title>코스피, 5천5백선 탈환! - 다른신문</title><link>https://news.google.com/rss/articles/B</link>
<pubDate>Thu, 03 Dec 2026 08:00:00 GMT</pubDate><description>x</description><source url="https://x.kr">다른신문</source></item>
<item><title>삼성생명 글로벌사업본부 신설 - 한국경제</title><link>https://news.google.com/rss/articles/C</link>
<pubDate>Mon, 30 Nov 2026 23:12:41 GMT</pubDate><description>x</description><source url="https://www.hankyung.com">한국경제</source></item>
</channel></rss>"""


def test_query_period():
    assert build_query("삼성생명", "7d") == "삼성생명 when:7d"
    assert build_query("반도체", "", "2026-11-01", "2026-11-10") == "반도체 after:2026-10-31 before:2026-11-11"
    assert build_query("코스피 when:1y", "1d") == "코스피 when:1d"           # 검색어 안의 기간 문법은 무시
    with pytest.raises(NewsError):
        build_query("  ")
    with pytest.raises(NewsError):
        build_query("x", "", "2026-11-10", "2026-11-01")


def test_parse_title_source_time_and_dedupe():
    items = parse(RSS)
    assert [x["title"] for x in items] == ["코스피, 5천5백선 탈환", "삼성생명 글로벌사업본부 신설"]   # 같은 제목(문장부호만 다름)은 하나
    assert items[0]["source"] == "YTN" and items[0]["at"] == "2026-12-03 16:31" and items[0]["related"] == 2
    assert items[1]["at"] == "2026-12-01 08:12" and items[1]["timed"]                              # 한국 시각


def test_date_only_items_have_no_time():
    xml = RSS.replace("Mon, 30 Nov 2026 23:12:41 GMT", "Tue, 01 Dec 2026 08:00:00 GMT")
    item = next(x for x in parse(xml) if x["source"] == "한국경제")
    assert item["timed"] is False and item["at"].startswith("2026-12-01")


def test_search_date_range_is_exact():
    out = search("뉴스", "", "2026-12-01", "2026-12-01", fetch=lambda url: RSS)
    assert [x["title"] for x in out["items"]] == ["삼성생명 글로벌사업본부 신설"]
    assert "hl=ko" in out["web"]
