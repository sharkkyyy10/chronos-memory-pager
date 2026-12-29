import json
from pathlib import Path

from chronos_pager.trace import BUDGET, record

DEMO = Path("site/public/data/trace-demo.json")


def test_the_committed_trace_is_what_the_code_records() -> None:
    demo = json.loads(DEMO.read_text(encoding="utf-8"))
    main = demo["agents"]["main"]
    assert record(demo["workload"], len(main), demo["seed"], demo["generated_by"]) == demo


def test_changes_add_up() -> None:
    demo = json.loads(DEMO.read_text(encoding="utf-8"))
    pages = {p["id"]: p for p in demo["pages"]}
    resident: set[int] = set()
    for step in demo["agents"]["main"]:
        resident = (resident | set(step.get("in", []))) - set(step.get("out", []))
        assert len(resident) == step["count"]
        assert all(pages[i]["born"] <= step["t"] for i in resident)
        assert step["tokens"] <= BUDGET
    steps = [s for agent in demo["agents"].values() for s in agent]
    assert any(s.get("fault") == "uncertainty" for s in steps)
    assert any(s.get("slept") for s in steps)
    assert any(p["by"] == "scout" for p in demo["pages"])
