"""本地通知/报告 manifest。

不配置外部凭据、不真实上传时，只落盘一份机器可读清单：
产物绝对路径与校验值、运行日期、状态、错误摘要、数据版本/新鲜度/质量、
摘要计数、各投递渠道状态。附件上传在没有可用渠道时显式 ``skipped``，
绝不声称已上传或已推送成功。
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from pathlib import Path
from typing import Any, Optional

from ..nightly.runstate import (
    atomic_write_json,
    file_entry,
    now_iso,
)

MANIFEST_NAME = "notification_manifest.json"
SCHEMA_VERSION = 1

# 这些字段每次运行都会变化，不参与内容指纹
_FINGERPRINT_EXCLUDE = {
    "generated_at", "delivery", "manifest_path", "fingerprint",
}


def canonical_json(payload: Any) -> str:
    return json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        default=str,
    )


def content_fingerprint(payload: dict[str, Any]) -> str:
    stable = {k: v for k, v in payload.items() if k not in _FINGERPRINT_EXCLUDE}
    return hashlib.sha256(canonical_json(stable).encode("utf-8")).hexdigest()


def build_manifest(
    *,
    run_date: str,
    status: str,
    summary: Optional[dict[str, Any]] = None,
    error_summary: Optional[str] = None,
    started_at: Optional[str] = None,
    finished_at: Optional[str] = None,
    data_version: Optional[dict[str, Any]] = None,
    freshness: Optional[dict[str, Any]] = None,
    data_quality: Optional[dict[str, Any]] = None,
    artifacts: Optional[dict[str, str | Path]] = None,
    ledger_path: Optional[str | Path] = None,
    idempotency_key: Optional[str] = None,
    delivery: Optional[dict[str, Any]] = None,
    generated_at: Optional[str] = None,
) -> dict[str, Any]:
    """组装 manifest（不写盘）。artifacts 为逻辑名->文件路径。"""
    artifact_entries: dict[str, Any] = {}
    for name, path in (artifacts or {}).items():
        artifact_entries[name] = file_entry(path)
    if ledger_path:
        artifact_entries["ledger"] = file_entry(ledger_path)

    manifest: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": generated_at or now_iso(),
        "run_date": run_date,
        "idempotency_key": idempotency_key or f"nightly:{run_date}",
        "status": status,
        "error_summary": (error_summary or "")[:2000] or None,
        "started_at": started_at,
        "finished_at": finished_at,
        "data_version": data_version,
        "freshness": freshness,
        "data_quality": data_quality,
        "summary": summary or {},
        "artifacts": artifact_entries,
        "delivery": delivery or {},
    }
    manifest["fingerprint"] = content_fingerprint(manifest)
    return manifest


def write_manifest(out_dir: str | Path, manifest: dict[str, Any]) -> Path:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / MANIFEST_NAME
    atomic_write_json(path, manifest)
    return path


def attachment_status(
    artifacts: dict[str, Any],
    *,
    uploader: Optional[Any] = None,
) -> dict[str, Any]:
    """附件渠道状态。

    没有注入 uploader（当前没有可用附件上传凭据/渠道）时，统一标记
    ``skipped`` 并说明原因；存在 uploader 时逐个尝试，失败隔离。
    """
    if uploader is None:
        return {
            "status": "skipped",
            "reason": "no_attachment_channel_configured",
            "files": {
                name: {"status": "skipped", "reason": "no_uploader"}
                for name in (artifacts or {})
            },
        }
    results: dict[str, Any] = {}
    for name, entry in (artifacts or {}).items():
        if not entry.get("exists"):
            results[name] = {"status": "missing"}
            continue
        try:
            uploaded = uploader(entry["path"])
            results[name] = {
                "status": "uploaded",
                "reference": uploaded,
            }
        except Exception as exc:  # noqa: BLE001 - 附件失败不得拖垮主流程
            results[name] = {"status": "failed", "error": str(exc)[:500]}
    overall = "uploaded" if all(
        r.get("status") == "uploaded" for r in results.values()
    ) else "partial"
    return {"status": overall, "files": results}


def build_multipart(
    fields: Optional[dict[str, str]] = None,
    files: Optional[dict[str, tuple[str, bytes, str]]] = None,
    *,
    boundary: str = "----ChanlunScannerBoundary7f3a9c",
) -> tuple[bytes, str]:
    """离线构造 multipart/form-data 请求体（供可选附件上传使用/测试）。

    ``files``: ``{字段名: (文件名, 字节内容, MIME)}``。
    不发起任何网络请求；无渠道时不应被调用。
    """
    fields = fields or {}
    files = files or {}
    body = bytearray()
    for name, value in fields.items():
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode()
        )
        body.extend(str(value).encode("utf-8"))
        body.extend(b"\r\n")
    for name, (filename, content, mime) in files.items():
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(
            f'Content-Disposition: form-data; name="{name}"; '
            f'filename="{filename}"\r\n'.encode()
        )
        body.extend(f"Content-Type: {mime}\r\n\r\n".encode())
        body.extend(content)
        body.extend(b"\r\n")
    body.extend(f"--{boundary}--\r\n".encode())
    return bytes(body), f"multipart/form-data; boundary={boundary}"
