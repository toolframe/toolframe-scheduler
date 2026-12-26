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
Core's loopback local control on the default port for these requests. With
protected access use a signed-in session and `scheduled-report.read` or
`scheduled-report.write` as appropriate. No anonymous writes are allowed.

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
