"use client";

// 리포트 비교 (2026-12-04 사용자): 고른 리포트끼리 작성일 이후 성과를 한 화면에서. 계산은 tribunal/external/performance.py
import { useEffect, useMemo, useRef, useState } from "react";
import type { LibraryEntry } from "@/lib/types";
import c from "./company.module.css";
import { pctTxt, tone, won, type Perf } from "./performance-view";
import s from "./workspace.module.css";

type Item = { id: string; name: string; ticker: string; report_date: string; opinion: string; grade: string; mock: boolean; method: string; perf: Perf | null };
// 선 색은 리포트를 따라간다(고른 순서가 아니라 보관함 순서로 정함). 9번째부터는 회색
const COLORS = ["#287D80", "#FF861C", "#2B6CB0", "#8C5BB5", "#C0392B", "#D6457A", "#B7791F", "#6B7A2F"];   // 비슷한 색이 이웃하지 않게
const day = (a: string, b: string) => Math.round((Date.parse(b) - Date.parse(a)) / 86_400_000);
const short = (d: string) => d.slice(2).replaceAll("-", ".");
const HZ = [1, 3, 6, 12];

/* ───── 겹쳐 보기 그림: 가로 = 작성일 뒤 며칠, 세로 = 작성일 종가 100 (주가) 또는 상대수익 %p (종목 수익률 − 지수 수익률, 표와 같은 계산) ───── */
function OverlayChart({ items, color, mode }: { items: Item[]; color: (id: string) => string; mode: "price" | "rel" }) {
  const wrap = useRef<HTMLDivElement>(null);
  const [W, setW] = useState(720);
  const [hover, setHover] = useState<number | null>(null);
  useEffect(() => {
    const el = wrap.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setW(Math.max(320, Math.floor(e.contentRect.width))));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const lines = items.filter((x) => x.perf?.chart?.length).map((x) => ({
    id: x.id, label: `${x.name} ${short(x.report_date)}`,
    pts: x.perf!.chart.map(([d, sv, kv]) => [day(x.perf!.report_date ?? x.report_date, d), mode === "price" ? sv : kv != null ? sv - kv : null] as [number, number | null])
      .filter((p): p is [number, number] => p[1] != null),
  })).filter((l) => l.pts.length > 1);
  if (!lines.length) return <p className={s.gradeEmpty}>그릴 주가 자료가 없습니다.</p>;
  const H = 260, P = { l: 44, r: 16, t: 14, b: 26 };
  const maxX = Math.max(30, ...lines.map((l) => l.pts[l.pts.length - 1][0]));
  const zero = mode === "price" ? 100 : 0;              // 기준선: 주가는 작성일 종가 100, 상대수익은 0
  const vals = lines.flatMap((l) => l.pts.map((p) => p[1])).concat(zero);
  let lo = Math.min(...vals), hi = Math.max(...vals);
  const pad = (hi - lo) * 0.08 || 5;
  lo -= pad; hi += pad;
  const step = [2, 5, 10, 20, 25, 50, 100].find((v) => (hi - lo) / v <= 6) ?? 100;
  const ticks: number[] = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) ticks.push(v);
  const x = (d: number) => P.l + ((W - P.l - P.r) * d) / maxX;
  const y = (v: number) => P.t + (H - P.t - P.b) * (1 - (v - lo) / (hi - lo));
  const marks = [30, 91, 182, 365].filter((d) => d <= maxX);
  // 그날(휴장이면 직전 거래일) 값. 선이 끝난 뒤(아직 그만큼 지나지 않은 리포트)는 값 없음
  const at = (pts: [number, number][], d: number) => {
    if (d > pts[pts.length - 1][0]) return null;
    let v: [number, number] | null = null;
    for (const p of pts) { if (p[0] <= d) v = p; else break; }
    return v;
  };
  const move = (e: React.MouseEvent<SVGSVGElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    setHover(Math.min(maxX, Math.max(0, Math.round(((e.clientX - r.left - P.l) / (W - P.l - P.r)) * maxX))));
  };
  return (
    <div className={c.chartBox}>
      <div className={c.legend} aria-hidden>
        {lines.map((l) => <span key={l.id} className={c.legendItem}><span className={c.swatchLine} style={{ borderColor: color(l.id) }} />{l.label}</span>)}
      </div>
      <div ref={wrap} style={{ position: "relative" }} onMouseLeave={() => setHover(null)}>
        <svg width={W} height={H} role="img" aria-label="고른 리포트의 작성일 이후 주가 겹쳐 보기" onMouseMove={move}>
          {ticks.map((v) => (
            <g key={v}>
              <line x1={P.l} x2={W - P.r} y1={y(v)} y2={y(v)} stroke={v === zero ? "#9aa1a9" : "#eef0f2"} strokeWidth={v === zero ? 1.2 : 1} />
              <text x={P.l - 8} y={y(v) + 4} textAnchor="end" className={c.axis}>{v}</text>
            </g>
          ))}
          {marks.map((d) => (
            <g key={d}>
              <line x1={x(d)} x2={x(d)} y1={P.t} y2={H - P.b} stroke="#e3e5e8" strokeDasharray="2 3" />
              <text x={x(d)} y={H - 8} textAnchor="middle" className={c.axis}>{d === 30 ? "1개월" : d === 91 ? "3개월" : d === 182 ? "6개월" : "12개월"}</text>
            </g>
          ))}
          <text x={P.l} y={H - 8} className={c.axis}>작성일</text>
          {lines.map((l) => (
            <path key={l.id} fill="none" stroke={color(l.id)} strokeWidth={2} strokeLinejoin="round"
                  d={l.pts.map((p, i) => `${i ? "L" : "M"}${x(p[0]).toFixed(1)},${y(p[1]).toFixed(1)}`).join("")} />
          ))}
          {hover != null && <line x1={x(hover)} x2={x(hover)} y1={P.t} y2={H - P.b} stroke="#c9ccd0" />}
          {hover != null && lines.map((l) => { const p = at(l.pts, hover); return p ? <circle key={l.id} cx={x(p[0])} cy={y(p[1])} r={4} fill="#fff" stroke={color(l.id)} strokeWidth={2} /> : null; })}
        </svg>
        {hover != null && (
          <div className={c.tooltip} style={{ left: Math.min(Math.max(x(hover) - 110, 0), W - 230), width: 220 }}>
            <strong>작성일 뒤 {hover}일</strong>
            {lines.map((l) => { const p = at(l.pts, hover); return (
              <div key={l.id} className={c.tipRow}><span><i style={{ background: color(l.id) }} />{l.label}</span><b className={tone(p ? p[1] - zero : null)}>{p ? pctTxt(p[1] - zero, mode === "price" ? "%" : "%p") : "–"}</b></div>
            ); })}
          </div>
        )}
      </div>
    </div>
  );
}

