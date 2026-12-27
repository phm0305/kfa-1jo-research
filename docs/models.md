# AI 모델 바꾸기와 하루 한도

이 레포에서 AI를 부르는 곳은 두 군데예요. 리포트를 쓰는 엔진(파트 세 개, 센터장, 숫자 뽑기, 품질 점검, 반대신문)과, 다 만든 리포트에 이의를 걸어 보는 검증기예요. 둘은 모델을 따로 정해요. 흐름 전체는 [architecture.md](architecture.md)에 있어요.

## 모델을 바꾸는 곳

| 무엇 | 지금 값 | 바꾸는 곳 |
|---|---|---|
| 엔진 기본 모델 | `gemini-3.8-flash` | `research-center/pipeline.py`의 `GEMINI_MODEL` |
| 엔진 예비 모델 | `gemini-helium` | `research-center/pipeline.py`의 `GEMINI_FALLBACK_MODEL` |
| 검증기 모델 | `gemini-3.5-flash` | `research-center/verifier.yaml`의 `providers` → `gemini` → `model` |
| 검증기 모델, 이번 한 번만 | 위 값 | `py research-center/verify.py <실행 폴더> --model <모델 이름>` |

- 예비 모델은 기본 모델이 붐비거나(503) 한도 오류(429)로 5초, 10초, 20초 기다려 다시 해도 안 될 때 한 번 써요.
- 예비 모델을 고를 때는 [Google 폐기 목록](https://ai.google.dev/gemini-api/docs/deprecations)에서 다른 모델로 넘어가는 이름인지 확인해요. `gemini-3.7-flash`는 `gemini-3.8-flash`가, `gemini-3.5-flash`(검증기)는 `gemini-3.6-flash`가 대신 답해요. 실제로 답한 모델은 실행 폴더의 `토큰_기록.jsonl`에서 봐요.
- 검증기는 엔진과 다른 모델로 둬요. 리포트를 쓴 모델이 자기 글을 판정하지 않게 하고, 하루 한도도 모델마다 따로라서 엔진이 한도를 다 써도 검증기는 돌 수 있어요.
- 웹 화면(`py app.py`)은 `--model`을 쓰지 않아서 늘 `verifier.yaml`의 모델로 검증해요.
- `engine/`, `research-center/`는 조원이 읽기만 하는 곳이에요(AGENTS.md 1번). 모델을 바꾸고 싶으면 엔진 담당에게 알리거나, 내 레포로 가져가서 바꿔요(README의 "내 레포로 가져가서 디벨롭하기").

## Gemini 하루 한도

무료 한도는 키 하나, 모델 하나에 하루 20번이에요. 한국 시간 오후 5시에 다시 차요(3월부터 11월 초까지는 오후 4시).

유료 결제를 켰으면 `.env`에 `GEMINI_DAILY_LIMIT`을 넣어요(예: `GEMINI_DAILY_LIMIT=1000`). 없으면 무료 한도인 20번으로 세요.

실패한 요청도 한도에서 빠질 수 있어요(12/22에는 기본 모델에 24번째 요청에서 429). 그래서 엔진은 실행을 시작하기 전에 오늘 이미 보낸 요청을 답 받은 것과 실패한 것으로 나눠 세어 보여 주고(실패는 실행 폴더의 `실패_요청.jsonl`에 바로바로 남아요), 남은 횟수가 문제없는 실행 한 번(7번)보다 적으면 시작하지 않아요. 실패한 요청을 모두 한도에서 뺀 것으로 세기 때문에, 화면의 남은 횟수는 실제보다 적게 나올 수 있어요. 반대로 다른 PC나 Colab에서 같은 키로 부른 요청은 이 PC의 기록에 없어서 세지 못하니, 실제 남은 횟수는 화면에 나온 것보다 적을 수 있어요.

- 리포트 한 번: 고칠 것이 없으면 7번, 많으면 최대 28번(품질 점검 1바퀴 기준).
- 답을 받은 호출마다 토큰 수와 실제로 답한 모델이 실행 폴더의 `토큰_기록.jsonl`에 한 줄씩 남아요(엔진과 검증기 모두). 비용은 이 숫자에 Google 요금표의 단가를 곱해서 봐요. 생각 토큰은 출력 단가예요.
- 질문이 지난번과 같으면 Gemini를 다시 부르지 않고 저장된 답을 써서 횟수가 줄어요.
- 검증기는 자기 모델의 한도를 따로 써요. 배심원 수(`verifier.yaml`의 `jurors`)만큼 호출이 늘어요.

## OpenAI·Anthropic 키로 바꾸려면

지금 엔진은 Gemini 전용이에요. 검증기는 Gemini와 Anthropic(Claude) 둘을 지원하고, OpenAI는 엔진도 검증기도 지원하지 않아요.

### 키 받기

- Anthropic: Claude Console(platform.claude.com)에 가입하고 API Keys 메뉴에서 키를 만들어요. 무료 한도가 없고 쓴 만큼 돈이 들어서, 먼저 결제 수단이나 크레딧을 넣어야 호출이 돼요.
- OpenAI: 공식 키 발급 페이지는 https://platform.openai.com/api-keys 예요. 발급 순서와 결제 조건은 확인 필요예요.
- 키는 레포 맨 위 `.env`에 `ANTHROPIC_API_KEY=키값`, `OPENAI_API_KEY=키값`처럼 한 줄씩 적고, Colab에서는 Secrets에 같은 이름으로 넣어요. 코드나 지시서, 채팅에는 붙여넣지 않아요.

### 검증기를 Claude로 돌리기 (코드 수정 없이 되는 부분)

1. `py -m pip install anthropic` (맨 위 `requirements.txt`에는 없어요)
2. `.env`에 `ANTHROPIC_API_KEY`를 넣어요.
3. `research-center/verifier.yaml`의 `provider: gemini`를 `provider: claude`로 바꿔요.

모델과 가격은 `verifier/maesu-objection/config.yaml`의 `claude` 칸 값을 그대로 써요(지금 Sonnet 5.5가 기본이고 역할마다 Haiku 5.5도 써요). 이때 두 가지가 맞지 않아요. `verify.py`의 `--model`은 Gemini 칸만 바꿔서 Claude 실행에는 효과가 없고, 화면의 "사용 모델"에도 Claude가 아니라 Gemini 모델 이름이 찍혀요. 고칠 곳은 `research-center/verify.py`의 `verify` 함수에서 `cfg["providers"]["gemini"]`를 읽는 세 줄이에요(`provider` 값을 보고 그 칸을 읽게).

### 엔진을 다른 회사 AI로 바꾸기 (코드 수정 필요)

엔진은 Google 라이브러리로 Gemini만 불러요. 바꾸려면 아래를 함께 고쳐야 해요.

- `engine/engine.py`의 `_call_gemini`: 실제로 AI를 부르는 곳. 다른 회사 라이브러리로 부르는 함수가 새로 필요해요.
- `research-center/pipeline.py`의 `GEMINI_MODEL`, `GEMINI_FALLBACK_MODEL`, `_Caller`(키 전달), `_failures_logged`와 `usage_logged`(Google 라이브러리를 가로채 실패와 토큰 수를 기록함), `_limit_hit`과 `calls_since`(Gemini 오류 글의 "PerDay"로 하루 한도를 알아봄), `DAILY_LIMIT`(`.env`에 `GEMINI_DAILY_LIMIT`이 없을 때 쓰는 Gemini 무료 한도 20번).
- 키 이름: `app.py`, `run.py`, `notebooks/research_center.ipynb`가 `GEMINI_API_KEY`를 읽어요.
- 테스트: `research-center/test_pipeline.py`가 Gemini 오류 모양을 흉내 내서 확인해요.

유료 모델은 하루 20번 한도 대신 돈이 한도라서, 한도 세기(`_check_budget`)는 그대로 두면 맞지 않는 숫자를 보여요.
