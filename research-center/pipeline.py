"""KFA study team 1 research center: the fixed-order pipeline on top of the shared engine.

Code collects, computes and checks numbers; Gemini parts only write. Expects engine/ and
research-center/ on sys.path. Member-facing messages are Korean on purpose.

[한국어 안내] 이 파일은 고치지 않고 실행만 해요.
    build_bundle()  DART에서 재무와 사업보고서 원문을 받아 공통 표·출처 목록·지표·사업부문·발췌를 만들고, 주가와 주식수를 맨 뒤에 붙여요 (파트에 넘기는 데이터 묶음)
    bundle_text()   데이터 묶음을 AI에게 넘길 글자로 바꿔요
    new_run_dir()   새 결과 폴더를 만들고, 같은 종목·연도의 직전 폴더에서 첫 바퀴(r0) 답을 가져와요
    run()           지시서 6개로 파트 → 센터장 → 숫자 대조 → 품질 점검 → 반대신문을 끝까지 돌려 리포트와 검증 기록지를 만들어요
"""

import difflib
import hashlib
import json
import re
import shutil
import threading
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import yaml

import dummy
from collect import KST, QUARTER_END, REVIEW, CollectError, SkipStep, collect_dart, get_key, is_blank, now_kst, to_number
from dart_doc import (COMPANY_SOURCE, DOC_SOURCE_BUSINESS, DOMESTIC, INTERNAL_SALES, KSIC_AS_OF, KSIC_REVISION, KSIC_SOURCE, KSIC_URL, NO_TABLE, FACT_KINDS, excerpts, is_total_row,
                      fact_tables, fetch_document, industry_code, industry_name, load_document, report_rcept_no, segment_sales)
from excerpt_check import excerpt_check
from engine import (COMPUTED, FIX, METRIC_COLUMNS, METRIC_SPECS, RETRY_CODES, UNITS, MetricSpec, ask_claims, build_sources, check_claims, claims_prompt,
                    compute_metrics, load_claims, render_check, with_ids)
from layout import PAGES, PREFIX_PAGES
from market import (PER_SHARE_ITEMS, PRICE_METRICS, SHARES_ITEMS, VALUATION_NAMES, current_price, owner_records, preferred_records, price_problem,
                    price_records, share_records,
                    valuation_metrics)

EOK = 10 ** 8
DOC_DIR = Path("data/dart_doc")
EXCERPT_SECTIONS = (1, 2, 3, 7)
# shortcut: temporary cap (11/15 decision); Nongshim's section 7 is 18,504 chars, revisit once part prompts exist.
EXCERPT_MAX_CHARS = 6000
GEMINI_MODEL = "gemini-3.8-flash"
GEMINI_FALLBACK_MODEL = "gemini-helium"
# Free tier, per key and model, from the 429 text of 11/16 (GenerateRequestsPerDayPerProjectPerModel-FreeTier).
# GEMINI_DAILY_LIMIT in .env replaces it for a key with billing on.
DAILY_LIMIT = 20
# shortcut: the quota day starts at midnight US Pacific = 17:00 KST in winter; it is 16:00 KST from March to early November.
QUOTA_DAY_START_HOUR = 17
# One JSON line per failed request, written the moment it fails, so stopping a run halfway loses none.
FAILURE_LOG = "실패_요청.jsonl"
FAILURE_TEXT_CHARS = 200
# One JSON line per answered request; the verifier's requests go to the same file (verify.py).
USAGE_LOG = "토큰_기록.jsonl"
PART_NAMES = ("industry", "company", "valuation")
# Each member's latest prompt (and section.html) in members/<part>/ comes first; the top-level prompts/ is the fallback.
# The web app and the notebook both pass this list, so every part runs with its member's prompt on GitHub.
PROMPT_DIRS = [Path(__file__).resolve().parents[1] / "members" / part / "prompts" for part in (*PART_NAMES, "center")] + \
    [Path(__file__).resolve().parents[1] / "prompts"]
# app.py reads these line prefixes from the run's output; keep them in step with its STAGES.
STAGE_START, STAGE_END = "▶ 단계 시작:", "■ 단계 끝:"
OWNER_SIMILARITY = 0.9
OWNER_MARGIN = 0.03
# Parts whose question carries the close and the metrics built on it. A close changes every trading day, so any other
# part given it would be asked again daily; center gets no data block, only the parts' text.
PRICE_PARTS = ("valuation",)
# The overview is fetched as it is now, so its range is the query itself; a date here would change every question daily.
QUERIED = "조회 시점"
PROMPT_NAMES = (*PART_NAMES, "center", "qa", "cross_exam")
PROMPT_KEYS = {"파트", "리포트 칸", "데이터", "소제목"}
DATA_KEYS = {"재무", "지표", "사업부문", "사업 설명"}
BLANKS = ("종목명", "종목코드", "연도")
WRITING_RULES = """규칙
- 출력은 JSON 객체 하나만: {"소제목": "본문", ...}. 소제목은 아래 [쓸 칸]의 소제목을 글자 그대로 쓰고, 다른 소제목을 만들지 마
- 숫자를 쓸 때마다 바로 뒤에 근거를 적어: 출처 번호 [S#]와 지표 번호(M#) 또는 줄 번호(rid)
- 재무 표·사업부문별 매출의 표 줄 값과 같은 숫자만 그 표 줄(rid)을 인용해. 발췌에만 있는 숫자(시장점유율 등)는 [S#, E#]로 인용해
- 발췌문에서 가져온 숫자는 [S#]와 함께 발췌 번호(E#)를 꼭 달아 (예: [S4, E3])
- M#를 인용할 때는 그 지표의 값과 단위도 함께 적어 (예: 매출 성장률 2.2% (M4)). M#만 적고 값을 빼지 마
- 새 숫자를 계산하지 마. 비중·비율이 필요하면 지표 표의 M#를 인용하고, 표에 없으면 숫자 대신 "계산 필요"라고 적어
- 받은 자료에 없는 숫자는 짐작하지 말고 "확인 필요"라고 적어
- 소제목마다 첫 줄에 요점 한 문장을 쓰고, 그 아래 줄마다 "- "로 시작하는 근거를 2~4개 써. 근거 하나는 1~2문장이고 숫자와 출처 번호를 담아. 근거 사이에 다른 문단을 섞지 마
- 위 지시서의 5번(출력)의 분량과 다룰 내용은 따르고, 글 모양(요점 한 줄 + 근거 목록)은 이 규칙을 따라. 표·차트 요청은 본문에 쓰지 않는다(엔진 요청서로)"""
# Fixed by the team lead, not the member's prompt body, so a member's industry prompt cannot drop it; web_report maps 추세.
PART_RULES = {"industry": """
- 업종 칸에는 회사의 주력 업종을 짧은 명사구로, 한 줄 제목 칸에는 산업 판단을 한 문장으로 써
- 업종코드는 식별용이다. 업종 이름은 발췌의 사업의 개요에 적힌 표현을 쓰고, 코드에서 이름을 추측하지 마
- 추세 칸에는 개선, 악화, 횡보 중 한 단어만 써. 최근 3년 주력 품목 매출과 영업이익률이 함께 늘면 개선, 함께 줄면 악화, 엇갈리거나 변화가 작으면 횡보로 판단해""",
              "valuation": """
- [주가와 주식수]에 "괴리율: 검증 실패"가 있으면 괴리율·상승 여력 자리에 숫자 대신 "검증 실패"라고 써. 주가가 없으면 "계산 불가"라고 써"""}
DELTA_UNITS = ("%p", "%포인트", "포인트")
CENTER_RULES = WRITING_RULES + """
- 숫자는 [파트 글]에 이미 나온 것만 근거와 함께 옮겨 써. 새 숫자를 만들지 마
- M# 번호는 지표 표의 정의를 따라. 같은 지표도 연도마다 번호가 달라서 지시서에 적힌 M1·M2·M3 이름과 다를 수 있으니, 파트 글에 값과 함께 적힌 M#를 그대로 옮겨
- 이 단계에는 숫자 대조 결과(PASS·FIX·REVIEW)가 아직 없어. 대조는 네 글을 받은 뒤 코드가 해
- 출력 칸은 1쪽과 5쪽이야. 다른 쪽은 쓰지 마"""
QA_RULES = """규칙
- 출력은 JSON 배열 하나만: [{"파트": "...", "지적": "..."}]. 고칠 점이 없으면 []
- 파트는 industry, company, valuation, center 중 하나를 글자 그대로
- 지적은 그 파트가 무엇을 고치면 되는지 한 문장으로"""
CROSS_RULES = """규칙
- 출력은 JSON 배열 하나만: [{"대상": "몇 쪽 소제목", "의견": "..."}]
- 리포트의 판단에 반대하는 근거를 [엔진 숫자]에서 찾아 적어. 리포트를 고쳐 쓰지는 마
- 숫자는 [엔진 숫자]에 있는 것만 근거(M# 또는 rid)와 함께 써"""


@dataclass(frozen=True)
class Bundle:
    stock_code: str
    stock_name: str
    year: int
    records: pd.DataFrame
    metrics: pd.DataFrame
    sources: pd.DataFrame
    segments: pd.DataFrame = field(default_factory=pd.DataFrame)
    excerpts: tuple = ()
    segment_problems: tuple = ()
    industry_code: str = ""
    industry_problem: str = ""
    industry_name: str = ""
    industry_name_problem: str = ""
    prices: pd.DataFrame = field(default_factory=pd.DataFrame)
    price_error: str = ""
    price_stale: str = ""
    shares: pd.DataFrame = field(default_factory=pd.DataFrame)
    shares_error: str = ""
    dummy: pd.DataFrame = field(default_factory=pd.DataFrame)
    facts: pd.DataFrame = field(default_factory=pd.DataFrame)
    fact_problems: tuple = ()


@dataclass(frozen=True)
class Scope:
    years: int
    metrics: bool
    segments: bool
    sections: tuple


