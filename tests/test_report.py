import json
import os
import re
from pathlib import Path

import pytest

from chronos_pager.report import fill, tables

README = Path("README.md").read_text(encoding="utf-8")


def test_the_tables_match_the_result_files() -> None:
    mbb, metrics = (json.loads(Path("results", f"{n}.json").read_text("utf-8")) for n in ("mbb", "metrics"))
    assert fill(README, tables(mbb, metrics)) == README


def test_the_example_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    found = re.search(r"```python\n(.*?)```", README, re.S)
    assert found
    monkeypatch.chdir(tmp_path)
    scope: dict[str, object] = {}
    exec(found[1], scope)
    printed = capsys.readouterr().out
    assert "chai" in printed
    assert "mint" not in printed
    assert os.path.exists("agent.db.vault")


def test_linked_files_exist() -> None:
    for target in re.findall(r"\]\((?!https?:)([^)#]+)\)", README):
        assert Path(target).exists(), target
