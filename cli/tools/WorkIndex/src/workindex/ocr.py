"""SnapView CLI OCR integration for WorkIndex (zero third-party dependencies).

Provides:
- SnapView.exe discovery (env -> config -> installed -> stage -> dev build)
- Anti-popup version/capability probe (PE file version check + short timeout kill)
- Single-process serial batch OCR via stdin `--paths-file - --jsonl`
- Read/clear/export helpers for `ocr_cache` and `ocr_lines` in WorkIndex index.db
"""

from __future__ import annotations

import ctypes
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import sqlite3
import subprocess
import sys
import threading
import time
from typing import Any

DEFAULT_OCR_EXTENSIONS: tuple[str, ...] = (
    ".png",
    ".jpg",
    ".jpeg",
    ".jfif",
    ".bmp",
    ".gif",
    ".tif",
    ".tiff",
    ".webp",
    ".heic",
    ".heif",
    ".avif",
)
OCR_IMAGE_EXTS: frozenset[str] = frozenset(DEFAULT_OCR_EXTENSIONS)

DEFAULT_OCR_MAX_FILE_BYTES = 20 * 1024 * 1024  # 20 MB
DEFAULT_OCR_BATCH_SIZE = 100
DEFAULT_OCR_MAX_EDGE = 2600
DEFAULT_OCR_PER_IMAGE_TIMEOUT = 60
DEFAULT_OCR_PROBE_TIMEOUT = 10

MIN_SNAPVIEW_VERSION: tuple[int, int, int] = (0, 0, 10)

STAGE_SNAPVIEW_EXE = Path(
    r"C:\1A.Work\Tool.Code\ZhongToolBox\SnapView\build\stage\app\SnapView.exe"
)
DEV_SNAPVIEW_BIN_DIR = Path(
    r"C:\1A.Work\Tool.Code\ZhongToolBox\SnapView\src\SnapView.App\bin"
)

MISSING_LANGUAGE_GUIDE = (
    "系统未安装任何 Windows OCR 语言包。请打开「Windows 设置 → 时间和语言 → 语言和区域」，"
    "为中文或英文安装「光学字符识别」可选功能后重试。"
)

WORKER_MISSING_GUIDE = (
    "未找到扩展组件 SnapView.Worker.exe，请重新安装最新版 SnapView（>= 0.0.10）。"
)

UPGRADE_GUIDE = (
    "请升级 SnapView 到 0.0.10 及以上版本（旧版 <= 0.0.9 不支持无窗口 ocr CLI，"
    "收到 `ocr --list-languages` 会弹出空窗口并常驻）。"
)

_SEMVER_RE = re.compile(r"^\s*(\d+)\.(\d+)\.(\d+)")
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
_MAX_STDERR_BYTES = 64 * 1024


class SnapViewError(Exception):
    """Raised when SnapView cannot be discovered, probed, or is incompatible."""

    def __init__(self, error_code: str, message: str) -> None:
        self.error_code = error_code
        self.message = message
        super().__init__(message)


@dataclass(slots=True)
class EngineInfo:
    exe_path: str
    version: str
    languages: list[dict[str, str]]
    engine_key: str


@dataclass(slots=True)
class OcrLine:
    text: str
    x: int = 0
    y: int = 0
    w: int = 0
    h: int = 0


@dataclass(slots=True)
class OcrItemSuccess:
    path: str
    width: int
    height: int
    lang: str
    engine_version: str
    lines: list[OcrLine]
    text: str


@dataclass(slots=True)
class OcrItemFailure:
    path: str
    error_code: str
    message: str


@dataclass(slots=True)
class BatchOcrResult:
    successes: list[OcrItemSuccess] = field(default_factory=list)
    failures: list[OcrItemFailure] = field(default_factory=list)
    cancelled: bool = False
    elapsed_ms: float = 0.0


def _installed_snapview_exe() -> Path | None:
    local_appdata = os.environ.get("LOCALAPPDATA", "").strip()
    if not local_appdata:
        return None
    return Path(local_appdata) / "Programs" / "SnapView" / "SnapView.exe"


def _find_dev_snapview_exe(bin_dir: Path = DEV_SNAPVIEW_BIN_DIR) -> Path | None:
    try:
        if not bin_dir.is_dir():
            return None
    except OSError:
        return None

    candidates: list[tuple[int, int, Path]] = []
    try:
        for exe in bin_dir.rglob("SnapView.exe"):
            try:
                if not exe.is_file():
                    continue
                st = exe.stat()
            except OSError:
                continue
            parts_lower = [p.lower() for p in exe.parts]
            if "publish" in parts_lower:
                rank = 3
            elif "release" in parts_lower:
                rank = 2
            elif "debug" in parts_lower:
                rank = 1
            else:
                rank = 0
            candidates.append((rank, int(st.st_mtime_ns), exe))
    except OSError:
        return None

    if not candidates:
        return None
    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return candidates[0][2]


