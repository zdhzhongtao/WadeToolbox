"""信号跟踪台账：记录历史买卖候选，供后续复盘参考。

台账为本地 JSON 文件；损坏文件回退为空台账，不报错。台账统计仅反映历史候选记录，
**不代表未来收益**；本模块不提供下单、平仓或仓位管理动作。

记录 schema::

    {
      "id": "code+kind+signal_dt 去重键",
      "code": "", "kind": "buy1|buy2|sell1|sell2", "direction": "buy|sell",
      "signal_dt": "", "signal_price": 0.0, "strength": 0.0, "score": 0.0,
      "period": "10", "recorded_at": "ISO 时间", "status": "open",
      "close_dt": null, "close_price": null, "close_kind": null, "holding_bars": null,
      "outcome_pct": null, "note": ""
    }
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any, Iterable, Optional


class SignalLedger:
    """候选信号台账读写器。"""

    def __init__(self, ledger_file: str | Path, enabled: bool = True):
        self.enabled = bool(enabled)
        self.file_path = Path(ledger_file).expanduser()
        self.records: list[dict[str, Any]] = []
        if self.enabled:
            self._load()

    # ------------------------------------------------------------------ #
    # 持久化
    # ------------------------------------------------------------------ #

    def _load(self) -> None:
        if not self.file_path.exists():
            return
        try:
            data = json.loads(self.file_path.read_text(encoding="utf-8"))
            records = data.get("records") if isinstance(data, dict) else None
            if isinstance(records, list):
                self.records = [record for record in records if isinstance(record, dict)]
        except (json.JSONDecodeError, OSError, UnicodeDecodeError):
            self.records = []

    def _save(self) -> None:
        if not self.enabled:
            return
        self.file_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": 1, "records": self.records}
        self.file_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    # ------------------------------------------------------------------ #
    # 记录写入与了结
    # ------------------------------------------------------------------ #

    @staticmethod
    def _record_id(code: str, kind: str, signal_dt: str, period: str | None = None) -> str:
        base = f"{code}+{kind}+{signal_dt or ''}"
        # 日/周/月线沿用历史 ID（不含级别），保证旧台账不产生重复记录；
        # 分钟级别（5m/15m/30m/60m）加入周期后缀，避免跨级别同信号互相去重。
        if period and str(period) not in ("10", "11", "12"):
            base = f"{base}:{period}"
        return base

    def record_candidates(self, candidates: Iterable[Any], period: str) -> int:
        """新增候选按 id 去重写入 open 记录；已存在的记录不重复写入。返回新增条数。"""
        if not self.enabled:
            return 0
        existing = {record.get("id") for record in self.records}
        written = 0
        for candidate in candidates:
            record_id = self._record_id(
                candidate.code, candidate.signal_kind, candidate.signal_dt, period
            )
            if record_id in existing:
                continue
            level = getattr(candidate, "level", "") or str(period)
            record = {
                "id": record_id,
                "code": candidate.code,
                "kind": candidate.signal_kind,
                "direction": candidate.direction,
                "signal_dt": candidate.signal_dt,
                "signal_price": float(candidate.signal_price or 0.0),
                "strength": round(candidate.strength, 4),
                "score": round(candidate.score, 4),
                "period": str(period),
                "level": str(level),
                "signal_status": getattr(candidate, "status", "active") or "active",
                "recorded_at": dt.datetime.now().isoformat(timespec="seconds"),
                "status": "open",
                "close_dt": None,
                "close_price": None,
                "close_kind": None,
                "holding_bars": None,
                "outcome_pct": None,
                "note": candidate.summary,
            }
            self.records.append(record)
            existing.add(record_id)
            written += 1
        if written:
            self._save()
        return written

    def close_records(self, candidates: Iterable[Any]) -> int:
        """同一代码 open 的 buy 记录被 sell 候选了结；open 的 sell 记录被 buy 候选了结。

        返回了结条数。``holding_bars`` 在缺少行情序列时保持 ``None``。
        """
        if not self.enabled:
            return 0
        sells = [c for c in candidates if c.direction == "sell"]
        buys = [c for c in candidates if c.direction == "buy"]
        closed = 0
        for record in self.records:
            if record.get("status") != "open":
                continue
            if record["direction"] == "buy":
                match = next((c for c in sells if c.code == record["code"]), None)
            else:
                match = next((c for c in buys if c.code == record["code"]), None)
            if match is not None:
                self._close(record, match)
                closed += 1
        if closed:
            self._save()
        return closed

    @staticmethod
    def _close(record: dict[str, Any], candidate: Any) -> None:
        close_price = float(candidate.signal_price or 0.0)
        signal_price = float(record.get("signal_price") or 0.0)
        outcome: Optional[float] = None
        if signal_price > 0:
            if record["direction"] == "buy":
                outcome = (close_price - signal_price) / signal_price
            else:
                outcome = (signal_price - close_price) / signal_price
        record["status"] = "closed"
        record["close_dt"] = candidate.signal_dt
        record["close_price"] = close_price
        record["close_kind"] = candidate.signal_kind
        record["holding_bars"] = None
        record["outcome_pct"] = round(outcome, 6) if outcome is not None else None

    # ------------------------------------------------------------------ #
    # 查询与汇总
    # ------------------------------------------------------------------ #

    def list_records(self, status: str = "all", code: Optional[str] = None) -> list[dict[str, Any]]:
        """按状态（open / closed / all）与代码过滤台账记录。"""
        result = list(self.records)
        if status in ("open", "closed"):
            result = [record for record in result if record.get("status") == status]
        if code:
            result = [record for record in result if record.get("code") == code]
        return result

    def summary(self) -> dict[str, Any]:
        """返回 open / closed / 盈利 / 亏损 / 平均 outcome_pct；附历史统计免责文案。"""
        open_records = [record for record in self.records if record.get("status") == "open"]
        closed = [record for record in self.records if record.get("status") == "closed"]
        outcomes = [record["outcome_pct"] for record in closed if record.get("outcome_pct") is not None]
        wins = sum(1 for outcome in outcomes if outcome > 0)
        losses = sum(1 for outcome in outcomes if outcome < 0)
        avg_outcome = round(sum(outcomes) / len(outcomes), 6) if outcomes else None
        return {
            "open": len(open_records),
            "closed": len(closed),
            "wins": wins,
            "losses": losses,
            "avg_outcome_pct": avg_outcome,
            "note": "历史台账统计，不代表未来收益",
        }
