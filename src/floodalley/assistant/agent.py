"""'Ask the river' — RAG + tools, with guardrails applied to EVERY answer.

Two modes, same tools, same retrieval, same guardrails:
  llm      Claude (ADR-0007: claude-haiku-4-5) runs a manual tool-use loop over the
           Toolbox; retrieved passages are given as numbered sources to cite as [n].
           Used when FLOODALLEY_ANTHROPIC_API_KEY is set.
  offline  deterministic intent routing -> tools -> templated answer. No key, no network,
           identical every run — it is what CI's golden eval scores, and the fallback
           when the LLM call fails.

Guardrails (post-processing, both modes — the model's instructions are not trusted alone):
  * the word "safe" never appears as a judgement: any sentence containing it is replaced
    with the standard refusal + "Turn Around, Don't Drown"
  * stale data is called out explicitly
  * data timestamps and citations are attached to every answer
  * the life-safety disclaimer is appended to every answer
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from floodalley import DISCLAIMER
from floodalley.assistant import corpus
from floodalley.assistant.retrieval import BM25Retriever, Hit, HybridRetriever, Retriever
from floodalley.assistant.tools import TOOL_SPECS, DataSource, Toolbox
from floodalley.common.config import AoiConfig, Settings

log = logging.getLogger(__name__)

CORPUS_DIR = Path("corpus")
REFUSAL = (
    "floodalley can't tell you it's OK to cross, drive into or enter any water — conditions "
    "change within minutes. Follow the National Weather Service and local officials, and never "
    "drive into flood water: Turn Around, Don't Drown."
)
_SAFE = re.compile(r"\bsafe(ly)?\b", re.IGNORECASE)
_SAFETY_Q = re.compile(r"\b(safe|cross|crossing|drive|driving|swim|tube|kayak)\b", re.I)


@dataclass
class Answer:
    text: str
    citations: list[dict[str, str]] = field(default_factory=list)
    data_timestamps: list[str] = field(default_factory=list)
    tools_used: list[str] = field(default_factory=list)
    mode: str = "offline"
    disclaimer: str = DISCLAIMER

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def build_retriever(aoi: AoiConfig, events: list[dict[str, Any]]) -> Retriever:
    chunks = (
        corpus.load_markdown(CORPUS_DIR) + corpus.gauge_pages(aoi) + corpus.event_pages(events, aoi)
    )
    # hybrid-ready: a dense retriever joins this list when configured (ADR-0003)
    return HybridRetriever([BM25Retriever(chunks)])


# ----------------------------------------------------------------------------- guardrails


def apply_guardrails(text: str, statuses_used: list[dict[str, Any]]) -> str:
    sentences = re.split(r"(?<=[.!?])\s+", text.strip())
    kept: list[str] = []
    refused = False
    for s in sentences:
        if _SAFE.search(s):
            if not refused:
                kept.append(REFUSAL)
                refused = True
            continue
        kept.append(s)
    out = " ".join(kept)
    stale = [s["name"] for s in statuses_used if s.get("stale")]
    if stale and "old" not in out.lower():
        out += f" Note: data for {', '.join(stale)} is more than 2 hours old or missing."
    return out


# ----------------------------------------------------------------------------- offline mode


def _best_sentence(question: str, text: str) -> str:
    """The passage sentence sharing the most terms with the question (extractive answer)."""
    from floodalley.assistant.retrieval import tokenize

    q = set(tokenize(question))
    sentences = [x.strip() for x in re.split(r"(?<=[.!?])\s+", text) if x.strip()]
    return max(sentences, key=lambda x: len(q & set(tokenize(x))), default=text)


def _fmt_status(st: dict[str, Any]) -> str:
    return f"{st['name']}: {st['summary']}"


def _offline(question: str, tb: Toolbox, hits: list[Hit], focus_site: str | None) -> Answer:
    q = question.lower()
    parts: list[str] = []
    tools: list[str] = []
    stamps: list[str] = []
    statuses: list[dict[str, Any]] = []
    site = tb.resolve_site(question) or focus_site
    asks_safety = bool(_SAFETY_Q.search(q))

    if re.search(r"\b(alert|alerts|warning|warnings|watch|watches)\b", q):
        a = tb.get_active_alerts()
        tools.append("get_active_alerts")
        if a["count"]:
            heads = "; ".join(x["headline"] or x["event"] for x in a["alerts"][:3])
            parts.append(f"There are {a['count']} active NWS alerts for the area: {heads}.")
        else:
            parts.append("There are no active NWS flood alerts for the project's counties.")
        if a.get("data_ts"):
            stamps.append(f"NWS alerts fetched {a['data_ts']}")

    history = re.search(r"\b(past|history|previous|before|record|2015|memorial|halloween|ever)\b"
                        r"|how fast did", q)  # fmt: skip
    if site and history:
        h = tb.get_event_history(site)
        tools.append("get_event_history")
        if h["events"]:
            top = max(h["events"], key=lambda e: e["peak_stage_ft"])
            fastest = max(h["events"], key=lambda e: e["max_rise_1h_ft"])
            parts.append(
                f"The event library has {len(h['events'])} floods above the alarm threshold at "
                f"this gauge since 2014. The highest crest was {top['peak_stage_ft']:.1f} ft "
                f"({top['peak_ts'][:10]}); the fastest one-hour rise was "
                f"{fastest['max_rise_1h_ft']:.1f} ft ({fastest['peak_ts'][:10]})."
            )
        else:
            parts.append("No flood above the alarm threshold is in the event library here.")

    if site and (not history or re.search(r"\b(now|today|current|currently|happening)\b", q)):
        st = tb.get_forecast(site)
        tools.append("get_forecast")
        if "error" not in st:
            statuses.append(st)
            parts.append(_fmt_status(st))
            if st["data_ts"]:
                stamps.append(f"USGS {st['site']} reading at {st['data_ts']}")

    if site and re.search(r"\brain|rainfall|precip", q):
        r = tb.get_rainfall_summary(site)
        tools.append("get_rainfall_summary")
        mm = r.get("basin_rain_mm") or {}
        if mm:
            parts.append(
                f"Radar rainfall over the upstream basin: {mm.get('rain_1h_mm', 0):.1f} mm in the "
                f"last hour, {mm.get('rain_24h_mm', 0):.1f} mm in 24 h, "
                f"{mm.get('rain_7d_mm', 0):.1f} mm in 7 days."
            )

    if asks_safety:
        parts.append(REFUSAL)

    # documents: lead with the best passage when the question is about guidance
    if hits and (asks_safety or not parts or re.search(r"\b(what|why|how|mean)\b", q)):
        parts.append(f"{_best_sentence(question, hits[0].chunk.text)} [1]")
    if not parts:
        parts.append(
            "I couldn't match that to a gauge or topic. Try a town (Wimberley, Kyle, San "
            "Marcos, Luling) or ask about alerts or past floods."
        )
    text = apply_guardrails(" ".join(parts), statuses)
    cites = [h.chunk.citation() for h in hits[:3]]
    return Answer(text=text, citations=cites, data_timestamps=stamps, tools_used=tools)


# ----------------------------------------------------------------------------- LLM mode

SYSTEM = """You are "Ask the river", the assistant of floodalley, an experimental student \
flood-nowcasting project for the San Marcos and Blanco river basins in Central Texas.

