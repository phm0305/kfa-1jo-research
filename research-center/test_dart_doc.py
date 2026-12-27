"""Offline tests for dart_doc.py on a small hand-made filing.

Run from the repo root: py -B -m pytest research-center/test_dart_doc.py -q
(conftest.py at the repo root puts engine/ on sys.path)
"""

import pandas as pd

import collect as c
from dart_doc import NO_TABLE, NOT_IN_TABLE, excerpts, fact_tables, industry_name, is_total_row, load_document, segment_sales

URL = "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260311000001"

FILING = """<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT>
<SECTION-2><TITLE AASSOCNOTE="L-0-2-1-L1">1. 사업의 개요</TITLE><P>글로벌R&D부문 <당기> 설명</P></SECTION-2>
<SECTION-2><TITLE AASSOCNOTE="L-0-2-4-L1">4. 매출 및 수주상황</TITLE>
<TABLE><TR><TD>(단위 : 백만원)</TD></TR></TABLE>
<TABLE>
<TR><TH>품목</TH><TH>유형</TH><TH>제2기</TH><TH>제1기</TH></TR>
<TR><TD ROWSPAN="3">라면</TD><TD>내수</TD><TD>80</TD><TD>70</TD></TR>
<TR><TD>수출</TD><TD>20</TD><TD>10</TD></TR>
<TR><TD>합계</TD><TD>100</TD><TD>80</TD></TR>
<TR><TD ROWSPAN="3">매출총계</TD><TD>내수</TD><TD>80</TD><TD>70</TD></TR>
<TR><TD>수출</TD><TD>20</TD><TD>10</TD></TR>
<TR><TD>합계</TD><TD>100</TD><TD>80</TD></TR>
</TABLE></SECTION-2>
<TABLE-GROUP ACLASS="{XBRL}NT_C_D871100"><TITLE>03. 영업부문 (연결)</TITLE>
<TABLE><TR><TD>당기</TD><TD>(단위 : 천원)</TD></TR></TABLE>
<TABLE>
<TR><TD></TD><TD COLSPAN="2">지역</TD><TD ROWSPAN="2">지역 합계</TD></TR>
<TR><TD></TD><TD>한국</TD><TD>미국</TD></TR>
<TR><TD>외부고객으로부터의 수익</TD><TD>60,000</TD><TD>40,000</TD><TD>100,000</TD></TR>
<TR><TD>부문영업손익</TD><TD>7,000</TD><TD>(2,000)</TD><TD>6,000</TD></TR>
</TABLE>
</TABLE-GROUP>
</DOCUMENT>
"""


def api_rows():
    rows = pd.DataFrame([
        {"항목": "매출액(연간)", "값": 100_000_400, "기준일": "2025-12-31"},
        {"항목": "영업이익(연간)", "값": 5_000_000, "기준일": "2025-12-31"},
        {"항목": "매출액(연간)", "값": 80_000_000, "기준일": "2024-12-31"},
    ])
    return c.finalize(rows, level=1, source="DART API", source_url=URL, reliability="상", basis="연결",
                      unit="원", disclosed="20260311", stock_code="004370", stock_name="농심")


def test_filing_is_read_and_a_table_failing_its_checks_is_flagged_with_an_excerpt(tmp_path):
    path = tmp_path / "doc.xml"
    path.write_text(FILING, encoding="utf-8")
    root = load_document(path)

    segments, problems, failed = segment_sales(root, 2025, api_rows())

    region = segments[segments["항목"].str.startswith("지역")]
    assert set(region["상태"]) == {c.REVIEW}
    assert region.set_index("항목").loc["지역 외부매출(미국)", "값"] == 40000
    assert any("칸 합 5,000 ≠ 합계 6,000" in p for p in problems)
    assert any("부문영업손익: 표 합계와 API 값 차이 1,000,000원" in p for p in problems)
    assert [f["제목"] for f in failed] == ["연결 주석 영업부문 표 (당기, 지역)"]

    sales = segments[segments["항목"].str.startswith("품목")].set_index(["항목", "기준일"])
    assert set(sales["상태"]) == {c.PASSED}
    assert sales.loc[("품목 매출(라면, 수출)", "2024-12-31"), "값"] == 10

    [overview] = excerpts(root, (1,), max_chars=10, url=URL)
    body = "글로벌R&D부문 <당기> 설명"
    assert (overview["글"], overview["잘린 글자 수"]) == (body[:10], len(body) - 10)


