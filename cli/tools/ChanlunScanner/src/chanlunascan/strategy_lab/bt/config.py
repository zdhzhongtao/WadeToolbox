"""配置加载、路径解析、市场板块与涨跌停近似规则。

注意：本模块的涨跌停阈值是基于代码板块 / ST 标志的**近似值**，
不是交易所精确涨跌停价；历史规则存在变更（如创业板/科创板 20% 自
2020-08-24 / 2019-07-22 起实施，北交所 30% 自 2021-11-15 起实施），
报告中必须保留该局限说明。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.json"

# 近似涨跌停幅度（相对前收，单位：小数）。主板 9.8% 是考虑四舍五入后的
# 近似阈值；ST 4.9% 同理（名义 5%）。
LIMIT_PCT = {
    "main": 0.098,
    "gem": 0.198,
    "star": 0.198,
    "bj": 0.298,
    "st": 0.049,
}


def resolve_artifacts_root(config: dict[str, Any]) -> Path:
    root = config.get("output", {}).get(
        "artifacts_root",
        "/home/user/Doubao/chats/38457040031163906/artifacts/strategy-backtest-20261231",
    )
    return Path(root)


def board_of(code: str) -> str:
    """根据 Wind 代码数字前缀推断板块：main/gem/star/bj。

    注意：交易所后缀（.SH/.SZ/.BJ）只区分市场，不能据此判定板块——
    沪市主板 600/601/603/605 与科创板 688/689 同属上交所。
    仅用于近似涨跌停；stock_master.board 大多为空，故不依赖它。
    """
    c = (code or "").strip().upper()
    digits = c.split(".", 1)[0]
    if c.endswith(".BJ") or digits.startswith(("43", "83", "87", "88", "920")):
        return "bj"
    if digits.startswith(("688", "689")):
        return "star"
    if digits.startswith(("300", "301")):
        return "gem"
    # 沪市主板 600/601/603/605、深市主板 000/001/002/003 及其余默认
    return "main"


def market_of(code: str) -> str:
    """SH / SZ / BJ。"""
    c = (code or "").strip().upper()
    if c.endswith(".SH") or c.startswith(("60", "688", "689")):
        return "SH"
    if c.endswith(".BJ") or c.startswith(("43", "83", "87", "88", "920")):
        return "BJ"
    return "SZ"


def is_st_code(code: str, name: str | None = None, master_is_st: str | None = None) -> bool:
    """ST 判定：优先 stock_master.is_st，其次名称含 ST。"""
    if master_is_st and str(master_is_st).strip() == "是":
        return True
    if name and ("ST" in str(name).upper() or "退" in str(name)):
        return True
    return False


def limit_pct(code: str, name: str | None = None, master_is_st: str | None = None,
              overrides: dict | None = None) -> float:
    """返回该代码适用的近似涨跌停阈值。

    ST 优先于板块（ST 主板/创业板均按 5% 名义限制；创业板 ST 历史规则
    更复杂，这里统一保守取 4.9% 近似并在报告注明）。
    """
    ov = overrides or {}
    if is_st_code(code, name, master_is_st):
        return float(ov.get("st", LIMIT_PCT["st"]))
    b = board_of(code)
    return float(ov.get(b, LIMIT_PCT[b]))


@dataclass
class Config:
    raw: dict[str, Any]
    path: Path

    @classmethod
    def load(cls, path: str | Path | None = None) -> "Config":
        p = Path(path) if path else DEFAULT_CONFIG_PATH
        with p.open("r", encoding="utf-8") as f:
            data = json.load(f)
        return cls(raw=data, path=p)

    @property
    def data(self) -> dict:
        return self.raw.get("data", {})

    @property
    def costs(self) -> dict[str, dict]:
        return self.raw.get("costs", {})

    @property
    def portfolio(self) -> dict:
        return self.raw.get("portfolio", {})

    @property
    def liquidity(self) -> dict:
        return self.raw.get("liquidity", {})

    @property
    def limits(self) -> dict:
        return self.raw.get("limits", {})

    @property
    def strategies(self) -> dict:
        return self.raw.get("strategies", {})

    @property
    def chanlun(self) -> dict:
        return self.raw.get("chanlun", {})

    @property
    def output(self) -> dict:
        return self.raw.get("output", {})

    @property
    def artifacts_root(self) -> Path:
        return resolve_artifacts_root(self.raw)

    def out_dir(self, kind: str) -> Path:
        sub = self.output.get(kind, kind)
        d = self.artifacts_root / sub
        d.mkdir(parents=True, exist_ok=True)
        return d

    def smoke_dir(self) -> Path:
        d = self.artifacts_root / "results" / "smoke"
        d.mkdir(parents=True, exist_ok=True)
        return d
