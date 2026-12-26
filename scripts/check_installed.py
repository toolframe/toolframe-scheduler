"""Load the exact installed artifact and its packaged contract outside the checkout."""

import json
import sys
from importlib.metadata import distribution, version
from importlib.resources import files
from importlib.util import find_spec
from pathlib import Path


def installed_plugin(artifact, name):
    dist = distribution(f"toolframe-{name}")
    direct = json.loads(dist.read_text("direct_url.json"))
    assert Path.from_uri(direct["url"]).samefile(artifact)
    stem = f"{dist.name.replace('-', '_')}-{dist.version}"
    assert artifact.name in {f"{stem}-py3-none-any.whl", f"{stem}.tar.gz"}
    (entry,) = dist.entry_points.select(group="toolframe.plugins")
    assert (
        entry.name == name
        and entry.value == f"{dist.name.replace('-', '_')}.plugin:plugin"
    )
    assert (
        Path(find_spec(entry.module).origin)
        .resolve()
        .is_relative_to(Path(sys.prefix).resolve())
    )
    plugin = entry.load()
    assert plugin.id == name
    print(f"Loaded {name} from {artifact.name} with SDK {version('toolframe-sdk')}")
    return plugin


if __name__ == "__main__":
    scheduler = installed_plugin(Path(sys.argv[1]), "scheduler")
    assert list(scheduler.requires) == ["sql"]
    assert scheduler.requires["sql"].service == "toolframe.sql"
    assert find_spec("toolframe_jobs") is None
    resources = files("toolframe_scheduler")
    schema = json.loads(resources.joinpath("contract.json").read_bytes())
    service = scheduler.services["scheduler.schedules"]
    assert schema["version"] == service.version == 1
    assert service.methods.keys() == schema["methods"].keys()
    assert scheduler.store.migrations[0].sql == resources.joinpath("v1.sql").read_text()
    if len(sys.argv) == 3:
        report = installed_plugin(Path(sys.argv[2]), "scheduled-report")
        assert report.requires["schedules"].service == "scheduler.schedules"
        assert report.requires["jobs"].optional
    else:
        assert find_spec("toolframe_sql_sqlite") is None
        assert find_spec("toolframe_scheduled_report") is None