def test_ksic_names_come_from_the_new_revision_column_at_the_level_the_code_length_gives(tmp_path):
    # Read from the committed agency file. Revision 10 calls 108 "동물용 사료 및 조제식품 제조업", and so does the
    # old-code column of revision 11 rows, so reading either one would fail the first line.
    assert industry_name("108") == ("기타 식품 제조업", "")
    # The file writes small class 011 as "11", the same text as division 11.
    assert industry_name("11") == ("음료 제조업", "")
    assert industry_name("011") == ("작물 재배업", "")
    assert industry_name("26111") == ("메모리용 전자집적회로 제조업", "")
    assert industry_name("26110") == ("", NOT_IN_TABLE)
    assert industry_name("108", tmp_path)[1].startswith(NO_TABLE)


def test_body_text_in_angle_brackets_and_broken_attributes_no_longer_stop_the_filing(tmp_path):
    # the three filings in docs/traps.md items 8 and 9, cut to the line that stopped each one
    path = tmp_path / "doc.xml"
    path.write_text("""<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
<P>- 제11회 <ACI 세미나></P>
<TABLE><TR><TD WIDTH="475">콜라보레이션 상품<JINRO SUNKIST>발매</TD>
<TH WIDTH="111" ENG="" LOTTE Rental Co., Ltd. "">㈜롯데렌탈</TH>
<TH ROWSPAN="2" ENG="LOTTE GLOBAL LOGISTICS CO., LTD. "">롯데글로벌로지스㈜</TH></TR></TABLE>
</DOCUMENT>""", encoding="utf-8")

    root = load_document(path)

    assert root.find("P").text == "- 제11회 <ACI 세미나>"
    assert "".join(root.find("TABLE/TR/TD").itertext()) == "콜라보레이션 상품<JINRO SUNKIST>발매"
    first, second = root.findall("TABLE/TR/TH")
    assert (first.text, first.get("WIDTH"), second.get("ROWSPAN")) == ("㈜롯데렌탈", "111", "2")


def test_a_segment_table_becomes_product_sales_only_when_a_label_names_products(tmp_path):
    # the second table is HiteJinro 2025's region table, regions as rows; its sums pass, so only the label can stop it
    path = tmp_path / "doc.xml"
    path.write_text("""<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><TABLE-GROUP ACLASS="{XBRL}NT_C_D871100">
<TABLE><TR><TD>당기</TD><TD>(단위 : 원)</TD></TR></TABLE>
<TABLE>
<TR><TD></TD><TD></TD><TD>매출액</TD></TR>
<TR><TD>제품과 용역</TD><TD>라면</TD><TD>60,000,400</TD></TR>
<TR><TD>제품과 용역</TD><TD>스낵</TD><TD>40,000,000</TD></TR>
<TR><TD>제품과 용역 합계</TD><TD>제품과 용역 합계</TD><TD>100,000,400</TD></TR>
</TABLE>
<TABLE>
<TR><TD></TD><TD></TD><TD>외부고객으로부터의 수익 (주1)</TD></TR>
<TR><TD>지역</TD><TD>한국</TD><TD>90,000,400</TD></TR>
<TR><TD>지역</TD><TD>일본</TD><TD>10,000,000</TD></TR>
<TR><TD>지역</TD><TD>지역 합계</TD><TD>100,000,400</TD></TR>
</TABLE>
</TABLE-GROUP></DOCUMENT>""", encoding="utf-8")

    segments, problems, failed = segment_sales(load_document(path), 2025, api_rows())

    assert list(segments["항목"]) == ["품목 매출(라면, 매출액)", "품목 매출(스낵, 매출액)", "품목 매출(제품과용역합계, 매출액)"]
    assert set(segments["상태"]) == {c.PASSED}
    assert any("품목·제품별인지 확인 못 함" in p for p in problems)
    assert [f["제목"] for f in failed][0] == "연결 주석 영업부문 표 (당기, 분류 모름)"


