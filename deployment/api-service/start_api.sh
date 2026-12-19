#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="${CHBOT_PROJECT_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"
cd "$PROJECT_ROOT"

test -f .env || { echo "Missing $PROJECT_ROOT/.env" >&2; exit 1; }
test -x .venv/bin/python || { echo "Missing $PROJECT_ROOT/.venv/bin/python" >&2; exit 1; }

# /health/ready checks the configured provider, Redis and SQLite.
source .venv/bin/activate
exec python -X utf8 main.py
