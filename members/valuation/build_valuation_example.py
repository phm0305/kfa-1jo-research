"""밸류에이션 예시 화면 만들기 — 실행할 때마다 최신 공시·종가로 다시 계산 (Gemini 호출 없음).

엔진요청서 0번 1~3순위(과거 지배주주 실적, 시장 지표 전달, 종가 시계열)가 반영된 4쪽을 미리 본다.
  1) DART에서 가장 최근 사업보고서 연도를 스스로 찾고, 최근 3개 연도의 지배주주 실적·주식수·배당을 받는다.
  2) 공공데이터포털에서 각 연도 마지막 거래일 종가와 오늘 기준 최신 확정 종가를 받는다.
  3) 15열 공통 표 형식 CSV(valuation_example_<종목코드>.csv)로 저장하고, 그 CSV만으로 계산해 HTML을 만든다.
목표 배수는 센터장 확정 전 시험값으로, 지시서 2번의 '자기 과거 유효 배수(3개 이상) 중앙값'을 쓴다.
비교기업은 --peers로 받은 예시 표본이며 기업분석 확정이 필요하다.

레포 맨 위 폴더에서:
    py run.py --member valuation --stock 004370 --year <최근 사업연도>      # 화면 바탕이 될 실행 (한 번)
    py run.py --member valuation --render-only
    .venv\\Scripts\\python.exe members/valuation/build_valuation_example.py --stock 004370 --peers 007310,003230
    (--offline: 다시 받지 않고 저장된 CSV로만 계산)
"""
import argparse
import csv
import json
import os
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path
from statistics import median

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
DATA = re.compile(r'(<script type="application/json" id="report-data">)(.*?)(</script>)', re.S)
COLS = ["종목코드", "종목명", "항목", "값", "단위", "기준", "기준일", "공시일", "출처", "출처 URL",
        "신뢰도", "수집 방법", "수집 시각", "상태", "비고"]
DART_FS, DART_SH, DART_DIV = "DART 단일회사 전체 재무제표 API", "DART 주식총수 현황 API", "DART 배당에 관한 사항 API"
PRICE, PRICE_URL = "금융위원회 주식시세정보 API (공공데이터포털)", "https://www.data.go.kr/data/15094808/openapi.do"
YEARS = 3