@dataclass(frozen=True)
class PromptSpec:
    name: str
    part: str
    pages: tuple
    scope: Scope | None
    body: str
    subs: dict = field(default_factory=dict)  # {page: subheadings}: the prompt's 소제목, else layout.PAGES


@dataclass(frozen=True)
class RunResult:
    status: tuple
    calls: int
    reused: int
    report: Path | None
    verification: Path | None


def build_bundle(stock_code, year, n_years, api_key):
    """Consolidated annual DART rows for the last n_years, tagged; metrics for every year that has
    a previous year; segment rows and excerpts from the year's annual report text.
    Metrics are numbered M1.. in (year, spec) order, so the same input keeps every M#.
    API and segment rows are tagged together so rid and S# are unique across both."""
    years = list(range(year - n_years + 1, year + 1))
    api_rows = pd.concat([collect_dart(stock_code, y, 4, "CFS", api_key) for y in years], ignore_index=True)
    rcept_no = report_rcept_no(api_rows, year)
    root = load_document(fetch_document(rcept_no, api_key, DOC_DIR))
    segment_rows, problems, failed = segment_sales(root, year, api_rows)
    sources, tagged = build_sources(with_ids(pd.concat([api_rows, segment_rows], ignore_index=True)))
    records, segments = tagged.iloc[:len(api_rows)], tagged.iloc[len(api_rows):].reset_index(drop=True)
    metrics = pd.concat([compute_metrics(records, METRIC_SPECS, stock_code, f"{y}-{QUARTER_END[4]}")
                         for y in years[1:]], ignore_index=True)
    metrics["metric_id"] = [f"M{n}" for n in range(1, len(metrics) + 1)]
    url = f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={rcept_no}"
    # A failed overview call must not stop the run: the industry part's prompt says what to do without a code.
    try:
        code, code_problem = industry_code(stock_code, api_key), ""
    except CollectError as err:
        code, code_problem = "", str(err)
    if code:
        # Appended after the engine's numbering so every existing S# keeps its number.
        sources = pd.concat([sources, pd.DataFrame([{
            "source_id": f"S{len(sources) + 1}", "출처": COMPANY_SOURCE, "출처 URL": "https://opendart.fss.or.kr",
            "줄 수": 1, "수집 방법": "1 공식 API", "신뢰도": "상", "기준일 범위": QUERIED}])], ignore_index=True)
    name, now = records["종목명"].iloc[0], datetime.now(KST)
    sources, prices, price_error = append_source(sources, lambda: price_records(stock_code, name, years, now))
    sources, shares, shares_error = append_source(sources, lambda: share_records(stock_code, name, year, api_key))
    stale = "" if prices.empty else price_problem(prices, now.date())
    preferred_error = ""
    if not prices.empty:
        try:
            sources, preferred = attach_rows(sources, preferred_records(stock_code, name, current_price(prices)["기준일"]))
            prices = pd.concat([prices, preferred], ignore_index=True)
        except CollectError as err:
            preferred_error = str(err)
    try:
        owners, owner_error = owner_records(stock_code, name, year, api_key, sources), ""
    except CollectError as err:
        owners, owner_error = pd.DataFrame(), str(err)
    # Appended after the engine's rows and metrics, so every existing rid and M# keeps its number.
    records = pd.concat([records, owners], ignore_index=True)
    name_found, name_problem = industry_name(code) if code else ("", "")
    if code and not name_problem.startswith(NO_TABLE):
        # Appended last, so every existing S# keeps its number.
        sources = pd.concat([sources, pd.DataFrame([{
            "source_id": f"S{len(sources) + 1}", "출처": KSIC_SOURCE, "출처 URL": KSIC_URL, "줄 수": 1,
            "수집 방법": "3 파일 다운로드", "신뢰도": "상", "기준일 범위": KSIC_AS_OF}])], ignore_index=True)
    metrics = pd.concat([metrics, valuation_metrics(records, prices, shares, stale, year, len(metrics) + 1, owner_error, preferred_error)],
                        ignore_index=True)
    metrics = pd.concat([metrics, export_share_metrics(segments, stock_code, years, len(metrics) + 1)], ignore_index=True)
    metrics = pd.concat([metrics, overseas_share_metrics(segments, years, len(metrics) + 1)], ignore_index=True)
    metrics = pd.concat([metrics, main_share_metrics(segments, stock_code, year, years, len(metrics) + 1)], ignore_index=True)
    facts, fact_problems = fact_tables(root, year, api_rows)
    sources, facts = attach_rows(sources, facts)
    sources, found = tag_excerpts(sources, [*excerpts(root, EXCERPT_SECTIONS, EXCERPT_MAX_CHARS, url), *failed], year)
    return Bundle(stock_code, name, year, records, metrics, sources, segments, tuple(found), tuple(problems),
                  code, code_problem, name_found, name_problem, prices, price_error, stale, shares, shares_error,
                  facts=facts, fact_problems=tuple(fact_problems))


def attach_rows(sources, rows):
    """rows tagged after every existing row: their source keeps its S# when it is already listed (the II-4 rows'
    filing text), else it gets the next S#, so no existing rid, S# or M# moves."""
    if rows.empty:
        return sources, rows
    tagged = with_ids(rows)
    key = (tagged["출처"].iloc[0], tagged["출처 URL"].iloc[0])
    if (tagged[["출처", "출처 URL"]].apply(tuple, axis=1) != key).any():
        raise CollectError(f"덧붙이는 줄은 출처가 하나여야 해요. 지금: {tagged['출처'].unique().tolist()}")
    known = sources[(sources["출처"] == key[0]) & (sources["출처 URL"] == key[1])]
    if len(known):
        sources = sources.copy()
        sources.loc[known.index, "줄 수"] += len(tagged)
        return sources, tagged.assign(source_id=known["source_id"].iloc[0])
    new, tagged = build_sources(tagged)
    sid = f"S{len(sources) + 1}"
    return pd.concat([sources, new.assign(source_id=sid)], ignore_index=True), tagged.assign(source_id=sid)


def tag_excerpts(sources, found, year):
    """(sources, excerpts with E# and S#). Runs after every table is attached, because the filing text may get its S#
    only from the last one; a source no table came from is added at the end, so an excerpt never lacks its S#."""
    tagged = []
    for n, e in enumerate(found, 1):
        same = sources.loc[(sources["출처"] == e["출처"]) & (sources["출처 URL"] == e["출처 URL"]), "source_id"]
        if same.empty:
            sid = f"S{len(sources) + 1}"
            sources = pd.concat([sources, pd.DataFrame([{
                "source_id": sid, "출처": e["출처"], "출처 URL": e["출처 URL"], "줄 수": 0, "수집 방법": "1 공식 API",
                "신뢰도": "중" if e["출처"] == DOC_SOURCE_BUSINESS else "상", "기준일 범위": f"{year}-{QUARTER_END[4]}"}])],
                ignore_index=True)
        else:
            sid = same.iloc[0]
        tagged.append({**e, "id": f"E{n}", "source_id": sid})
    return sources, tagged


def append_source(sources, collect):
    """Rows from collect() tagged with the next S#, so every existing S# and rid keeps its number.
    A failed collection returns no rows and its reason; the run goes on without them."""
    try:
        rows = collect()
    except CollectError as err:
        return sources, pd.DataFrame(), str(err)
    new, tagged = build_sources(with_ids(rows))
    if len(new) != 1:
        raise CollectError(f"덧붙이는 자료는 출처가 하나여야 해요. 지금: {new['출처'].tolist()}")
    sid = f"S{len(sources) + 1}"
    return (pd.concat([sources, new.assign(source_id=sid)], ignore_index=True),
            tagged.assign(source_id=sid), "")


EXPORT_SHARE = "본사 수출 비중(사업보고서 II-4 수출 칸 기준)"
EXPORT_MEANING = " (II-4 표의 수출 칸이라 연결 자회사가 해외에서 판 매출은 들어가지 않음)"
EXPORT_FORMULA = "II-4 매출실적 표 총계 줄의 수출 ÷ 합계 × 100" + EXPORT_MEANING
OVERSEAS_SHARE = "해외 매출 비중"
OVERSEAS_FORMULA = "연결 영업부문 지역 표의 국내 외 지역 외부매출 합 ÷ 지역합계 외부매출 × 100 (조정·제거 칸은 뺌)"
REGION_EXPORT_FORMULA = ("II-4 지역별 매출 표({basis} 기준)의 수출 지역 합 ÷ 계 × 100 "
                         "(본사가 판 매출만이라 해외 자회사가 현지에서 판 매출은 들어가지 않음)")
MAIN_SHARE = "주력 품목 매출 비중"
MAIN_FORMULA = "II-4 매출실적 표에서 주력 품목 합계 ÷ 총계 줄 합계 × 100"
NOT_A_PRODUCT = ("합계", "총계", "소계", "에누리", "기타")


def business_products(segments):
    """The II-4 sales rows, with 품목 and 종류 split out of 항목 "품목 매출(품목, 종류)"."""
    rows = segments if segments.empty else segments[segments["출처"] == DOC_SOURCE_BUSINESS]
    if rows.empty:
        return pd.DataFrame(columns=["항목", "기준일", "값", "source_id", "품목", "종류"])
    parts = rows["항목"].str.extract(r"^품목 매출\((.+), ([^,]+)\)$")
    return rows.assign(품목=parts[0], 종류=parts[1])


def main_product(bundle):
    return _main_product(bundle.segments, bundle.year)


def _main_product(segments, year):
    """(name, "") of the II-4 product whose 합계 is largest in the report year, or ("", why there is none).
    Names containing a word of NOT_A_PRODUCT are totals, discounts or leftovers, not products."""
    rows = business_products(segments)
    if rows.empty:
        return "", "II-4 매출실적 표의 품목 줄이 묶음에 없음"
    real = rows[(rows["종류"] == "합계") & (rows["기준일"] == f"{year}-12-31")
                & ~rows["품목"].fillna("").str.contains("|".join(NOT_A_PRODUCT)) & ~rows["값"].map(is_blank)]
    if real.empty:
        return "", f"II-4 매출실적 표에 {year}년 합계 값이 있는 품목이 없음 (합계·총계·소계·에누리·기타 줄은 뺌)"
    # A table that failed its checks may have misread columns, so its largest row is not trusted as the main product.
    checked = real[real["상태"] != REVIEW]
    if checked.empty:
        return "", f"II-4 매출실적 표가 자동 점검을 통과하지 못해 품목 줄이 모두 확인 필요 ({real['비고'].iloc[0][:80]})"
    return checked.loc[checked["값"].astype(float).idxmax(), "품목"], ""