def discover_snapview_exe(configured_path: str = "") -> tuple[Path | None, str]:
    """Discover SnapView.exe using strict priority order:
    1. `SNAPVIEW_EXE` env var (verbatim)
    2. `config.toml` `[ocr].snapview_path` (verbatim)
    3. `%LOCALAPPDATA%\\Programs\\SnapView\\SnapView.exe`
    4. `C:\\1A.Work\\Tool.Code\\ZhongToolBox\\SnapView\\build\\stage\\app\\SnapView.exe`
    5. Dev build dirs under `SnapView\\src\\SnapView.App\\bin`.
    """
    env_override = os.environ.get("SNAPVIEW_EXE", "").strip()
    if env_override:
        return Path(env_override), "env:SNAPVIEW_EXE"

    cfg_override = (configured_path or "").strip()
    if cfg_override:
        return Path(cfg_override), "config:ocr.snapview_path"

    installed = _installed_snapview_exe()
    if installed is not None:
        try:
            if installed.is_file():
                return installed, "installed"
        except OSError:
            pass

    try:
        if STAGE_SNAPVIEW_EXE.is_file():
            return STAGE_SNAPVIEW_EXE, "stage"
    except OSError:
        pass

    dev_exe = _find_dev_snapview_exe()
    if dev_exe is not None:
        return dev_exe, "dev_build"

    return None, "not_found"


def parse_semver_tuple(raw: str | None) -> tuple[int, int, int] | None:
    if not raw:
        return None
    match = _SEMVER_RE.match(str(raw))
    if not match:
        return None
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def read_pe_file_version(exe_path: Path) -> tuple[int, int, int, int] | None:
    """Read Windows PE VS_FIXEDFILEINFO file version without spawning the executable."""
    if os.name != "nt" or exe_path.suffix.lower() != ".exe":
        return None
    try:
        version_dll = ctypes.windll.version
        path_str = str(exe_path)
        handle = ctypes.c_uint32(0)
        size = version_dll.GetFileVersionInfoSizeW(path_str, ctypes.byref(handle))
        if not size:
            return None

        buf = ctypes.create_string_buffer(size)
        if not version_dll.GetFileVersionInfoW(path_str, 0, size, buf):
            return None

        ptr = ctypes.c_void_p()
        length = ctypes.c_uint(0)
        if not version_dll.VerQueryValueW(buf, "\\", ctypes.byref(ptr), ctypes.byref(length)):
            return None
        if not ptr.value or length.value < 52:
            return None

        dwords = (ctypes.c_uint32 * 4).from_address(ptr.value)
        if dwords[0] != 0xFEEF04BD:
            return None
        ms = int(dwords[2])
        ls = int(dwords[3])
        return ((ms >> 16) & 0xFFFF, ms & 0xFFFF, (ls >> 16) & 0xFFFF, ls & 0xFFFF)
    except Exception:
        return None


def _build_exec_prefix(exe_path: Path) -> list[str]:
    suffix = exe_path.suffix.lower()
    if suffix == ".py":
        return [sys.executable, "-X", "utf8", str(exe_path)]
    if suffix in (".cmd", ".bat"):
        comspec = os.environ.get("COMSPEC", "cmd.exe")
        return [comspec, "/c", str(exe_path)]
    return [str(exe_path)]


def _kill_process_tree(proc: subprocess.Popen[bytes]) -> None:
    if proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3,
                check=False,
                creationflags=_CREATE_NO_WINDOW,
            )
        except Exception:
            pass
    try:
        if proc.poll() is None:
            proc.kill()
    except OSError:
        pass
    try:
        proc.wait(timeout=3)
    except Exception:
        pass


def _close_pipes(proc: subprocess.Popen[bytes]) -> None:
    for pipe in (proc.stdin, proc.stdout, proc.stderr):
        if pipe is not None:
            try:
                pipe.close()
            except Exception:
                pass


def _extract_last_json_object(text: str) -> dict[str, Any] | None:
    stripped = text.strip()
    if not stripped:
        return None
    try:
        parsed = json.loads(stripped)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    for line in reversed(stripped.splitlines()):
        candidate = line.strip()
        if not candidate or not candidate.startswith("{"):
            continue
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            continue
    return None


