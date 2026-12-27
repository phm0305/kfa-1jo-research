"""KFA study team 1: one run's result as a single HTML page in the team prototype design.

web/template.html draws the whole screen from one JSON block (<script id="report-data">); this module
only fills that block. It writes nothing the run did not produce: a missing value is None, which the
page shows as "확인 필요". pipeline.render_html reads a run folder and calls write_html.

[한국어 안내] 실행 결과 폴더를 1조 시제품 화면(report.html) 한 장으로 바꿔요. 마크다운 리포트·검증 기록지는 그대로 있고,
    이 화면은 보여주기용이에요. 결과에 없는 칸은 "확인 필요"로 보여요.
"""

import json
import re
from pathlib import Path

from collect import is_blank
from engine import FIX, PASS
from market import PER_SHARE_ITEMS, PREF_EXCLUDED, current_price
from pipeline import _eok, all_rows, business_products, ksic_source, main_product

TEMPLATE = Path(__file__).resolve().parent / "web" / "template.html"
NEED = "확인 필요"
PANEL_PAGES = {"industry": 2, "company": 3, "valuation": 4}
# Shown on page 4 as the engine computed them; key_metrics carries only the fiscal year, and the price-based three are
# dated by the close.
MARKET_METRICS = ("EPS", "BPS", "시가총액", "PER", "PBR")
SEVERITY = {"pass": 0, "hold": 1, "reject": 2}
VERIFIER_BLOCK = re.compile(r'<script type="application/json" id="verifier-data">(.*?)</script>', re.S)
DATA_BLOCK = re.compile(r'(<script type="application/json" id="report-data">)(.*?)(</script>)', re.S)
CITATION = re.compile(r"(?<![A-Za-z0-9])[ME]\d+(?!\d)|\d{6}\|[^|\]\n]+\|[^|\]\n]+\|\d{4}-\d{2}-\d{2}")
SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n")
LOWER_IS_BETTER = {"부채비율"}
TRENDS = {"개선": "up", "악화": "down", "횡보": "flat"}
INDUSTRY_HEADER = ("업종", "추세", "한 줄 제목")


def _number(value, digits):
    return None if is_blank(value) else round(float(value), digits)


def _eok_number(row):
    text = _eok(row)
    return float(text) if text else None


def _text(page):
    return "\n\n".join(t for t in page.values() if t)


def _paragraphs(text):
    """Blank-line separated paragraphs; line breaks inside one (a point and its "- " lines) are kept for the page."""
    return [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]


def _why(metric_id, texts):
    """The first sentence of a part's text whose only M#, E# or rid citation is this metric, or ""."""
    for text in texts:
        for sentence in SENTENCE_END.split(text):
            if _citations(sentence) == {metric_id}:
                return sentence.strip()
    return ""


def _unused(text):
    """A slot with nothing to show; the center prompt fills a slot it has no point for with "해당 없음 ..."."""
    return not text or not text.strip() or text.strip().startswith("해당 없음")


def _citations(text):
    return {c.rsplit("|", 1)[0] if c.count("|") == 4 else c for c in CITATION.findall(text)}


def _first_source(label):
    found = re.search(r"S\d+", str(label or ""))
    return found.group(0) if found else None


def _verification(checked):
    claims = {}
    for _, row in checked.iterrows():
        status = "pass" if row["판정"] == PASS else "reject" if row["판정"] == FIX else "hold"
        note = f"{row['근거 id'] or '근거 id 없음'} → {row['판정']}"
        if not is_blank(row["이유"]) and row["이유"]:
            note += f": {row['이유']}"
        if row["발췌 대조"]:
            note += f" / {row['발췌 대조']}"
        item = claims.setdefault(row["claim_id"], {"claim": row["문장"] or NEED, "part": row["파트"], "status": status,
                                                   "note": "", "source": _first_source(row["출처 번호"]), "returned_to": None})
        if SEVERITY[status] > SEVERITY[item["status"]]:
            item["status"] = status
        item["note"] = f"{item['note']} | {note}" if item["note"] else note
    return list(claims.values())


def _metric_value(metrics, name):
    hit = metrics[metrics["지표"] == name]
    return None if hit.empty or is_blank(hit["값"].iloc[0]) else float(hit["값"].iloc[0])


def _market(metrics):
    """valuation.details for section.html: the market metrics and, as the table's footnote, how each was computed."""
    rows = [m for _, m in metrics[metrics["지표"].isin(MARKET_METRICS)].iterrows()]
    return {"market": [{"label": m["지표"], "value": _number(m["값"], 2), "unit": m["단위"], "id": m["metric_id"]} for m in rows],
            "notes": {"market": " / ".join(f"{m['지표']} = {m['계산식']}" + (f" ({m['이유']})" if m["이유"] else "") for m in rows)}}


