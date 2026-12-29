"""DupScan scanner unit tests (all writes happen in a temporary directory)."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from dupscan.scanner import scan  # noqa: E402

DUP_CONTENT = b"shared-content-for-duplicate-test-1234567890"
UNIQUE_CONTENT = b"this file is one of a kind"
OTHER_CONTENT = b"different binary body"


class ScannerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "sub").mkdir()
        files = {
            self.root / "a.txt": DUP_CONTENT,
            self.root / "b.txt": DUP_CONTENT,
            self.root / "sub" / "c.txt": DUP_CONTENT,
            self.root / "unique.txt": UNIQUE_CONTENT,
            self.root / "other.bin": OTHER_CONTENT,
            self.root / "empty.log": b"",
        }
        for path, content in files.items():
            path.write_bytes(content)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_groups_identical_files_only(self) -> None:
        result = scan(self.root)
        self.assertEqual(result.scanned_files, 5)
        self.assertEqual(result.skipped_empty, 1)
        self.assertEqual(result.duplicate_groups, 1)

        group = result.groups[0]
        self.assertEqual(group.file_count, 3)
        self.assertEqual(group.size, len(DUP_CONTENT))
        self.assertEqual(group.wasted_bytes, len(DUP_CONTENT) * 2)
        rels = {record.rel_path for record in group.files}
        self.assertEqual(rels, {"a.txt", "b.txt", "sub/c.txt"})
        self.assertTrue(group.digest)

    def test_exclude_directory(self) -> None:
        result = scan(self.root, exclude=["sub"])
        self.assertEqual(result.duplicate_groups, 1)
        self.assertEqual(result.groups[0].file_count, 2)

    def test_extension_filter(self) -> None:
        result = scan(self.root, extensions=[".txt"])
        rels = {record.rel_path for group in result.groups for record in group.files}
        self.assertNotIn("other.bin", rels)
        self.assertEqual(result.groups[0].file_count, 3)

    def test_non_recursive(self) -> None:
        result = scan(self.root, recursive=False)
        self.assertEqual(result.groups[0].file_count, 2)

    def test_symlink_is_skipped(self) -> None:
        link = self.root / "link.txt"
        try:
            os.symlink(self.root / "a.txt", link)
        except OSError:
            self.skipTest("symlink unsupported on this platform")
        result = scan(self.root)
        self.assertEqual(result.skipped_symlinks, 1)
        self.assertEqual(result.groups[0].file_count, 3)

    def test_no_duplicates_yields_empty_result(self) -> None:
        fresh = self.root / "fresh"
        fresh.mkdir()
        (fresh / "x.txt").write_bytes(b"alpha")
        (fresh / "y.txt").write_bytes(b"beta")
        result = scan(fresh)
        self.assertEqual(result.duplicate_groups, 0)
        self.assertEqual(result.duplicate_files, 0)
        self.assertEqual(result.wasted_bytes, 0)


if __name__ == "__main__":
    unittest.main()
