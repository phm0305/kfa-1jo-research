"""Offline end-to-end test for pipeline.run with a fake bundle and fake Gemini answers.

Run from the repo root: py -B -m pytest research-center/test_pipeline.py -q
(conftest.py at the repo root puts engine/ and research-center/ on sys.path)
"""

import dataclasses
import json
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

import collect as c
import engine as e
import pipeline as p

PROMPTS = Path(__file__).resolve().parent.parent / "prompts"
URL = "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260311000001"
TEMPLATE = Path(__file__).resolve().parent / "web" / "template.html"
JSON_FIELDS = Path(__file__).resolve().parent / "json_fields.txt"


def page_data(html):
    return json.loads(re.search(r'<script type="application/json" id="report-data">(.*?)</script>', html, re.S)[1])


def fits(got, want):
    """got has the nested keys the page script reads in the template's example data; a list of records may be empty."""
    if isinstance(want, dict):
        return isinstance(got, dict) and set(got) == set(want) and all(fits(got[k], want[k]) for k in want)
    if isinstance(want, list) and want and isinstance(want[0], dict):
        keys = set(want[0]) - {"lower_is_better"}
        return isinstance(got, list) and all(set(g) - {"lower_is_better"} == keys for g in got)
    return True


def field_paths(node, prefix=""):
    """Every field path in node; a list contributes the paths that all of its elements have, so an empty list has none."""
    if isinstance(node, dict):
        out = []
        for k, v in node.items():
            path = f"{prefix}.{k}" if prefix else k
            out += [path] + field_paths(v, path)
        return out
    if isinstance(node, list) and node:
        each = [field_paths(item, f"{prefix}[]") for item in node]
        return [path for path in each[0] if all(path in other for other in each[1:])]
    return []


def fake_bundle(stock_code, year, n_years, api_key):
    rows = pd.DataFrame([{"항목": "매출액(연간)", "값": v, "기준일": f"{y}-12-31"}
                         for y, v in ((2024, 100 * p.EOK), (2025, 110 * p.EOK))])
    records = c.finalize(rows, level=1, source="DART API", source_url=URL, reliability="상", basis="연결",
                         unit="원", disclosed="20260311", stock_code="004370", stock_name="농심")
    sources, records = e.build_sources(e.with_ids(records))
    metrics = e.compute_metrics(records, e.METRIC_SPECS[:1], "004370", "2025-12-31")
    return p.Bundle("004370", "농심", 2025, records, metrics, sources)


# Nongshim's 2025 II-4 sales table in 백만원 (rows of 품목, 종류, 2025 value, 2024 value), cut to what the tests need.
NONGSHIM_SALES = [("라면", "수출", 228005, 246740), ("라면", "합계", 2990975, 2814049),
                  ("기타", "합계", 603647, 631046), ("매출에누리등", "소계", -567779, -499163),
                  ("매출총계", "수출", 338379, 344179), ("매출총계", "합계", 3514316, 3438731)]


def sales_bundle(sales):
    """fake_bundle's financials plus II-4 sales rows, tagged together as build_bundle does."""
    api = fake_bundle("004370", 2025, 2, "key").records.drop(columns=["rid", "source_id"])
    rows = pd.DataFrame([{"항목": f"품목 매출({name}, {kind})", "값": v, "기준일": f"{y}-12-31"}
                         for name, kind, *values in sales for y, v in zip((2025, 2024), values)])
    segments = c.finalize(rows, level=1, source=p.DOC_SOURCE_BUSINESS, source_url=URL, reliability="중", basis="연결",
                          unit="백만원", disclosed="20260311", stock_code="004370", stock_name="농심")
    sources, tagged = e.build_sources(e.with_ids(pd.concat([api, segments], ignore_index=True)))
    records, segments = tagged.iloc[:len(api)], tagged.iloc[len(api):].reset_index(drop=True)
    metrics = e.compute_metrics(records, e.METRIC_SPECS[:1], "004370", "2025-12-31")
    return p.Bundle("004370", "농심", 2025, records, metrics, sources, segments)


def fake_gemini(prompt, api_key, model, fallback_model, stubborn=False, company_numbers=False):
    """Industry first uses a page title as its key (code re-asks it once), then writes a wrong growth rate
    (the number check FIXes it and only industry is re-asked). stubborn: valuation never uses the right key."""
    if prompt.startswith(e.CLAIM_RULES):
        rates = re.findall(r"매출 성장률은 ([\d.]+)%", prompt.split("[글]")[1])
        answer = [{"claim_id": f"C-{i}", "문장": f"매출 성장률은 {r}%다 [S1] M1.", "근거": [["M1", r, "%"]]}
                  for i, r in enumerate(rates, 1)]
    elif "[리포트 초안]" in prompt:
        answer = []
    elif "[최종 리포트]" in prompt:
        answer = [{"대상": "2쪽 본문", "의견": "성장률 하나로 산업을 판단하기 어렵다"}]
    elif "[파트 글:" in prompt:
        answer = {"본문": "요약", "C-1": "주장 하나", "C-2": "주장 둘", "C-3": "주장 셋"}
    elif "2쪽 산업분석" in prompt and "[형식 오류]" not in prompt and "[고칠 점]" not in prompt:
        answer = {"2쪽 산업분석": "매출 성장률은 9.9%다 [S1] M1."}
    elif "2쪽 산업분석" in prompt:
        answer = {"업종": "라면", "추세": "개선", "한 줄 제목": "수출이 끈다",
                  "본문": f"매출 성장률은 {'10.0' if '[고칠 점]' in prompt else '9.9'}%다 [S1] M1."}
    elif stubborn and "4쪽 기업가치 평가" in prompt:
        answer = {"4쪽 기업가치 평가": "숫자 없는 글"}
    elif company_numbers and "3쪽 기업·재무분석" in prompt:
        answer = {"본문": "공장 가동률은 72.3%다 [S1]."}
    else:
        answer = {"본문": "숫자 없는 글"}
    return json.dumps(answer, ensure_ascii=False), model, []


