#!/usr/bin/env bash
# 改权重与开单交错半截脚本：半截脏目标回滚 + 权重/开单同窗交错 + 重试。
# 验收：开单目标写入与源旁读刷新做到一半失败，必须回到开单前水位。
set -euo pipefail
cd "$(dirname "$0")/.."
PY=.venv/bin/python
[ -x "$PY" ] || PY=python3
exec "$PY" -m pytest tests/test_rollback_interleave.py -v "$@"