def _total_row_name(rows):
    """(name, "") of the II-4 총계 product, the row dart_doc checks the table against, or ("", why)."""
    names = rows.loc[rows["품목"].fillna("").map(is_total_row), "품목"].drop_duplicates().tolist()
    return ((names[0], "") if len(names) == 1 else
            ("", "II-4 매출실적 표의 품목 줄이 묶음에 없음" if rows.empty else f"II-4 매출실적 표의 총계 줄을 하나로 못 고름: {names}"))


def main_share_metrics(segments, stock_code, year, years, first_number):
    """주력 품목 매출 비중 per year (center engine request 3): the main product's 합계 ÷ the 총계 row's 합계 × 100."""
    rows = business_products(segments)
    main, reason = _main_product(segments, year)
    total, total_reason = _total_row_name(rows)
    reason = f"주력 품목 확인 필요: {reason}" if reason else total_reason
    out = []
    for y in years:
        if reason:
            out.append(pd.DataFrame([{"지표": MAIN_SHARE, "값": None, "단위": "%", "계산식": MAIN_FORMULA, "입력 rid": [],
                                      "source_id": [], "기준일": f"{y}-12-31", "상태": REVIEW, "이유": reason}],
                                    columns=METRIC_COLUMNS))
            continue
        internal = (" (품목 금액에는 부문 간 내부거래가 들어 있고 총계에는 빠져 있음)"
                    if rows.loc[rows["품목"] == main, "비고"].fillna("").str.contains(INTERNAL_SALES).any() else "")
        part, whole = f"품목 매출({main}, 합계)", f"품목 매출({total}, 합계)"
        out.append(compute_metrics(rows, [MetricSpec(MAIN_SHARE, "%", f"{part} ÷ {whole} × 100{internal}", "ratio", (part, whole))],
                                   stock_code, f"{y}-12-31"))
    metrics = pd.concat(out, ignore_index=True)
    metrics["metric_id"] = [f"M{n}" for n in range(first_number, first_number + len(metrics))]
    return metrics


def export_share_metrics(segments, stock_code, years, first_number):
    """수출 비중 per year, numbered from first_number: the II-4 총계 row's 수출 ÷ its 합계 × 100, computed by the
    engine so its rules for missing, flagged and non-positive inputs hold. The 총계 row is the one dart_doc checks
    the table against (is_total_row). Without such a column, the II-4 table of 내수 and 수출 regions is used."""
    regional = segments[segments["항목"].str.startswith("지역별 매출(")] if len(segments) else segments
    if len(regional):
        return _region_export_metrics(regional, years, first_number)
    rows = business_products(segments)
    total, reason = _total_row_name(rows)
    reason = reason or ("II-4 매출실적 표 총계 줄에 수출 칸이 없음 (내수·수출 구분이 없는 표)"
                        if not ((rows["품목"] == total) & (rows["종류"] == "수출")).any() else "")
    out = []
    for y in years:
        if reason:
            out.append(pd.DataFrame([{"지표": EXPORT_SHARE, "값": None, "단위": "%", "계산식": EXPORT_FORMULA, "입력 rid": [],
                                      "source_id": [], "기준일": f"{y}-12-31", "상태": REVIEW, "이유": reason}],
                                    columns=METRIC_COLUMNS))
            continue
        export, whole = f"품목 매출({total}, 수출)", f"품목 매출({total}, 합계)"
        spec = MetricSpec(EXPORT_SHARE, "%", f"{export} ÷ {whole} × 100{EXPORT_MEANING}", "ratio", (export, whole))
        out.append(compute_metrics(rows, [spec], stock_code, f"{y}-12-31"))
    metrics = pd.concat(out, ignore_index=True)
    metrics["metric_id"] = [f"M{n}" for n in range(first_number, first_number + len(metrics))]
    return metrics


def _share_row(name, formula, y, part, total, reason):
    """One share metric whose numerator adds several rows, which the engine's two-input kinds cannot, under the rules
    compute_metrics keeps: a blank or flagged input or a non-positive total gives no value."""
    used = pd.concat([part, total])
    reason = (reason or ("입력 줄이 확인 필요이거나 비어 있음" if (used["상태"] == REVIEW).any() or used["값"].map(is_blank).any() else
                         f"{'지역합계' if name == OVERSEAS_SHARE else '계'}가 0 이하" if float(total["값"].iloc[0]) <= 0 else ""))
    value = None if reason else float(part["값"].astype(float).sum()) / float(total["값"].iloc[0]) * 100
    return {"지표": name, "값": value, "단위": "%", "계산식": formula, "입력 rid": used["rid"].tolist(),
            "source_id": sorted(set(used["source_id"])), "기준일": f"{y}-12-31",
            "상태": REVIEW if reason else COMPUTED, "이유": reason}


def _region_export_metrics(regional, years, first_number):
    out = []
    for y in years:
        rows = regional[regional["기준일"] == f"{y}-12-31"]
        total = rows[rows["항목"] == "지역별 매출(계)"]
        out.append(_share_row(EXPORT_SHARE, REGION_EXPORT_FORMULA.format(basis=regional["기준"].iloc[0]), y,
                              rows[rows["항목"].str.startswith("지역별 매출(수출")], total,
                              "" if len(total) == 1 else f"II-4 지역별 매출 표에 {y}년 계가 없음"))
    metrics = pd.DataFrame(out, columns=METRIC_COLUMNS)
    metrics["metric_id"] = [f"M{n}" for n in range(first_number, first_number + len(metrics))]
    return metrics


def overseas_share_metrics(segments, years, first_number):
    """해외 매출 비중 per year from the segment note's region table: every region but the one domestic column, the
    total and 조정·제거, over the total."""
    regions = segments[segments["항목"].str.startswith("지역 외부매출(")] if len(segments) else segments
    out = []
    for y in years:
        rows = regions[regions["기준일"] == f"{y}-12-31"] if len(regions) else regions
        if rows.empty:
            reason = (f"사업보고서 연결 주석의 지역 표에는 당기와 전기만 있어 {y}년 값이 없음" if len(regions) and y <= years[-1] - 2
                      else "연결 영업부문 지역 표가 묶음에 없음")
            out.append({"지표": OVERSEAS_SHARE, "값": None, "단위": "%", "계산식": OVERSEAS_FORMULA, "입력 rid": [],
                        "source_id": [], "기준일": f"{y}-12-31", "상태": REVIEW, "이유": reason})
            continue
        names = rows["항목"].str.extract(r"^지역 외부매출\((.+)\)$")[0]
        domestic, total = rows[names.isin(DOMESTIC)], rows[names.str.contains("합계", na=False)]
        foreign = rows[~names.isin(DOMESTIC) & ~names.str.contains("합계|조정|제거", na=False)]
        out.append(_share_row(OVERSEAS_SHARE, OVERSEAS_FORMULA, y, foreign, total,
                              f"국내 칸을 하나로 못 고름: {names[names.isin(DOMESTIC)].tolist()}" if len(domestic) != 1 else
                              "지역합계 칸을 하나로 못 고름" if len(total) != 1 else ""))
    metrics = pd.DataFrame(out, columns=METRIC_COLUMNS)
    metrics["metric_id"] = [f"M{n}" for n in range(first_number, first_number + len(metrics))]
    return metrics


def main_product_line(bundle):
    name, why = main_product(bundle)
    if not name:
        return f"주력 품목: 없음 ({why})"
    return f"주력 품목: {name} (II-4 매출실적 표 합계 줄 중 {bundle.year}년 매출이 가장 큰 품목, 코드가 고름)"


def _begin(caller, stage):
    """Print the line app.py reads to show progress; returns the call counts at the start of the stage."""
    print(f"{STAGE_START} {stage}", flush=True)
    return caller.calls, caller.reused


def _end(caller, stage, started):
    print(f"{STAGE_END} {stage} (새로 부름 {caller.calls - started[0]}번, 다시 씀 {caller.reused - started[1]}번)", flush=True)


def _write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str), encoding="utf-8")


_CITE = re.compile(r"\[([^\]]*)\]")


def link_cited_numbers(claims, rows):
    """(claims with blank evidence ids filled, {(claim_id, evidence index): why it stayed blank}).
    A number cited [S#, E#] in its sentence gets the rid of the filing-table row (FACT_KINDS) of that S# with the
    same value and unit; between several, the year written closest before the number picks one. The k-th evidence
    with a given number is the k-th time that number appears in the sentence."""
    facts = rows[rows["항목"].str.match("|".join(f"{re.escape(k)}\\(" for k in FACT_KINDS))] if len(rows) else rows
    out, why = [], {}
    for claim in claims:
        sentence, seen, evidence = claim.get("문장") or "", {}, []
        for i, (eid, number, unit) in enumerate(claim.get("근거") or []):
            text = str(number or "")
            k = seen[text] = seen.get(text, -1) + 1
            spots = [m.start() for m in re.finditer(rf"(?<![\d.,]){re.escape(text)}(?![\d])", sentence)] if text else []
            cite = _CITE.search(sentence, spots[k]) if eid in ("", None) and k < len(spots) else None
            ids = [t.strip() for t in cite.group(1).split(",")] if cite else []
            sid = next((t for t in ids if re.fullmatch(r"S\d+", t)), None)
            if not (sid and any(re.fullmatch(r"E\d+", t) for t in ids)) or facts.empty:
                evidence.append((eid, number, unit))
                continue
            value, problem = to_number(text)
            hits = facts[(facts["source_id"] == sid) & (facts["단위"] == str(unit or "").strip())]
            hits = hits[[not problem and abs(float(v) - value) < 1e-9 for v in hits["값"]]]
            if len(hits) > 1:
                years = re.findall(r"(\d{4})\s*년", sentence[:spots[k]])
                picked = hits[hits["기준일"].str.startswith(years[-1])] if years else hits.iloc[0:0]
                if len(picked) != 1:
                    why[(claim.get("claim_id"), i)] = (f"발췌 표 후보 {len(hits)}줄을 {years[-1]}년으로 하나로 못 고름" if years
                                                       else f"발췌 표 후보 {len(hits)}줄인데 문장에서 숫자 앞에 연도가 없음")
                hits = picked
            elif hits.empty:
                why[(claim.get("claim_id"), i)] = f"{sid} 발췌 표 줄 중 값·단위가 같은 줄이 없음"
            evidence.append((hits["rid"].iloc[0], number, unit) if len(hits) == 1 else (eid, number, unit))
        out.append({**claim, "근거": evidence})
    return out, why


