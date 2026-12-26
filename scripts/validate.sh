#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "$0")/.."
if [[ $# != 1 || -e "$1" || -L "$1" ]]; then
  echo 'Usage: bash scripts/validate.sh <new-distribution-directory>' >&2
  exit 2
fi
output="$1"
work="$(mktemp -d "${TMPDIR:-/tmp}/scheduler.XXXXXXXX")"
trap 'rm -rf -- "$work"' EXIT

unset VIRTUAL_ENV PYTHONHOME PYTHONPATH UV_INDEX UV_INDEX_URL UV_EXTRA_INDEX_URL
unset UV_CONSTRAINT UV_OVERRIDE UV_FIND_LINKS UV_BUILD_CONSTRAINT
export UV_DEFAULT_INDEX=https://pypi.org/simple UV_NO_CONFIG=1
export UV_PROJECT_ENVIRONMENT="$work/dev" UV_PYTHON=3.14.7
export RUFF_CACHE_DIR="$work/ruff" SOURCE_DATE_EPOCH=1580601600
dev="$work/dev/bin/python"
uv sync --locked --no-sources --no-install-project
"$dev" -I -m ruff check src tests examples scripts
"$dev" -I -m ruff format --check src tests examples scripts

# Each build creates a source archive and then builds its wheel from that archive.
for target in dist rebuild; do
  uv build --no-sources --no-create-gitignore --out-dir "$work/$target"
done
"$dev" -I scripts/check_artifacts.py "$work/dist" "$work/rebuild"
uvx twine==7.0.0 check --strict "$work/dist/"*
uv build --no-sources --wheel --out-dir "$work/example" examples/scheduled-report

# Override the source example path in pyproject.toml for installed-package tests.
suite=(-I -m pytest -q -p no:cacheprovider -o pythonpath=)
uv pip install --no-sources --python "$dev" --no-deps "$work/dist/"*.whl "$work/example/"*.whl
uv pip check --python "$dev"
"$dev" "${suite[@]}" --basetemp "$work/locked"

# Install each archive with only its declared dependencies before adding fixtures.
check_install() {
  local python="$work/$1/bin/python"
  uv venv "$work/$1"
  uv pip install --no-sources --python "$python" "$2"
  uv pip check --python "$python"
  "$python" -I scripts/check_installed.py "$2"
}
check_install wheel "$work/dist/"*.whl
check_install sdist "$work/dist/"*.tar.gz

# Exercise the installed example and policy checks without a Jobs installation.
python="$work/wheel/bin/python"
uv pip install --no-sources --python "$python" "$work/example/"*.whl --group standalone
uv pip check --python "$python"
"$python" -I scripts/check_installed.py "$work/dist/"*.whl "$work/example/"*.whl
"$python" "${suite[@]}" --basetemp "$work/standalone" \
  tests/test_service.py tests/test_timing.py \
  tests/test_report.py::test_owner_task_runs_three_hour_report_and_records_failure \
  tests/test_report.py::test_report_denies_implicit_grants_before_contacting_any_provider \
  tests/test_report.py::test_report_accepts_explicit_writes_and_local_authority

# Repeat the entire suite, including Jobs handoff and retries, with PyPI resolution.
python="$work/sdist/bin/python"
uv pip install --no-sources --python "$python" "$work/example/"*.whl --group dev
uv pip check --python "$python"
"$python" "${suite[@]}" --basetemp "$work/with-jobs"

mkdir -p -- "$(dirname -- "$output")"
mkdir -- "$output"
cp -- "$work/dist/"*.whl "$work/dist/"*.tar.gz "$output/"
