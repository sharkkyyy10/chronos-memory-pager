"""Command line interface."""

from __future__ import annotations

from pathlib import Path

import typer

from chronos_pager import __version__, mbb
from chronos_pager import bench as bench_module

app = typer.Typer(no_args_is_help=True, add_completion=False)


@app.command()
def version() -> None:
    """Print the version."""
    typer.echo(__version__)


@app.command()
def bench(
    out: Path = typer.Option(..., help="Where to write the MBB document."),
    quick: bool = typer.Option(False, "--quick", help="Small run for the quality gate."),
    full: bool = typer.Option(False, "--full", help="The run behind the committed results."),
    seed: int = typer.Option(1234, help="Seed of workloads and intervals."),
) -> None:
    """Run the benchmark and write an MBB document."""
    if quick == full:
        raise typer.BadParameter("choose exactly one of --quick and --full")
    mode = "--quick" if quick else "--full"
    mbb.write(
        bench_module.bench(100 if quick else 2000, seed, f"chronos-pager bench {mode} --out {out}"), out
    )
    typer.echo(f"wrote {out}")
