"""CLI entrypoint for DeskDrop (`send`, `recv`, `status`, `stop`, `clip`, `interfaces`, `init`)."""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from . import __version__
from .net import detect_lan_interfaces, find_available_port, select_bind_ip
from .paths import get_paths, init_config, load_config, read_recent_session_log, resolve_recv_dir
from .qrcode import encode_qr, render_unicode
from .server import DeskDropSession, RunningDeskDrop, SessionConfig


def _no_proxy_opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _read_lock(lock_path: Path) -> dict[str, Any] | None:
    if not lock_path.is_file():
        return None
    try:
        data = json.loads(lock_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _control_request(
    lock_data: dict[str, Any],
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
    *,
    timeout: float = 2.0,
) -> dict[str, Any] | None:
    port = lock_data.get("control_port")
    secret = lock_data.get("control_secret")
    if not isinstance(port, int) or not isinstance(secret, str) or not secret:
        return None
    url = f"http://127.0.0.1:{port}{path}"
    data = json.dumps(payload or {}, ensure_ascii=False).encode("utf-8") if method == "POST" else None
    headers = {
        "Host": f"127.0.0.1:{port}",
        "X-DeskDrop-Control-Secret": secret,
    }
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with _no_proxy_opener().open(req, timeout=timeout) as resp:
            parsed = json.loads(resp.read().decode("utf-8"))
            return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


def _query_live_status(lock_path: Path) -> dict[str, Any] | None:
    lock = _read_lock(lock_path)
    if not lock:
        return None
    res = _control_request(lock, "GET", "/_local/status", timeout=2.0)
    if res and res.get("ok") and isinstance(res.get("data"), dict):
        return res["data"]
    return None


def _parse_idle_timeout_minutes(raw: str | int | None, default_min: int) -> int:
    if raw is None:
        return default_min
    text = str(raw).strip().lower()
    if not text:
        return default_min
    if text.endswith("m"):
        text = text[:-1].strip()
    elif text.endswith("min"):
        text = text[:-3].strip()
    val = int(text)
    if val < 0:
        raise ValueError("idle-timeout 不能为负数")
    return val


def _print_json(data: dict[str, Any]) -> None:
    print(json.dumps(data, ensure_ascii=False))


def _enable_win_vt() -> bool:
    if os.name != "nt":
        return True
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        mode = ctypes.c_uint32()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        if mode.value & 0x0004:
            return True
        return bool(kernel32.SetConsoleMode(handle, mode.value | 0x0004))
    except Exception:
        return False


def _print_banner(session: DeskDropSession, candidates: list[Any]) -> None:
    qr_url = session.qr_url
    qr = encode_qr(qr_url, ec_level="M")
    use_ansi = sys.stdout.isatty() and _enable_win_vt()
    qr_text = render_unicode(qr.matrix, border=2, ansi=use_ansi)

    print("")
    print(f"DeskDrop v{__version__} · 局域网扫码双向无损快传")
    print("=" * 56)
    print(qr_text)
    print("=" * 56)
    print(f"  扫码地址 : {session.base_url}  (含一次性 token，请直接扫上方二维码)")
    print(f"  手动 PIN : {session.auth.pin}  (连续输错 5 次锁定 60 秒)")
    mode_zh = {"both": "双向互传", "send-only": "仅发送下载", "recv-only": "仅接收上传"}.get(session.cfg.mode, session.cfg.mode)
    flags = []
    if session.cfg.watch:
        flags.append("--watch 热更")
    if session.cfg.once:
        flags.append("--once 完后退出")
    flag_str = f"（{' / '.join(flags)}）" if flags else ""
    print(f"  当前模式 : {mode_zh}{flag_str}")
    if session.cfg.mode != "recv-only":
        files = session.shares.list_mobile()
        print(f"  共享项   : {len(files)} 项")
        for f in files:
            tag = "[APK直装]" if f["is_apk"] else ("[目录ZIP]" if f["is_dir"] else "[文件]")
            sha_s = f" sha256={str(f['sha256'])[:12]}…" if f["sha256"] else ""
            print(f"    - {tag} {f['name']} ({f['size']} B){sha_s}")
    if session.cfg.mode != "send-only":
        print(f"  接收目录 : {session.cfg.recv_dir}")
    idle_str = "不自动超时" if session.cfg.idle_timeout_sec <= 0 else f"{session.cfg.idle_timeout_sec // 60} 分钟空闲自动退出"
    print(f"  自动退出 : {idle_str}")
    print(f"  审计日志 : {session.paths.session_log_path}")
    if len(candidates) > 1:
        print("  检测到多个物理局域网网卡（可用 --bind <ip> 切换）：")
        for idx, iface in enumerate(candidates, 1):
            mark = " <-- 当前" if iface.ip == session.bind_ip else ""
            print(f"    {idx}. {iface.ip:<15} [{iface.kind}] {iface.name}{mark}")
    print("")
    print("  排查提示（本工具不会自动修改系统防火墙）：")
    print("    若手机无法打开页面，请确认手机与电脑处于同一 Wi-Fi / 专有网络，")
    print("    并检查 Windows Defender 防火墙是否允许当前 python.exe 入站连接。")
    print("  按 Ctrl+C 优雅停止服务（停止后内存剪贴板与会话凭证立即销毁）。")
    print("")


def _build_child_args(args: argparse.Namespace, mode: str) -> list[str]:
    cmd = [sys.executable, "-P", "-X", "utf8", "-B", "-m", "deskdrop"]
    if mode == "recv-only":
        cmd.append("recv")
    else:
        cmd.append("send")
        for p in getattr(args, "paths", []):
            cmd.append(str(p))
        if getattr(args, "send_only", False):
            cmd.append("--send-only")
        if getattr(args, "watch", False):
            cmd.append("--watch")
    if getattr(args, "bind", None):
        cmd.extend(["--bind", str(args.bind)])
    if getattr(args, "port", None) is not None:
        cmd.extend(["--port", str(args.port)])
    if getattr(args, "recv_dir", None):
        cmd.extend(["--recv-dir", str(args.recv_dir)])
    if getattr(args, "pin_len", None) is not None:
        cmd.extend(["--pin-len", str(args.pin_len)])
    if getattr(args, "max_file_gb", None) is not None:
        cmd.extend(["--max-file-gb", str(args.max_file_gb)])
    if getattr(args, "idle_timeout", None) is not None:
        cmd.extend(["--idle-timeout", str(args.idle_timeout)])
    if getattr(args, "once", False):
        cmd.append("--once")
    return cmd


def _spawn_background_session(args: argparse.Namespace, mode: str, paths_obj: Any) -> int:
    existing = _query_live_status(paths_obj.session_lock_path)
    if existing and existing.get("active"):
        if args.json:
            _print_json(existing)
        else:
            print(existing.get("message") or "DeskDrop 已在运行中")
        return 0

    src_dir = str(Path(__file__).resolve().parents[1])
    env = os.environ.copy()
    prev_py = env.get("PYTHONPATH")
    env["PYTHONPATH"] = f"{src_dir};{prev_py}" if prev_py else src_dir
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"

    child_argv = _build_child_args(args, mode)
    creationflags = 0
    if os.name == "nt":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)

    proc = subprocess.Popen(
        child_argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=env,
        close_fds=True,
        creationflags=creationflags,
    )

    deadline = time.monotonic() + 6.0
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            err = f"后台启动失败（退出码 {proc.returncode}），请检查路径参数或端口"
            if args.json:
                _print_json({"ok": False, "error": err})
            else:
                print(err, file=sys.stderr)
            return 1
        status = _query_live_status(paths_obj.session_lock_path)
        if status and status.get("active") and status.get("pid") == proc.pid:
            if args.json:
                _print_json(status)
            else:
                print(status.get("message") or f"DeskDrop 已在后台启动：{status.get('url')}")
                print(f"PIN: {status.get('pin')}")
            return 0
        time.sleep(0.15)

    err = "等待 DeskDrop 后台会话就绪超时"
    if args.json:
        _print_json({"ok": False, "error": err})
    else:
        print(err, file=sys.stderr)
    return 1


