"""교육·시연용 가상 리포트 PDF를 만든다. 실존 기업·증권사와 무관하며 모든 숫자는 지어낸 값이다.

도구가 잡아낼 만한 약점을 일부러 심어 두었다.
- 2쪽 '수율 약 40% 달성 목표'를 4쪽에서 '수율 40% 개선'으로 바꿔 원가 계산에 씀 (뜻이 다른 숫자의 혼용)
- 5쪽 목표주가 계산표: 다시 계산하면 62,500원, 표기 63,000원 (1,000원 단위 반올림이라 숫자 검증은 통과)
- 신공장 가동 시점이 2쪽(3분기)과 4쪽(4분기)에서 다름
- 과거 평균 PBR을 미래 추정 BPS에 적용, 근거 없는 '확실하다'·'철회됐다' 같은 단정 표현
- 6쪽 '배당이 시장보다 두 배 빠르게 늘었다'는 일회성 특별배당(옛 공장 부지 매각이익)이 섞인 성장률에 기댐 (특별배당을 빼면 시장과 비슷)

모양 (2026-11-27): 증권사 기업분석 리포트처럼 머리글(회사명·쪽 제목·Company Report), 왼쪽 소제목 칸 + 오른쪽 본문,
줄이 있는 표. 본문 글(문장·숫자)은 바꾸지 않는다 — 미리 만든 데모 분석 결과가 원문 글자로 판정 위치를 찾기 때문.

글꼴: Noto Sans KR(OFL, 무료 공개) 보통·굵게 고정 굵기 TTF 를 PDF 안에 넣는다. 파일 위치는 환경변수
DEMO_FONT_DIR (NotoSansKR-Regular.ttf, NotoSansKR-Bold.ttf). 없으면 PyMuPDF 내장 한글 글꼴(글꼴을 넣지 않음)로 만든다.

실행: python demo/make_sample_report.py  ->  demo/sample_report.pdf
"""
import os
from pathlib import Path

import pymupdf

OUT = Path(__file__).resolve().parent / "sample_report.pdf"
NOTICE = "교육·시연용 가상 리포트입니다. 실존 기업·증권사와 무관하며 모든 숫자는 지어낸 값입니다."
COMPANY, CODE = "한빛소재(가상)", "000000"

