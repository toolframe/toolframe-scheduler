# Scheduled Report

Generate a short UTC report every three hours, or request one immediately.
The business plugin uses only the SDK and the `scheduler.schedules` v1 service.

## Install and run

Follow the [Scheduler quick start](../../README.md#quick-start) to run
Toolframe Core 0.10.0 with SQLite 0.4.2 and Scheduler 0.1.0. Keep the
server running. The example uses Python 3.14 and SDK 0.4.4.

Build the report plugin from a checkout of this repository. The commands
below start in the directory containing both `reports-app` and the
`toolframe-scheduler` checkout. Adjust the paths if you used other locations.

```sh
APP="$PWD/reports-app"
cd toolframe-scheduler/examples/scheduled-report
uv build --python 3.14 --wheel
toolframe --home "$APP" plugin add --enable \
  "wheel:$PWD/dist/toolframe_scheduled_report-0.1.0-py3-none-any.whl"
toolframe --home "$APP" plugin status scheduled-report --check
```

The example registers `report` on its first background poll. The requests
below use Core's loopback local control on the default port. If you chose
a different port, update `base` accordingly.

For protected reads, grant `scheduled-report.read`. For visitor writes, sign in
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
toolframe --home "$APP" plugin add --enable 'pypi:toolframe-jobs==0.2.1'
```

In `$APP/toolframe.toml`, add these keys directly below the existing
`[plugins.scheduled-report.config]` heading. The optional `fail_first`
setting simulates one failure for each queued report.

```toml
jobs_enabled = true
fail_first = true
```

Review the plan, then replace `PLAN_ID` with its `result.plan_id` and apply it.

```sh
toolframe --home "$APP" plan --json
toolframe --home "$APP" apply --plan-id PLAN_ID
```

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
