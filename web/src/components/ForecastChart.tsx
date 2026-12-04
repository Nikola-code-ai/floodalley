import type { HorizonForecast } from "../types";

type Pt = { t: number; v: number };

type Props = {
  observed: Pt[]; // up to "now"
  actualAfter?: Pt[]; // replay only: what really happened after the forecast was issued
  issued: number; // ms epoch of "now"
  forecast: HorizonForecast[] | null;
  thresholdFt: number | null;
  thresholdLabel: string;
  floodFt: number | null;
};

const W = 340;
const H = 190;
const M = { l: 34, r: 8, t: 10, b: 22 };

export default function ForecastChart(p: Props) {
  const fc = p.forecast ?? [];
  const fcPts = fc.map((f) => ({ t: p.issued + f.minutes * 60000, ...f }));
  const xs = [...p.observed.map((o) => o.t), p.issued + 180 * 60000];
  const x0 = Math.min(...xs, p.issued - 6 * 3600000);
  const x1 = Math.max(...xs);
  const vals = [
    ...p.observed.map((o) => o.v),
    ...(p.actualAfter ?? []).map((o) => o.v),
    ...fc.flatMap((f) => [f.p10, f.p90]),
    ...(p.thresholdFt != null ? [p.thresholdFt] : []),
  ];
  if (!vals.length) return <p className="muted">No readings to chart.</p>;
  let y0 = Math.min(...vals);
  let y1 = Math.max(...vals);
  const pad = Math.max((y1 - y0) * 0.12, 0.5);
  y0 = Math.max(0, y0 - pad);
  y1 = y1 + pad;
  const sx = (t: number) => M.l + ((t - x0) / (x1 - x0)) * (W - M.l - M.r);
  const sy = (v: number) => H - M.b - ((v - y0) / (y1 - y0)) * (H - M.t - M.b);
  const line = (pts: Pt[]) =>
    pts.map((q, i) => `${i ? "L" : "M"}${sx(q.t).toFixed(1)},${sy(q.v).toFixed(1)}`).join("");
  const now = p.observed.at(-1);
  const bandTop = now ? [{ t: p.issued, v: now.v }, ...fcPts.map((f) => ({ t: f.t, v: f.p90 }))] : [];
  const bandBot = now ? [{ t: p.issued, v: now.v }, ...fcPts.map((f) => ({ t: f.t, v: f.p10 }))] : [];
  const band = bandTop.length
    ? line(bandTop) + bandBot.reverse().map((q) => `L${sx(q.t).toFixed(1)},${sy(q.v).toFixed(1)}`).join("") + "Z"
    : "";
  const median = now ? line([{ t: p.issued, v: now.v }, ...fcPts.map((f) => ({ t: f.t, v: f.p50 }))]) : "";
  const ticks = niceTicks(y0, y1, 4);
  const hourTicks: number[] = [];
  const tickMs = (x1 - x0 > 14 * 3600000 ? 6 : 3) * 3600000; // ~5 labels whatever the span
  for (let t = Math.ceil(x0 / tickMs) * tickMs; t <= x1; t += tickMs) hourTicks.push(t);

  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="chart" role="img"
      aria-label={`River stage chart: observed and forecast, ${p.thresholdLabel} ${p.thresholdFt ?? "n/a"} ft`}>
      {ticks.map((v) => (
        <g key={v}>
          <line x1={M.l} x2={W - M.r} y1={sy(v)} y2={sy(v)} className="grid" />
          <text x={M.l - 4} y={sy(v) + 3} className="axis" textAnchor="end">{v}</text>
        </g>
      ))}
      {hourTicks.map((t) => (
        <text key={t} x={sx(t)} y={H - 6} className="axis" textAnchor="middle">
          {new Date(t).toLocaleTimeString(undefined, { hour: "numeric", timeZone: "America/Chicago" })}
        </text>
      ))}
      {p.thresholdFt != null && p.thresholdFt <= y1 && (
        <g>
          <line x1={M.l} x2={W - M.r} y1={sy(p.thresholdFt)} y2={sy(p.thresholdFt)} className="thr" />
          <text x={M.l + 3} y={sy(p.thresholdFt) - 3} className="thr-label">{p.thresholdLabel} {p.thresholdFt} ft</text>
        </g>
      )}
      {p.floodFt != null && p.floodFt <= y1 && (
        <g>
          <line x1={M.l} x2={W - M.r} y1={sy(p.floodFt)} y2={sy(p.floodFt)} className="thr flood" />
          <text x={M.l + 3} y={sy(p.floodFt) - 3} className="thr-label flood">flood stage {p.floodFt} ft</text>
        </g>
      )}
      {band && <path d={band} className="band" />}
      {p.actualAfter && p.actualAfter.length > 1 && <path d={line(p.actualAfter)} className="actual" />}
      {p.observed.length > 1 && <path d={line(p.observed)} className="obs" />}
      {median && <path d={median} className="median" />}
      <line x1={sx(p.issued)} x2={sx(p.issued)} y1={M.t} y2={H - M.b} className="now" />
      <text x={sx(p.issued) + 3} y={M.t + 9} className="axis">now</text>
    </svg>
  );
}

function niceTicks(lo: number, hi: number, n: number): number[] {
  const span = hi - lo;
  const step0 = span / n;
  const mag = 10 ** Math.floor(Math.log10(step0));
  const step = [1, 2, 5, 10].map((s) => s * mag).find((s) => s >= step0) ?? mag * 10;
  const out: number[] = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) out.push(+v.toFixed(2));
  return out;
}
