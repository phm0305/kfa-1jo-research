"""Offline tests for verify.py: the converted report passes the verifier's own schema, and results map back to our rids.

Run from the repo root: py -B -m pytest research-center/test_verify.py -q
"""

import json
import sys
from types import SimpleNamespace

import verify as v

sys.path.insert(0, str(v.VERIFIER))
from tribunal.schemas import Report  # noqa: E402

RID = "004370|매출액(연간)|연결|2025-12-31|DART 단일회사 전체 재무제표 API"
PRICE = "004370|종가|해당 없음|2026-12-17|금융위원회 주식시세정보 API (공공데이터포털)"
YEAR_END = "004370|종가|해당 없음|2025-12-30|금융위원회 주식시세정보 API (공공데이터포털)"


def run_folder(tmp_path, opinion="확인 필요"):
    data = {"meta": {"ticker": "004370", "name": "농심", "industry": "식품", "as_of": "2025-12-31", "is_example": False},
            "summary": {"opinion": opinion, "one_line": "한 줄", "current_price": 344500, "price_as_of": "2026-12-17"},
            "valuation": {"method": "PER"}, "conclusion": {"points": [{"text": "결론", "refs": []}]},
            "verification": {"claims": [{"claim": "[추세] 개선", "status": "hold", "note": "근거 없음"},
                                        {"claim": "매출", "status": "pass", "note": ""}]}}
    (tmp_path / "report.html").write_text(
        f'<script type="application/json" id="report-data">{json.dumps(data, ensure_ascii=False)}</script>'
        '<script type="application/json" id="verifier-data">null</script>', encoding="utf-8")
    rows = [{"rid": RID, "항목": "매출액(연간)", "값": 3514315500097, "단위": "원", "기준": "연결", "기준일": "2025-12-31",
             "source_id": "S3"},
            {"rid": PRICE, "항목": "종가", "값": 344500, "단위": "원", "기준": "해당 없음", "기준일": "2026-12-17",
             "source_id": "S6"},
            {"rid": YEAR_END, "항목": "종가", "값": 432500, "단위": "원", "기준": "해당 없음", "기준일": "2025-12-30",
             "source_id": "S6"}]
    bundle = {"rows": rows, "sources": [{"source_id": "S3", "출처": "DART", "출처 URL": "u", "기준일 범위": "2025-12-31"}],
              "metrics": [{"metric_id": "M6", "지표": "시가총액", "계산식": "종가 × 발행주식수", "입력 rid": [PRICE], "값": 2.1e12,
                           "단위": "원", "기준일": "2026-12-17"}]}
    (tmp_path / "bundle.json").write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")
    claims = [{"claim_id": "C-1", "문장": "매출 3.5조", "근거": [[RID.rsplit("|", 1)[0], "3,514,315,500,097", "원"]],
               "파트": "company"},
              {"claim_id": "C-2", "문장": "주가 344,500원", "근거": [[PRICE, "344500", "원"], ["M6", "2.1", "조원"]],
               "파트": "center"},
              {"claim_id": "C-3", "문장": "근거 없는 숫자 1원", "근거": [["", "1", "원"]], "파트": "center"}]
    (tmp_path / "claims.json").write_text(json.dumps(claims, ensure_ascii=False), encoding="utf-8")
    (tmp_path / "center_r1_기록.json").write_text(json.dumps({"호출 시각": "2026-12-19 22:10"}), encoding="utf-8")
    return tmp_path


