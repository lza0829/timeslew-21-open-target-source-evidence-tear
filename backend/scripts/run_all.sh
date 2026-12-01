#!/usr/bin/env bash
# 全量回归：五组验收脚本合一。
set -euo pipefail
cd "$(dirname "$0")/.."
PY=.venv/bin/python
[ -x "$PY" ] || PY=python3
exec "$PY" -m pytest tests/ -v "$@"
