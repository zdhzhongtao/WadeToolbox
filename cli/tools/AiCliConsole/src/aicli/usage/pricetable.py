"""Price table management stored in `%APPDATA%\\AiCliConsole\\config.toml` (元 / 1M tokens)."""

from __future__ import annotations

import math
import os
import tomllib
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..providers import strip_context_suffix
from ..toml_edit import remove_toml_table, set_toml_keys


@dataclass(frozen=True)
class ModelPrice:
    model: str
    input_price: float
    output_price: float
    cache_read_price: float = 0.0
    cache_write_price: float = 0.0

    def estimate_cost(
        self,
        input_tokens: int,
        output_tokens: int,
        cache_read_tokens: int,
        cache_write_tokens: int,
    ) -> float:
        return (
            input_tokens * self.input_price
            + output_tokens * self.output_price
            + cache_read_tokens * self.cache_read_price
            + cache_write_tokens * self.cache_write_price
        ) / 1_000_000.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "input": _json_safe_price(self.input_price),
            "output": _json_safe_price(self.output_price),
            "cache_read": _json_safe_price(self.cache_read_price),
            "cache_write": _json_safe_price(self.cache_write_price),
        }


@dataclass
class PriceTable:
    prices: dict[str, ModelPrice]
    updated_at: str | None = None

    def lookup(self, model: str) -> ModelPrice | None:
        if model in self.prices:
            return self.prices[model]
        base = strip_context_suffix(model)
        if base in self.prices:
            return self.prices[base]
        return None


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _finite_price(value: Any) -> float | None:
    """Return a finite non-negative float, or None for NaN/Inf/negative/non-numeric input."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        fv = float(value)
    elif isinstance(value, str):
        try:
            fv = float(value)
        except ValueError:
            return None
    else:
        return None
    if not math.isfinite(fv) or fv < 0:
        return None
    return fv


def _json_safe_price(value: Any) -> float:
    fv = _finite_price(value)
    return 0.0 if fv is None else fv


def _read_config_text(path: Path) -> tuple[str, str, bool]:
    """Read config.toml preserving newline style (CRLF/LF) and BOM presence."""
    raw = path.read_bytes()
    has_bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")
    newline = "\r\n" if "\r\n" in text else "\n"
    return text.replace("\r\n", "\n"), newline, has_bom


def _encode_config_text(text: str, newline: str, has_bom: bool) -> str:
    if newline != "\n":
        text = text.replace("\n", newline)
    return ("\ufeff" if has_bom else "") + text


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{os.getpid()}.tmp"
    try:
        with tmp.open("w", encoding="utf-8", newline="") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def load_price_table(config_path: Path) -> PriceTable:
    """Load configured prices; deliberately does NOT pre-fill guessed prices."""
    if not config_path.exists():
        return PriceTable(prices={}, updated_at=None)
    raw_text = config_path.read_text(encoding="utf-8-sig")
    if not raw_text.strip():
        return PriceTable(prices={}, updated_at=None)
    data = tomllib.loads(raw_text)
    meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
    updated_at = str(meta.get("prices_updated_at")) if meta.get("prices_updated_at") else None
    raw_prices = data.get("prices") if isinstance(data.get("prices"), dict) else {}
    prices: dict[str, ModelPrice] = {}
    for model_name, entry in raw_prices.items():
        if not isinstance(entry, dict):
            continue
        values: dict[str, float] = {}
        valid = True
        for key in ("input", "output", "cache_read", "cache_write"):
            fv = _finite_price(entry.get(key, 0.0))
            if fv is None:
                valid = False
                break
            values[key] = fv
        if not valid:
            # Skip corrupted / NaN / Inf / negative entries rather than poisoning cost estimates
            continue
        prices[model_name] = ModelPrice(
            model=model_name,
            input_price=values["input"],
            output_price=values["output"],
            cache_read_price=values["cache_read"],
            cache_write_price=values["cache_write"],
        )
    return PriceTable(prices=prices, updated_at=updated_at)


def set_model_price(
    config_path: Path,
    model: str,
    *,
    input_price: float,
    output_price: float,
    cache_read_price: float = 0.0,
    cache_write_price: float = 0.0,
) -> ModelPrice:
    if not model or not model.strip():
        raise ValueError("模型名不能为空")
    checked: dict[str, float] = {}
    for label, val in (
        ("input", input_price),
        ("output", output_price),
        ("cache_read", cache_read_price),
        ("cache_write", cache_write_price),
    ):
        fv = _finite_price(val)
        if fv is None:
            raise ValueError(f"{label} 单价必须为 >= 0 的有限数字（不能为 NaN / Inf / 负数）")
        checked[label] = fv
    if config_path.exists():
        text, newline, has_bom = _read_config_text(config_path)
    else:
        text, newline, has_bom = "", "\n", False
    now = _now_iso()
    updated = set_toml_keys(
        text,
        ("prices", model.strip()),
        {
            "input": checked["input"],
            "output": checked["output"],
            "cache_read": checked["cache_read"],
            "cache_write": checked["cache_write"],
        },
    )
    updated = set_toml_keys(updated, ("meta",), {"prices_updated_at": now})
    _atomic_write_text(config_path, _encode_config_text(updated, newline, has_bom))
    return ModelPrice(
        model=model.strip(),
        input_price=checked["input"],
        output_price=checked["output"],
        cache_read_price=checked["cache_read"],
        cache_write_price=checked["cache_write"],
    )


def _toml_prices_after_remove(text: str) -> dict:
    try:
        data = tomllib.loads(text) if text.strip() else {}
    except Exception:
        return {}
    prices = data.get("prices")
    return prices if isinstance(prices, dict) else {}


def remove_model_price(config_path: Path, model: str) -> bool:
    if not config_path.exists():
        return False
    text, newline, has_bom = _read_config_text(config_path)
    data = tomllib.loads(text) if text.strip() else {}
    raw_prices = data.get("prices") if isinstance(data.get("prices"), dict) else {}
    if model not in raw_prices:
        return False
    # 同时支持 [prices.<model>] 表与 [prices] 内联键（model = {{...}}）两种写法
    updated = set_toml_keys(text, ("prices",), {}, remove_keys=[model])
    if model in _toml_prices_after_remove(updated):
        updated = remove_toml_table(text, ("prices", model))
    updated = set_toml_keys(updated, ("meta",), {"prices_updated_at": _now_iso()})
    _atomic_write_text(config_path, _encode_config_text(updated, newline, has_bom))
    return True


def load_project_prefixes(config_path: Path) -> dict[str, str] | None:
    if not config_path.exists():
        return None
    raw_text = config_path.read_text(encoding="utf-8-sig")
    if not raw_text.strip():
        return None
    data = tomllib.loads(raw_text)
    projects = data.get("projects")
    if not isinstance(projects, dict) or not projects:
        return None
    return {str(k): str(v) for k, v in projects.items()}