def test_share_and_price_tables_become_yearly_rows_with_the_box_in_the_name_and_a_mixed_unit_table_none(tmp_path):
    # shapes from the 2025 filings: Nongshim's shares (years as rows) and prices (box in brackets), Ottogi's mixed unit
    path = tmp_path / "doc.xml"
    path.write_text("""<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT>
<SECTION-2><TITLE AASSOCNOTE="L-0-2-2-L1">2. 주요 제품</TITLE>
<P>나. 주요 제품 등의 가격변동추이</P>
<TABLE><TR><TD>(단위 : 원)</TD></TR></TABLE>
<TABLE><TR><TD>품 목</TD><TD>제62기</TD><TD>제61기</TD></TR>
<TR><TD>신라면</TD><TD>29,040(120g*5*8)</TD><TD>27,588(120g*5*8)</TD></TR></TABLE>
<P>2. 주요 제품군의 가격 변동 추이</P>
<TABLE><TR><TD>(단위: 원,KG,EA)</TD></TR></TABLE>
<TABLE><TR><TD>품목그룹명</TD><TD>2025년 1~12월</TD></TR><TR><TD>소스(KG)</TD><TD>4,095</TD></TR></TABLE>
</SECTION-2>
<SECTION-2><TITLE AASSOCNOTE="L-0-2-7-L1">7. 기타</TITLE>
<P>면류 시장점유율(주요 4개사 100% 기준) (금액기준 %)</P>
<TABLE><TR><TD>기간</TD><TD>구분</TD><TD>농심</TD><TD>비고</TD></TR>
<TR><TD>2025년</TD><TD>라면</TD><TD>56.3</TD><TD>-</TD></TR>
<TR><TD>2024년</TD><TD>라면</TD><TD>56.3</TD><TD>-</TD></TR></TABLE>
</SECTION-2>
</DOCUMENT>""", encoding="utf-8")

    rows, problems = fact_tables(load_document(path), 2025, api_rows())

    got = {(r["항목"], r["기준일"]): (r["값"], r["단위"]) for _, r in rows.iterrows()}
    assert got == {("제품 가격(신라면, 120g*5*8)", "2025-12-31"): (29040, "원"),
                   ("제품 가격(신라면, 120g*5*8)", "2024-12-31"): (27588, "원"),
                   ("시장점유율(라면, 농심)", "2025-12-31"): (56.3, "%"),
                   ("시장점유율(라면, 농심)", "2024-12-31"): (56.3, "%")}
    assert any("단위를 하나로 못 정함 (원,KG,EA)" in p for p in problems)
    assert "원재료 가격 표를 못 찾음" in problems


def samsung_filing(tmp_path, exports=(90, 80), footnote="별도 기준의 내수ㆍ수출 매출 현황입니다"):
    table = lambda rows: "<TABLE>" + "".join("<TR>" + "".join(f"<TD>{c}</TD>" for c in r) + "</TR>" for r in rows) + "</TABLE>"
    unit, head = "<TABLE><TR><TD>(단위 : 억원)</TD></TR></TABLE>", ["제57기", "제56기"]
    note = lambda ctx, total: (f'<TABLE><TR><TD>{ctx}</TD><TD>(단위 : 백만원)</TD></TR></TABLE>'
                               + table([["", "국내", "미주", "지역 합계"], ["순매출액", "2,000", str(total - 2000), str(total)]]))
    path = tmp_path / "filing.xml"
    path.write_text(
        '<?xml version="1.0" encoding="utf-8"?><DOCUMENT><SECTION-2><TITLE ATOC="Y" AASSOCNOTE="L-0-2-4-L1">4. 매출</TITLE>'
        "<P>가. 매출실적</P>" + unit + table([["부문", *head], ["DX", "90", "80"], ["기타", "10", "0"], ["합 계", "100", "80"]])
        + "<P>(1) 주요 제품별 매출실적</P>" + unit + table([["구 분", *head], ["스마트폰 등", "40", "30"], ["메모리", "30", "35"]])
        + "<P>※ 부문 등 간 내부거래를 포함하고 있습니다.</P><P>(3) 주요 지역별 매출 현황</P>" + unit
        + table([["구 분", "구 분", *head], ["내수", "국내", "10", "20"], ["수출", "미주", *map(str, exports)], ["계", "계", "100", "100"]])
        + f"<P>※ {footnote}</P></SECTION-2><TABLE-GROUP ACLASS=\"{{XBRL}}NT_C_D871100\">"
        + note("당기", 10000) + note("전기", 8000) + "</TABLE-GROUP></DOCUMENT>", encoding="utf-8")
    return load_document(path)


def samsung_api():
    rows = pd.DataFrame([{"항목": "매출액(연간)", "값": 10 ** 10, "기준일": "2025-12-31"}, {"항목": "매출액(연간)", "값": 8 * 10 ** 9, "기준일": "2024-12-31"}])
    return c.finalize(rows, level=1, source="DART API", source_url=URL, reliability="상", basis="연결", unit="원",
                      disclosed="20260310", stock_code="005930", stock_name="삼성전자")