def test_run_goes_through_fixes_only_the_flagged_part_and_reuses_everything_on_rerun(tmp_path, monkeypatch):
    monkeypatch.setattr(p, "build_bundle", fake_bundle)
    monkeypatch.setattr(e, "_call_gemini", fake_gemini)
    prompts = tmp_path / "prompts"
    shutil.copytree(PROMPTS, prompts)

    first = p.run("004370", 2025, [prompts], tmp_path / "run", "key", "dart", quota_dirs=[tmp_path / "quota"])

    # parts 3 + industry format retry + center + claims + qa, then industry + center + claims again, then cross-exam
    assert (first.calls, first.reused) == (11, 2)
    assert "industry_fmt_r0" in [s[0] for s in first.status]
    assert not [s for s in first.status if s[1] == "❌"]
    report = first.report.read_text(encoding="utf-8")
    assert "매출 성장률은 10.0%다" in report and "### C-3\n\n주장 셋" in report
    verification = first.verification.read_text(encoding="utf-8")
    assert "| C-1 매출 성장률은 10.0%다 [S1] M1. | industry | 10.0 % | M1 | PASS |" in verification
    assert "성장률 하나로 산업을 판단하기 어렵다" in verification

    page = page_data((tmp_path / "run" / "report.html").read_text(encoding="utf-8"))
    assert fits(page, page_data(TEMPLATE.read_text(encoding="utf-8")))
    assert page["industry"]["notes"] == [{"text": "매출 성장률은 10.0%다 [S1] M1.", "source": None}]
    assert (page["meta"]["industry"], page["industry"]["trend"], page["industry"]["headline"]) == ("라면", "up", "수출이 끈다")
    assert page["key_metrics"][0]["why"] == "매출 성장률은 10.0%다 [S1] M1."
    assert [(c["claim"], c["status"]) for c in page["verification"]["claims"]] == [("매출 성장률은 10.0%다 [S1] M1.", "pass")]

    industry_question = json.loads((tmp_path / "run" / "industry_r0_기록.json").read_text(encoding="utf-8"))["질문"]
    assert "개선, 악화, 횡보 중 한 단어만" in industry_question

    second =p.run("004370", 2025, [prompts], tmp_path / "run", "key", "dart", quota_dirs=[tmp_path / "quota"])
    assert (second.calls, second.reused) == (0, 13)


def test_the_report_json_still_has_every_field_members_fragments_may_read(tmp_path, monkeypatch):
    monkeypatch.setattr(p, "build_bundle", lambda *args: sales_bundle(NONGSHIM_SALES))
    monkeypatch.setattr(e, "_call_gemini", fake_gemini)
    p.run("004370", 2025, [PROMPTS], tmp_path / "run", "key", "dart", quota_dirs=[tmp_path / "quota"])

    have = set(field_paths(page_data((tmp_path / "run" / "report.html").read_text(encoding="utf-8"))))
    promised = [line for line in JSON_FIELDS.read_text(encoding="utf-8").splitlines() if line]
    missing = [path for path in promised if path not in have]
    assert not missing, (
        "리포트 JSON에서 아래 칸이 빠졌어요. 엔진은 칸을 지우거나 이름을 바꾸지 않기로 약속했어요"
        "(docs/section-guide.md 4번). 조원의 section.html이 이 칸을 읽고 있으면 그 패널이 기본 화면으로 돌아가요.\n"
        + "".join(f"  - {path}\n" for path in missing)
        + "칸 이름의 []는 목록의 모든 원소에 있어야 하는 칸이라는 뜻이에요.\n"
        "일부러 지운 칸이면 research-center/json_fields.txt에서 그 줄을 지우는 커밋을 따로 만들어 기록을 남겨요.")


def test_a_part_that_keeps_the_wrong_key_is_marked_for_review_without_the_quality_check(tmp_path, monkeypatch):
    monkeypatch.setattr(p, "build_bundle", fake_bundle)
    monkeypatch.setattr(e, "_call_gemini", lambda *args: fake_gemini(*args, stubborn=True))
    prompts = tmp_path / "prompts"
    shutil.copytree(PROMPTS, prompts)

    result = p.run("004370", 2025, [prompts], tmp_path / "run", "key", "dart", quota_dirs=[tmp_path / "quota"])

    assert [s[0] for s in result.status].count("valuation_fmt_r0") == 1
    assert "## 4쪽 기업가치 평가\n\n### 본문\n\n(확인 필요" in result.report.read_text(encoding="utf-8")
    assert "- [ ] 형식 확인 필요 (valuation)" in result.verification.read_text(encoding="utf-8")


