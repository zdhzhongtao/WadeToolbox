"""标的池合并：配置代码列表 + 外部清单文件，去重保序。

外部清单文件每行一个代码；以 ``#`` 开头的行视为注释并跳过；空行忽略。
"""

from __future__ import annotations

from pathlib import Path
from typing import Iterable


def normalize_codes(codes: Iterable[str]) -> list[str]:
    """去除空白、去重并保持原始顺序。"""
    seen: set[str] = set()
    result: list[str] = []
    for raw in codes:
        code = (raw or "").strip()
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
