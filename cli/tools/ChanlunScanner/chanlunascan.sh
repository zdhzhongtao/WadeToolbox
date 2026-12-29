#!/usr/bin/env bash
# 缠论扫描工具 bash 开发入口。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export PYTHONPATH="${SCRIPT_DIR}/src${PYTHONPATH:+:$PYTHONPATH}"

exec python3 "${SCRIPT_DIR}/src/chanlunascan/cli.py" "$@"
