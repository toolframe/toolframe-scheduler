"""Check both reproducible archives against the Scheduler package contract."""

import hashlib
import re
import sys
import tarfile
import tomllib
import zipfile
from email.parser import BytesParser
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

from packaging.requirements import Requirement
from readme_renderer.markdown import render

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "https://github.com/toolframe/toolframe-scheduler"


def check_description(description, root=ROOT):
    """Compare PyPI HTML with the original README, resolving only local links."""
    source = render((root / "README.md").read_text(encoding="utf-8"))
    assert source, "README did not render"

    def resolve(match):
        href = match.group()
        target = urlsplit(href)
        if target.scheme or target.netloc or not target.path:
            return href
        path = (root / unquote(target.path)).resolve()
        assert path.is_relative_to(root) and path.is_file(), href
        if target.fragment:
            page = render(path.read_text(encoding="utf-8"))
            assert f'id="user-content-{unquote(target.fragment)}"' in page, href
        return urljoin(f"{REPOSITORY}/blob/main/", href)

    expected = re.sub(r'(?<=href=")[^"]+', resolve, source)
    assert render(description) == expected, "Unexpected PyPI README content or links"


def check_metadata(data, project):
    metadata = BytesParser().parsebytes(data)
    assert metadata["Description-Content-Type"] == "text/markdown"
    check_description(metadata.get_payload(decode=True).decode("utf-8"))
    assert metadata["Name"] == project["name"] == "toolframe-scheduler"
    assert metadata["Version"] == project["version"]
    assert metadata["Requires-Python"] == project["requires-python"]
    assert metadata["Author-email"] == "byfb <62798989+byfb@users.noreply.github.com>"
    assert metadata["License-Expression"] == "Apache-2.0"
    assert set(metadata.get_all("License-File")) == {"LICENSE", "NOTICE"}
    assert set(metadata.get_all("Project-URL")) == {
        f"Homepage, {REPOSITORY}",
        f"Repository, {REPOSITORY}",
        f"Documentation, {REPOSITORY}#readme",
        f"Issues, {REPOSITORY}/issues",
    }
    requirements = {Requirement(spec) for spec in metadata.get_all("Requires-Dist")}
    assert requirements == {Requirement(spec) for spec in project["dependencies"]}
    assert {req.name for req in requirements} == {
        "toolframe-sdk",
        "croniter",
        "jsonschema",
        "tzdata",
    }
    assert not any(req.url for req in requirements)


def check_artifacts(dist, rebuild):
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    stem = f"toolframe_scheduler-{project['version']}"
    wheel = f"{stem}-py3-none-any.whl"
    sdist = f"{stem}.tar.gz"
    for directory in (dist, rebuild):
        assert {p.name for p in directory.iterdir()} == {wheel, sdist}
    for name in (wheel, sdist):
        digest = hashlib.sha256((dist / name).read_bytes()).hexdigest()
        assert digest == hashlib.sha256((rebuild / name).read_bytes()).hexdigest(), name
        print(f"Reproduced {name} SHA-256 {digest}")

    package = ROOT / "src" / "toolframe_scheduler"
    sources = {
        path.relative_to(ROOT / "src").as_posix(): path.read_bytes()
        for path in package.rglob("*")
        if path.is_file() and path.suffix in {".py", ".sql", ".json"}
    }
    assert {
        "toolframe_scheduler/contract.json",
        "toolframe_scheduler/v1.sql",
    } <= sources.keys()
    dist_info = f"{stem}.dist-info"
    with zipfile.ZipFile(dist / wheel) as archive:
        check_metadata(archive.read(f"{dist_info}/METADATA"), project)
        assert all(
            name in sources or name.startswith(f"{dist_info}/")
            for name in archive.namelist()
        )
        for name, data in sources.items():
            assert archive.read(name) == data, name
        for name in ("LICENSE", "NOTICE"):
            assert (
                archive.read(f"{dist_info}/licenses/{name}")
                == (ROOT / name).read_bytes()
            )

    with tarfile.open(dist / sdist) as archive:

        def read(name):
            with archive.extractfile(f"{stem}/{name}") as stream:
                return stream.read()

        check_metadata(read("PKG-INFO"), project)
        for name, data in sources.items():
            assert read("src/" + name) == data, name
        for name in ("LICENSE", "NOTICE", "pyproject.toml", "README.md", "uv.lock"):
            assert read(name) == (ROOT / name).read_bytes(), name
        forbidden = {
            ".git",
            ".local",
            ".issues",
            ".worktrees",
            ".venv",
            "__pycache__",
            "build",
            "dist",
        }
        for member in archive:
            path = Path(member.name)
            assert member.isfile() and path.is_relative_to(stem)
            assert not (forbidden | {".."}).intersection(path.parts), member.name


if __name__ == "__main__":
    check_artifacts(*(Path(arg) for arg in sys.argv[1:]))
