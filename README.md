# Toolframe Scheduler

Run periodic work in the business plugin that owns it. Scheduler stores interval
and time-zone-aware cron schedules, leases due events and keeps their history.
A business plugin polls the service and can run work directly or send it to Jobs.

## Quick start

From this checkout, build a wheel with Python 3.14 and uv. Use a running
[Toolframe application](https://github.com/toolframe/toolframe-core#readme)
with Core 0.9.1 and an enabled SQLite provider. Set `APP` to its home.

```sh
uv build --wheel
toolframe --home "$APP" plugin add "wheel:$PWD/dist/toolframe_scheduler-0.1.0-py3-none-any.whl" --enable
toolframe --home "$APP" plugin status scheduler --check
```

Try the [installable report example](examples/scheduled-report/README.md) to
trigger work, inspect history and pause or resume a schedule.

Declare the [scheduler.schedules v1 dependency](docs/contract.md) in your
consumer. Any compatible implementation can provide it. No Python import of
Scheduler, Jobs, Dashboard or MCP is needed in the consumer.

## Operating limits

- Use one Core host and a managed SQLite store. The plugin needs SDK 0.4.3+
  and supports SQLite provider 0.4.2. No PostgreSQL migration is included.
- Work is due when a consumer polls. Choose a [recovery policy](docs/timing.md)
  and a grace period that cover your polling cadence.
- Direct work with unknown outcomes is never automatically replayed. For
  optional Jobs handoff, retain the deduplication record through recovery.
  External effects can outlive a process failure. See [delivery](docs/contract.md#delivery).

## Development

```sh
uv sync --locked
uv run pytest
uv run ruff check src tests
```
