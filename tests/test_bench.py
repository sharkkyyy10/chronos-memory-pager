import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from chronos_pager import residue
from chronos_pager.bench import METHODS, Plan, document, measure
from chronos_pager.cli import app

TINY = Plan((128, 512), 400, 1, workloads=("assistant",), knobs={"fault_k": (3.0,)}, erasures=10)


def test_rows_are_complete_bounded_and_reproducible() -> None:
    results = measure(TINY, 5, workers=4)
    assert results == measure(TINY, 5, workers=2)
    rows = results.recall
    assert len(rows) == 2 * 2 * len(METHODS)
    for row in rows:
        assert row["context_tokens_per_step"] <= row["budget"]
        assert row["ci_low"] <= row["quality"] <= row["ci_high"]
        assert row["quality"] + row["stale_rate"] <= 1
    by = {(r["method"], r["budget"]): r for r in rows if r["workload"] == "all"}
    assert by["baseline:recency_only", 512]["loaded_tokens_per_step"] == 0
    assert by["baseline:always_retrieve", 512]["fault_rate"] == 1
    runs = document(results, 5, "test")["runs"]
    assert [r["method"] for r in runs] == list(METHODS)
    assert all(len(r["points"]) == 2 for r in runs)
    assert [(r["knob"], r["value"]) for r in results.knobs] == [("fault_k", 3.0)]


def test_nothing_is_left_after_an_erasure_except_in_the_baselines() -> None:
    jobs = residue.requests((96,), 600, 25, 5)
    rows = {r["method"]: r for r in residue.rows(jobs, [residue.measure(job) for job in jobs], 5)}
    assert rows["ours"]["quality"] == rows["ours"]["backup_residue"] == 0
    assert rows["ours"]["verified"] == rows["ours"]["n"] == 75
    assert rows["ours"]["summaries_lost"] > 0
    assert rows["baseline:raw_delete_only"]["quality"] > 0
    assert rows["baseline:cascade_delete"]["quality"] == 0
    assert rows["baseline:cascade_delete"]["backup_residue"] == 1


def test_simulate_writes_one_line_per_step(tmp_path: Path) -> None:
    out = tmp_path / "run.jsonl"
    result = CliRunner().invoke(app, ["simulate", "--steps", "200", "--budget", "300", "--out", str(out)])
    assert result.exit_code == 0, result.output
    rows = [json.loads(line) for line in out.read_text().splitlines()]
    assert [r["t"] for r in rows] == list(range(200))
    assert all(r["context_tokens"] <= 300 for r in rows)
    assert any("gold" in r for r in rows)


@pytest.mark.parametrize("args", [["--workload", "x"], ["--method", "x"]])
def test_simulate_refuses_unknown_names(args: list[str], tmp_path: Path) -> None:
    assert CliRunner().invoke(app, ["simulate", "--out", str(tmp_path / "x"), *args]).exit_code == 2


def test_committed_details_match_the_committed_benchmark() -> None:
    mbb = json.loads(Path("results/mbb.json").read_text(encoding="utf-8"))
    rows = json.loads(Path("results/metrics.json").read_text(encoding="utf-8"))["rows"]
    quality = {(r["method"], r["budget"]): r["quality"] for r in rows if r["workload"] == "all"}
    assert {(r["method"], p["budget"]): p["quality"] for r in mbb["runs"] for p in r["points"]} == quality
    assert "--full" in mbb["generated_by"]
    assert mbb["extra_tasks"][0]["task"] == "erasure_residue"
    site = Path("site/public/data/metrics.json").read_text(encoding="utf-8")
    assert site == Path("results/metrics.json").read_text(encoding="utf-8")
