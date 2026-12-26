# scheduler.schedules v1

Any ordinary Toolframe business plugin can provide this service. Consumers need
only the SDK. The [wire contract](../src/toolframe_scheduler/contract.json)
contains the method names, input and output JSON Schemas, defaults and limits.
Send a JSON object per method. All methods are internal. Only `get` and
`history` are read-only.

## Bind a consumer

Declare an alias in the consuming plugin's `PluginDefinition`.

```python
from toolframe_sdk import Requirement

requires = {"schedules": Requirement(service="scheduler.schedules", version=1)}
```

With one matching service, Core resolves the alias automatically. When several
plugins provide it, select one in `toolframe.toml`. The per-consumer entry
takes precedence over the service default.

```toml
[bindings]
"scheduler.schedules" = "scheduler"
"scheduled-report/schedules" = "another-scheduler"
```

Enable the chosen provider, review `toolframe --home APP plan`, then apply
the reviewed plan with `toolframe --home APP apply --plan-id PLAN_ID`.
Bindings route new calls. Switching providers does not transfer schedules,
history or outstanding leases. Drain the old owner and reconcile those records
before changing a live binding.

Call the alias from an admitted task or service method. Activation and health
probes cannot perform writes. A business plugin that declares `reports.run`
as a write scope could register a schedule and poll it as follows.

```python
async def poll(context):
    await context.call("schedules", "register", {
        "key": "summary", "interval_seconds": 10800,
        "write_scope": "reports.run", "misfire": "latest",
    })
    event = await context.call("schedules", "claim", {"key": "summary"})
    if event is None:
        return
    await context.call("schedules", "finish", {
        "event_id": event["id"], "token": event["token"],
        "status": "succeeded", "detail": f"Summary for {event['scheduled_at']}",
    })
```

## Authority

Use only Core's `call_info.application_id` and immediate `owner` for the
namespace. Require an admitted root, generation and live deadline. Reject
caller-supplied identity fields. A new generation can resume its own records.
The owner must expose visitor operations through scoped business methods.
Leave `public_api=False` and require the registered write scope on each
mutating entrance. Never forward arbitrary method names or claims to visitors.

For visitor writes, pass the consumer's declared business scope as
`write_scope` at registration. Validate ownership against Core's scope catalog,
persist the choice and check the admitted principal on every visitor mutation.
Both the consumer entrance and the provider must require the exact scope in
`principal.scopes`, such as `reports.run`. Anonymous and public principals
cannot write. Require an explicit grant in both protected and public modes.
Core can set `all_business` on a signed-in reader in public mode. Plugins
cannot distinguish that effective permission from a dynamic grant, so
`all_business` alone never authorizes schedule writes.

Omitting the scope restricts writes to owner tasks, local control and
operators. Only those callers can `claim` or `finish`. A consumer controls
its own business code and its choice of write scope. Grant scopes and install
plugins accordingly.

## Methods and records

The entire key must match `[a-z][a-z0-9-]{0,63}`. Keys and identifiers reject
whitespace, including a trailing newline. Omit unused optional inputs.
Timestamps are UTC Unix seconds. See [timing and recovery](timing.md).

| Method | Parameters | Result |
| --- | --- | --- |
| `register` | `key`, either `interval_seconds` (1–31536000) or both `cron` and `timezone`, plus the options below | Schedule |
| `get` | `key` | Schedule |
| `pause` | `key` | Schedule with `next_at` null |
| `resume` | `key` | Schedule on the original grid, skipping paused slots |
| `trigger` | `key` | One pending manual event, even while paused |
| `claim` | `key`, optional `lease_seconds` (1–3600, default 30) | One claimed event with a private `token`, or null |
| `finish` | `event_id`, `token`, `status`, optional `detail` (up to 256 characters), `job_id` only and always for `enqueued` | Event |
| `history` | `key`, optional `limit` (1–100, default 50) | `{"events": [...]}`, newest triggers first, without tokens |

A schedule returns `key`, `source`, `interval_seconds`, `cron`, `timezone`,
`paused`, `next_at` and all options. Unused fields are null. Registration
options are `delivery` (`direct` by default or `jobs`), `write_scope`,
`misfire` (`skip` by default, `latest` or `catch_up`), `catch_up_limit` (1–50,
default 1) and `grace_seconds` (0–3600, default 1, at most one interval or
59 for cron). Re-registering the same definition preserves progress and pause
state. Changed definitions require a different key. Pause and resume are
idempotent. Pause leaves pending and leased events intact. Manual triggers
leave the next slot unchanged. Each accepted trigger creates a new event.

An event contains `id` (32 lowercase hexadecimal characters), `source`,
`key`, `kind` (`scheduled` or `manual`), `delivery`, `scheduled_at`,
`triggered_at` (when the event was created), `status`, `lease_until`, `job_id`
and `detail`. The last three are null when absent. Keep secrets out of details.
Claims materialize due slots and advance the cursor atomically. Each scheduled
slot has one event per application, owner and key. The owner polls for work.
No poll means no new periodic events until the next claim.

## Delivery

- **Direct.** Finish a claimed event with `succeeded` or `failed`. An expired
  lease becomes `unknown`. Inspect the effect before any manual rerun. Failed
  and unknown events are terminal. A crash can leave an external effect
  completed without acknowledgement.
- **Jobs.** The business plugin calls `jobs.queue` v1 `enqueue` itself with
  `logical_key=event["id"]` and stable handler, payload and retry parameters.
  Finish with `enqueued` and the returned `job_id`. If enqueue or acknowledgement
  is uncertain, let the lease expire. A new claim returns the same event ID
  with a fresh token. Repeating the same enqueue finds the retained job.
  Keep Jobs records through recovery. A confirmed permanent failure can finish
  as `failed`. Use `get_owned` with the saved ID to read job status and attempts.
  Jobs controls retries. Use `never` by default and reserve `safe` for
  idempotent work. An enqueued event records handoff, not job success.

Both deliveries start as `pending` and become `claimed`. A live token can
finish the claim once. No transaction spans Scheduler, Jobs and an external
system. The SQLite implementation retains event history until operators
retire the store. Plan storage accordingly.

## Errors

| Code | Meaning |
| --- | --- |
| `scheduler_validation` | Invalid arguments, timing rule, time zone or scope ownership |
| `scheduler_conflict` | An owned key already has a different definition |
| `scheduler_not_found` | The caller has no schedule with this key |
| `scheduler_stale_claim` | Wrong owner, token, delivery outcome, or expired or finished claim |
| `scheduler_identity_missing` | Incomplete Core identity |
| `deadline_exceeded` | The admitted call expired |
| `forbidden` | Visitor lacks authority |

Core and the SDK can reject malformed input or denied access before dispatch.
Storage and transport errors can propagate. After a lost response, inspect
history before manually retriggering an operation.

## Implement another provider

Copy `contract.json` beside the provider module. Use its schemas with the
public SDK and implement the methods and ownership rules above. The plugin ID
and factory are your own. Store requirements depend on your implementation.

```python
import json
from pathlib import Path
from toolframe_sdk import MethodSpec, ServiceSpec

contract = json.loads(Path(__file__).with_name("contract.json").read_text())
services = {
    contract["service"]: ServiceSpec(
        version=contract["version"],
        methods={
            name: MethodSpec(
                audience="internal",
                read_only=spec.get("read_only", False),
                input_schema={"$defs": contract["$defs"], **spec["input_schema"]},
                output_schema={"$defs": contract["$defs"], **spec["output_schema"]},
            )
            for name, spec in contract["methods"].items()
        },
    )
}
```
