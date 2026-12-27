"""KFA study team 1: segment tables and business-description excerpts from the annual report's
original text (DART document API), turned into shared-engine records.

The standard section numbers used here (L-0-2-n-L1, NT_C_D871100) were confirmed on one company
(Nongshim, 2025). When one is missing, nothing is guessed: the caller gets 확인 필요 and an excerpt.
Expects engine/ on sys.path. Member-facing messages are Korean on purpose.

[한국어 안내] 이 파일은 고치지 않고 실행만 해요.
    fetch_document()  사업보고서 원문을 받아 data/dart_doc/<접수번호>/ 에 저장해요 (있으면 다시 안 받아요)
    segment_sales()   영업부문 표(연결 주석)와 매출실적 표(II-4)를 공통 표 줄로 바꾸고 합계를 점검해요
    excerpts()        "II. 사업의 내용" 중 지정한 절의 글을 글자 수 상한까지 잘라 와요
    fact_tables()     "II. 사업의 내용"의 시장점유율·제품 가격·원재료 가격 표를 연도별 공통 표 줄로 바꿔요
    industry_code()   DART 기업개황에서 업종코드(KSIC)를 받아요 (업종명은 DART가 주지 않아요)
    industry_name()   업종코드의 이름을 data/ksic/의 분류표(한국표준산업분류 11차)에서 찾아요
"""

import io
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pandas as pd

from collect import DART_URL, NULL_TOKENS, REVIEW, CollectError, _dart_status, collect_table, dart_corp, http_get, to_number

COMPANY_SOURCE = "DART 기업개황 API"
KSIC_DIR = Path(__file__).resolve().parent.parent / "data" / "ksic"
# DART does not say which revision induty_code follows; docs/traps.md and data/ksic/README.md record how 11 was checked.
KSIC_REVISION = "11"
KSIC_SOURCE = "국가데이터처 산업직업분류 연계표 (한국표준산업분류 11차)"
KSIC_URL = "https://www.data.go.kr/data/15159305/fileData.do"
KSIC_AS_OF = "2026-05-06 수정본"
NOT_IN_TABLE = "분류표에 없음"
NO_TABLE = "분류표 파일을 못 찾음"
DOC_SOURCE_NOTE = "DART 사업보고서 원문: 연결재무제표 주석 영업부문"
DOC_SOURCE_BUSINESS = "DART 사업보고서 원문: II. 사업의 내용"
BUSINESS_NOTE = "L-0-2-{}-L1"
SEGMENT_GROUP = "{XBRL}NT_C_D871100"
CELL_TAGS = {"TD", "TH", "TE", "TU"}
# The filings write a literal '<' (e.g. <당기>) and a bare '&' (e.g. R&D) inside text.
_STRAY_LT = re.compile(r"<(?![A-Za-z/?!])")
_NAME = r"[A-Za-z][\w.:-]*"
_CLOSE = re.compile(rf"</({_NAME})\s*>")
_OPEN = re.compile(rf"<(?=({_NAME}))")
_START_TAG = re.compile(rf"<({_NAME})(\s[^<>]*?)(/?)>")
_ATTR = re.compile(rf'({_NAME})="([^"<>]*)"')
_STRAY_AMP = re.compile(r"&(?![A-Za-z]+;|#\d+;|#x[0-9A-Fa-f]+;)")
_UNIT = re.compile(r"단위\s*:\s*([^)\s]+)")
_RCPNO = re.compile(r"rcpNo=(\d{14})")
UNIT_SCALE = {"원": 1, "천원": 10 ** 3, "백만원": 10 ** 6, "억원": 10 ** 8}
# Units of II-4 tables with a 내수·수출·합계 column. The two filings in 억원 have none: Samsung's is read by its table
# titles (_titled_sales), and KEPCO's company-name column would be taken for that column.
KIND_COLUMN_UNITS = ("원", "천원", "백만원")
DOMESTIC = ("한국", "국내")
INTERNAL_SALES = "부문 간 내부거래를 포함한 금액"


