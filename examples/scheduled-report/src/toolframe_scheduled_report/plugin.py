"""Only the SDK is needed to consume a scheduling provider."""

from toolframe_sdk import (
    AuthorizationSpec,
    MethodSpec,
    PluginDefinition,
    Requirement,
    ScopeSpec,
    ServiceSpec,
)

NAME = "scheduled-report.reports"
READ = "scheduled-report.read"
WRITE = "scheduled-report.write"
KEY = {
    "type": "object",
    "properties": {"key": {"const": "report"}},
    "required": ["key"],
    "additionalProperties": False,
}


def endpoint(*, read_only=False, schema=KEY):
    return MethodSpec(
        audience="business",
        required_scopes=(READ if read_only else WRITE,),
        read_only=read_only,
        input_schema=schema,
        output_schema={"type": "object"},
    )


plugin = PluginDefinition(
    id="scheduled-report",
    factory="toolframe_scheduled_report.service:Reports",
    authorization=AuthorizationSpec(
        scopes={
            READ: ScopeSpec(title="Inspect report schedules and outcomes"),
            WRITE: ScopeSpec(title="Trigger, pause and resume report schedules"),
        }
    ),
    requires={"schedules": Requirement(service="scheduler.schedules", version=1)},
    services={
        NAME: ServiceSpec(
            methods={
                "get": endpoint(read_only=True),
                "history": endpoint(read_only=True),
                "trigger": endpoint(),
                "pause": endpoint(),
                "resume": endpoint(),
            }
        )
    },
)
