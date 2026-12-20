"""Local website: enter a stock code, the engine writes the report, the verifier checks it, the report opens with a 검증 결과 tab.

    py app.py              then open http://127.0.0.1:8000

[한국어 안내] 내 컴퓨터에서만 열리는 웹사이트예요. 고치지 않고 실행만 해요.
    첫 화면에서 종목코드와 연도를 넣고 "분석"을 누르면 수집, 파트별 작성, 센터장, 숫자 대조, 검증 순서로 진행 단계가 보여요.
    "개발용 설정"을 펼치면 두 칸이 있어요.
    저장된 답 다시 쓰기(기본 켬): AI에게 보내는 질문이 지난번과 같으면 Gemini를 다시 부르지 않고 지난 답을 써요. 지시서나 데이터가 바뀌면 자동으로 새로 물어요.
    검증기 mock(기본 끔): 검증기가 가짜 답을 써요. 화면 확인용이라 판정은 이 리포트와 상관없어요. 실제 결과를 볼 때는 꺼 주세요.
    지난 실행 목록을 누르면 Gemini를 쓰지 않고 그 결과를 바로 열어요. 결과는 runs/ 폴더에 생겨요.
"""

import json
import os
import re
import subprocess
import sys
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RUNS = ROOT / "runs"
# Each member's latest prompt and section.html live in members/<part>/; the top-level prompts/ is the fallback.
PROMPT_DIRS = [ROOT / "members" / part / "prompts" for part in ("industry", "company", "valuation", "center")] + [ROOT / "prompts"]
TEMPLATE = ROOT / "research-center" / "web" / "template.html"
HOST, PORT = "127.0.0.1", 8000
STAGE_START, STAGE_END = "▶ 단계 시작:", "■ 단계 끝:"
# (step on screen, pipeline stage names that belong to it); 검증 is verify.py's own process.
STAGES = (("수집", ("데이터 묶음",)), ("파트별 작성", ("파트",)), ("센터장", ("센터장",)),
          ("숫자 대조", ("숫자 대조", "품질 점검", "반대신문")), ("검증", ()))
QUOTA = "오늘 Gemini 한도를 다 썼어요. 한국 시간 오후 5시 이후 다시 시도하거나 지난 결과를 보세요"
# shortcut: matches the wording of the engine's and the verifier's limit messages; update if either rewords them.
QUOTA_WORDS = ("429", "하루 한도", "하루 사용 한도", "남은 횟수")
FAILED_MARK = "❌"
VERIFY_FAILED = "검증을 끝내지 못했어요:"
TYPES = {".html": "text/html; charset=utf-8", ".json": "application/json; charset=utf-8",
         ".md": "text/plain; charset=utf-8", ".csv": "text/csv; charset=utf-8", ".txt": "text/plain; charset=utf-8"}


def check_input(code, year):
    """'' when the browser's code and year are usable, else the reason in Korean. They become subprocess arguments."""
    if not re.fullmatch(r"\d{6}", code or ""):
        return "종목코드는 숫자 6자리로 넣어 주세요 (예: 004370)"
    if not re.fullmatch(r"\d{4}", year or "") or not 2015 <= int(year) <= datetime.now().year:
        return f"연도는 2015부터 {datetime.now().year}까지 네 자리로 넣어 주세요 (예: 2025)"
    return ""


def step_of(stage):
    """Screen step for a pipeline stage name such as '파트 (바퀴 1)'."""
    name = stage.split(" (")[0]
    return next((step for step, names in STAGES if name in names), None)


def read_line(line, job):
    """Update the job from one output line of the engine or the verifier."""
    line = line.rstrip()
    if line.startswith(STAGE_START):
        stage = line[len(STAGE_START):].strip()
        if step_of(stage):
            job["steps"][step_of(stage)] = "진행 중"
        job["now"] = stage
    elif line.startswith(STAGE_END):
        stage = line[len(STAGE_END):].strip()
        if step_of(stage):
            job["steps"][step_of(stage)] = "끝"
        job["now"] = stage
    elif line.startswith(FAILED_MARK) or line.startswith(VERIFY_FAILED):
        job["steps"] = {step: "실패" if state == "진행 중" else state for step, state in job["steps"].items()}
        job["errors"].append(QUOTA if any(w in line for w in QUOTA_WORDS) else line.lstrip(FAILED_MARK).strip())
    if line:
        job["log"] = (job["log"] + [line])[-12:]