def industry_code(stock_code, api_key):
    """KSIC code as DART writes it, kept as text so a leading zero survives; '' when DART has none."""
    data = http_get(f"{DART_URL}/company.json", {"crtfc_key": api_key, "corp_code": dart_corp(stock_code, api_key)[0]}).json()
    _dart_status(data)
    return (data.get("induty_code") or "").strip()


def industry_name(code, folder=KSIC_DIR):
    """(name, "") of a DART KSIC code, or ("", why not), from the agency's linkage table kept unchanged.
    In a row of revision N, 신분류 is revision N and 구분류 is N-1 (one to many, so old codes repeat), so names
    come from 신분류 only. Leading zeros are dropped (small class 011 is written 11, like division 11), so the
    code is matched at the level its length gives (분류범위 2~5 is 2~5 digits) after padding to that length."""
    files = sorted(Path(folder).glob("*.csv"))
    if len(files) != 1:
        return "", f"{NO_TABLE} ({Path(folder).name}/ 폴더에 CSV가 하나 있어야 하는데 {len(files)}개)"
    if not (code.isdigit() and 2 <= len(code) <= 5):
        return "", f"{NOT_IN_TABLE} (코드 {code}는 2~5자리 숫자가 아님)"
    table = pd.read_csv(files[0], encoding="cp949", dtype=str)
    rows = table[(table["분류종류"] == "KSIC") & (table["분류차순정보"] == KSIC_REVISION) & (table["분류범위"] == str(len(code)))]
    names = rows.loc[rows["신분류코드"].str.zfill(len(code)) == code, "신분류항목명"].drop_duplicates().tolist()
    if len(names) > 1:
        return "", f"분류표에 이름이 여러 개라 고르지 않음: {names}"
    return (names[0], "") if names else ("", NOT_IN_TABLE)


def report_rcept_no(records, year):
    """The filing number of the annual report for `year`, read from the engine's DART rows."""
    rows = records[records["기준일"].astype(str).str.startswith(str(year))]
    found = rows["출처 URL"].astype(str).str.extract(_RCPNO)[0].dropna().unique().tolist()
    if len(found) != 1:
        raise CollectError(f"{year}년 사업보고서 접수번호를 하나로 못 골랐어요: {found}")
    return found[0]


def fetch_document(rcept_no, api_key, cache_dir):
    """Main XML of the filing. A filing never changes, so an existing folder is reused as is."""
    folder = Path(cache_dir) / rcept_no
    main = folder / f"{rcept_no}.xml"
    if main.exists():
        return main
    resp = http_get(f"{DART_URL}/document.xml", {"crtfc_key": api_key, "rcept_no": rcept_no}, timeout=120)
    try:
        archive = zipfile.ZipFile(io.BytesIO(resp.content))
    except zipfile.BadZipFile:
        raise CollectError(f"원문 대신 다른 응답이 왔어요: {resp.text[:200]}") from None
    folder.mkdir(parents=True, exist_ok=True)
    with archive:
        for info in archive.infolist():
            target = (folder / Path(info.filename).name).resolve()
            if target.parent != folder.resolve():
                raise CollectError(f"원문 zip 안의 파일 이름이 이상해요: {info.filename}")
            target.write_bytes(archive.read(info))
    if not main.exists():
        raise CollectError(f"원문 zip에 본문 {main.name}이 없어요")
    return main


def _repair(raw):
    """Fix the two ways filings break XML outside the parts we read; docs/traps.md items 8 and 9 show both.
    Body text like '<ACI 세미나>' is text because no '</ACI>' exists anywhere in the filing; a start tag keeps
    only its well-formed name="value" attributes, which drops broken English-name ones (ENG="" LOTTE ... "")."""
    closed = set(_CLOSE.findall(raw))
    raw = _OPEN.sub(lambda m: "<" if m.group(1) in closed else "&lt;", raw)
    raw = _START_TAG.sub(lambda m: "<" + m.group(1) + "".join(
        f' {k}="{v}"' for k, v in dict(_ATTR.findall(m.group(2))).items()) + m.group(3) + ">", raw)
    return _STRAY_LT.sub("&lt;", _STRAY_AMP.sub("&amp;", raw))