_CODE_WORD = re.compile(r"(업종\s*코드|산업\s*(분류\s*)?코드|분류\s*코드|KSIC|표준산업분류)[^\d.,;]{0,8}$")


def drop_code_numbers(claims):
    """Claims without evidence numbers that are classification codes (center engine request 4): a number whose
    sentence names a code right before it, as in "업종코드는 108 [S6]". A claim left with no number is dropped,
    because the claim extractor only reports sentences with numbers."""
    out = []
    for claim in claims:
        sentence, seen, kept = claim.get("문장") or "", {}, []
        for evidence in claim.get("근거") or []:
            text = str(evidence[1] or "")
            k = seen[text] = seen.get(text, -1) + 1
            spots = [m.start() for m in re.finditer(rf"(?<![\d.,]){re.escape(text)}(?![\d])", sentence)] if text else []
            if not (k < len(spots) and _CODE_WORD.search(sentence[:spots[k]])):
                kept.append(evidence)
        if kept or not claim.get("근거"):
            out.append({**claim, "근거": kept})
    return out


def check_linked(claims, metrics, rows):
    """(linked claims, check_claims table) with the reason a cited filing-table number stayed blank in 이유.
    Classification codes are taken out first, so they are never checked as numbers."""
    claims, why = link_cited_numbers(drop_code_numbers(claims), rows)
    checked = check_claims(claims, metrics, rows)
    position = checked.groupby("claim_id", sort=False).cumcount()
    notes = [why.get((c, i), "") for c, i in zip(checked["claim_id"], position)]
    checked["이유"] = [f"{r}; {n}" if r and n else (n or r) for r, n in zip(checked["이유"].fillna(""), notes)]
    return claims, checked


def all_rows(bundle):
    """Every shared-table row a claim may cite: financials, segments, prices, shares, a member's dummy rows, and the
    market-share and price tables of the filing text."""
    return pd.concat([t for t in (bundle.records, bundle.segments, bundle.prices, bundle.shares, bundle.dummy, bundle.facts)
                      if not t.empty],
                     ignore_index=True)


def price_line(bundle):
    """The one line shown on page 1, in the data block and in the run status."""
    row = current_price(bundle.prices)
    if row is None:
        return "현재 주가: 없음" + (f" ({bundle.price_error})" if bundle.price_error else "") + ". 밸류에이션 괴리율 계산 불가"
    return f"현재 주가: {row['값']:,.0f}원 (기준일 {row['기준일']}, 출처 {row['source_id']})"


def shares_line(bundle):
    if bundle.shares.empty:
        return "주식수: 없음" + (f" ({bundle.shares_error})" if bundle.shares_error else "")
    rows = bundle.shares.set_index("항목")
    common, pref = rows.loc[SHARES_ITEMS[2]], rows.loc[SHARES_ITEMS[3]]
    return (f"{SHARES_ITEMS[2]}: {common['값']:,.0f}주, {SHARES_ITEMS[3]}: {pref['값']:,.0f}주 "
            f"(기준일 {common['기준일']}, 출처 {common['source_id']})")


def eps_line(bundle):
    """The computed EPS next to DART's basic EPS. Basic EPS divides by the weighted average share count,
    so a difference is shown, never judged."""
    eps = bundle.metrics[bundle.metrics["지표"] == "EPS"]
    basic = bundle.records[bundle.records["항목"] == "기본주당이익(연간)"]
    if eps.empty or basic.empty or is_blank(eps["값"].iloc[0]) or is_blank(basic["값"].iloc[0]):
        return ""
    mine, theirs = float(eps["값"].iloc[0]), float(basic["값"].iloc[0])
    return (f"EPS 대조: 계산 EPS {mine:,.2f}원({eps['metric_id'].iloc[0]}, 연말 보통주+우선주 유통주식수 기준) / "
            f"DART 기본주당이익 {theirs:,.0f}원(가중평균 주식수 기준) / 차이 {(mine / theirs - 1) * 100:+.2f}%")


def _market_rows(table):
    return _csv(table[["rid", "항목", "기준일", "값", "단위", "source_id"]].assign(값=table["값"].map(lambda v: f"{v:.0f}")))


def _company_source(bundle):
    return bundle.sources.loc[bundle.sources["출처"] == COMPANY_SOURCE, "source_id"].iloc[0]


def ksic_source(bundle):
    found = bundle.sources.loc[bundle.sources["출처"] == KSIC_SOURCE, "source_id"]
    return found.iloc[0] if len(found) else ""


def _company_text(bundle):
    if not bundle.industry_code:
        return f"(업종코드 없음{': ' + bundle.industry_problem if bundle.industry_problem else ''})"
    row = pd.DataFrame([{"항목": "업종코드(KSIC)", "값": bundle.industry_code, "source_id": _company_source(bundle),
                         "업종명": bundle.industry_name, "업종명 source_id": ksic_source(bundle),
                         "비고": bundle.industry_name_problem}])
    note = (f"(업종명은 한국표준산업분류 {KSIC_REVISION}차에서 코드 자릿수에 맞는 단계로 찾은 이름)" if bundle.industry_name
            else f"(업종명 없음: {bundle.industry_name_problem})")
    return f"{_csv(row)}\n{note}"


def _csv(table):
    return table.to_csv(index=False, lineterminator="\n").rstrip("\n")


def _eok(row):
    base, scale = UNITS.get(row["단위"], (None, None))
    # A flagged cell keeps the filing's text as its value (Samsung 2025: "기타는 별도로 표시하지 않았습니다.").
    if base != "원" or is_blank(row["값"]) or isinstance(row["값"], str) or row["항목"] in PER_SHARE_ITEMS:
        return ""
    return f"{row['값'] * float(scale) / EOK:.1f}"


def _record_rows(records):
    rows = records.assign(연도=records["기준일"].str[:4], **{"값(억원)": records.apply(_eok, axis=1)})
    return _csv(rows[["rid", "항목", "연도", "기준", "값", "단위", "값(억원)", "상태", "source_id"]])


def _recent(table, scope, year):
    return table if scope is None else table[table["기준일"].str[:4].astype(int) > year - scope.years]


def bundle_text(bundle, scope=None, with_price=True):
    """The data block placed in a part's prompt; scope None means everything. Shown values are rounded
    so that copying them always stays within the engine's tolerance (half the last written digit).
    with_price False leaves out the close, its source and the metrics computed from it (see PRICE_PARTS)."""
    left_out = "(지시서 데이터 범위에서 뺌)"
    records = _recent(bundle.records, scope, bundle.year)
    metrics = _recent(bundle.metrics, scope, bundle.year)
    sources = bundle.sources
    if not with_price:
        metrics = metrics[~metrics["지표"].isin(PRICE_METRICS)]
        if not bundle.prices.empty:
            sources = sources[~sources["source_id"].isin(bundle.prices["source_id"])]
    metrics = metrics.assign(
        값=metrics["값"].map(lambda v: "" if is_blank(v) else f"{v:.2f}"),
        **{"입력 rid": metrics["입력 rid"].map(" ; ".join)})
    with_segments = scope is None or scope.segments
    shown = [e for e in bundle.excerpts
             if (e["절"] is None and with_segments) or (e["절"] is not None and (scope is None or e["절"] in scope.sections))]
    excerpt_text = "\n\n".join(f"[{e['id']}] {e['제목']} [{e['source_id']}]\n{e['글']}"
                               + (f"\n(이하 {e['잘린 글자 수']:,}자 생략)" if e["잘린 글자 수"] else "")
                               for e in shown)
    checks = "\n".join(f"- {p}" for p in bundle.segment_problems) or "- 모든 표 통과 (칸 합 = 합계, 합계 = API 값)"
    segments = _record_rows(bundle.segments) if not bundle.segments.empty else "(없음)"
    parts = [
        f"# 데이터 묶음: {bundle.stock_name}({bundle.stock_code}) {bundle.year} 사업보고서 기준",
        "## 회사 정보",
        _company_text(bundle),
        *(["## 주가와 주식수 (종가는 원, 주식수는 주. EPS·BPS·시가총액·PER·PBR은 지표 표에 있음)", price_line(bundle),
           *([_market_rows(bundle.prices)] if not bundle.prices.empty else [])]
          if with_price else ["## 주식수 (주. EPS·BPS는 지표 표에 있음)"]),
        shares_line(bundle),
        *([_market_rows(bundle.shares)] if not bundle.shares.empty else []),
        "## 재무 표 (값은 원 단위 원본, 값(억원)은 코드가 바꾼 읽기용)",
        _record_rows(records) if len(records) else left_out,
        "## 지표 표",
        _csv(metrics[["metric_id", "지표", "기준일", "값", "단위", "계산식", "입력 rid", "상태", "이유"]])
        if scope is None or scope.metrics else left_out,
        "## 사업부문별 매출",
        segments if with_segments else left_out,
        *([main_product_line(bundle)] if with_segments else []),
        *([f"자동 점검:\n{checks}"] if with_segments else []),
        "## 사업보고서 표 (시장점유율·제품 가격·원재료 가격, 값과 단위는 표 그대로, 괄호 안은 포장 기준)",
        *([_record_rows(bundle.facts) if not bundle.facts.empty else "(없음)",
           *([f"자동 점검:\n" + "\n".join(f"- {p}" for p in bundle.fact_problems)] if bundle.fact_problems else [])]
          if scope is None or scope.sections else [left_out]),
        "## 사업 설명 발췌",
        excerpt_text or ("(없음)" if scope is None or scope.sections else left_out),
        "## 출처",
        _csv(sources[["source_id", "출처", "출처 URL", "기준일 범위", "신뢰도"]]),
    ]
    return "\n\n".join(parts) + "\n"