def inside_runs(rel):
    """The file under runs/ that a /runs/... path names, or None when it is missing or points outside runs/."""
    path = (RUNS / rel).resolve()
    return path if path.is_file() and RUNS.resolve() in path.parents else None


def past_runs():
    """Finished runs, newest first: what the first screen lists so a result opens without Gemini."""
    out = []
    for d in RUNS.glob("*_*_*"):
        page = d / "report.html"
        found = re.fullmatch(r"(\d{6})_(\d{4})_\d{4}_\d{4}", d.name)
        if not found or not page.exists():
            continue
        block = re.search(r'id="report-data">(.*?)</script>', page.read_text(encoding="utf-8"), re.S)
        try:
            name = json.loads(block.group(1))["meta"]["name"] if block else found.group(1)
        except (ValueError, KeyError):
            name = found.group(1)
        summary = d / "tribunal" / "summary_by_part.json"
        verified = "검증 안 함"
        if summary.exists():
            model = json.loads(summary.read_text(encoding="utf-8")).get("사용 모델") or "모델 기록 없음"
            verified = f"검증함 ({model})"
        out.append({"name": name, "code": found.group(1), "year": found.group(2),
                    "time": datetime.fromtimestamp(page.stat().st_mtime).strftime("%Y-%m-%d %H:%M"),
                    "verified": verified, "url": f"/runs/{d.name}/report.html"})
    return sorted(out, key=lambda r: r["time"], reverse=True)


def run_folder(code, year, reuse):
    sys.path[:0] = [str(ROOT / "engine"), str(ROOT / "research-center")]
    from collect import KST
    from pipeline import new_run_dir
    earlier = sorted(d for d in RUNS.glob(f"{code}_{year}_*") if d.is_dir())
    if reuse and earlier:
        return earlier[-1]
    return new_run_dir(RUNS, code, int(year), datetime.now(KST), seed=reuse)


def stream(cmd, job):
    """Run one step's process, feeding its output lines to the job; returns its exit code."""
    proc = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8", errors="replace", env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    for line in proc.stdout:
        read_line(line, job)
    return proc.wait()


def work(job, code, year, reuse, mock):
    try:
        run_dir = run_folder(code, year, reuse)
        job["url"] = f"/runs/{run_dir.name}/report.html"
        engine = stream([sys.executable, "-u", "-B", str(ROOT / "app.py"), "engine", code, year, str(run_dir)], job)
        if engine != 0 or not (run_dir / "report.html").exists():
            job["errors"].append("리포트를 끝까지 만들지 못해서 검증은 건너뛰었어요")
            job["url"] = job["url"] if (run_dir / "report.html").exists() else ""
            return
        job["steps"]["검증"] = "진행 중"
        job["now"] = "검증 (mock)" if mock else "검증"
        cmd = [sys.executable, "-u", "-B", str(ROOT / "research-center" / "verify.py"), str(run_dir)]
        job["steps"]["검증"] = "끝" if stream(cmd + (["--mock"] if mock else []), job) == 0 else "실패"
    except Exception as err:  # noqa: BLE001 (the server must stay up and say what went wrong)
        job["errors"].append(f"실행 중 오류가 났어요: {type(err).__name__}: {err}")
    finally:
        job["running"] = False


def engine_main(code, year, run_dir):
    """`py app.py engine <code> <year> <run_dir>`: the engine in its own process, so a crash never takes the server down."""
    sys.stdout.reconfigure(encoding="utf-8")
    sys.path[:0] = [str(ROOT / "engine"), str(ROOT / "research-center")]
    from collect import get_key
    from pipeline import run
    result = run(code, int(year), PROMPT_DIRS, Path(run_dir),
                 get_key("GEMINI_API_KEY"), get_key("DART_API_KEY"), quota_dirs=[RUNS, *ROOT.glob("members/*/runs")])
    for step, mark, memo in result.status:
        print(mark, step, memo)
    return 0 if result.report else 1


def landing():
    style = re.search(r"<style>(.*?)</style>", TEMPLATE.read_text(encoding="utf-8"), re.S).group(1)
    return PAGE.replace("/*TEMPLATE_STYLE*/", style).replace("__STEPS__", json.dumps([s for s, _ in STAGES], ensure_ascii=False))