def load_document(path):
    raw = _repair(Path(path).read_text(encoding="utf-8"))
    try:
        return ET.fromstring(raw.encode("utf-8"))
    except ET.ParseError as err:
        raise CollectError(f"원문 XML을 읽지 못했어요 ({err}). 확인 필요") from None


def _text(el):
    return " ".join("".join(el.itertext()).split())


def _key(text):
    return re.sub(r"\s", "", text)


def _grid(table):
    """Rows of cell texts with ROWSPAN/COLSPAN expanded, so column i means the same in every row."""
    rows, pending = [], {}
    for tr in table.iter("TR"):
        cells, row = [c for c in tr if c.tag in CELL_TAGS], []
        while cells or len(row) in pending:
            col = len(row)
            if col in pending:
                text, left = pending.pop(col)
                if left > 1:
                    pending[col] = (text, left - 1)
                row.append(text)
                continue
            cell = cells.pop(0)
            text, down = _text(cell), int(cell.get("ROWSPAN") or 1)
            for _ in range(int(cell.get("COLSPAN") or 1)):
                if down > 1:
                    pending[len(row)] = (text, down - 1)
                row.append(text)
        rows.append(row)
    return rows


def _number(text):
    value, problem = to_number(text)
    return None if problem else value


def _split(grid):
    """(header rows, data rows, index of the first number column) or None for a table without numbers."""
    data_start = next((i for i, row in enumerate(grid) if any(_number(c) is not None for c in row[1:])), None)
    if data_start is None:
        return None
    data = [row for row in grid[data_start:] if row]
    first_num = min(next(j for j, c in enumerate(r) if j and _number(c) is not None) for r in data
                    if any(_number(c) is not None for c in r[1:]))
    return grid[:data_start], data, first_num


def _table_text(grid):
    return "\n".join(" | ".join(row) for row in grid if any(row))


def _section(root, note):
    return next((s for s in root.iter() if s.tag.startswith("SECTION")
                 and (t := s.find("TITLE")) is not None and t.get("AASSOCNOTE") == note), None)


def _api_value(records, item, year):
    rows = records[(records["항목"] == item) & (records["기준일"] == f"{year}-12-31") & (records["기준"] == "연결")]
    return rows["값"].iloc[0] if len(rows) == 1 else None


def _check_total(total, unit, api, label):
    """Problem text, or None when the table total is within one table unit of the API value."""
    if total is None:
        return f"{label}: 합계 칸이 숫자가 아님"
    if api is None:
        return f"{label}: 대조할 API 값이 없음"
    diff = abs(total * UNIT_SCALE[unit] - api)
    return None if diff <= UNIT_SCALE[unit] else f"{label}: 표 합계와 API 값 차이 {diff:,.0f}원"


def _sum_problem(parts, total, label):
    # A text row inside a number table (LG Chem 2025: "연결회사의 외부고객으로부터…") reads as None; that table is
    # flagged instead of summed, so one odd row never stops the bundle.
    if total is None or any(p is None for p in parts):
        return f"{label}: 숫자가 아닌 칸이 있어 칸 합을 못 맞춤"
    return None if sum(parts) == total else f"{label}: 칸 합 {sum(parts):,} ≠ 합계 {total:,}"


def _note_tables(group):
    """(period word, unit, grid) for every number table in the segment note, in order."""
    period = unit = None
    for table in group.iter("TABLE"):
        grid = _grid(table)
        for row in grid:
            if row and _key(row[0]) in ("당기", "전기"):
                period = _key(row[0])
            for cell in row:
                if m := _UNIT.search(cell):
                    unit = m.group(1)
        if _split(grid):
            yield period, unit, grid


def _is_net_sales_by_region(grid):
    """Samsung 2025: one 순매출액 row over 국내, 미주, ... and 지역 합계."""
    header, data, first = _split(grid)
    names = [_key(c) for c in header[-1][first:]] if header else []
    return (any(_key(r[0]) == "순매출액" for r in data) and sum(n in DOMESTIC for n in names) == 1
            and names[-1] == "지역합계")


