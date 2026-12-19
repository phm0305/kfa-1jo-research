# 인수인계 메모 (2026-12-19 ~ 12-20)

이제 브라우저에서 종목코드를 넣으면 엔진이 리포트를 쓰고, 검증기(verifier/maesu-objection)가 그 리포트를 검토한 결과를 "검증 결과" 탭으로 보여 줘요. 실행은 `py app.py`이고 주소는 http://127.0.0.1:8000 이에요. 쓰는 법은 README 맨 위 "웹으로 실행하기"에 있어요.

## 한 일

1. 주가: `research-center/market.py`가 금융위원회 주가 API(V2)로 종가를 받아요. 키는 `.env`의 `DATA_GO_KR_KEY`예요. 농심 2025 기준 시가총액 2,095,470,169,000원(344,500원 × 6,082,642주)으로, 손으로 계산한 값과 같아요. PER 11.81, PBR 0.71이에요.
2. 검증기 연결: `research-center/verify.py <실행 폴더> [--mock] [--model 모델]`이 엔진 결과를 검증기 입력 형식으로 바꿔 넘겨요. 결과는 그 폴더의 `tribunal/`에 쌓이고, 파트별 요약은 `summary_by_part.json`에 적혀요. 투자의견은 보유로 가정해서 넘기고, 화면 맨 위에 "투자의견 미정, 보유로 가정"을 붙여요. 엔진 지표(M#)를 인용한 근거는 원본 줄(R-n)로 바꿔서 넘겨요. 바꾸기 전에는 근거의 40%를 검증기가 건너뛰었어요.
3. 웹 화면: 레포 맨 위 `app.py`예요. 새 패키지 없이 파이썬 기본 기능만 써요. 단계 진행은 `pipeline.py`가 출력하는 "단계 시작/끝" 줄을 읽어서 보여 줘요. `engine/`은 배포 레포의 사본이라 고치지 않았어요. 결과 폴더는 `runs/`이고 GitHub에는 올라가지 않아요.
4. 원문 파서: SK하이닉스, 하이트진로, 롯데칠성음료 사업보고서가 이제 멈추지 않고 읽혀요(docs/traps.md 8·9번). 영업부문 표는 줄 이름이나 머리 칸에 "제품"이나 "품목"이 있을 때만 품목 매출로 써요.
5. 파트 붙이기: 숫자 대조 주장의 문장이 파트 글과 글자 그대로 같지 않아도, 90% 이상 비슷하면 그 파트로 붙여요. 1등과 2등이 서로 다른 파트이고 차이가 3%p 안쪽이면 "알 수 없음"으로 둬요.

## 커밋

- `4a40be8` Connect price_records to the FSC stock price API and drop the flagged-input exception in valuation_metrics
- `650c348` Skip verifier tests when running pytest from the repo root
- `ab92946` Hand finished runs to the maesu-objection verifier and save its results by part
- `1085271` Add app.py to run the engine and verifier from the browser and show a verification tab
- `a1bc56c` Read filings with stray angle brackets and broken attributes
- `4ee9b28` Leave a claim without a part when two parts match it almost equally
- `6951f4e` Name segment note rows as product sales only when a label names products
- `efa10f2` List the remaining segment table work in traps
- `0862cd2` Record why the in-table unit fix waits for the quarterly table handling
- 이 메모와 README 갱신 커밋

(`469660a`는 같은 기간에 올라온 valuation 조원의 커밋이에요.)

## 남은 일

- 완료(12/20): 웹 첫 화면의 "저장된 답 다시 쓰기"와 "검증기 mock"을 접힌 "개발용 설정" 안으로 옮기고, 칸마다 한 줄 설명을 붙였어요. mock으로 실행하면 분석 버튼 옆에 "mock으로 실행 중", 끝난 뒤 "마지막 실행: mock"이 보여요.

### 1. 3.7-flash로 실제 검증 다시 돌리기

12/19 밤에 검증기를 gemini-3.7-flash로 한 번 돌리다가 배심원 단계에서 하루 한도(20번)에 걸렸어요. 그래서 판정과 파트별 표가 없어요. 리스크 검토자 답은 `runs/004370_2025_1219_2207/tribunal/steps/prosecutor.json`에 저장돼 있어요. 어떤 모델이 썼는지는 같은 폴더의 `model.txt`(gemini-3.7-flash)에 남아 있어요. 한국 시간 오후 5시가 지나면 레포 폴더에서 아래를 실행해요.

```
py research-center/verify.py runs/004370_2025_1219_2207 --model gemini-3.7-flash
```

모델을 바꾸지 않았으니 저장된 답을 다시 쓰고, 배심원과 판사만 불러요(많아야 7번 정도). 기본 모델(3.5-flash)로 돌리면 모델이 바뀐 것으로 보고 저장된 답을 지운 뒤 처음부터 돌려요. `verifier.yaml`의 기본 모델은 3.5-flash 그대로예요. 근거를 R-n으로 바꾼 뒤의 실제 검증 결과 표도 아직 없어서, 이 실행이 그 비교 자료가 돼요. 바꾸기 전 결과는 3.5-flash로 돌린 "조건부 통과"였어요.

### 2. 원문 파서 남은 문제

자세한 내용은 docs/traps.md 9번 "다음에 할 일"에 있어요.

- 지역 표와 품목 표를 제대로 구분하기: 지역이 줄로 놓인 표(하이트진로), 비유동자산 표(하이닉스)
- 하이트진로 부문 표의 칸 짚기: 칸 합이 합계의 약 4~16배로 나와요
- 국내/해외와 3개월·누적으로 나뉜 II-4 표(오뚜기), 총계 줄이 "합 계" 하나뿐인 표(하이닉스)
- 표 첫 줄 안의 단위 읽기(오뚜기). 3개월·누적 표 처리와 함께 고쳐야 해요. 단위만 읽게 하면 주력 품목에 숫자가 문제 표시 없이 들어가요.
- 수량과 금액이 섞인 단위(롯데칠성음료, "천C/S, 백만원")

### 3. 파트 실행 순서 바꾸기

지금은 산업, 기업·재무, 밸류에이션이 서로의 글을 보지 않고 각각 쓴 다음 센터장이 이 세 글을 읽어요. 밸류에이션 조원(`members/valuation/engine_request.md` 4번)과 센터장 조원(`members/center/engine_request.md` 10번)이 요청한 흐름은 이 순서예요.

1. 산업과 기업·재무를 먼저 써요.
2. 밸류에이션이 그 두 글을 받아 참고 배수를 내요.
3. 센터장이 목표 배수를 정해요.
4. 코드가 그 배수로 적정주가와 괴리율을 계산해요.

이 순서로 바꾸면 Gemini 호출 순서와 저장된 답을 다시 쓰는 조건이 함께 바뀌어요. 그래서 계획부터 세워야 해요.

### 4. 더미 데이터 기능 지우기

주가 API가 연결됐으니 조원 시험용 더미 기능을 지울 차례예요. 지울 파일과 확인 방법은 `docs/plans/remove-dummy.md`에 있어요. 조원이 아직 더미로 시험 중인지 먼저 물어보고 지워요.

## 알아 둘 것

- 웹 화면은 한 번에 실행 하나만 받아요. 실행 중에 다시 누르면 "이미 실행 중이에요"가 나와요.
- 한도 초과는 엔진과 검증기의 오류 문구에 "429", "하루 한도", "남은 횟수"가 들어 있는지로 알아봐요. 어느 한쪽이 문구를 바꾸면 놓칠 수 있어요.
- 12/19 이전에 만든 `report.html`에는 검증 결과 칸이 없어서 verify.py가 화면에 결과를 써 넣지 못해요. 엔진을 같은 폴더에 다시 돌리면 새 양식으로 바뀌어요. 질문이 같으면 Gemini 호출은 0번이에요.
- `runs/999999_2025_1219_2341`은 틀린 종목코드 시험이 남긴 기록지예요. 지워도 돼요.
