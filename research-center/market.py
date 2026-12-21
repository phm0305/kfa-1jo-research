"""KFA study team 1: closing prices (FSC stock price API on data.go.kr) and common share counts (DART) as shared-table rows.

Both are appended after the engine's numbering by pipeline.build_bundle, so no existing rid or S# moves.

[한국어 안내] 이 파일은 고치지 않고 실행만 해요.
    price_records()   공공데이터포털 금융위 주식시세 API에서 연말 종가와 최근 종가, 최근 종가 날짜의 상장주식수를 받아요. 키가 없거나 실패하면 "주가 없음"을 남겨요
    share_records()   사업보고서의 보통주 발행주식수, 자기주식수, 유통주식수와 우선주 유통주식수를 받아요
    price_problem()   종가가 실행일보다 7일 넘게 오래됐는지 봐요
    preferred_records()  같은 회사의 상장 우선주를 찾아 종목별 종가와 상장주식수를 받아요 (시가총액에 더해요)
    owner_records()   지배주주순이익, 지배주주자본, 기본주당이익을 DART에서 받아요
    valuation_metrics()  EPS, BPS, 시가총액, PER, PBR을 계산해 지표 표 뒤에 붙여요
"""

import re
from datetime import date, time

import pandas as pd

from collect import (DART_REPORT, DART_URL, NOT_APPLICABLE, REVIEW, SAME_AS_DATE, CollectError, _dart_status,
                     collect_table, dart_corp, finalize, get_key, http_get, is_blank, to_number)
from engine import COMPUTED, METRIC_COLUMNS, with_ids

NO_PRICE = "DATA_GO_KR_KEY가 없어 주가 없음"
# The V1 path (.../GetStockSecuritiesInfoService/getStockPriceInfo) answered NO_OPENAPI_SERVICE_ERROR on 2026-12-19.
PRICE_URL = "https://apis.data.go.kr/1160100/GetStockSecuritiesInfoService_V2/getStockPriceInfo_V2"
PRICE_SOURCE = "금융위원회 주식시세정보 API (공공데이터포털)"
PRICE_PAGE = "https://www.data.go.kr/data/15094808/openapi.do"
PRICE_ROWS = 1000
SHARES_SOURCE = "DART 주식총수 현황 API"
SHARES_ITEMS = ("발행주식수(보통주)", "자기주식수(보통주)", "유통주식수(보통주)", "유통주식수(우선주)")
# Same value as the rule in prompts/valuation.md (4-1 현재 주가).
STALE_DAYS = 7
MARKET_CLOSE = time(15, 30)
DART_SOURCE = "DART 단일회사 전체 재무제표 API"
VALUATION_NAMES = ("EPS", "BPS", "시가총액", "PER", "PBR")
PRICE_METRICS = ("시가총액", "PER", "PBR")
CLOSE, LISTED = "종가", "상장주식수(보통주)"
PREF_CLOSE, PREF_LISTED = "우선주 종가", "우선주 상장주식수"
PREF_EXCLUDED = "우선주 제외"
PREF_TOLERANCE_PCT = 1
PER_SHARE_ITEMS = ("기본주당이익(연간)",)
# account_id -> (row name, statements it may come from); the same accounts also appear in SCE with other meanings.
OWNER_ITEMS = {
    "ifrs-full_ProfitLossAttributableToOwnersOfParent": ("지배주주순이익(연간)", ("IS", "CIS")),
    "ifrs-full_EquityAttributableToOwnersOfParent": ("지배주주자본", ("BS",)),
    "ifrs-full_BasicEarningsLossPerShare": ("기본주당이익(연간)", ("IS", "CIS")),
}