def _region_rows(grid, unit, year, records):
    header, data, first = _split(grid)
    names = [_key(c) for c in header[-1][first:]]
    wanted = ({"순매출액": ("지역 외부매출", "매출액(연간)")} if _is_net_sales_by_region(grid) else
              {"외부고객으로부터의수익": ("지역 외부매출", "매출액(연간)"), "부문영업손익": ("지역 부문영업손익", "영업이익(연간)")})
    rows, problems = [], []
    for row in data:
        if _key(row[0]) not in wanted:
            continue
        item, api_item = wanted[_key(row[0])]
        values = [_number(c) for c in row[first:]]
        rows += [{"항목": f"{item}({n})", "값": raw, "단위": unit, "기준일": f"{year}-12-31"}
                 for n, raw in zip(names, row[first:])]
        problems += [_sum_problem(values[:-1], values[-1], f"{year} {item}"),
                     _check_total(values[-1], unit, _api_value(records, api_item, year), f"{year} {item}")]
    if len(rows) != len(wanted) * len(names):
        problems.append(f"{year} 지역 표에서 {'·'.join(item.removeprefix('지역 ') for item, _ in wanted.values())} 줄을 못 찾음")
    return rows, problems


# A name cell is short: Nongshim's '제품, 상품, 기타' is 8 characters without spaces, while the description sentence
# LG Chem and NAVER 2025 put in the header ('각 보고부문이 수익을 창출하는 제품과 용역의 유형에 대한 기술') is 28.
NAME_CELL_MAX = 15


def _product_axis(grid):
    """True when a label column or header names products, as Nongshim's '제품과 용역' column does. Without it a
    region table with regions as rows (HiteJinro 2025: 한국, 일본, 기타) would pass the sum checks as products."""
    header, data, first = _split(grid)
    labels = [c for r in data for c in r[:first - 1]] + [c for r in header for c in r]
    return any(("제품" in c or "품목" in c) and len(_key(c)) <= NAME_CELL_MAX for c in labels)


def _product_rows(grid, unit, year, records):
    header, data, first = _split(grid)
    names = [_key(c) for c in header[-1][first:]]
    rows = [{"항목": f"품목 매출({_key(r[first - 1])}, {n})", "값": raw, "단위": unit, "기준일": f"{year}-12-31"}
            for r in data for n, raw in zip(names, r[first:])]
    values = [[_number(c) for c in r[first:]] for r in data]
    problems = [_sum_problem([v[j] for v in values[:-1]], values[-1][j], f"{year} 품목 {n}") for j, n in enumerate(names)]
    problems.append(_check_total(values[-1][-1], unit, _api_value(records, "매출액(연간)", year), f"{year} 품목 매출액"))
    return rows, problems


def is_total_row(product):
    """The II-4 row the table is checked against: Nongshim names it 매출총계, LG Chem and SK hynix 합 계."""
    key = _key(product)
    return "총계" in key or key == "합계"


def _business_sales_rows(grid, unit, year, records):
    """II-4 sales table: columns are fiscal periods newest first, so column i is `year - i`."""
    header, data, first = _split(grid)
    rows, problems = [], []
    for i in range(len(data[0]) - first):
        y = year - i
        cells = {(_key(r[first - 2]), _key(r[first - 1])): r[first + i] for r in data}
        rows += [{"항목": f"품목 매출({p}, {kind})", "값": raw, "단위": unit, "기준일": f"{y}-12-31"}
                 for (p, kind), raw in cells.items()]
        nums = {k: _number(v) for k, v in cells.items()}
        totals = {kind: v for (p, kind), v in nums.items() if is_total_row(p)}
        parts = [v for (p, kind), v in nums.items() if not is_total_row(p) and kind in ("합계", "소계")]
        if "합계" not in totals:
            problems.append(f"{y} II-4 매출 총계 줄을 못 찾음")
            continue
        problems += [_sum_problem(parts, totals["합계"], f"{y} II-4 품목"),
                     _sum_problem([v for k, v in totals.items() if k != "합계"], totals["합계"], f"{y} II-4 내수·수출"),
                     _check_total(totals["합계"], unit, _api_value(records, "매출액(연간)", y), f"{y} II-4 매출 총계")]
    return rows, problems


