"""floodalley CLI — the front door for all repeatable operations.

Grows with the project: `backfill` (M2), `train` (M4/M5), `evaluate` (M4).
"""

from __future__ import annotations

from pathlib import Path

import typer

from floodalley import DISCLAIMER, __version__
from floodalley.common.config import load_aoi

cli = typer.Typer(name="floodalley", no_args_is_help=True, help=f"floodalley — {DISCLAIMER}")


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


def main() -> None:
    cli()
