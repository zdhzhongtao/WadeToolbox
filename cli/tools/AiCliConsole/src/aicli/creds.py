"""Credential expiry registry and health alerts (`aicli creds-health`).

Stores metadata only: labels, customers, expiry dates, renewal hints, optional renewal
command / certificate path / git repository URL. Plaintext PATs, client secrets and
certificate passwords are never accepted, read, or written by this module.
"""

from __future__ import annotations

import json
import locale
import os
import re
import subprocess
from dataclasses import dataclass, replace
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .format import redact_text

WARN_WINDOW_DAYS = 7
VALID_KINDS = ("ado_pat", "dataverse_secret", "pfx_cert")
KIND_LABELS = {
    "ado_pat": "ADO PAT",
    "dataverse_secret": "Dataverse ClientSecret",
    "pfx_cert": ".pfx 证书",
}
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_OUTPUT_LIMIT = 4000
_DEFAULT_COMMAND_TIMEOUT = 180.0
_DEFAULT_GIT_TIMEOUT = 20.0


class CredsHealthError(ValueError):
    """Raised for invalid credential metadata or an unreadable registry file."""


@dataclass(frozen=True)
class CredItem:
    id: str
    kind: str
    label: str
    customer: str
    expires_on: str
    renew_hint: str
    path: str
    command: str
    git_check_url: str
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "kind_label": KIND_LABELS.get(self.kind, self.kind),
            "label": self.label,
            "customer": self.customer,
            "expires_on": self.expires_on,
            "renew_hint": self.renew_hint,
            "path": self.path,
            "command": self.command,
            "git_check_url": self.git_check_url,
            "updated_at": self.updated_at,
        }


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _validate_expires(value: str) -> str:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value or ""):
        raise CredsHealthError(f"到期日期格式非法: {value!r}（应为 YYYY-MM-DD）")
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise CredsHealthError(f"到期日期非法: {value!r}") from exc
    return value


def _validate_git_url(value: str) -> str:
    if not value:
        return ""
    if value.startswith("https://") or value.startswith("ssh://") or value.startswith("git@"):
        return value
    raise CredsHealthError("git 校验地址仅支持 https://、ssh:// 或 git@ 形式")


def validate_item_fields(
    *,
    item_id: str,
    kind: str,
    expires_on: str,
    label: str = "",
    git_check_url: str = "",
) -> None:
    if not _ID_RE.fullmatch(item_id or ""):
        raise CredsHealthError("登记 id 只能包含字母、数字、点、下划线和连字符（首字符须为字母或数字，最长 64 位）")
    if kind not in VALID_KINDS:
        raise CredsHealthError(f"不支持的凭据类型: {kind!r}（可用: {', '.join(VALID_KINDS)}）")
    if not label.strip():
        raise CredsHealthError("label（显示名称）不能为空")
    _validate_expires(expires_on)
    _validate_git_url(git_check_url)


def load_items(path: Path) -> list[CredItem]:
    """Read the registry; a missing file is an empty registry, a corrupt file is an error."""
    if not path.exists():
        return []
    try:
        raw = path.read_bytes()
        if not raw.strip():
            return []
        obj = json.loads(raw.decode("utf-8-sig"))
    except Exception as exc:
        raise CredsHealthError(f"凭据登记表读取失败: {exc}") from exc
    if not isinstance(obj, dict) or not isinstance(obj.get("items"), list):
        raise CredsHealthError("凭据登记表格式不正确（应为 {\"version\": 1, \"items\": [...]}）")
    items: list[CredItem] = []
    seen: set[str] = set()
    for entry in obj["items"]:
        if not isinstance(entry, dict):
            continue
        item_id = str(entry.get("id") or "")
        if not item_id or item_id in seen:
            continue
        seen.add(item_id)
        kind = str(entry.get("kind") or "")
        if kind not in VALID_KINDS:
            continue
        items.append(
            CredItem(
                id=item_id,
                kind=kind,
                label=str(entry.get("label") or item_id),
                customer=str(entry.get("customer") or ""),
                expires_on=str(entry.get("expires_on") or ""),
                renew_hint=str(entry.get("renew_hint") or ""),
                path=str(entry.get("path") or ""),
                command=str(entry.get("command") or ""),
                git_check_url=str(entry.get("git_check_url") or ""),
                updated_at=str(entry.get("updated_at") or ""),
            )
        )
    return sorted(items, key=lambda i: (i.expires_on, i.id))