def _cmd_serve(args: argparse.Namespace, *, default_mode: str) -> int:
    paths_obj = get_paths()
    config = load_config(paths_obj)

    share_paths: list[Path] = []
    if default_mode == "recv-only":
        mode = "recv-only"
    else:
        mode = "send-only" if getattr(args, "send_only", False) else "both"
        raw_paths = list(getattr(args, "paths", None) or [])
        if not raw_paths:
            msg = "请指定至少一个要发送的文件或目录路径"
            if args.json:
                _print_json({"ok": False, "error": msg})
            else:
                print(f"错误：{msg}", file=sys.stderr)
            return 2
        for raw in raw_paths:
            p = Path(os.path.expandvars(raw)).expanduser().resolve(strict=False)
            if not p.exists():
                msg = f"路径不存在：{raw}"
                if args.json:
                    _print_json({"ok": False, "error": msg})
                else:
                    print(f"错误：{msg}", file=sys.stderr)
                return 2
            share_paths.append(p)

    if getattr(args, "background", False):
        return _spawn_background_session(args, mode, paths_obj)

    try:
        bind_ip, candidates = select_bind_ip(getattr(args, "bind", None))
        pref_port = int(args.port) if getattr(args, "port", None) is not None else config.default_port
        port = find_available_port(bind_ip, pref_port)
        idle_min = _parse_idle_timeout_minutes(getattr(args, "idle_timeout", None), config.idle_timeout_min)
        pin_len = int(args.pin_len) if getattr(args, "pin_len", None) is not None else config.pin_len
        if pin_len not in (4, 6):
            raise ValueError("PIN 位数仅支持 4 或 6")
        max_file_gb = float(args.max_file_gb) if getattr(args, "max_file_gb", None) is not None else config.max_file_gb
        if max_file_gb <= 0:
            raise ValueError("max-file-gb 必须大于 0")
    except ValueError as exc:
        if args.json:
            _print_json({"ok": False, "error": str(exc)})
        else:
            print(f"参数错误：{exc}", file=sys.stderr)
        return 2

    recv_dir = resolve_recv_dir(paths_obj, config, cli_recv_dir=getattr(args, "recv_dir", None))
    max_file_bytes = int(max_file_gb * (1024**3))
    max_session_bytes = max(max_file_bytes, int(config.max_session_gb * (1024**3)))

    cfg = SessionConfig(
        bind_ip=bind_ip,
        port=port,
        mode=mode,
        recv_dir=recv_dir,
        share_paths=share_paths,
        pin_len=pin_len,
        max_file_bytes=max_file_bytes,
        max_session_bytes=max_session_bytes,
        max_clipboard_bytes=config.max_clipboard_bytes,
        idle_timeout_sec=idle_min * 60,
        once=bool(getattr(args, "once", False)),
        watch=bool(getattr(args, "watch", False)),
    )
    session = DeskDropSession(paths=paths_obj, cfg=cfg)
    runner = RunningDeskDrop(session)

    def _on_signal(_signum: int, _frame: Any) -> None:
        session.trigger_stop("signal")

    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                signal.signal(sig, _on_signal)
            except (OSError, ValueError):
                pass

    try:
        runner.start()
        if args.json:
            _print_json(session.build_local_status())
            sys.stdout.flush()
        else:
            _print_banner(session, candidates)
        runner.wait()
    finally:
        runner.shutdown()
        if not args.json:
            print("")
            print(
                f"DeskDrop 已停止（原因：{session.stop_reason or 'exit'}，"
                f"下载 {session.shares.total_downloads()} 次，接收 {len(session.receiver.list_local())} 个文件）。"
            )
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    paths_obj = get_paths()
    config = load_config(paths_obj)
    live = _query_live_status(paths_obj.session_lock_path)
    if live:
        if args.json:
            _print_json(live)
        else:
            print(live.get("message") or f"运行中: {live.get('url')}")
            print(f"PIN: {live.get('pin')} | 模式: {live.get('mode')} | 接收目录: {live.get('recv_dir')}")
        return 0

    # Clean stale lock if unreachable
    if paths_obj.session_lock_path.is_file():
        try:
            paths_obj.session_lock_path.unlink(missing_ok=True)
        except OSError:
            pass

    ifaces = detect_lan_interfaces(include_virtual=False)
    recent_log = read_recent_session_log(paths_obj.session_log_path, max_lines=30)
    payload: dict[str, Any] = {
        "active": False,
        "message": "当前没有运行中的 DeskDrop 会话",
        "interfaces": [i.to_dict() for i in ifaces],
        "recv_dir": str(resolve_recv_dir(paths_obj, config)),
        "default_port": config.default_port,
        "pin_len": config.pin_len,
        "idle_timeout_min": config.idle_timeout_min,
        "max_file_gb": config.max_file_gb,
        "log_path": str(paths_obj.session_log_path),
        "config_path": str(paths_obj.config_path),
        "recent_log": recent_log,
    }
    if args.json:
        _print_json(payload)
    else:
        print(payload["message"])
        print(f"默认接收目录: {payload['recv_dir']}")
        if ifaces:
            print("可用物理局域网网卡:")
            for i in ifaces:
                print(f"  - {i.ip} [{i.kind}] {i.name}")
    return 0