def compute_engine_key(version: str, languages: list[dict[str, str]]) -> str:
    tags = sorted({str(item.get("tag", "")).strip().lower() for item in languages if item.get("tag")})
    digest = hashlib.sha256(",".join(tags).encode("utf-8")).hexdigest()[:12]
    clean_ver = (version or "0.0.0").strip()
    return f"snapview:{clean_ver}:{digest}"


def probe_engine(
    exe_path: Path,
    *,
    probe_timeout: int = DEFAULT_OCR_PROBE_TIMEOUT,
    skip_version_check: bool = False,
) -> EngineInfo:
    """Validate SnapView version (>= 0.0.10) and available OCR languages safely."""
    if not exe_path.is_file():
        raise SnapViewError(
            "not_found",
            f"未找到 SnapView 可执行文件：{exe_path}。{UPGRADE_GUIDE}",
        )

    if not skip_version_check and exe_path.suffix.lower() == ".exe":
        pe_ver = read_pe_file_version(exe_path)
        if pe_ver is not None and pe_ver[:3] < MIN_SNAPVIEW_VERSION:
            raise SnapViewError(
                "version_too_old",
                f"检测到旧版 SnapView ({pe_ver[0]}.{pe_ver[1]}.{pe_ver[2]})，{UPGRADE_GUIDE}",
            )

    cmd = _build_exec_prefix(exe_path) + ["ocr", "--list-languages", "--json"]
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=_CREATE_NO_WINDOW,
        )
    except OSError as exc:
        raise SnapViewError(
            "engine_failed",
            f"无法启动 SnapView ({exe_path})：{exc}",
        ) from exc

    timeout_sec = max(1, int(probe_timeout))
    try:
        stdout_bytes, stderr_bytes = proc.communicate(timeout=timeout_sec)
    except subprocess.TimeoutExpired as exc:
        _kill_process_tree(proc)
        try:
            proc.communicate(timeout=1)
        except Exception:
            pass
        _close_pipes(proc)
        raise SnapViewError(
            "probe_timeout",
            f"探测 SnapView OCR 能力超时（>{timeout_sec}s），已强制回收进程。{UPGRADE_GUIDE}",
        ) from exc

    stdout_text = stdout_bytes.decode("utf-8", errors="replace")
    stderr_text = stderr_bytes.decode("utf-8", errors="replace").strip()

    payload = _extract_last_json_object(stdout_text)
    if payload is None:
        detail = stderr_text or stdout_text.strip()[:240] or f"退出码 {proc.returncode}"
        raise SnapViewError(
            "probe_invalid_output",
            f"SnapView --list-languages 未返回合法 JSON（{detail}）。{UPGRADE_GUIDE}",
        )

    engine_version = str(payload.get("engineVersion") or "").strip()
    if not skip_version_check and engine_version:
        sem = parse_semver_tuple(engine_version)
        if sem is not None and sem < MIN_SNAPVIEW_VERSION:
            raise SnapViewError(
                "version_too_old",
                f"检测到旧版 SnapView ({engine_version})，{UPGRADE_GUIDE}",
            )

    if not payload.get("ok"):
        err_code = str(payload.get("error_code") or "engine_failed")
        err_msg = str(payload.get("message") or stderr_text or "SnapView 引擎自检失败").strip()
        if err_code == "no_language_pack":
            raise SnapViewError("no_language_pack", MISSING_LANGUAGE_GUIDE)
        if err_code == "worker_missing":
            raise SnapViewError("worker_missing", WORKER_MISSING_GUIDE)
        raise SnapViewError(err_code, f"SnapView 引擎自检失败（{err_code}）：{err_msg}")

    raw_langs = payload.get("languages")
    languages: list[dict[str, str]] = []
    if isinstance(raw_langs, list):
        for item in raw_langs:
            if not isinstance(item, dict):
                continue
            tag = str(item.get("tag") or "").strip()
            display = str(item.get("displayName") or tag).strip()
            if tag:
                languages.append({"tag": tag, "displayName": display})

    if not languages:
        raise SnapViewError("no_language_pack", MISSING_LANGUAGE_GUIDE)

    version_str = engine_version or "0.0.10"
    engine_key = compute_engine_key(version_str, languages)
    return EngineInfo(
        exe_path=str(exe_path),
        version=version_str,
        languages=languages,
        engine_key=engine_key,
    )


