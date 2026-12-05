"""사후 성과 정산 (2026-12-03 사용자): 리포트 작성일 이후 실제 주가로 의견·목표주가가 맞았는지 계산한다. AI를 쓰지 않는다.

- 기준 가격: 작성일 종가 (휴장일이면 직전 거래일)
- 1·3·6·12개월 뒤 종가 (그날이 휴장일이면 직전 거래일), 종목 수익률, 시장 지수 수익률, 초과수익(종목 - 지수, %p)
- 시장 지수: 코스닥 종목은 KOSDAQ, 나머지는 KOSPI (2026-12-03 사용자). 결과의 kospi 이름 칸에는 그 지수 값이 들어간다
- 의견 적중: 매수는 초과수익 > 0, 매도는 < 0, 보유는 초과수익이 ±5%p 안
- 목표주가 도달: 작성일 다음 거래일부터 12개월 안에 고가(목표가 아래면 저가)가 목표주가에 닿은 첫날
- 주가: 토스증권 수정주가 일봉(분할·병합 보정됨). 못 받으면 받아 둔 파일, 그래도 없으면 KRX 일별 시세(+분할 보정)
- 리포트에 적힌 주가와 기준 종가가 크게 다르면(분할·병합 등으로 단위가 바뀜) 목표주가 비교는 하지 않는다
- 데모 종목(000000)은 실제 주가가 없어서 정해진 규칙으로 만든 가상 주가를 쓰고 demo 로 표시한다

사용: python -m tribunal.external.performance
  표준 입력: {"reports": [{id, ticker, report_date, opinion, target_price, current_price}], "groups": {"이름": [id …]}}
"""
from __future__ import annotations

import calendar
import json
import random
import re
import sys
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional, Tuple

HORIZONS = (1, 3, 6, 12)
NEUTRAL_BAND = 5.0          # 보유 의견: 초과수익이 ±5%p 안이면 적중
SAMPLE_MIN = 20             # 이보다 적으면 '표본이 적다' 경고
SPLIT_RATIO = (0.6, 1.6)    # 리포트 주가 / 기준 종가가 이 밖이면 분할·병합 등으로 본다
DEMO_TICKER = "000000"


def price_of(v) -> Optional[float]:
    """'123,400 원', '98,000원', 63000 -> 숫자. 못 읽으면 None"""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v) if v > 0 else None
    m = re.search(r"\d[\d,]*(?:\.\d+)?", str(v))
    if not m:
        return None
    x = float(m.group(0).replace(",", ""))
    return x if x > 0 else None


def to_date(s: str) -> date:
    s = str(s).replace("-", "").replace(".", "")[:8]
    return datetime.strptime(s, "%Y%m%d").date()


def add_months(d: date, n: int) -> date:
    y, m = divmod(d.month - 1 + n, 12)
    y, m = d.year + y, m + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def _on_or_before(rows: List[dict], day: date) -> Optional[dict]:
    """rows 는 오래된 날부터 {'d': date, 'c','h','l'}. day 이하 마지막 줄"""
    lo, hi = 0, len(rows)
    while lo < hi:
        mid = (lo + hi) // 2
        if rows[mid]["d"] <= day:
            lo = mid + 1
        else:
            hi = mid
    return rows[lo - 1] if lo else None


def hit_of(opinion: str, excess: float) -> Optional[bool]:
    if opinion == "매수":
        return excess > 0
    if opinion == "매도":
        return excess < 0
    if opinion == "보유":
        return abs(excess) <= NEUTRAL_BAND
    return None


