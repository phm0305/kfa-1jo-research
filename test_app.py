"""Offline tests for app.py: input checks, progress lines to screen steps, the quota message, and file serving bounds.

Run from the repo root: py -B -m pytest test_app.py -q
"""

import sys
import app


def new_job():
    return {"steps": {s: "대기" for s, _ in app.STAGES}, "now": "", "errors": [], "log": []}


def test_only_a_six_digit_code_and_a_four_digit_year_reach_the_engine():
    assert app.check_input("004370", "2025") == ""
    assert "6자리" in app.check_input("004370; del", "2025")
    assert "연도" in app.check_input("004370", "25") and "연도" in app.check_input("004370", "2999")


def test_pipeline_stage_lines_drive_the_screen_steps_including_later_rounds():
    job = new_job()
    for line in ("▶ 단계 시작: 데이터 묶음", "■ 단계 끝: 데이터 묶음 (새로 부름 0번, 다시 씀 0번)",
                 "▶ 단계 시작: 파트 (바퀴 0)", "■ 단계 끝: 파트 (바퀴 0) (새로 부름 0번, 다시 씀 3번)",
                 "▶ 단계 시작: 품질 점검 (바퀴 0)", "▶ 단계 시작: 파트 (바퀴 1)"):
        app.read_line(line, job)

    assert job["steps"]["수집"] == "끝" and job["steps"]["숫자 대조"] == "진행 중"
    assert job["steps"]["파트별 작성"] == "진행 중" and job["now"] == "파트 (바퀴 1)"


def test_a_daily_limit_failure_shows_the_quota_message_and_others_show_their_reason():
    job = new_job()
    app.read_line("▶ 단계 시작: 데이터 묶음", job)
    app.read_line("❌ 호출 예산 기본 모델 남은 횟수(0번)가 이번 실행의 최소 호출 수(7번)보다 적어서 시작하지 않았어요", job)
    app.read_line("검증을 끝내지 못했어요: RuntimeError: API 호출 실패(gemini): 무료 등급의 하루 사용 한도(하루 20번)를 다 썼습니다", job)
    app.read_line("❌ 데이터 묶음 DART 013: 조회된 데이터가 없어요", job)

    assert job["errors"] == [app.QUOTA, app.QUOTA, "데이터 묶음 DART 013: 조회된 데이터가 없어요"]
    assert job["steps"]["수집"] == "실패" and job["steps"]["센터장"] == "대기"


def test_only_files_inside_runs_are_served(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "RUNS", tmp_path / "runs")
    (tmp_path / "runs" / "004370_2025_1219_2207").mkdir(parents=True)
    (tmp_path / "runs" / "004370_2025_1219_2207" / "report.html").write_text("x", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("key", encoding="utf-8")

    assert app.inside_runs("004370_2025_1219_2207/report.html")
    assert app.inside_runs("../secret.txt") is None and app.inside_runs("004370_2025_1219_2207/none.html") is None


def test_each_part_reads_its_members_prompt_and_section_before_the_shared_default():
    sys.path[:0] = [str(app.ROOT / "engine"), str(app.ROOT / "research-center")]
    from pipeline import PROMPT_DIRS, find_fragments, find_prompts
    prompts = find_prompts(PROMPT_DIRS)
    for part in ("industry", "company", "valuation", "center"):
        assert prompts[part] == app.ROOT / "members" / part / "prompts" / f"{part}.md"
    assert prompts["qa"] == app.ROOT / "prompts" / "qa.md"
    sections = find_fragments(PROMPT_DIRS)
    assert {part: path.parent.name for part, path in sections.items()} == {
        part: part for part in ("industry", "company", "valuation", "center") if (app.ROOT / "members" / part / "section.html").exists()}
    assert "company" in sections
