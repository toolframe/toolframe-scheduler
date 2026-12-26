# Toolframe Scheduler

Schedule business work at fixed intervals or local calendar times.
See [timing rules](docs/timing.md) for daylight saving and recovery behavior.

## Development

Use Python 3.14 and uv.

```sh
uv sync --locked
uv run pytest
uv run ruff check src tests
```
