"""Web 后台认证模块（仅标准库 ``hashlib`` / ``secrets`` / ``threading``）。

职责边界：

- 密码使用 PBKDF2-HMAC-SHA256 加盐哈希；校验走常量时间比较，避免时序侧信道。
- 会话由进程内 :class:`SessionStore` 维护；不写 Cookie 持久化、不接外部会话服务。
- :func:`ensure_auth` 在 ``web.auth`` 为空时生成一次性随机初始密码；明文密码仅由调用方
  在控制台一次性打印，**不写入日志文件、不下发前端**。

本模块不发起网络请求，也不产生任何交易委托。
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
from typing import Any, Optional

PBKDF2_ITERATIONS = 260_000
_ALGO = "sha256"


def hash_password(password: str, salt: bytes | None = None) -> dict[str, Any]:
    """对明文密码做 PBKDF2-HMAC-SHA256 加盐哈希。

    :param password: 明文密码；空字符串允许但调用方应避免。
    :param salt: 可选盐值字节；缺省时由 :mod:`secrets` 生成 16 字节随机盐。
    :return: ``{"salt": <hex>, "hash": <hex>, "iterations": 260000}``。
    """
    if salt is None:
        salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        _ALGO,
        password.encode("utf-8"),
        salt,
        PBKDF2_ITERATIONS,
    )
    return {
        "salt": salt.hex(),
        "hash": digest.hex(),
        "iterations": PBKDF2_ITERATIONS,
    }


def verify_password(password: str, stored: dict[str, Any]) -> bool:
    """校验明文密码与已存哈希是否匹配；缺字段或类型不符返回 ``False``。

    比较使用 :func:`hmac.compare_digest` 做常量时间比较。
    """
    if not isinstance(stored, dict):
        return False
    salt_hex = stored.get("salt")
    hash_hex = stored.get("hash")
    iterations = stored.get("iterations", PBKDF2_ITERATIONS)
    if not salt_hex or not hash_hex:
        return False
    try:
        salt = bytes.fromhex(str(salt_hex))
        expected = bytes.fromhex(str(hash_hex))
        iterations = int(iterations)
    except (TypeError, ValueError):
        return False
    digest = hashlib.pbkdf2_hmac(
        _ALGO,
        password.encode("utf-8"),
        salt,
        iterations,
    )
    return hmac.compare_digest(digest, expected)


class SessionStore:
    """进程内会话表；线程安全。

    会话 id 由 :func:`secrets.token_urlsafe` 生成；会话值为登录用户名。
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sessions: dict[str, str] = {}

    def create(self, user: str) -> str:
        """签发新会话 id 并绑定用户名。"""
        sid = secrets.token_urlsafe(32)
        with self._lock:
            self._sessions[sid] = user
        return sid

    def get(self, sid: str) -> Optional[str]:
        """按会话 id 取用户名；不存在返回 ``None``。"""
        if not sid:
            return None
        with self._lock:
            return self._sessions.get(sid)

    def destroy(self, sid: str) -> None:
        """销毁指定会话；不存在时静默忽略。"""
        with self._lock:
            self._sessions.pop(sid, None)

    def clear(self) -> None:
        """清空全部会话。"""
        with self._lock:
            self._sessions.clear()


def ensure_auth(web_cfg: dict[str, Any]) -> dict[str, Any]:
    """确保配置中存在认证凭据；缺失时生成随机初始密码与哈希。

    :param web_cfg: ``config["web"]`` 字典；本函数原地写入 ``auth`` 键。
    :return: ``{"user": <管理员用户名>, "password": <明文或 None>, "stored": <哈希字典>}``。
        当已有 auth 时 ``password`` 为 ``None``；明文密码仅在首次生成时返回一次。
    """
    if not isinstance(web_cfg, dict):
        raise ValueError("web_cfg 必须为字典")

    existing = web_cfg.get("auth")
    user = str(web_cfg.get("admin_user") or "admin")

    if existing:
        return {"user": user, "password": None, "stored": existing}

    plain_password = secrets.token_urlsafe(12)
    stored = hash_password(plain_password)
    web_cfg["auth"] = stored
    return {"user": user, "password": plain_password, "stored": stored}
