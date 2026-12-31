"""Safe storage engine: opaque file_id mapping, --watch reload, streaming ZIP, sanitization & atomic uploads."""

from __future__ import annotations

import hashlib
import io
import mimetypes
import os
import re
import secrets
import threading
import unicodedata
import uuid
import zipfile
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO, Callable
from urllib.parse import unquote

CHUNK_SIZE = 65536  # 64 KB streaming chunk
DEFAULT_MAX_FILENAME_LEN = 180
APK_MIME_TYPE = "application/vnd.android.package-archive"

_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
_BAD_WIN_CHARS_RE = re.compile(r'[<>:"/\\|?*]')
_RESERVED_WIN_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)
_BOUNDARY_RE = re.compile(r'boundary=(?:"([^"]+)"|([^;\s]+))', re.IGNORECASE)
_FILENAME_STAR_RE = re.compile(r"filename\*\s*=\s*utf-8''([^;\r\n]+)", re.IGNORECASE)
_FILENAME_RE = re.compile(r'filename\s*=\s*(?:"([^"]*)"|([^;\r\n]+))', re.IGNORECASE)


class SecurityError(ValueError):
    """Raised when a path/filename violates containment or safety invariants."""


class QuotaExceededError(ValueError):
    """Raised when an upload or clipboard entry exceeds configured size limits."""


class IncompleteUploadError(ValueError):
    """Raised when an upload stream ends before Content-Length or malformed multipart."""


def _iso_from_ns(ns: int) -> str:
    dt = datetime.fromtimestamp(ns / 1_000_000_000, tz=timezone.utc).astimezone()
    return dt.isoformat(timespec="seconds")