def _format_failure_message(error_code: str, message: str) -> str:
    msg = (message or "").strip()
    if error_code == "no_language_pack":
        return msg or MISSING_LANGUAGE_GUIDE
    if error_code == "worker_missing":
        return msg or WORKER_MISSING_GUIDE
    return msg or f"OCR 失败 ({error_code})"


def ocr_batch(
    exe_path: Path,
    paths: list[str],
    *,
    lang: str = "",
    max_edge: int = DEFAULT_OCR_MAX_EDGE,
    per_image_timeout: int = DEFAULT_OCR_PER_IMAGE_TIMEOUT,
    cancel_event: threading.Event | None = None,
    idle_grace_seconds: int = 15,
) -> BatchOcrResult:
    """Invoke a single SnapView process via stdin path list and stream JSONL results."""
    started = time.perf_counter()
    batch_result = BatchOcrResult()
    if not paths:
        return batch_result

    cmd = _build_exec_prefix(exe_path) + [
        "ocr",
        "--paths-file",
        "-",
        "--jsonl",
        "--max-edge",
        str(max(512, min(4096, int(max_edge)))),
        "--timeout",
        str(max(1, min(3600, int(per_image_timeout)))),
    ]
    if lang.strip():
        cmd.extend(["--lang", lang.strip()])

    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=_CREATE_NO_WINDOW,
        )
    except OSError as exc:
        batch_result.failures = [
            OcrItemFailure(path=p, error_code="engine_failed", message=f"无法启动 SnapView：{exc}")
            for p in paths
        ]
        batch_result.elapsed_ms = (time.perf_counter() - started) * 1000.0
        return batch_result

    expected_by_key: dict[str, str] = {
        os.path.normcase(os.path.normpath(p)): p for p in paths
    }
    seen_keys: set[str] = set()

    line_queue: queue.Queue[bytes | None] = queue.Queue()
    stderr_chunks: list[bytes] = []
    stderr_total = 0

    def _write_stdin() -> None:
        if proc.stdin is None:
            return
        try:
            payload = ("\n".join(paths) + "\n").encode("utf-8")
            proc.stdin.write(payload)
            proc.stdin.flush()
        except OSError:
            pass
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass

    def _read_stdout() -> None:
        if proc.stdout is None:
            line_queue.put(None)
            return
        try:
            for raw_line in iter(proc.stdout.readline, b""):
                line_queue.put(raw_line)
        except OSError:
            pass
        finally:
            line_queue.put(None)

    def _read_stderr() -> None:
        nonlocal stderr_total
        if proc.stderr is None:
            return
        try:
            while True:
                chunk = proc.stderr.read(4096)
                if not chunk:
                    break
                if stderr_total < _MAX_STDERR_BYTES:
                    keep = chunk[: _MAX_STDERR_BYTES - stderr_total]
                    stderr_chunks.append(keep)
                    stderr_total += len(keep)
        except OSError:
            pass

    t_in = threading.Thread(target=_write_stdin, daemon=True)
    t_out = threading.Thread(target=_read_stdout, daemon=True)
    t_err = threading.Thread(target=_read_stderr, daemon=True)
    t_in.start()
    t_out.start()
    t_err.start()

    idle_timeout = max(1, int(per_image_timeout)) + max(0, int(idle_grace_seconds))
    total_timeout = max(idle_timeout, len(paths) * max(1, int(per_image_timeout)) + 30)
    last_activity = time.monotonic()
    deadline = last_activity + total_timeout
    eof = False
    timed_out = False
    timeout_reason = ""

    try:
        while not eof:
            if cancel_event is not None and cancel_event.is_set():
                batch_result.cancelled = True
                _kill_process_tree(proc)
                break

            now = time.monotonic()
            if now - last_activity > idle_timeout:
                timed_out = True
                timeout_reason = f"单张 OCR 响应超时（>{idle_timeout}s），已终止 SnapView 批次进程"
                _kill_process_tree(proc)
                break
            if now > deadline:
                timed_out = True
                timeout_reason = f"整批 OCR 超时（>{total_timeout}s），已终止 SnapView 批次进程"
                _kill_process_tree(proc)
                break

            try:
                raw_line = line_queue.get(timeout=0.1)
            except queue.Empty:
                continue

            if raw_line is None:
                eof = True
                break

            last_activity = time.monotonic()
            text_line = raw_line.decode("utf-8", errors="replace").strip()
            if not text_line:
                continue

            try:
                item = json.loads(text_line)
            except json.JSONDecodeError:
                continue
            if not isinstance(item, dict) or item.get("type") == "summary":
                continue

            raw_path = str(item.get("path") or "").strip()
            norm_key = os.path.normcase(os.path.normpath(raw_path)) if raw_path else ""
            canonical_path = expected_by_key.get(norm_key, raw_path)
            if norm_key:
                seen_keys.add(norm_key)

            if item.get("ok") is True:
                raw_lines = item.get("lines")
                lines: list[OcrLine] = []
                if isinstance(raw_lines, list):
                    for ln in raw_lines:
                        if not isinstance(ln, dict):
                            continue
                        lines.append(
                            OcrLine(
                                text=str(ln.get("text") or ""),
                                x=int(ln.get("x") or 0),
                                y=int(ln.get("y") or 0),
                                w=int(ln.get("w") or 0),
                                h=int(ln.get("h") or 0),
                            )
                        )
                ocr_text = str(
                    item.get("text")
                    if item.get("text") is not None
                    else "\n".join(l.text for l in lines)
                )
                batch_result.successes.append(
                    OcrItemSuccess(
                        path=canonical_path,
                        width=int(item.get("width") or 0),
                        height=int(item.get("height") or 0),
                        lang=str(item.get("lang") or ""),
                        engine_version=str(item.get("engineVersion") or ""),
                        lines=lines,
                        text=ocr_text,
                    )
                )
            else:
                error_code = str(item.get("error_code") or "engine_failed")
                msg = _format_failure_message(error_code, str(item.get("message") or ""))
                batch_result.failures.append(
                    OcrItemFailure(
                        path=canonical_path,
                        error_code=error_code,
                        message=msg,
                    )
                )

        if not batch_result.cancelled and not timed_out:
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                _kill_process_tree(proc)
    finally:
        if proc.poll() is None:
            _kill_process_tree(proc)
        _close_pipes(proc)
        t_in.join(timeout=1)
        t_out.join(timeout=1)
        t_err.join(timeout=1)

    stderr_text = b"".join(stderr_chunks).decode("utf-8", errors="replace").strip()
    stderr_short = stderr_text.splitlines()[-1][:200] if stderr_text else ""

    if not batch_result.cancelled:
        missing_paths = [
            p for p in paths if os.path.normcase(os.path.normpath(p)) not in seen_keys
        ]
        if timed_out:
            for p in missing_paths:
                batch_result.failures.append(
                    OcrItemFailure(path=p, error_code="timeout", message=timeout_reason)
                )
        elif missing_paths:
            rc = proc.returncode
            detail = f"SnapView 未返回该图片结果（退出码 {rc}）"
            if stderr_short:
                detail += f": {stderr_short}"
            for p in missing_paths:
                batch_result.failures.append(
                    OcrItemFailure(path=p, error_code="engine_failed", message=detail)
                )

    batch_result.elapsed_ms = (time.perf_counter() - started) * 1000.0
    return batch_result


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table_name,),
    ).fetchone()
    return row is not None


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        tmp_path.write_text(content, encoding="utf-8", newline="\n")
        os.replace(tmp_path, path)
    except BaseException:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise


def get_ocr_status(cfg, *, db_path: Path | None = None) -> dict[str, Any]:
    """Probe SnapView availability and report cached OCR statistics from WorkIndex DB."""
    from .config import get_db_path
    from .index import open_db

    exe_path, source_label = discover_snapview_exe(cfg.ocr_snapview_path)
    engine_info: dict[str, Any] = {
        "available": False,
        "exe_path": str(exe_path) if exe_path else "",
        "source": source_label,
        "version": "",
        "engine_key": "",
        "languages": [],
        "error_code": "",
        "error": "",
    }

    if exe_path is None:
        engine_info["error_code"] = "not_found"
        engine_info["error"] = f"未找到 SnapView.exe。{UPGRADE_GUIDE}"
    else:
        try:
            eng = probe_engine(
                exe_path,
                probe_timeout=cfg.ocr_probe_timeout,
                skip_version_check=cfg.ocr_skip_version_check,
            )
            engine_info.update(
                {
                    "available": True,
                    "exe_path": eng.exe_path,
                    "version": eng.version,
                    "engine_key": eng.engine_key,
                    "languages": eng.languages,
                }
            )
        except SnapViewError as exc:
            engine_info["error_code"] = exc.error_code
            engine_info["error"] = exc.message

    cache_stats = get_ocr_cache_stats(db_path=db_path or get_db_path())
    return {
        "enabled": bool(cfg.ocr_enabled),
        "include_prefixes": list(cfg.ocr_include_prefixes),
        "extensions": list(cfg.ocr_extensions),
        "lang": cfg.ocr_lang,
        "max_file_bytes": int(cfg.ocr_max_file_bytes),
        "batch_size": int(cfg.ocr_batch_size),
        "engine": engine_info,
        "cache": cache_stats,
    }