def part_question(name, spec, bundle):
    """A part's first-round question: its prompt body, the fixed rules, its slots and its data block."""
    return (f"{_fill(spec.body, bundle)}\n\n{WRITING_RULES}{PART_RULES.get(name, '')}\n\n[쓸 칸]\n{_slots(spec)}\n\n"
            f"{bundle_text(bundle, spec.scope, name in PRICE_PARTS)}")


def _stop(name, reason):
    raise CollectError(f"지시서 {name}.md: {reason}")


def _scope(name, data):
    if not isinstance(data, dict) or set(data) - DATA_KEYS:
        _stop(name, f"데이터 아래에는 {sorted(DATA_KEYS)}만 쓸 수 있어요. 지금: {data}")
    finance = data.get("재무") or {}
    if not isinstance(finance, dict) or set(finance) - {"연도 수", "기준"}:
        _stop(name, f"재무는 {{연도 수: 3, 기준: 연결}} 모양이어야 해요. 지금: {finance}")
    years = finance.get("연도 수", 0)
    if not isinstance(years, int) or years < 0:
        _stop(name, f"재무 연도 수는 0 이상의 정수여야 해요. 지금: {years}")
    if finance.get("기준", "연결") != "연결":
        _stop(name, "재무 기준은 지금 '연결'만 돼요")
    metrics, segments = data.get("지표", "없음"), data.get("사업부문", "아니오")
    if metrics not in ("전부", "없음") or segments not in ("예", "아니오"):
        _stop(name, f"지표는 전부/없음, 사업부문은 예/아니오 중 하나예요. 지금: {metrics}, {segments}")
    sections = tuple(data.get("사업 설명") or ())
    if not set(sections) <= set(EXCERPT_SECTIONS):
        _stop(name, f"사업 설명에는 절 번호 {list(EXCERPT_SECTIONS)} 중에서만 고를 수 있어요. 지금: {list(sections)}")
    return Scope(years, metrics == "전부", segments == "예", sections)


def load_prompt(path):
    """Read one prompt file: YAML front matter between --- lines, then the member's body."""
    path = Path(path)
    name = path.stem
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    match = re.fullmatch(r"---\n(.*?)\n---\n?(.*)", text, re.S)
    if not match:
        _stop(name, "맨 위에 --- 두 줄로 감싼 머리말이 없어요")
    try:
        head = yaml.safe_load(match.group(1)) or {}
    except yaml.YAMLError as err:
        _stop(name, f"머리말을 읽지 못했어요 ({err})")
    if not isinstance(head, dict) or set(head) - PROMPT_KEYS:
        _stop(name, f"머리말에는 {sorted(PROMPT_KEYS)}만 쓸 수 있어요. 지금: {list(head) if isinstance(head, dict) else head}")
    if is_blank(head.get("파트")):
        _stop(name, "머리말의 '파트'가 비어 있어요")
    body = match.group(2).strip()
    unknown = set(re.findall(r"\{([^{}]*)\}", body)) - set(BLANKS)
    if unknown:
        _stop(name, f"모르는 빈칸 {sorted(unknown)}. 빈칸은 {{종목명}} {{종목코드}} {{연도}}만 돼요")
    pages = tuple(int(n) for n in re.findall(r"\d+", str(head.get("리포트 칸") or "")))
    if set(pages) - set(PAGES):
        _stop(name, f"리포트 칸은 {list(PAGES)}쪽 중에서만 돼요. 지금: {head.get('리포트 칸')}")
    scope = _scope(name, head["데이터"]) if "데이터" in head else None
    return PromptSpec(name, head["파트"], pages, scope, body, _subheadings(name, head.get("소제목"), pages))


def _subheadings(name, given, pages):
    subs = {p: PAGES[p][1] for p in pages}
    if given is None:
        return subs
    if not isinstance(given, dict):
        _stop(name, f"소제목은 {{5쪽: [C-1, C-2]}}처럼 쪽마다 적어요. 지금: {given}")
    for key, names in given.items():
        page = re.fullmatch(r"(\d+)\s*쪽?", str(key).strip())
        if not page or int(page[1]) not in pages:
            _stop(name, f"소제목은 리포트 칸에 적은 쪽({', '.join(f'{p}쪽' for p in pages)})에만 쓸 수 있어요. 지금: {key}")
        if not isinstance(names, list) or not names or any(is_blank(n) or not str(n).strip() for n in names):
            _stop(name, f"소제목 {key}에는 [본문, 전망]처럼 이름을 하나 이상 적어요. 지금: {names}")
        subs[int(page[1])] = tuple(str(n).strip() for n in names)
    every = [s for names in subs.values() for s in names]
    if len(set(every)) != len(every):
        _stop(name, f"소제목 이름이 겹쳐요. 한 지시서 안에서는 쪽이 달라도 이름이 모두 달라야 해요. 지금: {every}")
    return subs


def _fill(body, bundle):
    for blank, value in zip(BLANKS, (bundle.stock_name, bundle.stock_code, str(bundle.year))):
        body = body.replace(f"{{{blank}}}", value)
    return body


def _key_list(spec):
    """The JSON keys a writer must use, as the question and the verification record show them."""
    keys = ", ".join(f'"{s}"' for subs in spec.subs.values() for s in subs)
    prefix = [f"{p}쪽" for p in spec.subs if p in PREFIX_PAGES]
    if prefix:
        keys += f" ({', '.join(prefix)}은 첫 소제목부터 앞에서부터 순서대로 쓸 만큼만 써. 중간을 건너뛰지 마)"
    return keys


def _slots(spec):
    """Pages to fill plus the exact JSON keys; the 11/16 run used page titles as keys when both shared one line."""
    return "\n".join(f"- {p}쪽 {PAGES[p][0]}" for p in spec.pages) + f"\nJSON 키(소제목)는 이것만 글자 그대로: {_key_list(spec)}"


def _keys_ok(spec, keys):
    """Every subheading of each page, except a prefix page: its first k subheadings for some k >= 1."""
    keys = set(keys)
    for page, subs in spec.subs.items():
        need = subs[:max(1, sum(s in keys for s in subs))] if page in PREFIX_PAGES else subs
        if set(need) - keys:
            return False
    return keys <= {s for subs in spec.subs.values() for s in subs}


def _read_json(path):
    """Saved answer as JSON, or None when the model did not return valid JSON."""
    text = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", Path(path).read_text(encoding="utf-8"))
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


def _sections(path):
    answer = _read_json(path)
    if isinstance(answer, dict) and all(isinstance(v, str) for v in answer.values()):
        return answer
    return {"(형식 오류: JSON 객체가 아님)": Path(path).read_text(encoding="utf-8")}


def _plain(sections):
    return "\n".join(f"[{title}] {text}" for title, text in sections.items())


def _norm(text):
    return re.sub(r"\s", "", text)


def _question_id(prompt):
    return hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:16]


@contextmanager
def _failures_logged(path, stage, prompt):
    """Append every failed Gemini request made inside the block to path.
    The client method is wrapped because the engine (a copy, never edited here) reports its failed tries only
    after an answer arrives; drop this when the shared engine writes them itself."""
    from google.genai import models
    send = models.Models.generate_content

    def logged(self, *args, **kwargs):
        try:
            return send(self, *args, **kwargs)
        except Exception as err:
            text = str(err)
            entry = {"호출 시각": now_kst(), "단계": stage, "모델": kwargs["model"], "상태 코드": getattr(err, "code", None),
                     # Read from the whole text: Google names the daily limit about 1,100 characters in.
                     "하루 한도": "PerDay" in text, "원문": text[:FAILURE_TEXT_CHARS], "질문 지문": _question_id(prompt)}
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as log:
                log.write(json.dumps(entry, ensure_ascii=False) + "\n")
            raise

    models.Models.generate_content = logged
    try:
        yield
    finally:
        models.Models.generate_content = send


@contextmanager
def usage_logged(path, stage):
    """Append the token counts and the answering model of every answered Gemini request made inside the block to path.
    The answering model is Google's own field: a retired name is answered by its replacement (3.5-flash by 3.6-flash)."""
    from google.genai import models
    send, lock = models.Models.generate_content, threading.Lock()

    def logged(self, *args, **kwargs):
        answer = send(self, *args, **kwargs)
        usage = getattr(answer, "usage_metadata", None)
        entry = {"호출 시각": now_kst(), "단계": stage, "요청 모델": kwargs["model"],
                 "답한 모델": getattr(answer, "model_version", None),
                 "입력 토큰": getattr(usage, "prompt_token_count", None),
                 "캐시된 입력 토큰": getattr(usage, "cached_content_token_count", None),
                 "출력 토큰": getattr(usage, "candidates_token_count", None),
                 "생각 토큰": getattr(usage, "thoughts_token_count", None)}
        with lock, path.open("a", encoding="utf-8") as log:
            log.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return answer

    path.parent.mkdir(parents=True, exist_ok=True)
    models.Models.generate_content = logged
    try:
        yield
    finally:
        models.Models.generate_content = send


