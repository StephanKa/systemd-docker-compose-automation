#!/usr/bin/env bash
# Run static analysis (ruff, black, mypy) and the tests via uv.
# Usage: scripts/check.sh [--fix]
#   --fix  apply ruff fixes and black formatting instead of only checking
set -euo pipefail

cd "$(dirname "$0")/.."

if ! command -v uv >/dev/null 2>&1; then
    echo "uv not found, see https://docs.astral.sh/uv/getting-started/installation/" >&2
    exit 1
fi

uv sync --group dev --quiet

if [[ "${1:-}" == "--fix" ]]; then
    uv run ruff check --fix src test
    uv run black src test
else
    uv run ruff check src test
    uv run black --check --diff src test
fi
uv run mypy
uv run pytest