def test_a_text_with_numbers_but_no_claims_is_extracted_alone_once_then_marked(tmp_path, monkeypatch):
    monkeypatch.setattr(p, "build_bundle", fake_bundle)
    monkeypatch.setattr(e, "_call_gemini", lambda *args: fake_gemini(*args, company_numbers=True))
    prompts = tmp_path / "prompts"
    shutil.copytree(PROMPTS, prompts)

    result = p.run("004370", 2025, [prompts], tmp_path / "run", "key", "dart", quota_dirs=[tmp_path / "quota"])

    # the fake extractor never finds the company sentence; round 1 asks the same question again, so it is reused
    assert [s[0] for s in result.status].count("claims_company_r0") == 1
    assert (result.calls, result.reused) == (12, 3)
    assert "- [ ] 숫자 뽑기 확인 필요 (company): 숫자 1개가" in result.verification.read_text(encoding="utf-8")


def test_a_typo_in_a_prompt_blank_stops_with_the_file_name(tmp_path):
    prompts = tmp_path / "prompts"
    shutil.copytree(PROMPTS, prompts)
    path = prompts / "company.md"
    path.write_text(path.read_text(encoding="utf-8") + "{종목이름}의 매출을 분석해 줘\n", encoding="utf-8")

    result = p.run("004370", 2025, [prompts], tmp_path / "run", "key", "dart", quota_dirs=[tmp_path / "quota"])

    assert result.status[-1][1] == "❌" and "company.md" in result.status[-1][2] and "종목이름" in result.status[-1][2]


