"""KFA study team 1: hand a finished run folder to the maesu-objection verifier and save its results in that folder.

    py research-center/verify.py members/center/runs/004370_2025_1219_2210 --mock

[한국어 안내] 리포트를 다 만든 실행 폴더를 검증기에 넘겨요. 고치지 않고 실행만 해요.
    결과는 실행폴더/tribunal/ 에 생겨요. 판정 evaluation.json, 이의 prosecutor.json, 배심원 의견 juror_*.json,
    파트별 요약 summary_by_part.json, 짧은 id와 우리 rid 대응표 rid_map.json
    --mock  Gemini를 부르지 않고 검증기의 가짜 답으로 끝까지 돌려 봐요
"""

import argparse
import json
import re
import shutil
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "engine"), str(ROOT / "research-center")]

import pandas as pd  # noqa: E402

from engine import _complete_rid  # noqa: E402
from market import LISTED, PREF_CLOSE, SHARES_ITEMS  # noqa: E402
from pipeline import USAGE_LOG, drop_code_numbers, link_cited_numbers, usage_logged  # noqa: E402
from web_report import DATA_BLOCK, _fill_block  # noqa: E402

VERIFIER = ROOT / "verifier" / "maesu-objection"
SETTINGS = Path(__file__).resolve().parent / "verifier.yaml"
OUT = "tribunal"
PARTS = {"industry": "산업", "company": "기업·재무", "valuation": "밸류에이션", "center": "센터장"}
WHOLE = "리포트 전체"
ORDER = [*PARTS.values(), "알 수 없음", WHOLE]
OPINIONS = ("매수", "보유", "매도")
ASSUMED = "투자의견 미정, 보유로 가정"
FAILED = "검증을 끝내지 못했어요:"
CLOSE, PAST_CLOSE = "종가", "종가 (연말 기록)"
ISSUED, PAST_ISSUED = SHARES_ITEMS[0], f"{SHARES_ITEMS[0]} (연말 기록)"
# The verifier's per-claim evidence status (tribunal/evidence.py _claim_status) in three buckets for the screen.
EVIDENCE = {"근거 확인": "일치", "일부 확인": "일치", "실제 수치 불일치": "불일치", "근거 미확인": "검증 불가",
            "숫자 근거 없음": "검증 불가"}
# shortcut: keyword match on the objection text, so an objection about the opinion worded otherwise is missed;
# replace with the judge's own field if the verifier ever marks objections that target the opinion.
OPINION_WORDS = ("투자의견", "매수 의견", "보유 의견", "매도 의견", "목표주가", "목표 주가", "목표 배수", "목표배수")


def report_json(run_dir):
    found = DATA_BLOCK.search((run_dir / "report.html").read_text(encoding="utf-8"))
    return json.loads(found.group(2))


def _text(value):
    return "" if value is None else str(value)


def _report_date(run_dir):
    times = [json.loads(p.read_text(encoding="utf-8")).get("호출 시각", "") for p in run_dir.glob("*_기록.json")]
    return max(times)[:10]


def linked_claims(run_dir):
    """claims.json as the number check sees it: classification codes taken out, blank ids filled from [S#, E#]."""
    rows = pd.DataFrame(json.loads((run_dir / "bundle.json").read_text(encoding="utf-8"))["rows"])
    return link_cited_numbers(drop_code_numbers(json.loads((run_dir / "claims.json").read_text(encoding="utf-8"))), rows)[0]


