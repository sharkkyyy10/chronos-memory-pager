"""Command line interface."""

from __future__ import annotations

import json
import os
from dataclasses import replace
from pathlib import Path
from typing import Any

import typer

from chronos_pager import __version__, host, mbb
from chronos_pager import bench as bench_module
from chronos_pager import report as report_module
from chronos_pager.api import Pager
from chronos_pager.counterfactual import compare
from chronos_pager.store import Store
from chronos_pager.trace import record, record_whatif
from chronos_pager.workload import DOMAINS, make_history

app = typer.Typer(no_args_is_help=True, add_completion=False)

WORKLOAD = typer.Option("assistant", help=f"One of: {', '.join(DOMAINS)}.")


def _check_workload(name: str) -> None:
    if name not in DOMAINS:
        raise typer.BadParameter(f"workload must be one of: {', '.join(DOMAINS)}")


def _write_compact(data: dict[str, Any], out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    out.write_text(text + "\n", encoding="utf-8")
    typer.echo(f"wrote {out}")


@app.command()
def version() -> None:
    """Print the version."""
    typer.echo(__version__)


@app.command()
def simulate(
    out: Path = typer.Option(..., help="Where to write one JSON object per step."),
    workload: str = WORKLOAD,
    steps: int = typer.Option(5000, min=1),
    seed: int = typer.Option(3),
    method: str = typer.Option("ours", help=f"One of: {', '.join(bench_module.METHODS)}."),
    budget: int = typer.Option(2000, min=1, help="Context budget in tokens."),
) -> None:
    """Play one synthetic history and log every step."""
    _check_workload(workload)
    if method not in bench_module.METHODS:
        raise typer.BadParameter(f"method must be one of: {', '.join(bench_module.METHODS)}")
    pager = Pager(":memory:", config=replace(bench_module.METHODS[method], context_budget_tokens=budget))
    out.parent.mkdir(parents=True, exist_ok=True)
    asked = right = faults = 0
    with out.open("w", encoding="utf-8") as file:
        for outcome in host.run(pager, make_history(workload, steps, seed), seed):
            probe, fault = outcome.step.probe, outcome.contexts[0].fault
            row = {
                "t": outcome.step.t,
                "query": outcome.step.query,
                "uncertainty": round(outcome.uncertainty, 4),
                "fault": fault.reason if fault else None,
                "context_tokens": outcome.context.tokens,
                "loaded_tokens": outcome.loaded_tokens,
                "resident": outcome.context.ids,
            }
            if probe:
                row |= {"gold": probe.gold, "answer": outcome.answer, "correct": outcome.correct}
            file.write(json.dumps(row) + "\n")
            asked += probe is not None
            right += outcome.correct
            faults += outcome.faulted
    typer.echo(f"{right} of {asked} probes answered correctly, {faults} faults in {steps} steps; wrote {out}")


@app.command()
def trace(
    out: Path = typer.Option(..., help="Where to write the trace."),
    workload: str = WORKLOAD,
    steps: int = typer.Option(800, min=16),
    seed: int = typer.Option(3),
) -> None:
    """Record a run, with a fork, for the figure on the site."""
    _check_workload(workload)
    command = f"chronos-pager trace --workload {workload} --steps {steps} --seed {seed} --out {out}"
    _write_compact(record(workload, steps, seed, command), out)


def _open(db: Path) -> Store:
    if not db.exists():
        raise typer.BadParameter(f"{db} does not exist")
    return Store(db)


@app.command()
def erase(
    pages: list[int] = typer.Argument(..., help="Ids of written pages."),
    db: Path = typer.Option(..., help="The memory's database; its key file lies beside it."),
) -> None:
    """Destroy pages, and with them everything derived from them. There is no way back."""
    store = _open(db)
    try:
        receipt = store.erase(pages, max((p.last_access for p in store.pages.values()), default=0))
    except (KeyError, ValueError) as error:
        typer.echo(f"nothing erased: {error}", err=True)
        raise typer.Exit(1) from None
    finally:
        store.close()
    typer.echo(f"erased pages {', '.join(map(str, receipt.pages))}")
    typer.echo(f"receipt {receipt.hash}")


@app.command()
def verify_erasure(
    page: int = typer.Argument(..., help="Id of an erased page."),
    db: Path = typer.Option(..., help="The memory's database; its key file lies beside it."),
) -> None:
    """Check that no key that still exists can decrypt a page or anything derived from it."""
    store = _open(db)
    verdict = store.verify_erasure(page)
    store.close()
    for problem in verdict.problems:
        typer.echo(f"FAILED: {problem}")
    if not verdict.ok:
        raise typer.Exit(1)
    pages = ", ".join(map(str, verdict.pages))
    typer.echo(f"OK: none of {verdict.keys_tried} keys opens pages {pages}; the receipt chain is intact")


def whatif(
    without: list[int] = typer.Option([], help="Id of a page the agent never saw. May be repeated."),
    db: Path | None = typer.Option(None, help="The memory's database; its key file lies beside it."),
    namespace: str = typer.Option("main", help="The agent to ask about."),
    keep: str | None = typer.Option(None, help="Keep the fork under this name instead of dropping it."),
    out: Path | None = typer.Option(None, help="Without --db: record the comparison for the site here."),
    workload: str = WORKLOAD,
    steps: int = typer.Option(600, min=400),
    seed: int = typer.Option(3),
) -> None:
    """Show what an agent would believe if it had never seen some pages."""
    if db is None:
        if out is None or without or keep:
            raise typer.BadParameter("give --db and --without, or --out to record a synthetic history")
        _check_workload(workload)
        command = f"chronos-pager whatif --workload {workload} --steps {steps} --seed {seed} --out {out}"
        _write_compact(record_whatif(workload, steps, seed, command), out)
        return
    if not without:
        raise typer.BadParameter("--without is missing")
    store = _open(db)
    try:
        if namespace not in store.namespaces():
            raise typer.BadParameter(
                f"no agent called {namespace}; there are: {', '.join(store.namespaces())}"
            )
        pager = Pager(store, namespace)
        fork = pager.fork(keep, without=without)
        difference = compare(pager, fork)
        typer.echo(json.dumps(difference.as_json(), ensure_ascii=False, indent=2))
        if keep is None:
            store.drop(fork.namespace)
    except (KeyError, ValueError) as error:
        typer.echo(f"no fork made: {error}", err=True)
        raise typer.Exit(1) from None
    finally:
        store.close()


if os.environ.get("MOONSHOT", "1") == "1":
    app.command()(whatif)


@app.command()
def report(
    readme: Path = typer.Option(Path("README.md"), help="The file whose tables are replaced."),
    results: Path = typer.Option(Path("results"), help="Where mbb.json and metrics.json are."),
) -> None:
    """Write the README's tables from the result files."""
    mbb_file, metrics = (
        json.loads((results / name).read_text(encoding="utf-8")) for name in ("mbb.json", "metrics.json")
    )
    text = report_module.fill(readme.read_text(encoding="utf-8"), report_module.tables(mbb_file, metrics))
    readme.write_text(text, encoding="utf-8")
    typer.echo(f"wrote {readme}")


@app.command()
def bench(
    out: Path = typer.Option(
        ..., help="Where to write the MBB document; details go to metrics.json beside it."
    ),
    quick: bool = typer.Option(False, "--quick", help="Small run for the quality gate."),
    full: bool = typer.Option(False, "--full", help="The run behind the committed results."),
    seed: int = typer.Option(1234, help="Seed of workloads and intervals."),
) -> None:
    """Run the benchmark and write an MBB document."""
    if quick == full:
        raise typer.BadParameter("choose exactly one of --quick and --full")
    plan, mode = (bench_module.QUICK, "--quick") if quick else (bench_module.FULL, "--full")
    command = f"chronos-pager bench {mode} --out {out}"
    results = bench_module.measure(plan, seed)
    mbb.write(bench_module.document(results, seed, command), out)
    mbb.write(bench_module.details(results, plan, command), out.with_name("metrics.json"))
    typer.echo(f"wrote {out} and {out.with_name('metrics.json')}")
