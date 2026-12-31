#!/usr/bin/env bash
# 分段顺序跑：每个策略组独立进程，跑完释放内存；缠论单独进程。
# 任一小组失败不影响后续，失败标记写入 runs/<g>/FAILED。
set -u
cd /home/user/Doubao/chats/38457040031163906/work/backtest
PY=/opt/python3.12/bin/python3
BASE=/home/user/Doubao/chats/38457040031163906/artifacts/strategy-backtest-20261231/runs
mkdir -p "$BASE"

run_group() {
  local g="$1"; shift
  local root="$BASE/$g"
  mkdir -p "$root"
  echo "=== START $g $(date '+%H:%M:%S') ==="
  "$PY" run_all.py --full --no-grid "$@" --out-root "$root" > "$root/console.log" 2>&1
  local rc=$?
  if [ $rc -ne 0 ]; then
    echo "FAILED $g rc=$rc $(date '+%H:%M:%S')" > "$root/FAILED"
    echo "=== FAIL $g rc=$rc ==="
  else
    echo "=== DONE $g $(date '+%H:%M:%S') ==="
  fi
}

run_group ema        --strategies ema --no-chanlun
run_group macd       --strategies macd --no-chanlun
run_group donchian   --strategies donchian --no-chanlun
run_group rsi        --strategies rsi --no-chanlun
run_group pullback   --strategies pullback --no-chanlun
run_group chanlun    --no-common --no-grid

echo "=== ALL SEGMENTS FINISHED $(date '+%H:%M:%S') ==="