def _blank_reasons(bundle, rows, price):
    """[{cell, id, reason}] for every cell the page shows as 확인 필요: the page prints the reason, never a number
    found in the text. id is the metric's M#, or "" for a cell that is not a metric."""
    year, out = bundle.year, []
    no_price = bundle.price_error or bundle.price_stale or "확인된 종가가 묶음에 없음"
    if price is None:
        out.append({"cell": "현재가", "id": "", "reason": no_price})
    out += [{"cell": "투자의견", "id": "", "reason": "목표가와 비교 기준(기준금리, 주식시장 장기 수익률)이 엔진에 없어 정하지 않음"},
            {"cell": "목표가", "id": "", "reason": "센터장이 정한 목표 배수로 계산하는 단계가 엔진에 아직 없음"},
            {"cell": "상승 여력", "id": "", "reason": "목표가가 없어 계산하지 않음"}]
    metrics = bundle.metrics
    out += [{"cell": f"{m['지표']} {m['기준일'][:4]}년", "id": m["metric_id"], "reason": m["이유"] or "이유 기록 없음"}
            for _, m in metrics.iterrows() if is_blank(m["값"]) and m["기준일"][:4] >= str(year - 1)]
    # A metric with only this year's value has an empty last-year cell in the page 3 table.
    dated = metrics["기준일"].str[:4]
    out += [{"cell": f"{name} {year - 1}년", "id": "", "reason": f"엔진이 {year - 1}년 값은 계산하지 않음"}
            for name in metrics.loc[dated == str(year), "지표"].drop_duplicates()
            if not ((metrics["지표"] == name) & (dated == str(year - 1))).any()]
    return out + [{"cell": f"{r['item']} {y}년", "id": "", "reason": "묶음에 이 해의 값이 없음"}
                  for r in rows if r["kind"] == "amount" for y, v in ((year - 1, r["prev"]), (year, r["curr"])) if v is None]


