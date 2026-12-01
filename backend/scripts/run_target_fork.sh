#!/usr/bin/env bash
# 双源目标分叉夹具 + target 对拍（核心验收）
# 同一「双源偏移拧花」夹具下，单源臂与加权臂数值分开、符号相反、真源状态相反可核。
set -euo pipefail
cd "$(dirname "$0")/.."
PY=.venv/bin/python
[ -x "$PY" ] || PY=python3
exec "$PY" -m pytest tests/test_targeting.py tests/test_target_fork.py -v "$@"