def pick_closes(prices, years, now):
    """Rows of a daily price table (date index) to keep: each finished year's last trading day, and the last
    trading day before `now`. Today's row before the close is an intraday price, so it is dropped."""
    days = prices.index.normalize()
    today = pd.Timestamp(now.date())
    settled = prices[(days < today) | ((days == today) & (now.time() >= MARKET_CLOSE))]
    if settled.empty:
        raise CollectError("확정된 종가가 하나도 없어요")
    picked = [settled[settled.index.year == y].index.max() for y in years if date(y, 12, 31) < now.date()]
    picked = sorted({d for d in picked if not pd.isna(d)} | {settled.index.max()})
    return settled.loc[picked]


# Ported from verifier/maesu-objection/tribunal/external/datagokr.py (fetch)
def fetch_quotes(key, **query):
    """Every row of the price API matching query, read page by page."""
    out, page = [], 1
    while True:
        resp = http_get(PRICE_URL, {"serviceKey": key, "resultType": "json", "numOfRows": PRICE_ROWS, "pageNo": page, **query})
        # Key errors come back as an XML notice, not JSON.
        if not resp.text.lstrip().startswith("{"):
            notice = "SERVICE_KEY_IS_NOT_REGISTERED" if "SERVICE_KEY" in resp.text else resp.text[:80]
            raise CollectError(f"공공데이터포털 안내: {notice} (키 승인 직후면 1~2시간 뒤 다시)")
        res = resp.json().get("response") or {}
        head = res.get("header") or {}
        if str(head.get("resultCode", "00")) not in ("00", "0"):
            raise CollectError(f"공공데이터포털 오류: {str(head.get('resultMsg', ''))[:60]}")
        body = res.get("body") or {}
        items = (body.get("items") or {}).get("item") or []
        if isinstance(items, dict):
            items = [items]
        out += items
        if page * PRICE_ROWS >= int(body.get("totalCount") or 0) or not items:
            return out
        page += 1


def _code(quote):
    return str(quote.get("srtnCd", "")).zfill(6)


def fetch_closes(stock_code, begin, end, key):
    """Daily closes from begin up to, not including, end (YYYYMMDD) as a date-indexed table with the listed share
    count (None when unreadable), only rows whose code is exactly stock_code."""
    out = {}
    for it in fetch_quotes(key, likeSrtnCd=stock_code, beginBasDt=begin, endBasDt=end):
        close, problem = to_number(it.get("clpr"))
        if _code(it) == stock_code and not problem and close:
            out[str(it.get("basDt"))] = (close, _count(it, "lstgStCnt"))
    return pd.DataFrame(list(out.values()), columns=["Close", "Listed"], dtype=object,
                        index=pd.to_datetime(list(out), format="%Y%m%d")).sort_index()


def price_records(stock_code, stock_name, years, now):
    """Each finished year's last close and the latest settled close as shared-table rows (pick_closes rules), then the
    common shares listed on that latest day when the API gives a readable count.
    Without a key, or when the API fails, it raises and the run goes on without a price."""
    key = get_key("DATA_GO_KR_KEY")
    if not key:
        raise CollectError(NO_PRICE)
    closes = fetch_closes(stock_code, f"{min(years)}1201", now.strftime("%Y%m%d"), key)
    if closes.empty:
        raise CollectError(f"공공데이터포털에 {stock_code} 종가가 없어요")
    picked = pick_closes(closes, years, now)
    meta = dict(level=1, source=PRICE_SOURCE, source_url=PRICE_PAGE, reliability="상", basis=NOT_APPLICABLE,
                disclosed=SAME_AS_DATE, stock_code=stock_code, stock_name=stock_name)
    rows = collect_table(picked, {"Close": (CLOSE, "원")}, **meta)
    if not picked["Listed"].iloc[-1]:
        return rows
    return pd.concat([rows, collect_table(picked.iloc[-1:], {"Listed": (LISTED, "주")}, **meta)], ignore_index=True)