def to_report(run_dir):
    """(verifier report.json dict, {short id: our rid or M#}). Rows get short ids R-1.. so the verifier's formulas
    never have to parse our rids, which contain '|' and spaces. Each metric also becomes a row, because the
    verifier's evidence table reads only data rows and skips a claim's M# evidence."""
    data, bundle = report_json(run_dir), json.loads((run_dir / "bundle.json").read_text(encoding="utf-8"))
    rows = pd.DataFrame(bundle["rows"])
    claims = linked_claims(run_dir)
    short = {rid: f"R-{n}" for n, rid in enumerate([*rows["rid"], *(m["metric_id"] for m in bundle["metrics"])], 1)}

    def ref(evidence_id):
        rid = _complete_rid(_text(evidence_id), rows)[0]
        return short.get(rid, _text(evidence_id))

    closes = [r["기준일"] for r in bundle["rows"] if r["항목"] == CLOSE]
    latest = max(closes, default=None)
    has_listed = any(r["항목"] == LISTED for r in bundle["rows"])

    def item(name, base_date):
        # The verifier's formula check reads every row named 종가 as the current price, so year-end closes get a name it skips.
        name = PAST_CLOSE if name == CLOSE and base_date != latest else name
        # It also takes listed and issued shares for one item, so two different counts would be reported as a contradiction.
        name = PAST_ISSUED if name == ISSUED and has_listed else name
        # The verifier drops ISO dates before looking for a year and otherwise assumes the latest fiscal year,
        # so the year goes into the name (a 2024 row was checked against the 2025 filing).
        found = re.match(r"(\d{4})-\d{2}-\d{2}$", _text(base_date))
        return f"{name} {found.group(1)}년" if found else name

    def metric_name(m):
        # The verifier recomputes 시가총액 as price x common shares. A cap that adds preferred shares gets a name its
        # fixed formula skips.
        if m["지표"] == "시가총액" and PREF_CLOSE in " ".join(m["입력 rid"]):
            return "시가총액 (보통주·우선주 합산)"
        return m["지표"]

    summary, meta = data["summary"], data["meta"]
    opinion = summary.get("opinion")
    assumed = opinion not in OPINIONS
    unverified = [ASSUMED + f" (엔진 투자의견: {opinion})"] if assumed else []
    unverified += [f"{c['claim']} ({c['note']})" for c in data.get("verification", {}).get("claims", [])
                   if c.get("status") != "pass"]
    report = {
        "meta": {"ticker": meta["ticker"], "name": meta["name"], "report_date": _report_date(run_dir),
                 "snapshot_date": summary.get("price_as_of") or meta["as_of"], "opinion": "보유" if assumed else opinion,
                 "demo": bool(meta.get("is_example")), "title": summary.get("one_line") or "",
                 "current_price": None if summary.get("current_price") is None else f"{summary['current_price']:,}",
                 "valuation_method": data.get("valuation", {}).get("method"), "sector": meta.get("industry"),
                 "source_file": run_dir.name},
        "claims": [{"claim_id": c["claim_id"], "text": c["문장"], "is_core": c["파트"] == "center",
                    "evidence": [{"ref_id": ref(e[0]), "value": _text(e[1]), "unit": _text(e[2])} for e in c["근거"]]}
                   for c in claims],
        "unverified": unverified,
        "sources": [{"sid": s["source_id"], "title": s["출처"], "url": _text(s.get("출처 URL")),
                     "date": _text(s.get("기준일 범위"))} for s in bundle["sources"]],
        "data_rows": [{"rid": short[r["rid"]], "item": item(r["항목"], r["기준일"]), "value": _text(r["값"]), "unit": _text(r.get("단위")),
                       "basis": _text(r.get("기준")), "as_of": _text(r.get("기준일")), "source": _text(r.get("source_id"))}
                      for r in bundle["rows"]] +
                     [{"rid": short[m["metric_id"]], "item": item(metric_name(m), m["기준일"]), "value": _text(m["값"]), "unit": _text(m["단위"]),
                       "as_of": _text(m["기준일"]),
                       "source": f"엔진 계산({m['metric_id']}), 입력: {', '.join(short.get(r, r) for r in m['입력 rid'])}"}
                      for m in bundle["metrics"]],
        "metrics": [{"mid": m["metric_id"], "name": m["지표"], "formula": m["계산식"],
                     "inputs": [short.get(rid, rid) for rid in m["입력 rid"]], "value": _text(m["값"])}
                    for m in bundle["metrics"]],
        "summary": [{"text": p["text"]} for p in data.get("conclusion", {}).get("points", [])],
    }
    return report, {s: rid for rid, s in short.items()}