def settle(report: dict, rows: List[dict], kospi: List[dict], today: Optional[date] = None) -> dict:
    """리포트 하나의 사후 성과. rows·kospi 는 오래된 날부터 {'d': date, 'c', 'h', 'l'}"""
    today = today or date.today()
    out: dict = {"opinion": report.get("opinion") or "", "target": price_of(report.get("target_price")),
                 "report_price": price_of(report.get("current_price")), "horizons": [], "chart": []}
    try:
        rd = to_date(report.get("report_date") or "")
    except ValueError:
        return {**out, "error": "리포트 작성일을 읽지 못했습니다."}
    out["report_date"] = rd.isoformat()
    base, kbase = _on_or_before(rows, rd), _on_or_before(kospi, rd)
    if not rows or not base or base["d"] < rd - timedelta(days=10):
        return {**out, "error": "작성일 무렵의 주가 자료가 없습니다."}
    if not kbase or kbase["d"] < rd - timedelta(days=10):
        return {**out, "error": "작성일 무렵의 KOSPI 자료가 없습니다."}
    out["base"] = {"date": base["d"].isoformat(), "close": base["c"], "kospi": kbase["c"]}
    last = min(rows[-1]["d"], kospi[-1]["d"])
    out["last_date"] = last.isoformat()
    out["latest"] = {"date": rows[-1]["d"].isoformat(), "close": rows[-1]["c"]}     # 가장 최근 거래일 종가 (리포트 비교 표, 2026-12-04)

    for n in HORIZONS:
        due = add_months(rd, n)
        h: dict = {"months": n, "due": due.isoformat()}
        if due > last:
            h["status"] = "기간 미도래" if due > today else "자료 없음"
        else:
            r, k = _on_or_before(rows, due), _on_or_before(kospi, due)
            ret = (r["c"] / base["c"] - 1) * 100
            kret = (k["c"] / kbase["c"] - 1) * 100
            ex = ret - kret
            h.update({"status": "ok", "date": r["d"].isoformat(), "close": r["c"], "ret": round(ret, 2), "kospi_ret": round(kret, 2),
                      "excess": round(ex, 2), "hit": hit_of(out["opinion"], ex)})
        out["horizons"].append(h)

    end = add_months(rd, 12)
    win = [x for x in rows if base["d"] < x["d"] <= min(end, last)]
    tgt, rp = out["target"], out["report_price"]
    split = bool(rp and not (SPLIT_RATIO[0] < rp / base["c"] < SPLIT_RATIO[1]))
    if split:
        out["reach"] = {"status": "비교 안 함", "why": "리포트에 적힌 주가와 작성일 종가의 단위가 달라(분할·병합 등) 목표주가와 비교하지 않았습니다."}
    elif not tgt:
        out["reach"] = {"status": "목표주가 없음"}
    else:
        up = tgt >= base["c"]
        first = next((x for x in win if (x["h"] if up else x["l"]) >= tgt), None) if up else next((x for x in win if x["l"] <= tgt), None)
        best = (max(win, key=lambda x: x["h"])["h"] if up else min(win, key=lambda x: x["l"])["l"]) if win else base["c"]
        if first:
            out["reach"] = {"status": "도달", "date": first["d"].isoformat(), "days": (first["d"] - rd).days, "up": up}
        else:
            out["reach"] = {"status": "미도달" if end <= last else "아직 도달 안 함", "best": best, "up": up,
                            "gap": round((tgt / best - 1) * 100, 2)}

    # 차트: 작성일 = 100 으로 맞춘 종목·KOSPI (작성일부터 12개월 또는 마지막 날까지)
    for x in [base] + win:
        k = _on_or_before(kospi, x["d"])
        out["chart"].append([x["d"].isoformat(), round(x["c"] / base["c"] * 100, 2), round(k["c"] / kbase["c"] * 100, 2) if k else None])
    if tgt and not split:
        out["target_index"] = round(tgt / base["c"] * 100, 2)
    return out


def summarize(items: List[dict]) -> dict:
    """여러 리포트의 기간별 적중 수와 평균 초과수익. 성과를 계산하지 못한 리포트는 뺀다"""
    ok = [x for x in items if not x.get("error")]
    by = []
    for n in HORIZONS:
        hs = [h for x in ok for h in x["horizons"] if h["months"] == n and h["status"] == "ok"]
        judged = [h for h in hs if h.get("hit") is not None]
        by.append({"months": n, "n": len(hs), "hits": sum(1 for h in judged if h["hit"]), "judged": len(judged),
                   "avg_excess": round(sum(h["excess"] for h in hs) / len(hs), 2) if hs else None})
    reach = [x["reach"] for x in ok if x.get("reach", {}).get("status") in ("도달", "미도달")]
    return {"n": len(ok), "by": by, "reach_n": len(reach), "reached": sum(1 for r in reach if r["status"] == "도달"),
            "warn": len(ok) < SAMPLE_MIN, "sample_min": SAMPLE_MIN}


# ---------- 주가 불러오기 ----------
def _norm(rows: List[dict]) -> List[dict]:
    out = []
    for r in rows:
        c = r.get("close", r.get("c"))
        if not c:
            continue
        d = r.get("date", r.get("d"))
        out.append({"d": to_date(d), "c": float(c), "h": float(r.get("high", r.get("h")) or c), "l": float(r.get("low", r.get("l")) or c)})
    out.sort(key=lambda x: x["d"])
    return out