class _Caller:
    """ask_claims plus bookkeeping: counts real Gemini calls, and in a later QA round reuses the
    previous round's file when the question is unchanged, so an untouched part is never asked twice."""

    def __init__(self, run_dir, api_key):
        self.run_dir, self.api_key = run_dir, api_key
        self.calls = self.reused = 0
        self.last = {}
        self.status = []

    def ask(self, stage, rnd, prompt):
        if stage in self.last and self.last[stage][0] == prompt:
            self.reused += 1
            self.status.append((f"{stage}_r{rnd}", "♻", "앞 바퀴와 같은 질문이라 그대로 씀"))
            return self.last[stage][1]
        path = self.run_dir / f"{stage}_r{rnd}.json"
        record = path.with_name(f"{path.stem}_기록.json")
        before = record.stat().st_mtime_ns if record.exists() else None
        with _failures_logged(self.run_dir / FAILURE_LOG, path.stem, prompt), usage_logged(self.run_dir / USAGE_LOG, path.stem):
            ask_claims(prompt, self.api_key, path, GEMINI_MODEL, GEMINI_FALLBACK_MODEL)
        called = before != record.stat().st_mtime_ns
        self.calls += called
        self.reused += not called
        self.status.append((path.stem, "✅" if called else "♻", "Gemini 호출" if called else "저장된 답 재사용"))
        self.last[stage] = (prompt, path)
        if called:
            saved = json.loads(record.read_text(encoding="utf-8"))
            if saved["모델"] != GEMINI_MODEL and _limit_hit(saved):
                raise CollectError(f"기본 모델이 하루 한도에 걸려 여기서 멈춰요. {path.name}은 예비 모델 답으로 저장됐어요 "
                                   "(다음 실행에서 이 답을 다시 쓰지 않으려면 그 파일을 지우세요)")
        return path


def _write(caller, spec, rnd, prompt, bad):
    """Ask a writer and check its JSON keys against the layout in code, so the quality check never spends
    a call on format. One retry on a separate file (keeps the first answer reusable); still wrong -> bad."""
    sections = _sections(caller.ask(spec.name, rnd, prompt))
    if not _keys_ok(spec, sections):
        retry = (f"{prompt}\n\n[형식 오류]\n앞 답의 JSON 키가 {list(sections)}였어. "
                 f"키는 {_key_list(spec)}만 글자 그대로 써. 내용은 그대로 둬도 돼.")
        sections = _sections(caller.ask(f"{spec.name}_fmt", rnd, retry))
    if _keys_ok(spec, sections):
        bad.pop(spec.name, None)
    else:
        bad[spec.name] = _key_list(spec)
    return sections


def _owner(claim_text, texts):
    sentence = _norm(claim_text)
    exact = next((name for name, text in texts.items() if sentence and sentence in _norm(text)), None)
    if exact or not sentence:
        return exact or "알 수 없음"
    # The extractor sometimes rewrites a word while copying a sentence (면류 -> 라면 gave 0.99 on 2026-12-19),
    # so a sentence of one text at least OWNER_SIMILARITY alike still names its owner, unless another text's
    # sentence is within OWNER_MARGIN of it, where the choice would be a guess.
    best = {}
    for name, text in texts.items():
        for piece in re.split(r"\n|(?<=다\.)", text):
            if piece.strip():
                best[name] = max(best.get(name, 0), difflib.SequenceMatcher(None, sentence, _norm(piece)).ratio())
    ranked = sorted(best.items(), key=lambda kv: kv[1], reverse=True)
    if not ranked or ranked[0][1] < OWNER_SIMILARITY or (len(ranked) > 1 and ranked[0][1] - ranked[1][1] < OWNER_MARGIN):
        return "알 수 없음"
    return ranked[0][0]


def _count_numbers(text):
    """Numbers a reader would check: citations ([S3, rid: ...], M5, E2) and bare years (2025년) are not counted."""
    text = re.sub(r"\[[^\]]*\]|\b[MSE]\d+\b|\b\d{4}년", " ", text)
    return len(re.findall(r"\d[\d,.]*", text))


def max_calls(qa_rounds):
    """Upper bound of real Gemini calls: per round 3 parts + 3 format retries + center + its retry + extraction
    + 4 separate extractions = 13, a quality check after every round but the last, and one cross-examination."""
    return 13 * (qa_rounds + 1) + qa_rounds + 1


def min_calls(qa_rounds):
    """Calls of a fresh run where nothing needs fixing: 3 parts, center, extraction, cross-examination,
    plus the quality check when there is a round for it."""
    return 6 + (qa_rounds > 0)


def quota_day_start(now):
    start = now.replace(hour=QUOTA_DAY_START_HOUR, minute=0, second=0, microsecond=0)
    return start if now >= start else start - timedelta(days=1)


def _limit_hit(record):
    return any(GEMINI_MODEL in e and "PerDay" in e for e in record.get("오류") or [])


def _error_head(error):
    """(model, status code) from an engine error text such as "gemini-3.8-flash 503: 503 UNAVAILABLE ..."."""
    found = re.match(r"(\S+) (\d{3}):", error)
    return (found[1], int(found[2])) if found else (None, None)


def calls_since(dirs, since):
    """(answered, failed, hit): Gemini requests per model under dirs since `since`, and whether any of them saw the
    main model's daily-limit error. Failed ones are those the server turned away (RETRY_CODES); a request that never
    reached it, such as one made offline, uses no quota. Still an undercount: a record is overwritten when its
    question changes, and requests made elsewhere leave none; the limit error does not."""
    answered, in_records, in_logs, hit, seen = Counter(), Counter(), Counter(), False, set()

    def entries(text):
        try:
            entry = json.loads(text)
            called = datetime.strptime(entry["호출 시각"], "%Y-%m-%d %H:%M").replace(tzinfo=KST)
        except (json.JSONDecodeError, KeyError, ValueError, TypeError):
            return None
        return entry if called >= since else None

    for folder in dirs:
        for path in Path(folder).rglob("*_기록.json"):
            text = path.read_text(encoding="utf-8")
            # new_run_dir copies records into the next folder; a copy is the same call, not another one.
            if text in seen:
                continue
            seen.add(text)
            record = entries(text)
            if record is None:
                continue
            answered[record.get("모델")] += 1
            hit = hit or _limit_hit(record)
            for error in record.get("오류") or []:
                model, code = _error_head(error)
                if code in RETRY_CODES:
                    in_records[_question_id(record.get("질문") or ""), model] += 1
        for path in Path(folder).rglob(FAILURE_LOG):
            for line in path.read_text(encoding="utf-8").splitlines():
                entry = entries(line)
                if entry is None or entry.get("상태 코드") not in RETRY_CODES:
                    continue
                in_logs[entry.get("질문 지문"), entry.get("모델")] += 1
                hit = hit or (entry.get("모델") == GEMINI_MODEL and bool(entry.get("하루 한도")))
    # An answered question's failed tries are in both its record and the log, a question that never got an answer is
    # only in the log, and a record older than the log is only in the records, so the larger count is the real one.
    failed = Counter()
    for question, model in {*in_records, *in_logs}:
        failed[model] += max(in_records[question, model], in_logs[question, model])
    return answered, failed, hit


def _check_budget(quota_dirs, qa_rounds):
    """Print what the record files say about today's quota; stop before any call when even a run
    with nothing to fix cannot finish on the main model."""
    limit = int(get_key("GEMINI_DAILY_LIMIT") or DAILY_LIMIT)
    print(f"📏 하루 한도 {limit}번")
    start = quota_day_start(datetime.now(KST))
    answered, failed, hit = calls_since(quota_dirs, start)
    left = 0 if hit else max(0, limit - answered[GEMINI_MODEL] - failed[GEMINI_MODEL])
    print(f"📊 오늘 한도 구간({start:%m/%d %H:%M}~) 기록 파일 기준 보낸 요청: "
          + (", ".join(f"{m} {answered[m] + failed[m]}번(답 받음 {answered[m]}, 실패 {failed[m]})"
                       for m in sorted({*answered, *failed}, key=str)) or "없음"))
    print("   실패한 요청(503, 429)과 그 재시도도 하루 한도에서 빠질 수 있어서 함께 세요")
    if hit:
        print(f"   기본 모델은 이번 구간에 이미 하루 한도 오류(429)가 기록돼 있어요. 남은 횟수 0번으로 봐요")
    else:
        print(f"   기본 모델 남은 횟수: 많아야 {left}번 / 하루 {limit}번 "
              "(기록을 덮어썼거나 다른 곳에서 부른 호출은 못 세서 실제로는 더 적을 수 있어요)")
    print(f"📞 이번 실행의 Gemini 호출: 문제가 없으면 {min_calls(qa_rounds)}번, 최대 {max_calls(qa_rounds)}번 "
          f"(품질 점검 {qa_rounds}바퀴 기준, 저장된 답을 다시 쓰면 그만큼 줄어요)")
    if left < min_calls(qa_rounds):
        raise CollectError(f"기본 모델 남은 횟수({left}번)가 이번 실행의 최소 호출 수({min_calls(qa_rounds)}번)보다 적어서 "
                           f"시작하지 않았어요. {QUOTA_DAY_START_HOUR}:00 KST 뒤에 다시 실행해 주세요")
    if left < max_calls(qa_rounds):
        print(f"⚠ 고칠 것이 많으면 중간에 한도에 걸릴 수 있어요. 걸리면 그 단계에서 멈추고 기록지만 만들어요")


def _extract_claims(caller, rnd, texts, records, metrics):
    """One extraction over all texts; a text that has numbers but got no claim is extracted alone once more
    (code decides, not the AI). Returns (claims, owner by claim_id, {text name: numbers} still without claims)."""
    claims = load_claims(caller.ask("claims", rnd, claims_prompt(records, metrics, "\n\n".join(texts.values()))))
    owners = {c["claim_id"]: _owner(c["문장"], texts) for c in claims}
    missed = {}
    for name, text in texts.items():
        numbers = _count_numbers(text)
        if not numbers or name in owners.values():
            continue
        alone = _tag_alone(name, load_claims(caller.ask(f"claims_{name}", rnd, claims_prompt(records, metrics, text))), owners)
        if not alone:
            missed[name] = numbers
        claims += alone
    return claims, owners, missed


