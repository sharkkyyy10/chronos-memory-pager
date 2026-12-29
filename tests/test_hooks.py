"""The commit hooks must hold for large commits too."""

import os
import shutil
import subprocess
from pathlib import Path

HOOKS = Path(__file__).parent.parent / "scripts" / "hooks"


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(["git", *args], cwd=repo, env=env, capture_output=True, text=True)


def _repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.name", "tester")
    _git(tmp_path, "config", "user.email", "tester@example.invalid")
    shutil.copytree(HOOKS, tmp_path / "hooks")
    _git(tmp_path, "config", "core.hooksPath", "hooks")
    (tmp_path / ".git" / "info" / "blocked-terms").write_text("forbidden phrase\n")
    return tmp_path


def _commit(repo: Path, name: str, text: str, message: str = "test: add file") -> int:
    (repo / name).write_text(text)
    _git(repo, "add", name)
    return _git(repo, "commit", "-m", message).returncode


def test_clean_commit_passes(tmp_path: Path) -> None:
    assert _commit(_repo(tmp_path), "a.txt", "hello\n") == 0


def test_blocked_term_in_a_large_diff_is_found(tmp_path: Path) -> None:
    filler = "an ordinary line of text\n" * 40_000
    assert _commit(_repo(tmp_path), "a.txt", "a forbidden phrase\n" + filler) != 0


def test_token_in_a_large_diff_is_found(tmp_path: Path) -> None:
    filler = "an ordinary line of text\n" * 40_000
    assert _commit(_repo(tmp_path), "a.txt", "ghp_" + "a" * 36 + "\n" + filler) != 0


def test_env_files_and_trailers_are_rejected(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    assert _commit(repo, ".env.local", "A=1\n") != 0
    _git(repo, "reset", "-q")
    assert _commit(repo, "b.txt", "x\n", "test: b\n\nCo-Authored-By: someone") != 0
