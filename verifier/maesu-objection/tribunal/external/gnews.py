"""뉴스 검색 (2026-12-04 사용자): 구글 뉴스 검색 RSS. 키가 필요 없다. AI를 쓰지 않는다.

- 검색어는 구글 뉴스 문법을 그대로 쓴다: "정확히", -빼기, A OR B, site:hankyung.com
- 기간: 최근 1일·1주·1개월(when:), 또는 시작일~종료일(after:/before:, 종료일 포함)
- 한 번에 최대 100건(구글이 주는 만큼). 제목·언론사·시각·링크만 쓰고 기사 본문은 받지 않는다
- 같은 검색은 10분 동안 .cache/gnews/ 에 저장한 결과를 쓴다
- 공식 API가 아니라 구글이 형식을 바꾸면 고쳐야 할 수 있다
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import List, Optional

from ..llm import ROOT

CACHE = ROOT / ".cache" / "gnews"
FRESH_SEC = 600
RSS = "https://news.google.com/rss/search"
WEB = "https://news.google.com/search"
KST = timezone(timedelta(hours=9))
WHEN = {"1d": "1d", "7d": "7d", "30d": "30d"}
UA = "Mozilla/5.0"                                   # 이름·연락처는 보내지 않는다


class NewsError(RuntimeError):
    pass


def build_query(q: str, when: str = "", start: str = "", end: str = "") -> str:
    """사용자 검색어 + 기간 문법. start·end 는 YYYY-MM-DD, end 는 그날까지 포함"""
    q = re.sub(r"\s+", " ", (q or "")).strip()
    if not q:
        raise NewsError("검색어를 넣어 주세요.")
    if len(q) > 200:
        raise NewsError("검색어는 200자까지 넣을 수 있습니다.")
    q = re.sub(r"\s*\b(when|after|before):\S+", "", q).strip() or q   # 기간은 아래 칸으로만 정한다
    if start or end:
        try:
            a = date.fromisoformat(start) if start else None
            b = date.fromisoformat(end) if end else None
        except ValueError:
            raise NewsError("날짜는 2026-11-01 처럼 넣어 주세요.") from None
        if a and b and a > b:
            raise NewsError("시작일이 종료일보다 늦습니다.")
        return " ".join([q] + ([f"after:{(a - timedelta(days=1)).isoformat()}"] if a else [])
                        + ([f"before:{(b + timedelta(days=1)).isoformat()}"] if b else []))
    if when in WHEN:
        return f"{q} when:{WHEN[when]}"
    return q


def parse(xml_text: str) -> List[dict]:
    """RSS -> [{title, source, source_url, at(KST 'YYYY-MM-DD HH:MM'), link, related}] 최신순, 같은 제목은 하나만"""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        raise NewsError("구글 뉴스 응답을 읽지 못했습니다.") from None
    out, seen = [], set()
    for it in root.iter("item"):
        src_el = it.find("source")
        source = (src_el.text or "").strip() if src_el is not None else ""
        title = (it.findtext("title") or "").strip()
        if source and title.endswith(f" - {source}"):
            title = title[: -len(source) - 3].strip()
        key = re.sub(r"\W", "", title)
        if not title or key in seen:
            continue
        seen.add(key)
        try:
            utc = parsedate_to_datetime(it.findtext("pubDate") or "")
            at = utc.astimezone(KST)
        except (TypeError, ValueError):
            utc = at = None
        # 기간을 정해 찾으면 구글이 날짜만 주고 시각은 08:00:00 GMT 로 채운다 -> 시각을 모르는 것으로 둔다
        timed = bool(utc) and (utc.hour, utc.minute, utc.second) != (8, 0, 0)
        desc = it.findtext("description") or ""
        out.append({"title": title, "source": source, "source_url": src_el.get("url", "") if src_el is not None else "",
                    "at": at.strftime("%Y-%m-%d %H:%M") if at else "", "timed": timed, "link": (it.findtext("link") or "").strip(),
                    "related": max(0, desc.count("<li>") - 1)})
    out.sort(key=lambda x: x["at"], reverse=True)
    return out


def search(q: str, when: str = "7d", start: str = "", end: str = "", fetch=None) -> dict:
    query = build_query(q, when, start, end)
    params = urllib.parse.urlencode({"q": query, "hl": "ko", "gl": "KR", "ceid": "KR:ko"})
    f = CACHE / f"{hashlib.sha1(query.encode('utf-8')).hexdigest()[:20]}.json"
    real = fetch is None                               # 가짜 응답(테스트)이면 저장 파일을 읽지도 쓰지도 않는다
    if real and f.exists():
        try:
            saved = json.loads(f.read_text(encoding="utf-8"))
            if time.time() - saved.get("ts", 0) < FRESH_SEC:
                return saved["data"]
        except (OSError, ValueError, KeyError):
            pass
    if fetch is None:
        def fetch(url: str) -> str:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            try:
                with urllib.request.urlopen(req, timeout=20) as res:      # noqa: S310 (정해진 주소만)
                    return res.read().decode("utf-8")
            except urllib.error.HTTPError as e:
                raise NewsError(f"구글 뉴스 오류 (HTTP {e.code}). 잠시 뒤 다시 해 주세요.") from None
            except (urllib.error.URLError, TimeoutError):
                raise NewsError("구글 뉴스에 연결하지 못했습니다.") from None
    items = parse(fetch(f"{RSS}?{params}"))
    if start or end:                                   # 구글 기간 문법은 경계가 느슨해 하루씩 넓혀 받고 여기서 정확히 자른다
        items = [x for x in items if x["at"] and (not start or x["at"][:10] >= start) and (not end or x["at"][:10] <= end)]
    data = {"query": query, "items": items, "web": f"{WEB}?{params}",
            "fetched_at": datetime.now(KST).strftime("%Y-%m-%d %H:%M")}
    try:
        if not real:
            return data
        CACHE.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"ts": time.time(), "data": data}, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    return data


def main(argv) -> int:
    """python -m tribunal.external.gnews <검색어> [기간 1d|7d|30d|all] [시작일] [종료일]"""
    q = argv[0] if argv else ""
    try:
        out = search(q, argv[1] if len(argv) > 1 else "7d", argv[2] if len(argv) > 2 else "", argv[3] if len(argv) > 3 else "")
    except NewsError as e:
        out = {"error": str(e), "items": []}
    sys.stdout.write(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