def stock_rows(ticker: str) -> Tuple[List[dict], str]:
    from .dart import load_json
    from .toss import CACHE
    try:
        from .toss import daily
        rows = daily(ticker)
        if rows:
            return _norm(rows), "토스증권 수정주가"
    except Exception:                                   # noqa: BLE001 (연결·키 문제면 받아 둔 파일로)
        pass
    f = CACHE / "candles" / f"{ticker}.json"
    saved = (load_json(f) or {}).get("rows") if f.exists() else None
    if saved:
        rows = _norm(saved)
        # 받아 둔 날 뒤는 KRX 최근 시세로 이어 붙인다 (2026-12-04: 토스 연결이 막히면 현재 종가가 옛날 값으로 남았다)
        try:
            from .company import prices
            from .krx import Krx
            last = rows[-1]["d"]
            recent = [r for r in _norm(prices(Krx(), ticker, days=40)) if r["d"] > last]
            if recent:
                return rows + recent, "토스증권 수정주가 (받아 둔 자료) + KRX 최근 시세"
        except Exception:                               # noqa: BLE001 (못 붙여도 받아 둔 자료로 계산)
            pass
        return rows, "토스증권 수정주가 (받아 둔 자료)"
    from .company import history
    h = history(ticker, days=520)
    return _norm(h.get("rows") or []), "KRX 일별 시세"


def index_rows(sym: str = "KOSPI") -> Tuple[List[dict], str]:
    from .dart import load_json
    from .toss import CACHE
    try:
        from .toss import _ind_history, get
        rows = _ind_history(sym, get)
        if rows:
            return _norm(rows), f"토스증권 {sym} 지수"
    except Exception:                                   # noqa: BLE001
        pass
    f = CACHE / "indices" / f"{sym}.json"
    saved = (load_json(f) or {}).get("rows") if f.exists() else None
    return (_norm(saved), f"토스증권 {sym} 지수 (받아 둔 자료)") if saved else ([], "")


_KOSDAQ: Optional[set] = None


def market_of(ticker: str) -> str:
    """받아 둔 KRX 코스닥 일별 시세(가장 최근 파일)에 있으면 'KOSDAQ', 아니면 'KOSPI'"""
    global _KOSDAQ
    if _KOSDAQ is None:
        from .krx import CACHE as KRX_CACHE
        from .krx_history import code_of
        _KOSDAQ = set()
        for f in sorted(KRX_CACHE.glob("ksq_bydd_trd-*.json"), reverse=True)[:5]:
            try:
                rows = json.loads(f.read_text(encoding="utf-8")).get("rows") or []
            except (OSError, ValueError):
                continue
            if rows:
                _KOSDAQ = {code_of(r) for r in rows}
                break
    return "KOSDAQ" if ticker in _KOSDAQ else "KOSPI"


def demo_rows(report: dict, kospi: List[dict]) -> List[dict]:
    """데모 종목용 가상 주가: 작성일 30일 전부터 KOSPI 와 같은 날짜에, 정해진 씨앗으로 만든 값 (실행할 때마다 같다)"""
    start = to_date(report.get("report_date") or "20260101") - timedelta(days=30)
    p = price_of(report.get("current_price")) or 50_000.0
    rnd = random.Random(f"{report.get('ticker')}-{report.get('report_date')}")
    out = []
    for k in [x for x in kospi if x["d"] >= start]:
        p *= 1 + rnd.gauss(0.0009, 0.017)
        out.append({"d": k["d"], "c": round(p, -1), "h": round(p * (1 + abs(rnd.gauss(0, 0.008))), -1),
                    "l": round(p * (1 - abs(rnd.gauss(0, 0.008))), -1)})
    return out


def run(reports: List[dict], today: Optional[date] = None) -> dict:
    idx: Dict[str, Tuple[List[dict], str]] = {}
    cache: Dict[str, Tuple[List[dict], str]] = {}
    items = {}
    for r in reports:
        tk = str(r.get("ticker") or "")
        bench = "KOSPI" if tk == DEMO_TICKER else market_of(tk)
        if bench not in idx:
            idx[bench] = index_rows(bench)
        kospi, ksrc = idx[bench]
        if tk == DEMO_TICKER:
            rows, src = demo_rows(r, kospi), "가상 주가 (데모)"
        elif not re.fullmatch(r"[0-9A-Z]{6}", tk):
            items[r.get("id")] = {"error": "종목코드가 없습니다."}
            continue
        else:
            if tk not in cache:
                try:
                    cache[tk] = stock_rows(tk)
                except Exception:                           # noqa: BLE001
                    cache[tk] = ([], "")
            rows, src = cache[tk]
        res = settle(r, rows, kospi, today)
        res["source"] = src
        res["bench"] = bench
        res["bench_source"] = ksrc
        res["demo"] = tk == DEMO_TICKER
        items[r.get("id")] = res
    return {"items": items}


def main() -> int:
    try:
        body = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        body = {}
    out = run(body.get("reports") or [])
    # groups: {"이름": [리포트 id …]} 마다 합계 (화면: 이 종목 리포트, 전체 리포트)
    out["summary"] = {g: summarize([out["items"][i] for i in ids if i in out["items"]])
                      for g, ids in (body.get("groups") or {}).items()}
    sys.stdout.write(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
