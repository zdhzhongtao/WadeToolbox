"""Windows DPAPI encrypted secret store (`%APPDATA%\\AiCliConsole\\secrets.dat`).

Uses only Python stdlib `ctypes` calling `crypt32.CryptProtectData` /
`crypt32.CryptUnprotectData` with `CRYPTPROTECT_UI_FORBIDDEN` (current-user scope).
"""

from __future__ import annotations

import ctypes
import json
import os
import sys
from ctypes import wintypes
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .format import mask_secret

CRYPTPROTECT_UI_FORBIDDEN = 0x1


class SecretsError(RuntimeError):
    """Raised when DPAPI encryption/decryption or secret storage fails."""


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def is_dpapi_available() -> bool:
    return sys.platform == "win32"


if sys.platform == "win32":
    # use_last_error=True 才能让 ctypes.get_last_error() 拿到真实 Win32 错误码
    _crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        wintypes.LPCWSTR,
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    _crypt32.CryptProtectData.restype = wintypes.BOOL

    _crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        ctypes.POINTER(wintypes.LPWSTR),
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    _crypt32.CryptUnprotectData.restype = wintypes.BOOL

    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _kernel32.LocalFree.restype = ctypes.c_void_p
else:  # pragma: no cover - non-Windows platforms only exercise the error path
    _crypt32 = None
    _kernel32 = None


def _make_blob(data: bytes) -> tuple[_DATA_BLOB, ctypes.Array[ctypes.c_char]]:
    # create_string_buffer 需要至少 1 字节容量；空数据时 cbData 保持为 0
    buf = ctypes.create_string_buffer(data, max(1, len(data)))
    blob = _DATA_BLOB(
        cbData=len(data),
        pbData=ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)),
    )
    return blob, buf


def _dpapi_protect(plaintext: bytes) -> bytes:
    if not is_dpapi_available() or _crypt32 is None or _kernel32 is None:
        raise SecretsError("当前平台不是 Windows，无法使用 DPAPI 加密存储")

    in_blob, _in_buf = _make_blob(plaintext)
    out_blob = _DATA_BLOB()
    ok = _crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        "AiCliConsoleSecrets",
        None,
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        err = ctypes.get_last_error()
        if out_blob.pbData:
            _kernel32.LocalFree(out_blob.pbData)
        raise SecretsError(f"DPAPI CryptProtectData 失败 (error={err})")
    if not out_blob.pbData or out_blob.cbData == 0:
        if out_blob.pbData:
            _kernel32.LocalFree(out_blob.pbData)
        raise SecretsError("DPAPI CryptProtectData 返回空数据")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        _kernel32.LocalFree(out_blob.pbData)


def _dpapi_unprotect(ciphertext: bytes) -> bytes:
    if not is_dpapi_available() or _crypt32 is None or _kernel32 is None:
        raise SecretsError("当前平台不是 Windows，无法使用 DPAPI 解密读取")

    in_blob, _in_buf = _make_blob(ciphertext)
    out_blob = _DATA_BLOB()
    ok = _crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        err = ctypes.get_last_error()
        if out_blob.pbData:
            _kernel32.LocalFree(out_blob.pbData)
        raise SecretsError(f"DPAPI CryptUnprotectData 失败 (error={err})")
    if not out_blob.pbData or out_blob.cbData == 0:
        if out_blob.pbData:
            _kernel32.LocalFree(out_blob.pbData)
        raise SecretsError("DPAPI CryptUnprotectData 返回空数据")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        _kernel32.LocalFree(out_blob.pbData)


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _replace_with_retry(src: Path, dst: Path, attempts: int = 5) -> None:
    """Windows 上 os.replace 可能因杀毒/索引短暂占用而失败，稍作重试。"""
    import time as _time

    for i in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if i == attempts - 1:
                raise
            _time.sleep(0.05 * (i + 1))


