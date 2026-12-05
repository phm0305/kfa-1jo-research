"""사후 성과 정산: 기간별 수익률, KOSPI 대비 초과수익, 의견 적중, 목표주가 도달, 표본 경고"""
from datetime import date, timedelta

from tribunal.external.performance import add_months, hit_of, price_of, settle, summarize


def series(start: date, closes, high_bump=0.0):
    """평일마다 한 줄. closes 는 날마다 종가 (모자라면 마지막 값 반복)"""
    out, d, i = [], start, 0
    while i < len(closes):
        if d.weekday() < 5:
            c = closes[i]
            out.append({"d": d, "c": c, "h": c * (1 + high_bump), "l": c})
            i += 1
        d += timedelta(days=1)
    return out


def flat_then(start, n, first, later, switch):
    return [first if i < switch else later for i in range(n)]


REPORT = {"report_date": "2026-03-02", "opinion": "매수", "target_price": "130,000원", "current_price": "100,000"}


def test_price_and_months():
    assert price_of("123,400 원") == 123400
    assert price_of("없음") is None
    assert add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)


def test_hit_rules():
    assert hit_of("매수", 0.1) is True and hit_of("매수", -0.1) is False
    assert hit_of("매도", -1) is True
    assert hit_of("보유", 4.9) is True and hit_of("보유", -5.1) is False


def test_settle_returns_excess_and_pending():
    start = date(2026, 2, 2)
    n = 200                                                       # 2026-02-02 부터 평일 200일 (약 2026-11 초까지)
    stock = series(start, flat_then(start, n, 100_000, 110_000, 30))   # 작성일 뒤 한 달쯤부터 110,000
    kospi = series(start, flat_then(start, n, 1000, 1040, 30))
    r = settle(REPORT, stock, kospi, today=date(2026, 12, 3))
    assert r["base"]["close"] == 100_000
    h = {x["months"]: x for x in r["horizons"]}
    assert h[3]["ret"] == 10.0 and h[3]["kospi_ret"] == 4.0 and h[3]["excess"] == 6.0 and h[3]["hit"] is True
    assert h[12]["status"] == "기간 미도래"
    assert r["reach"]["status"] == "아직 도달 안 함" and r["reach"]["best"] == 110_000
    assert r["chart"][0][1] == 100 and r["target_index"] == 130
    assert r["latest"]["close"] == 110_000 and r["latest"]["date"] == stock[-1]["d"].isoformat()


def test_target_reached_and_split_skip():
    start = date(2026, 2, 2)
    stock = series(start, flat_then(start, 300, 100_000, 131_000, 60))
    kospi = series(start, [1000] * 300)
    r = settle(REPORT, stock, kospi, today=date(2027, 6, 1))
    assert r["reach"]["status"] == "도달" and r["reach"]["days"] > 0
    # 리포트 주가 100,000 인데 기준 종가가 20,000 (5:1 분할 뒤 수정주가) -> 목표주가 비교 안 함
    split = series(start, [20_000] * 300)
    r2 = settle(REPORT, split, kospi, today=date(2027, 6, 1))
    assert r2["reach"]["status"] == "비교 안 함" and "target_index" not in r2


def test_missing_prices_is_error():
    assert settle(REPORT, [], [], today=date(2026, 12, 3))["error"]


def test_summary_warns_under_20():
    start = date(2026, 2, 2)
    stock = series(start, flat_then(start, 200, 100_000, 110_000, 30))
    kospi = series(start, [1000] * 200)
    one = settle(REPORT, stock, kospi, today=date(2026, 12, 3))
    s = summarize([one, one, {"error": "x"}])
    assert s["n"] == 2 and s["warn"] is True
    m3 = next(b for b in s["by"] if b["months"] == 3)
    assert m3["hits"] == 2 and m3["avg_excess"] == 10.0


def test_kosdaq_stock_uses_kosdaq_index(monkeypatch):
    import tribunal.external.performance as pf
    monkeypatch.setattr(pf, "_KOSDAQ", {"900020"})
    assert pf.market_of("900020") == "KOSDAQ"
    assert pf.market_of("032830") == "KOSPI"