def settings():
    """The verifier's own config.yaml with verifier.yaml laid over it, so the verifier folder is never edited."""
    sys.path.insert(0, str(VERIFIER))
    from tribunal.runner import load_config
    cfg, over = load_config(), yaml.safe_load(SETTINGS.read_text(encoding="utf-8"))

    def merge(base, top):
        return {**base, **{k: merge(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
                           for k, v in top.items()}}
    return merge(cfg, over)


def first_sentence(text):
    found = re.match(r".+?다\.", text, re.S)
    return (found.group(0) if found else text).strip()


def summary_by_part(run_dir, model=""):
    """Verifier results grouped by our parts, with counter-evidence ids turned back into our rids."""
    out = run_dir / OUT
    read = lambda name: json.loads((out / name).read_text(encoding="utf-8"))
    rid_map, ev, report = read("rid_map.json"), read("evaluation.json"), read("report.json")
    judge = read("judge.json")
    claims = linked_claims(run_dir)
    texts = {o["objection_id"]: o for o in read("prosecutor.json")["objections"]}
    for path in out.glob("juror_*.json"):
        extra = json.loads(path.read_text(encoding="utf-8")).get("extra_objection")
        if extra:
            texts[f"J-{path.stem.removeprefix('juror_')}"] = extra
    fix_part = {r["objection_id"]: r.get("fix_part") for r in judge.get("objection_rulings", [])}
    part_of = {c["claim_id"]: PARTS.get(c["파트"], "알 수 없음") for c in claims}
    found = (out / "result.json").exists()
    status = {c["claim_id"]: c["status"] for c in read("result.json")["evidence"]["claims"]} if found else {}
    groups = {}
    for c in claims:
        groups.setdefault(part_of[c["claim_id"]], {})[c["claim_id"]] = {
            "claim_id": c["claim_id"], "문장": c["문장"], "판정": ev["claim_verdicts"].get(c["claim_id"], "유지"),
            "근거 상태": status.get(c["claim_id"], ""), "근거 대조": EVIDENCE.get(status.get(c["claim_id"]), ""),
            "근거 id 빈칸": sum(1 for e in c["근거"] if not _text(e[0]).strip()), "이의": []}
    for v in ev["objection_verdicts"]:
        o = texts.get(v["objection_id"], {})
        text = _text(o.get("text"))
        item = {"objection_id": v["objection_id"], "판정": v["verdict"], "이의": first_sentence(text),
                "투자의견 겨냥": any(w in text + _text(o.get("quote")) for w in OPINION_WORDS),
                "반박 근거 rid": [rid_map.get(i, i) for i in o.get("counter_ids", [])]}
        part = part_of.get(v.get("claim_id")) or fix_part.get(v["objection_id"]) or WHOLE
        claim = groups.setdefault(part, {}).setdefault(v.get("claim_id") or "", {
            "claim_id": v.get("claim_id") or "", "문장": "(특정 주장 없이 리포트 전체에 낸 이의)", "판정": "",
            "근거 상태": "", "근거 대조": "", "근거 id 빈칸": 0, "이의": []})
        claim["이의"].append(item)
    assumed = report["unverified"][0] if report["unverified"] and report["unverified"][0].startswith(ASSUMED) else ""
    result = {"투자의견 가정": assumed, "리포트 판정": ev["report_grade"], "mock": ev.get("mock", False), "사용 모델": model,
              "파트": [{"파트": p, "근거 id 빈칸 수": sum(c["근거 id 빈칸"] for c in cs.values()), "주장": list(cs.values())}
                      for p, cs in sorted(groups.items(), key=lambda g: ORDER.index(g[0]) if g[0] in ORDER else len(ORDER))]}
    (out / "summary_by_part.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return result


def show(run_dir, value):
    """Put the verification result (or {"오류": reason}) into the run's report.html, where its 검증 결과 tab reads it."""
    page = Path(run_dir) / "report.html"
    page.write_text(_fill_block(page.read_text(encoding="utf-8"), "verifier-data", value), encoding="utf-8")


def verify(run_dir, mock, model=None):
    """Convert, run the verifier with verifier.yaml's provider, jurors and model (model overrides it for this run only),
    then write summary_by_part.json."""
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    run_dir = Path(run_dir)
    out = run_dir / OUT
    out.mkdir(exist_ok=True)
    report, rid_map = to_report(run_dir)
    text = json.dumps(report, ensure_ascii=False, indent=1)
    cfg = settings()
    gemini = cfg["providers"]["gemini"]
    gemini["model"] = model or gemini["model"]
    used = "mock" if mock else gemini["model"]
    previous, previous_model = out / "report.json", out / "model.txt"
    # The verifier reuses any answer in steps/ without checking its input or model, so a changed report, a changed model,
    # or answers whose model was never recorded start from no answers. A mock run neither reads nor writes steps/.
    model_changed = (previous_model.read_text(encoding="utf-8") if previous_model.exists() else "") != used
    if (previous.exists() and previous.read_text(encoding="utf-8") != text) or (model_changed and not mock):
        shutil.rmtree(out / "steps", ignore_errors=True)
    # A failed run must not leave an earlier (e.g. mock) verdict for summary_by_part to read.
    for old in out.iterdir():
        if old.is_file() and old != previous_model:
            old.unlink()
    previous.write_text(text, encoding="utf-8")
    if not mock:
        previous_model.write_text(used, encoding="utf-8")
    (out / "rid_map.json").write_text(json.dumps(rid_map, ensure_ascii=False, indent=1), encoding="utf-8")
    from tribunal.runner import run
    with usage_logged(run_dir / USAGE_LOG, "검증기"):
        run(out / "report.json", mock=mock, n_jurors=cfg["jurors"], out_root=run_dir, cfg=cfg, run_id=OUT)
    result = summary_by_part(run_dir, used)
    show(run_dir, result)
    return result


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="실행 폴더를 매수 이의 검증기에 넘기기")
    parser.add_argument("run_dir", type=Path, help="리포트를 다 만든 실행 폴더")
    parser.add_argument("--mock", action="store_true", help="Gemini 없이 검증기의 가짜 답으로 실행")
    parser.add_argument("--model", help="이번 실행만 쓸 Gemini 모델 (기본: verifier.yaml)")
    args = parser.parse_args()
    try:
        result = verify(args.run_dir, args.mock, args.model)
    except (OSError, ValueError, KeyError, RuntimeError) as err:
        reason = f"{type(err).__name__}: {err}"
        print(f"{FAILED} {reason}")
        try:
            show(args.run_dir, {"오류": reason})
        except (OSError, ValueError):
            pass
        return 1
    if result["투자의견 가정"]:
        print(f"⚠ {ASSUMED}")
    print(f"사용 모델: {result['사용 모델']}")
    print(f"리포트 판정: {result['리포트 판정']}")
    for part in result["파트"]:
        print(f"[{part['파트']}] 주장 {len(part['주장'])}개, 이의 {sum(len(c['이의']) for c in part['주장'])}개")
    print(f"결과 폴더: {(args.run_dir / OUT).as_posix()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
