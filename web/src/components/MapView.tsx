import maplibregl, { type GeoJSONSource, type StyleSpecification } from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import { useEffect, useRef, useState } from "react";
import { LEVELS, RAIN_STOPS } from "../risk";
import type { GaugeView } from "../types";

// Free, keyless vector basemap (OpenFreeMap / OpenStreetMap data).
const STYLE_URL = "https://tiles.openfreemap.org/styles/positron";
const FALLBACK_STYLE: StyleSpecification = {
  version: 8,
  sources: {},
  layers: [{ id: "bg", type: "background", paint: { "background-color": "#eef1f4" } }],
};
const AOI_CENTER: [number, number] = [-98.06, 29.92];

type Props = {
  gauges: GaugeView[];
  rain: [number, number, number][];
  rainCellDeg: number;
  selected: string | null;
  onSelect: (site: string) => void;
};

function gaugeGeoJSON(gauges: GaugeView[], selected: string | null): GeoJSON.FeatureCollection {
  return {
    type: "FeatureCollection",
    features: gauges.map((g) => ({
      type: "Feature",
      geometry: { type: "Point", coordinates: [g.lon, g.lat] },
      properties: {
        site: g.site,
        color: LEVELS[g.level].color,
        ink: LEVELS[g.level].ink,
        shape: LEVELS[g.level].shape,
        // the map label pairs the color with words: stage + level (unless normal)
        label:
          (g.stage != null ? `${g.stage.toFixed(1)} ft` : "no data") +
          (g.level === "normal" || g.level === "no_data" ? "" : ` · ${LEVELS[g.level].label}`),
        selected: g.site === selected ? 1 : 0,
        rank: ["no_data", "normal", "watch", "action", "flood"].indexOf(g.level),
      },
    })),
  };
}

function rainGeoJSON(cells: [number, number, number][], deg: number): GeoJSON.FeatureCollection {
  const h = deg / 2;
  return {
    type: "FeatureCollection",
    features: cells.map(([lon, lat, mm]) => ({
      type: "Feature",
      geometry: {
        type: "Polygon",
        coordinates: [[[lon - h, lat - h], [lon + h, lat - h], [lon + h, lat + h], [lon - h, lat + h], [lon - h, lat - h]]],
      },
      properties: { mm },
    })),
  };
}

export default function MapView({ gauges, rain, rainCellDeg, selected, onSelect }: Props) {
  const container = useRef<HTMLDivElement>(null);
  const map = useRef<maplibregl.Map | null>(null);
  const ready = useRef(false);
  // state (not just a ref): data that arrives BEFORE the style finishes loading must be
  // pushed again once the map is ready — a ref change doesn't re-run the effects below
  const [isReady, setIsReady] = useState(false);
  const latest = useRef({ gauges, rain, rainCellDeg, selected });
  latest.current = { gauges, rain, rainCellDeg, selected };
  const onSelectRef = useRef(onSelect);
  onSelectRef.current = onSelect;

  useEffect(() => {
    if (!container.current) return;
    const m = new maplibregl.Map({
      container: container.current,
      style: STYLE_URL,
      center: AOI_CENTER,
      zoom: 9.1,
      attributionControl: { compact: true },
    });
    m.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
    let fellBack = false;
    m.on("error", (e) => {
      // basemap unreachable (offline demo): keep the data layers on a plain background
      if (!ready.current && !fellBack && String(e.error?.message ?? "").includes("style")) {
        fellBack = true;
        m.setStyle(FALLBACK_STYLE);
      }
    });
    const install = () => {
      if (m.getSource("gauges")) return;
      const { gauges: g, rain: r, rainCellDeg: d, selected: s } = latest.current;
      m.addSource("rain", { type: "geojson", data: rainGeoJSON(r, d) });
      m.addLayer({
        id: "rain",
        type: "fill",
        source: "rain",
        paint: {
          "fill-color": ["step", ["get", "mm"], "rgba(0,0,0,0)", ...RAIN_STOPS.flat()] as never,
          "fill-outline-color": "rgba(0,0,0,0)",
        },
      });
      m.addSource("gauges", { type: "geojson", data: gaugeGeoJSON(g, s) });
      m.addLayer({
        id: "gauge-halo",
        type: "circle",
        source: "gauges",
        filter: ["==", ["get", "selected"], 1],
        paint: { "circle-radius": 17, "circle-color": "rgba(20,30,45,0.18)" },
      });
      m.addLayer({
        id: "gauge",
        type: "circle",
        source: "gauges",
        layout: { "circle-sort-key": ["get", "rank"] },
        paint: {
          "circle-radius": ["interpolate", ["linear"], ["zoom"], 7, 7, 11, 11],
          "circle-color": ["get", "color"],
          "circle-stroke-color": "#ffffff",
          "circle-stroke-width": 2,
        },
      });
      m.addLayer({
        id: "gauge-label",
        type: "symbol",
        source: "gauges",
        layout: {
          "text-field": ["get", "label"],
          "text-font": ["Noto Sans Regular"],
          "text-size": 12,
          "text-offset": [0, 1.35],
          "text-anchor": "top",
          "text-optional": true,
          "symbol-sort-key": ["-", 10, ["get", "rank"]],
        },
        paint: { "text-color": "#1b2430", "text-halo-color": "#ffffff", "text-halo-width": 1.6 },
      });
      m.on("click", "gauge", (e) => {
        const site = e.features?.[0]?.properties?.site;
        if (site) onSelectRef.current(String(site));
      });
      m.on("mouseenter", "gauge", () => (m.getCanvas().style.cursor = "pointer"));
      m.on("mouseleave", "gauge", () => (m.getCanvas().style.cursor = ""));
      ready.current = true;
      setIsReady(true);
    };
    m.on("load", install);
    m.on("styledata", () => m.isStyleLoaded() && install());
    // the container is sized by CSS grid after mount (and changes when panels open on
    // phones); MapLibre only listens to window resizes, so watch the element itself
    const ro = new ResizeObserver(() => m.resize());
    ro.observe(container.current);
    map.current = m;
    return () => {
      ro.disconnect();
      m.remove();
    };
  }, []);

  const framed = useRef(false);
  useEffect(() => {
    const m = map.current;
    if (!m || !ready.current) return;
    (m.getSource("gauges") as GeoJSONSource | undefined)?.setData(gaugeGeoJSON(gauges, selected));
    if (!framed.current && gauges.length) {
      // frame every gauge once, leaving room for the summary card (top-left)
      framed.current = true;
      const lons = gauges.map((g) => g.lon);
      const lats = gauges.map((g) => g.lat);
      const narrow = m.getContainer().clientWidth < 720;
      m.fitBounds(
        [[Math.min(...lons), Math.min(...lats)], [Math.max(...lons), Math.max(...lats)]],
        { padding: narrow ? { top: 110, left: 30, right: 30, bottom: 60 } : { top: 120, left: 60, right: 60, bottom: 50 }, duration: 0 },
      );
    }
  }, [gauges, selected, isReady]);

  useEffect(() => {
    const m = map.current;
    if (!m || !ready.current) return;
    (m.getSource("rain") as GeoJSONSource | undefined)?.setData(rainGeoJSON(rain, rainCellDeg));
  }, [rain, rainCellDeg, isReady]);

  return <div ref={container} className="map" role="region" aria-label="Map of river gauges" />;
}
