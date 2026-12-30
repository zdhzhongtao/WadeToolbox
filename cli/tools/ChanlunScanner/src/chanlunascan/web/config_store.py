"""运行期配置的白名单更新、对外快照与持久化（仅标准库）。

职责边界：

- 仅允许修改 :data:`WHITELIST` 列出的嵌套键；其余键拒绝并抛 :class:`ValueError`。
- :func:`get_public_config` 生成下发给前端的可编辑快照，剔除 ``web.auth`` 哈希与盐值。
- :func:`save_user_config` 把运行期配置写回用户 JSON；``web.auth`` 哈希保留落盘。

本模块不发起网络请求，不读取交易账户。
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

#: 白名单：嵌套路径 -> 类型规格。``dict`` 规格表示整字典深合并，子键不再单独校验。
WHITELIST: dict[str, str] = {
    "pool.codes": "list",
    "pool.external_list_file": "str_or_none",
    "period": "str",
    "history_days": "number",
    "engine": "dict",
    "screening": "dict",
    "strategy.active": "str",
    "strategy.profiles": "list",
    "backtest": "dict",
    "holidays": "dict",
    "web.host": "str",
    "web.port": "number",
    "web.admin_user": "str",
    "report.out_dir": "str",
    "report.include_html": "bool",
}


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _validate(field: str, value: Any, spec: str) -> None:
    if spec == "list":
        if not isinstance(value, list):
            raise ValueError(f"字段 {field} 必须为列表")
    elif spec == "dict":
        if not isinstance(value, dict):
            raise ValueError(f"字段 {field} 必须为对象")
    elif spec == "str":
        if not isinstance(value, str):
            raise ValueError(f"字段 {field} 必须为字符串")
    elif spec == "str_or_none":
        if value is not None and not isinstance(value, str):
            raise ValueError(f"字段 {field} 必须为字符串或 null")
    elif spec == "number":
        if not _is_number(value):
            raise ValueError(f"字段 {field} 必须为数字")
    elif spec == "bool":
        if not isinstance(value, bool):
            raise ValueError(f"字段 {field} 必须为布尔值")
    else:  # pragma: no cover - 规格表内部一致
        raise ValueError(f"未知类型规格: {spec}")


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def _merge_whitelisted(node: dict[str, Any], updates: dict[str, Any], prefix: str) -> None:
    for key, value in updates.items():
        path = f"{prefix}.{key}" if prefix else key
        if path in WHITELIST:
            spec = WHITELIST[path]
            _validate(path, value, spec)
            existing = node.get(key)
            if spec == "dict" and isinstance(existing, dict) and isinstance(value, dict):
                node[key] = _deep_merge(existing, value)
            else:
                node[key] = copy.deepcopy(value)
        elif isinstance(value, dict):
            child = node.get(key)
            if not isinstance(child, dict):
                child = {}
                node[key] = child
            _merge_whitelisted(child, value, path)
        else:
            raise ValueError(f"非法配置键: {path}")


def get_public_config(config: dict[str, Any]) -> dict[str, Any]:
    """返回可下发前端的配置快照；剔除 ``web.auth``（哈希与盐值不下发）。

    路径占位符在加载阶段已解析，此处原样返回，不做二次替换。
    """
    snapshot = copy.deepcopy(config)
    web = snapshot.get("web")
    if isinstance(web, dict) and "auth" in web:
        web.pop("auth", None)
    return snapshot


def update_config(config: dict[str, Any], updates: dict[str, Any]) -> dict[str, Any]:
    """把白名单内更新深合并进运行期配置；非法键或类型不符抛 :class:`ValueError`。

    :param config: 运行期配置字典（原地修改并返回）。
    :param updates: 待更新的嵌套字典。
    :return: 更新后的同一配置字典。
    """
    if not isinstance(config, dict):
        raise ValueError("config 必须为字典")
    if not isinstance(updates, dict):
        raise ValueError("updates 必须为字典")
    _merge_whitelisted(config, updates, "")
    return config


def save_user_config(config: dict[str, Any], path: str | Path) -> None:
    """把配置写入用户 JSON（UTF-8、indent=2、ensure_ascii=False）；目录自动创建。

    ``web.auth`` 哈希与盐值一并保留落盘，便于下次启动复用同一凭据。
    """
    target = Path(path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(config, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