def _cmd_stop(args: argparse.Namespace) -> int:
    paths_obj = get_paths()
    lock = _read_lock(paths_obj.session_lock_path)
    if not lock:
        res = {"ok": True, "stopped": False, "message": "当前没有运行中的 DeskDrop 会话"}
        if args.json:
            _print_json(res)
        else:
            print(res["message"])
        return 0

    reply = _control_request(lock, "POST", "/_local/stop", {}, timeout=2.0)
    if reply and reply.get("ok"):
        # Wait briefly for lock cleanup
        for _ in range(15):
            if not paths_obj.session_lock_path.exists():
                break
            time.sleep(0.1)
        res = {"ok": True, "stopped": True, "message": "已发送停止信号，会话即将退出"}
    else:
        try:
            paths_obj.session_lock_path.unlink(missing_ok=True)
        except OSError:
            pass
        res = {"ok": True, "stopped": False, "message": "原会话已不可达，已清理残留锁文件"}

    if args.json:
        _print_json(res)
    else:
        print(res["message"])
    return 0


def _cmd_clip(args: argparse.Namespace) -> int:
    paths_obj = get_paths()
    lock = _read_lock(paths_obj.session_lock_path)
    if not lock:
        err = {"ok": False, "error": "当前没有运行中的 DeskDrop 会话"}
        if args.json:
            _print_json(err)
        else:
            print(err["error"], file=sys.stderr)
        return 1

    if args.clear:
        reply = _control_request(lock, "POST", "/_local/clipboard", {"clear": True})
    else:
        text = args.text_opt if args.text_opt is not None else args.text
        if text is None or text == "":
            err = {"ok": False, "error": "请提供要发送的文本，或使用 --clear 清空剪贴板"}
            if args.json:
                _print_json(err)
            else:
                print(err["error"], file=sys.stderr)
            return 2
        reply = _control_request(lock, "POST", "/_local/clipboard", {"text": text})

    if reply and reply.get("ok"):
        msg = "已清空会话剪贴板" if args.clear else "已发送文字到手机剪贴板"
        out: dict[str, Any] = {"ok": True, "message": msg}
        if args.json:
            _print_json(out)
        else:
            print(msg)
        return 0

    err_msg = (reply or {}).get("error") or "无法连接当前 DeskDrop 会话"
    if args.json:
        _print_json({"ok": False, "error": err_msg})
    else:
        print(err_msg, file=sys.stderr)
    return 1


