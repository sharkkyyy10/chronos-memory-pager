"""The tables in the README, written from the committed result files."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any, Final

START: Final = "<!-- results: start -->"
END: Final = "<!-- results: end -->"

NAMES: Final = {
    "ours": "**ours**",
    "baseline:always_retrieve": "fetch at every step",
    "baseline:no_consolidation": "ours, nothing retired or compacted",
    "baseline:paging_lru": "fault on unknown names only, LRU",
    "baseline:recency_only": "newest memories only",
    "ablation:no_sleep": "ours, without sleep",
    "ablation:always_retrieve_ours": "ours, but fetching at every step",
}
ERASERS: Final = {
    "ours": "**ours**",
    "baseline:raw_delete_only": "delete the memory only",
    "baseline:cascade_delete": "delete it and everything derived from it",
}


def _table(head: Sequence[str], rows: Iterable[Sequence[str]]) -> list[str]:
    rule = ["---", *["---:"] * (len(head) - 1)]
    return ["| " + " | ".join(row) + " |" for row in (head, rule, *rows)]


def _percent(value: float) -> str:
    return f"{100 * value:.1f}%"


def tables(mbb: dict[str, Any], metrics: dict[str, Any]) -> str:
    recall = {(r["method"], p["budget"]): p for r in mbb["runs"] for p in r["points"]}
    totals = {(r["method"], r["budget"]): r for r in metrics["rows"] if r["workload"] == "all"}
    budgets = sorted({budget for _, budget in totals})
    head = ["Tokens of context", *map(str, budgets)]
    n = min(p["n"] for p in recall.values())
    out = [f"Recall of the current value, at least {n:,} questions per number:", ""]
    out += _table(head, ([NAMES[m], *(_percent(recall[m, b]["quality"]) for b in budgets)] for m in NAMES))
    out += ["", "Tokens loaded into the context per step:", ""]
    out += _table(
        head,
        ([NAMES[m], *(f"{totals[m, b]['loaded_tokens_per_step']:.0f}" for b in budgets)] for m in NAMES),
    )
    erased = metrics["erasure"]["rows"]
    sizes = sorted({r["budget"] for r in erased})
    found = {(r["method"], r["budget"]): r for r in erased}
    each = min(r["n"] for r in erased)
    out += ["", f"Erased sentences that can still be read, {each} erasures per number:", ""]
    out += _table(
        ["Tokens per summary", *map(str, sizes), "in an old backup"],
        (
            [
                name,
                *(_percent(found[m, s]["quality"]) for s in sizes),
                _percent(max(found[m, s]["backup_residue"] for s in sizes)),
            ]
            for m, name in ERASERS.items()
        ),
    )
    return "\n".join(out)


def fill(readme: str, text: str) -> str:
    """The README with its tables replaced."""
    before, rest = readme.split(START)
    return f"{before}{START}\n\n{text}\n\n{END}{rest.split(END)[1]}"
