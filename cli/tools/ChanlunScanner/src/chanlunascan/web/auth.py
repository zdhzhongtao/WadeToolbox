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
import time
from typing import Any, Optional

PBKDF2_ITERATIONS = 260_000
_ALGO = "sha256"

#: 会话空闲超时（秒）；超过该时长未活动的会话在 :meth:`SessionStore.get` 时被清除。
#: 测试可在构造实例后覆盖实例属性 ``idle_seconds`` 以缩短阈值，无需第三方时间库。
SESSION_IDLE_SECONDS: int = 30 * 60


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
    每个会话记录最后活动单调时钟时间；空闲超过 ``idle_seconds`` 后在 ``get`` 时
    返回 ``None`` 并清除该 sid。
    """

    def __init__(self, idle_seconds: Optional[float] = None) -> None:
        self._lock = threading.Lock()
        self._sessions: dict[str, tuple[str, float]] = {}
        self.idle_seconds: float = (
            idle_seconds if idle_seconds is not None else float(SESSION_IDLE_SECONDS)
        )

    def create(self, user: str) -> str:
        """签发新会话 id 并绑定用户名；同时记录初始活动时间。"""
        sid = secrets.token_urlsafe(32)
        now = time.monotonic()
        with self._lock:
            self._sessions[sid] = (user, now)
        return sid

    def touch(self, sid: str) -> None:
        """刷新指定会话的最后活动时间；不存在时静默忽略。"""
        if not sid:
            return
        now = time.monotonic()
        with self._lock:
            entry = self._sessions.get(sid)
            if entry is not None:
                self._sessions[sid] = (entry[0], now)

    def get(self, sid: str) -> Optional[str]:
        """按会话 id 取用户名；不存在、已过期返回 ``None``（过期会话一并清除）。"""
        if not sid:
            return None
        now = time.monotonic()
        with self._lock:
            entry = self._sessions.get(sid)
            if entry is None:
                return None
            user, last_active = entry
            if now - last_active > self.idle_seconds:
                self._sessions.pop(sid, None)
                return None
            return user

    def destroy(self, sid: str) -> None:
        """销毁指定会话；不存在时静默忽略。"""
        with self._lock:
            self._sessions.pop(sid, None)

    def clear(self) -> None:
        """清空全部会话。"""
        with self._lock:
            self._sessions.clear()


def change_password(stored: dict[str, Any], old_password: str, new_password: str) -> dict[str, Any]:
    """校验旧密码并返回新密码的哈希字典。

    :param stored: 当前已存哈希字典（``verify_password`` 校验对象）。
    :param old_password: 旧明文密码；不通过抛 ``ValueError("旧密码不正确")``。
    :param new_password: 新明文密码；长度 < 6 抛 :class:`ValueError`。
    :return: :func:`hash_password(new_password)` 新哈希字典；调用方自行写回配置。
    """
    if not verify_password(old_password, stored):
        raise ValueError("旧密码不正确")
    if new_password is None or len(str(new_password)) < 6:
        raise ValueError("新密码长度不能少于 6 位")
    return hash_password(str(new_password))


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
