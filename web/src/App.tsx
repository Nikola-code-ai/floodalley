import { useCallback, useEffect, useMemo, useState } from "react";
import Assistant from "./components/Assistant";
import GaugePanel from "./components/GaugePanel";
import MapView from "./components/MapView";
import TimeBar from "./components/TimeBar";
import { LEVELS, LEVEL_ORDER, ago, fmtTime, levelAt } from "./risk";
import type {
  Alert,
  GaugeStatus,
  GaugeView,
  GaugesResponse,
  HorizonForecast,
  ReplayBundle,
  ReplayIndexEntry,
} from "./types";

type Mode = "live" | "replay";
type Pt = { t: number; v: number };

const DISCLAIMER =
  "Experimental student project — not an official warning system. Always follow the National Weather Service and local emergency management. Turn Around, Don't Drown.";

async function getJSON<T>(url: string): Promise<T> {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`${url}: ${r.status}`);
  return (await r.json()) as T;
}

// --- live: API status -> view ------------------------------------------------------------
function liveView(s: GaugeStatus, horizon: number): GaugeView {
  const f = horizon ? s.forecast?.find((x) => x.minutes === horizon) ?? null : null;
  const level = horizon && s.forecast ? levelAt(s.stage_ft, s.threshold_ft, s.flood_ft, f, s.stale) : s.level;
  return {
    site: s.site, name: s.name, river: s.river, lat: s.lat, lon: s.lon,
    stage: s.stage_ft, level, thresholdFt: s.threshold_ft, thresholdLabel: s.threshold_label,
    thresholdOfficial: s.threshold_source === "NWS", floodFt: s.flood_ft, forecast: s.forecast,
    rise1h: s.rise_1h_ft, dataTs: s.data_ts, stale: s.stale, explanation: s.explanation, links: s.links,
  };
}

// --- replay: bundle at time index -> view (same wording rules as the API) -------------------
function explain(stage: number | null, rise: number | null, fc: HorizonForecast[] | null, thr: number, label: string): string {
  if (stage == null) return "No reading from this gauge at this time.";
  const trend = rise == null ? "Trend unknown" : rise >= 1 ? "Rising fast" : rise >= 0.2 ? "Rising" : rise <= -0.2 ? "Falling" : "Steady";
  const head = `${trend} at ${stage.toFixed(1)} ft (${label} ${thr.toFixed(1)} ft).`;
  if (stage >= thr) return `${head} The river is at or above ${label}.`;
  if (!fc) return `${head} No model forecast at this time.`;
  const likely = fc.find((f) => f.p50 >= thr);
  if (likely) return `${head} Likely to reach ${label} in about ${likely.minutes} min.`;
  const could = fc.find((f) => f.p90 >= thr);
  if (could) return `${head} Could reach ${label} within ${could.minutes} min (${Math.round(could.p_action * 100)}% chance).`;
  return `${head} Not expected to reach ${label} in the next 3 hours (model).`;
}

function replayView(b: ReplayBundle, i: number, horizon: number): GaugeView[] {
  return b.gauges.map((g) => {
    const stage = g.stage[i];
    const prev = i >= 4 ? g.stage[i - 4] : null;
    const rise = stage != null && prev != null ? stage - prev : null;
    let fc: HorizonForecast[] | null = b.horizons_min.map((m, h) => ({
      horizon: `${m}m`, minutes: m,
      p10: g.p10[h][i] as number, p50: g.p50[h][i] as number, p90: g.p90[h][i] as number,
      p_action: g.p_action[h][i] as number, p_flood: null,
    }));
    if (fc.some((f) => f.p50 == null || f.p10 == null)) fc = null;
    const f = horizon && fc ? fc.find((x) => x.minutes === horizon) ?? null : null;
    const label = g.threshold_official ? "action stage" : "high-water mark (unofficial)";
    return {
      site: g.site, name: g.name, river: g.river, lat: g.lat, lon: g.lon, stage,
      level: levelAt(stage, g.threshold_ft, g.flood_ft, f, stage == null),
      thresholdFt: g.threshold_ft, thresholdLabel: label, thresholdOfficial: g.threshold_official,
      floodFt: g.flood_ft, forecast: fc, rise1h: rise, dataTs: b.times[i], stale: stage == null,
      explanation: explain(stage, rise, fc, g.threshold_ft, label),
    };
  });
}