def preferred_records(stock_code, stock_name, base_date):
    """The close and listed share count on base_date of each listed preferred share, two rows per share; an empty
    table when the company has none. A preferred share's code is the common code with a last character other than 0:
    true of all 108 preferred shares and no common share among the 2,880 stocks listed on 2026-12-18."""
    key = get_key("DATA_GO_KR_KEY")
    if not key:
        raise CollectError(NO_PRICE)
    quotes = fetch_quotes(key, likeSrtnCd=stock_code[:5], basDt=base_date.replace("-", ""))
    if stock_code not in map(_code, quotes):
        raise CollectError(f"공공데이터포털에 {base_date} {stock_code} 시세가 없어 우선주를 찾지 못함")
    out = []
    for it in sorted(quotes, key=_code):
        if _code(it)[:5] != stock_code[:5] or _code(it).endswith("0"):
            continue
        name = f"{str(it.get('itmsNm', '')).strip()} {_code(it)}"
        close, listed = _count(it, "clpr"), _count(it, "lstgStCnt")
        if not close or not listed:
            raise CollectError(f"{name}의 종가나 상장주식수를 읽지 못함: {it.get('clpr')}, {it.get('lstgStCnt')}")
        out += [{"항목": f"{PREF_CLOSE}({name})", "값": close, "단위": "원"},
                {"항목": f"{PREF_LISTED}({name})", "값": listed, "단위": "주"}]
    if not out:
        return pd.DataFrame()
    return finalize(pd.DataFrame(out), level=1, source=PRICE_SOURCE, source_url=PRICE_PAGE, reliability="상",
                    basis=NOT_APPLICABLE, base_date=base_date, disclosed=SAME_AS_DATE, stock_code=stock_code, stock_name=stock_name)


def current_price(prices):
    """The latest close row of the common share, or None."""
    closes = prices if prices.empty else prices[prices["항목"] == CLOSE]
    return None if closes.empty else closes.loc[closes["기준일"].idxmax()]


def price_problem(prices, today):
    """'' when the latest close is at most STALE_DAYS old, else the reason the valuation gap cannot be trusted."""
    row = current_price(prices)
    days = (today - date.fromisoformat(row["기준일"])).days
    if days <= STALE_DAYS:
        return ""
    return f"종가 기준일 {row['기준일']}이 실행일 {today}보다 {days}일 오래됨({STALE_DAYS}일 넘음)"


def _count(row, key):
    value, problem = to_number(row.get(key))
    return None if problem else value


def share_records(stock_code, stock_name, year, api_key):
    """Common shares at the year's annual-report date: issued (Ⅳ), treasury (Ⅴ), outstanding = issued - treasury.
    DART's own outstanding figure (Ⅵ) must equal that difference, or the rows are not used."""
    corp_code = dart_corp(stock_code, api_key)[0]
    data = http_get(f"{DART_URL}/stockTotqySttus.json", {"crtfc_key": api_key, "corp_code": corp_code,
                                                         "bsns_year": str(year), "reprt_code": DART_REPORT[4]}).json()
    _dart_status(data)
    row, preferred = _share_rows(data.get("list") or [])
    # isu_stock_totqy is the charter's authorized total (Ⅰ), not the issued count; istc_totqy is Ⅳ.
    issued, outstanding = _count(row, "istc_totqy"), _count(row, "distb_stock_co")
    treasury = _count(row, "tesstk_co")
    if treasury is None and issued is not None and issued == outstanding:
        treasury = 0
    if None in (issued, treasury, outstanding):
        raise CollectError(f"DART 주식총수 현황의 보통주 숫자를 읽지 못했어요: 발행 {row.get('istc_totqy')}, "
                           f"자기주식 {row.get('tesstk_co')}, 유통 {row.get('distb_stock_co')}")
    if issued - treasury != outstanding:
        raise CollectError(f"DART 유통주식수 {outstanding:,.0f}가 발행 {issued:,.0f} - 자기주식 {treasury:,.0f}와 달라요")
    counts = [_count(r, "distb_stock_co") for r in preferred]
    if None in counts:
        raise CollectError(f"DART 주식총수 현황의 우선주 유통주식수를 읽지 못했어요: {[r.get('distb_stock_co') for r in preferred]}")
    rcept_no = row["rcept_no"]
    table = pd.DataFrame({"항목": SHARES_ITEMS, "값": (issued, treasury, outstanding, sum(counts))})
    rows = finalize(table, level=1, source=SHARES_SOURCE,
                    source_url=f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={rcept_no}", reliability="상",
                    basis=NOT_APPLICABLE, base_date=row["stlm_dt"], disclosed=rcept_no[:8], unit="주",
                    stock_code=stock_code, stock_name=stock_name,
                    note="유통주식수는 발행주식수 - 자기주식수로 계산, DART 유통주식수와 같음"
                         + ("" if row["se"].strip() == "보통주" else f" (DART 줄 이름: {row['se'].strip()})"))
    rows.loc[rows["항목"] == SHARES_ITEMS[3], "비고"] = (
        "우선주 유통주식수 " + (", ".join(f"{r['se'].strip()} {n:,.0f}주" for r, n in zip(preferred, counts)) or "0주 (우선주 줄 없음)")
        + ", DART 유통주식수 칸의 합")
    return rows


