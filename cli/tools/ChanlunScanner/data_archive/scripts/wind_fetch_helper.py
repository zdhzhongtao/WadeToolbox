#!/usr/bin/env python3
"""Wind MCP 日 K 拉取的本地辅助脚本：暂存落盘 + 断点续传状态管理。

本脚本不发起任何网络/MCP 调用；MCP 调用由执行方通过 execute_defer_tool 完成，
返回结果被持久化为 txt 文件后，由本脚本解析、写入暂存目录并更新状态文件。

用法:
    python3 wind_fetch_helper.py stage --result <persisted.txt> --code 600519.SH
    python3 wind_fetch_helper.py mark-failed --code 600519.SH --error-type empty --reason "K线返回空序列"
    python3 wind_fetch_helper.py summary
    python3 wind_fetch_helper.py pending --slice logs/wind_slice_000.txt

暂存文件: exports/wind/<WIND_CODE>.kline.json
    {meta:{period,aftype,begin_date,end_date,issusp}, data:<MCP data>, error:null}
状态文件: logs/wind_fetch_state.json（每只标的 pending/ok/failed + rows + reason）
"""
from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import json
import sqlite3
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB = BASE_DIR / "db" / "market_archive.sqlite"
STAGE_DIR = BASE_DIR / "exports" / "wind"
STATE_FILE = BASE_DIR / "logs" / "wind_fetch_state.json"

REQUIRED_COLS = ["TIME", "OPEN", "MATCH", "HIGH", "LOW", "TURNOVER",
                 "VOLUME", "CHANGEHANDRATE", "AVPRICE"]


def now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


_LOCK_FILE = STATE_FILE.with_suffix(".lock")


def _locked_state() -> tuple[Any, dict[str, Any]]:
    lock_f = open(_LOCK_FILE, "a+")
    fcntl.flock(lock_f, fcntl.LOCK_EX)
    state = json.loads(STATE_FILE.read_text(encoding="utf-8")) if STATE_FILE.exists() else {"codes": {}}
    return lock_f, state


def load_state() -> dict[str, Any]:
    lock_f, state = _locked_state()
    fcntl.flock(lock_f, fcntl.LOCK_UN)
    lock_f.close()
    return state


def save_state(state: dict[str, Any]) -> None:
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


def update_code(state: dict[str, Any], code: str, status: str, *,
                 rows: int = 0, error_type: str | None = None,
                 reason: str | None = None) -> None:
    entry = state["codes"].setdefault(code, {})
    entry.update({
        "status": status,
        "rows": rows,
        "error_type": error_type,
        "reason": reason,
        "updated_at": now(),
    })