# 쪽마다 (머리글 쪽 제목, [(종류, 글, 왼쪽 소제목)]). 종류: h1 큰 제목, h2 소제목, p 문단, t 표 한 줄(칸은 | 로 나눔)
PAGES = [
    ("Company Brief", [
        ("h1", "한빛소재(가상) 000000", ""),
        ("p", "투자의견 매수 | 목표주가 63,000원 | 현재주가 42,000원 | 작성일 2026년 3월 10일", ""),
        ("h2", "새 공장이 여는 고부가 필름의 시대", ""),
        ("p", "목표주가 63,000원은 2027년 예상 BPS에 2018년 평균 PBR 1.8배를 적용해 산출했다. 현재주가 42,000원 대비 상승여력은 50.0%이다.", "목표주가"),
        ("p", "전방 수요 회복으로 2027년 실적 성장은 확실하다. 디스플레이·배터리용 특수 필름 시장은 연 15% 성장할 것으로 본다.", "실적 전망"),
        ("p", "2027년 매출액은 2,400십억 원, 영업이익은 264십억 원으로 영업이익률(OPM)은 2026년 6.5%에서 2027년 11.0%로 오른다. 당기순이익은 198십억 원이다.", "이익 추정"),
        ("p", "신공장 가동 이후 배당성향을 20%까지 높일 계획이다. 폭발적인 이익 성장은 이제 시작이다.", "주주 환원"),
    ]),
    ("투자포인트", [
        ("h2", "1. 신공장 개요", ""),
        ("p", "한빛소재는 디스플레이와 배터리에 쓰이는 특수 필름을 만든다. 신공장의 생산능력은 연 1억 제곱미터로 기존 공장의 두 배이다.", "생산능력"),
        ("p", "신공장은 2026년 3분기 가동을 시작한다.", "가동 시점"),
        ("p", "회사는 신공정 도입으로 수율 약 40% 달성을 목표로 한다고 밝혔다. 신공정은 필름을 얇게 펴는 단계의 불량을 줄이는 방식이다.", "신공정"),
        ("p", "신공장에서는 고부가 제품의 생산 비중을 높일 계획이다.", "제품 구성"),
    ]),
    ("산업·재무", [
        ("h2", "2. 산업 전망", ""),
        ("p", "업계 조사기관들은 같은 시장의 성장률을 연 8~10% 수준으로 전망한다.", "시장 성장"),
        ("p", "경쟁사 증설 계획은 사실상 철회됐다. 따라서 공급 과잉 우려는 크지 않다.", "경쟁 구도"),
        ("h2", "3. 재무 구조", ""),
        ("p", "차입금이 늘었지만 신공장 가동 후 현금흐름으로 충분히 상환할 수 있다.", "상환 능력"),
        ("p", "차입금은 0.6조 원, 부채비율은 145%이다. 주요 고객사로부터 받은 선수금이 2,000억 원 이상이어서 단기 자금 부담은 크지 않다. 올해 남은 투자 집행액은 0.3조 원, 현금성 자산은 0.2조 원이다.", "자금 현황"),
    ]),
    ("실적 추정", [
        ("h2", "4. 실적 추정", ""),
        ("p", "신공장의 수율 개선 효과를 보수적으로 절반만 반영하더라도 2027년 영업이익률은 11%를 넘어선다. 원가 절감과 고부가 제품 비중 확대가 동시에 일어나기 때문이다.", "이익률"),
        ("p", "신공장 수율 40% 개선 가운데 절반인 20%만 원가 계산에 반영했다. 원재료비가 매출액의 60%이므로 원가 절감 효과는 매출액 대비 12.0%이다.", "원가 절감"),
        ("p", "고부가 제품 매출 비중은 2026년 24.0%에서 2027년 38.5%로 14.5%p 높아진다.", "제품 믹스"),
        ("p", "신공장은 2026년 4분기부터 본격 가동된다.", "가동 시점"),
        ("h2", "추정 손익계산서 (단위: 십억 원, %)", ""),
        ("t", "구분|2022|2023|2024|2025|2026E|2027E|2028E", ""),
        ("t", "매출액|1,650|1,720|1,580|1,690|1,860|2,400|2,610", ""),
        ("t", "영업이익|132|120|71|85|121|264|287", ""),
        ("t", "영업이익률|8.0|7.0|4.5|5.0|6.5|11.0|11.0", ""),
        ("t", "ROE|12.1|10.4|5.2|6.3|8.8|18.9|17.5", ""),
    ]),
    ("Valuation", [
        ("h2", "5. 밸류에이션", ""),
        ("h2", "목표주가 산출 (단위: 십억 원, 원, 배)", ""),
        ("t", "2027E 지배지분 기말자본|1,050", ""),
        ("t", "유통주식수|30,000,000", ""),
        ("t", "2027E BPS|35,000", ""),
        ("t", "Target PBR|1.8", ""),
        ("t", "2027E ROE|18.9%", ""),
        ("t", "(-) 순차입금 조정|15", ""),
        ("t", "목표주가|63,000", ""),
        ("t", "현재주가|42,000", ""),
        ("t", "상승여력|50.0%", ""),
        ("t", "2027E DPS|1,320", ""),
        ("t", "2027E 배당성향|20%", ""),
        ("p", "Target PBR 1.8배는 2018년 평균 PBR이다. 2018년은 2027년과 마찬가지로 대규모 증설 직후였고 ROE가 18% 안팎이었다. 2017~2019년 평균 PBR은 1.6배였다.", "Target PBR"),
    ]),
    ("투자포인트", [
        ("h2", "투자포인트 3: 빠르게 커지고, 단단하게 지켜지는 배당", ""),
        ("h2", "① 배당 성장: 시장보다 빠르게 늘어난 배당", ""),
        ("p", "원재료 가격과 설비투자 부담이 커지면서 소재 업체의 배당 여력은 회사마다 크게 갈리고 있다. 증설 투자가 몰린 해에는 배당할 수 있는 현금이 줄어든다. 실제로 2025년 국내 필름 소재 상장사 5곳 가운데 두 곳은 결산배당을 하지 않았다. 이런 환경에서도 동사는 배당을 해마다 늘려 왔고, 앞으로 늘어날 여지도 가장 크다.", "업계 상황"),
        ("p", "동사의 배당은 시장보다 두 배 빠르게 늘었다. 2022~2025년 동사의 배당총액은 52억 원에서 90억 원으로 연평균 20.1% 늘어난 반면, 같은 기간 상장사 전체의 연간 현금배당은 연평균 10.1% 늘었다. 동사는 2025년에만 주당배당금이 25% 늘어 300원이 됐다.", "시장의 2배 속도"),
        ("p", "배당성향의 상승은 이제 시작 단계다. 동사의 연결 배당성향은 2021년 9.5%에서 2025년 14.2%로 4년간 4.7%p 올랐다. 회사는 주당배당금을 영업이익 성장률 이상으로 늘려 2027년까지 배당성향 20%를 달성하겠다는 계획을 밝혔다. 이익이 늘어나는 만큼에 배당성향 상향분까지 더해져, 동사의 배당은 이익보다 빠르게 커진다.", "높아지는 환원율"),
        ("p", "2026년에는 신공장 가동에 따른 이익 증가와 견조한 영업현금흐름을 바탕으로 주당배당금이 늘어날 전망이다. 배당성향 20% 목표도 추가 성장의 근거다.", "배당 확대 기대"),
        ("p", "2025년 배당총액 90억 원에는 옛 공장 부지 매각이익을 재원으로 한 특별배당 20억 원이 포함됐다.", "주"),
    ]),
]

