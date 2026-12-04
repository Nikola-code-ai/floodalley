import type { HorizonForecast, Level } from "./types";

/**
 * Risk scale. Hues chosen to stay distinguishable under the common color-vision
 * deficiencies (blue -> amber -> vermilion -> purple, no red/green pair), and every
 * level is ALSO carried by a shape and a word — color is never the only signal.
 */
export const LEVELS: Record<Level, { label: string; color: string; ink: string; shape: string }> = {
  no_data: { label: "No recent data", color: "#8b9099", ink: "#ffffff", shape: "○" },
  normal: { label: "Normal", color: "#2f6690", ink: "#ffffff", shape: "●" },
  watch: { label: "Watch", color: "#e0a526", ink: "#1d1a12", shape: "▲" },
  action: { label: "Action stage", color: "#d4561c", ink: "#ffffff", shape: "◆" },
  flood: { label: "Flood stage", color: "#6a2c91", ink: "#ffffff", shape: "■" },
};

export const LEVEL_ORDER: Level[] = ["normal", "watch", "action", "flood", "no_data"];

/** Same rule as the API's level_for(), applied to one horizon (or "now"). */
export function levelAt(
  stage: number | null,
  thresholdFt: number | null,
  floodFt: number | null,
  f: HorizonForecast | null,
  stale: boolean,
): Level {
  if (stage == null || stale || thresholdFt == null) return "no_data";
  const s = f ? f.p50 : stage;
  if ((floodFt != null && s >= floodFt) || (f?.p_flood ?? 0) >= 0.5) return "flood";
  if (s >= thresholdFt || (f?.p_action ?? 0) >= 0.5) return "action";
  if (f && f.p_action >= 0.15) return "watch";
  return "normal";
}

export function minutesLabel(m: number): string {
  if (m === 0) return "Now";
  return m < 60 ? `+${m} min` : `+${m / 60} h`;
}

export function fmtTime(iso: string | null, withDate = false): string {
  if (!iso) return "—";
  const d = new Date(iso);
  return d.toLocaleString(undefined, {
    hour: "numeric",
    minute: "2-digit",
    ...(withDate ? { month: "short", day: "numeric" } : {}),
    timeZone: "America/Chicago",
    timeZoneName: withDate ? "short" : undefined,
  });
}

export function ago(iso: string | null): string {
  if (!iso) return "never";
  const min = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
  if (min < 1) return "just now";
  if (min < 60) return `${min} min ago`;
  const h = Math.round(min / 60);
  return h < 48 ? `${h} h ago` : `${Math.round(h / 24)} days ago`;
}

/** Rain color ramp (mm/h), light-to-deep blue-violet, readable over the light basemap. */
export const RAIN_STOPS: [number, string][] = [
  [1, "rgba(120, 180, 230, 0.22)"],
  [2.5, "rgba(70, 140, 220, 0.38)"],
  [10, "rgba(40, 90, 200, 0.5)"],
  [25, "rgba(90, 40, 180, 0.58)"],
  [50, "rgba(170, 20, 140, 0.66)"],
];
