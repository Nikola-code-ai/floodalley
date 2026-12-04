"""floodalley CLI — the front door for all repeatable operations.

Model training: `floodalley train`; scoring: `floodalley eval run`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from floodalley import DISCLAIMER, __version__
from floodalley.common.config import AoiConfig, Settings, load_aoi
from floodalley.common.logging import setup_logging

cli = typer.Typer(name="floodalley", no_args_is_help=True, help=f"floodalley — {DISCLAIMER}")
ingest_app = typer.Typer(no_args_is_help=True, help="One-shot ingestion runs (CronJob targets).")
backfill_app = typer.Typer(no_args_is_help=True, help="Resumable historical backfills.")
features_app = typer.Typer(no_args_is_help=True, help="Feature pipeline (Spark + Delta).")
eval_app = typer.Typer(no_args_is_help=True, help="Event library + model evaluation (MLflow).")
cli.add_typer(ingest_app, name="ingest")
cli.add_typer(backfill_app, name="backfill")
cli.add_typer(features_app, name="features")
cli.add_typer(eval_app, name="eval")


def _ctx() -> tuple[Settings, AoiConfig]:
    setup_logging()
    settings = Settings()
    return settings, load_aoi(settings.aoi_path)


@cli.command()
def info(aoi_path: Path = Path("configs/aoi.yaml")) -> None:
    """Show version and the active area of interest."""
    aoi = load_aoi(aoi_path)
    typer.echo(f"floodalley {__version__}")
    for key, phase in aoi.active_phases.items():
        typer.echo(f"Phase {key}: {phase.name} (HUC8 {', '.join(phase.huc8)})")
    typer.echo(f"gauges configured: {len(aoi.gauges)}")
    typer.echo(f"note: {DISCLAIMER}")


@cli.command()
def api(host: str = "127.0.0.1", port: int = 8010, reload: bool = True) -> None:
    """Run the API locally (development)."""
    import uvicorn

    uvicorn.run("floodalley.serving.app:app", host=host, port=port, reload=reload)


@ingest_app.command("usgs")
def ingest_usgs() -> None:
    """Latest gauge readings -> Postgres (cadence: ~5 min)."""
    from floodalley.ingest import usgs

    settings, aoi = _ctx()
    typer.echo(f"upserted {usgs.sync_latest(settings, aoi)} readings")


@ingest_app.command("nws")
def ingest_nws() -> None:
    """Active NWS alerts for AOI counties -> Postgres (cadence: 1-2 min)."""
    from floodalley.ingest import nws

    settings, aoi = _ctx()
    active, gone = nws.sync(settings, aoi)
    typer.echo(f"{active} active AOI alerts, {gone} deactivated")


@ingest_app.command("nwps")
def ingest_nwps() -> None:
    """NWPS flood categories + topology -> Postgres (cadence: daily)."""
    from floodalley.ingest import nwps

    settings, aoi = _ctx()
    typer.echo(f"synced {nwps.sync(settings, aoi)} NWPS gauges")


@ingest_app.command("mrms")
def ingest_mrms(max_files: int = 12) -> None:
    """New MRMS radar files -> raw zone (cadence: 2-10 min)."""
    from floodalley.ingest import mrms

    settings, aoi = _ctx()
    typer.echo(f"processed {mrms.sync(settings, aoi, max_files=max_files)}")


@ingest_app.command("all")
def ingest_all() -> None:
    """Run every ingest once (dev convenience)."""
    from floodalley.ingest import mrms, nwps, nws, usgs

    settings, aoi = _ctx()
    typer.echo(f"usgs: {usgs.sync_latest(settings, aoi)} readings")
    typer.echo(f"nws: {nws.sync(settings, aoi)}")
    typer.echo(f"nwps: {nwps.sync(settings, aoi)} gauges")
    typer.echo(f"mrms: {mrms.sync(settings, aoi)}")


@backfill_app.command("gauges")
def backfill_gauges(
    site: Annotated[
        list[str] | None, typer.Option(help="USGS site number(s); default = all AOI gauges")
    ] = None,
    start_year: Annotated[int | None, typer.Option(help="Override resume point")] = None,
    end_year: Annotated[int | None, typer.Option(help="Default: current year")] = None,
) -> None:
    """Full-depth IV history -> raw zone. Resumable (watermark per site)."""
    from floodalley.ingest import usgs

    settings, aoi = _ctx()
    totals = usgs.backfill(
        settings, aoi, sites=site or None, start_year=start_year, end_year=end_year
    )
    for s, n in totals.items():
        typer.echo(f"{s}: {n} rows")


@backfill_app.command("mrms")
def backfill_mrms(
    start: Annotated[
        str | None, typer.Option(help="YYYY-MM; default: resume from watermark")
    ] = None,
    end: Annotated[str | None, typer.Option(help="YYYY-MM; default: last complete month")] = None,
) -> None:
    """Hourly MRMS archive (dynamical.org, 2014-11 ->) -> raw zone. Resumable."""
    from floodalley.ingest import mrms_history

    settings, aoi = _ctx()
    totals = mrms_history.backfill(settings, aoi, start=start, end=end)
    for month, n in totals.items():
        typer.echo(f"{month}: {n} wet cells")


@features_app.command("basins")
def features_basins() -> None:
    """Fetch NLDI upstream basins + build the MRMS cell-membership table (one-time)."""
    from floodalley.features import basins

    settings, aoi = _ctx()
    df = basins.build(settings, aoi)
    typer.echo(f"membership rows: {len(df)} across {df['site'].nunique()} basins")


@features_app.command("build")
def features_build(
    step: Annotated[
        list[str] | None, typer.Option(help="gauge | rain | training (default: all, in order)")
    ] = None,
) -> None:
    """Run the Spark feature pipeline: raw zone -> curated Delta tables."""
    from floodalley.spark_jobs import features

    settings, aoi = _ctx()
    steps = step or ["gauge", "rain", "training"]
    unknown = set(steps) - set(features.STEPS)
    if unknown:
        raise typer.BadParameter(f"unknown step(s): {', '.join(sorted(unknown))}")
    features.run(settings, aoi, steps)
    typer.echo(f"completed: {', '.join(steps)}")


@eval_app.command("events")
def eval_events() -> None:
    """Build the flood-event library from the gauge record."""
    from floodalley.eval import events

    settings, _ = _ctx()
    df = events.build(settings)
    typer.echo(df.to_string(index=False, max_colwidth=20))


@eval_app.command("run")
def eval_run(
    model: Annotated[str, typer.Argument(help="persistence | rate_of_rise | nowcast")],
) -> None:
    """Score a baseline or the exported nowcast model on the held-out test years (MLflow)."""
    from floodalley.eval import baselines, harness
    from floodalley.models import dataset
    from floodalley.models import features as F

    settings, aoi = _ctx()
    if model == "nowcast":
        from floodalley.models.runtime import OnnxNowcaster

        nc = OnnxNowcaster(settings.model_dir)
        predictor, stats = harness.quantile_predictor(nc, nc.stats), nc.stats
    elif model in baselines.MODELS:
        years = [
            y for y in dataset.available_years(settings) if y not in F.TEST_YEARS | F.VAL_YEARS
        ]
        stats = dataset.training_site_stats(settings, aoi, years)
        predictor = harness.baseline_predictor(model)
    else:
        raise typer.BadParameter(f"unknown model: {model}")
    results = harness.evaluate(settings, aoi, model, predictor, stats)
    for key, value in sorted(results.items()):
        typer.echo(f"{key:>24}: {value:.3f}")


@cli.command()
def train(
    config: Annotated[Path, typer.Option(help="Training config YAML")] = Path("configs/train.yaml"),
) -> None:
    """Train + evaluate the model ladder (LightGBM, LSTM -> ONNX); register in MLflow."""
    from floodalley.training import train as train_mod

    settings, aoi = _ctx()
    summary = train_mod.run(settings, aoi, config)
    typer.echo(train_mod.summary_table(summary))
    typer.echo(f"model version: {summary['version']}")


online_app = typer.Typer(no_args_is_help=True, help="Online feature path (CronJob target).")
replay_app = typer.Typer(no_args_is_help=True, help="Historical replay bundles for the map.")
assistant_app = typer.Typer(no_args_is_help=True, help="'Ask the river' assistant.")
cli.add_typer(online_app, name="online")
cli.add_typer(replay_app, name="replay")
cli.add_typer(assistant_app, name="assistant")


@online_app.command("refresh")
def online_refresh() -> None:
    """Live gauges + radar -> model inputs in Postgres (cadence: 10 min)."""
    from floodalley.serving import online

    settings, aoi = _ctx()
    typer.echo(online.refresh(settings, aoi))


@replay_app.command("build")
def replay_build() -> None:
    """Write replay bundles (observed + replayed forecasts + radar) to web/public/replay."""
    from floodalley.serving import replay

    settings, aoi = _ctx()
    for path in replay.build_all(settings, aoi):
        typer.echo(f"wrote {path} ({path.stat().st_size / 1024:.0f} KB)")


@assistant_app.command("ask")
def assistant_ask(
    question: str, offline: Annotated[bool, typer.Option(help="Skip the LLM")] = False
) -> None:
    """Ask a question against live data (needs the local stack)."""
    from floodalley.assistant.agent import answer
    from floodalley.serving.service import GaugeService

    settings, aoi = _ctx()
    a = answer(question, settings, aoi, GaugeService(settings, aoi), force_offline=offline)
    typer.echo(f"[{a.mode}] {a.text}")
    for i, c in enumerate(a.citations, 1):
        typer.echo(f"  [{i}] {c['title']} — {c['url']} ({c['as_of']})")
    for t in a.data_timestamps:
        typer.echo(f"  data: {t}")


@assistant_app.command("eval")
def assistant_eval() -> None:
    """Golden question set (eval/assistant_golden.yaml): grounding, citations, guardrails."""
    from floodalley.assistant import golden

    settings, aoi = _ctx()
    results = golden.run(settings, aoi)
    for r in results:
        typer.echo(
            f"{'PASS' if r.passed else 'FAIL'} {r.qid}" + (f"  {r.failures}" if r.failures else "")
        )
    passed = sum(r.passed for r in results)
    typer.echo(f"{passed}/{len(results)} passed")
    if passed < len(results):
        raise typer.Exit(code=1)


@cli.command()
def freshness() -> None:
    """Check every source's watermark against its expected cadence (exit 1 if stale)."""
    from floodalley.ingest import freshness as fr

    settings, _ = _ctx()
    rows = fr.report(settings)
    stale = False
    for r in rows:
        status = "OK   " if r.ok else "STALE"
        age = f"{r.age.total_seconds() / 60:.0f} min" if r.age is not None else "never ran"
        typer.echo(f"{status} {r.source}/{r.key:<12} age {age:>10} (allowed {r.allowed})")
        stale = stale or not r.ok
    if stale:
        raise typer.Exit(code=1)


def main() -> None:
    cli()
