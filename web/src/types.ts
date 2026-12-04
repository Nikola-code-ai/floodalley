export type Level = "no_data" | "normal" | "watch" | "action" | "flood";

export type HorizonForecast = {
  horizon: string;
  minutes: number;
  p10: number;
  p50: number;
  p90: number;
  p_action: number;
  p_flood: number | null;
};

export type GaugeStatus = {
  site: string;
  name: string;
  river: string;
  lid: string | null;
  lat: number;
  lon: number;
  stage_ft: number | null;
  rise_1h_ft: number | null;
  data_ts: string | null;
  stale: boolean;
  threshold_ft: number | null;
  threshold_label: string;
  threshold_source: string;
  flood_ft: number | null;
  level: Level;
  level_label: string;
  forecast: HorizonForecast[] | null;
  explanation: string;
  links: { usgs: string; nwps: string | null };
};

export type GaugesResponse = {
  generated_at: string;
  model_version: string | null;
  disclaimer: string;
  gauges: GaugeStatus[];
};

export type Alert = {
  id: string;
  event: string;
  severity: string;
  headline: string | null;
  area: string;
  onset: string | null;
  ends: string | null;
};

export type ReplayIndexEntry = {
  id: string;
  title: string;
  subtitle: string;
  start: string;
  end: string;
  blurb: string;
};

export type ReplayGauge = {
  site: string;
  name: string;
  river: string;
  lat: number;
  lon: number;
  threshold_ft: number;
  threshold_label: string;
  threshold_official: boolean;
  flood_ft: number | null;
  stage: (number | null)[];
  rain_1h_mm: (number | null)[];
  p10: (number | null)[][]; // [horizon][time]
  p50: (number | null)[][];
  p90: (number | null)[][];
  p_action: (number | null)[][];
};

export type ReplayBundle = ReplayIndexEntry & {
  focus_site: string;
  model_version: string;
  step_minutes: number;
  horizons_min: number[];
  times: string[];
  gauges: ReplayGauge[];
  rain: { times: string[]; cell_deg: number; frames: [number, number, number][][] };
  sources: string;
};

export type Citation = { id: string; title: string; url: string; publisher: string; as_of: string };

export type AssistantAnswer = {
  text: string;
  citations: Citation[];
  data_timestamps: string[];
  tools_used: string[];
  mode: string;
  disclaimer: string;
};

/** One gauge as the map + panel see it, whatever the mode (live or replay). */
export type GaugeView = {
  site: string;
  name: string;
  river: string;
  lat: number;
  lon: number;
  stage: number | null;
  level: Level; // at the selected horizon
  thresholdFt: number | null;
  thresholdLabel: string;
  thresholdOfficial: boolean;
  floodFt: number | null;
  forecast: HorizonForecast[] | null;
  rise1h: number | null;
  dataTs: string | null;
  stale: boolean;
  explanation: string;
  links?: { usgs: string; nwps: string | null };
};
