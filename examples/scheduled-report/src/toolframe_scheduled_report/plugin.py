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
    "properties": {"key": {"enum": ["report", "queued", "safe"]}},
    "required": ["key"],
    "additionalProperties": False,
}


JOB = {
    "type": "object",
    "properties": {
        "job_id": {
            "type": "string",
            "minLength": 32,
            "maxLength": 32,
            "not": {"pattern": "[^0-9a-f]"},
        }
    },
    "required": ["job_id"],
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
    config_schema={
        "type": "object",
        "properties": {
            "jobs_enabled": {"type": "boolean", "default": False},
            "fail_first": {"type": "boolean", "default": False},
        },
        "additionalProperties": False,
    },
    requires={
        "schedules": Requirement(service="scheduler.schedules", version=1),
        "jobs": Requirement(service="jobs.queue", version=1, optional=True),
    },
    services={
        NAME: ServiceSpec(
            methods={
                "get": endpoint(read_only=True),
                "history": endpoint(read_only=True),
                "job": endpoint(read_only=True, schema=JOB),
                "trigger": endpoint(),
                "pause": endpoint(),
                "resume": endpoint(),
            }
        )
    },
)