/* ───── 리포트 표 (리포트 비교·사후 점검 같은 모양, 2026-12-04 사용자): 리포트 | 주가(목표·작성일·현재) | 기간마다 종목·지수·상대수익 ───── */
export type TableRow = { id: string; name: string; report_date: string; mock: boolean; perf: Perf | null };
export function ReportTable({ rows, currentId, color }: { rows: TableRow[]; currentId: string | null; color?: (id: string) => string }) {
  return (
    <div className={c.tableScroll}>
      <table className={`${c.finTable} ${c.afterTable} ${c.cmpTable}`}>
        <thead>
          <tr>
            <th className={c.stick} rowSpan={2}>리포트</th>
            <th colSpan={3} className={c.hzHead}>주가</th>
            {HZ.map((m) => <th key={m} colSpan={3} className={c.hzHead}>{m}개월</th>)}
          </tr>
          <tr>
            <th className={c.hzFirst}>목표</th><th>작성일</th><th>현재</th>
            {HZ.map((m) => ["종목", "지수", "상대수익"].map((k, i) => <th key={`${m}${k}`} className={i === 0 ? c.hzFirst : undefined}>{k}</th>))}
          </tr>
        </thead>
        <tbody>
          {rows.map((x) => {
            const p = x.perf;
            const bg = x.id === currentId ? { background: "var(--rail)" } : undefined;
            return (
              <tr key={x.id} style={bg}>
                <td className={c.stick} style={bg}>
                  {color && <><span className={c.cmpDot} style={{ background: color(x.id) }} aria-hidden /> </>}{x.name} <small className={s.muted}>{short(x.report_date)}{x.mock ? " 시연용" : ""}</small>
                </td>
                <td className={c.hzFirst}>{won(p?.target ?? null)}</td>
                <td>{won(p?.base?.close ?? null)}</td>
                <td title={p?.latest ? `${p.latest.date} 종가` : undefined}>{p?.latest ? won(p.latest.close) : "–"}</td>
                {HZ.map((m) => {
                  const h = p?.horizons?.find((z) => z.months === m);
                  if (h?.status !== "ok") return <td key={m} colSpan={3} className={`${c.hzFirst} ${c.hzEmpty}`}>{p?.error || h?.status === "자료 없음" ? "자료 없음" : "미도래"}</td>;
                  return [
                    <td key={`${m}s`} className={`${c.hzFirst} ${tone(h.ret) ?? ""}`} title={`기준일 ${h.date} 종가 ${won(h.close)}`}>{pctTxt(h.ret)}</td>,
                    <td key={`${m}k`} className={tone(h.kospi_ret)} title={`기준일 ${h.date}`}>{pctTxt(h.kospi_ret)}</td>,
                    <td key={`${m}e`} className={tone(h.excess)} style={{ fontWeight: 700 }} title={`기준일 ${h.date} 종가 ${won(h.close)}`}>{pctTxt(h.excess, "%p")}</td>,
                  ];
                })}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export function CompareView({ entries, currentId, saved, onSaved }: {
  entries: LibraryEntry[]; currentId: string | null;
  saved: string[] | null; onSaved: (ids: string[]) => void;   // 고른 리포트는 바깥(Workspace)이 기억한다: 다른 화면에 다녀와도 그대로 (2026-12-04 사용자)
}) {
  const done = useMemo(() => entries.filter((e) => e.state === "done"), [entries]);
  const groups = useMemo(() => {
    const m = new Map<string, { key: string; name: string; items: LibraryEntry[] }>();
    for (const e of done) {
      const k = e.ticker ?? e.id;
      const g = m.get(k) ?? { key: k, name: e.company ?? e.fileName, items: [] };
      g.items.push(e);
      m.set(k, g);
    }
    return [...m.values()].map((g) => ({ ...g, items: [...g.items].sort((a, b) => (a.reportDate ?? "").localeCompare(b.reportDate ?? "")) }));
  }, [done]);
  const cur = done.find((e) => e.id === currentId);
  const sameStock = (t?: string) => done.filter((e) => (t ? e.ticker === t : e.id === currentId)).map((e) => e.id);
  const picked = (saved ?? sameStock(cur?.ticker)).filter((id) => done.some((e) => e.id === id));   // 처음에는 지금 보는 리포트의 종목 전체
  const setPicked = (next: string[] | ((p: string[]) => string[])) => onSaved(typeof next === "function" ? next(picked) : next);
  const [mode, setMode] = useState<"price" | "rel">("price");
  const key = [...picked].sort().join(",");
  const [got, setGot] = useState<{ key: string; items: Item[]; error?: string } | null>(null);
  useEffect(() => {
    if (!key) return;
    let dead = false;
    const t = setTimeout(() => {
      fetch(`/api/compare?ids=${encodeURIComponent(key)}`).then((r) => r.json())
        .then((d: { items: Item[]; error?: string }) => { if (!dead) setGot({ key, items: d.items ?? [], error: d.error }); })
        .catch(() => { if (!dead) setGot({ key, items: [], error: "비교 자료를 만들지 못했습니다." }); });
    }, 300);
    return () => { dead = true; clearTimeout(t); };
  }, [key]);
  const items = got?.key === key ? got.items : null;
  const order = useMemo(() => new Map(done.map((e, i) => [e.id, i])), [done]);
  const color = (id: string) => COLORS[order.get(id) ?? 0] ?? "#9AA1A9";
  const toggle = (ids: string[], on: boolean) => setPicked((p) => (on ? [...new Set([...p, ...ids])] : p.filter((x) => !ids.includes(x))));

  return (
    <div className={s.grading}>
      <div className={s.journalHead}>
        <h2>리포트 비교</h2>
        <span className={s.muted} style={{ fontSize: 12.5 }}>{picked.length}건 고름</span>
      </div>

      <section aria-labelledby="cp-pick" className={s.gradeSection}>
        <div className={s.sectionHead}>
          <h3 id="cp-pick">비교할 리포트</h3>
          <span className={c.cmpQuick}>
            {cur?.ticker && <button type="button" onClick={() => setPicked(sameStock(cur.ticker))}>이 종목 전체</button>}
            <button type="button" onClick={() => setPicked(done.map((e) => e.id))}>전체</button>
            <button type="button" onClick={() => setPicked([])}>지우기</button>
          </span>
        </div>
        <div className={c.cmpPick}>
          {groups.map((g) => {
            const ids = g.items.map((e) => e.id);
            const all = ids.every((i) => picked.includes(i)), some = ids.some((i) => picked.includes(i));
            return (
              <div key={g.key} className={c.cmpGroup}>
                <label className={c.cmpGroupName}>
                  <input type="checkbox" checked={all} ref={(el) => { if (el) el.indeterminate = some && !all; }} onChange={(e) => toggle(ids, e.target.checked)} />
                  {g.name}
                </label>
                {g.items.map((e) => (
                  <label key={e.id} className={c.cmpChip} title={`${e.reportDate ? `${e.reportDate} 작성 · ` : ""}${e.title ?? e.fileName}`}>
                    <input type="checkbox" checked={picked.includes(e.id)} onChange={(ev) => toggle([e.id], ev.target.checked)} />
                    <span className={c.cmpDot} style={{ background: color(e.id) }} aria-hidden />
                    <span className={c.cmpChipText}>{e.title ?? e.fileName}</span>{e.mock ? <small className={s.muted}>시연용</small> : null}
                  </label>
                ))}
              </div>
            );
          })}
        </div>
      </section>

      {!picked.length ? <p className={s.gradeEmpty}>비교할 리포트를 고르세요.</p>
        : !items ? <p className={s.gradeEmpty}>작성일 이후 주가로 성과를 계산하는 중입니다.</p>
        : got?.error ? <p className={s.gradeEmpty}>{got.error}</p> : (
          <>
            <section aria-labelledby="cp-chart" className={s.gradeSection}>
              <div className={s.sectionHead}>
                <h3 id="cp-chart">작성일 이후 주가 <small>{mode === "price" ? "작성일 종가를 100으로 놓고 비교" : "종목 수익률 − 지수 수익률, 작성일 = 0"}</small></h3>
                <div className={c.segment} role="group" aria-label="세로축">
                  <button type="button" aria-pressed={mode === "price"} onClick={() => setMode("price")}>주가</button>
                  <button type="button" aria-pressed={mode === "rel"} onClick={() => setMode("rel")}>상대수익</button>
                </div>
              </div>
              <OverlayChart items={items} color={color} mode={mode} />
            </section>

            <section aria-labelledby="cp-table" className={s.gradeSection}>
              <div className={s.sectionHead}>
                <h3 id="cp-table">비교 표</h3>
              </div>
              <ReportTable rows={items} currentId={currentId} color={color} />
            </section>

            <p className={s.muted} style={{ margin: 0, fontSize: 12, lineHeight: 1.7 }}>
              출처: 토스증권, KRX
            </p>
          </>
        )}
    </div>
  );
}
