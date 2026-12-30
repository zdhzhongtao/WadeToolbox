"""持仓 / 关注簿本地 JSON 持久化。

记录状态：

- ``holding``：持仓中；
- ``watchlist``：观察名单；
- ``closed``：已清仓（记录保留在簿内，复盘参考；``include_closed=False`` 时不计入计算池）。

本模块只维护本地记账，不连接交易账户，不产生委托、成交或撤单动作。
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Optional

STATUS_HOLDING = "holding"
STATUS_WATCH = "watchlist"
STATUS_CLOSED = "closed"


def _to_opt_float(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_opt_str(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value)
    return text or None


@dataclass
class PortfolioRecord:
    """单条持仓 / 观察 / 清仓记录。"""

    code: str
    name: str
    status: str
    qty: Optional[float] = None
    cost: Optional[float] = None
    opened_dt: str = ""
    closed_dt: Optional[str] = None
    note: str = ""


class PortfolioBook:
    """持仓 / 关注簿读写器；文件缺失或损坏时回退为空簿，不抛异常。"""

    def __init__(self, file_path: str | Path):
        self.file_path = Path(file_path).expanduser()
        self.records: list[PortfolioRecord] = []
        self.load()

    # ------------------------------------------------------------------ #
    # 持久化
    # ------------------------------------------------------------------ #

    @staticmethod
    def _from_dict(row: dict[str, Any]) -> PortfolioRecord:
        return PortfolioRecord(
            code=str(row.get("code", "")),
            name=str(row.get("name", "")),
            status=str(row.get("status", STATUS_WATCH)),
            qty=_to_opt_float(row.get("qty")),
            cost=_to_opt_float(row.get("cost")),
            opened_dt=str(row.get("opened_dt") or ""),
            closed_dt=_to_opt_str(row.get("closed_dt")),
            note=str(row.get("note") or ""),
        )

    def load(self) -> None:
        """从 JSON 文件读取记录；缺失 / 损坏时置为空簿。"""
        if not self.file_path.exists():
            return
        try:
            data = json.loads(self.file_path.read_text(encoding="utf-8"))
            rows = data.get("records") if isinstance(data, dict) else None
            if isinstance(rows, list):
                self.records = [self._from_dict(r) for r in rows if isinstance(r, dict)]
        except (json.JSONDecodeError, OSError, UnicodeDecodeError, ValueError):
            self.records = []

    def save(self) -> None:
        """原子写入：先写临时文件，再 ``os.replace`` 覆盖目标文件。"""
        self.file_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": 1, "records": [asdict(record) for record in self.records]}
        fd, tmp_path = tempfile.mkstemp(
            dir=str(self.file_path.parent), prefix=".portfolio-", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2)
            os.replace(tmp_path, self.file_path)
        except Exception:
            if Path(tmp_path).exists():
                Path(tmp_path).unlink()
            raise

    # ------------------------------------------------------------------ #
    # 写入
    # ------------------------------------------------------------------ #

    def _find(self, code: str) -> Optional[PortfolioRecord]:
        return next((record for record in self.records if record.code == code), None)

    def _remove(self, code: str) -> None:
        self.records = [record for record in self.records if record.code != code]

    def add_holding(self, code: str, name: str, qty: float, cost: float, opened_dt: str) -> None:
        """登记一条持仓记录；同代码已有记录先替换。"""
        self._remove(code)
        self.records.append(
            PortfolioRecord(
                code=code,
                name=name or code,
                status=STATUS_HOLDING,
                qty=float(qty),
                cost=float(cost),
                opened_dt=opened_dt or "",
            )
        )
        self.save()

    def add_watch(self, code: str, name: str) -> None:
        """加入观察名单；已存在的记录更新为观察状态。"""
        existing = self._find(code)
        if existing is not None:
            existing.status = STATUS_WATCH
            existing.name = name or existing.name
        else:
            self.records.append(
                PortfolioRecord(code=code, name=name or code, status=STATUS_WATCH)
            )
        self.save()

    def close(self, code: str, closed_dt: str, exit_price: Optional[float] = None) -> bool:
        """把持仓记录标记为已清仓；返回是否命中记录。"""
        record = self._find(code)
        if record is None:
            return False
        record.status = STATUS_CLOSED
        record.closed_dt = closed_dt or ""
        if exit_price is not None:
            record.note = f"{record.note} exit_price={float(exit_price)}".strip()
        self.save()
        return True

    # ------------------------------------------------------------------ #
    # 查询
    # ------------------------------------------------------------------ #

    def list_records(self, status: Optional[str] = None) -> list[PortfolioRecord]:
        """按状态过滤记录；``status=None`` 返回全部。"""
        rows = list(self.records)
        if status:
            rows = [record for record in rows if record.status == status]
        return rows

    def holding_codes(self) -> list[str]:
        return [record.code for record in self.records if record.status == STATUS_HOLDING]

    def watch_codes(self) -> list[str]:
        return [record.code for record in self.records if record.status == STATUS_WATCH]

    def closed_codes(self) -> list[str]:
        return [record.code for record in self.records if record.status == STATUS_CLOSED]
