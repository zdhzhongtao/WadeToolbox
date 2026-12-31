"""Physical LAN IPv4 detection, virtual adapter filtering, and port selection."""

from __future__ import annotations

import ipaddress
import os
import re
import socket
import subprocess
from dataclasses import asdict, dataclass

_VIRTUAL_KEYWORDS = (
    "wsl",
    "vethernet",
    "hyper-v",
    "docker",
    "virtualbox",
    "vbox",
    "vmware",
    "vmnet",
    "tailscale",
    "zerotier",
    "wireguard",
    "wintun",
    "tap-",
    "tun",
    "vpn",
    "clash",
    "mihomo",
    "sing-box",
    "loopback",
    "isatap",
    "teredo",
    "bluetooth",
    "npcap",
)

_WIFI_KEYWORDS = ("wireless", "wi-fi", "wifi", "wlan", "无线局域网")
_ETH_KEYWORDS = ("ethernet", "以太网")

_ADAPTER_HEADER_RE = re.compile(
    r"^(?:(?:Wireless LAN adapter|Ethernet adapter|PPP adapter|Unknown adapter|Tunnel adapter|"
    r"无线局域网适配器|以太网适配器|未知适配器|隧道适配器|PPP 适配器)\s+(.+)|([^\s].+)):$"
)
_IPV4_LINE_RE = re.compile(
    r"(?:IPv4\s+(?:Address|地址)|IP\s+Address)[^:：]*[:：]\s*(\d{1,3}(?:\.\d{1,3}){3})",
    re.IGNORECASE,
)
_GW_LINE_RE = re.compile(
    r"(?:Default Gateway|默认网关)[^:：]*[:：]\s*(.*)",
    re.IGNORECASE,
)
_DISCONNECTED_RE = re.compile(
    r"(?:Media disconnected|媒体已断开连接)",
    re.IGNORECASE,
)
_CGNAT_NET = ipaddress.IPv4Network("100.64.0.0/10")


@dataclass(frozen=True)
class NetInterface:
    ip: str
    name: str
    kind: str  # "wifi" | "ethernet" | "virtual" | "other"
    score: int
    is_virtual: bool
    has_gateway: bool

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def is_valid_lan_ip(ip: str) -> bool:
    """Return True if ip is a usable IPv4 address (not loopback, APIPA, CGNAT, multicast, reserved)."""
    try:
        addr = ipaddress.IPv4Address(ip.strip())
    except (ValueError, AttributeError):
        return False
    if (
        addr.is_loopback
        or addr.is_link_local
        or addr.is_unspecified
        or addr.is_multicast
        or addr.is_reserved
    ):
        return False
    if addr in _CGNAT_NET:
        return False
    return True


def _is_virtual_name(name: str) -> bool:
    lower = name.lower()
    return any(kw in lower for kw in _VIRTUAL_KEYWORDS)


def _classify_kind(header_line: str, name: str, is_virtual: bool) -> str:
    if is_virtual:
        return "virtual"
    combined = f"{header_line} {name}".lower()
    if any(kw in combined for kw in _WIFI_KEYWORDS):
        return "wifi"
    if any(kw in combined for kw in _ETH_KEYWORDS):
        return "ethernet"
    return "other"


def _score_interface(
    ip: str,
    kind: str,
    has_gateway: bool,
    is_virtual: bool,
    default_route_ip: str | None = None,
) -> int:
    score = 0
    if is_virtual:
        score -= 200
    if has_gateway:
        score += 100
    if kind == "wifi":
        score += 40
    elif kind == "ethernet":
        score += 30
    if ip.startswith("192.168."):
        score += 20
    elif ip.startswith("10."):
        score += 10
    elif ip.startswith("172."):
        try:
            second = int(ip.split(".")[1])
            if 16 <= second <= 31:
                score += 5
        except (IndexError, ValueError):
            pass
    if default_route_ip and ip == default_route_ip:
        score += 25
    return score


