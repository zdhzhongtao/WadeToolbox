"""Single-instance lock, proxy-free loopback probe, port selection, and browser launcher."""

from __future__ import annotations

import json
import os
import secrets
import signal
import socket
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any

from .audit import now_iso
from .config import DEFAULT_PORT, PORT_SEARCH_COUNT, HubPaths, atomic_write_text
from .server import create_server


def _no_proxy_opener() -> urllib.request.OpenerDirector:
    # Always bypass Windows system proxy when probing 127.0.0.1
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _probe_existing_instance(lock_data: dict[str, Any]) -> str | None:
    """Return a fresh boot nonce if lock_data points to a healthy live WadeCliHub."""
    port = lock_data.get("port")
    local_secret = lock_data.get("local_secret")
    if not isinstance(port, int) or not isinstance(local_secret, str) or not local_secret:
        return None
    opener = _no_proxy_opener()
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/ping",
            method="GET",
            headers={"Host": f"127.0.0.1:{port}"},
        )
        with opener.open(req, timeout=1.5) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        if not payload.get("ok") or payload.get("data", {}).get("app") != "WadeCliHub":
            return None
    except Exception:
        return None

    try:
        req2 = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/internal/boot",
            data=b"{}",
            method="POST",
            headers={
                "Host": f"127.0.0.1:{port}",
                "Content-Type": "application/json",
                "X-WadeHub-Local-Secret": local_secret,
            },
        )
        with opener.open(req2, timeout=1.5) as resp2:
            payload2 = json.loads(resp2.read().decode("utf-8"))
        if payload2.get("ok"):
            return str(payload2["data"]["boot"])
    except Exception:
        return None
    return None


def _read_lock(lock_path: Path) -> dict[str, Any] | None:
    if not lock_path.is_file():
        return None
    try:
        data = json.loads(lock_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _remove_lock(lock_path: Path, expected_pid: int) -> None:
    cur = _read_lock(lock_path)
    if cur and cur.get("pid") != expected_pid:
        return
    try:
        lock_path.unlink(missing_ok=True)
    except OSError:
        pass


def _port_has_listener(port: int) -> bool:
    """Return True if something is already accepting connections on loopback:port."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.2):
            return True
    except OSError:
        return False


def _pick_port(preferred_port: int) -> int:
    for offset in range(PORT_SEARCH_COUNT):
        candidate = preferred_port + offset
        if candidate > 65535:
            break
        # On Windows SO_REUSEADDR permits binding a port another listener already owns, so a
        # bind-only probe can pick a busy port; an explicit loopback connect catches that case.
        if _port_has_listener(candidate):
            continue
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("127.0.0.1", candidate))
                return candidate
            except OSError:
                continue
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def launch_hub(
    *,
    paths: HubPaths,
    port_override: int | None = None,
    no_open: bool = False,
    probe_cli_help: bool = False,
) -> int:
    """Start WadeCliHub or reuse an already-running local instance."""
    existing = _read_lock(paths.lock_path)
    if existing:
        nonce = _probe_existing_instance(existing)
        if nonce:
            url = f"http://127.0.0.1:{existing['port']}/?boot={nonce}"
            if not no_open:
                webbrowser.open(url)
            print(f"[WadeCliHub] 已复用运行中实例：{url}")
            return 0
        # Stale lock file
        try:
            paths.lock_path.unlink(missing_ok=True)
        except OSError:
            pass

    preferred = port_override or DEFAULT_PORT
    if port_override is None and paths.overlay_path.is_file():
        try:
            ov = json.loads(paths.overlay_path.read_text(encoding="utf-8"))
            cfg_port = ov.get("settings", {}).get("port")
            if isinstance(cfg_port, int) and 1024 <= cfg_port <= 65535:
                preferred = cfg_port
        except (OSError, json.JSONDecodeError):
            pass

    port = _pick_port(preferred)
    local_secret = secrets.token_urlsafe(32)
    httpd, state = create_server(
        paths=paths,
        port=port,
        local_secret=local_secret,
        probe_cli_help=probe_cli_help,
    )

    lock_payload = {
        "pid": os.getpid(),
        "port": state.port,
        "started_at": now_iso(),
        "local_secret": local_secret,
    }
    atomic_write_text(paths.lock_path, json.dumps(lock_payload, ensure_ascii=False, indent=2))

    def _sig_handler(_signum: int, _frame: Any) -> None:
        state.request_shutdown()

    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                signal.signal(sig, _sig_handler)
            except (ValueError, OSError):
                pass

    state.start_background()
    boot_nonce = state.issue_boot_nonce()
    url = f"http://127.0.0.1:{state.port}/?boot={boot_nonce}"
    print(f"[WadeCliHub] 已启动：http://127.0.0.1:{state.port}/ （发现根：{paths.discovery_root}）")
    if not no_open:
        print("[WadeCliHub] 正在打开浏览器...")
        webbrowser.open(url)
    else:
        print(f"[WadeCliHub] 引导 URL：{url}")

    try:
        httpd.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        state.cleanup()
        try:
            httpd.server_close()
        except Exception:
            pass
        _remove_lock(paths.lock_path, os.getpid())
        print("[WadeCliHub] 已优雅退出。")
    return 0
