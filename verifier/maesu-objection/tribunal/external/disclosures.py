"""종목정보 > 공시 (2026-12-04 사용자): DART 공시 검색(list.json)으로 한 회사의 공시 목록. AI를 쓰지 않는다.

- 기간: 1개월 · 3개월 · 1년, 종류: 전체 · 정기공시(A) · 주요사항보고(B) · 발행공시(C) · 지분공시(D) · 기타공시(E) · 거래소공시(I)
- 기간 직접 지정(시작일~종료일)도 된다 (2026-12-04 사용자)
- 최신순, 기간 안의 공시를 모두 받는다 (2026-12-04 사용자: 한도 없앰. 100건씩 쪽을 넘긴다. 큰 회사 1년이면 30쪽쯤)
- 같은 조건은 10분 동안 .cache/dart_list/ 에 저장한 결과를 쓴다
  (Dart.get 의 일주일 저장은 오늘 나온 공시를 놓치므로 쓰지 않는다)
- 비고(rm): '정'은 정정 공시가 있음, '철'은 철회된 공시, '연'은 연결 부분 포함
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from datetime import date, timedelta
from typing import Callable, Optional

from .dart import Dart, DartError
from ..llm import ROOT

CACHE = ROOT / ".cache" / "dart_list"
FRESH_SEC = 600
PERIODS = {"1m": 31, "3m": 92, "1y": 366}
KINDS = {"A": "정기공시", "B": "주요사항보고", "C": "발행공시", "D": "지분공시", "E": "기타공시", "I": "거래소공시"}
REMARK = {"정": "정정", "철": "철회", "연": "연결"}
PAGES = 300                  # 안전장치(3만 건). 실제로는 DART 가 알려 준 쪽 수까지만 부른다


def rows_to_items(rows: list) -> list:
    out = []
    for r in rows:
        no = str(r.get("rcept_no", ""))
        d = str(r.get("rcept_dt", ""))
        if len(no) != 14 or len(d) != 8:
            continue
        out.append({"date": f"{d[:4]}-{d[4:6]}-{d[6:]}", "title": " ".join(str(r.get("report_nm", "")).split()),
                    "filer": str(r.get("flr_nm", "")).strip(), "rcept_no": no,
                    "url": f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={no}",
                    "tags": [REMARK[c] for c in str(r.get("rm", "")) if c in REMARK]})
    out.sort(key=lambda x: (x["date"], x["rcept_no"]), reverse=True)
    return out


def span(period: str, start: str, end: str, today: date) -> tuple:
    """(시작일, 종료일). start·end(YYYY-MM-DD)가 있으면 그 기간, 없으면 오늘부터 거꾸로 period"""
    if start or end:
        try:
            a = date.fromisoformat(start) if start else today - timedelta(days=PERIODS["1y"])
            b = min(date.fromisoformat(end), today) if end else today
        except ValueError:
            raise DartError("날짜는 2026-11-01 처럼 넣어 주세요.") from None
        if a > b:
            raise DartError("시작일이 종료일보다 늦습니다.")
        return a, b
    return today - timedelta(days=PERIODS.get(period, PERIODS["3m"])), today


def disclosures(ticker: str, period: str = "3m", kind: str = "", today: Optional[date] = None,
                get: Optional[Callable[[dict], dict]] = None, start: str = "", end: str = "") -> dict:
    """한 종목의 공시 목록 {company, items:[{date,title,filer,url,tags}], total, period, kind}"""
    today = today or date.today()
    a, b = span(period, start, end, today)
    kind = kind if kind in KINDS else ""
    dart = Dart() if get is None else None
    corp = (dart.corp_by_stock(ticker) if dart else {"corp_code": "00000000", "corp_name": "가상"}) or {}
    if not corp.get("corp_code"):
        return {"error": "DART에서 이 종목의 회사를 찾지 못했습니다.", "items": []}
    params = {"corp_code": corp["corp_code"], "bgn_de": a.strftime("%Y%m%d"), "end_de": b.strftime("%Y%m%d"), "page_count": "100", **({"pblntf_ty": kind} if kind else {})}
    f = CACHE / f"{hashlib.sha1(json.dumps(params, sort_keys=True).encode()).hexdigest()[:20]}.json"
    if get is None and f.exists():
        try:
            saved = json.loads(f.read_text(encoding="utf-8"))
            if time.time() - saved.get("ts", 0) < FRESH_SEC:
                return saved["data"]
        except (OSError, ValueError, KeyError):
            pass
    if get is None:
        def get(p: dict) -> dict:
            return json.loads(dart._raw("list.json", p).decode("utf-8"))
    rows, total = [], 0
    for page in range(1, PAGES + 1):
        body = get({**params, "page_no": str(page)})
        status = str(body.get("status", ""))
        if status == "013":                              # 그 기간에 공시 없음
            break
        if status != "000":
            raise DartError(str(body.get("message") or f"DART 오류 코드 {status}"))
        rows += body.get("list") or []
        total = int(body.get("total_count") or len(rows))
        if page >= int(body.get("total_page") or 1):
            break
    data = {"company": corp.get("corp_name", ""), "items": rows_to_items(rows), "total": total,
            "period": "range" if (start or end) else period if period in PERIODS else "3m", "kind": kind,
            "start": a.isoformat(), "end": b.isoformat()}
    if dart is not None:
        try:
            CACHE.mkdir(parents=True, exist_ok=True)
            f.write_text(json.dumps({"ts": time.time(), "data": data}, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
    return data


def main(argv) -> int:
    """python -m tribunal.external.disclosures <종목코드> [1m|3m|1y] [A|B|C|D|E|I] [시작일] [종료일]"""
    arg = lambda i, d="": argv[i] if len(argv) > i else d   # noqa: E731
    try:
        out = disclosures(arg(0), arg(1, "3m"), arg(2), start=arg(3), end=arg(4))
    except DartError as e:
        out = {"error": str(e), "items": []}
    except Exception:                                   # noqa: BLE001 (키 없음·연결 실패를 화면에 짧게)
        out = {"error": "DART 공시 목록을 받지 못했습니다.", "items": []}
    sys.stdout.write(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