def _tag_alone(name, claims, owners):
    """Claims from extracting one text alone: drop empty ones, prefix the id with the text's name, record the owner."""
    kept = [c for c in claims if c["문장"] or c["근거"]]
    for c in kept:
        c["claim_id"] = f"{name}:{c['claim_id']}"
        owners[c["claim_id"]] = name
    return kept


def find_prompts(prompts_dirs):
    """{prompt name: path}, each taken from the first folder in prompts_dirs that has it. A prompt in none of them
    points at the last folder, so reading it fails with that folder's path in the message."""
    return {n: next((Path(d) / f"{n}.md" for d in prompts_dirs if (Path(d) / f"{n}.md").exists()),
                    Path(prompts_dirs[-1]) / f"{n}.md") for n in PROMPT_NAMES}


def find_fragments(prompts_dirs):
    """{part: section.html} from the member folders whose prompts this run reads (the runner's and borrowed ones),
    so a panel is redrawn under the same rule that picks a prompt; any other part keeps the default panel."""
    found = {}
    for d in prompts_dirs:
        folder = Path(d).parent
        if folder.parent.name == "members" and folder.name in (*PART_NAMES, "center") and (folder / "section.html").exists():
            found.setdefault(folder.name, folder / "section.html")
    return found


def fragment_line(fragments):
    return ", ".join(f"{n}: {fragments[n].as_posix() if n in fragments else '기본'}" for n in (*PART_NAMES, "center"))


def new_run_dir(runs_root, stock_code, year, now, seed=True):
    """A fresh folder runs_root/<stock>_<year>_<MMDD_HHMM>, seeded (unless seed is False) with the first-round (r0)
    answers and records of the most recent earlier folder for the same stock and year, so an unchanged question is
    not asked again. Later rounds are not copied: render_html takes the highest round in a folder, so a stale r1 would win."""
    runs_root = Path(runs_root)
    run_dir = runs_root / f"{stock_code}_{year}_{now:%m%d_%H%M}"
    if run_dir.exists():
        return run_dir
    earlier = [d for d in runs_root.glob(f"{stock_code}_{year}_*") if d.is_dir()]
    run_dir.mkdir(parents=True)
    if earlier and seed:
        for path in max(earlier, key=lambda d: d.stat().st_mtime).glob("*_r0*.json"):
            shutil.copy2(path, run_dir / path.name)
    return run_dir


def run(stock_code, year, prompts_dirs, run_dir, api_key, dart_key, max_qa_rounds=1, quota_dirs=("data",),
        dummy_data=None):
    """Parts -> center -> one number check over all their text -> quality check -> (fix flagged parts,
    center again, number check again) -> cross-examination -> report.md and verification.md.
    A failed stage, or the main model hitting its daily limit, stops the stages after it;
    rerunning reuses every answer whose question is unchanged. prompts_dirs: folders searched in order for
    each prompt (see find_prompts). quota_dirs: where record files of calls made with the same key live,
    for the budget printed before the run. dummy_data: (part, csv path) of a member's dummy rows, see dummy.py."""
    run_dir = Path(run_dir)
    bundle = None
    caller = _Caller(run_dir, api_key)
    state = {"qa": [], "cross": None, "checked": None, "owners": {}, "answers": {}, "bad_format": {}, "missed": {},
             "excerpts": {}, "excerpt_sources": set()}
    stage = "지시서 읽기"
    try:
        paths = find_prompts(prompts_dirs)
        caller.status += [(f"지시서 {n}", "ℹ", path.as_posix()) for n, path in paths.items()]
        fragments = find_fragments(prompts_dirs)
        caller.status.append(("화면 조각", "ℹ", fragment_line(fragments)))
        specs = {n: load_prompt(path) for n, path in paths.items()}
        stage = "호출 예산"
        _check_budget(quota_dirs, max_qa_rounds)
        stage = "데이터 묶음"
        started = _begin(caller, stage)
        n_years = max([2, *(specs[n].scope.years for n in PART_NAMES if specs[n].scope)])
        plain = bundle = build_bundle(stock_code, year, n_years, dart_key)
        mine = dummy_data[0] if dummy_data else None
        if dummy_data:
            bundle, dummy_status = dummy.attach(plain, *dummy_data)
            caller.status += dummy_status
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "bundle.txt").write_text(bundle_text(bundle), encoding="utf-8")
        # bundle.txt is prompt text; verify.py reads these tables instead of parsing it.
        _write_json(run_dir / "bundle.json", {name: json.loads(t.to_json(orient="records", force_ascii=False)) for name, t in
                                              (("rows", all_rows(bundle)), ("metrics", bundle.metrics), ("sources", bundle.sources))})
        state["excerpts"] = {e["id"]: e["글"] for e in bundle.excerpts}
        state["excerpt_sources"] = {e["source_id"] for e in bundle.excerpts if e["source_id"]}
        caller.status.append(("데이터 묶음", "✅", f"재무 {len(bundle.records)}줄, 사업부문 {len(bundle.segments)}줄, "
                                                  f"발췌 {len(bundle.excerpts)}개, 지표 {len(bundle.metrics)}개, "
                                                  f"업종코드 {bundle.industry_code or '없음'} (기업개황 {now_kst()[:10]} 조회), "
                                                  f"업종명 {bundle.industry_name or '없음: ' + (bundle.industry_name_problem or '업종코드 없음')}"))
        caller.status.append(("주력 품목", "✅" if main_product(bundle)[0] else "⚠", main_product_line(bundle)))
        caller.status.append(("주가", "⚠" if bundle.prices.empty or bundle.price_stale else "✅",
                              price_line(bundle) + (f". 괴리율: 검증 실패 ({bundle.price_stale})" if bundle.price_stale else "")))
        caller.status.append(("주식수", "⚠" if bundle.shares.empty else "✅", shares_line(bundle)))
        cap = bundle.metrics[bundle.metrics["지표"] == "시가총액"]
        if len(cap) and cap["상태"].iloc[0] == COMPUTED and cap["이유"].iloc[0]:
            caller.status.append(("시가총액", "⚠", cap["이유"].iloc[0]))
        if eps_line(bundle):
            caller.status.append(("EPS 대조", "ℹ", eps_line(bundle)))
        _end(caller, stage, started)
        all_records = all_rows(bundle)
        # Every other part is asked from the bundle as it was before the dummy rows, so its question cannot change.
        base = {n: part_question(n, specs[n], bundle) + dummy.block(bundle) if n == mine else part_question(n, specs[n], plain)
                for n in PART_NAMES}
        notes = {}
        for rnd in range(max_qa_rounds + 1):
            stage = f"파트 (바퀴 {rnd})"
            started = _begin(caller, stage)
            for n in PART_NAMES:
                prompt = base[n]
                if notes.get(n):
                    prompt += f"\n\n[이전 답]\n{_plain(state['answers'][n])}\n\n[고칠 점]\n" + "\n".join(f"- {x}" for x in notes[n])
                state["answers"][n] = _write(caller, specs[n], rnd, prompt, state["bad_format"])
            _end(caller, stage, started)
            stage = f"센터장 (바퀴 {rnd})"
            started = _begin(caller, stage)
            parts_text = "\n\n".join(f"[파트 글: {specs[n].part}]\n{_plain(state['answers'][n])}" for n in PART_NAMES)
            prompt = (f"{_fill(specs['center'].body, bundle)}\n\n{CENTER_RULES}\n\n[쓸 칸]\n{_slots(specs['center'])}"
                      f"\n\n{parts_text}") + (dummy.block(bundle) if mine == "center" else "")
            if notes.get("center"):
                prompt += f"\n\n[이전 답]\n{_plain(state['answers']['center'])}\n\n[고칠 점]\n" + "\n".join(f"- {x}" for x in notes["center"])
            state["answers"]["center"] = _write(caller, specs["center"], rnd, prompt, state["bad_format"])
            _end(caller, stage, started)
            stage = f"숫자 대조 (바퀴 {rnd})"
            started = _begin(caller, stage)
            texts = {n: _plain(state["answers"][n]) for n in (*PART_NAMES, "center")}
            claims, state["owners"], state["missed"] = _extract_claims(caller, rnd, texts, all_records, bundle.metrics)
            claims, state["checked"] = check_linked(claims, bundle.metrics, all_records)
            _write_json(run_dir / "claims.json", [{**c, "파트": state["owners"].get(c["claim_id"], "알 수 없음")} for c in claims])
            render_check(state["checked"], bundle.metrics, bundle.sources, run_dir / f"check_r{rnd}.md")
            _end(caller, stage, started)
            if rnd == max_qa_rounds:
                break
            stage = f"품질 점검 (바퀴 {rnd})"
            started = _begin(caller, stage)
            draft = render_report(specs, state["answers"], bundle, run_dir / f"report_r{rnd}.md",
                                  state["bad_format"]).read_text(encoding="utf-8")
            check_md = (run_dir / f"check_r{rnd}.md").read_text(encoding="utf-8")
            prompt = f"{_fill(specs['qa'].body, bundle)}\n\n{QA_RULES}\n\n[리포트 초안]\n{draft}\n\n[숫자 대조]\n{check_md}"
            state["qa"] = _qa_notes(caller.ask("qa", rnd, prompt))
            notes = {}
            for item in state["qa"]:
                notes.setdefault(item["파트"], []).append(item["지적"])
            for _, row in state["checked"][state["checked"]["판정"] == FIX].iterrows():
                notes.setdefault(state["owners"].get(row["claim_id"]), []).append(
                    f"숫자 대조 FIX: '{row['문장']}'의 {row['적은 숫자']} {row['적은 단위']} → {row['이유']}")
            notes.pop("알 수 없음", None)
            _end(caller, stage, started)
            if not notes:
                break
        stage = "반대신문"
        started = _begin(caller, stage)
        report = render_report(specs, state["answers"], bundle, run_dir / "report.md", state["bad_format"])
        engine_numbers = (f"[지표 표]\n{_csv(bundle.metrics[['metric_id', '지표', '기준일', '값', '단위']])}\n\n"
                          f"[공통 표]\n{_csv(all_records[['rid', '항목', '값', '단위', '기준일', '상태']])}")
        prompt = (f"{_fill(specs['cross_exam'].body, bundle)}\n\n{CROSS_RULES}\n\n[최종 리포트]\n"
                  f"{report.read_text(encoding='utf-8')}\n\n[엔진 숫자]\n{engine_numbers}")
        state["cross"] = _read_json(caller.ask("cross_exam", 0, prompt))
        _end(caller, stage, started)
    except (CollectError, SkipStep) as err:
        caller.status.append((stage, "❌", str(err)))
        verification = render_verification(caller, state, bundle, run_dir / "verification.md") if run_dir.exists() else None
        if bundle is not None:
            render_html(run_dir, bundle, specs, fragments)
        return RunResult(tuple(caller.status), caller.calls, caller.reused, None, verification)
    verification = render_verification(caller, state, bundle, run_dir / "verification.md")
    render_html(run_dir, bundle, specs, fragments)
    return RunResult(tuple(caller.status), caller.calls, caller.reused, report, verification)


