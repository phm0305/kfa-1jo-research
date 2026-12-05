"use client";

// 종목정보 > 공시 (2026-12-04 사용자): DART 공시 목록. 계산은 tribunal/external/disclosures.py
import { useEffect, useState } from "react";
import c from "./company.module.css";

type Item = { date: string; title: string; filer: string; url: string; tags: string[] };
type Res = { company?: string; items: Item[]; total?: number; error?: string };

const PERIODS: [string, string][] = [["1m", "1개월"], ["3m", "3개월"], ["1y", "1년"], ["range", "직접"]];
const kstDay = (back = 0) => new Date(Date.now() + 9 * 3600_000 - back * 86_400_000).toISOString().slice(0, 10);
const KINDS: [string, string][] = [["", "전체"], ["A", "정기공시"], ["B", "주요사항보고"], ["C", "발행공시"], ["D", "지분공시"], ["E", "기타공시"], ["I", "거래소공시"]];

export function DisclosureView({ ticker }: { ticker: string }) {
  const [period, setPeriod] = useState("3m");
  const [kind, setKind] = useState("");
  const [word, setWord] = useState("");
  const [start, setStart] = useState(kstDay(365));
  const [end, setEnd] = useState(kstDay());
  const range = period === "range" ? `${start}|${end}` : "";
  const key = `${ticker}|${period}|${kind}|${range}`;
  const [got, setGot] = useState<{ key: string; res: Res } | null>(null);
  useEffect(() => {
    let dead = false;
    const q = new URLSearchParams({ period, kind, ...(range ? { start: range.split("|")[0], end: range.split("|")[1] } : {}) });
    fetch(`/api/stocks/${ticker}/disclosures?${q}`)
      .then((r) => r.json() as Promise<Res>)
      .catch(() => ({ items: [], error: "공시 목록을 받지 못했습니다." }))
      .then((res) => { if (!dead) setGot({ key: `${ticker}|${period}|${kind}|${range}`, res }); });
    return () => { dead = true; };
  }, [ticker, period, kind, range]);
  const res = got?.key === key ? got.res : null;
  const w = word.replace(/\s+/g, "").toLowerCase();
  const items = (res?.items ?? []).filter((x) => !w || x.title.replace(/\s+/g, "").toLowerCase().includes(w));

  return (
    <section className={c.section}>
      <div className={c.sectionHead}>
        <h3>공시<small>{res && !res.error ? `${w ? `${items.length}건 / ` : ""}${res.items.length}건${res.total && res.total > res.items.length ? ` (전체 ${res.total}건 중 최근)` : ""}, 최신순` : ""}</small></h3>
        <div className={c.filters}>
          <div className={c.segment} role="group" aria-label="기간">
            {PERIODS.map(([k, t]) => <button key={k} type="button" aria-pressed={period === k} onClick={() => setPeriod(k)}>{t}</button>)}
          </div>
          {period === "range" && (
            <span className={c.newsRange}>
              <input type="date" aria-label="시작일" value={start} max={end} onChange={(e) => e.target.value && setStart(e.target.value)} />
              <span aria-hidden>~</span>
              <input type="date" aria-label="종료일" value={end} min={start} max={kstDay()} onChange={(e) => e.target.value && setEnd(e.target.value)} />
            </span>
          )}
        </div>
      </div>
      <div className={c.newsBar}>
        <div className={c.segment} role="group" aria-label="공시 종류">
          {KINDS.map(([k, t]) => <button key={k || "all"} type="button" aria-pressed={kind === k} onClick={() => setKind(k)}>{t}</button>)}
        </div>
        <input className={c.discFind} type="search" value={word} onChange={(e) => setWord(e.target.value)} placeholder="제목에서 찾기" aria-label="공시 제목에서 찾기" />
      </div>
      {!res ? <p className={c.newsEmpty}>공시 목록을 받는 중입니다.</p>
        : res.error ? <p className={c.newsEmpty}>{res.error}</p>
        : items.length === 0 ? <p className={c.newsEmpty}>{w ? "제목에 그 말이 들어간 공시가 없습니다." : "이 기간에 공시가 없습니다."}</p>
        : (
          <ol className={`${c.newsList} ${c.discList}`}>
            {items.map((x) => (
              <li key={x.url}>
                <time dateTime={x.date}>{x.date.slice(2).replaceAll("-", ".")}</time>
                <a href={x.url} target="_blank" rel="noreferrer">{x.title}</a>
                <span className={c.newsSource}>{x.filer !== res.company ? x.filer : ""}</span>
                <small>{x.tags.join(" · ")}</small>
              </li>
            ))}
          </ol>
        )}
    </section>
  );
}