def _titled_sales(section, year, records):
    """II-4 tables told apart by their titles, as Samsung 2025 writes them: [(label, rows, problems, grid)].
    '주요 제품별 매출실적' has products but no total, so the total comes from the division table above it.
    '주요 지역별 매출 현황' has 내수 and 수출 rows, and its footnote says whether it is 별도 or 연결."""
    heading, unit, tables = "", None, []
    for node in _nodes(section):
        grid = _grid(node) if node.tag == "TABLE" else None
        if grid and _split(grid):
            tables.append({"heading": heading, "unit": unit, "grid": grid, "note": ""})
            continue
        text = _text(node)
        if m := _UNIT.search(text):
            unit = m.group(1)
        elif text.startswith("※") and tables:
            tables[-1]["note"] += text
        elif text:
            heading = text

    def read(table):
        header, data, first = _split(table["grid"])
        names = header[-1][first:] if header else []
        top_kisu = max((int(m.group(1)) for c in names if (m := _KISU.search(c))), default=0)
        years = [_period(c, year, top_kisu) for c in names]
        plain = table["unit"] in UNIT_SCALE and years == [year - i for i in range(len(years))]
        return (years, [(r[:first], r[first:]) for r in data]) if plain else (None, None)

    def row(name, table, y, raw, **extra):
        return {"항목": name, "값": raw, "단위": table["unit"], "기준일": f"{y}-12-31", **extra}

    out = []
    product = next((t for t in tables[1:] if re.search(r"제품별\s*매출", t["heading"]) and _split(t["grid"])[2] == 1), None)
    years, products = read(product) if product else (None, None)
    whole_years, divisions = read(tables[0]) if product else (None, None)
    if years and years == whole_years and all(is_total_row(c) for c in divisions[-1][0]):
        note = {"비고": INTERNAL_SALES} if "내부거래를 포함" in product["note"] else {}
        rows, problems = [], []
        for i, y in enumerate(years):
            total = _number(divisions[-1][1][i])
            rows += [row(f"품목 매출({labels[0]}, 합계)", product, y, cells[i], **note) for labels, cells in products]
            rows.append(row("품목 매출(합계, 합계)", tables[0], y, divisions[-1][1][i]))
            problems += [_sum_problem([_number(cells[i]) for _, cells in divisions[:-1]], total, f"{y} II-4 부문"),
                         _check_total(total, tables[0]["unit"], _api_value(records, "매출액(연간)", y), f"{y} II-4 매출 총계")]
        out.append(("II-4 주요 제품별 매출실적 표", rows, problems, product["grid"]))

    region = next((t for t in tables if re.search(r"지역별\s*매출", t["heading"])), None)
    years, regions = read(region) if region else (None, None)
    if years and {_key(labels[0]) for labels, _ in regions} == {"내수", "수출", "계"}:
        basis = [b for b in ("별도", "연결") if b in region["note"]]
        rows, problems = [], [] if len(basis) == 1 else ["II-4 지역별 매출 표가 별도인지 연결인지 모름"]
        for i, y in enumerate(years):
            rows += [row(f"지역별 매출({', '.join(dict.fromkeys(labels))})", region, y, cells[i],
                         기준=basis[0] if len(basis) == 1 else "해당 없음") for labels, cells in regions]
            problems.append(_sum_problem([_number(c[i]) for labels, c in regions if _key(labels[0]) != "계"],
                                         next(_number(c[i]) for labels, c in regions if _key(labels[0]) == "계"),
                                         f"{y} II-4 내수·수출"))
        out.append(("II-4 주요 지역별 매출 현황 표", rows, problems, region["grid"]))
    return out


