"""Release gates use a disposable Git history and in-memory PyPI responses."""

import hashlib
import io
import json
import os
import runpy
import subprocess
import time
import urllib.request
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
check_tag = runpy.run_path(SCRIPTS / "check_release_tag.py")["check_release_tag"]
verify = runpy.run_path(SCRIPTS / "verify_pypi.py")["verify"]


@pytest.mark.parametrize(
    "ref",
    ["refs/heads/main", "refs/heads/v0.1.0", "refs/tags/0.1.0", "refs/tags/v0.1.1"],
)
def test_reject_nonmatching_dispatch_refs(ref):
    with pytest.raises(ValueError, match="requires refs/tags/v0.1.0"):
        check_tag(ref, "unused", "0.1.0")


def test_dispatch_commit_must_match_tag_and_checkout_and_belong_to_main(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    for key in list(os.environ):
        if key.startswith("GIT_"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")

    def git(*args):
        return subprocess.check_output(
            ["git", "-c", "user.name=Test", "-c", "user.email=test@example.org", *args],
            text=True,
        ).strip()

    git("init", "--quiet", "--initial-branch=main")
    git("commit", "--allow-empty", "-qm", "test: create a release fixture")
    first = git("rev-parse", "HEAD")
    git("tag", "-a", "v0.1.0", "-m", "Release fixture")
    git("update-ref", "refs/remotes/origin/main", first)
    check_tag("refs/tags/v0.1.0", first, "0.1.0")

    git("commit", "--allow-empty", "-qm", "test: advance the checkout")
    second = git("rev-parse", "HEAD")
    git("tag", "v0.1.1")
    with pytest.raises(ValueError, match="HEAD differs"):
        check_tag("refs/tags/v0.1.0", first, "0.1.0")
    with pytest.raises(ValueError, match="refs/tags/v0.1.0 differs"):
        check_tag("refs/tags/v0.1.0", second, "0.1.0")
    with pytest.raises(subprocess.CalledProcessError) as error:
        check_tag("refs/tags/v0.1.1", second, "0.1.1")
    assert error.value.returncode == 1

    git("update-ref", "refs/remotes/origin/main", second)
    check_tag("refs/tags/v0.1.1", second, "0.1.1")
    git("checkout", "--quiet", "--detach", first)
    check_tag("refs/tags/v0.1.0", first, "0.1.0")


@pytest.fixture
def pypi(monkeypatch):
    files = {
        "toolframe_scheduler-0.1.0-py3-none-any.whl": b"wheel",
        "toolframe_scheduler-0.1.0.tar.gz": b"source",
    }
    urls = []
    checksums = ""
    for name, data in files.items():
        digest = hashlib.sha256(data).hexdigest()
        checksums += f"{digest}  {name}\n"
        urls.append(
            {
                "filename": name,
                "digests": {"sha256": digest},
                "yanked": False,
                "url": f"https://files.pythonhosted.org/packages/{name}",
            }
        )
    release = {
        "info": {"name": "toolframe-scheduler", "version": "0.1.0"},
        "urls": urls,
    }

    def respond(url, *, timeout):
        if url == "https://pypi.org/pypi/toolframe-scheduler/0.1.0/json":
            return io.BytesIO(json.dumps(release).encode())
        return io.BytesIO(files[url.rsplit("/", 1)[1]])

    monkeypatch.setattr(urllib.request, "urlopen", respond)
    monkeypatch.setattr(time, "sleep", lambda delay: None)
    return checksums, release, files


def test_verify_downloads_both_public_archives(pypi, tmp_path):
    checksums, _, files = pypi
    output = tmp_path / "published"
    verify("0.1.0", checksums, output)
    assert {p.name: p.read_bytes() for p in output.iterdir()} == files


def test_wait_for_the_second_file(pypi, tmp_path, monkeypatch):
    checksums, release, _ = pypi
    urls = release["urls"]
    delayed = urls.pop()
    monkeypatch.setattr(time, "sleep", lambda delay: urls.append(delayed))
    verify("0.1.0", checksums, tmp_path / "published")
    assert len(urls) == 2


def test_reject_incomplete_or_duplicated_validation_checksums(pypi, tmp_path):
    checksums, _, _ = pypi
    for invalid in ("", checksums.splitlines()[0], checksums + checksums):
        with pytest.raises(ValueError):
            verify("0.1.0", invalid, tmp_path / "published")


@pytest.mark.parametrize(
    "failure",
    ["version", "missing", "duplicate", "withdrawn", "host", "digest", "bytes"],
)
def test_reject_wrong_or_incomplete_pypi_release(pypi, tmp_path, failure):
    checksums, release, files = pypi
    first = release["urls"][0]
    if failure == "version":
        release["info"]["version"] = "0.1.1"
    elif failure == "missing":
        release["urls"].pop()
    elif failure == "duplicate":
        release["urls"].append(first)
    elif failure == "withdrawn":
        first["yanked"] = True
    elif failure == "host":
        first["url"] = "https://example.org/" + first["filename"]
    elif failure == "digest":
        first["digests"]["sha256"] = "0" * 64
    elif failure == "bytes":
        files[first["filename"]] = b"wrong download"
    with pytest.raises(ValueError):
        verify("0.1.0", checksums, tmp_path / "published")
