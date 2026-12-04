import { LEVELS, ago, fmtTime, minutesLabel } from "../risk";
import type { GaugeView } from "../types";
import ForecastChart from "./ForecastChart";

type Pt = { t: number; v: number };

type Props = {
  gauge: GaugeView;
  observed: Pt[];
  actualAfter?: Pt[];
  issued: number;
  replay: boolean;
  onClose: () => void;
  onAsk: (q: string) => void;
};

export default function GaugePanel({ gauge: g, observed, actualAfter, issued, replay, onClose, onAsk }: Props) {
  const lv = LEVELS[g.level];
  const fc = g.forecast;
  return (
    <section className="panel" aria-labelledby="gauge-title">
      <header className="panel-head">
        <div>
          <p className="eyebrow">{g.river} River · USGS {g.site}</p>
          <h2 id="gauge-title">{g.name}</h2>
        </div>
        <button className="icon-btn" onClick={onClose} aria-label="Close gauge details">×</button>
      </header>

      <div className="status-row">
        <span className="badge" style={{ background: lv.color, color: lv.ink }}>
          <span aria-hidden="true">{lv.shape}</span> {lv.label}
        </span>
        <span className="stage-now">
          {g.stage != null ? `${g.stage.toFixed(1)} ft` : "—"}
          {g.rise1h != null && Math.abs(g.rise1h) >= 0.05 && (
            <small className={g.rise1h > 0 ? "up" : "down"}>
              {g.rise1h > 0 ? " ▲" : " ▼"} {Math.abs(g.rise1h).toFixed(1)} ft/h
            </small>
          )}
        </span>
      </div>

      <p className="explain">{g.explanation}</p>

      <ForecastChart
        observed={observed}
        actualAfter={actualAfter}
        issued={issued}
        forecast={fc}
        thresholdFt={g.thresholdFt}
        thresholdLabel={g.thresholdLabel}
        floodFt={g.floodFt}
      />
      <p className="legend">
        <span className="key obs" /> observed
        <span className="key band" /> likely range (10–90%)
        <span className="key median" /> middle estimate
        {replay && (<><span className="key actual" /> what happened</>)}
      </p>

      {fc && fc.length > 0 ? (
        <table className="fc-table">
          <caption className="sr-only">Forecast by lead time</caption>
          <thead>
            <tr><th scope="col">When</th><th scope="col">Middle</th><th scope="col">Range</th><th scope="col">Chance ≥ {g.thresholdFt?.toFixed(0)} ft</th></tr>
          </thead>
          <tbody>
            {fc.map((f) => (
              <tr key={f.minutes}>
                <th scope="row">{minutesLabel(f.minutes)}</th>
                <td>{f.p50.toFixed(1)} ft</td>
                <td className="muted">{f.p10.toFixed(1)}–{f.p90.toFixed(1)}</td>
                <td>
                  <span className="meter" aria-hidden="true"><span style={{ width: `${Math.round(f.p_action * 100)}%` }} /></span>
                  {Math.round(f.p_action * 100)}%
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <p className="muted">No model forecast for this gauge right now{g.stale ? " — the data is stale." : "."}</p>
      )}

      <dl className="facts">
        <div><dt>{g.thresholdOfficial ? "NWS " : ""}{g.thresholdLabel}</dt><dd>{g.thresholdFt != null ? `${g.thresholdFt} ft` : "not defined"}</dd></div>
        {g.floodFt != null && <div><dt>NWS flood stage</dt><dd>{g.floodFt} ft</dd></div>}
        <div><dt>Reading</dt><dd>{replay ? fmtTime(g.dataTs, true) : `${fmtTime(g.dataTs, true)} (${ago(g.dataTs)})`}</dd></div>
      </dl>
      {!g.thresholdOfficial && (
        <p className="note">The NWS defines no flood stage here; this high-water mark is the gauge's 99th percentile (unofficial).</p>
      )}

      <div className="panel-actions">
        <button className="btn" onClick={() => onAsk(`What's happening at ${g.name}?`)}>Ask about this river</button>
        {g.links && (
          <>
            <a className="btn ghost" href={g.links.usgs} target="_blank" rel="noreferrer">USGS gauge ↗</a>
            {g.links.nwps && <a className="btn ghost" href={g.links.nwps} target="_blank" rel="noreferrer">NWS forecast ↗</a>}
          </>
        )}
      </div>
    </section>
  );
}
