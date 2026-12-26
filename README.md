<p align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/toolframe/toolframe-scheduler/main/docs/assets/readme-banner-dark.png">
  <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/toolframe/toolframe-scheduler/main/docs/assets/readme-banner-light.png">
  <img src="https://raw.githubusercontent.com/toolframe/toolframe-scheduler/main/docs/assets/readme-banner-light.png" alt="Toolframe Scheduler — Register a report every three hours, claim a due event and record the outcome." width="720">
</picture>
</p>

# Toolframe Scheduler

Schedule recurring work at fixed intervals or with cron in a named time zone.
Scheduler stores schedules and event history in SQLite. Your plugin polls for
due events and runs the work itself or queues it with
[Toolframe Jobs](https://github.com/toolframe/toolframe-jobs#readme).

[Toolframe Docs](https://toolframe.github.io/toolframe-docs/) · [Examples and guides on GitHub](https://github.com/toolframe/toolframe-scheduler#readme)

## Quick start

Use [uv](https://docs.astral.sh/uv/getting-started/installation/) to start a
local app with [Toolframe Core](https://github.com/toolframe/toolframe-core#readme)
0.10.0, Python 3.14 and Toolframe SDK 0.4.4. This example runs on one Core
host with managed SQLite. Jobs is optional.

```sh
uv tool install 'toolframe==0.10.0'
toolframe --home ./reports-app init
toolframe --home ./reports-app serve
```

In a second terminal, enter the running app's directory. Enable SQLite
before installing Scheduler.

```sh
cd reports-app
toolframe plugin add --enable \
  'pypi:toolframe-sql-sqlite==0.4.2'
toolframe plugin add --enable \
  'pypi:toolframe-scheduler==0.1.0'
toolframe plugin status \
  scheduler --check
```

Try the [scheduled report example](examples/scheduled-report/README.md) to
trigger a report immediately, inspect its history and pause or resume the
three-hour schedule.

To schedule work in your own plugin, declare a
[`scheduler.schedules` v1 dependency](docs/contract.md#bind-a-consumer).
Register a schedule, poll with `claim` and record the outcome with `finish`.
Your plugin needs only the SDK and the service contract.

## Operating limits

- Scheduler supports only a single Core host with managed SQLite.
  It has no PostgreSQL migration.
- Polling creates due events. Choose a [recovery policy](docs/timing.md)
  and a grace period that cover your polling cadence.
- Visitor writes require an explicit grant of the registered
  [write scope](docs/contract.md#authority), even in public mode.
- Scheduler never replays direct work with an unknown outcome. Check for
  external effects before retrying. If you use Jobs, retain the job's
  deduplication record through recovery. See [delivery](docs/contract.md#delivery).

## Development

```sh
uv sync --locked
uv run --locked pytest -q
uv run --locked ruff check src tests
```

## License

Apache License 2.0.