def get_ocr_cache_stats(db_path: Path | None = None) -> dict[str, Any]:
    from .config import get_db_path
    from .index import open_db

    target = db_path or get_db_path()
    if not target.is_file():
        return {
            "exists": False,
            "db_path": str(target),
            "total_entries": 0,
            "ok_count": 0,
            "no_text_count": 0,
            "failed_count": 0,
            "line_count": 0,
            "char_count": 0,
            "engine_version": "",
            "engine_key": "",
        }

    conn = open_db(target, ensure_schema=False)
    try:
        if not _table_exists(conn, "ocr_cache"):
            return {
                "exists": True,
                "db_path": str(target),
                "total_entries": 0,
                "ok_count": 0,
                "no_text_count": 0,
                "failed_count": 0,
                "line_count": 0,
                "char_count": 0,
                "engine_version": "",
                "engine_key": "",
            }
        total = int(conn.execute("SELECT COUNT(*) FROM ocr_cache").fetchone()[0])
        status_rows = conn.execute(
            "SELECT status, COUNT(*) AS cnt FROM ocr_cache GROUP BY status"
        ).fetchall()
        status_map = {str(r["status"]): int(r["cnt"]) for r in status_rows}
        totals = conn.execute(
            "SELECT COALESCE(SUM(line_count), 0) AS lines, COALESCE(SUM(char_count), 0) AS chars FROM ocr_cache"
        ).fetchone()
        meta_rows = conn.execute(
            "SELECT key, value FROM meta WHERE key IN ('ocr_engine_version', 'ocr_engine_key')"
        ).fetchall()
        meta = {str(r["key"]): str(r["value"]) for r in meta_rows}
    finally:
        conn.close()

    return {
        "exists": True,
        "db_path": str(target),
        "total_entries": total,
        "ok_count": status_map.get("ok", 0),
        "no_text_count": status_map.get("no_text", 0),
        "failed_count": status_map.get("failed", 0),
        "line_count": int(totals["lines"] or 0),
        "char_count": int(totals["chars"] or 0),
        "engine_version": meta.get("ocr_engine_version", ""),
        "engine_key": meta.get("ocr_engine_key", ""),
    }


def clear_ocr_cache(db_path: Path | None = None) -> dict[str, Any]:
    """Clear OCR cache, lines, and OCR-sourced docs from WorkIndex DB without touching text docs or source images."""
    from .config import get_db_path
    from .index import open_db

    target = db_path or get_db_path()
    if not target.is_file():
        return {
            "cleared": True,
            "db_path": str(target),
            "removed_entries": 0,
            "removed_lines": 0,
            "removed_docs": 0,
        }

    conn = open_db(target, ensure_schema=True)
    try:
        removed_entries = int(conn.execute("SELECT COUNT(*) FROM ocr_cache").fetchone()[0])
        removed_lines = int(conn.execute("SELECT COUNT(*) FROM ocr_lines").fetchone()[0])
        doc_rows = conn.execute("SELECT id FROM docs WHERE source = 'ocr'").fetchall()
        removed_docs = len(doc_rows)
        if doc_rows:
            conn.executemany(
                "DELETE FROM docs_fts WHERE rowid = ?",
                [(int(r["id"]),) for r in doc_rows],
            )
            conn.execute("DELETE FROM docs WHERE source = 'ocr'")
        conn.execute("DELETE FROM ocr_lines")
        conn.execute("DELETE FROM ocr_cache")
        conn.execute("DELETE FROM meta WHERE key IN ('ocr_engine_version', 'ocr_engine_key')")
        conn.commit()
    finally:
        conn.close()

    return {
        "cleared": True,
        "db_path": str(target),
        "removed_entries": removed_entries,
        "removed_lines": removed_lines,
        "removed_docs": removed_docs,
    }


