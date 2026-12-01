#!/usr/bin/env bash
# 旁读偏移与在途目标交错 + 对读目标格/拧表剩余同刷 + 事件旁读翻单。
# 验收：开单后拧源偏移，单源目标不跟漂；对读目标格与拧表剩余同一次刷新跳变。
set -euo pipefail
cd "$(dirname "$0")/.."
PY=.venv/bin/python
[ -x "$PY" ] || PY=python3
exec "$PY" -m pytest tests/test_align_slew_stamp.py -v "$@"
