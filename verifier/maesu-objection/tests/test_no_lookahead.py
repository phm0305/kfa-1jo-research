"""근거 공개 시점 검사 (2026-12-03 사용자, 할일목록 5번): 리포트 작성일 뒤에 나온 자료로 리포트를 채점하지 않는다.
대조 자료마다 작성일 뒤 값을 일부러 넣고, 그 값과 같은 리포트 숫자가 '일치'로 나오지 않는지 본다.
(DART 공시 대조의 '작성 이후 공개' 판정은 test_dart.py 에 있다)"""
from tests.test_ecos import FakeBond, FakeEcos, r as ecos_r, report as ecos_report, row as ecos_row
from tests.test_kosis import run as kosis_run, row as kosis_row
from tests.test_krx import PRICES, FakeKrx, one as krx_one, row as krx_row
from tribunal.external import ecos_check
from tribunal.external.dart_pool import filings_before


# ---------- ECOS (거시 통계 대조) ----------
class FutureBond(FakeBond):
    """작성일(2026-11-10) 뒤인 11-12 에 3.700% 를 넣어 둔다"""
    TABLE = {("817Y002", "D"): FakeBond.TABLE[("817Y002", "D")] + [ecos_r("20261112", 3.700)]}


def test_ecos_작성일_뒤_금리와는_맞춰_보지_않는다():
    rep = ecos_report([ecos_row("R-1", "무위험수익률(국고채 10년)", "3.700%", "%")], when="2026-11-10")
    g = {x["stated_rid"]: x for x in ecos_check.run(rep, FutureBond())["results"]}
    assert g["R-1"]["status"] != "일치"


def test_ecos_작성일_대비는_확인한_것만_적는다():
    rep = ecos_report([ecos_row("R-1", "무위험수익률(국고채 10년) CAPM 입력값", "3.512%", "%")], when="2026-11-10")
    s = ecos_check.run(rep, FakeBond())["results"][0]["source"]
    assert s["timing"] == "작성일 이전, 2026-11-06 값" and "공개" not in s["timing"]
    rep2 = ecos_report([ecos_row("R-1", "환율(원/달러) 1Q26", "1,465")])
    s2 = ecos_check.run(rep2, FakeEcos())["results"][0]["source"]
    assert s2["timing"].startswith("작성일까지 끝난 기간")


# ---------- KOSIS (산업 통계 대조) ----------
def test_kosis_작성일에_끝나지_않은_달은_대조하지_않는다():
    got, _ = kosis_run([kosis_row("R-1", "라면 생산자물가지수 2026년 9월", "127.2")], when="2026-09-20")
    assert got["R-1"]["status"] == "검증 불가" and "끝나지 않은" in got["R-1"]["reason"]


def test_kosis_작성일_대비와_못_찾은_이유():
    got, _ = kosis_run([kosis_row("R-1", "라면 생산자물가지수 2026년 9월", "127.2"), kosis_row("R-2", "라면 생산자물가지수 2026년 9월", "150.0")])
    assert got["R-1"]["source"]["timing"] == "작성일 전에 끝난 기간, 202609"
    assert got["R-2"]["status"] == "검증 불가" and "수정됐을 수 있어" in got["R-2"]["reason"]


# ---------- KRX (시장 데이터 대조) ----------
def test_krx_작성일_뒤_종가와는_맞춰_보지_않는다():
    future = {**PRICES, "20260605": (95_500, 94_000, 96_000)}         # 작성일(06-04) 다음 날
    got, _ = krx_one([krx_row("R-01", "현재주가", "95,500 원", "원")], FakeKrx(future))
    assert got["R-01"]["status"] != "일치"


# ---------- DART (공시 값 찾기에 쓰는 보고서) ----------
class FakeDart:
    def annual_filings(self, corp, year):
        return [{"rcept_no": f"A{year}", "rcept_dt": f"{year + 1}0315"}]

    def period_filings(self, corp, year, month):
        return [{"rcept_no": f"P{year}{month:02d}", "rcept_dt": f"{year}{month + 2:02d}14"}]


def test_dart_작성일_뒤에_접수된_보고서는_쓰지_않는다():
    got = filings_before(FakeDart(), {"corp_code": "x"}, "2026-08-01")
    # 2026년 반기보고서(08-14 접수)는 작성일 뒤라 빠지고, 1분기보고서(05-14)를 쓴다
    assert (2025, 4, "A2025") in got and (2026, 1, "P202603") in got and all(q != 2 for y, q, _ in got if y == 2026)