def _share_rows(rows):
    """(common row, preferred rows) of DART's share table. The common-share row: Companies name it 보통주, 의결권 있는 보통주 (IBK) or
    의결권 있는 주식 (Celltrion, Lotte Chilsung), so it is the one row that is neither a total, a note, a row with no
    numbers (HYBE's empty 종류주식) nor a preferred share. A row that does not say 보통주 counts only when every
    preferred row with numbers is named 의결권 없는 (its voting counterpart)."""
    name = lambda r: re.sub(r"\s", "", r.get("se") or "")
    rows = [r for r in rows if name(r) not in ("합계", "비고")
            and any(_count(r, k) is not None for k in ("istc_totqy", "tesstk_co", "distb_stock_co"))]
    preferred = [r for r in rows if "우선주" in name(r) or "의결권없는" in name(r)]
    common = [r for r in rows if r not in preferred]
    if len(common) != 1:
        raise CollectError(f"DART 주식총수 현황에서 보통주 줄을 하나로 못 고름: {[r.get('se') for r in common]}")
    if "보통주" not in name(common[0]) and any("의결권없는" not in name(r) for r in preferred):
        raise CollectError(f"DART 주식총수 현황의 '{common[0].get('se')}' 줄은 보통주라는 말이 없고 우선주 줄에 숫자가 있어 쓰지 않아요")
    return common[0], preferred


def owner_records(stock_code, stock_name, year, api_key, sources):
    """Consolidated rows the engine does not pick: the parent owners' net income and equity, and basic EPS.
    They come from the same annual-report filing as the engine's rows, so they carry that filing's existing S#."""
    corp_code = dart_corp(stock_code, api_key)[0]
    data = http_get(f"{DART_URL}/fnlttSinglAcntAll.json", {"crtfc_key": api_key, "corp_code": corp_code,
                                                            "bsns_year": str(year), "reprt_code": DART_REPORT[4],
                                                            "fs_div": "CFS"}).json()
    _dart_status(data)
    out = []
    for account, (name, statements) in OWNER_ITEMS.items():
        hit = next((r for r in data.get("list") or [] if r.get("account_id") == account and r.get("sj_div") in statements), None)
        rcept_no = (hit or {}).get("rcept_no") or data["list"][0].get("rcept_no", "")
        out.append({"항목": name, "값": hit.get("thstrm_amount") if hit else None, "단위": "원",
                    "기준일": f"{year}-12-31", "공시일": rcept_no[:8],
                    "출처 URL": f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={rcept_no}",
                    "비고": "기준일은 12월 결산 가정" if hit else f"이 회사 공시에서 표준 계정({account})을 못 찾음"})
    rows = with_ids(finalize(pd.DataFrame(out), level=1, source=DART_SOURCE, reliability="상", basis="연결",
                             stock_code=stock_code, stock_name=stock_name))
    ids = {(s["출처"], s["출처 URL"]): s["source_id"] for _, s in sources.iterrows()}
    rows["source_id"] = [ids.get((r["출처"], r["출처 URL"])) for _, r in rows.iterrows()]
    if rows["source_id"].isna().any():
        raise CollectError(f"{year} 사업보고서 출처 번호를 못 찾았어요: {rows['출처 URL'].iloc[0]}")
    return rows