def test_converted_report_passes_the_verifier_schema_with_short_ids_and_an_assumed_opinion(tmp_path):
    report, rid_map = v.to_report(run_folder(tmp_path))

    parsed = Report.model_validate(report)
    assert parsed.meta.opinion == "보유" and parsed.unverified[0].startswith(v.ASSUMED)
    assert rid_map == {"R-1": RID, "R-2": PRICE, "R-3": YEAR_END, "R-4": "M6"}
    # only the latest close keeps the name the verifier's formula check reads as the current price
    # and every dated row carries its year, which the verifier cannot read from an ISO date
    assert [r.item for r in parsed.data_rows] == ["매출액(연간) 2025년", "종가 2026년", f"{v.PAST_CLOSE} 2025년", "시가총액 2026년"]
    assert parsed.data_rows[3].source == "엔진 계산(M6), 입력: R-2"
    # the four-field cite (source dropped) is completed the way the engine's number check does
    assert [e.ref_id for e in parsed.claims[0].evidence] == ["R-1"]
    assert [e.ref_id for e in parsed.claims[1].evidence] == ["R-2", "R-4"] and parsed.claims[1].is_core
    assert parsed.metrics[0].inputs == ["R-2"] and parsed.meta.report_date == "2026-12-19"
    assert v.to_report(run_folder(tmp_path, "매수"))[0]["meta"]["opinion"] == "매수"


def test_only_a_cap_with_preferred_shares_skips_the_verifiers_own_formula(tmp_path):
    from tribunal import formula_check
    run_dir = run_folder(tmp_path)
    bundle = json.loads((run_dir / "bundle.json").read_text(encoding="utf-8"))
    preferred = "005380|우선주 종가(현대차우 005385)|해당 없음|2026-12-17|금융위원회 주식시세정보 API (공공데이터포털)"
    row = {"단위": "원", "기준": "해당 없음", "source_id": "S7"}
    bundle["rows"] += [{**row, "rid": "issued", "항목": "발행주식수(보통주)", "값": 100, "단위": "주", "기준일": "2025-12-31"},
                       {**row, "rid": "listed", "항목": "상장주식수(보통주)", "값": 90, "단위": "주", "기준일": "2026-12-17"},
                       {**row, "rid": preferred, "항목": "우선주 종가(현대차우 005385)", "값": 5, "기준일": "2026-12-17"}]
    metric = {"단위": "원", "기준일": "2026-12-17", "계산식": "x"}
    # the same year as PER, or the verifier does not pair them
    eps = {**metric, "metric_id": "M7", "지표": "EPS", "값": 1000, "입력 rid": []}
    per = {**metric, "metric_id": "M8", "지표": "PER", "단위": "배", "값": 344.5, "입력 rid": [PRICE]}

    def recomputed(inputs):
        cap = {**metric, "metric_id": "M6", "지표": "시가총액", "값": 344500 * 90, "입력 rid": inputs}
        body = {**bundle, "metrics": [cap, eps, per]}
        (run_dir / "bundle.json").write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
        return [(r["name"], r["status"]) for r in formula_check.run(Report.model_validate(v.to_report(run_dir)[0]))]

    # the cap is price x listed shares, and the differing year-end issued count is not called a contradiction
    cap_check, per_check = ("농심 시가총액 = 현재주가 × 주식수", "일치"), ("농심 2026 PER = 현재주가 ÷ EPS", "일치")
    assert recomputed([PRICE]) == [cap_check, per_check]
    assert recomputed([PRICE, preferred]) == [per_check]


def test_results_group_by_part_map_counter_ids_back_and_flag_opinion_objections(tmp_path):
    run_dir = run_folder(tmp_path)
    out = run_dir / v.OUT
    out.mkdir()
    report, rid_map = v.to_report(run_dir)
    files = {"report.json": report, "rid_map.json": rid_map,
             "evaluation.json": {"report_grade": "재검토 필요", "mock": True, "claim_verdicts": {"C-1": "수정"},
                                 "objection_verdicts": [{"objection_id": "O-1", "claim_id": "C-1", "verdict": "수정"},
                                                        {"objection_id": "O-2", "claim_id": None, "verdict": "확인 필요"}]},
             "prosecutor.json": {"objections": [
                 {"objection_id": "O-1", "claim_id": "C-1", "text": "매출 기준이 다르다. 연결과 별도를 섞었다.",
                  "counter_ids": ["R-1"]},
                 {"objection_id": "O-2", "claim_id": None, "text": "투자의견 근거가 없다.", "counter_ids": []}]},
             "judge.json": {"objection_rulings": []}}
    for name, body in files.items():
        (out / name).write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")

    result = v.summary_by_part(run_dir)

    parts = {p["파트"]: {c["claim_id"]: c for c in p["주장"]} for p in result["파트"]}
    assert result["투자의견 가정"].startswith(v.ASSUMED)
    assert parts["기업·재무"]["C-1"]["판정"] == "수정"
    assert parts["기업·재무"]["C-1"]["이의"] == [{"objection_id": "O-1", "판정": "수정", "이의": "매출 기준이 다르다.",
                                             "투자의견 겨냥": False, "반박 근거 rid": [RID]}]
    assert parts["센터장"]["C-2"]["판정"] == "유지"
    # an objection on no claim, whose judge ruling names no part, sits in the last row
    assert parts[v.WHOLE][""]["이의"][0]["투자의견 겨냥"] is True and result["파트"][-1]["파트"] == v.WHOLE
    assert parts["기업·재무"]["C-1"]["문장"] == "매출 3.5조" and [p["근거 id 빈칸 수"] for p in result["파트"]] == [0, 1, 0]