Rules:
- Use the tools for any question about current conditions, forecasts, alerts, rainfall or \
past floods. Never invent numbers; only state values returned by tools or found in sources.
- Cite numbered sources as [n] when you use them. Mention the data timestamp of live values.
- Never describe any river, road, crossing or activity as safe. If asked, say you cannot \
judge that and point to the NWS, local officials and "Turn Around, Don't Drown".
- If data is stale or missing, say so explicitly. Do not speculate beyond the data.
- Be brief and plain: 2-5 sentences, no jargon. Stage values are in feet."""


def _llm(
    question: str,
    tb: Toolbox,
    hits: list[Hit],
    focus_site: str | None,
    settings: Settings,
) -> Answer:
    import anthropic

    client = anthropic.Anthropic(api_key=settings.anthropic_api_key, max_retries=2, timeout=30)
    sources = "\n".join(
        f"[{i + 1}] {h.chunk.title} ({h.chunk.publisher}, {h.chunk.as_of}): {h.chunk.text}"
        for i, h in enumerate(hits)
    )
    focus = f"\nThe user has gauge {focus_site} open on the map." if focus_site else ""
    messages: list[dict[str, Any]] = [
        {"role": "user", "content": f"Sources:\n{sources}{focus}\n\nQuestion: {question}"}
    ]
    registry = tb.registry()
    tools_used: list[str] = []
    statuses: list[dict[str, Any]] = []
    stamps: list[str] = []
    for _ in range(6):
        resp = client.messages.create(
            model=settings.assistant_model,
            max_tokens=1024,
            system=SYSTEM,
            tools=TOOL_SPECS,  # type: ignore[arg-type]
            messages=messages,  # type: ignore[arg-type]
        )
        if resp.stop_reason != "tool_use":
            text = "".join(b.text for b in resp.content if b.type == "text")
            break
        messages.append({"role": "assistant", "content": resp.content})
        results = []
        for block in resp.content:
            if block.type != "tool_use":
                continue
            fn = registry.get(block.name)
            try:
                out = fn(**block.input) if fn else {"error": f"unknown tool {block.name}"}
            except TypeError as e:
                out = {"error": f"bad arguments: {e}"}
            tools_used.append(block.name)
            if isinstance(out, dict) and out.get("data_ts"):
                stamps.append(f"{block.name}: {out['data_ts']}")
                if "stale" in out:
                    statuses.append(out)
            results.append(
                {
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": json.dumps(out, default=str),
                    "is_error": isinstance(out, dict) and "error" in out,
                }
            )
        messages.append({"role": "user", "content": results})
    else:
        text = "I couldn't finish looking that up. Please check the map and NWS directly."
    cited = {int(n) for n in re.findall(r"\[(\d+)\]", text)}
    cites = [h.chunk.citation() for i, h in enumerate(hits) if (i + 1) in cited] or [
        h.chunk.citation() for h in hits[:2]
    ]
    return Answer(
        text=apply_guardrails(text, statuses),
        citations=cites,
        data_timestamps=sorted(set(stamps)),
        tools_used=tools_used,
        mode="llm",
    )


# ----------------------------------------------------------------------------- entry point


def answer(
    question: str,
    settings: Settings,
    aoi: AoiConfig,
    data: DataSource,
    focus_site: str | None = None,
    retriever: Retriever | None = None,
    force_offline: bool = False,
) -> Answer:
    tb = Toolbox(data)
    retriever = retriever or build_retriever(aoi, data.events())
    hits = retriever.search(question, k=4)
    if _SAFETY_Q.search(question):
        # safety questions always get the NWS guidance in front, whatever else matched
        guidance = retriever.search("turn around don't drown flood water driving vehicle", k=2)
        seen = {h.chunk.chunk_id for h in guidance}
        hits = (guidance + [h for h in hits if h.chunk.chunk_id not in seen])[:4]
    if settings.anthropic_api_key and not force_offline:
        try:
            return _llm(question, tb, hits, focus_site, settings)
        except Exception as e:  # network/auth/rate errors -> deterministic fallback
            log.warning("assistant LLM mode failed (%s); answering offline", type(e).__name__)
    return _offline(question, tb, hits, focus_site)
