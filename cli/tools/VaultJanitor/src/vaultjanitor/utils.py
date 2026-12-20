"""通用工具函数：哈希、时间戳、路径与 URI 处理。"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
from typing import Any
from urllib.parse import quote


def now_stamp() -> str:
    """生成适合目录名的本地时间戳 YYYYMMDD-HHMMSS-fff。"""
    dt = datetime.now()
    return dt.strftime("%Y%m%d-%H%M%S") + f"-{dt.microsecond // 1000:03d}"


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def format_bytes(num_bytes: int) -> str:
    value = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024.0 or unit == "TB":
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.2f} {unit}"
        value /= 1024.0
    return f"{num_bytes} B"


def norm_rel_path(rel_path: str) -> str:
    """统一相对路径分隔符为 '/' 并去除前导 './' 和多余斜杠。"""
    p = rel_path.replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    p = p.lstrip("/")
    return p


def obsidian_uri(vault_name: str, rel_path: str) -> str:
    """构造 Obsidian 跳转 URI：obsidian://open?vault=...&file=..."""
    clean_rel = norm_rel_path(rel_path)
    return (
        "obsidian://open?vault="
        + quote(vault_name, safe="")
        + "&file="
        + quote(clean_rel, safe="/")
    )


def atomic_write_bytes(target: Path, data: bytes) -> None:
    """在目标目录创建临时文件并原子替换写入。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=".vj-tmp-", suffix=".tmp", dir=str(target.parent)
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        for attempt in range(3):
            try:
                os.replace(tmp_path, target)
                break
            except PermissionError:
                # 目标被其他进程（同步盘/杀毒/编辑器）短暂占用时重试 3 次，每次间隔 50ms
                if attempt == 2:
                    raise
                time.sleep(0.05)
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise


def atomic_write_json(target: Path, payload: Any) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    atomic_write_bytes(target, text.encode("utf-8"))


def atomic_write_text(target: Path, text: str, encoding: str = "utf-8") -> None:
    atomic_write_bytes(target, text.encode(encoding))


def read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)
