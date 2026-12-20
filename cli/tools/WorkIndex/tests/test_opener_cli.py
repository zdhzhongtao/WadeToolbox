from __future__ import annotations

import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from workindex.cli import main as cli_main
from workindex.config import Config
from workindex.index import run_index
from workindex.opener import OpenerError, build_obsidian_uri, open_search_result
from workindex.search import search_index


class TestOpenerAndCli(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_obj = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp_obj.name)
        self.cfg_dir = self.base / "cfg"
        self.data_dir = self.base / "data"
        self.root = self.base / "work"
        self.vault_note = self.root / "Tools.Document" / "PersonalNote" / "_wiz" / "01" / "超时 & 排查 #1.md"
        self.vault_note.parent.mkdir(parents=True)
        self.vault_note.write_text("# 超时\n内容关键词 翡翠排查\n", encoding="utf-8")

        self.other_note = self.root / "Carlsberg" / "README.md"
        self.other_note.parent.mkdir(parents=True)
        self.other_note.write_text("# Carlsberg\n内容关键词 琥珀排查\n", encoding="utf-8")

        self.fake_mdviewer = self.base / "MdViewer.exe"
        self.fake_mdviewer.write_bytes(b"")

        self.env_patch = mock.patch.dict(
            os.environ,
            {
                "WORKINDEX_CONFIG_DIR": str(self.cfg_dir),
                "WORKINDEX_DATA_DIR": str(self.data_dir),
                "NO_COLOR": "1",
            },
        )
        self.env_patch.start()

        self.cfg = Config(root=str(self.root), mdviewer_path=str(self.fake_mdviewer))
        self.db_path = self.data_dir / "index.db"
        self.log_path = self.data_dir / "logs" / "index.log"
        self.last_path = self.data_dir / "last.json"

    def tearDown(self) -> None:
        self.env_patch.stop()
        self.tmp_obj.cleanup()

    def test_build_obsidian_uri(self) -> None:
        vault_root = self.root / "Tools.Document" / "PersonalNote"
        uri = build_obsidian_uri(str(self.vault_note), vault_root, "PersonalNote")
        self.assertTrue(uri.startswith("obsidian://open?vault=PersonalNote&file=_wiz/01/"))
        self.assertNotIn(" ", uri)
        self.assertNotIn("&", uri.split("file=", 1)[1])
        self.assertNotIn("#", uri)

        with self.assertRaises(OpenerError):
            build_obsidian_uri(str(self.other_note), vault_root, "PersonalNote")

    def test_open_modes_and_stale_guard(self) -> None:
        run_index(self.cfg, full=True, db_path=self.db_path, log_path=self.log_path)
        search_index(self.cfg, "翡翠排查", db_path=self.db_path, last_path=self.last_path)

        with mock.patch("workindex.opener.subprocess.Popen") as popen_mock:
            out = open_search_result(self.cfg, 1, last_path=self.last_path)
            self.assertEqual(out.mode, "mdviewer")
            popen_mock.assert_called_once()
            cmd_args = popen_mock.call_args.args[0]
            self.assertEqual(cmd_args[0], str(self.fake_mdviewer))
            self.assertEqual(cmd_args[1], str(self.vault_note))

        with mock.patch("workindex.opener._launch_with_default") as start_mock:
            out_obs = open_search_result(self.cfg, 1, obsidian=True, last_path=self.last_path)
            self.assertEqual(out_obs.mode, "obsidian")
            self.assertTrue(out_obs.target.startswith("obsidian://open?vault=PersonalNote&file="))
            start_mock.assert_called_once_with(out_obs.target)

        with mock.patch("workindex.opener._launch_with_default") as start_mock:
            out_def = open_search_result(self.cfg, 1, use_default=True, last_path=self.last_path)
            self.assertEqual(out_def.mode, "default")
            start_mock.assert_called_once_with(str(self.vault_note))

        # Fallback when MdViewer is absent
        cfg_no_mdv = Config(root=str(self.root), mdviewer_path=str(self.base / "missing.exe"))
        with (
            mock.patch("workindex.opener.default_mdviewer_path", return_value=""),
            mock.patch("workindex.opener.shutil.which", return_value=None),
            mock.patch("workindex.opener._launch_with_default") as start_mock,
        ):
            out_fb = open_search_result(cfg_no_mdv, 1, last_path=self.last_path)
            self.assertEqual(out_fb.mode, "default_fallback")
            start_mock.assert_called_once_with(str(self.vault_note))

        # Modify file -> open MUST refuse with stale message
        self.vault_note.write_text("# 超时\n已改内容\n", encoding="utf-8")
        with self.assertRaises(OpenerError) as ctx:
            open_search_result(self.cfg, 1, last_path=self.last_path)
        self.assertIn("索引已过期", str(ctx.exception))

    def test_cli_end_to_end_json(self) -> None:
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            rc = cli_main(["init", "--root", str(self.root)])
        self.assertEqual(rc, 0)
        self.assertTrue((self.cfg_dir / "config.toml").is_file())

        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            rc = cli_main(["index", "--full", "--json"])
        self.assertEqual(rc, 0)
        idx_data = json.loads(buf.getvalue())
        self.assertEqual(idx_data["added"], 2)

        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            rc = cli_main(["search", "琥珀排查", "--json"])
        self.assertEqual(rc, 0)
        srch_data = json.loads(buf.getvalue())
        self.assertEqual(srch_data["total_matched"], 1)
        self.assertEqual(srch_data["results"][0]["line"], 2)

        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            rc = cli_main(["stats", "--json"])
        self.assertEqual(rc, 0)
        stats_data = json.loads(buf.getvalue())
        self.assertEqual(stats_data["doc_count"], 2)

        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            rc = cli_main(["failures", "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(buf.getvalue()), [])

    def test_corrupt_index_db_returns_friendly_error(self) -> None:
        with mock.patch("sys.stdout", io.StringIO()):
            self.assertEqual(cli_main(["init", "--root", str(self.root)]), 0)
        run_index(self.cfg, full=True, db_path=self.db_path, log_path=self.log_path)
        for suffix in ("-wal", "-shm"):
            side = Path(f"{self.db_path}{suffix}")
            if side.exists():
                side.unlink()
        self.db_path.write_bytes(b"NOT A SQLITE DATABASE" * 100)

        err = io.StringIO()
        with mock.patch("sys.stderr", err):
            rc = cli_main(["search", "排查"])
        self.assertEqual(rc, 1)
        msg = err.getvalue()
        self.assertIn("索引库访问失败", msg)
        self.assertIn("wi index --full", msg)
        self.assertNotIn("Traceback", msg)

        err2 = io.StringIO()
        with mock.patch("sys.stderr", err2):
            rc2 = cli_main(["stats"])
        self.assertEqual(rc2, 1)
        self.assertNotIn("Traceback", err2.getvalue())

        # 损坏后 --full 用临时库重建并原子替换，应能自愈
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            rc3 = cli_main(["index", "--full", "--json"])
        self.assertEqual(rc3, 0)
        self.assertEqual(json.loads(buf.getvalue())["added"], 2)

    def test_symlink_skipped_counted_separately(self) -> None:
        link = self.root / "Carlsberg" / "linked.md"
        try:
            os.symlink(self.other_note, link)
        except (OSError, NotImplementedError):
            self.skipTest("当前环境无创建符号链接权限")
        summary = run_index(self.cfg, full=True, db_path=self.db_path, log_path=self.log_path)
        self.assertEqual(summary.skipped_symlinks, 1)
        self.assertEqual(summary.added, 2)

    def test_opener_rejects_path_outside_index_root(self) -> None:
        outside = self.base / "outside.md"
        outside.write_text("# out\n", encoding="utf-8")
        st = outside.stat()
        self.last_path.parent.mkdir(parents=True, exist_ok=True)
        self.last_path.write_text(
            json.dumps(
                {
                    "results": [
                        {
                            "path": "outside.md",
                            "abs_path": str(outside),
                            "size": st.st_size,
                            "mtime_ns": st.st_mtime_ns,
                            "stale": False,
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        with self.assertRaises(OpenerError) as ctx:
            open_search_result(self.cfg, 1, use_default=True, last_path=self.last_path)
        self.assertIn("不在索引根目录内", str(ctx.exception))
        with mock.patch("workindex.opener._launch_with_default") as launch_mock:
            with self.assertRaises(OpenerError):
                open_search_result(self.cfg, 1, last_path=self.last_path)
            launch_mock.assert_not_called()
        with mock.patch("workindex.opener.subprocess.Popen") as popen_mock:
            with self.assertRaises(OpenerError):
                open_search_result(self.cfg, 1, last_path=self.last_path)
            popen_mock.assert_not_called()

    def test_init_config_atomic_and_cleans_temp_on_failure(self) -> None:
        from workindex import config as config_module

        cfg_path = self.cfg_dir / "config.toml"
        with mock.patch.object(config_module.os, "replace", side_effect=OSError("disk full")):
            with mock.patch("sys.stderr", io.StringIO()):
                rc = cli_main(["init", "--root", str(self.root)])
        self.assertEqual(rc, 1)
        self.assertFalse(cfg_path.exists())
        self.assertEqual(list(self.cfg_dir.glob("config.toml.*.tmp")), [])

        with mock.patch("sys.stdout", io.StringIO()):
            rc2 = cli_main(["init", "--root", str(self.root)])
        self.assertEqual(rc2, 0)
        self.assertTrue(cfg_path.is_file())


if __name__ == "__main__":
    unittest.main()
