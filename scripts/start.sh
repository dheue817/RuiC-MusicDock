#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="${MUSICDOCK_PYTHON:-}"
if [ -z "$PY" ]; then
  if [ -x "$ROOT/.venv/bin/python" ]; then
    PY="$ROOT/.venv/bin/python"
  else
    PY="$HOME/.venvs/musicdock/bin/python"
  fi
fi

cd "$ROOT"
exec "$PY" -m musicdock serve "$@"
