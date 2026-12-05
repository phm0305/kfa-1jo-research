"use client";

// 채점 탭 > 리포트 성과 (2026-12-03): 작성일 이후 실제 주가로 의견·목표주가가 맞았는지. 계산은 tribunal/external/performance.py
import { useEffect, useRef, useState } from "react";
import { ReportTable } from "./compare-view";
import c from "./company.module.css";
import { TONE } from "./tone";
import s from "./workspace.module.css";

export type Horizon = {
  months: number; due: string; status: string; date?: string; close?: number;
  ret?: number; kospi_ret?: number; excess?: number; hit?: boolean | null;
};
export type Perf = {
  error?: string; opinion: string; target: number | null; report_price: number | null; report_date?: string;
  base?: { date: string; close: number; kospi: number }; last_date?: string; latest?: { date: string; close: number }; horizons: Horizon[];
  reach?: { status: string; date?: string; days?: number; best?: number; gap?: number; up?: boolean; why?: string };
  chart: [string, number, number | null][]; target_index?: number; source?: string; bench?: string; bench_source?: string; demo?: boolean;
};
export type Summary = {
  n: number; by: { months: number; n: number; hits: number; judged: number; avg_excess: number | null }[];
  reach_n: number; reached: number; warn: boolean; sample_min: number;
};
export type PerfData = {
  current: Perf & { name: string };
  history: { id: string; report_date?: string; opinion?: string; target_price?: string; grade: string; mock: boolean; perf: Perf | null }[];
  summary: { stock?: Summary; all?: Summary };
};

/* ───── 내 판단 (2026-12-04 사용자): '나의 판단 기록'에서 마지막으로 저장한 검증 전·후 판단을 결과와 맞춰 본다 ───── */
type Act = "매수" | "보유" | "매도";
type Judgment = { before: Act | null; after: Act | null };
const ACTS = new Set(["매수", "보유", "매도"]);
/** 판단 기록은 이 브라우저에만 있다 (Workspace 의 journal:<리포트 id>). 저장한 판단이 없으면 null */
export function judgmentOf(id: string): Judgment | null {
  try {
    const h = JSON.parse(localStorage.getItem(`journal:${id}`) ?? "null")?.history?.[0];
    if (!h) return null;
    const after = ACTS.has(h.action) ? (h.action as Act) : null;
    const before = ACTS.has(h.before) ? (h.before as Act) : null;
    return after || before ? { before, after } : null;
  } catch {
    return null;
  }
}

export const won = (v?: number | null) => (v == null ? "–" : `${Math.round(v).toLocaleString("ko-KR")}원`);
const sign = (v: number) => (v > 0 ? "+" : "");
export const pctTxt = (v?: number | null, unit = "%") => (v == null ? "–" : `${sign(v)}${v.toFixed(1)}${unit}`);
export const tone = (v?: number | null) => (v == null || v === 0 ? undefined : v > 0 ? c.pos : c.neg);




/* ───── 작성일 종가를 100 으로 놓은 종목·지수 선, 목표주가 선 ───── */
const STOCK = "#287D80";
const KOSPI = "#FF861C";      // 시장 지수 (종목 청록과 잘 갈리는 주황)
const TARGET = "#5C626B";     // 목표주가 점선 (짙은 회색)
const PAD = { l: 44, r: 16, t: 14, b: 26 };