def _cmd_interfaces(args: argparse.Namespace) -> int:
    physical = detect_lan_interfaces(include_virtual=False)
    all_ifaces = detect_lan_interfaces(include_virtual=True)
    virtual = [i for i in all_ifaces if i.is_virtual]
    payload = {
        "ok": True,
        "interfaces": [i.to_dict() for i in physical],
        "filtered_virtual": [i.to_dict() for i in virtual],
    }
    if args.json:
        _print_json(payload)
    else:
        print("推荐物理局域网网卡：")
        if not physical:
            print("  （未探测到活跃物理局域网网卡，将回退 127.0.0.1）")
        for i in physical:
            gw = " 有网关" if i.has_gateway else ""
            print(f"  - {i.ip:<15} [{i.kind}{gw}] {i.name} (score={i.score})")
        if virtual:
            print("已自动过滤的虚拟网卡：")
            for i in virtual:
                print(f"  - {i.ip:<15} [virtual] {i.name}")
    return 0


def _cmd_init(args: argparse.Namespace) -> int:
    paths_obj = get_paths()
    cfg_path, created = init_config(paths_obj, force=bool(args.force))
    msg = f"已写入配置：{cfg_path}" if created else f"配置已存在（跳过覆盖，可用 --force 覆盖）：{cfg_path}"
    if args.json:
        _print_json(
            {
                "ok": True,
                "config_path": str(cfg_path),
                "logs_dir": str(paths_obj.logs_dir),
                "created": created,
                "message": msg,
            }
        )
    else:
        print(msg)
        print(f"日志目录：{paths_obj.logs_dir}")
    return 0


