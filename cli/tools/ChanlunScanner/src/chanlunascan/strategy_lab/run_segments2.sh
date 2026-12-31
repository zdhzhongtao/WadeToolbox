#!/usr/bin/env bash
# 第二批：macd / pullback 按 train/oos/full 拆成独立进程，规避单进程累积 OOM。
set -u
cd /home/user/Doubao/chats/38457040031163906/work/backtest
PY=/opt/python3.12/bin/python3
BASE=/home/user/Doubao/chats/38457040031163906/artifacts/strategy-backtest-20261231/runs
mkdir -p "$BASE"

run_seg() {
  local g="$1"; local strat="$2"; local seg="$3"
  local root="$BASE/$g"
  mkdir -p "$root"
  echo "=== START $g ($strat/$seg) $(date '+%H:%M:%S') ==="
  "$PY" run_all.py --full --no-grid --strategies "$strat" --segments "$seg" \
      --no-chanlun --out-root "$root" > "$root/console.log" 2>&1
  local rc=$?
  if [ $rc -ne 0 ]; then
    echo "FAILED $g rc=$rc $(date '+%H:%M:%S')" > "$root/FAILED"
    echo "=== FAIL $g rc=$rc ==="
  else
    echo "=== DONE $g $(date '+%H:%M:%S') ==="
  fi
}

for seg in train oos full; do
  run_seg "macd_$seg" macd "$seg"
done
for seg in train oos full; do
  run_seg "pullback_$seg" pullback "$seg"
done

echo "=== SEGMENTS2 FINISHED $(date '+%H:%M:%S') ==="
