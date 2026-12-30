"""策略参数集（profile）清单、激活项解析与基线合并。

每个 profile 可覆盖 ``screening`` / ``engine`` / ``backtest`` 三段；合并规则：
字典递归深合并，列表整体覆盖。未知 profile id 回退内置 ``default`` 基线。

本模块只做配置结构合并，不发起网络请求，不产生交易委托。
"""

from __future__ import annotations

import copy
from typing import Any

DEFAULT_PROFILE_ID = "default"

_BASELINE_PROFILE: dict[str, Any] = {
    "id": DEFAULT_PROFILE_ID,
    "name": "默认策略",
    "description": "引擎默认评分口径",
    "builtin": True,
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def list_profiles(config: dict[str, Any]) -> list[dict[str, Any]]:
    """返回内置基线 + 用户配置 profiles 列表；缺失字段补齐默认值。"""
    profiles: list[dict[str, Any]] = [dict(_BASELINE_PROFILE)]
    strategy_cfg = config.get("strategy") or {}
    raw_profiles = strategy_cfg.get("profiles") or []
    if not isinstance(raw_profiles, list):
        return profiles

    for index, raw in enumerate(raw_profiles):
        if not isinstance(raw, dict):
            continue
        profile_id = str(raw.get("id") or f"profile-{index + 1}")
        name = str(raw.get("name") or profile_id)
        description = str(raw.get("description") or "")
        profiles.append(
            {
                "id": profile_id,
                "name": name,
                "description": description,
                "builtin": False,
                "screening": copy.deepcopy(raw.get("screening") or {}),
                "engine": copy.deepcopy(raw.get("engine") or {}),
                "backtest": copy.deepcopy(raw.get("backtest") or {}),
            }
        )
    return profiles


def get_active_profile_id(config: dict[str, Any]) -> str:
    """返回当前激活 profile id；缺省或空串回退 ``default``。"""
    strategy_cfg = config.get("strategy") or {}
    active = strategy_cfg.get("active")
    if active is None or str(active).strip() == "":
        return DEFAULT_PROFILE_ID
    return str(active)


def resolve_profile(config: dict[str, Any], profile_id: str) -> dict[str, Any]:
    """合并基线配置与指定 profile 覆盖段；未知 id 回退 ``default``。

    :return: ``{profile_id, name, description, screening, engine, backtest}``。
    """
    baseline_screening = copy.deepcopy(config.get("screening") or {})
    baseline_engine = copy.deepcopy(config.get("engine") or {})
    baseline_backtest = copy.deepcopy(config.get("backtest") or {})

    profiles = list_profiles(config)
    matched: dict[str, Any] | None = None
    for profile in profiles:
        if profile["id"] == profile_id:
            matched = profile
            break

    if matched is None:
        matched = profiles[0]

    resolved = {
        "profile_id": matched["id"],
        "name": matched["name"],
        "description": matched["description"],
        "screening": _deep_merge(baseline_screening, matched.get("screening") or {}),
        "engine": _deep_merge(baseline_engine, matched.get("engine") or {}),
        "backtest": _deep_merge(baseline_backtest, matched.get("backtest") or {}),
    }
    return resolved