class SecretStore:
    """Encrypted key-value store backed by `secrets.dat`."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def _load_payload(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"version": 1, "secrets": {}}
        raw = self.path.read_bytes()
        if not raw:
            return {"version": 1, "secrets": {}}
        try:
            decrypted = _dpapi_unprotect(raw)
            obj = json.loads(decrypted.decode("utf-8"))
        except SecretsError:
            raise
        except Exception as exc:
            raise SecretsError(f"secrets.dat 解析失败: {exc}") from exc
        if not isinstance(obj, dict) or not isinstance(obj.get("secrets"), dict):
            raise SecretsError("secrets.dat 格式不正确")
        return obj

    def _save_payload(self, payload: dict[str, Any]) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        encrypted = _dpapi_protect(data)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.path.parent / f".{self.path.name}.{os.getpid()}.tmp"
        try:
            with tmp_path.open("wb") as fh:
                fh.write(encrypted)
                fh.flush()
                os.fsync(fh.fileno())
            _replace_with_retry(tmp_path, self.path)
        except Exception:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
            raise

    def get(self, name: str) -> str | None:
        if not name or not self.path.exists():
            return None
        payload = self._load_payload()
        entry = payload["secrets"].get(name)
        if isinstance(entry, dict):
            val = entry.get("value")
            return str(val) if isinstance(val, str) and val else None
        if isinstance(entry, str) and entry:
            return entry
        return None

    def set(self, name: str, value: str) -> None:
        if not name or not name.strip():
            raise SecretsError("密钥名称不能为空")
        if not value:
            raise SecretsError("密钥值不能为空")
        payload = self._load_payload()
        payload["version"] = 1
        payload["secrets"][name.strip()] = {
            "value": value,
            "updated_at": _now_iso(),
        }
        self._save_payload(payload)

    def delete(self, name: str) -> bool:
        if not self.path.exists():
            return False
        payload = self._load_payload()
        if name not in payload["secrets"]:
            return False
        del payload["secrets"][name]
        self._save_payload(payload)
        return True

    def list_masked(self) -> list[dict[str, str]]:
        if not self.path.exists():
            return []
        payload = self._load_payload()
        items: list[dict[str, str]] = []
        for name in sorted(payload["secrets"].keys()):
            entry = payload["secrets"][name]
            if isinstance(entry, dict):
                val = str(entry.get("value") or "")
                updated_at = str(entry.get("updated_at") or "")
            else:
                val = str(entry or "")
                updated_at = ""
            items.append(
                {
                    "name": name,
                    "masked": mask_secret(val),
                    "updated_at": updated_at,
                }
            )
        return items

    def all_values(self) -> list[str]:
        """Return raw secret values strictly for internal redaction defense-in-depth."""
        if not self.path.exists():
            return []
        try:
            payload = self._load_payload()
        except SecretsError:
            return []
        vals: list[str] = []
        for entry in payload["secrets"].values():
            if isinstance(entry, dict) and isinstance(entry.get("value"), str):
                if entry["value"]:
                    vals.append(entry["value"])
            elif isinstance(entry, str) and entry:
                vals.append(entry)
        return vals


_TRANSPORT_PREFIX_RE = ("secret=", "api_key=", "api-key=")


def strip_secret_transport_prefix(raw: str | None) -> str:
    """Strip surrounding whitespace and an optional `secret=`/`api_key=` transport prefix."""
    cleaned = (raw or "").strip()
    lower = cleaned.lower()
    for prefix in _TRANSPORT_PREFIX_RE:
        if lower.startswith(prefix):
            return cleaned[len(prefix) :].strip()
    return cleaned


def read_user_env_vars() -> dict[str, str]:
    """Return process env merged with HKCU\\Environment on Windows.

    WadeCliHub strips non-allowlisted env vars when spawning CLI subprocesses, so
    reading HKCU\\Environment lets `keys discover` still find user-defined API keys.
    Skipped when `AICLI_HOME` is set so unit tests remain isolated from host registry.
    """
    merged = {k: v for k, v in os.environ.items() if v}
    if sys.platform != "win32" or os.environ.get("AICLI_HOME"):
        return merged
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment") as key:
            index = 0
            while True:
                try:
                    name, val, _kind = winreg.EnumValue(key, index)
                except OSError:
                    break
                index += 1
                if isinstance(name, str) and isinstance(val, str) and val.strip():
                    merged.setdefault(name, val.strip())
    except Exception:
        pass
    return merged


def resolve_secret(
    store: SecretStore,
    secret_name: str | None,
    env_key: str | None = None,
) -> tuple[str | None, str]:
    """Resolve a secret value preferring DPAPI store, then environment variable.

    Returns `(value, source_label)` where `source_label` is `'dpapi'`, `'env'`, or `'none'`.
    """
    if secret_name:
        try:
            val = store.get(secret_name)
        except SecretsError:
            val = None
        if val:
            return val, "dpapi"
    if env_key:
        val = os.environ.get(env_key)
        if val:
            return val, f"env:{env_key}"
    return None, "none"