def test_a_run_that_cannot_finish_on_todays_main_model_quota_never_starts(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(e, "_call_gemini", lambda *args: calls.append(args))
    quota = tmp_path / "quota"
    quota.mkdir()
    for n in range(p.DAILY_LIMIT - p.min_calls(1) + 1):
        (quota / f"x{n}_기록.json").write_text(json.dumps({"질문": f"q{n}", "모델": p.GEMINI_MODEL, "호출 시각": c.now_kst()}), encoding="utf-8")

    result = p.run("004370", 2025, [PROMPTS], tmp_path / "run", "key", "dart", quota_dirs=[quota])

    assert calls == [] and result.status[-1][0] == "호출 예산" and result.status[-1][1] == "❌"


def test_a_recorded_daily_limit_error_counts_as_no_calls_left_whatever_the_count(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(e, "_call_gemini", lambda *args: calls.append(args))
    quota = tmp_path / "quota"
    quota.mkdir()
    (quota / "x_기록.json").write_text(json.dumps({
        "모델": p.GEMINI_FALLBACK_MODEL, "호출 시각": c.now_kst(),
        "오류": [f"{p.GEMINI_MODEL} 429: GenerateRequestsPerDayPerProjectPerModel-FreeTier"]}), encoding="utf-8")

    result = p.run("004370", 2025, [PROMPTS], tmp_path / "run", "key", "dart", quota_dirs=[quota])

    assert calls == [] and result.status[-1][0] == "호출 예산"


def failing_client(monkeypatch, outcomes):
    """The real client raises or answers the next of outcomes on each request; the engine's waits take no time."""
    from google.genai import errors, models
    outcomes = iter(outcomes)

    def send(self, *, model, contents, config):
        outcome = next(outcomes)
        if isinstance(outcome, str):
            return SimpleNamespace(text=outcome, model_version=f"{model}-served", usage_metadata=SimpleNamespace(
                prompt_token_count=100, cached_content_token_count=None, candidates_token_count=20, thoughts_token_count=30))
        raise errors.APIError(outcome[0], {"error": {"code": outcome[0], "message": outcome[1], "status": "X"}})

    monkeypatch.setattr(models.Models, "generate_content", send)
    monkeypatch.setattr(e.time, "sleep", lambda seconds: None)


LONG_AGO = datetime(2000, 1, 1, tzinfo=c.KST)


def test_failed_requests_are_logged_as_they_happen_and_counted_once(tmp_path, monkeypatch):
    caller = p._Caller(tmp_path / "run", "key")
    failing_client(monkeypatch, [(503, "busy " * 100)] * 5 + [(503, "busy"), "{}"])
    with pytest.raises(c.CollectError):
        caller.ask("industry", 0, "never answered")
    caller.ask("company", 0, "answered on the second try")

    log = [json.loads(x) for x in (tmp_path / "run" / p.FAILURE_LOG).read_text(encoding="utf-8").splitlines()]
    assert [(x["단계"], x["상태 코드"], x["모델"]) for x in log] == \
        [("industry_r0", 503, p.GEMINI_MODEL)] * 4 + [("industry_r0", 503, p.GEMINI_FALLBACK_MODEL),
                                                      ("company_r0", 503, p.GEMINI_MODEL)]
    assert len(log[0]["원문"]) == 200 and log[0]["원문"].startswith("503 ")
    used = [json.loads(x) for x in (tmp_path / "run" / p.USAGE_LOG).read_text(encoding="utf-8").splitlines()]
    assert [(x["단계"], x["요청 모델"], x["답한 모델"], x["입력 토큰"], x["출력 토큰"], x["생각 토큰"]) for x in used] == \
        [("company_r0", p.GEMINI_MODEL, f"{p.GEMINI_MODEL}-served", 100, 20, 30)]
    # company's failure is in its record too, and a later folder holds a copy of that record
    shutil.copytree(tmp_path / "run", tmp_path / "later", ignore=shutil.ignore_patterns(p.FAILURE_LOG))
    assert p.calls_since([tmp_path], LONG_AGO) == ({p.GEMINI_MODEL: 1}, {p.GEMINI_MODEL: 5, p.GEMINI_FALLBACK_MODEL: 1}, False)


def test_a_logged_daily_limit_named_after_the_kept_text_still_means_no_calls_left(tmp_path, monkeypatch):
    failing_client(monkeypatch, [(429, "x" * 1100 + "GenerateRequestsPerDayPerProjectPerModel-FreeTier")] * 5)
    with pytest.raises(c.CollectError):
        p._Caller(tmp_path, "key").ask("industry", 0, "q")
    assert p.calls_since([tmp_path], LONG_AGO)[2]


def test_failed_requests_alone_can_stop_a_run_before_it_starts(tmp_path, monkeypatch, capsys):
    line = {"호출 시각": c.now_kst(), "모델": p.GEMINI_MODEL, "상태 코드": 503, "하루 한도": False, "질문 지문": "a"}
    (tmp_path / p.FAILURE_LOG).write_text((json.dumps(line) + "\n") * (p.DAILY_LIMIT - p.min_calls(1)), encoding="utf-8")
    p._check_budget([tmp_path], 1)
    assert "실패한 요청(503, 429)" in capsys.readouterr().out
    with (tmp_path / p.FAILURE_LOG).open("a", encoding="utf-8") as log:
        log.write(json.dumps(line) + "\n")
    with pytest.raises(c.CollectError, match="남은 횟수\\(6번\\).*최소 호출 수\\(7번\\)"):
        p._check_budget([tmp_path], 1)
    monkeypatch.setenv("GEMINI_DAILY_LIMIT", "1000")
    p._check_budget([tmp_path], 1)
    assert "하루 한도 1000번" in capsys.readouterr().out


def test_hitting_the_daily_limit_mid_run_stops_after_that_stage_and_still_writes_the_record(tmp_path, monkeypatch):
    def limited(prompt, api_key, model, fallback_model):
        answer, used, errors = fake_gemini(prompt, api_key, model, fallback_model)
        if "[파트 글:" in prompt:
            return answer, fallback_model, [f"{model} 429: quotaId GenerateRequestsPerDayPerProjectPerModel-FreeTier"]
        return answer, used, errors

    monkeypatch.setattr(p, "build_bundle", fake_bundle)
    monkeypatch.setattr(e, "_call_gemini", limited)

    result = p.run("004370", 2025, [PROMPTS], tmp_path / "run", "key", "dart", quota_dirs=[tmp_path / "quota"])

    assert result.status[-1][1] == "❌" and "하루 한도" in result.status[-1][2] and "center_r0.json" in result.status[-1][2]
    assert not (tmp_path / "run" / "claims_r0.json").exists()
    assert "하루 한도" in result.verification.read_text(encoding="utf-8")


def with_subheadings(prompts, name, subs):
    path = prompts / f"{name}.md"
    path.write_text(path.read_text(encoding="utf-8").replace("\n---\n", f"\n소제목:\n{subs}\n---\n", 1), encoding="utf-8")


def keys_writer(center_keys):
    """Answers each writer with the keys its question asks for; center writes center_keys instead."""
    def answer(prompt, api_key, model, fallback_model):
        if prompt.startswith(e.CLAIM_RULES) or "[리포트 초안]" in prompt or "[최종 리포트]" in prompt:
            return "[]", model, []
        if "[파트 글:" in prompt:
            return json.dumps({k: f"{k} 글" for k in center_keys}, ensure_ascii=False), model, []
        keys = re.findall(r'"([^"]+)"', prompt.split("JSON 키(소제목)는 이것만 글자 그대로: ")[1].split("\n")[0])
        return json.dumps({k: f"{k} 글" for k in keys}, ensure_ascii=False), model, []
    return answer


def test_front_matter_subheadings_set_the_keys_the_report_order_and_a_partly_filled_page_5(tmp_path, monkeypatch):
    monkeypatch.setattr(p, "build_bundle", fake_bundle)
    monkeypatch.setattr(e, "_call_gemini", keys_writer(["본문", "C-1", "C-2"]))
    prompts = tmp_path / "prompts"
    shutil.copytree(PROMPTS, prompts)
    with_subheadings(prompts, "industry", "  2쪽: [업황, 전망]")
    with_subheadings(prompts, "center", "  5쪽: [C-1, C-2, C-3, C-4]")

    result = p.run("004370", 2025, [prompts], tmp_path / "run", "key", "dart", quota_dirs=[tmp_path / "quota"])

    assert not [s for s in result.status if s[1] == "❌" or "_fmt_" in s[0]]
    report = result.report.read_text(encoding="utf-8")
    assert "## 2쪽 산업분석\n\n### 업황\n\n업황 글\n\n### 전망\n\n전망 글\n" in report
    assert "### C-2\n\nC-2 글" in report and "### C-3" not in report and "목차에 없는 소제목" not in report
    page = page_data((tmp_path / "run" / "report.html").read_text(encoding="utf-8"))
    assert [x["text"] for x in page["conclusion"]["points"]] == ["C-1 글", "C-2 글"]
    assert list(page["pages"]["2"].items()) == [("업황", "업황 글"), ("전망", "전망 글")]
    assert list(page["pages"]["5"].items()) == [("C-1", "C-1 글"), ("C-2", "C-2 글"), ("C-3", ""), ("C-4", "")]


def test_a_gap_in_page_5_is_asked_again_and_left_for_a_person_with_the_keys_to_use(tmp_path, monkeypatch):
    monkeypatch.setattr(p, "build_bundle", fake_bundle)
    monkeypatch.setattr(e, "_call_gemini", keys_writer(["본문", "C-1", "C-3"]))
    prompts = tmp_path / "prompts"
    shutil.copytree(PROMPTS, prompts)
    with_subheadings(prompts, "center", "  5쪽: [C-1, C-2, C-3, C-4]")

    result = p.run("004370", 2025, [prompts], tmp_path / "run", "key", "dart", quota_dirs=[tmp_path / "quota"])

    assert "center_fmt_r0" in [s[0] for s in result.status]
    verification = result.verification.read_text(encoding="utf-8")
    assert '- [ ] 형식 확인 필요 (center): 다시 불러도 JSON 키가 목차 소제목과 다름. 써야 할 키: "본문", "C-1", "C-2", "C-3", "C-4"' in verification


def test_subheadings_for_a_page_the_prompt_does_not_write_stop_with_the_file_name(tmp_path):
    prompts = tmp_path / "prompts"
    shutil.copytree(PROMPTS, prompts)
    with_subheadings(prompts, "company", "  2쪽: [업황]")

    result = p.run("004370", 2025, [prompts], tmp_path / "run", "key", "dart", quota_dirs=[tmp_path / "quota"])

    assert result.status[-1][1] == "❌" and "company.md" in result.status[-1][2] and "3쪽" in result.status[-1][2]


def test_a_metric_why_is_only_a_sentence_citing_that_metric_alone():
    import web_report as w
    assert w._why("M1", ["둘 다 늘었다 [S1] M1, M2. 성장했다 [S1] M1."]) == "성장했다 [S1] M1."
    assert w._why("M1", ["둘 다 늘었다 [S1, E2] M1."]) == ""


def test_page_paragraphs_split_only_on_blank_lines_and_keep_the_point_with_its_list():
    import web_report as w
    assert w._paragraphs("요점 [S1]\n- 근거 하나 [S1]\n- 근거 둘 [S2]\n\n다음 문단") == [
        "요점 [S1]\n- 근거 하나 [S1]\n- 근거 둘 [S2]", "다음 문단"]


def test_each_prompt_comes_from_the_first_folder_that_has_it_and_the_first_status_line_says_which(tmp_path, monkeypatch):
    monkeypatch.setattr(p, "build_bundle", fake_bundle)
    monkeypatch.setattr(e, "_call_gemini", fake_gemini)
    mine, borrowed = tmp_path / "members/industry/prompts", tmp_path / "members/company/prompts"
    for folder, name in ((mine, "industry"), (borrowed, "company")):
        folder.mkdir(parents=True)
        shutil.copy(PROMPTS / f"{name}.md", folder)

    result = p.run("004370", 2025, [borrowed, mine, PROMPTS], tmp_path / "run", "key", "dart", quota_dirs=[tmp_path / "quota"])

    shown = {step.removeprefix("지시서 "): memo for step, mark, memo in result.status if step.startswith("지시서 ")}
    assert shown["industry"] == (mine / "industry.md").as_posix()
    assert shown["company"] == (borrowed / "company.md").as_posix()
    assert shown["center"] == (PROMPTS / "center.md").as_posix()


def test_a_fragment_is_taken_only_from_the_runners_and_borrowed_folders_and_the_status_says_which(tmp_path, monkeypatch):
    monkeypatch.setattr(p, "build_bundle", fake_bundle)
    monkeypatch.setattr(e, "_call_gemini", fake_gemini)
    members = tmp_path / "members"
    for name in ("industry", "company", "valuation"):
        (members / name / "prompts").mkdir(parents=True)
        (members / name / "section.html").write_text(f'<div data-panel="{name}"></script></div>', encoding="utf-8")
    dirs = [members / "company/prompts", members / "industry/prompts", PROMPTS]

    result = p.run("004370", 2025, dirs, tmp_path / "run", "key", "dart", quota_dirs=[tmp_path / "quota"])

    assert next(s for s in result.status if s[0] == "화면 조각") == ("화면 조각", "ℹ", f"industry: {(members / 'industry/section.html').as_posix()}, "
                                f"company: {(members / 'company/section.html').as_posix()}, valuation: 기본, center: 기본")
    html = (tmp_path / "run" / "report.html").read_text(encoding="utf-8")
    shown = json.loads(re.search(r'<script type="application/json" id="report-fragments">(.*?)</script>', html, re.S)[1])
    assert set(shown) == {"industry", "company"} and shown["company"]["html"] == '<div data-panel="company"></script></div>'


def test_every_way_the_parts_group_citations_becomes_one_bracket_without_a_cell_separator():
    node = shutil.which("node")
    if not node:
        pytest.skip("node가 없어서 화면 스크립트는 확인하지 않아요")
    script = TEMPLATE.read_text(encoding="utf-8")
    script = script[script.index("  const CITE_SOURCE ="):script.index("  const footnotes = [];")]
    share, price = "005930|시장점유율(DRAM)|연결|2025-12-31", "005930|종가|해당 없음|2026-12-23"
    data = {"cite_sources": [{"cite": share, "source": "S4"}, {"cite": price, "source": "S7"}],
            "sources": [{"name": "DART 사업보고서 원문: II. 사업의 내용"}, {"name": "주식시세정보 API (공공데이터포털)"}]}
    doc, api = f"{share}|DART 사업보고서 원문: II. 사업의 내용", f"{price}|주식시세정보 API (공공데이터포털)"
    cases = {f"a [{doc} ; {doc}] | b": "a [S4] | b", f"34.0%({doc} [S4])로": "34.0%[S4]로", f"x [S7, {api}]에서": "x [S7]에서",
             "37.91%(M20 [S4])에": "37.91%[M20, S4]에", "([S4, E2; S4, E3])": "[S4, E2, E3]", f"[S3, rid: {share}]": "[S3, S4]",
             "(비중 56.3% [S4, E2])": "(비중 56.3% [S4, E2])", f"[{share}] | 19.2%": "[S4] | 19.2%", "[본문] 회사(DS 부문)": "[본문] 회사(DS 부문)"}
    code = f"const data = {json.dumps(data)};{script}console.log(JSON.stringify({json.dumps(list(cases))}.map(tidyCites)))"
    got = subprocess.run([node, "-"], input=code.encode("utf-8"), capture_output=True, check=True).stdout.decode("utf-8")
    assert json.loads(got) == list(cases.values())


def test_a_redraw_writes_a_preview_with_the_reports_json_and_the_fragments_and_leaves_the_report(tmp_path, monkeypatch):
    import web_report as w
    monkeypatch.setattr(e, "_call_gemini", lambda *args: (_ for _ in ()).throw(AssertionError("Gemini called")))
    data = page_data(TEMPLATE.read_text(encoding="utf-8"))
    path = w.write_html(data, tmp_path / "report.html")
    path.write_text(w._fill_block(path.read_text(encoding="utf-8"), "verifier-data", {"오류": "x"}), encoding="utf-8")
    before = path.read_bytes()
    fragment = tmp_path / "section.html"
    fragment.write_text('<div data-panel="industry"></div>', encoding="utf-8")

    preview = w.redraw(path, {"industry": fragment})

    html = preview.read_text(encoding="utf-8")
    assert preview == tmp_path / "preview.html" and path.read_bytes() == before
    assert json.loads(w.VERIFIER_BLOCK.search(html)[1]) == {"오류": "x"}
    assert page_data(html) == data and '\\"industry\\"' in html.split('id="report-fragments">')[1]


def test_a_new_run_folder_reuses_the_last_runs_first_round_so_only_the_edited_part_is_asked_again(tmp_path, monkeypatch):
    monkeypatch.setattr(p, "build_bundle", fake_bundle)
    monkeypatch.setattr(e, "_call_gemini", fake_gemini)
    prompts, runs = tmp_path / "prompts", tmp_path / "runs"
    shutil.copytree(PROMPTS, prompts)
    first_dir = p.new_run_dir(runs, "004370", 2025, datetime(2026, 11, 20, 10, 0))
    p.run("004370", 2025, [prompts], first_dir, "key", "dart", quota_dirs=[runs])
    counted = p.calls_since([runs], datetime(2000, 1, 1, tzinfo=c.KST))
    industry = prompts / "industry.md"
    industry.write_text(industry.read_text(encoding="utf-8") + "\n한 문장 더.\n", encoding="utf-8")

    second_dir = p.new_run_dir(runs, "004370", 2025, datetime(2026, 11, 20, 11, 0))

    assert not list(second_dir.glob("*_r1*")) and list(second_dir.glob("company_r0*"))
    assert p.calls_since([runs], datetime(2000, 1, 1, tzinfo=c.KST)) == counted
    second = p.run("004370", 2025, [prompts], second_dir, "key", "dart", quota_dirs=[runs])
    marks = {s[0]: s[1] for s in second.status}
    assert (marks["industry_r0"], marks["company_r0"], marks["valuation_r0"]) == ("✅", "♻", "♻")


def test_the_chart_follows_the_largest_real_product_and_says_why_when_there_is_none():
    import web_report as w
    bundle = sales_bundle(NONGSHIM_SALES)
    industry = w.report_data(bundle, {}, None)["industry"]
    assert industry["series_label"] == "라면 매출 (II. 사업의 내용 품목 표 합계, 억원) [S2]"
    assert industry["series"] == [{"period": "2024", "value": 28140.5}, {"period": "2025", "value": 29909.8}]
    assert "주력 품목: 라면 (II-4 매출실적 표 합계 줄 중 2025년 매출이 가장 큰 품목" in p.bundle_text(bundle)
    text_cell = sales_bundle(NONGSHIM_SALES)
    text_cell.segments.loc[0, ["값", "상태"]] = ["기타는 별도로 표시하지 않았습니다.", c.REVIEW]
    assert "기타는 별도로 표시하지 않았습니다." in p.bundle_text(text_cell)

    leftovers = sales_bundle([r for r in NONGSHIM_SALES if r[0] != "라면"])
    assert w.report_data(leftovers, {}, None)["industry"]["series_label"] == w.NEED
    assert p.main_product(leftovers) == ("", "II-4 매출실적 표에 2025년 합계 값이 있는 품목이 없음 (합계·총계·소계·에누리·기타 줄은 뺌)")
    assert p.main_product(fake_bundle("004370", 2025, 2, "key"))[1] == "II-4 매출실적 표의 품목 줄이 묶음에 없음"

    flagged = sales_bundle(NONGSHIM_SALES)
    flagged.segments["상태"], flagged.segments["비고"] = c.REVIEW, "⚠ 자동 점검: 2025 II-4 매출 총계 줄을 못 찾음"
    name, why = p.main_product(flagged)
    assert name == "" and why.startswith("II-4 매출실적 표가 자동 점검을 통과하지 못해") and "총계 줄을 못 찾음" in why


def test_export_share_is_a_checkable_metric_from_the_total_row_and_blank_with_a_reason_without_exports():
    bundle = sales_bundle(NONGSHIM_SALES)
    metrics = p.export_share_metrics(bundle.segments, "004370", [2024, 2025], 2)
    assert metrics["metric_id"].tolist() == ["M2", "M3"]
    assert [round(v, 2) for v in metrics["값"]] == [10.01, 9.63]
    assert metrics["입력 rid"].iloc[1] == ["004370|품목 매출(매출총계, 수출)|연결|2025-12-31|" + p.DOC_SOURCE_BUSINESS,
                                         "004370|품목 매출(매출총계, 합계)|연결|2025-12-31|" + p.DOC_SOURCE_BUSINESS]
    claim = {"claim_id": "C-1", "문장": "수출 비중은 9.63%다 [S2] M3.", "근거": [("M3", "9.63", "%")]}
    assert e.check_claims([claim], metrics, p.all_rows(bundle))["판정"].tolist() == [e.PASS]

    domestic = sales_bundle([r for r in NONGSHIM_SALES if r[1] != "수출"])
    blank = p.export_share_metrics(domestic.segments, "004370", [2025], 2).iloc[0]
    assert blank["값"] is None and blank["상태"] == c.REVIEW
    assert blank["이유"] == "II-4 매출실적 표 총계 줄에 수출 칸이 없음 (내수·수출 구분이 없는 표)"


def test_the_company_block_names_the_industry_or_says_the_table_does_not_have_it():
    import dataclasses
    import web_report as w
    plain = fake_bundle("004370", 2025, 2, "key")
    sources = pd.concat([plain.sources, pd.DataFrame([{"source_id": "S2", "출처": p.COMPANY_SOURCE},
                                                      {"source_id": "S3", "출처": p.KSIC_SOURCE}])], ignore_index=True)
    named = dataclasses.replace(plain, sources=sources, industry_code="108", industry_name="기타 식품 제조업")
    assert ("항목,값,source_id,업종명,업종명 source_id,비고\n업종코드(KSIC),108,S2,기타 식품 제조업,S3,\n"
            "(업종명은 한국표준산업분류 11차에서 코드 자릿수에 맞는 단계로 찾은 이름)") in p.bundle_text(named)
    assert w.report_data(named, {}, None)["meta"]["ksic"] == {"code": "108", "name": "기타 식품 제조업", "source": "S3"}

    missing = dataclasses.replace(named, industry_code="26110", industry_name="", industry_name_problem="분류표에 없음")
    assert "업종코드(KSIC),26110,S2,,S3,분류표에 없음\n(업종명 없음: 분류표에 없음)" in p.bundle_text(missing)


def test_a_claim_belongs_to_the_text_that_has_its_sentence_even_with_one_word_rewritten():
    texts = {"industry": "업종 개요입니다.\n국내 면류 및 스낵 산업은 내수소비형 성숙 산업으로 인구 감소에 따른 양적 성장이 둔화되고 있습니다.",
             "company": "농심의 2025년 매출액은 3조 5,143억원입니다."}

    assert p._owner("농심의 2025년 매출액은 3조 5,143억원입니다.", texts) == "company"
    assert p._owner("국내 라면 및 스낵 산업은 내수소비형 성숙 산업으로 인구 감소에 따른 양적 성장이 둔화되고 있습니다.", texts) == "industry"
    assert p._owner("영업이익률은 5.2%로 개선되었습니다.", texts) == "알 수 없음"


def test_a_rewritten_claim_close_to_sentences_of_two_parts_gets_no_part():
    texts = {"industry": "국내 라면 시장은 성숙기에 접어들어 성장률이 연 2% 안팎으로 둔화되었습니다.",
             "center": "국내 라면 시장은 성숙기에 접어들어 성장률이 연 3% 안팎으로 둔화되었습니다."}

    assert p._owner("국내 라면 시장은 성숙기에 접어들어 성장률이 연 2~3% 안팎으로 둔화되었습니다.", texts) == "알 수 없음"


def test_a_number_cited_with_an_excerpt_gets_the_filing_table_row_and_the_nearest_earlier_year_breaks_ties():
    rows = pd.DataFrame([
        {"rid": f"r{y}", "항목": "시장점유율(라면, 농심)", "값": v, "단위": "%", "기준일": f"{y}-12-31", "source_id": "S4"}
        for y, v in ((2023, 56.0), (2024, 56.3), (2025, 56.3))])
    claims = [{"claim_id": "C-1", "문장": "점유율은 2023년 56.0% [S4, E4], 2024년 56.3% [S4, E4], 2025년 56.3% [S4, E4]였다.",
               "근거": [("", "56.0", "%"), ("", "56.3", "%"), ("", "56.3", "%")]},
              {"claim_id": "C-2", "문장": "점유율은 56.3% [S4, E4]로 높다.", "근거": [("", "56.3", "%")]}]

    linked, why = p.link_cited_numbers(claims, rows)

    assert [e[0] for e in linked[0]["근거"]] == ["r2023", "r2024", "r2025"]
    assert linked[1]["근거"][0][0] == "" and "연도가 없음" in why[("C-2", 0)]


def test_overseas_share_adds_every_region_but_home_and_adjustments_and_is_blank_without_the_region_table():
    seg = pd.DataFrame([{"rid": f"r{n}", "항목": f"지역 외부매출({n})", "값": v, "기준일": "2025-12-31", "상태": "형식 통과",
                         "source_id": "S5"} for n, v in (("한국", 70), ("미국", 20), ("중국", 10), ("조정ㆍ제거", 0), ("지역합계", 100))])

    got = p.overseas_share_metrics(seg, [2024, 2025], 15)

    assert list(got["metric_id"]) == ["M15", "M16"]
    assert got.iloc[1]["값"] == 30 and got.iloc[1]["입력 rid"] == ["r미국", "r중국", "r지역합계"]
    assert pd.isna(got.iloc[0]["값"]) and got.iloc[0]["이유"] == "연결 영업부문 지역 표가 묶음에 없음"


def test_export_share_adds_the_export_regions_of_the_standalone_table_and_names_its_basis():
    rows = [("지역별 매출(내수, 국내)", 10), ("지역별 매출(수출, 미주)", 60), ("지역별 매출(수출, 중국)", 30), ("지역별 매출(계)", 100)]
    seg = pd.DataFrame([{"rid": f"r{n}", "항목": name, "값": v, "기준일": "2025-12-31", "상태": "형식 통과", "기준": "별도",
                         "source_id": "S4"} for n, (name, v) in enumerate(rows)])
    good = p.export_share_metrics(seg, "005930", [2025], 12).iloc[0]
    assert (good["값"], good["입력 rid"]) == (90, ["r1", "r2", "r3"]) and "별도 기준" in good["계산식"]
    bad = p.export_share_metrics(seg.assign(상태=c.REVIEW), "005930", [2025], 12).iloc[0]
    assert pd.isna(bad["값"]) and bad["이유"]


def test_every_excerpt_gets_the_number_of_its_own_source_and_old_numbers_stay():
    sources = pd.DataFrame([{"source_id": "S1", "출처": "a", "출처 URL": "u"}, {"source_id": "S2", "출처": p.DOC_SOURCE_BUSINESS, "출처 URL": "u"}])
    found = [{"제목": t, "글": "", "출처": s, "출처 URL": "u", "잘린 글자 수": 0} for t, s in (("II-1", p.DOC_SOURCE_BUSINESS), ("note", "주석"), ("note2", "주석"))]
    out, tagged = p.tag_excerpts(sources, found, 2025)
    assert out["source_id"].tolist() == ["S1", "S2", "S3"] and out["출처"].iloc[2] == "주석"
    assert [(e["id"], e["source_id"]) for e in tagged] == [("E1", "S2"), ("E2", "S3"), ("E3", "S3")]


def test_a_blank_cell_carries_its_reason_and_never_a_value():
    import web_report as w
    domestic = sales_bundle([r for r in NONGSHIM_SALES if r[1] != "수출"])
    blank = p.export_share_metrics(domestic.segments, "004370", [2025], 2)
    data = w.report_data(dataclasses.replace(domestic, metrics=blank), {}, None)
    reasons = {b["id"] or b["cell"]: b["reason"] for b in data["blank_reasons"]}
    assert data["key_metrics"][0]["value"] is None and "수출 칸이 없음" in reasons["M2"]
    assert all(reasons[cell] for cell in ("현재가", "투자의견", "목표가", "상승 여력"))


def test_main_product_share_is_its_total_over_the_total_row_and_waits_for_a_main_product():
    bundle = sales_bundle(NONGSHIM_SALES)
    metrics = p.main_share_metrics(bundle.segments, "004370", 2025, [2024, 2025], 18)
    assert metrics["metric_id"].tolist() == ["M18", "M19"]
    assert metrics["입력 rid"].iloc[1][0] == "004370|품목 매출(라면, 합계)|연결|2025-12-31|" + p.DOC_SOURCE_BUSINESS

    none = p.main_share_metrics(pd.DataFrame(), "004370", 2025, [2025], 18).iloc[0]
    assert none["상태"] == c.REVIEW and none["이유"].startswith("주력 품목 확인 필요")


def test_an_industry_code_is_not_a_number_to_check_but_the_same_digits_elsewhere_are():
    claims = [{"claim_id": "C-2", "문장": "업종코드는 108 [S6]이며 기타 식품 제조업이다.", "근거": [("", "108", "")]},
              {"claim_id": "C-3", "문장": "KSIC 코드 108 기업으로, 공장 108곳을 둔다.", "근거": [("", "108", ""), ("", "108", "곳")]}]

    kept = p.drop_code_numbers(claims)

    assert [c["claim_id"] for c in kept] == ["C-3"] and kept[0]["근거"] == [("", "108", "곳")]
