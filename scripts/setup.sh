#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="${PYTHON:-python3.12}"
if ! command -v "$PY" >/dev/null 2>&1; then
  PY="python3"
fi

echo "使用 $("$PY" -V 2>&1) 创建虚拟环境…"
"$PY" -m venv "$ROOT/.venv"
"$ROOT/.venv/bin/python" -m pip install --upgrade pip
"$ROOT/.venv/bin/pip" install -e "$ROOT[dev]"
echo
echo "安装完成。启动："
echo "  $ROOT/scripts/start.sh"
