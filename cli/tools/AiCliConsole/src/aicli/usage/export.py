"""CSV export of usage detail / summary rows (`aicli export usage`)."""

from __future__ import annotations

import csv
import os
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Sequence

from .pricetable import PriceTable
from .store import UsageStore

# Values beginning with these characters are interpreted as formulas by Excel.
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

DETAIL_COLUMNS: tuple[str, ...] = (
    "tool",
    "local_date",
    "ts_utc",
    "project",
    "model",
    "agent_id",
    "session_id",
    "event_id",
    "cwd",
    "input_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "output_tokens",
    "total_tokens",
    "estimated_cost_cny",
    "cost_status",
    "source_file",
)

SUMMARY_COLUMNS: tuple[str, ...] = (
    "group",
    "events",
    "input_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "output_tokens",
    "total_tokens",
    "cache_hit_rate",
    "estimated_cost_cny",
    "unpriced_models",
)


@dataclass(frozen=True)
class ExportResult:
    path: Path
    rows: int
    mode: str
    columns: tuple[str, ...]
    size: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": True,
            "path": str(self.path),
            "rows": self.rows,
            "mode": self.mode,
            "columns": list(self.columns),
            "size": self.size,
        }


def _safe_cell(value: object) -> object:
    """Neutralize spreadsheet formula injection for text cells only."""
    if not isinstance(value, str) or not value:
        return value
    if value[0] in _FORMULA_PREFIXES:
        return "'" + value
    return value


def _write_csv(path: Path, columns: Sequence[str], rows: Iterable[Sequence[object]]) -> int:
    """Write UTF-8-BOM CSV atomically and return the byte size."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{os.getpid()}.tmp"
    try:
        with tmp.open("w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(columns)
            for row in rows:
                writer.writerow([_safe_cell(cell) for cell in row])
            fh.flush()
            os.fsync(fh.fileno())
        for i in range(5):
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                if i == 4:
                    raise
                time.sleep(0.05 * (i + 1))
        return path.stat().st_size
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _default_out_path(reports_dir: Path, mode: str) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return reports_dir / f"usage-{mode}-{stamp}.csv"


def _detail_rows(
    store: UsageStore,
    *,
    date_from: str | None,
    date_to: str | None,
    tool_filter: str | None,
    price_table: PriceTable | None,
) -> list[list[object]]:
    clauses: list[str] = []
    params: list[Any] = []
    if date_from:
        clauses.append("local_date >= ?")
        params.append(date_from)
    if date_to:
        clauses.append("local_date <= ?")
        params.append(date_to)
    if tool_filter:
        clauses.append("tool = ?")
        params.append(tool_filter)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    sql = f"""
        SELECT tool, local_date, ts_utc, project, model, agent_id, session_id, event_id,
               cwd, input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, source_file
        FROM usage_events
        {where}
        ORDER BY local_date ASC, ts_utc ASC, tool ASC, session_id ASC, event_id ASC
    """
    rows: list[list[object]] = []
    for r in store.conn.execute(sql, params):
        inp = int(r["input_tokens"])
        out = int(r["output_tokens"])
        cr = int(r["cache_read_tokens"])
        cw = int(r["cache_write_tokens"])
        point = price_table.lookup(str(r["model"])) if price_table else None
        if point is None:
            cost: object = ""
            cost_status = "未配置价格"
        else:
            cost = round(point.estimate_cost(inp, out, cr, cw), 6)
            cost_status = "已估算"
        rows.append([
            str(r["tool"]),
            str(r["local_date"]),
            str(r["ts_utc"]),
            str(r["project"]),
            str(r["model"]),
            str(r["agent_id"]),
            str(r["session_id"]),
            str(r["event_id"]),
            str(r["cwd"]),
            inp,
            cr,
            cw,
            out,
            inp + out + cr + cw,
            cost,
            cost_status,
            str(r["source_file"]),
        ])
    return rows


def _summary_rows(summary: dict[str, Any]) -> list[list[object]]:
    rows: list[list[object]] = []
    for r in summary["rows"]:
        rows.append([
            str(r["key"]),
            int(r["events"]),
            int(r["input_tokens"]),
            int(r["cache_read_tokens"]),
            int(r["cache_write_tokens"]),
            int(r["output_tokens"]),
            int(r["total_tokens"]),
            round(float(r["cache_hit_rate"]), 6),
            "" if r["cost"] is None else r["cost"],
            ";".join(r["unpriced_models"]),
        ])
    return rows


def export_usage_csv(
    store: UsageStore,
    *,
    reports_dir: Path,
    out_path: Path | None = None,
    mode: str = "detail",
    group_by: str = "tool",
    date_from: str | None = None,
    date_to: str | None = None,
    tool_filter: str | None = None,
    price_table: PriceTable | None = None,
) -> ExportResult:
    """Export per-event detail or aggregated rows to CSV; never writes into a business directory."""
    if mode == "detail":
        columns = DETAIL_COLUMNS
        rows = _detail_rows(
            store,
            date_from=date_from,
            date_to=date_to,
            tool_filter=tool_filter,
            price_table=price_table,
        )
    elif mode == "summary":
        columns = SUMMARY_COLUMNS
        summary = store.query_summary(
            group_by=group_by,
            date_from=date_from,
            date_to=date_to,
            tool_filter=tool_filter,
            price_table=price_table,
        )
        rows = _summary_rows(summary)
    else:
        raise ValueError(f"不支持的导出模式: {mode}")

    target = out_path or _default_out_path(reports_dir, mode if mode == "detail" else group_by)
    size = _write_csv(target, columns, rows)
    return ExportResult(path=target, rows=len(rows), mode=mode, columns=columns, size=size)
