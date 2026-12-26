"""Require the dispatched tag, checkout and a commit on origin/main to agree."""

import os
import subprocess
import tomllib
from pathlib import Path


def check_release_tag(ref, sha, version):
    expected = f"refs/tags/v{version}"
    if ref != expected:
        raise ValueError(f"Publication requires {expected}")
    for revision in ("HEAD", expected):
        commit = subprocess.check_output(
            ["git", "rev-parse", "--verify", f"{revision}^{{commit}}"], text=True
        ).strip()
        if commit != sha:
            raise ValueError(f"{revision} differs from the dispatched commit")
    subprocess.run(
        ["git", "merge-base", "--is-ancestor", sha, "refs/remotes/origin/main"],
        check=True,
    )


if __name__ == "__main__":
    project = tomllib.loads(Path("pyproject.toml").read_text())["project"]
    check_release_tag(
        os.environ["GITHUB_REF"], os.environ["GITHUB_SHA"], project["version"]
    )
    print("The version tag points to the checked-out commit on origin/main.")