def test_saved_verifier_answers_are_kept_only_for_the_same_report_and_model(tmp_path, monkeypatch):
    import tribunal.runner
    run_dir = run_folder(tmp_path)
    monkeypatch.setattr(v, "settings", lambda: {"jurors": 3, "providers": {"gemini": {"model": "gemini-3.5-flash"}}})
    monkeypatch.setattr(tribunal.runner, "run", lambda *args, **kwargs: None)
    monkeypatch.setattr(v, "summary_by_part", lambda run_dir, model: None)
    steps = run_dir / v.OUT / "steps"

    v.verify(run_dir, mock=False)
    steps.mkdir()
    (steps / "prosecutor.json").write_text("{}", encoding="utf-8")
    (run_dir / v.OUT / "evaluation.json").write_text("{}", encoding="utf-8")
    v.verify(run_dir, mock=False)
    assert (steps / "prosecutor.json").exists() and not (run_dir / v.OUT / "evaluation.json").exists()
    v.verify(run_dir, mock=False, model="gemini-3.7-flash")
    assert not steps.exists()
    steps.mkdir()
    (steps / "prosecutor.json").write_text("{}", encoding="utf-8")
    # a mock run in between keeps both the answers and the record of which model wrote them
    v.verify(run_dir, mock=True)
    assert (steps / "prosecutor.json").exists()
    v.verify(run_dir, mock=False)
    assert not steps.exists()
    steps.mkdir()
    (steps / "prosecutor.json").write_text("{}", encoding="utf-8")

    claims = json.loads((run_dir / "claims.json").read_text(encoding="utf-8"))
    claims[0]["문장"] = "고친 문장"
    (run_dir / "claims.json").write_text(json.dumps(claims, ensure_ascii=False), encoding="utf-8")
    v.verify(run_dir, mock=False)
    assert not steps.exists()


def test_the_verifiers_answered_requests_leave_their_tokens_in_the_run_folder(tmp_path, monkeypatch):
    import tribunal.runner
    from google.genai import models
    run_dir = run_folder(tmp_path)
    answer = SimpleNamespace(text="{}", model_version="gemini-3.6-flash", usage_metadata=SimpleNamespace(
        prompt_token_count=100, cached_content_token_count=40, candidates_token_count=20, thoughts_token_count=30))
    monkeypatch.setattr(models.Models, "generate_content", lambda self, *, model, contents, config: answer)
    monkeypatch.setattr(tribunal.runner, "run", lambda *args, **kwargs: models.Models.generate_content(
        None, model="gemini-3.5-flash", contents="", config=None))
    monkeypatch.setattr(v, "summary_by_part", lambda run_dir, model: None)

    v.verify(run_dir, mock=False)
    used = [json.loads(x) for x in (run_dir / v.USAGE_LOG).read_text(encoding="utf-8").splitlines()]
    assert [(x["단계"], x["요청 모델"], x["답한 모델"], x["캐시된 입력 토큰"]) for x in used] == \
        [("검증기", "gemini-3.5-flash", "gemini-3.6-flash", 40)]