def _to_records(rows, problems, *, source, reliability, url, rcept_no, records):
    """Shared-engine rows; when any check failed every row of that table is 확인 필요 with the reasons."""
    out = collect_table(pd.DataFrame(rows), level=1, source=source, source_url=url, reliability=reliability,
                        basis="연결", disclosed=rcept_no[:8], stock_code=records["종목코드"].iloc[0],
                        stock_name=records["종목명"].iloc[0])
    problems = [p for p in problems if p]
    if problems:
        out["상태"] = REVIEW
        out["비고"] = [("; ".join(filter(None, [n, *(f"⚠ 자동 점검: {p}" for p in problems)])))
                      for n in out["비고"].fillna("")]
    return out, problems


def segment_sales(root, year, records):
    """(segment records, problems, failed-table excerpts). records = the engine's consolidated DART rows,
    which give the filing URL and the API totals each table must match within one table unit."""
    rcept_no = report_rcept_no(records, year)
    url = f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={rcept_no}"
    meta = {"url": url, "rcept_no": rcept_no, "records": records}
    parts, problems, failed = [], [], []

    group = next((g for g in root.iter("TABLE-GROUP") if g.get("ACLASS") == SEGMENT_GROUP), None)
    if group is None:
        problems.append(f"연결 주석 영업부문 표({SEGMENT_GROUP})를 못 찾음")
    for period, unit, grid in (_note_tables(group) if group is not None else ()):
        y = year if period == "당기" else year - 1
        is_region = any(_key(r[0]) == "외부고객으로부터의수익" for r in grid if r) or _is_net_sales_by_region(grid)
        reader = _region_rows if is_region else _product_rows
        if unit not in UNIT_SCALE or period is None:
            problems.append(f"영업부문 표의 단위나 당기·전기를 모름 ({unit}, {period})")
            failed.append(("연결 주석 영업부문 표", _table_text(grid), DOC_SOURCE_NOTE))
            continue
        if not is_region and not _product_axis(grid):
            problems.append(f"영업부문 표({period})가 품목·제품별인지 확인 못 함: 품목 매출로 쓰지 않음")
            failed.append((f"연결 주석 영업부문 표 ({period}, 분류 모름)", _table_text(grid), DOC_SOURCE_NOTE))
            continue
        rows, bad = reader(grid, unit, y, records)
        keys = [(r["항목"], r["기준일"]) for r in rows]
        taken = {k for p in parts for k in zip(p["항목"], p["기준일"])}
        # Column names read from a mostly blank header row (LG Chem 2025) repeat, and a repeated rid stops the bundle.
        if len(set(keys)) != len(keys) or taken & set(keys):
            problems.append(f"영업부문 표({period})의 칸 이름이 겹쳐 줄을 만들지 않음")
            failed.append((f"연결 주석 영업부문 표 ({period}, 칸 이름 겹침)", _table_text(grid), DOC_SOURCE_NOTE))
            continue
        out, bad = _to_records(rows, bad, source=DOC_SOURCE_NOTE, reliability="상", **meta)
        parts.append(out)
        problems += bad
        if bad:
            failed.append((f"연결 주석 영업부문 표 ({period}, {'지역' if is_region else '품목'})", _table_text(grid), DOC_SOURCE_NOTE))

    section = _section(root, BUSINESS_NOTE.format(4))
    titled = [] if section is None else _titled_sales(section, year, records)
    for label, rows, bad, grid in titled:
        out, bad = _to_records(rows, bad, source=DOC_SOURCE_BUSINESS, reliability="중", **meta)
        parts.append(out)
        problems += bad
        if bad:
            failed.append((label, _table_text(grid), DOC_SOURCE_BUSINESS))
    tables = [] if section is None else [_grid(t) for t in section.iter("TABLE")]
    sales = next((i for i, g in enumerate(tables) if _split(g)), None)
    unit = next((m.group(1) for g in tables[:sales] for row in g for c in row if (m := _UNIT.search(c))), None) \
        if sales is not None else None
    if any("제품별" in label for label, *_ in titled):
        pass
    elif sales is None or unit not in KIND_COLUMN_UNITS:
        problems.append(f"II-4 매출실적 표({BUSINESS_NOTE.format(4)})를 못 찾았거나 단위를 모름")
    else:
        out, bad = _to_records(*_business_sales_rows(tables[sales], unit, year, records),
                               source=DOC_SOURCE_BUSINESS, reliability="중", **meta)
        parts.append(out)
        problems += bad
        if bad:
            failed.append(("II-4 매출실적 표", _table_text(tables[sales]), DOC_SOURCE_BUSINESS))

    segments = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()
    return segments, problems, [{"절": None, "제목": t, "글": g, "출처": source, "출처 URL": url,
                                 "잘린 글자 수": 0} for t, g, source in failed]