def _probe_default_route_ip() -> str | None:
    """Ask OS routing table which local IPv4 would be used for outbound traffic (no packet sent)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("192.0.2.1", 80))
        ip = sock.getsockname()[0]
        return ip if is_valid_lan_ip(ip) else None
    except OSError:
        return None
    finally:
        sock.close()


def parse_ipconfig_output(text: str, *, default_route_ip: str | None = None) -> list[NetInterface]:
    """Parse Chinese or English Windows `ipconfig` output into scored NetInterface entries."""
    results: list[NetInterface] = []
    cur_header = ""
    cur_name = ""
    cur_ips: list[str] = []
    cur_has_gw = False
    cur_disconnected = False

    def _flush() -> None:
        nonlocal cur_header, cur_name, cur_ips, cur_has_gw, cur_disconnected
        if cur_name and not cur_disconnected:
            is_virt = _is_virtual_name(cur_name) or _is_virtual_name(cur_header)
            kind = _classify_kind(cur_header, cur_name, is_virt)
            for ip in cur_ips:
                if not is_valid_lan_ip(ip):
                    continue
                score = _score_interface(
                    ip,
                    kind,
                    cur_has_gw,
                    is_virt,
                    default_route_ip=default_route_ip,
                )
                results.append(
                    NetInterface(
                        ip=ip,
                        name=cur_name,
                        kind=kind,
                        score=score,
                        is_virtual=is_virt,
                        has_gateway=cur_has_gw,
                    )
                )
        cur_header = ""
        cur_name = ""
        cur_ips = []
        cur_has_gw = False
        cur_disconnected = False

    for raw_line in text.splitlines():
        if not raw_line.strip():
            continue
        if not raw_line[0].isspace():
            stripped = raw_line.strip()
            m_hdr = _ADAPTER_HEADER_RE.match(stripped)
            if m_hdr:
                _flush()
                cur_header = stripped
                cur_name = (m_hdr.group(1) or m_hdr.group(2) or "").strip()
            continue

        if not cur_name:
            continue
        if _DISCONNECTED_RE.search(raw_line):
            cur_disconnected = True
            continue
        m_ip = _IPV4_LINE_RE.search(raw_line)
        if m_ip:
            ip_val = m_ip.group(1).strip()
            if ip_val not in cur_ips:
                cur_ips.append(ip_val)
            continue
        m_gw = _GW_LINE_RE.search(raw_line)
        if m_gw:
            gw_val = m_gw.group(1).strip()
            if gw_val and gw_val != "0.0.0.0":
                cur_has_gw = True

    _flush()
    results.sort(key=lambda item: (-item.score, item.ip))
    return results


def _decode_command_bytes(data: bytes) -> str:
    for enc in ("utf-8", "mbcs", "gbk", "cp936"):
        try:
            return data.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return data.decode("utf-8", errors="replace")


def _run_ipconfig() -> str:
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        proc = subprocess.run(
            ["ipconfig"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
            creationflags=creationflags,
        )
        return _decode_command_bytes(proc.stdout or b"")
    except (OSError, subprocess.SubprocessError):
        return ""


def _gather_socket_fallback(default_route_ip: str | None) -> list[NetInterface]:
    found: dict[str, NetInterface] = {}
    if default_route_ip and is_valid_lan_ip(default_route_ip):
        found[default_route_ip] = NetInterface(
            ip=default_route_ip,
            name="Default Route",
            kind="other",
            score=_score_interface(default_route_ip, "other", True, False, default_route_ip),
            is_virtual=False,
            has_gateway=True,
        )
    try:
        infos = socket.getaddrinfo(socket.gethostname(), None, family=socket.AF_INET)
    except OSError:
        infos = []
    for info in infos:
        ip = str(info[4][0])
        if not is_valid_lan_ip(ip) or ip in found:
            continue
        found[ip] = NetInterface(
            ip=ip,
            name="Local Interface",
            kind="other",
            score=_score_interface(ip, "other", False, False, default_route_ip),
            is_virtual=False,
            has_gateway=False,
        )
    return list(found.values())


def detect_lan_interfaces(*, include_virtual: bool = False) -> list[NetInterface]:
    """Detect candidate LAN IPv4 interfaces, filtering virtual/APIPA/loopback by default."""
    default_route_ip = _probe_default_route_ip()
    parsed: list[NetInterface] = []
    if os.name == "nt":
        out = _run_ipconfig()
        if out:
            parsed = parse_ipconfig_output(out, default_route_ip=default_route_ip)

    by_ip: dict[str, NetInterface] = {}
    for iface in parsed:
        prev = by_ip.get(iface.ip)
        if prev is None or iface.score > prev.score:
            by_ip[iface.ip] = iface

    for fb in _gather_socket_fallback(default_route_ip):
        if fb.ip not in by_ip:
            by_ip[fb.ip] = fb

    items = list(by_ip.values())
    if not include_virtual:
        items = [i for i in items if not i.is_virtual]
    items.sort(key=lambda item: (-item.score, item.ip))
    return items


def select_bind_ip(explicit_bind: str | None = None) -> tuple[str, list[NetInterface]]:
    """Choose bind IP (explicit or best physical LAN interface) and return all physical candidates."""
    candidates = detect_lan_interfaces(include_virtual=False)
    if explicit_bind and explicit_bind.strip():
        chosen = explicit_bind.strip()
        try:
            ipaddress.IPv4Address(chosen)
        except ValueError as exc:
            raise ValueError(f"无效的监听 IPv4 地址：{chosen}") from exc
        return chosen, candidates
    if candidates:
        return candidates[0].ip, candidates
    return "127.0.0.1", candidates


def _port_has_listener(ip: str, port: int) -> bool:
    probe_host = "127.0.0.1" if ip in ("0.0.0.0", "") else ip
    try:
        with socket.create_connection((probe_host, port), timeout=0.15):
            return True
    except OSError:
        return False


def find_available_port(bind_ip: str, preferred_port: int = 8790, max_tries: int = 50) -> int:
    """Find a free TCP port starting from preferred_port without SO_REUSEADDR false positives."""
    if preferred_port == 0:
        return 0
    if not (1 <= preferred_port <= 65535):
        raise ValueError(f"无效端口号：{preferred_port}（应在 1..65535 或 0）")

    exclusive_opt = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
    for offset in range(max_tries):
        candidate = preferred_port + offset
        if candidate > 65535:
            break
        if _port_has_listener(bind_ip, candidate):
            continue
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            if os.name == "nt" and exclusive_opt is not None:
                try:
                    sock.setsockopt(socket.SOL_SOCKET, exclusive_opt, 1)
                except OSError:
                    pass
            try:
                sock.bind((bind_ip, candidate))
                return candidate
            except OSError:
                continue

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((bind_ip, 0))
        return int(sock.getsockname()[1])