function PerfChart({ p, name }: { p: Perf; name: string }) {
  const bench = p.bench ?? "KOSPI";
  const wrap = useRef<HTMLDivElement>(null);
  const [W, setW] = useState(720);
  const [hover, setHover] = useState<number | null>(null);
  useEffect(() => {
    const el = wrap.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setW(Math.max(300, Math.floor(e.contentRect.width))));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const pts = p.chart;
  if (pts.length < 2) return null;
  const H = 240;
  const vals = pts.flatMap(([, a, b]) => (b == null ? [a] : [a, b])).concat(p.target_index ? [p.target_index] : [], [100]);
  let lo = Math.min(...vals), hi = Math.max(...vals);
  const padV = (hi - lo) * 0.08 || 5;
  lo -= padV; hi += padV;
  const step = [2, 5, 10, 20, 25, 50, 100].find((x) => (hi - lo) / x <= 6) ?? 100;
  const ticks: number[] = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) ticks.push(v);
  const x = (i: number) => PAD.l + ((W - PAD.l - PAD.r) * i) / (pts.length - 1);
  const y = (v: number) => PAD.t + (H - PAD.t - PAD.b) * (1 - (v - lo) / (hi - lo));
  const path = (k: 1 | 2) => pts.reduce((d, pt, i) => (pt[k] == null ? d : `${d}${d ? "L" : "M"}${x(i).toFixed(1)},${y(pt[k] as number).toFixed(1)}`), "");
  const due = p.horizons.filter((h) => h.status === "ok" && h.date).map((h) => ({ m: h.months, i: pts.findIndex((pt) => pt[0] === h.date) })).filter((d) => d.i >= 0);
  const months = pts.map((pt, i) => (i === 0 || pt[0].slice(0, 7) !== pts[i - 1][0].slice(0, 7) ? i : -1)).filter((i) => i >= 0);
  const every = Math.max(1, Math.ceil(months.length / Math.max(1, Math.floor((W - PAD.l) / 64))));
  const move = (e: React.MouseEvent<SVGSVGElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const i = Math.round(((e.clientX - r.left - PAD.l) / (W - PAD.l - PAD.r)) * (pts.length - 1));
    setHover(Math.min(pts.length - 1, Math.max(0, i)));
  };
  const hp = hover != null ? pts[hover] : null;

  return (
    <div className={c.chartBox}>
      <div className={c.legend} aria-hidden>
        <span className={c.legendItem}><span className={c.swatchLine} style={{ borderColor: STOCK }} />{name}</span>
        <span className={c.legendItem}><span className={c.swatchLine} style={{ borderColor: KOSPI }} />{bench}</span>
        {p.target_index && <span className={c.legendItem}><span className={c.swatchLine} style={{ borderColor: TARGET, borderTopStyle: "dashed" }} />목표주가</span>}
      </div>
      <div ref={wrap} style={{ position: "relative" }} onMouseLeave={() => setHover(null)}>
        <svg width={W} height={H} role="img" aria-label={`작성일 종가를 100으로 놓고 비교한 ${name}와 ${bench} 추이`} onMouseMove={move}>
          {ticks.map((v) => (
            <g key={v}>
              <line x1={PAD.l} x2={W - PAD.r} y1={y(v)} y2={y(v)} stroke={v === 100 ? "#9aa1a9" : "#eef0f2"} strokeWidth={v === 100 ? 1.2 : 1} />
              <text x={PAD.l - 8} y={y(v) + 4} textAnchor="end" className={c.axis}>{v}</text>
            </g>
          ))}
          {due.map((d) => (
            <g key={d.m}>
              <line x1={x(d.i)} x2={x(d.i)} y1={PAD.t} y2={H - PAD.b} stroke="#e3e5e8" strokeDasharray="2 3" />
              <text x={x(d.i) + 4} y={PAD.t + 10} className={c.axis}>{d.m}개월</text>
            </g>
          ))}
          {p.target_index && (
            <line x1={PAD.l} x2={W - PAD.r} y1={y(p.target_index)} y2={y(p.target_index)} stroke={TARGET} strokeWidth={1.5} strokeDasharray="5 3" />
          )}
          <path d={path(2)} fill="none" stroke={KOSPI} strokeWidth={2} strokeLinejoin="round" />
          <path d={path(1)} fill="none" stroke={STOCK} strokeWidth={2} strokeLinejoin="round" />
          {months.map((i, k) => k % every === 0 && (
            <text key={i} x={x(i)} y={H - 8} textAnchor={i === 0 ? "start" : "middle"} className={c.axis}>{pts[i][0].slice(2, 7).replace("-", ".")}</text>
          ))}
          {hover != null && hp && (
            <g>
              <line x1={x(hover)} x2={x(hover)} y1={PAD.t} y2={H - PAD.b} stroke="#c9ccd0" />
              <circle cx={x(hover)} cy={y(hp[1])} r={4} fill="#fff" stroke={STOCK} strokeWidth={2} />
              {hp[2] != null && <circle cx={x(hover)} cy={y(hp[2])} r={4} fill="#fff" stroke={KOSPI} strokeWidth={2} />}
            </g>
          )}
        </svg>
        {hover != null && hp && (
          <div className={c.tooltip} style={{ left: Math.min(Math.max(x(hover) - 95, 0), W - 195) }}>
            <strong>{hp[0]}</strong>
            <div className={c.tipRow}><span><i style={{ background: STOCK }} />{name}</span><b className={tone(hp[1] - 100)}>{pctTxt(hp[1] - 100)}</b></div>
            {hp[2] != null && <div className={c.tipRow}><span><i style={{ background: KOSPI }} />{bench}</span><b className={tone(hp[2] - 100)}>{pctTxt(hp[2] - 100)}</b></div>}
            {hp[2] != null && <div className={c.tipRow}><span>상대수익</span><b className={tone(hp[1] - hp[2])}>{pctTxt(hp[1] - hp[2], "%p")}</b></div>}
          </div>
        )}
      </div>
    </div>
  );
}