def save_items(path: Path, items: list[CredItem]) -> None:
    """Atomically write the metadata registry (UTF-8, sorted by expiry)."""
    payload = {
        "version": 1,
        "items": [i.to_dict() for i in sorted(items, key=lambda x: (x.expires_on, x.id))],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{os.getpid()}.tmp"
    try:
        with tmp.open("w", encoding="utf-8", newline="") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def add_item(path: Path, item: CredItem) -> list[CredItem]:
    validate_item_fields(
        item_id=item.id,
        kind=item.kind,
        expires_on=item.expires_on,
        label=item.label,
        git_check_url=item.git_check_url,
    )
    items = load_items(path)
    if any(i.id == item.id for i in items):
        raise CredsHealthError(f"凭据登记已存在: {item.id}（更新请用 update）")
    items.append(item)
    save_items(path, items)
    return items


def update_item(path: Path, item_id: str, **changes: Any) -> CredItem:
    items = load_items(path)
    found = next((i for i in items if i.id == item_id), None)
    if found is None:
        raise CredsHealthError(f"未找到凭据登记: {item_id}")
    updated = replace(found, **{k: v for k, v in changes.items() if v is not None}, updated_at=_now_iso())
    validate_item_fields(
        item_id=updated.id,
        kind=updated.kind,
        expires_on=updated.expires_on,
        label=updated.label,
        git_check_url=updated.git_check_url,
    )
    items = [updated if i.id == item_id else i for i in items]
    save_items(path, items)
    return updated


def remove_item(path: Path, item_id: str) -> bool:
    items = load_items(path)
    kept = [i for i in items if i.id != item_id]
    if len(kept) == len(items):
        return False
    save_items(path, kept)
    return True


def evaluate(item: CredItem, *, today: date | None = None, window_days: int = WARN_WINDOW_DAYS) -> dict[str, Any]:
    """Return days_left/status/message for one credential (expired < 0, expiring <= window)."""
    current = today or date.today()
    try:
        expiry = date.fromisoformat(item.expires_on)
    except (TypeError, ValueError):
        return {"days_left": None, "status": "invalid", "message": f"到期日格式无效：{item.expires_on!r}"}
    days_left = (expiry - current).days
    if days_left < 0:
        status = "expired"
        message = f"已过期 {-days_left} 天"
    elif days_left <= window_days:
        status = "expiring"
        message = "今天到期" if days_left == 0 else f"剩余 {days_left} 天"
    else:
        status = "ok"
        message = f"剩余 {days_left} 天"
    return {"days_left": days_left, "status": status, "message": message}


def health_report(
    path: Path,
    *,
    today: date | None = None,
    window_days: int = WARN_WINDOW_DAYS,
) -> dict[str, Any]:
    items = load_items(path)
    entries: list[dict[str, Any]] = []
    alerts: list[str] = []
    expired: list[str] = []
    expiring: list[str] = []
    invalid: list[str] = []
    for item in items:
        state = evaluate(item, today=today, window_days=window_days)
        entry = item.to_dict()
        entry.update(state)
        entries.append(entry)
        label = f"{item.label}（{item.id}，{KIND_LABELS.get(item.kind, item.kind)}）"
        if state["status"] == "invalid":
            invalid.append(item.id)
            alerts.append(f"[登记异常] {label} 到期日无效：{item.expires_on}")
        elif state["status"] == "expired":
            expired.append(item.id)
            alerts.append(f"[过期] {label} 到期于 {item.expires_on}，{state['message']}")
        elif state["status"] == "expiring":
            expiring.append(item.id)
            hint = f"；续期指引: {item.renew_hint}" if item.renew_hint else ""
            alerts.append(f"[即将到期] {label} 到期于 {item.expires_on}，{state['message']}{hint}")
    return {
        "path": str(path),
        "exists": path.exists(),
        "window_days": window_days,
        "items": entries,
        "expired": expired,
        "expiring": expiring,
        "invalid": invalid,
        "alerts": alerts,
        "ok": not expired and not invalid,
    }


def _decode_console(data: bytes | str | None) -> str:
    if data is None:
        return ""
    if isinstance(data, str):
        return data.strip()
    if not data:
        return ""
    encodings = ["utf-8"]
    if os.name == "nt":
        encodings.append("mbcs")
    preferred = locale.getpreferredencoding(False)
    if preferred:
        encodings.append(preferred)
    encodings.append("gbk")
    for enc in encodings:
        try:
            return data.decode(enc).strip()
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace").strip()


def run_renewal(
    item: CredItem,
    *,
    runner: Callable[..., Any] | None = None,
    command_timeout: float = _DEFAULT_COMMAND_TIMEOUT,
    git_timeout: float = _DEFAULT_GIT_TIMEOUT,
    work_dir: Path | None = None,
) -> dict[str, Any]:
    """Run the registered renewal command, then optionally verify git access (no prompts)."""
    if not item.command:
        return {"ok": False, "skipped": True, "message": "该登记未配置续期命令（--command）"}
    run = runner or subprocess.run
    command_args: list[str]
    if os.name == "nt":
        command_args = ["cmd.exe", "/c", item.command]
    else:  # pragma: no cover - used by non-Windows tests only
        command_args = ["/bin/sh", "-c", item.command]
    result: dict[str, Any] = {
        "ok": False,
        "skipped": False,
        "command": item.command,
        "returncode": None,
        "output_tail": "",
        "git_check": None,
        "message": "",
    }
    try:
        proc = run(command_args, capture_output=True, check=False, timeout=command_timeout, cwd=str(work_dir) if work_dir else None)
        code = int(getattr(proc, "returncode", 1))
        result["returncode"] = code
        combined = "\n".join(
            part for part in (_decode_console(getattr(proc, "stdout", None)), _decode_console(getattr(proc, "stderr", None))) if part
        )
        result["output_tail"] = redact_text(combined)[-_OUTPUT_LIMIT:]
    except Exception as exc:
        result["message"] = f"续期命令执行失败: {redact_text(str(exc))}"
        return result

    if code != 0:
        result["message"] = f"续期命令返回非零退出码 {code}"
        return result

    if item.git_check_url:
        env = dict(os.environ)
        env["GIT_TERMINAL_PROMPT"] = "0"
        git_args = ["git", "ls-remote", "--exit-code", item.git_check_url, "HEAD"]
        try:
            git_proc = run(git_args, capture_output=True, check=False, timeout=git_timeout, env=env)
            git_code = int(getattr(git_proc, "returncode", 1))
            git_msg = "通过" if git_code == 0 else f"git ls-remote 返回 {git_code}（可能凭据未生效或仓库不可达）"
            result["git_check"] = {"url": item.git_check_url, "ok": git_code == 0, "returncode": git_code, "message": git_msg}
        except Exception as exc:
            result["git_check"] = {
                "url": item.git_check_url,
                "ok": False,
                "returncode": None,
                "message": f"git 校验失败: {redact_text(str(exc))}",
            }
        if not result["git_check"]["ok"]:
            result["message"] = f"续期命令已执行，但 git 访问校验未通过: {result['git_check']['message']}"
            return result

    result["ok"] = True
    result["message"] = "续期命令执行成功" + (
        "，git 访问校验通过" if result["git_check"] else "（未配置 git 校验地址）"
    )
    return result
