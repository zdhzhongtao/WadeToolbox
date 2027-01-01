"""权威证券主数据/公司行动的可选离线导入与核对。

当前行情库不包含停牌、退市、复权因子、分红送转、涨跌停规则等权威事件，
因此本模块只处理“外部权威快照已落盘”的情况：校验字段、日期和事件类型，
并把滞后代码匹配到已知事件。它不会根据零行情推断停牌或退市。

支持 CSV / JSON Lines / JSON 数组。必需字段：

* ``wind_code``：如 ``600000.SH``
* ``effective_date``：事件生效日 ``YYYY-MM-DD``
* ``event_type``：``suspension`` / ``delisting`` / ``limit_rule`` /
  ``adjustment_factor`` / ``corporate_action`` / ``listing``

可选字段：``end_date``、``status``、``source``、``reason``、
``adjustment_factor``、``limit_up_pct``、``limit_down_pct``、
``corporate_action_type``、``raw_json``。
"""

from __future__ import annotations

import csv
import json
from datetime import date, datetime
from pathlib import Path
from typing import Any, Optional

EVENT_TYPES = {
    "listing",
    "delisting",
    "suspension",
    "resumption",
    "limit_rule",
    "adjustment_factor",
    "corporate_action",
}

REQUIRED_COLUMNS = {"wind_code", "effective_date", "event_type"}
_NUMERIC_FIELDS = {
    "adjustment_factor",
    "limit_up_pct",
    "limit_down_pct",
    "cash_dividend",
    "stock_dividend_ratio",
}


def parse_date(value: Any) -> Optional[str]:
    if value is None or value == "":
        return None
    text = str(value).strip()
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        try:
            return date.fromisoformat(text).isoformat()
        except ValueError:
            return None


def _read_rows(path: Path) -> list[dict[str, Any]]:
    if path.suffix.lower() == ".csv":
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            return list(csv.DictReader(handle))
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".jsonl":
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    data = json.loads(text)
    if isinstance(data, dict):
        for key in ("events", "rows", "data"):
            if isinstance(data.get(key), list):
                data = data[key]
                break
    if not isinstance(data, list):
        raise ValueError("JSON 主数据必须是数组，或包含 events/rows/data 数组")
    return data


def load_master_events(path: str | Path) -> dict[str, Any]:
    """加载并校验权威主数据快照；错误按行收集，不静默丢弃。"""
    file_path = Path(path)
    if not file_path.exists():
        raise FileNotFoundError(f"主数据文件不存在：{file_path}")

    rows = _read_rows(file_path)
    events: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    codes: set[str] = set()

    for index, raw in enumerate(rows, start=2 if file_path.suffix.lower() == ".csv" else 1):
        if not isinstance(raw, dict):
            errors.append({"row": index, "code": None, "message": "行不是 JSON/CSV 对象"})
            continue
        code = str(raw.get("wind_code") or "").strip()
        effective = parse_date(raw.get("effective_date"))
        event_type = str(raw.get("event_type") or "").strip().lower()
        row_errors: list[str] = []
        if not code:
            row_errors.append("缺少 wind_code")
        if not effective:
            row_errors.append("effective_date 不是有效日期")
        if event_type not in EVENT_TYPES:
            row_errors.append(f"不支持的 event_type: {event_type or '<空>'}")
        for field in _NUMERIC_FIELDS:
            value = raw.get(field)
            if value in (None, ""):
                continue
            try:
                float(value)
            except (TypeError, ValueError):
                row_errors.append(f"{field} 不是数值: {value}")
        end_date = parse_date(raw.get("end_date"))
        if raw.get("end_date") and not end_date:
            row_errors.append("end_date 不是有效日期")
        if effective and end_date and end_date < effective:
            row_errors.append("end_date 早于 effective_date")

        if row_errors:
            errors.append({
                "row": index,
                "code": code or None,
                "message": "；".join(row_errors),
            })
            continue

        event = {
            "wind_code": code,
            "effective_date": effective,
            "end_date": end_date,
            "event_type": event_type,
            "status": str(raw.get("status") or "").strip() or None,
            "source": str(raw.get("source") or "").strip() or None,
            "reason": str(raw.get("reason") or "").strip() or None,
        }
        for field in _NUMERIC_FIELDS:
            value = raw.get(field)
            event[field] = float(value) if value not in (None, "") else None
        for field in ("corporate_action_type", "limit_rule", "raw_json"):
            if raw.get(field) is not None:
                event[field] = raw.get(field)
        events.append(event)
        codes.add(code)

    return {
        "path": str(file_path.resolve()),
        "total_rows": len(rows),
        "valid_events": len(events),
        "error_count": len(errors),
        "codes": sorted(codes),
        "events": events,
        "errors": errors,
    }


def classify_lagging_codes(
    lagging_codes: list[str],
    master: dict[str, Any],
    *,
    as_of: Optional[str] = None,
) -> dict[str, dict[str, Any]]:
    """用生效中的权威事件解释滞后代码；没有匹配事件时保持 unconfirmed。"""
    as_of_date = as_of or date.today().isoformat()
    by_code: dict[str, list[dict[str, Any]]] = {}
    for event in master.get("events", []):
        if event["effective_date"] > as_of_date:
            continue
        if event.get("end_date") and event["end_date"] < as_of_date:
            continue
        by_code.setdefault(event["wind_code"], []).append(event)

    result: dict[str, dict[str, Any]] = {}
    for code in lagging_codes:
        active = sorted(
            by_code.get(code, []), key=lambda e: e["effective_date"], reverse=True
        )
        if not active:
            result[code] = {
                "classification": "unconfirmed",
                "authoritative_event": None,
                "note": "未匹配到权威停牌/退市/主数据事件，不能据此定性。",
            }
            continue
        latest = active[0]
        classification = {
            "suspension": "confirmed_suspension",
            "delisting": "confirmed_delisting",
            "resumption": "confirmed_resumption",
            "listing": "listed",
            "limit_rule": "limit_rule_available",
            "adjustment_factor": "adjustment_factor_available",
            "corporate_action": "corporate_action_available",
        }.get(latest["event_type"], latest["event_type"])
        result[code] = {
            "classification": classification,
            "authoritative_event": latest,
            "note": latest.get("reason") or "来自外部权威主数据快照。",
        }
    return result