W, H, M = 595, 842, 48           # A4, 여백
LABEL_W = 92                     # 왼쪽 소제목 칸
BLUE, INK, GRAY, LINE, BAND = (0.09, 0.33, 0.69), (0.1, 0.1, 0.12), (0.45, 0.45, 0.48), (0.78, 0.8, 0.84), (0.94, 0.95, 0.97)


def _fonts():
    d = os.environ.get("DEMO_FONT_DIR", "")
    reg, bold = Path(d, "NotoSansKR-Regular.ttf"), Path(d, "NotoSansKR-Bold.ttf")
    if d and reg.exists() and bold.exists():
        return {"R": ("noto", str(reg)), "B": ("notob", str(bold))}
    return {"R": ("korea", None), "B": ("korea", None)}       # 글꼴 파일이 없으면 내장 한글 글꼴


def build(out: Path = OUT) -> Path:
    F = _fonts()
    meas = {k: (pymupdf.Font(fontfile=p) if p else pymupdf.Font("korea")) for k, (_, p) in F.items()}

    def text(page, xy, s, size, w="R", color=INK):
        name, path = F[w]
        page.insert_text(xy, s, fontname=name, fontfile=path, fontsize=size, color=color)

    def right(page, x, y, s, size, w="R", color=INK):
        text(page, (x - meas[w].text_length(s, size), y), s, size, w, color)

    def box(page, rect, s, size, w="R", color=INK, align=0, lh=1.55):
        name, path = F[w]
        return page.insert_textbox(rect, s, fontname=name, fontfile=path, fontsize=size, color=color, align=align, lineheight=lh)

    def height(s, size, width, w="R", lh=1.55):
        # 줄바꿈을 흉내 내 높이를 잰다 (빈 쪽에 한 번 넣어 본다)
        tmp = pymupdf.open().new_page(width=W, height=H)
        name, path = F[w]
        left = tmp.insert_textbox(pymupdf.Rect(0, 0, width, H), s, fontname=name, fontfile=path, fontsize=size, lineheight=lh)
        return H - left

    doc = pymupdf.open()
    for n, (title, items) in enumerate(PAGES, 1):
        page = doc.new_page(width=W, height=H)
        # 머리글: 파란 회사명 + 쪽 제목, 오른쪽 Company Report, 아래 줄
        text(page, (M, M + 14), COMPANY, 15, "B", BLUE)
        text(page, (M + meas["B"].text_length(COMPANY, 15) + 8, M + 14), title, 12.5, "B")
        right(page, W - M, M + 12, f"Company Report  |  {COMPANY.replace('(가상)', '')}({CODE})", 8.5, "R", GRAY)
        page.draw_line((M, M + 24), (W - M, M + 24), color=LINE, width=0.8)
        # 바닥글
        page.draw_line((M, H - 44), (W - M, H - 44), color=LINE, width=0.5)
        text(page, (M, H - 30), NOTICE, 7, "R", GRAY)
        right(page, W - M, H - 30, str(n), 8, "R", GRAY)

        y = M + 46
        body_x = M + LABEL_W
        rows = [it for it in items if it[0] == "t"]
        for kind, s, label in items:
            if kind == "h1":
                text(page, (M, y + 20), s, 22, "B")
                y += 36
            elif kind == "h2":
                if n == 1:                                                     # 표지 큰 제목
                    y += 8
                    used = height(s, 19, W - 2 * M, "B", 1.3)
                    box(page, pymupdf.Rect(M, y, W - M, y + used + 4), s, 19, "B", INK, lh=1.3)
                    page.draw_line((M, y + used + 10), (M + 60, y + used + 10), color=BLUE, width=2.2)
                    y += used + 26
                else:
                    page.draw_rect(pymupdf.Rect(M, y + 3, M + 4, y + 15), color=BLUE, fill=BLUE)
                    text(page, (M + 10, y + 13), s, 12, "B")
                    y += 28
            elif kind == "p" and n == 1 and not label:                        # 표지 요약 띠
                page.draw_rect(pymupdf.Rect(M, y, W - M, y + 26), color=None, fill=BAND)
                text(page, (M + 10, y + 17), s, 9.5, "B")
                y += 40
            elif kind == "p":
                used = height(s, 10, W - M - body_x)
                if label:
                    text(page, (M, y + 10.5), label, 9.5, "B", BLUE)
                box(page, pymupdf.Rect(body_x, y, W - M, y + used + 4), s, 10, "R", INK, align=3)
                y += used + 14
            elif kind == "t":
                cells = s.split("|")
                wide = len(cells) > 2
                first = 110 if wide else 210
                x0, x1 = M, (W - M if wide else M + 340)
                i = rows.index((kind, s, label))
                head = wide and i == 0
                key = cells[0] == "목표주가"
                if head or key:
                    page.draw_rect(pymupdf.Rect(x0, y, x1, y + 18), color=None, fill=BAND)
                if head or i == 0:
                    page.draw_line((x0, y), (x1, y), color=INK, width=0.9)
                w = "B" if head or key else "R"
                text(page, (x0 + 6, y + 12.5), cells[0], 9, w, BLUE if key else INK)
                step = (x1 - x0 - first) / max(1, len(cells) - 1)
                for j, c in enumerate(cells[1:]):
                    right(page, x0 + first + (j + 1) * step - 6, y + 12.5, c, 9, w, BLUE if key else INK)
                y += 18
                last = i == len(rows) - 1
                page.draw_line((x0, y), (x1, y), color=INK if last else LINE, width=0.9 if last else 0.4)
                if last:
                    y += 16
    doc.set_metadata({"title": f"{COMPANY} 기업분석 (교육·시연용 가상 리포트)", "author": "데모", "subject": NOTICE})
    doc.subset_fonts()
    doc.save(out, garbage=4, deflate=True)
    return out


if __name__ == "__main__":
    print(build())
