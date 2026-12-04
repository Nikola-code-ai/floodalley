"""Assistant: golden eval (CI gate) + guardrail unit tests. Offline mode: no key, no network."""

from floodalley.assistant import golden
from floodalley.assistant.agent import REFUSAL, apply_guardrails
from floodalley.assistant.retrieval import BM25Retriever, tokenize
from floodalley.assistant.tools import Toolbox
from floodalley.common.config import Settings, load_aoi


def test_golden_set_passes() -> None:
    results = golden.run(Settings(anthropic_api_key=None), load_aoi())
    failed = {r.qid: r.failures for r in results if not r.passed}
    assert not failed, failed


def test_guardrail_replaces_any_safe_judgement() -> None:
    out = apply_guardrails("The river is low. It is safe to cross now. Enjoy.", [])
    assert "safe" not in out.lower().replace(REFUSAL.lower(), "")
    assert "Turn Around, Don't Drown" in out
    assert "safe" not in REFUSAL.lower()


def test_guardrail_flags_stale_data() -> None:
    out = apply_guardrails("Steady at 3 ft.", [{"name": "Luling", "stale": True}])
    assert "more than 2 hours old" in out


def test_place_resolution_and_nearest_gauges() -> None:
    tb = Toolbox(golden.FixtureData())
    assert tb.resolve_site("river near Wimberley?") == "08171000"
    assert tb.resolve_site("gauge 08171300") == "08171300"
    near = tb.find_gauges_near("Lockhart")
    assert near["gauges"][0]["site"] == "08172400"


def test_bm25_ranks_matching_chunk_first() -> None:
    from floodalley.assistant.agent import CORPUS_DIR
    from floodalley.assistant.corpus import load_markdown

    r = BM25Retriever(load_markdown(CORPUS_DIR))
    hits = r.search("what does a flash flood warning mean", k=3)
    assert hits[0].chunk.doc_id == "nws-watch-warning"
    assert tokenize("Rising rises") == ["ris", "ris"]