def report_data(bundle, pages, checked):
    """The template's JSON. pages: {page number: {subheading: text}} as the run left them; checked: the engine's
    claim check plus the columns 파트 (the writing part's name) and 발췌 대조 (excerpt_check result)."""
    year = bundle.year
    records, metrics = bundle.records, bundle.metrics
    rows_by_rid = all_rows(bundle)
    source_of = dict(zip(rows_by_rid["rid"], rows_by_rid["source_id"]))
    price = current_price(bundle.prices)
    part_texts = [_text(pages.get(p, {})) for p in PANEL_PAGES.values()]
    by_year = lambda table, y: table[table["기준일"].str[:4] == str(y)]

    key_metrics = [{"label": f"{m['지표']} ({m['metric_id']})" + (f" {PREF_EXCLUDED}" if PREF_EXCLUDED in (m["이유"] or "") else ""), "value": _number(m["값"], 2), "unit": m["단위"], "star": False,
                    "why": _why(m["metric_id"], part_texts),
                    "source": source_of.get(m["입력 rid"][0]) if len(m["입력 rid"]) else None}
                   for _, m in by_year(metrics, year).iterrows()]

    rows = []
    for item in records.loc[~records["항목"].isin(PER_SHARE_ITEMS), "항목"].drop_duplicates():
        values = {y: by_year(records[records["항목"] == item], y) for y in (year - 1, year)}
        prev, curr = (_eok_number(v.iloc[0]) if len(v) else None for v in values.values())
        rows.append({"item": item, "prev": prev, "curr": curr, "kind": "amount"})
    for name in metrics["지표"].drop_duplicates():
        found = {y: by_year(metrics[metrics["지표"] == name], y) for y in (year - 1, year)}
        ids = ", ".join(f["metric_id"].iloc[0] for f in found.values() if len(f))
        if not ids:
            continue
        prev, curr = (_number(f["값"].iloc[0], 2) if len(f) else None for f in found.values())
        rows.append({"item": f"{name} ({ids})", "prev": prev, "curr": curr, "kind": "ratio",
                     **({"lower_is_better": True} if name in LOWER_IS_BETTER else {})})

    product, products = main_product(bundle)[0], business_products(bundle.segments)
    line = products[(products["품목"] == product) & (products["종류"] == "합계")].sort_values("기준일")
    series = [{"period": r["기준일"][:4], "value": _eok_number(r)} for _, r in line.iterrows()]
    series_label = (f"{product} 매출 (II. 사업의 내용 품목 표 합계, 억원) [{line['source_id'].iloc[0]}]"
                    if product and len(line) else NEED)

    body = lambda page: {s: t for s, t in pages.get(page, {}).items() if not (page == PANEL_PAGES["industry"] and s in INDUSTRY_HEADER)}
    notes = lambda page: [{"text": p, "source": None} for p in _paragraphs(_text(body(page)))] or [{"text": NEED, "source": None}]
    industry = pages.get(PANEL_PAGES["industry"], {})
    summary_text = _paragraphs(_text(pages.get(1, {})))
    points = []
    for text in pages.get(5, {}).values():
        if _unused(text):
            continue
        cited = _citations(text)
        refs = [panel for panel, page in PANEL_PAGES.items() if cited & _citations(_text(pages.get(page, {})))]
        points.append({"text": text, "refs": refs})

    return {
        "meta": {"is_example": False, "ticker": bundle.stock_code, "name": bundle.stock_name, "industry": industry.get("업종") or NEED,
                 "as_of": records["기준일"].max(), "currency": "KRW",
                 "ksic": {"code": bundle.industry_code or None, "name": bundle.industry_name or None,
                          "source": ksic_source(bundle) or None}},
        "summary": {"opinion": NEED, "one_line": summary_text[0] if summary_text else NEED,
                    "current_price": None if price is None else float(price["값"]),
                    "price_as_of": None if price is None else price["기준일"],
                    "price_source": None if price is None else price["source_id"],
                    "upside_note": "검증 실패" if bundle.price_stale else None},
        "key_metrics": key_metrics,
        "industry": {"trend": TRENDS.get((industry.get("추세") or "").strip()),
                     "headline": industry.get("한 줄 제목") or NEED, "series_label": series_label,
                     "series": series, "notes": notes(PANEL_PAGES["industry"])},
        "company": {"unit": "단위: 억 원 (연결 재무제표 기준), 비율: %",
                    "periods": [str(year - 1), str(year)], "rows": rows, "drivers": notes(PANEL_PAGES["company"])},
        "valuation": {"method": NEED, "method_reason": "", "bps": _metric_value(metrics, "BPS"), "multiples": [],
                      "target_multiple": None, "conclusion": _text(pages.get(PANEL_PAGES["valuation"], {})) or NEED,
                      "details": _market(metrics)},
        "blank_reasons": _blank_reasons(bundle, rows, price),
        "conclusion": {"points": points or [{"text": NEED, "refs": []}]},
        # For section.html: every page's subheadings in the owning prompt's order, an unused slot kept with "".
        "pages": {str(p): {s: "" if _unused(t) else t for s, t in subs.items()} for p, subs in pages.items()},
        "verification": {"claims": _verification(checked) if checked is not None else []},
        # The page hides citations in the text; this maps a rid (first four fields, as the engine reads a short rid)
        # or an M# (its first input row) to the S# its footnote points at.
        "cite_sources": [{"cite": "|".join(rid.split("|")[:4]), "source": s} for rid, s in source_of.items() if s]
                        + [{"cite": m["metric_id"], "source": source_of[m["입력 rid"][0]]} for _, m in metrics.iterrows()
                           if len(m["입력 rid"]) and source_of.get(m["입력 rid"][0])],
        "sources": [{"id": s["source_id"], "name": s["출처"], "as_of": s["기준일 범위"]} for _, s in bundle.sources.iterrows()]
                   + [{"id": e["id"], "name": f"발췌: {e['제목']} [{e['source_id']}]", "as_of": ""} for e in bundle.excerpts],
    }


def _fill_block(html, block_id, value):
    # "<\/" is a valid JSON escape for "/", so the text stays exact while no "</script>" can end the block early.
    text = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False).replace("</", "<\\/")
    html, n = re.subn(rf'(<script type="application/json" id="{block_id}">)(.*?)(</script>)',
                      lambda m: f"{m[1]}\n{text}\n{m[3]}", html, count=1, flags=re.S)
    if n != 1:
        raise ValueError(f"{TEMPLATE} has no <script id=\"{block_id}\"> block")
    return html


def write_html(data, path, fragments=None):
    """fragments: {part: section.html path}; the page runs each in place of the panels that part owns."""
    shown = {part: {"file": Path(f).as_posix(), "html": Path(f).read_text(encoding="utf-8")} for part, f in (fragments or {}).items()}
    html = _fill_block(_fill_block(TEMPLATE.read_text(encoding="utf-8"), "report-data", data), "report-fragments", shown)
    path = Path(path)
    path.write_text(html, encoding="utf-8")
    return path


def redraw(path, fragments=None):
    """preview.html next to a report.html, drawn with today's template and fragments from the JSON the report
    carries: no Gemini, DART or price call, so its numbers stay those of its run, and the report is left as it was."""
    path = Path(path)
    html = path.read_text(encoding="utf-8")
    found, verdict = DATA_BLOCK.search(html), VERIFIER_BLOCK.search(html)
    if not found:
        raise ValueError(f"{path.as_posix()}에 report-data 블록이 없어요")
    preview = write_html(json.loads(found[2]), path.with_name("preview.html"), fragments)
    if verdict:
        preview.write_text(_fill_block(preview.read_text(encoding="utf-8"), "verifier-data", json.loads(verdict[1])), encoding="utf-8")
    return preview