export default function App() {
  const [mode, setMode] = useState<Mode>("live");
  const [horizon, setHorizon] = useState(0);
  const [selected, setSelected] = useState<string | null>(null);
  const [askOpen, setAskOpen] = useState(false);
  const [askSeed, setAskSeed] = useState<string | null>(null);

  // live state
  const [live, setLive] = useState<GaugesResponse | null>(null);
  const [liveError, setLiveError] = useState(false);
  const [alerts, setAlerts] = useState<Alert[]>([]);
  const [liveRain, setLiveRain] = useState<{ ts: string | null; cells: [number, number, number][] }>({ ts: null, cells: [] });
  const [history, setHistory] = useState<Pt[]>([]);

  // replay state
  const [events, setEvents] = useState<ReplayIndexEntry[]>([]);
  const [eventId, setEventId] = useState<string | null>(null);
  const [bundle, setBundle] = useState<ReplayBundle | null>(null);
  const [ti, setTi] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(3);

  // ---- live polling
  useEffect(() => {
    if (mode !== "live") return;
    let alive = true;
    const load = () => {
      getJSON<GaugesResponse>("/api/gauges")
        .then((d) => { if (alive) { setLive(d); setLiveError(false); } })
        .catch(() => alive && setLiveError(true));
      getJSON<{ alerts: Alert[] }>("/api/alerts").then((d) => alive && setAlerts(d.alerts)).catch(() => {});
      getJSON<{ ts: string | null; cells: [number, number, number][] }>("/api/rain/latest")
        .then((d) => alive && setLiveRain(d)).catch(() => {});
    };
    load();
    const id = window.setInterval(load, 60000);
    return () => { alive = false; window.clearInterval(id); };
  }, [mode]);

  useEffect(() => {
    if (mode !== "live" || !selected) return;
    getJSON<{ history: { ts: string; stage_ft: number }[] }>(`/api/gauges/${selected}`)
      .then((d) => setHistory(d.history.map((h) => ({ t: Date.parse(h.ts), v: h.stage_ft }))))
      .catch(() => setHistory([]));
  }, [mode, selected, live]);

  // ---- replay data
  useEffect(() => {
    getJSON<{ events: ReplayIndexEntry[] }>("/replay/index.json")
      .then((d) => setEvents(d.events))
      .catch(() => setEvents([]));
  }, []);

  useEffect(() => {
    if (mode !== "replay" || !eventId) return;
    setBundle(null);
    getJSON<ReplayBundle>(`/replay/${eventId}.json`).then((b) => {
      setBundle(b);
      setTi(Math.floor(b.times.length * 0.3));
      setSelected(b.focus_site);
      setPlaying(false);
    });
  }, [mode, eventId]);

  useEffect(() => {
    if (!playing || !bundle) return;
    const id = window.setInterval(() => {
      setTi((i) => {
        if (i >= bundle.times.length - 1) { setPlaying(false); return i; }
        return Math.min(i + 1, bundle.times.length - 1);
      });
    }, 900 / speed);
    return () => window.clearInterval(id);
  }, [playing, bundle, speed]);

  // fall back to replay when the live API isn't running (e.g. a fresh clone)
  useEffect(() => {
    if (liveError && !live && mode === "live" && events.length) startReplay(events[0].id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [liveError, events]);

  const startReplay = useCallback((id: string) => {
    setMode("replay");
    setEventId(id);
    setHorizon(0);
  }, []);

  // ---- derive one view model for map + panel
  const views: GaugeView[] = useMemo(() => {
    if (mode === "replay") return bundle ? replayView(bundle, ti, horizon) : [];
    return live ? live.gauges.filter((g) => g.lat != null).map((g) => liveView(g, horizon)) : [];
  }, [mode, bundle, ti, horizon, live]);

  const rain = useMemo(() => {
    if (mode === "replay" && bundle) {
      const t = Date.parse(bundle.times[ti]);
      let k = bundle.rain.times.findIndex((x) => Date.parse(x) > t) - 1;
      if (k < 0) k = bundle.rain.times.length - 1;
      return { cells: bundle.rain.frames[k] ?? [], deg: bundle.rain.cell_deg };
    }
    return { cells: liveRain.cells, deg: 0.02 };
  }, [mode, bundle, ti, liveRain]);

  const sel = views.find((v) => v.site === selected) ?? null;
  const chart = useMemo(() => {
    if (!sel) return { observed: [] as Pt[], after: undefined as Pt[] | undefined, issued: Date.now() };
    if (mode === "replay" && bundle) {
      const g = bundle.gauges.find((x) => x.site === sel.site)!;
      const pts = (a: number, b: number) =>
        bundle.times.slice(a, b).map((t, k) => ({ t: Date.parse(t), v: g.stage[a + k] })).filter((p): p is Pt => p.v != null);
      return { observed: pts(Math.max(0, ti - 48), ti + 1), after: pts(ti, ti + 13), issued: Date.parse(bundle.times[ti]) };
    }
    return { observed: history, after: undefined, issued: sel.dataTs ? Date.parse(sel.dataTs) : Date.now() };
  }, [sel, mode, bundle, ti, history]);

  const counts = useMemo(() => {
    const c: Partial<Record<string, number>> = {};
    views.forEach((v) => (c[v.level] = (c[v.level] ?? 0) + 1));
    return c;
  }, [views]);
  const worst = views.reduce<GaugeView | null>((w, v) => {
    const r = (x: GaugeView) => ["no_data", "normal", "watch", "action", "flood"].indexOf(x.level);
    return !w || r(v) > r(w) ? v : w;
  }, null);

  const ask = (q: string) => { setAskSeed(q); setAskOpen(true); };

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <span className="logo" aria-hidden="true">≋</span>
          <div>
            <h1>floodalley</h1>
            <p className="tagline">0–3 h river nowcasts · San Marcos &amp; Blanco basins</p>
          </div>
        </div>
        <nav className="modes" aria-label="Mode">
          <button className={`tab ${mode === "live" ? "on" : ""}`} onClick={() => { setMode("live"); setHorizon(0); }}>Live</button>
          <button className={`tab ${mode === "replay" ? "on" : ""}`} onClick={() => startReplay(eventId ?? events[0]?.id ?? "")} disabled={!events.length}>Replay</button>
        </nav>
      </header>

      {mode === "live" && alerts.length > 0 && (
        <div className="alert-banner" role="alert">
          <strong>{alerts[0].event}</strong> {alerts[0].headline ?? alerts[0].area}
          {alerts.length > 1 && <span className="muted"> · +{alerts.length - 1} more</span>}
          <a href="https://www.weather.gov/ewx/" target="_blank" rel="noreferrer">NWS Austin/San Antonio ↗</a>
        </div>
      )}
      {mode === "live" && liveError && (
        <div className="info-banner">Live data unavailable — the API isn't reachable. Historical replay still works.</div>
      )}
      {mode === "replay" && (
        <div className="replay-banner">
          <label htmlFor="event" className="sr-only">Flood event</label>
          <select id="event" value={eventId ?? ""} onChange={(e) => setEventId(e.target.value)}>
            {events.map((e) => <option key={e.id} value={e.id}>{e.title} — {e.subtitle}</option>)}
          </select>
          {bundle && <span className="muted replay-blurb">{bundle.blurb} Forecasts are replayed from a model that never saw this event.</span>}
        </div>
      )}

      <main className="stage">
        <MapView gauges={views} rain={rain.cells} rainCellDeg={rain.deg} selected={selected} onSelect={setSelected} />

        <div className="summary" aria-live="polite">
          {mode === "live" && live && (
            <p>
              <strong>{worst && worst.level !== "normal" && worst.level !== "no_data" ? `${worst.name}: ${LEVELS[worst.level].label}` : "No gauge near its threshold"}</strong>
              <span className="muted"> · updated {ago(live.generated_at)}</span>
            </p>
          )}
          {mode === "replay" && bundle && <p><strong>{fmtTime(bundle.times[ti], true)}</strong></p>}
          <ul className="legend-levels">
            {LEVEL_ORDER.map((l) => (
              <li key={l}><span className="dot" style={{ background: LEVELS[l].color }} aria-hidden="true" />{LEVELS[l].label}{counts[l] ? <b> {counts[l]}</b> : null}</li>
            ))}
          </ul>
          {rain.cells.length > 0 && <p className="muted small">Shaded: radar rain {mode === "live" && liveRain.ts ? `(${fmtTime(liveRain.ts)})` : "(last hour)"}</p>}
        </div>

        {sel && (
          <GaugePanel
            gauge={sel}
            observed={chart.observed}
            actualAfter={chart.after}
            issued={chart.issued}
            replay={mode === "replay"}
            onClose={() => setSelected(null)}
            onAsk={ask}
          />
        )}
        {!sel && mode === "live" && events.length > 0 && (
          <button className="cta" onClick={() => startReplay(events[0].id)}>
            ▶ Replay the {events[0].title.toLowerCase()} (2015)
          </button>
        )}

        <Assistant open={askOpen} onClose={() => setAskOpen(false)} seed={askSeed} focusSite={selected} />
        {!askOpen && mode === "live" && (
          <button className="fab" onClick={() => { setAskSeed(null); setAskOpen(true); }}>Ask the river</button>
        )}
      </main>

      <TimeBar
        horizon={horizon}
        onHorizon={setHorizon}
        replay={mode === "replay" && bundle ? {
          times: bundle.times, index: ti, onIndex: (i) => { setTi(i); setPlaying(false); },
          playing, onPlay: () => setPlaying((p) => !p), speed, onSpeed: setSpeed,
        } : undefined}
      />

      <footer className="disclaimer">
        ⚠️ {DISCLAIMER} This site never declares a river or crossing safe.
        <span className="muted"> Model {mode === "replay" ? bundle?.model_version : live?.model_version ?? "—"} · Data: USGS, NOAA MRMS, NWS.</span>
      </footer>
    </div>
  );
}