def _qa_notes(path):
    answer = _read_json(path)
    valid = {*PART_NAMES, "center"}
    if not isinstance(answer, list):
        return [{"파트": "알 수 없음", "지적": f"품질 점검 답이 JSON 배열이 아님: {Path(path).read_text(encoding='utf-8')[:200]}"}]
    return [{"파트": item.get("파트") if item.get("파트") in valid else "알 수 없음", "지적": str(item.get("지적", ""))}
            for item in answer if isinstance(item, dict)]


def _layout(specs):
    """{page: (title, owning prompt name or None, subheadings)} in page order, subheadings from the owner's 소제목."""
    owners = {p: n for n in (*PART_NAMES, "center") for p in specs[n].pages}
    return {p: (title, owners.get(p), specs[owners[p]].subs[p] if p in owners else subs)
            for p, (title, subs) in PAGES.items()}


def render_report(specs, answers, bundle, path, bad_format=()):
    """Report pages in layout order; each page's text comes from the prompt whose 리포트 칸 lists it."""
    lines = [f"# {bundle.stock_name}({bundle.stock_code}) {bundle.year} 리서치 리포트", ""]
    for page, (title, owner, subtitles) in _layout(specs).items():
        lines += [f"## {page}쪽 {title}", ""]
        if page == 1:
            lines += [price_line(bundle), ""]
        sections = answers.get(owner, {})
        missing = "(확인 필요: 다시 불러도 소제목이 목차와 다름)" if owner in bad_format else "(비어 있음)"
        for sub in subtitles:
            if page in PREFIX_PAGES and owner not in bad_format and not sections.get(sub):
                continue
            lines += [f"### {sub}", "", sections.get(sub) or missing, ""]
    shown = {s for _, _, subs in _layout(specs).values() for s in subs}
    extra = [(n, t, x) for n, sec in answers.items() for t, x in sec.items() if t not in shown]
    if extra:
        lines += ["## 목차에 없는 소제목 (AI가 만든 것)", ""]
        lines += [f"- {n} / {t}: {x}" for n, t, x in extra]
    path = Path(path)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _latest(run_dir, name):
    """The answer file a run ended with for one stage: highest round, and that round's format retry if any."""
    found = [(int(m[2]), bool(m[1]), p) for p in run_dir.glob(f"{name}*_r*.json")
             if (m := re.fullmatch(rf"{re.escape(name)}(_fmt)?_r(\d+)\.json", p.name))]
    return max(found)[2] if found else None


def render_html(run_dir, bundle, specs, fragments=None):
    """report.html from the files a run left in run_dir (no Gemini call), so an old run folder converts too.
    Claims are checked again with the engine copy in use, so an old folder shows today's verdicts."""
    from web_report import report_data, write_html  # web_report imports this module, so not at the top
    # shortcut: a folder rerun with fewer QA rounds keeps stale higher-round files and they win; use a fresh folder per run.
    run_dir = Path(run_dir)
    answers = {n: _sections(p) for n in (*PART_NAMES, "center") if (p := _latest(run_dir, n))}
    texts = {n: _plain(a) for n, a in answers.items()}
    checked = None
    main = _latest(run_dir, "claims")
    if main:
        rnd = main.stem.rsplit("_r", 1)[1]
        claims = load_claims(main)
        owners = {c["claim_id"]: _owner(c["문장"], texts) for c in claims}
        for name in texts:
            alone = run_dir / f"claims_{name}_r{rnd}.json"
            if alone.exists():
                claims += _tag_alone(name, load_claims(alone), owners)
        claims, checked = check_linked(claims, bundle.metrics, all_rows(bundle))
        excerpt_texts = {e["id"]: e["글"] for e in bundle.excerpts}
        excerpt_sources = {e["source_id"] for e in bundle.excerpts if e["source_id"]}
        checked["파트"] = [specs[o].part if o in specs else "알 수 없음" for o in checked["claim_id"].map(owners)]
        checked["발췌 대조"] = [excerpt_check(r["문장"], r["근거 id"], r["적은 숫자"], excerpt_texts, excerpt_sources)
                            for _, r in checked.iterrows()]
    pages = {p: {s: answers.get(owner, {}).get(s) for s in subs} for p, (_, owner, subs) in _layout(specs).items()}
    pages, checked = dummy.mark_inputs(bundle, pages, checked)
    return write_html(dummy.mark_data(report_data(bundle, pages, checked), bundle), run_dir / "report.html", fragments)


def render_verification(caller, state, bundle, path):
    """① number check ② cross-examination ③ checklist for a person ④ blank for the member's change of view."""
    lines = ["# 검증 기록지", "", "## 실행 상태", "", "| 단계 | 상태 | 메모 |", "|---|---|---|"]
    lines += [f"| {s} | {mark} | {memo} |" for s, mark, memo in caller.status]
    lines += ["", f"Gemini 실제 호출 {caller.calls}번, 재사용 {caller.reused}번", "", "## ① 숫자 대조", ""]
    checked = state["checked"]
    if checked is None:
        lines.append("(실행 안 됨)")
    else:
        lines += ["판정은 엔진 그대로예요. 발췌 대조 칸은 표 근거가 없는 숫자가 문장이 인용한 발췌(E#) 글에 있는지 코드가 찾은 결과예요.", "",
                  "| 주장 | 파트 | 적은 숫자 | 근거 id | 판정 | 이유 | 발췌 대조 |", "|---|---|---|---|---|---|---|"]
        lines += [f"| {r['claim_id']} {r['문장']} | {state['owners'].get(r['claim_id'], '')} | "
                  f"{'' if is_blank(r['적은 숫자']) else r['적은 숫자']} {r['적은 단위']} | {r['근거 id']} | {dummy.verdict(r, bundle)} | {r['이유']} | "
                  f"{excerpt_check(r['문장'], r['근거 id'], r['적은 숫자'], state['excerpts'], state['excerpt_sources'])} |"
                  .replace("\n", " ") for _, r in checked.iterrows()]
    lines += ["", "## ② 반대신문", ""]
    cross = state["cross"]
    if isinstance(cross, list):
        lines += [f"- {c.get('대상', '')}: {c.get('의견', '')}" if isinstance(c, dict) else f"- {c}" for c in cross] or ["(의견 없음)"]
    else:
        lines.append("(실행 안 됨)" if cross is None else f"(형식 오류) {cross}")
    lines += ["", "## ③ 사람 체크리스트", ""]
    lines += [f"- [ ] 형식 확인 필요 ({n}): 다시 불러도 JSON 키가 목차 소제목과 다름. 써야 할 키: {keys}"
              for n, keys in sorted(state["bad_format"].items())]
    lines += [f"- [ ] 품질 점검 지적 ({q['파트']}): {q['지적']}" for q in state["qa"]]
    lines += [f"- [ ] 숫자 뽑기 확인 필요 ({n}): 숫자 {k}개가 있는데 그 글만 따로 뽑아도 주장 0개"
              for n, k in state["missed"].items()]
    if checked is not None:
        left = checked[checked["판정"] != "PASS"]
        lines += [f"- [ ] 숫자 대조 {r['판정']} ({state['owners'].get(r['claim_id'], '')}): {r['문장']} / {r['이유']}"
                  + (" (변화량: 엔진 표에 변화량 줄이 없어 대조 못 하는 알려진 한계)"
                     if _norm(str(r["적은 단위"])) in DELTA_UNITS else "")
                  for _, r in left.iterrows()]
    lines += dummy.checklist(checked, bundle)
    if bundle is not None:
        if bundle.prices.empty:
            lines.append(f"- [ ] 주가 없음, 밸류에이션 괴리율 계산 불가: {bundle.price_error or '수집 안 됨'}")
        elif bundle.price_stale:
            lines.append(f"- [ ] 괴리율 검증 실패: {bundle.price_stale}")
        if bundle.shares.empty:
            lines.append(f"- [ ] 주식수 없음: {bundle.shares_error or '수집 안 됨'}")
        held = bundle.metrics[bundle.metrics["지표"].isin(VALUATION_NAMES) & (bundle.metrics["상태"] == REVIEW)]
        lines += [f"- [ ] 지표 {r['metric_id']} {r['지표']} 확인 필요: {r['이유']}" for _, r in held.iterrows()]
        lines += [f"- [ ] 사업부문 표 자동 점검: {p}" for p in bundle.segment_problems]
        lines += [f"- [ ] 발췌 {e['id']} {e['제목']}: {e['잘린 글자 수']:,}자 잘림" for e in bundle.excerpts if e["잘린 글자 수"]]
    lines += ["- [ ] 투자의견: 목표 배수와 BUY/HOLD 기준이 지시서에 들어오기 전까지 확인 필요",
              "", "## ④ 판단 변화", "", "(조원이 씀)", ""]
    path = Path(path)
    path.write_text("\n".join(lines), encoding="utf-8")
    return path
