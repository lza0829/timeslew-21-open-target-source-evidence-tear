#!/usr/bin/env bash
# 并发开单/并发改两路权重 + 双源权重抖动 + 开单后源可达翻转 + 事件旁读翻开单行。
set -euo pipefail
cd "$(dirname "$0")/.."
PY=.venv/bin/python
[ -x "$PY" ] || PY=python3
exec "$PY" -m pytest \
  tests/test_concurrency.py \
  tests/test_jitter_flip_sideread.py -v "$@"