def compute_sha256_file(path: Path) -> str:
    """Compute SHA-256 hex digest streaming in 64 KB chunks."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(CHUNK_SIZE)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def guess_mime_type(filename: str) -> str:
    """Return accurate MIME type; always enforce Android APK MIME for .apk files."""
    if filename.lower().endswith(".apk"):
        return APK_MIME_TYPE
    guessed, _ = mimetypes.guess_type(filename)
    return guessed or "application/octet-stream"


def sanitize_filename(raw_name: str | None, max_len: int = DEFAULT_MAX_FILENAME_LEN) -> str:
    """Strictly sanitize an uploaded filename for safe Windows/POSIX storage.

    - NFC normalize and strip ASCII control characters (0x00-0x1F, 0x7F)
    - Reject path separators by keeping only the last non-empty segment (ignoring '.' / '..')
    - Replace illegal Windows characters and '..' sequences with '_'
    - Strip leading/trailing spaces and dots
    - Escape Windows reserved device names (CON, PRN, AUX, NUL, COM1-9, LPT1-9)
    - Truncate preserving extension to <= max_len
    """
    if not raw_name:
        return "file"
    text = unicodedata.normalize("NFC", str(raw_name))
    text = _CTRL_RE.sub("", text)
    # Split on both forward and backward slashes and keep final meaningful component
    parts = [p for p in re.split(r"[\\/]+", text) if p and p not in (".", "..")]
    name = parts[-1] if parts else ""
    name = _BAD_WIN_CHARS_RE.sub("_", name)
    name = name.strip(" .")
    name = name.replace("..", "_")
    name = name.strip(" .")
    if not name:
        return "file"

    # Guard Windows reserved device names (even with extension like CON.txt or NUL.tar.gz)
    first_segment = name.split(".", 1)[0].strip(" ").upper()
    if first_segment in _RESERVED_WIN_NAMES:
        name = f"_{name}"

    if len(name) > max_len:
        if "." in name:
            stem, ext = name.rsplit(".", 1)
            ext_part = f".{ext}" if ext else ""
            if len(ext_part) >= max_len - 1:
                name = name[:max_len].strip(" .") or "file"
            else:
                keep = max(1, max_len - len(ext_part))
                name = (stem[:keep].rstrip(" .") or "file") + ext_part
        else:
            name = name[:max_len].rstrip(" .") or "file"

    # Re-check after truncation
    first_after = name.split(".", 1)[0].strip(" ").upper()
    if first_after in _RESERVED_WIN_NAMES:
        name = f"_{name}"[:max_len]

    return name or "file"


def assert_within_dir(target: Path, base_dir: Path) -> Path:
    """Hard containment assertion ensuring target resolves strictly inside base_dir."""
    resolved_base = base_dir.resolve(strict=False)
    resolved_target = target.resolve(strict=False)
    if resolved_target == resolved_base or not resolved_target.is_relative_to(resolved_base):
        raise SecurityError(f"目标路径越界被拒绝: {target.name}")
    return resolved_target


def resolve_unique_target(recv_dir: Path, raw_name: str) -> Path:
    """Return a non-colliding safe target path strictly inside recv_dir."""
    clean = sanitize_filename(raw_name)
    recv_dir.mkdir(parents=True, exist_ok=True)
    candidate = recv_dir / clean
    assert_within_dir(candidate, recv_dir)
    if not candidate.exists():
        return candidate

    if "." in clean and not clean.startswith("."):
        stem, ext = clean.rsplit(".", 1)
        ext_part = f".{ext}"
    else:
        stem, ext_part = clean, ""

    idx = 1
    while True:
        suffix = f" ({idx}){ext_part}"
        max_stem = max(1, DEFAULT_MAX_FILENAME_LEN - len(suffix))
        alt_name = f"{stem[:max_stem]}{suffix}"
        alt = recv_dir / alt_name
        assert_within_dir(alt, recv_dir)
        if not alt.exists():
            return alt
        idx += 1


@dataclass(frozen=True)
class ReceivedFile:
    name: str
    size: int
    sha256: str
    received_at: str
    client_ip: str
    saved_path: Path

    def to_public_dict(self) -> dict[str, object]:
        # Intentionally omit saved_path from public mobile payload.
        return {
            "name": self.name,
            "size": self.size,
            "sha256": self.sha256,
            "received_at": self.received_at,
        }

    def to_local_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "size": self.size,
            "sha256": self.sha256,
            "received_at": self.received_at,
            "client_ip": self.client_ip,
            "saved_path": str(self.saved_path),
        }


class _BoundedStreamReader:
    """Read at most `remaining` bytes from an underlying binary stream."""

    def __init__(self, stream: BinaryIO, max_bytes: int | None) -> None:
        self._stream = stream
        self._remaining = max_bytes
        self.bytes_read = 0

    def read(self, size: int = CHUNK_SIZE) -> bytes:
        if self._remaining is not None:
            if self._remaining <= 0:
                return b""
            to_read = min(size, self._remaining)
        else:
            to_read = size
        chunk = self._stream.read(to_read)
        if not chunk:
            return b""
        n = len(chunk)
        self.bytes_read += n
        if self._remaining is not None:
            self._remaining -= n
        return chunk


def _parse_multipart_boundary(content_type: str) -> bytes:
    m = _BOUNDARY_RE.search(content_type or "")
    if not m:
        raise IncompleteUploadError("缺少有效的 multipart boundary")
    raw = (m.group(1) or m.group(2) or "").strip()
    if not raw or len(raw) > 200:
        raise IncompleteUploadError("非法的 multipart boundary")
    return raw.encode("latin-1", errors="strict")


def _extract_part_filename(header_bytes: bytes) -> str | None:
    text = header_bytes.decode("utf-8", errors="replace")
    m_star = _FILENAME_STAR_RE.search(text)
    if m_star:
        return unquote(m_star.group(1).strip())
    m = _FILENAME_RE.search(text)
    if m:
        val = m.group(1) if m.group(1) is not None else m.group(2)
        return val.strip() if val is not None else None
    return None


class UploadReceiver:
    """Atomic streaming upload receiver with quotas, anti-overwrite naming, and .tmp cleanup."""

    def __init__(
        self,
        recv_dir: Path,
        *,
        max_file_bytes: int = 4 * 1024**3,
        max_session_bytes: int = 10 * 1024**3,
    ) -> None:
        self.recv_dir = recv_dir.resolve(strict=False)
        self.max_file_bytes = max(1, int(max_file_bytes))
        self.max_session_bytes = max(self.max_file_bytes, int(max_session_bytes))
        self._lock = threading.Lock()
        self._session_bytes = 0
        self._received: list[ReceivedFile] = []

    @property
    def session_bytes(self) -> int:
        with self._lock:
            return self._session_bytes

    def list_public(self) -> list[dict[str, object]]:
        with self._lock:
            return [r.to_public_dict() for r in reversed(self._received)]

    def list_local(self) -> list[dict[str, object]]:
        with self._lock:
            return [r.to_local_dict() for r in reversed(self._received)]

    def _new_tmp_path(self) -> Path:
        self.recv_dir.mkdir(parents=True, exist_ok=True)
        tmp_path = self.recv_dir / f".deskdrop-tmp-{uuid.uuid4().hex}"
        return assert_within_dir(tmp_path, self.recv_dir)

    def _check_quota(self, pending_total: int, file_total: int) -> None:
        if file_total > self.max_file_bytes:
            raise QuotaExceededError("单个文件超过上传体积上限")
        if pending_total > self.max_session_bytes:
            raise QuotaExceededError("本会话累计上传体积超过上限")

    def _finalize_tmp(
        self,
        tmp_path: Path,
        raw_name: str,
        size: int,
        digest: str,
        client_ip: str,
    ) -> ReceivedFile:
        with self._lock:
            self._check_quota(self._session_bytes + size, size)
            target = resolve_unique_target(self.recv_dir, raw_name)
            os.replace(tmp_path, target)
            self._session_bytes += size
            rec = ReceivedFile(
                name=target.name,
                size=size,
                sha256=digest,
                received_at=datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
                client_ip=client_ip,
                saved_path=target,
            )
            self._received.append(rec)
            return rec

    @staticmethod
    def _cleanup_tmp(tmp_path: Path | None) -> None:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass

    def receive_stream(
        self,
        raw_name: str,
        stream: BinaryIO,
        *,
        expected_length: int | None = None,
        client_ip: str = "-",
    ) -> ReceivedFile:
        """Stream raw binary upload into a sibling .deskdrop-tmp-* file and commit atomically."""
        if expected_length is not None:
            if expected_length < 0:
                raise IncompleteUploadError("非法的 Content-Length")
            with self._lock:
                self._check_quota(self._session_bytes + expected_length, expected_length)

        tmp_path = self._new_tmp_path()
        committed = False
        hasher = hashlib.sha256()
        written = 0
        reader = _BoundedStreamReader(stream, expected_length)
        try:
            with tmp_path.open("wb") as fh:
                while True:
                    chunk = reader.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    written += len(chunk)
                    with self._lock:
                        cur_session = self._session_bytes
                    self._check_quota(cur_session + written, written)
                    hasher.update(chunk)
                    fh.write(chunk)
                fh.flush()
                os.fsync(fh.fileno())

            if expected_length is not None and written != expected_length:
                raise IncompleteUploadError(
                    f"上传数据不完整（预期 {expected_length} 字节，实收 {written} 字节）"
                )

            rec = self._finalize_tmp(tmp_path, raw_name, written, hasher.hexdigest(), client_ip)
            committed = True
            return rec
        finally:
            if not committed:
                self._cleanup_tmp(tmp_path)

    def receive_multipart_stream(
        self,
        stream: BinaryIO,
        *,
        content_type: str,
        content_length: int | None = None,
        client_ip: str = "-",
    ) -> list[ReceivedFile]:
        """Pure-Python streaming multipart/form-data file receiver (constant memory)."""
        boundary = _parse_multipart_boundary(content_type)
        first_delim = b"--" + boundary
        part_delim = b"\r\n--" + boundary
        reader = _BoundedStreamReader(stream, content_length)
        buf = bytearray()
        eof = False

        def _refill(min_size: int = CHUNK_SIZE) -> None:
            nonlocal eof
            while not eof and len(buf) < min_size:
                chunk = reader.read(CHUNK_SIZE)
                if not chunk:
                    eof = True
                    break
                buf.extend(chunk)

        # Find initial boundary
        while True:
            idx = buf.find(first_delim)
            if idx != -1:
                del buf[: idx + len(first_delim)]
                break
            if eof:
                raise IncompleteUploadError("未找到 multipart 起始边界")
            if len(buf) > 2 * CHUNK_SIZE:
                keep = len(first_delim) + 4
                del buf[:-keep]
            _refill(len(buf) + CHUNK_SIZE)

        saved: list[ReceivedFile] = []
        created_targets: list[ReceivedFile] = []
        try:
            while True:
                _refill(4)
                if buf.startswith(b"--"):
                    break
                if buf.startswith(b"\r\n"):
                    del buf[:2]
                elif buf.startswith(b"\n"):
                    del buf[:1]
                else:
                    raise IncompleteUploadError("multipart 边界格式异常")

                # Read part headers up to \r\n\r\n
                while True:
                    hdr_end = buf.find(b"\r\n\r\n")
                    if hdr_end != -1:
                        header_bytes = bytes(buf[:hdr_end])
                        del buf[: hdr_end + 4]
                        break
                    if len(buf) > 65536:
                        raise IncompleteUploadError("multipart 请求头过长")
                    if eof:
                        raise IncompleteUploadError("multipart 头部意外结束")
                    _refill(len(buf) + CHUNK_SIZE)

                filename = _extract_part_filename(header_bytes)
                if not filename:
                    # Skip non-file form fields without buffering unboundedly
                    margin = len(part_delim)
                    while True:
                        idx = buf.find(part_delim)
                        if idx != -1:
                            del buf[: idx + len(part_delim)]
                            break
                        if len(buf) > margin:
                            del buf[: len(buf) - margin]
                        if eof:
                            raise IncompleteUploadError("multipart 表单字段意外结束")
                        _refill(len(buf) + CHUNK_SIZE)
                    continue

                tmp_path = self._new_tmp_path()
                committed = False
                hasher = hashlib.sha256()
                written = 0
                margin = len(part_delim)
                try:
                    with tmp_path.open("wb") as fh:
                        while True:
                            idx = buf.find(part_delim)
                            if idx != -1:
                                piece = bytes(buf[:idx])
                                if piece:
                                    written += len(piece)
                                    with self._lock:
                                        cur_session = self._session_bytes
                                    self._check_quota(cur_session + written, written)
                                    hasher.update(piece)
                                    fh.write(piece)
                                del buf[: idx + len(part_delim)]
                                break
                            if len(buf) > margin:
                                flush_len = len(buf) - margin
                                piece = bytes(buf[:flush_len])
                                written += len(piece)
                                with self._lock:
                                    cur_session = self._session_bytes
                                self._check_quota(cur_session + written, written)
                                hasher.update(piece)
                                fh.write(piece)
                                del buf[:flush_len]
                            if eof:
                                raise IncompleteUploadError("multipart 文件流意外中断")
                            _refill(len(buf) + CHUNK_SIZE)
                        fh.flush()
                        os.fsync(fh.fileno())
                    rec = self._finalize_tmp(
                        tmp_path,
                        filename,
                        written,
                        hasher.hexdigest(),
                        client_ip,
                    )
                    committed = True
                    saved.append(rec)
                    created_targets.append(rec)
                finally:
                    if not committed:
                        self._cleanup_tmp(tmp_path)
            return saved
        except Exception:
            # Leave already-committed files intact (they were completely received), only partial tmp is dropped.
            raise


@dataclass
class ShareEntry:
    file_id: str
    path: Path
    display_name: str
    is_dir: bool
    is_apk: bool
    size: int = 0
    mtime_ns: int = 0
    sha256: str = ""
    file_count: int = 1
    version_seq: int = 1
    download_count: int = 0
    missing: bool = False
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    def to_mobile_dict(self) -> dict[str, object]:
        """Strictly opaque payload: NEVER include local filesystem path."""
        return {
            "id": self.file_id,
            "name": self.display_name,
            "size": self.size,
            "is_dir": self.is_dir,
            "is_apk": self.is_apk,
            "mime": "application/zip" if self.is_dir else guess_mime_type(self.display_name),
            "mtime_iso": _iso_from_ns(self.mtime_ns) if self.mtime_ns else "",
            "sha256": self.sha256,
            "version_seq": self.version_seq,
            "file_count": self.file_count,
            "download_count": self.download_count,
            "missing": self.missing,
        }


def _scan_dir_summary(root_dir: Path) -> tuple[int, int, int]:
    """Return (total_size, latest_mtime_ns, file_count) skipping escaping symlinks."""
    resolved_root = root_dir.resolve(strict=False)
    total_size = 0
    latest_mtime = 0
    file_count = 0
    for cur_root, dirs, files in os.walk(resolved_root, followlinks=False):
        cur_path = Path(cur_root)
        # Skip symlinked directories that leave root
        safe_dirs: list[str] = []
        for d in sorted(dirs):
            dp = cur_path / d
            if dp.is_symlink():
                try:
                    if not dp.resolve(strict=False).is_relative_to(resolved_root):
                        continue
                except OSError:
                    continue
            safe_dirs.append(d)
        dirs[:] = safe_dirs
        for fname in sorted(files):
            fp = cur_path / fname
            if fp.is_symlink():
                try:
                    if not fp.resolve(strict=False).is_relative_to(resolved_root):
                        continue
                except OSError:
                    continue
            try:
                st = fp.stat()
            except OSError:
                continue
            total_size += st.st_size
            if st.st_mtime_ns > latest_mtime:
                latest_mtime = st.st_mtime_ns
            file_count += 1
    return total_size, latest_mtime, file_count


class ShareRegistry:
    """Maps shared local files/directories to opaque random file_ids with --watch refresh."""

    def __init__(self, paths: list[Path] | None = None) -> None:
        self._lock = threading.Lock()
        self._entries: dict[str, ShareEntry] = {}
        self._order: list[str] = []
        for p in paths or []:
            self.add_path(p)

    def add_path(self, path: Path) -> ShareEntry:
        resolved = path.expanduser().resolve(strict=False)
        if not resolved.exists():
            raise FileNotFoundError(f"共享路径不存在：{path}")
        is_dir = resolved.is_dir()
        base_name = resolved.name or ("folder" if is_dir else "file")
        display_name = f"{base_name}.zip" if is_dir and not base_name.lower().endswith(".zip") else base_name
        is_apk = (not is_dir) and base_name.lower().endswith(".apk")
        file_id = secrets.token_urlsafe(12)

        entry = ShareEntry(
            file_id=file_id,
            path=resolved,
            display_name=display_name,
            is_dir=is_dir,
            is_apk=is_apk,
        )
        self._populate_entry(entry, initial=True)
        with self._lock:
            self._entries[file_id] = entry
            self._order.append(file_id)
        return entry

    def _populate_entry(self, entry: ShareEntry, *, initial: bool = False) -> bool:
        """Refresh entry metadata and SHA-256 (only recomputed when mtime/size changes)."""
        with entry._lock:
            if not entry.path.exists():
                changed = not entry.missing
                entry.missing = True
                return changed
            if entry.is_dir:
                total_size, latest_mtime, file_count = _scan_dir_summary(entry.path)
                changed = (
                    entry.missing
                    or total_size != entry.size
                    or latest_mtime != entry.mtime_ns
                    or file_count != entry.file_count
                )
                entry.missing = False
                entry.size = total_size
                entry.mtime_ns = latest_mtime
                entry.file_count = file_count
                entry.sha256 = ""
                if changed and not initial:
                    entry.version_seq += 1
                return changed

            try:
                st = entry.path.stat()
            except OSError:
                changed = not entry.missing
                entry.missing = True
                return changed

            need_hash = initial or entry.missing or st.st_mtime_ns != entry.mtime_ns or st.st_size != entry.size
            if not need_hash:
                return False

            try:
                digest = compute_sha256_file(entry.path)
            except OSError:
                changed = not entry.missing
                entry.missing = True
                return changed

            changed = (
                entry.missing
                or st.st_mtime_ns != entry.mtime_ns
                or st.st_size != entry.size
                or digest != entry.sha256
            )
            entry.missing = False
            entry.size = st.st_size
            entry.mtime_ns = st.st_mtime_ns
            entry.sha256 = digest
            if changed and not initial:
                entry.version_seq += 1
            return changed

    def get(self, file_id: str) -> ShareEntry | None:
        with self._lock:
            return self._entries.get(file_id)

    def refresh_entry(self, file_id: str) -> bool:
        entry = self.get(file_id)
        if entry is None:
            return False
        return self._populate_entry(entry, initial=False)

    def refresh_all(self) -> list[ShareEntry]:
        with self._lock:
            entries = [self._entries[fid] for fid in self._order]
        updated: list[ShareEntry] = []
        for entry in entries:
            if self._populate_entry(entry, initial=False):
                updated.append(entry)
        return updated

    def increment_download(self, file_id: str) -> None:
        entry = self.get(file_id)
        if entry is not None:
            with entry._lock:
                entry.download_count += 1

    def total_downloads(self) -> int:
        with self._lock:
            entries = list(self._entries.values())
        return sum(e.download_count for e in entries)

    def list_mobile(self) -> list[dict[str, object]]:
        with self._lock:
            entries = [self._entries[fid] for fid in self._order]
        return [e.to_mobile_dict() for e in entries]


class _NonSeekableCallbackWriter(io.RawIOBase):
    """Adapter presenting a write callback as a non-seekable writable stream for ZipFile."""

    def __init__(self, write_fn: Callable[[bytes], None]) -> None:
        self._write_fn = write_fn
        self.total_written = 0

    def writable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return False

    def write(self, b: bytes | bytearray | memoryview) -> int:  # type: ignore[override]
        data = bytes(b)
        if data:
            self._write_fn(data)
            self.total_written += len(data)
        return len(data)

    def tell(self) -> int:
        return self.total_written


def stream_directory_zip(root_dir: Path, write_fn: Callable[[bytes], None]) -> int:
    """Stream a directory as a valid ZIP archive directly into write_fn with zero temp files."""
    resolved_root = root_dir.resolve(strict=False)
    sink = _NonSeekableCallbackWriter(write_fn)
    with zipfile.ZipFile(sink, mode="w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
        for cur_root, dirs, files in os.walk(resolved_root, followlinks=False):
            cur_path = Path(cur_root)
            safe_dirs: list[str] = []
            for d in sorted(dirs):
                dp = cur_path / d
                if dp.is_symlink():
                    try:
                        if not dp.resolve(strict=False).is_relative_to(resolved_root):
                            continue
                    except OSError:
                        continue
                safe_dirs.append(d)
            dirs[:] = safe_dirs

            for fname in sorted(files):
                fp = cur_path / fname
                if fp.is_symlink():
                    try:
                        if not fp.resolve(strict=False).is_relative_to(resolved_root):
                            continue
                    except OSError:
                        continue
                try:
                    resolved_fp = fp.resolve(strict=True)
                    if not resolved_fp.is_relative_to(resolved_root):
                        continue
                    rel = fp.relative_to(resolved_root).as_posix()
                    st = resolved_fp.stat()
                except OSError:
                    continue

                dt = datetime.fromtimestamp(st.st_mtime)
                date_time = (
                    max(1980, dt.year),
                    dt.month,
                    dt.day,
                    dt.hour,
                    dt.minute,
                    dt.second,
                )
                zinfo = zipfile.ZipInfo(filename=rel, date_time=date_time)
                zinfo.compress_type = zipfile.ZIP_DEFLATED
                zinfo.external_attr = (st.st_mode & 0xFFFF) << 16
                with resolved_fp.open("rb") as src, zf.open(zinfo, mode="w") as dst:
                    while True:
                        chunk = src.read(CHUNK_SIZE)
                        if not chunk:
                            break
                        dst.write(chunk)
    return sink.total_written


class ClipboardStore:
    """Thread-safe pure in-memory session clipboard (never written to disk)."""

    def __init__(self, *, max_bytes: int = 65536, max_items: int = 100) -> None:
        self.max_bytes = max(1, int(max_bytes))
        self.max_items = max(1, int(max_items))
        self._lock = threading.Lock()
        self._items: deque[dict[str, object]] = deque(maxlen=self.max_items)

    def add(self, text: str, *, source: str) -> dict[str, object]:
        if not isinstance(text, str):
            raise ValueError("剪贴板内容必须为文本")
        encoded = text.encode("utf-8")
        if not encoded:
            raise ValueError("剪贴板内容不能为空")
        if len(encoded) > self.max_bytes:
            raise QuotaExceededError(f"单条剪贴板文本超过上限（{self.max_bytes} 字节）")
        item: dict[str, object] = {
            "id": secrets.token_urlsafe(8),
            "text": text,
            "source": "pc" if source == "pc" else "phone",
            "size_bytes": len(encoded),
            "created_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        }
        with self._lock:
            self._items.appendleft(item)
        return dict(item)

    def list_items(self) -> list[dict[str, object]]:
        with self._lock:
            return [dict(item) for item in self._items]

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
