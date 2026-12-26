"""Exercise the same branch check used by contributors and pull requests."""

import subprocess
import sys
from pathlib import Path

import pytest

CHECK = Path(__file__).resolve().parents[1] / "scripts" / "check_branch_name.py"


@pytest.mark.parametrize(
    "name",
    ["main", "feat/monthly", "fix/slot-1", "chore/ci", "release/v0.1.0-rc.1"],
)
def test_accept_work_branches_and_main(name):
    subprocess.run([sys.executable, "-I", CHECK, name], check=True)


@pytest.mark.parametrize(
    "name",
    [
        "master",
        "feature/monthly",
        "chore/",
        "feat/Foo",
        "feat/a/b",
        "fix/v1.0",
        "chore/a--b",
        "release/a.-b",
        "release/-a",
        "release/a.",
        "refs/pull/12/merge",
    ],
)
def test_reject_invalid_branch_names(name):
    result = subprocess.run(
        [sys.executable, "-I", CHECK, name], check=False, text=True, capture_output=True
    )
    assert result.returncode == 1
    assert "Invalid branch" in result.stderr
