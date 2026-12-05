"use client";

// 뉴스 (2026-12-04 사용자): 구글 뉴스 검색. 검색어·기간을 골라 찾는다. 계산은 tribunal/external/gnews.py
import { useRef, useState } from "react";
import c from "./company.module.css";

type Item = { title: string; source: string; source_url: string; at: string; timed?: boolean; link: string; related: number };
type Res = { query?: string; items: Item[]; web?: string; fetched_at?: string; error?: string };
type When = "1d" | "7d" | "30d" | "all" | "range";

const WHENS: [When, string][] = [["1d", "1일"], ["7d", "1주"], ["30d", "1개월"], ["all", "전체"], ["range", "직접"]];
const RECENT_KEY = "news-recent";

function loadRecent(): string[] {
  try {
    const v = JSON.parse(localStorage.getItem(RECENT_KEY) ?? "[]");
    return Array.isArray(v) ? v.filter((x): x is string => typeof x === "string").slice(0, 8) : [];
  } catch {
    return [];
  }
}
function saveRecent(list: string[]) {
  try { localStorage.setItem(RECENT_KEY, JSON.stringify(list)); } catch { /* 저장 못 해도 검색은 된다 */ }
}

const today = () => new Date(Date.now() + 9 * 3600_000).toISOString().slice(0, 10);   // 한국 날짜
const daysAgo = (n: number) => new Date(Date.now() + 9 * 3600_000 - n * 86_400_000).toISOString().slice(0, 10);
const short = (at: string) => (at.slice(0, 4) === today().slice(0, 4) ? at.slice(5) : at).replace("-", ".").replace("-", ".");

export function NewsView() {
  const [q, setQ] = useState("");
  const [when, setWhen] = useState<When>("7d");
  const [start, setStart] = useState(daysAgo(30));
  const [end, setEnd] = useState(today());
  const [recent, setRecent] = useState<string[]>(() => (typeof window === "undefined" ? [] : loadRecent()));
  const [res, setRes] = useState<Res | null>(null);
  const [busy, setBusy] = useState(false);
  const ask = useRef(0);

  const run = async (text = q, w = when) => {
    const query = text.replace(/\s+/g, " ").trim();
    if (!query) return;
    setQ(query);
    const n = ++ask.current;
    setBusy(true);
    const p = new URLSearchParams({ q: query, when: w === "range" ? "all" : w });
    if (w === "range") { p.set("start", start); p.set("end", end); }
    try {
      const r = await fetch(`/api/news?${p}`);
      const d = (await r.json()) as Res;
      if (n !== ask.current) return;                // 더 늦게 누른 검색이 이긴다
      setRes(d);
      if (!d.error) {
        const next = [query, ...recent.filter((x) => x !== query)].slice(0, 8);
        setRecent(next);
        saveRecent(next);
      }
    } catch {
      if (n === ask.current) setRes({ items: [], error: "뉴스를 받지 못했습니다." });
    } finally {
      if (n === ask.current) setBusy(false);
    }
  };
  const drop = (x: string) => { const next = recent.filter((y) => y !== x); setRecent(next); saveRecent(next); };

  return (
    <div className={c.page}>
      <div className={c.content} style={{ gap: 20 }}>
        <div className={c.sectionHead}><h3>뉴스</h3></div>

        <form className={c.newsForm} role="search" onSubmit={(e) => { e.preventDefault(); void run(); }}>
          <input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="검색어 (예: &quot;삼성생명&quot; CSM)" aria-label="뉴스 검색어" maxLength={200} />
          <button type="submit" className={c.newsGo} disabled={busy || !q.trim()}>{busy ? "찾는 중" : "검색"}</button>
        </form>

        <div className={c.newsBar}>
          <div className={c.segment} role="group" aria-label="기간">
            {WHENS.map(([k, t]) => (
              <button key={k} type="button" aria-pressed={when === k} onClick={() => { setWhen(k); if (q.trim() && k !== "range") void run(q, k); }}>{t}</button>
            ))}
          </div>
          {when === "range" && (
            <span className={c.newsRange}>
              <input type="date" aria-label="시작일" value={start} max={end} onChange={(e) => setStart(e.target.value)} />
              <span aria-hidden>~</span>
              <input type="date" aria-label="종료일" value={end} min={start} max={today()} onChange={(e) => setEnd(e.target.value)} />
            </span>
          )}
          <span className={c.newsHelp}>&quot;정확히&quot; · -빼기 · A OR B · site:언론사주소</span>
        </div>

        {recent.length > 0 && (
          <div className={c.newsRecent} aria-label="최근 검색">
            <span>최근 검색</span>
            {recent.map((x) => (
              <span key={x} className={c.newsChip}>
                <button type="button" onClick={() => void run(x)}>{x}</button>
                <button type="button" aria-label={`${x} 지우기`} className={c.newsChipX} onClick={() => drop(x)}>×</button>
              </span>
            ))}
          </div>
        )}

        {res && (
          <section className={c.section} aria-live="polite">
            <div className={c.sectionHead}>
              <h3>{res.error ? "검색 결과" : `검색 결과 ${res.items.length}건`}<small>{res.fetched_at ? `${res.fetched_at} 기준, 최신순, 최대 100건` : ""}</small></h3>
              {res.web && <a className={c.newsWeb} href={res.web} target="_blank" rel="noreferrer">구글 뉴스에서 보기</a>}
            </div>
            {res.error ? <p className={c.newsEmpty}>{res.error}</p>
              : res.items.length === 0 ? <p className={c.newsEmpty}>이 기간에 맞는 기사가 없습니다.</p>
              : (
                <ol className={c.newsList}>
                  {res.items.map((x) => (
                    <li key={x.link}>
                      <time dateTime={x.timed === false ? x.at.slice(0, 10) : x.at.replace(" ", "T")}>{short(x.timed === false ? x.at.slice(0, 10) : x.at)}</time>
                      <span className={c.newsSource}>{x.source}</span>
                      <a href={x.link} target="_blank" rel="noreferrer">{x.title}</a>
                      {x.related > 0 && <small>관련 기사 {x.related}</small>}
                    </li>
                  ))}
                </ol>
              )}
          </section>
        )}

        <p className={c.source}>출처: 구글 뉴스</p>
      </div>
    </div>
  );
}
