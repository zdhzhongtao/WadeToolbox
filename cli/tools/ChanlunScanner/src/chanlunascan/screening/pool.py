"""标的池合并：配置代码列表 + 外部清单文件，去重保序。

外部清单文件每行一个代码；以 ``#`` 开头的行视为注释并跳过；空行忽略。
行内代码后可跟空白分隔的名称（如 ``000001.SZ 平安银行``），名称仅作人工对照，
取数、缓存文件名与报告映射只使用首字段代码。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable

# A 股代码形态：6 位数字 + 交易所后缀；演示代码（DEMO01 等）不在此列，保持宽松放行。
_CODE_RE = re.compile(r"^[0-9]{6}\.(SZ|SH|BJ|sz|sh|bj)$")


def split_code_name(line: str) -> str:
    """从清单行中提取代码字段；忽略行内名称与首尾空白。"""
    token = (line or "").strip().split()[0] if (line or "").strip() else ""
    return token


def is_stock_code(token: str) -> bool:
    """判断是否为标准 A 股代码形态；演示/合成代码返回 False（仍允许入库，仅作标识）。"""
    return bool(_CODE_RE.match(token or ""))


def normalize_codes(codes: Iterable[str]) -> list[str]:
    """去除空白、去重并保持原始顺序；每行代码字段提取首 token。"""
    seen: set[str] = set()
    result: list[str] = []
    for raw in codes:
        code = split_code_name(raw)
        if code and code not in seen:
            seen.add(code)
            result.append(code)
    return result


def read_list_file(path: str | None) -> list[str]:
    """读取外部代码清单；文件缺失时返回空列表（不抛错），由上层给出提示。"""
    if not path:
        return []
    file_path = Path(path).expanduser()
    if not file_path.exists():
        return []
    lines: list[str] = []
    for line in file_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        lines.append(line)
    return normalize_codes(lines)


def merge_pool(config: dict) -> list[str]:
    """合并配置 ``pool.codes`` 与 ``pool.external_list_file`` 中的代码。"""
    pool_cfg = config.get("pool", {}) or {}
    codes = list(pool_cfg.get("codes") or [])
    codes.extend(read_list_file(pool_cfg.get("external_list_file")))
    return normalize_codes(codes)
