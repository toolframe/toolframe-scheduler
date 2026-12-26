"""Load the same standalone schemas used by alternative providers."""

import json
from importlib.resources import files

from toolframe_sdk import (
    AuthorizationSpec,
    MethodSpec,
    Migration,
    PluginDefinition,
    Requirement,
    ServiceSpec,
    StoreSchema,
)

_package = files("toolframe_scheduler")
_contract = json.loads(_package.joinpath("contract.json").read_text(encoding="utf-8"))
SERVICE_NAME = _contract["service"]


def _method(spec):
    return MethodSpec(
        audience="internal",
        description=spec["description"],
        read_only=spec.get("read_only", False),
        input_schema={"$defs": _contract["$defs"], **spec["input_schema"]},
        output_schema={"$defs": _contract["$defs"], **spec["output_schema"]},
    )


service = ServiceSpec(
    version=_contract["version"],
    methods={name: _method(spec) for name, spec in _contract["methods"].items()},
)
plugin = PluginDefinition(
    id="scheduler",
    factory="toolframe_scheduler.service:Scheduler",
    authorization=AuthorizationSpec(),
    requires={"sql": Requirement(service="toolframe.sql", version=1)},
    services={SERVICE_NAME: service},
    store=StoreSchema(
        revision="v1",
        migrations=(
            Migration(
                revision="v1",
                sql=_package.joinpath("v1.sql").read_text(encoding="utf-8"),
            ),
        ),
    ),
)