# ---------------------------------------------------------------- 1. 최신 데이터 받기 (엔진 함수는 읽기만)
def fetch(code, peers, csv_path):
    os.chdir(ROOT)
    sys.path[:0] = [str(ROOT / "engine"), str(ROOT / "research-center")]
    from collect import DART_ITEMS, DART_REPORT, DART_URL, KST, CollectError, _dart_status, dart_corp, get_key, http_get, to_number
    from market import OWNER_ITEMS, fetch_closes, pick_closes, share_records

    dart, price_key = get_key("DART_API_KEY"), get_key("DATA_GO_KR_KEY")
    if not dart or not price_key:
        raise SystemExit("DART_API_KEY와 DATA_GO_KR_KEY가 .env에 있어야 해요.")
    now = datetime.now(KST)
    stamp = now.isoformat(timespec="seconds")
    rows = []

    def add(c, n, item, value, unit, basis, base, disclosed, source, url, note=""):
        rows.append([c, n, item, value, unit, basis, base, disclosed, source, url, "상", "1 공식 API", stamp, "형식 통과", note])

    def annual(c, year):
        corp, name = dart_corp(c, dart)[:2]
        data = http_get(f"{DART_URL}/fnlttSinglAcntAll.json", {"crtfc_key": dart, "corp_code": corp, "bsns_year": str(year),
                                                                "reprt_code": DART_REPORT[4], "fs_div": "CFS"}).json()
        _dart_status(data)
        found = data.get("list") or []
        wanted = {k: v[0] for k, v in OWNER_ITEMS.items()} | {
            k: f"{v[0]}(연간)" if v[0] in ("매출액", "영업이익") else None for k, v in DART_ITEMS.items()}
        values = {}
        for account, item in wanted.items():
            if not item:
                continue
            hit = next((r for r in found if r.get("account_id") == account and r.get("sj_div") in ("IS", "CIS", "BS")), None)
            if hit:
                values[item] = to_number(hit.get("thstrm_amount"))[0]
        return name, found[0].get("rcept_no", ""), values

    def dividend(c, year, rcept):
        corp = dart_corp(c, dart)[0]
        data = http_get(f"{DART_URL}/alotMatter.json", {"crtfc_key": dart, "corp_code": corp, "bsns_year": str(year),
                                                         "reprt_code": DART_REPORT[4]}).json()
        if data.get("status") != "000":
            return None
        hit = next((r for r in data.get("list") or [] if "주당 현금배당금" in (r.get("se") or "")
                    and (r.get("stock_knd") or "보통주") == "보통주"), None)
        return to_number(hit.get("thstrm"))[0] if hit else None

    # 가장 최근 사업보고서 연도: 올해-1부터 거꾸로 찾는다.
    latest = None
    for year in (now.year - 1, now.year - 2):
        try:
            annual(code, year)
            latest = year
            break
        except CollectError:
            continue
    if latest is None:
        raise SystemExit(f"{code}의 최근 사업보고서를 DART에서 찾지 못했어요.")
    years = list(range(latest - YEARS + 1, latest + 1))

    def company(c, wanted_years):
        got = []
        for year in wanted_years:
            try:
                name, rcept, values = annual(c, year)
                shares = share_records(c, name, year, dart)
            except CollectError as e:
                print(f"  - {c} {year}: 건너뜀 ({e})")
                continue
            url = f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={rcept}"
            for item, value in values.items():
                add(c, name, item, value, "원", "연결", f"{year}-12-31", rcept[:8], DART_FS, url)
            for _, s in shares.iterrows():
                add(c, name, s["항목"], s["값"], "주", "해당 없음", s["기준일"], s["공시일"], DART_SH, s["출처 URL"])
            got.append((year, name, rcept))
        return got

    target = company(code, years)
    name = target[-1][1]
    dps = dividend(code, latest, target[-1][2])
    if dps is not None:
        add(code, name, "주당 현금배당금(보통주)", dps, "원", "해당 없음", f"{latest}-12-31", target[-1][2][:8], DART_DIV,
            f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={target[-1][2]}")

    closes = pick_closes(fetch_closes(code, f"{years[0]}1201", now.strftime("%Y%m%d"), price_key), years, now)
    price_day = closes.index.max()
    for day, close in closes["Close"].items():
        add(code, name, "종가", close, "원", "해당 없음", day.strftime("%Y-%m-%d"), day.strftime("%Y%m%d"), PRICE, PRICE_URL,
            "평가 기준 확정 종가" if day == price_day else "해당 연도 마지막 거래일")

    for peer in peers:
        got = company(peer, [latest])
        if not got:
            continue
        # 조회 끝 날짜는 포함되지 않을 수 있어 평가일 전후로 넓게 받고 같은 거래일만 고른다.
        window = fetch_closes(peer, (price_day - timedelta(days=10)).strftime("%Y%m%d"), now.strftime("%Y%m%d"), price_key)
        same_day = window[window.index.normalize() == price_day.normalize()]
        if same_day.empty:
            print(f"  - {peer}: {price_day:%Y-%m-%d} 종가 없음, 비교에서 제외")
            continue
        add(peer, got[0][1], "종가", float(same_day["Close"].iloc[-1]), "원", "해당 없음", f"{price_day:%Y-%m-%d}",
            f"{price_day:%Y%m%d}", PRICE, PRICE_URL, "비교 종가(평가 기준일과 같은 거래일)")

    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f).writerows([COLS, *rows])
    print(f"최신 데이터: {csv_path.name} {len(rows)}줄 (사업연도 {years[0]}~{latest}, 종가 {price_day:%Y-%m-%d})")


# ---------------------------------------------------------------- 2. CSV만으로 계산
def won(x):
    return f"{x:,.0f}원"


def eok(x):
    return f"{x / 1e8:,.0f}"


def times(x):
    return f"{x:,.2f}배"


def pct(x, sign=False):
    return f"{x * 100:+.2f}%" if sign else f"{x * 100:.2f}%"