class Handler(BaseHTTPRequestHandler):
    def send(self, status, body, kind="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else (body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/":
            self.send(200, landing(), TYPES[".html"])
        elif path == "/api/runs":
            self.send(200, past_runs())
        elif path == "/api/status":
            self.send(200, self.server.job)
        elif path.startswith("/runs/"):
            from urllib.parse import unquote
            found = inside_runs(unquote(path[len("/runs/"):]))
            if found:
                self.send(200, found.read_bytes(), TYPES.get(found.suffix, "application/octet-stream"))
            else:
                self.send(404, {"error": "그 결과 파일이 없어요"})
        else:
            self.send(404, {"error": "없는 주소예요"})

    def do_POST(self):
        if self.path != "/api/run":
            return self.send(404, {"error": "없는 주소예요"})
        length = int(self.headers.get("Content-Length") or 0)
        if length > 10_000:
            return self.send(413, {"error": "요청이 너무 커요"})
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            return self.send(400, {"error": "요청 형식이 잘못됐어요"})
        code, year = str(body.get("code", "")).strip(), str(body.get("year", "")).strip()
        problem = check_input(code, year)
        if problem:
            return self.send(400, {"error": problem})
        with self.server.lock:
            if self.server.job.get("running"):
                return self.send(409, {"error": "이미 실행 중이에요. 끝난 뒤 다시 눌러 주세요"})
            self.server.job = {"running": True, "code": code, "year": year, "steps": {s: "대기" for s, _ in STAGES},
                               "now": "시작", "errors": [], "log": [], "url": "",
                               "mock": bool(body.get("mock")), "reuse": bool(body.get("reuse"))}
        threading.Thread(target=work, args=(self.server.job, code, year, bool(body.get("reuse")), bool(body.get("mock"))),
                         daemon=True).start()
        self.send(200, {"ok": True})

    def log_message(self, *args):
        pass


PAGE = """<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>1조 AI 리서치 센터</title>
<link href="https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;500&family=IBM+Plex+Sans+KR:wght@400;500;600;700&display=swap" rel="stylesheet">
<style>
/*TEMPLATE_STYLE*/
body.landing .search.start { position: relative; top: auto; left: auto; transform: none; margin: 96px auto 0; }
.opts { margin-top: 12px; font-size: 14px; color: var(--muted); }
.opts summary { cursor: pointer; width: fit-content; }
.opts label { display: flex; justify-content: flex-start; gap: 8px; align-items: center; cursor: pointer; margin-top: 10px; color: var(--text); }
/* the template's .search input rule (flex: 1, padding) is for text boxes and stretched the checkboxes across the row */
body.landing .search .opts input[type="checkbox"] { flex: none; width: auto; margin: 0; padding: 0; }
.opts .why { display: block; margin: 2px 0 0 22px; font-size: 13px; color: var(--muted); }
.mock-on { align-self: center; white-space: nowrap; font-size: 13px; color: var(--hold); }
.mock-on[hidden] { display: none; }
.year { flex: 0 0 110px !important; }
.steps { display: flex; gap: 6px; flex-wrap: wrap; margin-top: 16px; }
.steps .status.wait { color: var(--muted); }
.steps .status.fail { color: var(--down); }
.past { width: min(560px, calc(100% - 40px)); margin: 18px auto 40px; padding: 18px 22px; }
.past table { width: 100%; border-collapse: collapse; font-size: 14px; }
.past td, .past th { text-align: left; padding: 7px 6px; border-top: 1px solid var(--line); }
.past a { color: var(--accent); }
</style>
</head>
<body class="landing">
<div class="app">
  <header class="topbar"><span class="brand">1조 AI 리서치 센터</span></header>
  <form class="search glass start" id="form" novalidate>
    <div class="search-lead">
      <h1>어떤 종목을 볼까요?</h1>
      <p class="muted small" style="margin:6px 0 0">종목코드와 사업보고서 연도를 넣으면 리포트를 만들고 검증기까지 돌려요.</p>
    </div>
    <div class="search-row">
      <input id="code" type="text" inputmode="numeric" placeholder="종목코드 (예: 004370)" aria-label="종목코드" autocomplete="off">
      <input id="year" class="year" type="text" inputmode="numeric" aria-label="연도" value="2025">
      <button class="btn" type="submit" id="go">분석</button>
      <span class="mock-on status hold" id="mock-on" hidden></span>
    </div>
    <details class="opts">
      <summary>개발용 설정</summary>
      <label><input type="checkbox" id="reuse" checked> 저장된 답 다시 쓰기</label>
      <span class="why">AI에게 보내는 질문이 지난번과 같으면 Gemini를 다시 부르지 않고 지난 답을 써요. 지시서나 데이터가 바뀌면 자동으로 새로 물어요.</span>
      <label><input type="checkbox" id="mock"> 검증기 mock</label>
      <span class="why">검증기가 가짜 답을 써요. 화면 확인용이라 판정은 이 리포트와 상관없어요. 실제 결과를 볼 때는 꺼 주세요.</span>
    </details>
    <div class="steps" id="steps" aria-live="polite"></div>
    <div class="small muted" id="now" style="margin-top:8px"></div>
    <div class="search-error" id="error" role="alert"></div>
    <div id="done" style="margin-top:10px"></div>
  </form>
  <section class="past glass" aria-labelledby="h-past">
    <h2 id="h-past" style="font-size:16px;margin:0 0 6px">지난 실행 (Gemini 없이 바로 열기)</h2>
    <table><thead><tr><th>종목</th><th>연도</th><th>실행 시각</th><th>검증</th></tr></thead><tbody id="past"></tbody></table>
  </section>
</div>
<script>
(function () {
  const STEPS = __STEPS__;
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const tone = { "대기": "wait", "진행 중": "hold", "끝": "pass", "실패": "fail" };
  let timer = null;

  function loadPast() {
    fetch("/api/runs").then((r) => r.json()).then((rows) => {
      $("past").innerHTML = rows.length ? rows.map((r) => `<tr><td><a href="${esc(r.url)}">${esc(r.name)} ${esc(r.code)}</a></td>` +
        `<td class="num">${esc(r.year)}</td><td class="num">${esc(r.time)}</td><td>${esc(r.verified)}</td></tr>`).join("")
        : '<tr><td colspan="4" class="muted">아직 실행한 결과가 없어요</td></tr>';
    });
  }

  function show(job) {
    $("steps").innerHTML = STEPS.map((s) => `<span class="status ${tone[job.steps[s]] || "wait"}">${esc(s)} · ${esc(job.steps[s])}</span>`).join("");
    $("now").textContent = job.running ? `지금: ${job.now}` : "";
    $("error").innerHTML = (job.errors || []).map(esc).join("<br>");
    $("done").innerHTML = !job.running && job.url ? `<a class="btn" href="${esc(job.url)}">결과 보기</a>` : "";
    $("go").disabled = !!job.running;
    $("mock-on").hidden = !job.mock;
    $("mock-on").textContent = job.running ? "mock으로 실행 중" : "마지막 실행: mock";
  }

  function poll() {
    fetch("/api/status").then((r) => r.json()).then((job) => {
      if (!job.steps) { clearInterval(timer); timer = null; return; }
      show(job);
      if (!job.running) { clearInterval(timer); timer = null; loadPast(); }
    }).catch(() => { $("error").textContent = "서버와 연결이 끊겼어요. py app.py가 켜져 있는지 확인하세요"; });
  }

  $("form").addEventListener("submit", (e) => {
    e.preventDefault();
    $("error").textContent = "";
    fetch("/api/run", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code: $("code").value.trim(), year: $("year").value.trim(), reuse: $("reuse").checked, mock: $("mock").checked }) })
      .then((r) => r.json().then((b) => ({ ok: r.ok, b })))
      .then(({ ok, b }) => {
        if (!ok) { $("error").textContent = b.error; return; }
        if (!timer) timer = setInterval(poll, 1000);
        poll();
      })
      .catch(() => { $("error").textContent = "서버와 연결이 끊겼어요. py app.py가 켜져 있는지 확인하세요"; });
  });

  loadPast();
  poll();
  timer = setInterval(poll, 1000);
})();
</script>
</body>
</html>
"""


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) == 5 and sys.argv[1] == "engine":
        return engine_main(*sys.argv[2:])
    RUNS.mkdir(exist_ok=True)
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    server.job, server.lock = {}, threading.Lock()
    print(f"브라우저에서 http://{HOST}:{PORT} 을 여세요. 끄려면 Ctrl+C")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