/* ───── 가운데: 이 리포트의 성과, 같은 종목 리포트 이력 ───── */
export function PerformanceView({ reportId, data, error }: { reportId: string; data?: PerfData; error?: string }) {
  if (error) return <p className={s.muted} style={{ padding: "40px 0" }}>{error}</p>;
  if (!data) return <p className={s.muted} style={{ padding: "40px 0" }}>작성일 이후 주가로 성과를 계산하는 중입니다.</p>;
  const p = data.current;
  const mine = judgmentOf(reportId);
  const head = [p.report_date ? `작성일 ${p.report_date}` : "", p.opinion, p.target ? `목표주가 ${won(p.target)}` : "",
                p.base ? `작성일 종가 ${won(p.base.close)}${p.base.date !== p.report_date ? ` (${p.base.date})` : ""}` : ""].filter(Boolean);

  return (
    <div className={s.grading}>
      <div className={s.journalHead}>
        <h2>{p.name} 리포트 성과</h2>
        <span className={s.muted} style={{ fontSize: 12.5 }}>{head.join(" · ")}</span>
      </div>
      {p.demo && <p className={s.demoNote} style={{ margin: 0 }}>데모 종목이라 실제 주가가 없어 가상 주가로 계산했습니다. 지수는 실제 KOSPI입니다.</p>}

      {p.error ? <p className={s.gradeEmpty}>{p.error}</p> : (
        <>
          <section aria-labelledby="pf-chart" className={s.gradeSection}>
            <div className={s.sectionHead}><h3 id="pf-chart">작성일 이후 주가 <small>작성일 종가를 100으로 놓고 비교</small></h3></div>
            <PerfChart p={p} name={p.name || "종목"} />
          </section>
        </>
      )}

      <section aria-labelledby="pf-hist" className={s.gradeSection}>
        <div className={s.sectionHead}>
          <h3 id="pf-hist">기간별 성과 <small>같은 종목 리포트 {data.history.length}건</small></h3>
          {mine && (
            <span className={s.muted} style={{ fontSize: 12.5 }}>
              내 판단: 검증 전 {mine.before ?? "–"} → 검증 후 {mine.after ?? "–"}{mine.before && mine.after && mine.before !== mine.after ? <b style={{ color: TONE.orange.ink }}> (바뀜)</b> : ""}
            </span>
          )}
        </div>
        <ReportTable currentId={reportId}
                     rows={data.history.map((r) => ({ id: r.id, name: p.name, report_date: r.report_date ?? "", mock: r.mock, perf: r.perf }))} />
      </section>

      <p className={s.muted} style={{ margin: 0, fontSize: 12, lineHeight: 1.7 }}>
        출처: 토스증권, KRX
      </p>
    </div>
  );
}

/* ───── 오른쪽: 합계 ───── */
function SummaryBlock({ title, sm }: { title: string; sm?: Summary }) {
  if (!sm) return null;
  return (
    <div className={s.panelBlock} style={{ gap: 8 }}>
      <h2>{title} <span className={s.muted} style={{ fontWeight: 400 }}>{sm.n}건</span></h2>
      <table className={s.scoreTable}>
        <thead><tr><th>기간</th><th>리포트</th><th>평균 상대수익</th></tr></thead>
        <tbody>
          {sm.by.map((b) => (
            <tr key={b.months}>
              <td>{b.months}개월</td>
              <td>{b.n ? `${b.n}건` : "–"}</td>
              <td className={tone(b.avg_excess)}>{pctTxt(b.avg_excess, "%p")}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {sm.reach_n > 0 && <span className={s.muted} style={{ fontSize: 12.5 }}>목표주가 도달: {sm.reach_n}건 중 {sm.reached}건 (도달했거나 12개월이 지난 리포트)</span>}
    </div>
  );
}

export function PerformancePanel({ data }: { data?: PerfData }) {
  if (!data) return null;
  return (
    <div style={{ display: "flex", flexDirection: "column" }}>
      <SummaryBlock title="이 종목 리포트" sm={data.summary.stock} />
      <SummaryBlock title="전체 리포트" sm={data.summary.all} />
    </div>
  );
}