def test_eok_tables_found_by_title_give_products_exports_and_overseas_sales_with_their_basis(tmp_path):
    api = samsung_api()

    segments, problems, failed = segment_sales(samsung_filing(tmp_path), 2025, api)

    assert (problems, failed) == ([], [])
    got = {(r["항목"], r["기준일"][:4]): (r["값"], r["단위"], r["기준"]) for _, r in segments.iterrows()}
    assert got[("품목 매출(스마트폰 등, 합계)", "2025")] == (40, "억원", "연결")
    assert got[("품목 매출(합계, 합계)", "2024")] == (80, "억원", "연결")
    assert got[("지역별 매출(수출, 미주)", "2025")] == (90, "억원", "별도")
    assert got[("지역 외부매출(미주)", "2024")] == (6000, "백만원", "연결")


def test_eok_region_table_that_does_not_add_up_or_hides_its_basis_is_flagged(tmp_path):
    api = samsung_api()
    for filing in ({"exports": (91, 80)}, {"footnote": "내수ㆍ수출 매출 현황입니다"}):
        segments, problems, failed = segment_sales(samsung_filing(tmp_path, **filing), 2025, api)
        regional = segments[segments["항목"].str.startswith("지역별 매출(")]
        assert problems and set(regional["상태"]) == {c.REVIEW}
        assert [f["제목"] for f in failed] == ["II-4 주요 지역별 매출 현황 표"]


def test_a_segment_table_with_a_text_row_is_flagged_instead_of_stopping_the_bundle(tmp_path):
    # LG Chem 2025 shape: a sentence row sits between number rows of a table whose header names products
    path = tmp_path / "doc.xml"
    path.write_text("""<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><TABLE-GROUP ACLASS="{XBRL}NT_C_D871100">
<TABLE><TR><TD>당기</TD><TD>(단위 : 원)</TD></TR></TABLE>
<TABLE>
<TR><TD></TD><TD>제품과 용역</TD><TD>라면</TD><TD>합계</TD></TR>
<TR><TD>매출</TD><TD>매출</TD><TD>100,000,400</TD><TD>100,000,400</TD></TR>
<TR><TD>매출</TD><TD>설명</TD><TD>연결회사의 외부고객으로부터의 수익입니다</TD><TD>연결회사의 외부고객으로부터의 수익입니다</TD></TR>
</TABLE>
</TABLE-GROUP></DOCUMENT>""", encoding="utf-8")

    segments, problems, failed = segment_sales(load_document(path), 2025, api_rows())

    assert set(segments["상태"]) == {c.REVIEW}
    assert any("숫자가 아닌 칸이 있어 칸 합을 못 맞춤" in p for p in problems)
    assert failed[0]["제목"] == "연결 주석 영업부문 표 (당기, 품목)"


def test_a_description_sentence_naming_products_does_not_make_a_segment_table_a_product_table(tmp_path):
    # LG Chem 2025: business segments as columns, a header sentence mentions 제품
    path = tmp_path / "doc.xml"
    path.write_text("""<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><TABLE-GROUP ACLASS="{XBRL}NT_C_D871100">
<TABLE><TR><TD>당기</TD><TD>(단위 : 원)</TD></TR></TABLE>
<TABLE>
<TR><TD></TD><TD></TD><TD>석유화학</TD><TD>첨단소재</TD><TD>합계</TD></TR>
<TR><TD>각 보고부문이 수익을 창출하는 제품과 용역의 유형에 대한 기술</TD><TD></TD><TD>ABS, PC 등</TD><TD>양극재 등</TD><TD></TD></TR>
<TR><TD>영업수익</TD><TD>영업수익</TD><TD>60,000,400</TD><TD>40,000,000</TD><TD>100,000,400</TD></TR>
</TABLE>
</TABLE-GROUP></DOCUMENT>""", encoding="utf-8")

    segments, problems, failed = segment_sales(load_document(path), 2025, api_rows())

    assert segments.empty and any("품목·제품별인지 확인 못 함" in p for p in problems)


def test_the_ii4_total_row_is_named_with_총계_or_written_합_계():
    assert [is_total_row(n) for n in ("매출총계", "합 계", "합계", "소계", "라면")] == [True, True, True, False, False]