def to_float(v: Any) -> float | None:
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def cmd_stage(args: argparse.Namespace) -> None:
    result_path = Path(args.result)
    code = args.code
    lock_f, state = _locked_state()
    meta = {k: state.get(k) for k in ("period", "aftype", "begin_date", "end_date", "issusp")}
    try:
        try:
            payload = json.loads(result_path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            update_code(state, code, "failed", error_type="parse", reason=f"结果文件解析失败: {exc}"[:300])
            save_state(state)
            print(json.dumps({"code": code, "status": "failed", "error_type": "parse"}, ensure_ascii=False))
            return

        if payload.get("error"):
            update_code(state, code, "failed", error_type="provider",
                        reason=str(payload["error"])[:300])
            save_state(state)
            print(json.dumps({"code": code, "status": "failed", "error_type": "provider"}, ensure_ascii=False))
            return

        data = payload.get("data") or {}
        columns = [c["name"] for c in data.get("columns", [])]
        rows_raw = data.get("rows", [])
        missing = [c for c in REQUIRED_COLS if c not in columns]
        if missing:
            update_code(state, code, "failed", error_type="schema",
                        reason=f"缺少列: {','.join(missing)}"[:300])
            save_state(state)
            print(json.dumps({"code": code, "status": "failed", "error_type": "schema"}, ensure_ascii=False))
            return

        if not rows_raw:
            update_code(state, code, "failed", error_type="empty", reason="K 线返回空序列")
            save_state(state)
            print(json.dumps({"code": code, "status": "failed", "error_type": "empty"}, ensure_ascii=False))
            return

        col_idx = {name: i for i, name in enumerate(columns)}
        filled = 0
        for raw in rows_raw:
            amt = to_float(raw[col_idx["TURNOVER"]])
            tr = to_float(raw[col_idx["CHANGEHANDRATE"]])
            avg = to_float(raw[col_idx["AVPRICE"]])
            if amt is not None and tr is not None and avg is not None:
                filled += 1

        STAGE_DIR.mkdir(parents=True, exist_ok=True)
        envelope = {"meta": meta, "data": data, "error": None}
        (STAGE_DIR / f"{code}.kline.json").write_text(
            json.dumps(envelope, ensure_ascii=False), encoding="utf-8")

        update_code(state, code, "ok", rows=len(rows_raw),
                    reason=f"三字段齐备行数 {filled}/{len(rows_raw)}")
        save_state(state)
        print(json.dumps({"code": code, "status": "ok", "rows": len(rows_raw),
                          "filled_rows": filled}, ensure_ascii=False))
    finally:
        fcntl.flock(lock_f, fcntl.LOCK_UN)
        lock_f.close()


def cmd_mark_failed(args: argparse.Namespace) -> None:
    lock_f, state = _locked_state()
    try:
        update_code(state, args.code, "failed", error_type=args.error_type, reason=args.reason)
        save_state(state)
        print(json.dumps({"code": args.code, "status": "failed"}, ensure_ascii=False))
    finally:
        fcntl.flock(lock_f, fcntl.LOCK_UN)
        lock_f.close()


def _is_billing_failure(entry: dict[str, Any]) -> bool:
    text = f"{entry.get('error_type') or ''} {entry.get('reason') or ''}".lower()
    return ("积分" in text) or ("billing" in text) or ("余额不足" in text)


def cmd_reset_billing(args: argparse.Namespace) -> None:
    """把账户计费（积分不足）导致的 failed 重置为 pending，便于充值后续跑。

    仅重置原因中含计费特征的记录；永久性失败（空序列/缺列/未识别标的等）不动。
    原失败详情归档到 last_failure，不丢失审计信息。
    """
    lock_f, state = _locked_state()
    reset: list[str] = []
    skipped: list[str] = []
    try:
        for code, entry in state["codes"].items():
            if entry.get("status") != "failed":
                continue
            if args.codes and code not in args.codes:
                continue
            if not _is_billing_failure(entry):
                skipped.append(code)
                continue
            entry["last_failure"] = {
                "status": entry.get("status"),
                "error_type": entry.get("error_type"),
                "reason": entry.get("reason"),
                "rows": entry.get("rows"),
                "updated_at": entry.get("updated_at"),
            }
            entry.update({
                "status": "pending",
                "rows": 0,
                "error_type": None,
                "reason": f"[reset-billing {now()}] 账户积分不足，充值后重试；原失败见 last_failure",
                "updated_at": now(),
            })
            reset.append(code)
        if not args.dry_run:
            save_state(state)
        print(json.dumps({
            "reset": len(reset),
            "reset_codes": sorted(reset),
            "skipped_non_billing_failed": len(skipped),
            "dry_run": bool(args.dry_run),
        }, ensure_ascii=False, indent=1))
    finally:
        fcntl.flock(lock_f, fcntl.LOCK_UN)
        lock_f.close()


def cmd_summary(_: argparse.Namespace) -> None:
    state = load_state()
    agg: dict[str, int] = {}
    rows_total = 0
    for entry in state["codes"].values():
        agg[entry["status"]] = agg.get(entry["status"], 0) + 1
        rows_total += entry.get("rows") or 0
    out = {"batch_id": state["batch_id"], "by_status": agg, "rows_total": rows_total}
    print(json.dumps(out, ensure_ascii=False, indent=1))


def cmd_pending(args: argparse.Namespace) -> None:
    state = load_state()
    pending = [c for c, e in state["codes"].items() if e["status"] == "pending"]
    if args.slice:
        listed = Path(args.slice).read_text(encoding="utf-8").split()
        pending = [c for c in listed if c in pending]
    print("\n".join(pending))


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_stage = sub.add_parser("stage")
    p_stage.add_argument("--result", required=True)
    p_stage.add_argument("--code", required=True)
    p_stage.set_defaults(func=cmd_stage)

    p_fail = sub.add_parser("mark-failed")
    p_fail.add_argument("--code", required=True)
    p_fail.add_argument("--error-type", default="provider")
    p_fail.add_argument("--reason", default="")
    p_fail.set_defaults(func=cmd_mark_failed)

    p_reset = sub.add_parser(
        "reset-billing",
        help="把积分不足等计费类 failed 重置为 pending（原记录归档 last_failure）",
    )
    p_reset.add_argument("--codes", nargs="*", default=[],
                         help="仅重置指定代码；默认重置全部计费类 failed")
    p_reset.add_argument("--dry-run", action="store_true")
    p_reset.set_defaults(func=cmd_reset_billing)

    p_sum = sub.add_parser("summary")
    p_sum.set_defaults(func=cmd_summary)

    p_pend = sub.add_parser("pending")
    p_pend.add_argument("--slice")
    p_pend.set_defaults(func=cmd_pending)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