def build(code, peers, csv_path, out_path):
    table = {}
    with csv_path.open(encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            table[(r["종목코드"], r["항목"], r["기준일"])] = r

    def get(c, item, day):
        row = table.get((c, item, day))
        return float(row["값"]) if row and row["값"] not in ("", None) else None

    def name_of(c):
        return next((r["종목명"] for (k, _, _), r in table.items() if k == c), c)

    def fy(c, item, year):
        return get(c, item, f"{year}-12-31")

    years = sorted({int(d[:4]) for (c, i, d) in table if c == code and i == "지배주주순이익(연간)"})
    if not years:
        raise SystemExit(f"{csv_path.name}에 {code}의 재무가 없어요. --offline 없이 다시 실행하세요.")
    latest = years[-1]
    closes = sorted((d, float(r["값"])) for (c, i, d), r in table.items() if c == code and i == "종가")
    price_day, price = closes[-1]
    year_end_close = {int(d[:4]): v for d, v in closes[:-1] if int(d[:4]) in years}
    name = name_of(code)

    def per_share(c, year):
        ni, eq, sh = fy(c, "지배주주순이익(연간)", year), fy(c, "지배주주자본", year), fy(c, "유통주식수(보통주)", year)
        return (ni / sh if ni and sh else None, eq / sh if eq and sh else None)

    # 자기 과거 배수
    history, pers, pbrs = [], [], []
    for year in years:
        eps, bps = per_share(code, year)
        close = year_end_close.get(year)
        if close and eps and eps > 0 and bps and bps > 0:
            pers.append(close / eps)
            pbrs.append(close / bps)
            history.append([str(year), won(close), times(close / eps), times(close / bps)])
    target_per = median(pers) if len(pers) >= 3 else None
    target_pbr = median(pbrs) if len(pbrs) >= 3 else None
    if history:
        history.append([f"{len(pers)}년 중앙값", "—", times(median(pers)), times(median(pbrs))])

    # 현재 시장 배수
    eps_now, bps_now = per_share(code, latest)
    issued = fy(code, "발행주식수(보통주)", latest)
    market = [{"label": "EPS", "value": eps_now, "unit": "원", "id": f"FY{latest}"},
              {"label": "BPS", "value": bps_now, "unit": "원", "id": f"FY{latest}"}]
    if issued:
        market.append({"label": "시가총액", "value": price * issued, "unit": "원", "id": "종가×발행주식수"})
    market += [{"label": "PER", "value": price / eps_now, "unit": "배", "id": "종가÷EPS"},
               {"label": "PBR", "value": price / bps_now, "unit": "배", "id": "종가÷BPS"}]

    # 동종기업
    def roe(c):
        ni, eq = fy(c, "지배주주순이익(연간)", latest), fy(c, "지배주주자본", latest)
        return ni / eq if ni and eq else None

    peer_raw = []
    for c in peers:
        eps, bps = per_share(c, latest)
        close = get(c, "종가", price_day)
        if eps and eps > 0 and bps and close:
            peer_raw.append([name_of(c), close / eps, close / bps, roe(c)])
    peers_rows = [[f"{name} (대상)", times(price / eps_now), times(price / bps_now), pct(roe(code))]]
    peers_rows += [[r[0], times(r[1]), times(r[2]), pct(r[3])] for r in peer_raw]
    peer_note = f"FY{latest} 연결 실적·{price_day} 종가 기준, ROE = 지배주주순이익 ÷ 기말 지배주주자본. 비교기업은 예시 선정(기업분석 확정 전)."
    if len(peer_raw) >= 2:
        peers_rows.append([f"비교 {len(peer_raw)}사 중앙값", times(median(r[1] for r in peer_raw)),
                           times(median(r[2] for r in peer_raw)), "—"])
        outlier = max(peer_raw, key=lambda r: abs(r[3] - roe(code)))
        if abs(outlier[3] - roe(code)) > 0.15:
            peer_note += f" {outlier[0]}는 ROE {pct(outlier[3])}로 대상과 수익성 차이가 커 중앙값의 대표성이 낮습니다."
    peer_note += " 목표 배수에는 자기 과거 배수 중앙값을 씁니다." if target_per else ""

    # 전망 (지시서 3-4: 확인된 연도의 최저·최고값)
    sales = {y: fy(code, "매출액(연간)", y) for y in years if fy(code, "매출액(연간)", y)}
    op = {y: fy(code, "영업이익(연간)", y) for y in years if fy(code, "영업이익(연간)", y)}
    growth = {y: sales[y] / sales[y - 1] - 1 for y in sales if y - 1 in sales}
    margin = {y: op[y] / sales[y] for y in op if y in sales}
    ni_now, eq_now, sh_now = fy(code, "지배주주순이익(연간)", latest), fy(code, "지배주주자본", latest), fy(code, "유통주식수(보통주)", latest)
    dps = fy(code, "주당 현금배당금(보통주)", latest)
    conversion = ni_now / op[latest]
    payout = dps * sh_now / ni_now if dps is not None else None
    forecast_year = f"FY{latest + 1}E"
    forecast, results = [], {}
    if latest in growth:
        spread = len(growth) >= 2
        assumptions = {"Base": (growth[latest], margin[latest])}
        if spread:
            assumptions = {"Bear": (min(growth.values()), min(margin.values())), **assumptions,
                           "Bull": (max(growth.values()), max(margin.values()))}
        for scenario, (g, m) in assumptions.items():
            revenue = sales[latest] * (1 + g)
            income = revenue * m * conversion
            eps = income / sh_now
            bps = (eq_now + income * (1 - payout)) / sh_now if payout is not None else None
            results[scenario] = (eps, bps)
            forecast.append([scenario, f"{pct(g, True)} · {pct(m)}", eok(revenue), eok(revenue * m), won(eps)])
    forward_note = ""
    if int(price_day[:4]) > latest + 1 or (int(price_day[:4]) == latest + 1 and price_day[5:] > "06-30"):
        forward_note = f" 평가일({price_day}) 기준 1년 선행보다 짧은 전망이며, 분기 실적이 연동되면 기간을 맞춥니다."

    values, sensitivity, headline = [], [], ""
    for scenario, (eps, bps) in results.items():
        pv = eps * target_per if target_per else None
        bv = bps * target_pbr if target_pbr and bps else None
        values.append([scenario, f"{won(pv)} ({pct(pv / price - 1, True)})" if pv else "",
                       f"{won(bv)} ({pct(bv / price - 1, True)})" if bv else ""])
    if target_per and "Base" in results:
        base_eps = results["Base"][0]
        base_value = base_eps * target_per
        headline = (f"Base 주당가치(PER) = {forecast_year} EPS {won(base_eps)} × 시험 목표 PER {times(target_per)} = "
                    f"{won(base_value)} · 현재가 {won(price)} 대비 {pct(base_value / price - 1, True)}")
        for label, value in ((f"목표 PER −1배 ({times(target_per - 1)})", base_eps * (target_per - 1)),
                             (f"목표 PER +1배 ({times(target_per + 1)})", base_eps * (target_per + 1)),
                             ("선행 EPS −5%", base_eps * 0.95 * target_per), ("선행 EPS +5%", base_eps * 1.05 * target_per)):
            sensitivity.append([label, won(value), pct(value / base_value - 1, True)])

    # 모형 판정 (지시서 3-1·3-2 규칙)
    profits = [fy(code, "지배주주순이익(연간)", y) for y in years]
    swings = [b / a - 1 for a, b in zip(profits, profits[1:]) if a and b and a > 0]
    stable = all(p and p > 0 for p in profits) and all(abs(s) <= 0.30 for s in swings)
    per_role = "주력" if stable and target_per else "후보"
    judgement = [
        f"PER | {per_role} | " + ("확인된 연도 모두 흑자이고 지배주주순이익 변동이 기준 안이다" if stable
                                  else "이익 변동이 기준을 넘거나 적자가 있어 조건부로 검토한다"),
        "PBR | " + ("보조" if bps_now and bps_now > 0 else "보류") + " | 자기자본이 양수여서 장부가치를 보조 근거로 둔다",
        "EV/EBITDA | 보류 | 상각비와 리스 조정 범위가 검증되지 않았다",
        "DCF | 보류 | 할인율 근거 입력이 연결되지 않았다",
        "PSR | 후보 | 이익 기반 평가가 가능해 적용하지 않는다" if stable else "PSR | 후보 | 이익 기반 평가가 불안정할 때 대안으로 검토한다",
    ]

    # 본문 (요약 1문장 + 불릿)
    disclosed_eps = fy(code, "기본주당이익(연간)", latest)
    lead = (f"PER {per_role}·PBR 보조로 평가하면 Base 주당가치는 {won(results['Base'][0] * target_per)}로, 현재 종가 대비 "
            f"{pct(results['Base'][0] * target_per / price - 1, True)}입니다(시험 목표 배수 기준)."
            if target_per and "Base" in results else "확인된 과거 배수가 3개 미만이라 시험 목표 배수를 만들지 않았습니다.")
    bullets = []
    if target_per:
        cheaper = "낮고" if price / eps_now < target_per else "높고"
        bullets.append(f"- 현재 PER {times(price / eps_now)}은 자기 {len(pers)}년 중앙값 {times(target_per)}보다 {cheaper}, "
                       f"PBR {times(price / bps_now)}는 중앙값 {times(target_pbr)}와 비교됩니다.")
    if len(year_end_close) >= 2:
        first, last = min(year_end_close), max(year_end_close)
        bullets.append(f"- 연말 종가는 {first}년 {won(year_end_close[first])}, {last}년 {won(year_end_close[last])}이고 "
                       f"평가일({price_day}) 종가는 {won(price)}입니다.")
    if disclosed_eps:
        bullets.append(f"- 엔진 방식 EPS {won(eps_now)}(연말 유통주식수)와 공시 기본주당이익 {won(disclosed_eps)}"
                       f"(가중평균 주식수)의 차이 {pct(eps_now / disclosed_eps - 1, True)}는 주식수 기준 차이입니다.")
    if margin:
        bullets.append(f"- Base 가치는 영업이익률에 가장 민감합니다(확인된 범위 {pct(min(margin.values()))}~{pct(max(margin.values()))}).")

    # 리포트 JSON에 얹기
    runs = sorted((HERE / "runs").glob(f"{code}_*/preview.html"), key=lambda p: p.stat().st_mtime)
    if not runs:
        raise SystemExit(f"{code}의 preview.html이 없어요. py run.py --member valuation --stock {code} --year {latest} 후 "
                         "--render-only 를 먼저 실행하세요.")
    preview = runs[-1]
    html = preview.read_text(encoding="utf-8")
    match = DATA.search(html)
    data = json.loads(match.group(2))
    data["summary"]["current_price"], data["summary"]["price_as_of"] = price, price_day
    data["meta"]["as_of"] = f"{latest}-12-31"
    na_spread = "" if len(growth) >= 2 else " 확인된 성장률이 하나뿐이라 Bear·Bull 폭을 정하지 않았습니다(지시서 3-4)."
    data["valuation"]["details"] = {
        "source_note": (f"예시 화면 · {csv_path.name}(DART·공공데이터포털, 수집 {next(iter(table.values()))['수집 시각'][:10]})로 "
                        f"계산했습니다. 바탕 화면은 실행 {preview.parent.name}. 목표 배수는 센터장 확정 전 시험값입니다."),
        "headline": headline,
        "market": market,
        "price_series": [{"date": d, "close": v} for d, v in closes],
        "history": history,
        "peers": peers_rows,
        "forecast": forecast,
        "values": values,
        "sensitivity": sensitivity,
        "notes": {
            "market": f"PER = 종가 ÷ EPS, PBR = 종가 ÷ BPS. EPS·BPS는 FY{latest} 지배주주 귀속분 ÷ 연말 유통보통주식수, 시가총액은 발행보통주식수 기준.",
            "price": "각 연도 마지막 거래일 종가와 평가 기준 종가(공공데이터포털).",
            "history": "PER·PBR = 연말 종가 ÷ 해당 연도 지배주주 EPS·BPS(연말 유통주식수). 사후 확정 실적을 쓴 참고치.",
            "peers": peer_note,
            "forecast": (f"FY{latest} 실적 기준 {forecast_year}. 순이익 전환율 {pct(conversion)}(지배주주순이익 ÷ 영업이익)는 공통. "
                         "Bear·Bull은 확인된 연도의 최저·최고 매출 성장률·영업이익률." + na_spread + forward_note),
            "values": (f"시험 목표 배수 PER {times(target_per)}·PBR {times(target_pbr)}(자기 과거 중앙값). 괄호는 현재 종가 대비 괴리율."
                       + (f" 선행 BPS에는 배당성향 {pct(payout)}를 반영." if payout is not None else " 배당 자료가 없어 PBR 기준은 비웁니다.")
                       if target_per else "자기 과거 유효 배수가 3개 미만이라 시험 목표 배수가 없습니다(지시서 2번)."),
            "sensitivity": "한 가지만 바꾸고 나머지는 Base 그대로.",
        },
    }
    data["pages"]["4"] = {"본문": "\n".join([lead, *bullets]), "모형 판정": "\n".join(judgement)}
    data["valuation"]["conclusion"] = data["pages"]["4"]["본문"]
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    out_path.write_text(html[:match.start(2)] + payload + html[match.end(2):], encoding="utf-8")
    print(f"예시 화면: {out_path.relative_to(ROOT)} (사업연도 FY{latest}, 종가 {price_day}, 바탕 {preview.parent.name})")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="밸류에이션 예시 화면 (최신 공시·종가)")
    parser.add_argument("--stock", required=True, help="종목코드 6자리")
    parser.add_argument("--peers", default="", help="비교기업 종목코드, 쉼표로 구분 (예시 표본)")
    parser.add_argument("--offline", action="store_true", help="다시 받지 않고 저장된 CSV로만 계산")
    args = parser.parse_args()
    peer_codes = [p.strip() for p in args.peers.split(",") if p.strip()]
    csv_file = HERE / f"valuation_example_{args.stock}.csv"
    if not args.offline:
        fetch(args.stock, peer_codes, csv_file)
    build(args.stock, peer_codes, csv_file, HERE / f"valuation_example_{args.stock}.html")
