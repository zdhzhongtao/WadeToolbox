"""Command parameter validation, canonical argv builder, and isolated subprocess runner."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Callable

from .config import MAX_OUTPUT_MEMORY_BYTES, expand_path_template, is_path_within

_ENV_ALLOWLIST = (
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "PATHEXT",
    "PATH",
    "TEMP",
    "TMP",
    "USERPROFILE",
    "HOMEDRIVE",
    "HOMEPATH",
    "HOME",
    "APPDATA",
    "LOCALAPPDATA",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
    "http_proxy",
    "https_proxy",
    "no_proxy",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
)

_TEST_ENV_KEYS = (
    "AICLI_HOME",
    "AICLI_APPDATA_DIR",
    "AICLI_LOCALAPPDATA_DIR",
    "WORKINDEX_APPDATA_DIR",
    "WORKINDEX_LOCALAPPDATA_DIR",
)

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class ParamValidationError(ValueError):
    """Raised when incoming command parameters violate the manifest schema."""


@dataclass
class SubprocessOutcome:
    exit_code: int | None
    stdout_bytes: bytes
    stderr_bytes: bytes
    duration_ms: int
    timed_out: bool = False
    canceled: bool = False
    overflowed: bool = False
    argv: list[str] | None = None


def validate_path_value(
    raw_value: str,
    *,
    allowed_root_templates: list[str],
    must_exist: bool = True,
) -> tuple[bool, str, str | None]:
    """Validate a path parameter against expanded allowed roots."""
    if not isinstance(raw_value, str) or not raw_value.strip():
        return False, "路径不能为空", None
    candidate = Path(raw_value.strip())
    if not candidate.is_absolute():
        return False, "仅接受绝对路径", None
    roots = [expand_path_template(r) for r in allowed_root_templates if isinstance(r, str) and r.strip()]
    if not roots:
        return False, "未配置允许的根目录 (path_root)", None
    if not is_path_within(candidate, roots):
        return False, "路径超出允许的根目录范围", None
    resolved = candidate.resolve(strict=False)
    if must_exist and not resolved.exists():
        return False, "指定路径不存在", str(resolved)
    return True, "校验通过", str(resolved)


def _coerce_single_value(param: dict[str, Any], value: Any, extra_path_roots: list[str]) -> Any:
    ptype = param["type"]
    pname = param["name"]
    if ptype == "bool":
        if not isinstance(value, bool):
            raise ParamValidationError(f"参数 {pname} 必须为布尔值")
        return value
    if ptype == "int":
        if isinstance(value, bool) or not isinstance(value, (int, str)):
            raise ParamValidationError(f"参数 {pname} 必须为整数")
        if isinstance(value, str):
            value = value.strip()
            if not re.fullmatch(r"-?\d+", value):
                raise ParamValidationError(f"参数 {pname} 必须为整数")
            return int(value)
        return value
    if ptype == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float, str)):
            raise ParamValidationError(f"参数 {pname} 必须为数字")
        try:
            num = float(value)
        except ValueError as exc:
            raise ParamValidationError(f"参数 {pname} 必须为数字") from exc
        return num
    if not isinstance(value, str):
        raise ParamValidationError(f"参数 {pname} 必须为字符串")
    if "\x00" in value:
        raise ParamValidationError(f"参数 {pname} 含有非法空字符")
    if ptype == "date":
        if not _DATE_RE.match(value):
            raise ParamValidationError(f"参数 {pname} 日期格式必须为 YYYY-MM-DD")
        try:
            date.fromisoformat(value)
        except ValueError as exc:
            raise ParamValidationError(f"参数 {pname} 不是有效日期") from exc
        return value
    if ptype == "enum":
        static_enum = param.get("enum")
        if isinstance(static_enum, list) and static_enum and value not in static_enum:
            raise ParamValidationError(f"参数 {pname} 值不在允许范围内: {value}")
        return value
    if ptype == "path":
        roots = list(param.get("path_root") or []) + list(extra_path_roots or [])
        ok, msg, resolved = validate_path_value(
            value,
            allowed_root_templates=roots,
            must_exist=bool(param.get("path_must_exist", True)),
        )
        if not ok or resolved is None:
            raise ParamValidationError(f"参数 {pname} {msg}")
        return resolved
    return value


def validate_and_normalize_params(
    command_def: dict[str, Any],
    raw_params: Any,
    *,
    extra_path_roots: list[str] | None = None,
) -> dict[str, Any]:
    """Validate incoming parameter dict against command schema, rejecting unknown/hidden params."""
    if raw_params is None:
        raw_params = {}
    if not isinstance(raw_params, dict):
        raise ParamValidationError("params 必须为对象")

    param_map: dict[str, dict[str, Any]] = {p["name"]: p for p in command_def.get("params", [])}
    for key in raw_params:
        pdef = param_map.get(key)
        if pdef is None:
            raise ParamValidationError(f"未知参数: {key}")
        if pdef.get("hidden"):
            raise ParamValidationError(f"参数 {key} 已禁止通过 Web 传入")

    normalized: dict[str, Any] = {}
    roots_extra = list(extra_path_roots or [])
    for pdef in command_def.get("params", []):
        if pdef.get("hidden"):
            continue
        pname = pdef["name"]
        raw_val = raw_params.get(pname)
        is_empty = (
            raw_val is None
            or (isinstance(raw_val, str) and raw_val == "")
            or (isinstance(raw_val, list) and len(raw_val) == 0)
        )
        if is_empty:
            if pdef.get("required"):
                raise ParamValidationError(f"缺少必填参数: {pdef.get('label') or pname}")
            continue

        if pdef.get("multiple"):
            if isinstance(raw_val, list):
                items = raw_val
            elif isinstance(raw_val, str):
                sep = pdef.get("join") or ","
                items = [part.strip() for part in raw_val.split(sep) if part.strip()]
            else:
                raise ParamValidationError(f"多值参数 {pname} 必须为数组或字符串")
            if not items:
                if pdef.get("required"):
                    raise ParamValidationError(f"缺少必填参数: {pdef.get('label') or pname}")
                continue
            normalized[pname] = [_coerce_single_value(pdef, item, roots_extra) for item in items]
        else:
            if pdef["type"] == "bool" and raw_val is False:
                continue
            normalized[pname] = _coerce_single_value(pdef, raw_val, roots_extra)

    return normalized


def build_command_argv(
    *,
    package: str,
    command_def: dict[str, Any],
    normalized_params: dict[str, Any],
    phase: str,
    escalate: list[str],
) -> list[str]:
    """Construct canonical python -m argv strictly per Section 4.2."""
    argv: list[str] = [sys.executable, "-P", "-X", "utf8", "-B", "-m", package]
    argv.extend(command_def["argv"])

    # 3. Named options and boolean flags
    for pdef in command_def.get("params", []):
        if pdef.get("hidden"):
            continue
        kind = pdef["kind"]
        pname = pdef["name"]
        if kind == "positional" or pname not in normalized_params:
            continue
        val = normalized_params[pname]
        flag = pdef["flag"]
        if kind == "flag":
            if bool(val):
                argv.append(flag)
        elif kind == "option":
            if pdef.get("multiple"):
                joiner = pdef.get("join")
                if joiner:
                    joined = joiner.join(str(x) for x in val)
                    if joined.startswith("-"):
                        argv.append(f"{flag}={joined}")
                    else:
                        argv.extend([flag, joined])
                else:
                    for item in val:
                        s = str(item)
                        if s.startswith("-"):
                            argv.append(f"{flag}={s}")
                        else:
                            argv.extend([flag, s])
            else:
                s = str(val)
                if s.startswith("-"):
                    argv.append(f"{flag}={s}")
                else:
                    argv.extend([flag, s])

    # 4. Phase args and validated escalation flags
    if phase == "preview":
        argv.extend(command_def.get("preview_args", []))
    else:
        argv.extend(command_def.get("commit_args", []))
        if escalate:
            allowed_order = [e["flag"] for e in command_def.get("escalations", [])]
            esc_set = set(escalate)
            for flag in allowed_order:
                if flag in esc_set:
                    argv.append(flag)

    # 5. Output flag and fixed inject_args
    if command_def.get("output", "json") == "json":
        argv.append("--json")
    argv.extend(command_def.get("inject_args", []))

    # 6. Positional arguments isolated after '--'
    pos_defs = sorted(
        (p for p in command_def.get("params", []) if not p.get("hidden") and p["kind"] == "positional"),
        key=lambda p: p["position"],
    )
    pos_tokens: list[str] = []
    for pdef in pos_defs:
        pname = pdef["name"]
        if pname not in normalized_params:
            continue
        val = normalized_params[pname]
        if pdef.get("multiple"):
            joiner = pdef.get("join")
            if joiner:
                pos_tokens.append(joiner.join(str(x) for x in val))
            else:
                pos_tokens.extend(str(x) for x in val)
        else:
            pos_tokens.append(str(val))
    if pos_tokens:
        argv.append("--")
        argv.extend(pos_tokens)

    return argv


def build_child_env(tool_dir: Path, src_dir: str) -> dict[str, str]:
    """Build strict allowlisted child process environment."""
    env: dict[str, str] = {}
    for key in _ENV_ALLOWLIST:
        val = os.environ.get(key)
        if val is not None:
            env[key] = val
    if os.environ.get("WADEHUB_ALLOW_TEST_ENV") == "1":
        for key in _TEST_ENV_KEYS:
            val = os.environ.get(key)
            if val is not None:
                env[key] = val
    src_path = str((tool_dir / src_dir).resolve(strict=False))
    env["PYTHONPATH"] = src_path
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["NO_COLOR"] = "1"
    return env


def kill_process_tree(proc: subprocess.Popen[bytes]) -> None:
    """Terminate subprocess and all descendants (taskkill /T /F on Windows)."""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
                creationflags=creationflags,
            )
        except Exception:
            pass
    if proc.poll() is None:
        try:
            proc.kill()
        except OSError:
            pass


def run_subprocess(
    *,
    argv: list[str],
    cwd: Path,
    env: dict[str, str],
    timeout_sec: int,
    progress_regex: str | None = None,
    cancel_event: threading.Event | None = None,
    on_progress: Callable[[int, int, str], None] | None = None,
    spool_overflow_cb: Callable[[bytes], None] | None = None,
) -> SubprocessOutcome:
    """Run subprocess safely without shell, capturing bounded stdout/stderr."""
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    started = time.monotonic()
    compiled_progress = re.compile(progress_regex) if progress_regex else None

    proc = subprocess.Popen(
        argv,
        cwd=str(cwd),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        shell=False,
        creationflags=creationflags,
    )

    stdout_chunks: list[bytes] = []
    stderr_chunks: list[bytes] = []
    stdout_size = 0
    stderr_size = 0
    overflowed = False
    overflow_all: bytearray | None = bytearray() if spool_overflow_cb is not None else None
    overflow_cap = 64 * 1024 * 1024  # hard safety cap for raw spooling

    def _read_stdout() -> None:
        nonlocal stdout_size, overflowed
        assert proc.stdout is not None
        while True:
            chunk = proc.stdout.readline(65536)
            if not chunk:
                break
            if overflow_all is not None and len(overflow_all) < overflow_cap:
                overflow_all.extend(chunk[: overflow_cap - len(overflow_all)])
            if stdout_size + len(chunk) <= MAX_OUTPUT_MEMORY_BYTES:
                stdout_chunks.append(chunk)
                stdout_size += len(chunk)
            else:
                overflowed = True
                if stdout_size < MAX_OUTPUT_MEMORY_BYTES:
                    remain = MAX_OUTPUT_MEMORY_BYTES - stdout_size
                    stdout_chunks.append(chunk[:remain])
                    stdout_size = MAX_OUTPUT_MEMORY_BYTES
            if compiled_progress and on_progress:
                line = chunk.decode("utf-8", errors="replace").strip()
                m = compiled_progress.search(line)
                if m:
                    gd = m.groupdict()
                    try:
                        done = int(gd.get("done", 0))
                        total = int(gd.get("total", 0))
                        on_progress(done, total, line[:120])
                    except (ValueError, TypeError):
                        pass

    def _read_stderr() -> None:
        nonlocal stderr_size
        assert proc.stderr is not None
        while True:
            chunk = proc.stderr.read(8192)
            if not chunk:
                break
            if stderr_size < 1024 * 1024:
                stderr_chunks.append(chunk)
                stderr_size += len(chunk)

    t_out = threading.Thread(target=_read_stdout, daemon=True)
    t_err = threading.Thread(target=_read_stderr, daemon=True)
    t_out.start()
    t_err.start()

    timed_out = False
    canceled = False
    deadline = started + max(1, timeout_sec)
    while proc.poll() is None:
        if cancel_event is not None and cancel_event.is_set():
            canceled = True
            kill_process_tree(proc)
            break
        if time.monotonic() >= deadline:
            timed_out = True
            kill_process_tree(proc)
            break
        time.sleep(0.05)

    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        kill_process_tree(proc)
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            pass

    t_out.join(timeout=2)
    t_err.join(timeout=2)
    for pipe in (proc.stdout, proc.stderr):
        if pipe is not None:
            try:
                pipe.close()
            except OSError:
                pass

    duration_ms = int((time.monotonic() - started) * 1000)
    if overflowed and overflow_all is not None and spool_overflow_cb is not None:
        spool_overflow_cb(bytes(overflow_all))

    return SubprocessOutcome(
        exit_code=proc.returncode,
        stdout_bytes=b"".join(stdout_chunks),
        stderr_bytes=b"".join(stderr_chunks),
        duration_ms=duration_ms,
        timed_out=timed_out,
        canceled=canceled,
        overflowed=overflowed,
        argv=argv,
    )