FACT_KINDS = {"시장점유율": re.compile(r"시장\s*점유율"), "원재료 가격": re.compile(r"원재료.*가격\s*변동"),
              "제품 가격": re.compile(r"제품.*가격\s*변동")}
_KISU = re.compile(r"제\s*(\d+)\s*(?:\(\S*\))?\s*기")
_YEAR = re.compile(r"(\d{4})\s*년")
_FULL_YEAR = re.compile(r"1\s*월?\s*~\s*12\s*월")
# "29,040(120g*5*8)": the price of one box, the box written in brackets (industry engine request 8).
_FACT_VALUE = re.compile(r"^([△▲-]?\d[\d,]*(?:\.\d+)?)\s*(%?)\s*(?:\((.+)\))?$")


def _period(header, year, top_kisu):
    """The year a column or row header names, or None for a quarter, a month or anything else."""
    if m := _KISU.search(header):
        return year - (top_kisu - int(m.group(1)))
    if (m := _YEAR.search(header)) and not re.search(r"분기|반기", header) and (
            "월" not in header or _FULL_YEAR.search(header)):
        return int(m.group(1))
    return None


def _fact_value(cell):
    """(number, box or "", is %) for a value cell, None for a blank, False for a cell that is not a number."""
    text = cell.strip()
    if text.lower() in NULL_TOKENS:
        return None
    m = _FACT_VALUE.match(text)
    if not m:
        return False
    number = _number(m.group(1).replace("△", "-").replace("▲", "-"))
    return False if number is None else (number, (m.group(3) or "").strip(), bool(m.group(2)))


def _fact_rows(kind, grid, unit, year):
    """(rows, problem) for one table: years as columns (most tables) or as the first label column (Nongshim's shares)."""
    values = [[_fact_value(c) for c in row] for row in grid]
    data_start = next((i for i, row in enumerate(values) if any(v for v in row[1:])), None)
    if data_start is None:
        return [], "숫자 칸이 없음"
    first = min(next(j for j, v in enumerate(values[i]) if j and v) for i in range(data_start, len(grid))
                if any(v for v in values[i][1:]))
    top_kisu = max((int(m.group(1)) for row in grid for c in row if (m := _KISU.search(c))), default=0)
    # A row of all blanks (Nongshim's 소맥 국내: - - -) comes before the first number, so data starts after the
    # last row that names years, not at the first number.
    named = [i for i in range(data_start) if any(_period(c, year, top_kisu) for c in grid[i][first:])]
    data_start = named[-1] + 1 if named else data_start
    header, data = grid[:data_start], grid[data_start:]
    by_row = [_period(r[0], year, top_kisu) for r in data]
    if all(by_row):
        names = [_key(c) for c in header[-1][first:]] if header else []
        cells = [(y, [*dict.fromkeys(c for c in r[1:first] if c.strip())], n, cell)
                 for y, r in zip(by_row, data) for n, cell in zip(names, r[first:])]
    else:
        columns = [_period(c, year, top_kisu) for c in (header[-1][first:] if header else [])]
        if not any(columns):
            return [], f"연 단위 칸이 없음 (칸 이름: {header[-1][first:] if header else []})"
        cells = [(y, [*dict.fromkeys(c for c in r[:first] if c.strip())], "", cell)
                 for r in data for y, cell in zip(columns, r[first:]) if y]
    rows = []
    for y, labels, column, cell in cells:
        value = _fact_value(cell)
        if value is None:
            continue
        if value is False:
            return [], f"숫자로 못 읽는 칸: {cell}"
        number, box, percent = value
        cell_unit = "%" if percent or kind == "시장점유율" else unit
        if not cell_unit or "," in cell_unit:
            return [], f"단위를 하나로 못 정함 ({unit})"
        name = ", ".join(" ".join(l.split()) for l in [*labels, *([column] if column else [])])
        rows.append({"항목": f"{kind}({name}{', ' + box if box else ''})", "값": number, "단위": cell_unit,
                     "기준일": f"{y}-12-31"})
    return rows, ""