def _add_server_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--bind", default=None, help="指定监听局域网 IPv4 地址")
    p.add_argument("--port", type=int, default=None, help="指定监听端口（默认 8790 起顺延）")
    p.add_argument("--recv-dir", default=None, help="自定义接收目录（默认按日期落到 Downloads\\DeskDrop\\YYYY-MM-DD）")
    p.add_argument("--pin-len", type=int, choices=(4, 6), default=None, help="随机 PIN 位数（4 或 6）")
    p.add_argument("--max-file-gb", type=float, default=None, help="单文件上传上限（GB，默认 4）")
    p.add_argument("--idle-timeout", default=None, help="空闲自动停服分钟数（如 30 或 30m；0 表示不超时）")
    p.add_argument("--once", action="store_true", help="完成一次传输后自动退出")
    p.add_argument("--background", action="store_true", help="后台静默启动（供 WadeCliHub 调用）")
    p.add_argument("--json", action="store_true", help="输出结构化 JSON")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="deskdrop",
        description="DeskDrop：零第三方依赖的局域网扫码双向无损快传 CLI",
    )
    parser.add_argument("--version", action="version", version=f"deskdrop {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_send = sub.add_parser("send", help="分享文件/目录（或 APK 热更）并开启扫码互传")
    _add_server_options(p_send)
    p_send.add_argument("--send-only", action="store_true", help="仅允许手机下载，禁止上传")
    p_send.add_argument("--watch", action="store_true", help="监听共享文件变化（APK 重建后刷新即拉新版）")
    p_send.add_argument("paths", nargs="+", help="要分享的文件或目录路径")

    p_recv = sub.add_parser("recv", help="仅接收模式：不暴露任何本机文件")
    _add_server_options(p_recv)
    p_recv.add_argument("--recv-only", action="store_true", default=True, help="仅接收（recv 默认启用）")

    p_status = sub.add_parser("status", help="查看当前会话状态、二维码数据与近期审计日志")
    p_status.add_argument("--json", action="store_true", help="输出结构化 JSON")

    p_stop = sub.add_parser("stop", help="停止当前后台 DeskDrop 会话")
    p_stop.add_argument("--json", action="store_true", help="输出结构化 JSON")

    p_clip = sub.add_parser("clip", help="向当前会话发送文字到手机剪贴板，或清空剪贴板")
    p_clip.add_argument("--text", dest="text_opt", default=None, help="要发送的文本（推荐用于控制台脱敏调用）")
    p_clip.add_argument("--clear", action="store_true", help="清空会话内存剪贴板")
    p_clip.add_argument("--json", action="store_true", help="输出结构化 JSON")
    p_clip.add_argument("text", nargs="?", default=None, help="要发送的文本")

    p_if = sub.add_parser("interfaces", help="探测物理局域网网卡并展示已过滤的虚拟网卡")
    p_if.add_argument("--json", action="store_true", help="输出结构化 JSON")

    p_init = sub.add_parser("init", help="初始化配置与日志目录")
    p_init.add_argument("--force", action="store_true", help="覆盖已有 config.toml")
    p_init.add_argument("--json", action="store_true", help="输出结构化 JSON")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "send":
        return _cmd_serve(args, default_mode="both")
    if args.command == "recv":
        return _cmd_serve(args, default_mode="recv-only")
    if args.command == "status":
        return _cmd_status(args)
    if args.command == "stop":
        return _cmd_stop(args)
    if args.command == "clip":
        return _cmd_clip(args)
    if args.command == "interfaces":
        return _cmd_interfaces(args)
    if args.command == "init":
        return _cmd_init(args)
    parser.error(f"未知命令：{args.command}")
    return 2
