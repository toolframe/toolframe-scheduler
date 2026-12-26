# Contributing to Toolframe Scheduler

Use Python 3.14 and uv. From the checkout, run the package tests with the
locked SDK, SQLite provider and Jobs plugin.

```sh
uv sync --locked
uv run --locked pytest -q
uv run --locked ruff check src tests examples scripts
uv run --locked ruff format --check src tests examples scripts
```

The tests use temporary SQLite databases. Jobs is a test dependency for the
optional report handoff. Scheduler itself requires only the SQL service.

## Branches and pull requests

Branch from `main`. Choose `feat/`, `fix/`, `chore/` or `release/` and a
description of lowercase ASCII letters and digits separated by single
hyphens. Release branches may also use single dots between alphanumeric
characters, as in `release/v0.1.0`.

Use Conventional Commits for commit subjects and the pull request title.
For example, `docs: clarify the polling interval` can be committed on
`chore/polling-guide`. See [the allowed types](cchk.toml). Squash merge
with the reviewed title.

## Local hooks

Install [prek](https://prek.j178.dev/) to check branch names, lint,
formatting and commit messages before pushing.

```sh
uv tool install prek==0.5.5
prek install --allow-missing-config
prek run --all-files
```

The hooks leave files unchanged. Quality checks the actual source branch
and runs the Ruff hooks on tracked Python files. On pull requests it also
checks commits and the title, including after a title edit.
