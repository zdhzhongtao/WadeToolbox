"""Windows Task Scheduler helpers for WorkIndex (`wi schedule ...`).

Registers daily incremental index runs (default 12:00 and 19:00) via
`schtasks.exe`; uninstall/status reuse the same task naming scheme.
No third-party dependencies and no writes to indexed directories.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import locale
import os
from pathlib import Path
import re
import subprocess

DEFAULT_TIMES: tuple[str, ...] = ("12:00", "19:00")
TASK_PREFIX = "WorkIndex-Incremental"
_TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})$")


@dataclass(slots=True)
class ScheduleActionResult:
    action: str  # install | uninstall | status
    task_name: str
    time: str
    status: str  # created | deleted | absent | registered | missing | dry_run
    ok: bool
    command: list[str]
    output: str = ""

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def parse_times(raw: str | tuple[str, ...] | list[str] | None = None) -> list[str]:
    """Parse and validate comma-separated HH:MM times; returns unique sorted list."""
    if raw is None:
        return list(DEFAULT_TIMES)
    if isinstance(raw, str):
        items = [part.strip() for part in raw.split(",")]
    else:
        items = [str(part).strip() for part in raw]
    times: list[str] = []
    seen: set[str] = set()
    for item in items:
        if not item:
            continue
        m = _TIME_RE.match(item)
        if not m:
            raise ValueError(f"无效的时间格式 '{item}'，应为 HH:MM（例如 12:00,19:00）。")
        hour, minute = int(m.group(1)), int(m.group(2))
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            raise ValueError(f"无效的时间 '{item}'，小时须为 0-23、分钟须为 0-59。")
        normalized = f"{hour:02d}:{minute:02d}"
        if normalized not in seen:
            seen.add(normalized)
            times.append(normalized)
    if not times:
        raise ValueError("至少需要指定一个时间（例如 --times 12:00,19:00）。")
    return sorted(times)


def task_name_for_time(time_str: str) -> str:
    return f"{TASK_PREFIX}-{time_str.replace(':', '')}"


def default_wi_cmd_path() -> Path:
    # src/workindex/schedule.py -> cli/tools/WorkIndex/wi.cmd
    return Path(__file__).resolve().parents[2] / "wi.cmd"


def resolve_wi_cmd(wi_cmd: str | os.PathLike[str] | None = None) -> Path:
    path = Path(wi_cmd) if wi_cmd else default_wi_cmd_path()
    resolved = path.resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"未找到 wi.cmd：{resolved}（请传入有效的 --wi-cmd 路径）。")
    return resolved


def build_index_action(wi_cmd_path: os.PathLike[str]) -> str:
    """Build the schtasks /TR action that runs `wi.cmd index` via cmd.exe."""
    return f'cmd.exe /d /c ""{Path(wi_cmd_path).resolve()}" index"'


def build_create_command(task_name: str, time_str: str, action: str) -> list[str]:
    return [
        "schtasks.exe",
        "/Create",
        "/TN",
        task_name,
        "/TR",
        action,
        "/SC",
        "DAILY",
        "/ST",
        time_str,
        "/F",
    ]


def _decode_console(data: bytes | str | None) -> str:
    if data is None:
        return ""
    if isinstance(data, str):
        return data.strip()
    if not data:
        return ""
    encodings: list[str] = ["utf-8", "gbk"]
    if os.name == "nt":
        encodings.append("mbcs")
    preferred = locale.getpreferredencoding(False)
    if preferred:
        encodings.append(preferred)
    seen: set[str] = set()
    for enc in encodings:
        if enc in seen:
            continue
        seen.add(enc)
        try:
            return data.decode(enc).strip()
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace").strip()


def _run_schtasks(args: list[str], runner) -> tuple[int, str, str]:
    proc = runner(args, capture_output=True, check=False)
    return (
        int(getattr(proc, "returncode", 1)),
        _decode_console(getattr(proc, "stdout", None)),
        _decode_console(getattr(proc, "stderr", None)),
    )


def is_windows() -> bool:
    return os.name == "nt"


def _require_windows() -> None:
    if not is_windows():
        raise OSError("计划任务仅支持 Windows（schtasks.exe）；非 Windows 平台请使用 --dry-run 查看命令。")


def install_schedule(
    *,
    wi_cmd: str | os.PathLike[str] | None = None,
    times: str | tuple[str, ...] | list[str] | None = None,
    dry_run: bool = False,
    runner=subprocess.run,
) -> list[ScheduleActionResult]:
    """Register daily incremental index tasks (one schtasks task per time)."""
    normalized_times = parse_times(times)
    wi_cmd_path = resolve_wi_cmd(wi_cmd)
    action = build_index_action(wi_cmd_path)
    results: list[ScheduleActionResult] = []

    if not dry_run:
        _require_windows()

    for time_str in normalized_times:
        name = task_name_for_time(time_str)
        cmd = build_create_command(name, time_str, action)
        if dry_run:
            results.append(
                ScheduleActionResult(
                    action="install",
                    task_name=name,
                    time=time_str,
                    status="dry_run",
                    ok=True,
                    command=cmd,
                    output=" ".join(f'"{part}"' if " " in part else part for part in cmd),
                )
            )
            continue
        rc, out, err = _run_schtasks(cmd, runner)
        message = out or err
        if rc != 0:
            raise OSError(
                f"注册计划任务失败（{name}，{time_str}）：{message or f'schtasks 退出码 {rc}'}"
            )
        results.append(
            ScheduleActionResult(
                action="install",
                task_name=name,
                time=time_str,
                status="created",
                ok=True,
                command=cmd,
                output=message,
            )
        )
    return results


def _discover_installed_times(runner=subprocess.run) -> list[str]:
    """通过 schtasks /Query 列出所有 WorkIndex-Incremental-HHMM 任务并还原时间列表。"""
    try:
        rc, out, _ = _run_schtasks(["schtasks.exe", "/Query", "/FO", "CSV", "/NH"], runner)
    except Exception:
        return []
    if rc != 0 or not out:
        return []
    times: set[str] = set()
    for name in re.findall(rf"{re.escape(TASK_PREFIX)}-(\d{{2}})(\d{{2}})", out, flags=re.IGNORECASE):
        hh, mm = name
        if 0 <= int(hh) <= 23 and 0 <= int(mm) <= 59:
            times.add(f"{hh}:{mm}")
    return sorted(times)


def uninstall_schedule(
    *,
    times: str | tuple[str, ...] | list[str] | None = None,
    dry_run: bool = False,
    runner=subprocess.run,
) -> list[ScheduleActionResult]:
    """Delete previously registered tasks; absent tasks are reported, not treated as errors.

    未显式传入 `--times` 时会枚举任务计划中所有 `WorkIndex-Incremental-*` 任务一并删除，
    因此用自定义时间安装的任务也能被卸载。
    """
    if times is None:
        normalized_times = _discover_installed_times(runner=runner) or list(DEFAULT_TIMES)
    else:
        normalized_times = parse_times(times)
    results: list[ScheduleActionResult] = []

    if not dry_run:
        _require_windows()

    for time_str in normalized_times:
        name = task_name_for_time(time_str)
        query_cmd = ["schtasks.exe", "/Query", "/TN", name]
        delete_cmd = ["schtasks.exe", "/Delete", "/TN", name, "/F"]
        if dry_run:
            results.append(
                ScheduleActionResult(
                    action="uninstall",
                    task_name=name,
                    time=time_str,
                    status="dry_run",
                    ok=True,
                    command=delete_cmd,
                    output=" ".join(delete_cmd),
                )
            )
            continue
        q_rc, _, _ = _run_schtasks(query_cmd, runner)
        if q_rc != 0:
            results.append(
                ScheduleActionResult(
                    action="uninstall",
                    task_name=name,
                    time=time_str,
                    status="absent",
                    ok=True,
                    command=delete_cmd,
                    output="任务不存在（无需删除）",
                )
            )
            continue
        d_rc, out, err = _run_schtasks(delete_cmd, runner)
        if d_rc != 0:
            raise OSError(
                f"删除计划任务失败（{name}）：{out or err or f'schtasks 退出码 {d_rc}'}"
            )
        results.append(
            ScheduleActionResult(
                action="uninstall",
                task_name=name,
                time=time_str,
                status="deleted",
                ok=True,
                command=delete_cmd,
                output=out or err,
            )
        )
    return results


def schedule_status(
    *,
    times: str | tuple[str, ...] | list[str] | None = None,
    runner=subprocess.run,
) -> list[ScheduleActionResult]:
    """Check whether each expected daily task is currently registered."""
    _require_windows()
    normalized_times = parse_times(times)
    results: list[ScheduleActionResult] = []
    for time_str in normalized_times:
        name = task_name_for_time(time_str)
        cmd = ["schtasks.exe", "/Query", "/TN", name, "/FO", "LIST"]
        rc, out, err = _run_schtasks(cmd, runner)
        results.append(
            ScheduleActionResult(
                action="status",
                task_name=name,
                time=time_str,
                status="registered" if rc == 0 else "missing",
                ok=rc == 0,
                command=cmd,
                output=out if rc == 0 else (err or out or "未注册"),
            )
        )
    return results


def format_schedule_results(action: str, results: list[ScheduleActionResult]) -> str:
    title_map = {
        "install": "WorkIndex 每日增量索引计划任务",
        "uninstall": "WorkIndex 计划任务卸载",
        "status": "WorkIndex 计划任务状态",
    }
    status_map = {
        "created": "已注册/更新",
        "deleted": "已删除",
        "absent": "原本不存在",
        "registered": "已注册",
        "missing": "未注册",
        "dry_run": "预览（未执行）",
    }
    lines = [title_map.get(action, "WorkIndex 计划任务")]
    for item in results:
        label = status_map.get(item.status, item.status)
        lines.append(f"  {item.task_name}  ({item.time})  [{label}]")
        if action == "install":
            if item.status == "dry_run":
                lines.append(f"    命令: {item.output}")
            elif item.output:
                lines.append(f"    输出: {item.output}")
        if action == "status" and item.ok:
            for raw_line in item.output.splitlines():
                stripped = raw_line.strip()
                if stripped:
                    lines.append(f"    {stripped}")
    if action == "install" and any(item.status in ("created", "dry_run") for item in results):
        lines.append("说明: 计划任务每天按上述时间运行 `wi index` 增量索引；日志见 %LOCALAPPDATA%\\WorkIndex\\logs\\index.log。")
    return "\n".join(lines)