def _resolve_ocr_target(
    target: str,
    conn: sqlite3.Connection,
    root_str: str,
    last_path: Path | None = None,
) -> str:
    raw = (target or "").strip()
    if not raw:
        raise ValueError("请提供搜索结果序号或图片路径")

    if raw.isdigit():
        from .search import load_last_results

        rank = int(raw)
        data = load_last_results(last_path)
        results = data.get("results") or []
        if not isinstance(results, list) or rank < 1 or rank > len(results):
            raise ValueError(f"结果序号超出范围：{rank}")
        item = results[rank - 1]
        if not isinstance(item, dict) or not item.get("path"):
            raise ValueError("last.json 记录无效，请重新运行 `wi search`")
        return str(item["path"])

    norm_rel = raw.replace("\\", "/")
    row = conn.execute(
        "SELECT path FROM ocr_cache WHERE LOWER(path) = LOWER(?)",
        (norm_rel,),
    ).fetchone()
    if row is not None:
        return str(row["path"])

    try:
        root_resolved = Path(root_str).resolve()
        candidate = Path(raw).resolve()
        rel = candidate.relative_to(root_resolved).as_posix()
        row2 = conn.execute(
            "SELECT path FROM ocr_cache WHERE LOWER(path) = LOWER(?)",
            (rel,),
        ).fetchone()
        if row2 is not None:
            return str(row2["path"])
    except (ValueError, OSError):
        pass

    raise FileNotFoundError(f"OCR 缓存中未找到图片：{target}")


def show_ocr_image(
    cfg,
    target: str,
    *,
    db_path: Path | None = None,
    last_path: Path | None = None,
) -> dict[str, Any]:
    """Return full cached OCR text and line bounding boxes for an indexed image."""
    from .config import get_db_path
    from .index import open_db

    target_db = db_path or get_db_path()
    if not target_db.is_file():
        raise FileNotFoundError(f"Index database not found: {target_db}. Run `wi index` first.")

    conn = open_db(target_db, ensure_schema=False)
    try:
        if not _table_exists(conn, "ocr_cache"):
            raise FileNotFoundError("当前索引库尚未包含 OCR 数据，请先运行 `wi index`。")
        meta_root_row = conn.execute("SELECT value FROM meta WHERE key = 'root_dir'").fetchone()
        root_str = str(meta_root_row["value"]) if meta_root_row else str(Path(cfg.root).resolve())
        rel_path = _resolve_ocr_target(target, conn, root_str, last_path=last_path)

        row = conn.execute("SELECT * FROM ocr_cache WHERE path = ?", (rel_path,)).fetchone()
        if row is None:
            raise FileNotFoundError(f"OCR 缓存中未找到图片：{target}")

        line_rows = conn.execute(
            "SELECT line_no, text, x, y, w, h FROM ocr_lines WHERE path = ? ORDER BY line_no ASC",
            (rel_path,),
        ).fetchall()
    finally:
        conn.close()

    lines = [
        {
            "line_no": int(r["line_no"]),
            "text": str(r["text"]),
            "x": int(r["x"]),
            "y": int(r["y"]),
            "w": int(r["w"]),
            "h": int(r["h"]),
        }
        for r in line_rows
    ]
    abs_path = str(Path(root_str) / Path(*rel_path.split("/")))
    return {
        "path": rel_path,
        "abs_path": abs_path,
        "size": int(row["size"]),
        "mtime_ns": int(row["mtime_ns"]),
        "modified_at": datetime.fromtimestamp(int(row["mtime_ns"]) / 1_000_000_000).strftime(
            "%Y-%m-%d %H:%M"
        ),
        "width": int(row["width"]),
        "height": int(row["height"]),
        "lang": str(row["lang"]),
        "status": str(row["status"]),
        "char_count": int(row["char_count"]),
        "line_count": int(row["line_count"]),
        "ocr_at": str(row["ocr_at"]),
        "engine_key": str(row["engine_key"]),
        "error_code": str(row["error_code"]),
        "error_message": str(row["error_message"]),
        "text": "\n".join(ln["text"] for ln in lines),
        "lines": lines,
    }