def _one(table, item, base_date=None):
    if table.empty:
        return None
    hit = table[(table["항목"] == item) & ((table["기준일"] == base_date) if base_date else True)]
    return hit.iloc[0] if len(hit) == 1 else None


def _preferred_note(quotes, listed, preferred, error):
    """What a reader must know about the preferred part of the market cap, or "" when it agrees with DART."""
    dart = 0 if preferred is None or is_blank(preferred["값"]) else float(preferred["값"])
    if not quotes:
        if not dart:
            return ""
        return f"{PREF_EXCLUDED}: {error or '주가 API에 상장된 우선주가 없음'} (DART 우선주 유통주식수 {dart:,.0f}주)"
    if abs(listed - dart) <= dart * PREF_TOLERANCE_PCT / 100:
        return ""
    gap = f"{listed - dart:+,.0f}주" + (f", {(listed / dart - 1) * 100:+.2f}%" if dart else "")
    return (f"우선주 상장주식수 합 {listed:,.0f}주({quotes[0][0]['기준일']})가 DART 우선주 유통주식수 {dart:,.0f}주"
            + (f"({preferred['기준일']})" if preferred is not None else "") + f"와 다름({gap})")


def valuation_metrics(records, prices, shares, stale, year, first_number, missing_note="", preferred_error=""):
    """EPS, BPS (parent owners' share over outstanding common plus preferred shares, as DART's basic EPS divides it),
    market cap (close x listed shares, summed over the common share and each preferred share in prices), PER and PBR
    (the common close over EPS and BPS), as engine metric rows numbered from first_number. Without a listed count, as
    with a member's dummy close, the common part uses DART's year-end issued shares and says so.
    A market cap without its preferred shares, or whose preferred count is off DART's, keeps its value and says so in 이유.
    A metric without a usable input keeps no value and says why, as engine metrics do: a missing, flagged (확인 필요)
    or non-positive input, and for the price-based three a stale close."""
    base = f"{year}-12-31"
    ni, equity = _one(records, "지배주주순이익(연간)", base), _one(records, "지배주주자본", base)
    issued, outstanding = _one(shares, SHARES_ITEMS[0]), _one(shares, SHARES_ITEMS[2])
    preferred = _one(shares, SHARES_ITEMS[3])
    price = current_price(prices)
    pref = "" if preferred is None else f" {preferred['값']:,.0f}주"
    per_share = f"(유통주식수(보통주) + 유통주식수(우선주){pref})"
    # DART's basic EPS splits the parent owners' income over common and preferred shares (Samsung 2025 notes:
    # 6,605원 for both), so dividing by common shares alone overstated Samsung's EPS by 15%.
    way = ". 회사 공시 기본주당이익과 같은 방식으로 우선주에도 나눔(공시는 가중평균 주식수, 여기는 연말 주식수)"
    items = [] if prices.empty else prices.loc[prices["항목"].str.startswith(f"{PREF_CLOSE}("), "항목"]
    quotes = [(_one(prices, item), _one(prices, item.replace(PREF_CLOSE, PREF_LISTED, 1))) for item in items]
    listed = None if price is None else _one(prices, LISTED, price["기준일"])
    count, count_name = (issued, SHARES_ITEMS[0]) if listed is None else (listed, LISTED)
    cap_in = {"주가": price, "보통주 주식수": count,
              **{row["항목"]: row for pair in quotes for row in pair}}
    pairs = [(close["항목"], n["항목"]) for close, n in quotes]
    cap = lambda v: v["주가"] * v["보통주 주식수"] + sum(v[close] * v[n] for close, n in pairs)
    names = ", ".join(close[len(PREF_CLOSE) + 1:-1] for close, _ in pairs)
    cap_formula = f"종가 × {count_name}" + (f" + 우선주 종목별 종가 × 상장주식수의 합({names})" if pairs else "")
    note = "" if price is None else "; ".join(filter(None, [
        "" if listed is not None else "보통주 상장주식수를 못 받아 DART 연말 발행주식수로 계산",
        _preferred_note(quotes, sum(float(n["값"]) for _, n in quotes), preferred, preferred_error)]))
    shares_in = {"유통주식수": outstanding, "우선주 유통주식수": preferred}
    total = lambda v: v["유통주식수"] + v["우선주 유통주식수"]
    specs = [
        ("EPS", "원", f"지배주주순이익(연간) ÷ {per_share}{way}", {"지배주주순이익": ni, **shares_in},
         ("유통주식수",), lambda v: v["지배주주순이익"] / total(v), base),
        ("BPS", "원", f"지배주주자본 ÷ {per_share}{way}", {"지배주주자본": equity, **shares_in},
         ("유통주식수",), lambda v: v["지배주주자본"] / total(v), base),
        ("시가총액", "원", cap_formula, cap_in, ("보통주 주식수",), cap, None),
        ("PER", "배", f"보통주 종가 ÷ EPS (EPS = 지배주주순이익(연간) ÷ {per_share}). 시가총액 ÷ 순이익이 아님: "
         "시가총액에는 자기주식이 들어가 공시·증권사 기준과 달라짐",
         {"주가": price, "지배주주순이익": ni, **shares_in}, ("지배주주순이익", "유통주식수"),
         lambda v: v["주가"] / (v["지배주주순이익"] / total(v)), None),
        ("PBR", "배", f"종가 ÷ BPS (BPS = 지배주주자본 ÷ {per_share})",
         {"주가": price, "지배주주자본": equity, **shares_in}, ("지배주주자본", "유통주식수"),
         lambda v: v["주가"] / (v["지배주주자본"] / total(v)), None),
    ]
    out = []
    for n, (name, unit, formula, inputs, positive, compute, base_date) in enumerate(specs, first_number):
        found = [row for row in inputs.values() if row is not None]
        missing = [label for label, row in inputs.items() if row is None or is_blank(row["값"])]
        reasons = [f"{label} 없음" for label in missing]
        if missing_note and set(missing) & {"지배주주순이익", "지배주주자본"}:
            reasons.append(missing_note)
        if price is not None and "주가" in inputs and stale:
            reasons.append(f"주가 검증 실패: 종가가 {STALE_DAYS}일 넘게 오래됨")
        reasons += [f"{label}이(가) 0 이하라 {name} 보류" for label in positive
                    if label not in missing and float(inputs[label]["값"]) <= 0]
        flagged = [row["항목"] for row in found if row["상태"] == REVIEW]
        if flagged:
            reasons.append(f"입력 줄이 확인 필요: {', '.join(flagged)}")
        value = None if reasons else float(compute({k: float(r["값"]) for k, r in inputs.items()}))
        out.append({"metric_id": f"M{n}", "지표": name, "값": value, "단위": unit, "계산식": formula,
                    "입력 rid": [row["rid"] for row in found],
                    "source_id": sorted({row["source_id"] for row in found}, key=lambda s: int(s[1:])),
                    "기준일": base_date or (price["기준일"] if price is not None else base),
                    "상태": REVIEW if reasons else COMPUTED,
                    "이유": "; ".join([*reasons, *([note] if note and name == "시가총액" else [])])})
    metrics = pd.DataFrame(out, columns=METRIC_COLUMNS)
    metrics["값"] = pd.Series([row["값"] for row in out], dtype=object)
    return metrics