def fact_tables(root, year, records):
    """(records, problems) for the market-share, product-price and raw-material-price tables of II. 사업의 내용.
    A table is the one right after a heading naming its kind; a table read only partly gives no rows at all."""
    rcept_no = report_rcept_no(records, year)
    found, problems = {k: 0 for k in FACT_KINDS}, []
    rows = []
    for section in root.iter():
        title = section.find("TITLE") if section.tag.startswith("SECTION") else None
        if title is None or not re.fullmatch(r"L-0-2-\d+-L1", title.get("AASSOCNOTE") or ""):
            continue
        heading, unit = "", None
        for el in section.iter():
            if el.tag in ("P", "TITLE") and (text := _text(el)):
                heading = text
                unit = (m.group(1) if (m := _UNIT.search(text)) else None) or unit
            elif el.tag == "TABLE":
                grid = _grid(el)
                unit = next((m.group(1) for row in grid[:2] for c in row if (m := _UNIT.search(c))), unit)
                kind = next((k for k, rx in FACT_KINDS.items() if rx.search(heading)), None)
                if kind and any(v for row in grid for v in map(_fact_value, row[1:])):
                    found[kind] += 1
                    got, problem = _fact_rows(kind, grid, unit, year)
                    if problem:
                        problems.append(f"{kind} 표 ({heading[:40]}): {problem}. 줄로 만들지 않음")
                    rows += got
    problems += [f"{k} 표를 못 찾음" for k, n in found.items() if not n]
    if not rows:
        return pd.DataFrame(), problems
    table = pd.DataFrame(rows).drop_duplicates()
    clash = table.duplicated(["항목", "기준일"], keep=False)
    if clash.any():
        problems.append(f"같은 항목·연도에 값이 둘 이상이라 뺌: {sorted(set(table.loc[clash, '항목']))}")
        table = table[~clash]
    out, _ = _to_records(table.to_dict("records"), [], source=DOC_SOURCE_BUSINESS, reliability="중",
                         url=f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={rcept_no}", rcept_no=rcept_no, records=records)
    return out, problems


def _nodes(el):
    """The paragraphs and tables under el in reading order, without going inside a table."""
    for child in el:
        if child.tag in ("TABLE", "P", "TITLE"):
            yield child
        else:
            yield from _nodes(child)


def _blocks(el):
    for node in _nodes(el):
        if node.tag == "TABLE":
            yield _table_text(_grid(node))
        elif text := _text(node):
            yield text


def excerpts(root, numbers, max_chars, url):
    """One excerpt per business subsection n (L-0-2-n-L1): paragraphs and tables as text, cut at max_chars.
    Failed-table excerpts from segment_sales carry 절 None, so a part's scope keeps them with the segment rows."""
    out = []
    for n in numbers:
        section = _section(root, BUSINESS_NOTE.format(n))
        if section is None:
            out.append({"절": n, "제목": f"II-{n} (확인 필요: {BUSINESS_NOTE.format(n)} 절을 못 찾음)", "글": "",
                        "출처": DOC_SOURCE_BUSINESS, "출처 URL": url, "잘린 글자 수": 0})
            continue
        title = _text(section.find("TITLE"))
        body = "\n".join(b for b in _blocks(section) if b != title)
        out.append({"절": n, "제목": title, "글": body[:max_chars], "출처": DOC_SOURCE_BUSINESS, "출처 URL": url,
                    "잘린 글자 수": max(0, len(body) - max_chars)})
    return out
