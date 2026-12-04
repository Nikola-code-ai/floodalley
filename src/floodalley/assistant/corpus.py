"""Assistant corpus: curated documents + documents GENERATED from our own data.

Every chunk carries its source URL and retrieval/as-of date (master prompt §6), so every
citation the assistant shows can be followed and dated.

  corpus/*.md                  hand-summarized public guidance (NWS safety pages, ...) with
                               YAML front matter: id, title, publisher, url, retrieved
  gauge pages (generated)      one per AOI gauge from configs/aoi.yaml (+ NWS/USGS links)
  event pages (generated)      one per event-library flood, written from the gauge record
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from floodalley.common.config import AoiConfig


@dataclass(frozen=True)
class Chunk:
    doc_id: str
    chunk_id: str
    title: str  # "<doc title> — <section>"
    text: str
    url: str
    publisher: str
    as_of: str

    def citation(self) -> dict[str, str]:
        return {
            "id": self.chunk_id,
            "title": self.title,
            "url": self.url,
            "publisher": self.publisher,
            "as_of": self.as_of,
        }


def _split_sections(doc_id: str, meta: dict[str, Any], body: str) -> list[Chunk]:
    chunks = []
    parts = re.split(r"^## +(.+)$", body, flags=re.MULTILINE)
    # parts = [preamble, heading1, text1, heading2, text2, ...]
    for i in range(1, len(parts) - 1, 2):
        heading, text = parts[i].strip(), " ".join(parts[i + 1].split())
        if not text:
            continue
        chunks.append(
            Chunk(
                doc_id=doc_id,
                chunk_id=f"{doc_id}#{i // 2 + 1}",
                title=f"{meta['title']} — {heading}",
                text=text,
                url=str(meta["url"]),
                publisher=str(meta.get("publisher", "")),
                as_of=str(meta.get("retrieved", "")),
            )
        )
    return chunks


def load_markdown(directory: Path) -> list[Chunk]:
    chunks: list[Chunk] = []
    for path in sorted(directory.glob("*.md")):
        raw = path.read_text()
        m = re.match(r"^---\n(.*?)\n---\n(.*)$", raw, flags=re.DOTALL)
        if not m:
            continue
        meta = yaml.safe_load(m.group(1))
        chunks += _split_sections(str(meta["id"]), meta, m.group(2))
    return chunks


def gauge_pages(aoi: AoiConfig) -> list[Chunk]:
    by_site = {g.site: g for g in aoi.gauges}
    out = []
    for g in aoi.gauges:
        ups = ", ".join(f"{by_site[u].name} ({u})" for u in g.upstream if u in by_site)
        downs = [x.name for x in aoi.gauges if g.site in x.upstream]
        thr = (
            f"NWS action stage {g.action:g} ft and flood stage {g.flood:g} ft (NWS {g.lid})."
            if g.action is not None and g.flood is not None
            else "The NWS defines no flood categories here; floodalley uses an unofficial "
            "99th-percentile high-water mark."
        )
        text = (
            f"USGS gauge {g.site}, {g.name}, on the {g.river} River"
            + (f", draining about {g.drainage_mi2:g} square miles" if g.drainage_mi2 else "")
            + f". {thr}"
            + (f" Upstream gauges: {ups}." if ups else " No gauged site upstream.")
            + (f" Next gauge downstream: {', '.join(downs)}." if downs else "")
        )
        url = (
            f"https://water.noaa.gov/gauges/{g.lid}"
            if g.lid
            else f"https://waterdata.usgs.gov/monitoring-location/USGS-{g.site}/"
        )
        out.append(
            Chunk(
                doc_id=f"gauge-{g.site}",
                chunk_id=f"gauge-{g.site}#1",
                title=f"Gauge {g.site} — {g.name}",
                text=text,
                url=url,
                publisher="USGS / NWS (configs/aoi.yaml, verified 2026-11-27)",
                as_of="2026-12-03",
            )
        )
    return out


def event_pages(events: list[dict[str, Any]], aoi: AoiConfig) -> list[Chunk]:
    names = {g.site: g.name for g in aoi.gauges}
    out = []
    for ev in events:
        site = str(ev["site"])
        text = (
            f"At {names.get(site, site)} (USGS {site}) the river crossed its "
            f"{ev['threshold_ft']:.1f} ft alarm threshold at {str(ev['first_crossing'])[:16]} UTC "
            f"and crested at {ev['peak_stage_ft']:.1f} ft at {str(ev['peak_ts'])[:16]} UTC. "
            f"The fastest one-hour rise in the episode was {ev['max_rise_1h_ft']:.1f} ft."
        )
        out.append(
            Chunk(
                doc_id=f"event-{ev['event_id']}",
                chunk_id=f"event-{ev['event_id']}#1",
                title=f"Past flood at {names.get(site, site)}, {str(ev['peak_ts'])[:10]}",
                text=text,
                url=f"https://waterdata.usgs.gov/monitoring-location/USGS-{site}/",
                publisher="floodalley event library (from the USGS 15-min record)",
                as_of=str(ev["peak_ts"])[:10],
            )
        )
    return out