def export_ocr_markdown(
    cfg,
    *,
    vault: bool = False,
    projects: list[str] | None = None,
    path_substr: str | None = None,
    out_path: str | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Export cached OCR results grouped by directory into a Markdown summary document (zero re-OCR)."""
    from .config import get_db_path, get_exports_dir
    from .index import open_db

    target_db = db_path or get_db_path()
    if not target_db.is_file():
        raise FileNotFoundError(f"Index database not found: {target_db}. Run `wi index` first.")

    clauses: list[str] = ["c.status = 'ok'"]
    params: list[Any] = []

    if vault:
        vault_prefix = cfg.normalized_vault_prefix().lower()
        clauses.append("LOWER(c.path) LIKE ? ESCAPE '\\'")
        params.append(f"{_escape_like(vault_prefix)}/%")

    if projects:
        norm_projects = [p.strip().lower() for p in projects if p.strip()]
        if norm_projects:
            proj_expr = "CASE WHEN INSTR(c.path, '/') > 0 THEN SUBSTR(c.path, 1, INSTR(c.path, '/') - 1) ELSE '.' END"
            placeholders = ",".join("?" for _ in norm_projects)
            clauses.append(f"LOWER({proj_expr}) IN ({placeholders})")
            params.extend(norm_projects)

    if path_substr and path_substr.strip():
        norm_sub = path_substr.replace("\\", "/").strip().lower()
        clauses.append("LOWER(c.path) LIKE ? ESCAPE '\\'")
        params.append(f"%{_escape_like(norm_sub)}%")

    where_sql = " WHERE " + " AND ".join(clauses)
    conn = open_db(target_db, ensure_schema=False)
    try:
        if not _table_exists(conn, "ocr_cache"):
            raise FileNotFoundError("当前索引库尚未包含 OCR 数据，请先运行 `wi index`。")
        meta_root_row = conn.execute("SELECT value FROM meta WHERE key = 'root_dir'").fetchone()
        root_str = str(meta_root_row["value"]) if meta_root_row else str(Path(cfg.root).resolve())
        rows = conn.execute(
            "SELECT c.path, c.mtime_ns, c.width, c.height, c.lang, c.char_count, c.line_count, c.engine_key "
            f"FROM ocr_cache c{where_sql} ORDER BY c.path ASC",
            params,
        ).fetchall()

        grouped: dict[str, list[dict[str, Any]]] = {}
        total_lines = 0
        total_chars = 0
        for r in rows:
            rel_path = str(r["path"])
            parent_dir = rel_path.rsplit("/", 1)[0] if "/" in rel_path else "."
            line_rows = conn.execute(
                "SELECT line_no, text FROM ocr_lines WHERE path = ? ORDER BY line_no ASC",
                (rel_path,),
            ).fetchall()
            text = "\n".join(str(lr["text"]) for lr in line_rows)
            total_lines += len(line_rows)
            total_chars += int(r["char_count"])
            grouped.setdefault(parent_dir, []).append(
                {
                    "path": rel_path,
                    "abs_path": str(Path(root_str) / Path(*rel_path.split("/"))),
                    "filename": rel_path.rsplit("/", 1)[-1],
                    "modified_at": datetime.fromtimestamp(int(r["mtime_ns"]) / 1_000_000_000).strftime(
                        "%Y-%m-%d %H:%M"
                    ),
                    "width": int(r["width"]),
                    "height": int(r["height"]),
                    "lang": str(r["lang"]),
                    "text": text,
                }
            )
    finally:
        conn.close()

    generated_at = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")
    md_lines: list[str] = [
        "# 图片 OCR 文字汇总文档",
        "",
        f"- **生成时间**：{generated_at}",
        f"- **索引根目录**：`{root_str}`",
        f"- **图片数量**：{len(rows)} 张（{len(grouped)} 个目录）",
        f"- **识别总行数 / 总字数**：{total_lines} 行 / {total_chars} 字",
        "",
    ]

    if not grouped:
        md_lines.append("> 当前筛选条件下无已识别文字的图片。")
    else:
        for dir_key in sorted(grouped.keys(), key=str.lower):
            items = grouped[dir_key]
            md_lines.append(f"## `{dir_key}`（{len(items)} 张）")
            md_lines.append("")
            for item in items:
                file_uri = Path(item["abs_path"]).as_uri()
                md_lines.append(f"### {item['filename']}")
                md_lines.append("")
                md_lines.append(
                    f"- 路径：[{item['path']}]({file_uri})  "
                    f"尺寸：{item['width']}×{item['height']}  "
                    f"语言：{item['lang'] or '-'}  "
                    f"修改时间：{item['modified_at']}"
                )
                md_lines.append("")
                md_lines.append("```text")
                md_lines.append(item["text"])
                md_lines.append("```")
                md_lines.append("")

    content = "\n".join(md_lines)
    if out_path == "-":
        return {
            "ok": True,
            "out_path": "-",
            "image_count": len(rows),
            "group_count": len(grouped),
            "line_count": total_lines,
            "char_count": total_chars,
            "content": content,
        }

    if out_path and out_path.strip():
        target_file = Path(out_path.strip())
    else:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        target_file = get_exports_dir() / f"ocr-summary-{stamp}.md"

    _atomic_write_text(target_file, content)
    return {
        "ok": True,
        "out_path": str(target_file),
        "image_count": len(rows),
        "group_count": len(grouped),
        "line_count": total_lines,
        "char_count": total_chars,
    }
