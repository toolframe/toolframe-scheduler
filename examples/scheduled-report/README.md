# Scheduled Report

Generate a short UTC report every three hours, or request one immediately.
The business plugin uses only the SDK and the `scheduler.schedules` v1 service.

## Install and run

Start with a running local Core 0.9.1 application with SQLite and a compatible
scheduler. For the bundled provider, follow the [installation steps](../../README.md).
From this example directory, set `APP` to the application home and use Python 3.14.

```sh
uv build --wheel
toolframe --home "$APP" plugin add "wheel:$PWD/dist/toolframe_scheduled_report-0.1.0-py3-none-any.whl" --enable
toolframe --home "$APP" plugin status scheduled-report --check
```

The example registers `report` on its first admitted background poll. Use
Core's loopback local control on the default port for these requests. For
protected reads, grant `scheduled-report.read`. For visitor writes, sign in
with a credential that explicitly lists `scheduled-report.write`. Both
public and protected modes require this scope to trigger, pause or resume.
Core can also set **All business scopes** for signed-in readers in public
mode, so that flag alone cannot authorize these writes. The example checks
this before calling any provider. Anonymous visitors cannot write.

```sh
base=http://127.0.0.1:9876/_toolframe/v1/services/scheduled-report/scheduled-report.reports
curl -fsS "$base/get" --json '{"key":"report"}'
curl -fsS "$base/trigger" --json '{"key":"report"}'
curl -fsS "$base/history" --json '{"key":"report"}'
```

Match the returned event ID in history. Poll history until its status is
`succeeded` and read the report in `detail`. The manual event leaves `next_at`
unchanged. Use `pause` or `resume` with the same body to control periodic work.

The [plugin definition](src/toolframe_scheduled_report/plugin.py) declares
the dependency and scopes. The [service](src/toolframe_scheduled_report/service.py)
uses a timer between finite SDK tasks. The owner generates the report from
the scheduled time, then records the outcome. The latest missed period is
selected after downtime. An unacknowledged direct operation becomes `unknown`.
Check its effects before issuing another manual request.

## Optional Jobs handoff

Install Jobs in the application. The report plugin uses its optional
`jobs.queue` v1 service directly. The Python packages remain independent.

```sh
toolframe --home "$APP" plugin add 'pypi:toolframe-jobs==0.2.1' --enable
```

Add these settings under this plugin in the application's `toolframe.toml`.
The demonstration failure is optional. It applies to queued reports only.

```toml
[plugins.scheduled-report.config]
jobs_enabled = true
fail_first = true
```

Review `toolframe --home "$APP" plan`, then run
`toolframe --home "$APP" apply --plan-id PLAN_ID` with the reviewed ID.
The owner now polls two additional three-hour schedules.

```sh
curl -fsS "$base/trigger" --json '{"key":"queued"}'
curl -fsS "$base/trigger" --json '{"key":"safe"}'
curl -fsS "$base/history" --json '{"key":"queued"}'
curl -fsS "$base/history" --json '{"key":"safe"}'
```

Wait for each event to reach `enqueued`. Use each returned `job_id` to read
the owner's job. Replace the placeholder in this request.

```sh
curl -fsS "$base/job" --json '{"job_id":"JOB_ID"}'
```

| Key | Jobs policy | Expected outcome with `fail_first` enabled |
| --- | --- | --- |
| `queued` | `never` | `failed`, one attempt |
| `safe` | `safe`, one retry | `succeeded`, two attempts |

The report is a pure function of its scheduled time. Only opt into retries for
work that can safely repeat. The consumer uses the stable event ID as the
Jobs logical key, so an unconfirmed handoff can be repeated while the original
job is retained. The event stays `enqueued` through job retries. See
[delivery rules](../../docs/contract.md#delivery) for recovery limits.
