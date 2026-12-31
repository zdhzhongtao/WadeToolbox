"""Storage security tests: sanitization, containment, atomic .tmp cleanup, quotas, ZIP, APK watch."""

from __future__ import annotations

import hashlib
import io
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from deskdrop.storage import (
    APK_MIME_TYPE,
    ClipboardStore,
    IncompleteUploadError,
    QuotaExceededError,
    SecurityError,
    ShareRegistry,
    UploadReceiver,
    assert_within_dir,
    guess_mime_type,
    resolve_unique_target,
    sanitize_filename,
    stream_directory_zip,
)


class _BrokenStream:
    """Stream that emits partial bytes then stops before Content-Length."""

    def __init__(self, data: bytes) -> None:
        self._bio = io.BytesIO(data)

    def read(self, size: int = -1) -> bytes:
        return self._bio.read(size)


class TestStorageSecurity(unittest.TestCase):
    def test_sanitize_filename_edge_cases(self) -> None:
        self.assertEqual(sanitize_filename("../../evil.exe"), "evil.exe")
        self.assertEqual(sanitize_filename(r"..\..\..\Windows\System32\cmd.exe"), "cmd.exe")
        self.assertEqual(sanitize_filename("CON"), "_CON")
        self.assertEqual(sanitize_filename("con.txt"), "_con.txt")
        self.assertEqual(sanitize_filename("PRN.log"), "_PRN.log")
        self.assertEqual(sanitize_filename("AUX"), "_AUX")
        self.assertEqual(sanitize_filename("NUL.tar.gz"), "_NUL.tar.gz")
        self.assertEqual(sanitize_filename("COM1.bin"), "_COM1.bin")
        self.assertEqual(sanitize_filename("LPT9.dat"), "_LPT9.dat")
        self.assertEqual(sanitize_filename("bad\x00\x07name\r\n.jpg"), "badname.jpg")
        self.assertEqual(sanitize_filename("...  "), "file")
        self.assertEqual(sanitize_filename("hello..world.png"), "hello_world.png")

        long_name = "a" * 260 + ".mp4"
        cleaned = sanitize_filename(long_name, max_len=120)
        self.assertLessEqual(len(cleaned), 120)
        self.assertTrue(cleaned.endswith(".mp4"))

    def test_assert_within_dir_blocks_escape(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "recv"
            base.mkdir()
            with self.assertRaises(SecurityError):
                assert_within_dir(base / ".." / "escape.txt", base)
            with self.assertRaises(SecurityError):
                assert_within_dir(base, base)
            safe = assert_within_dir(base / "ok.txt", base)
            self.assertTrue(safe.is_relative_to(base.resolve()))

    def test_duplicate_auto_rename_and_zero_byte_upload(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            recv = Path(tmp) / "recv"
            p1 = resolve_unique_target(recv, "photo.jpg")
            p1.write_bytes(b"first")
            p2 = resolve_unique_target(recv, "photo.jpg")
            self.assertEqual(p2.name, "photo (1).jpg")
            p2.write_bytes(b"second")
            p3 = resolve_unique_target(recv, "photo.jpg")
            self.assertEqual(p3.name, "photo (2).jpg")

            ur = UploadReceiver(recv, max_file_bytes=1024 * 1024, max_session_bytes=2 * 1024 * 1024)
            rec = ur.receive_stream("empty.txt", io.BytesIO(b""), expected_length=0, client_ip="192.168.1.9")
            self.assertEqual(rec.size, 0)
            self.assertEqual(rec.sha256, hashlib.sha256(b"").hexdigest())
            self.assertTrue(rec.saved_path.is_file())
            self.assertNotIn("saved_path", rec.to_public_dict())

    def test_interrupted_upload_and_quota_cleanup_tmp(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            recv = Path(tmp) / "recv"
            ur = UploadReceiver(recv, max_file_bytes=1024, max_session_bytes=1500)

            with self.assertRaises(IncompleteUploadError):
                ur.receive_stream("partial.bin", _BrokenStream(b"abc"), expected_length=100, client_ip="127.0.0.1")
            self.assertEqual(list(recv.glob(".deskdrop-tmp-*")), [])
            self.assertEqual(list(recv.glob("partial.bin")), [])

            with self.assertRaises(QuotaExceededError):
                ur.receive_stream("huge.bin", io.BytesIO(b"x" * 2048), expected_length=2048, client_ip="127.0.0.1")
            self.assertEqual(list(recv.glob(".deskdrop-tmp-*")), [])

            # Session quota check across two uploads
            ur.receive_stream("a.bin", io.BytesIO(b"x" * 900), expected_length=900, client_ip="127.0.0.1")
            with self.assertRaises(QuotaExceededError):
                ur.receive_stream("b.bin", io.BytesIO(b"y" * 700), expected_length=700, client_ip="127.0.0.1")
            self.assertEqual(list(recv.glob(".deskdrop-tmp-*")), [])

    def test_multipart_stream_upload(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            recv = Path(tmp) / "recv"
            ur = UploadReceiver(recv, max_file_bytes=1024 * 1024, max_session_bytes=2 * 1024 * 1024)
            boundary = "----DeskDropTestBoundary7MA4YWxkTrZu0gW"
            payload1 = b"RAW-PHOTO-BYTES-" * 5000
            payload2 = "中文文件内容".encode("utf-8")
            body = (
                f"--{boundary}\r\n"
                'Content-Disposition: form-data; name="note"\r\n\r\nhello\r\n'
                f"--{boundary}\r\n"
                'Content-Disposition: form-data; name="files"; filename="../../CON.jpg"\r\n'
                "Content-Type: image/jpeg\r\n\r\n"
            ).encode("utf-8") + payload1 + (
                f"\r\n--{boundary}\r\n"
                "Content-Disposition: form-data; name=\"files\"; filename*=UTF-8''%E6%B5%8B%E8%AF%95.txt\r\n"
                "Content-Type: text/plain\r\n\r\n"
            ).encode("utf-8") + payload2 + f"\r\n--{boundary}--\r\n".encode("utf-8")

            saved = ur.receive_multipart_stream(
                io.BytesIO(body),
                content_type=f"multipart/form-data; boundary={boundary}",
                content_length=len(body),
                client_ip="192.168.1.5",
            )
            self.assertEqual(len(saved), 2)
            self.assertEqual(saved[0].name, "_CON.jpg")
            self.assertEqual(saved[0].saved_path.read_bytes(), payload1)
            self.assertEqual(saved[1].name, "测试.txt")
            self.assertEqual(saved[1].saved_path.read_bytes(), payload2)
            self.assertEqual(list(recv.glob(".deskdrop-tmp-*")), [])

    def test_streaming_directory_zip_and_opaque_apk_watch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "delivery"
            sub = folder / "sub"
            sub.mkdir(parents=True)
            (folder / "a.txt").write_text("alpha", encoding="utf-8")
            (sub / "b.bin").write_bytes(b"\x00\x01\x02" * 1000)

            outside = root / "secret.txt"
            outside.write_text("do-not-leak", encoding="utf-8")
            symlink_path = folder / "escape_link.txt"
            try:
                os.symlink(outside, symlink_path)
                symlink_created = True
            except OSError:
                symlink_created = False

            chunks: list[bytes] = []
            total = stream_directory_zip(folder, chunks.append)
            self.assertGreater(total, 0)
            with zipfile.ZipFile(io.BytesIO(b"".join(chunks)), "r") as zf:
                self.assertIsNone(zf.testzip())
                names = set(zf.namelist())
                self.assertIn("a.txt", names)
                self.assertIn("sub/b.bin", names)
                if symlink_created:
                    self.assertNotIn("escape_link.txt", names)
                self.assertEqual(zf.read("a.txt"), b"alpha")

            # APK opaque mapping + --watch version increment
            apk = root / "app-debug.apk"
            apk.write_bytes(b"PK\x03\x04apk-v1")
            reg = ShareRegistry([apk, folder])
            items = reg.list_mobile()
            self.assertEqual(len(items), 2)
            apk_item = items[0]
            self.assertTrue(apk_item["is_apk"])
            self.assertEqual(apk_item["mime"], APK_MIME_TYPE)
            self.assertEqual(guess_mime_type("demo.APK"), APK_MIME_TYPE)
            self.assertEqual(apk_item["version_seq"], 1)
            # Zero local path exposure
            for it in items:
                self.assertNotIn(str(root), str(it))
                self.assertNotIn("path", it)

            # Mutate APK and verify watch detects new version and hash
            apk.write_bytes(b"PK\x03\x04apk-v2-rebuilt!")
            changed = reg.refresh_all()
            self.assertTrue(any(e.file_id == apk_item["id"] for e in changed))
            updated = reg.get(str(apk_item["id"]))
            assert updated is not None
            self.assertEqual(updated.version_seq, 2)
            self.assertEqual(updated.sha256, hashlib.sha256(b"PK\x03\x04apk-v2-rebuilt!").hexdigest())

    def test_clipboard_memory_limits(self) -> None:
        clip = ClipboardStore(max_bytes=32, max_items=2)
        clip.add("one", source="pc")
        clip.add("two", source="phone")
        clip.add("three", source="pc")
        items = clip.list_items()
        self.assertEqual([i["text"] for i in items], ["three", "two"])
        with self.assertRaises(QuotaExceededError):
            clip.add("x" * 33, source="phone")
        clip.clear()
        self.assertEqual(clip.list_items(), [])


if __name__ == "__main__":
    unittest.main()
