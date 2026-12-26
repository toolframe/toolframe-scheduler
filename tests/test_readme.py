"""Keep checkout links relative and package links usable on PyPI."""

import re
import runpy
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
check_description = runpy.run_path(ROOT / "scripts/check_artifacts.py")[
    "check_description"
]
BASE = "https://github.com/toolframe/toolframe-scheduler/blob/main/"


def test_only_repository_links_change_in_the_description(tmp_path):
    source = """[Guide](docs/guide.md#jobs) and [example](./example.md)
[Upstream](https://github.com/toolframe/toolframe-jobs#readme)
[Email](mailto:hello@example.org) and [anchor](#jobs)
![Local image](docs/banner.png) ![Banner](https://example.org/banner.png)
<img src="https://example.org/banner.png">
"""
    (tmp_path / "README.md").write_text(source)
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/guide.md").write_text("## Jobs")
    (tmp_path / "example.md").write_text("# Example")
    hatch = tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["hatch"]
    hook = hatch["metadata"]["hooks"]["fancy-pypi-readme"]
    description = source
    for rule in hook["substitutions"]:
        description = re.sub(rule["pattern"], rule["replacement"], description)
    assert description == source.replace(
        "docs/guide.md", BASE + "docs/guide.md"
    ).replace("./example.md", BASE + "example.md")
    check_description(description, tmp_path)
    with pytest.raises(AssertionError, match="Unexpected PyPI README"):
        check_description(source, tmp_path)


@pytest.mark.parametrize("target", ["missing.md", "guide.md#missing"])
def test_missing_document_and_anchor_fail_validation(tmp_path, target):
    (tmp_path / "README.md").write_text(f"[Guide]({target})")
    (tmp_path / "guide.md").write_text("## Jobs")
    with pytest.raises(AssertionError, match=target):
        check_description(f"[Guide]({BASE}{target})", tmp_path)
