"""종목정보 > 공시: DART 공시 목록. 실제 DART 는 부르지 않는다."""
from datetime import date

from tribunal.external.disclosures import disclosures, rows_to_items


def row(no, dt, nm, rm=""):
    return {"rcept_no": no, "rcept_dt": dt, "report_nm": nm, "flr_nm": "가상생명", "rm": rm}


def test_items_newest_first_with_tags_and_link():
    items = rows_to_items([row("20261101000001", "20261101", "분기보고서 (2026.09)"),
                           row("20261120000002", "20261120", "[기재정정]주요사항보고서(자기주식취득결정)", "유정"),
                           row("bad", "2026", "x")])
    assert [x["date"] for x in items] == ["2026-11-20", "2026-11-01"]
    assert items[0]["tags"] == ["정정"] and items[0]["url"].endswith("rcpNo=20261120000002")


def test_pages_and_period_params():
    seen = []

    def get(p):
        seen.append(p)
        n = int(p["page_no"])
        return {"status": "000", "total_count": 150, "total_page": 2,
                "list": [row(f"2026110{n}00000{i}", f"2026110{n}", f"공시 {n}-{i}") for i in range(2)]}

    out = disclosures("900010", "1m", "B", today=date(2026, 12, 4), get=get)
    assert len(seen) == 2 and seen[0]["bgn_de"] == "20261103" and seen[0]["pblntf_ty"] == "B"
    assert out["total"] == 150 and len(out["items"]) == 4


def test_custom_range():
    seen = []
    out = disclosures("900010", "range", "", today=date(2026, 12, 4), start="2026-01-01", end="2026-03-31",
                      get=lambda p: seen.append(p) or {"status": "013"})
    assert seen[0]["bgn_de"] == "20260101" and seen[0]["end_de"] == "20260331" and out["period"] == "range"
    import pytest
    from tribunal.external.dart import DartError
    with pytest.raises(DartError):
        disclosures("900010", "range", "", today=date(2026, 12, 4), start="2026-05-01", end="2026-03-31", get=lambda p: {})


def test_no_data_is_empty_not_error():
    out = disclosures("900010", "1m", "", today=date(2026, 12, 4), get=lambda p: {"status": "013", "message": "조회된 데이타가 없습니다."})
    assert out["items"] == [] and "error" not in out
