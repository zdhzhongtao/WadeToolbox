"""Integration and unit tests for WorkIndex SnapView OCR support."""

from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

TOOL_SRC = Path(__file__).resolve().parents[1] / "src"
if str(TOOL_SRC) not in sys.path:
    sys.path.insert(0, str(TOOL_SRC))

from workindex import cli, config, index, ocr, opener, scanner, search

FAKE_SNAPVIEW_CODE = r'''
import json, os, sys, time
from pathlib import Path

def log(obj):
    lp = os.environ.get("FAKE_SV_LOG", "").strip()
    if lp:
        p = Path(lp)
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps(obj, ensure_ascii=False) + "\n")

def cfg():
    cp = os.environ.get("FAKE_SV_CFG", "").strip()
    return json.loads(Path(cp).read_text(encoding="utf-8")) if cp and Path(cp).is_file() else {}

def main():
    args = sys.argv[1:]
    b = cfg()
    log({"argv": args})
    if not args or args[0] != "ocr":
        sys.stderr.write("bad cmd\n")
        return 2
    if "--list-languages" in args:
        sl = float(b.get("probe_sleep", 0.0) or 0.0)
        if sl > 0:
            time.sleep(sl)
        if b.get("probe_error_code"):
            print(json.dumps({"ok": False, "engineVersion": b.get("engine_version", "0.0.10"), "languages": [], "error_code": b["probe_error_code"], "message": b.get("probe_message", "err")}, ensure_ascii=False), flush=True)
            return 2
        print(json.dumps({"ok": True, "engineVersion": b.get("engine_version", "0.0.10"), "languages": [{"tag": "zh-Hans-CN", "displayName": "Chinese"}, {"tag": "en-US", "displayName": "English"}]}, ensure_ascii=False), flush=True)
        return 0
    if "--paths-file" in args:
        raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
        paths = [ln.strip() for ln in raw.splitlines() if ln.strip()]
        log({"batch_paths": paths})
        bs = float(b.get("batch_sleep", 0.0) or 0.0)
        if bs > 0:
            time.sleep(bs)
        by_name = b.get("by_name") or {}
        ok_n = fail_n = 0
        for p in paths:
            name = Path(p).name
            entry = by_name.get(name) or {}
            if entry.get("error_code"):
                fail_n += 1
                print(json.dumps({"ok": False, "path": p, "error_code": entry["error_code"], "message": entry.get("message", "fail")}, ensure_ascii=False), flush=True)
                continue
            if entry.get("no_text"):
                lines = []
                text = ""
            else:
                raw_lines = entry.get("lines") or [f"默认文字 {name}"]
                lines = [{"text": ln, "x": 10, "y": 10 + i * 24, "w": 200, "h": 20} for i, ln in enumerate(raw_lines)]
                text = "\n".join(raw_lines)
            ok_n += 1
            print(json.dumps({"ok": True, "path": p, "width": 800, "height": 400, "lang": "zh-Hans-CN", "engineVersion": b.get("engine_version", "0.0.10"), "lines": lines, "text": text}, ensure_ascii=False), flush=True)
        print(json.dumps({"type": "summary", "total": len(paths), "ok": ok_n, "failed": fail_n}), flush=True)
        return 1 if fail_n else 0
    return 2

if __name__ == "__main__":
    raise SystemExit(main())
'''


def _sha_mtime(p: Path) -> tuple[str, int]:
    return hashlib.sha256(p.read_bytes()).hexdigest(), int(p.stat().st_mtime_ns)


def _batch_calls(log_file: Path) -> list[list[str]]:
    if not log_file.is_file():
        return []
    out: list[list[str]] = []
    for ln in log_file.read_text(encoding="utf-8").splitlines():
        obj = json.loads(ln)
        if "batch_paths" in obj:
            out.append(obj["batch_paths"])
    return out


class TestWorkIndexOcr(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.stub = self.root / "fake_snapview.py"
        self.stub.write_text(FAKE_SNAPVIEW_CODE, encoding="utf-8")
        self.stub_cfg = self.root / "sv_cfg.json"
        self.stub_log = self.root / "sv_log.jsonl"
        self.cfg_dir = self.root / "cfg"
        self.data_dir = self.root / "data"
        self.work_dir = self.root / "work"
        self.work_dir.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _env(self) -> dict[str, str]:
        return {
            "WORKINDEX_CONFIG_DIR": str(self.cfg_dir),
            "WORKINDEX_DATA_DIR": str(self.data_dir),
            "SNAPVIEW_EXE": str(self.stub),
            "FAKE_SV_CFG": str(self.stub_cfg),
            "FAKE_SV_LOG": str(self.stub_log),
        }

    def _run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        out_buf = io.StringIO()
        err_buf = io.StringIO()
        with (
            mock.patch.dict(os.environ, self._env(), clear=False),
            mock.patch.object(sys, "stdout", out_buf),
            mock.patch.object(sys, "stderr", err_buf),
        ):
            rc = cli.main(argv)
        return rc, out_buf.getvalue(), err_buf.getvalue()

    def test_discovery_version_guard_and_timeout_kill(self) -> None:
        fake_exe = self.root / "SnapView.exe"
        fake_exe.write_bytes(b"MZ")
        with (
            mock.patch("workindex.ocr.read_pe_file_version", return_value=(0, 0, 9, 0)),
            mock.patch("workindex.ocr.subprocess.Popen") as popen_mock,
        ):
            with self.assertRaises(ocr.SnapViewError) as ctx:
                ocr.probe_engine(fake_exe, probe_timeout=5)
            self.assertEqual(ctx.exception.error_code, "version_too_old")
            popen_mock.assert_not_called()

        self.stub_cfg.write_text(json.dumps({"probe_sleep": 15.0}), encoding="utf-8")
        started = time.monotonic()
        with mock.patch.dict(os.environ, self._env(), clear=False):
            with self.assertRaises(ocr.SnapViewError) as ctx:
                ocr.probe_engine(self.stub, probe_timeout=1)
        self.assertEqual(ctx.exception.error_code, "probe_timeout")
        self.assertLess(time.monotonic() - started, 6.0)

        self.stub_cfg.write_text(json.dumps({"probe_error_code": "no_language_pack"}), encoding="utf-8")
        with mock.patch.dict(os.environ, self._env(), clear=False):
            with self.assertRaises(ocr.SnapViewError) as ctx:
                ocr.probe_engine(self.stub, probe_timeout=5)
        self.assertIn("光学字符识别", ctx.exception.message)

    def test_ocr_include_prefix_scoping(self) -> None:
        note_img_dir = self.work_dir / "Tools.Document" / "PersonalNote" / "assets"
        note_img_dir.mkdir(parents=True)
        (note_img_dir / "in_vault.png").write_bytes(b"PNG1")
        repo_dir = self.work_dir / "Tool.Code" / "Repo"
        repo_dir.mkdir(parents=True)
        (repo_dir / "icon.png").write_bytes(b"PNG2")
        (repo_dir / "big.png").write_bytes(b"x" * 2048)

        cfg = config.Config(root=str(self.work_dir), ocr_max_file_bytes=1024)
        res = scanner.scan_directory(cfg, workers=1)
        self.assertEqual([Path(c.abs_path).name for c in res.image_candidates], ["in_vault.png"])

        cfg_all = config.Config(root=str(self.work_dir), ocr_include_prefixes=[], ocr_max_file_bytes=1024)
        res_all = scanner.scan_directory(cfg_all, workers=1)
        self.assertEqual(sorted(Path(c.abs_path).name for c in res_all.image_candidates), ["icon.png", "in_vault.png"])
        self.assertEqual([Path(f.rel_path).name for f in res_all.image_failures], ["big.png"])

    def test_unified_index_search_ask_cache_export_and_open(self) -> None:
        vault = self.work_dir / "Tools.Document" / "PersonalNote" / "fcp"
        vault.mkdir(parents=True)
        md_file = vault / "db_issue.md"
        md_file.write_text("# 关账报错\n数据库连接超时排查记录。\n", encoding="utf-8")
        shot_img = vault / "error_shot.png"
        shot_img.write_bytes(b"PNG_ERROR_1")
        blank_img = vault / "blank.png"
        blank_img.write_bytes(b"PNG_BLANK")
        bad_img = vault / "bad.jpg"
        bad_img.write_bytes(b"BAD_JPG")

        before_shots = {p: _sha_mtime(p) for p in (shot_img, blank_img, bad_img)}

        self.stub_cfg.write_text(
            json.dumps(
                {
                    "engine_version": "0.0.10",
                    "by_name": {
                        "error_shot.png": {"lines": ["系统告警：数据库连接超时", "Error: SqlTimeoutException"]},
                        "blank.png": {"no_text": True},
                        "bad.jpg": {"error_code": "decode_failed", "message": "损坏图片"},
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        # 1. init & first index
        rc, _, err = self._run_cli(["init", "--root", str(self.work_dir)])
        self.assertEqual(rc, 0, err)
        rc, out, err = self._run_cli(["index", "--json"])
        self.assertEqual(rc, 0, err)
        s1 = json.loads(out)
        self.assertEqual(s1["ocr_candidates"], 3)
        self.assertEqual(s1["ocr_called"], 3)
        self.assertEqual(s1["ocr_ok"], 1)
        self.assertEqual(s1["ocr_no_text"], 1)
        self.assertEqual(s1["ocr_failed"], 1)

        # Source images strictly untouched
        for p, snap in before_shots.items():
            self.assertEqual(_sha_mtime(p), snap)

        # 2. Unified search hits BOTH .md and .png!
        rc, out, err = self._run_cli(["search", "数据库连接", "--vault", "--json"])
        self.assertEqual(rc, 0, err)
        sr = json.loads(out)
        self.assertEqual(sr["total_matched"], 2)
        exts = sorted(r["ext"] for r in sr["results"])
        self.assertEqual(exts, [".md", ".png"])

        # Filter to OCR images only
        rc, out, err = self._run_cli(["search", "数据库连接", "--source", "ocr", "--json"])
        self.assertEqual(rc, 0, err)
        sr_ocr = json.loads(out)
        self.assertEqual(sr_ocr["total_matched"], 1)
        self.assertEqual(sr_ocr["results"][0]["ext"], ".png")
        self.assertIn("数据库", sr_ocr["results"][0]["snippet"])

        # `wi ask` also returns OCR image cleanly using seeded line cache
        rc, out, err = self._run_cli(["ask", "数据库连接超时", "--source", "ocr", "--json"])
        self.assertEqual(rc, 0, err)
        ask_res = json.loads(out)
        self.assertGreaterEqual(len(ask_res["results"]), 1)
        self.assertEqual(ask_res["results"][0]["ext"], ".png")

        # 3. `wi ocr show 1`
        rc, out, err = self._run_cli(["ocr", "show", "1", "--json"])
        self.assertEqual(rc, 0, err)
        shown = json.loads(out)
        self.assertEqual(len(shown["lines"]), 2)
        self.assertEqual(shown["lines"][0]["text"], "系统告警：数据库连接超时")

        # 4. `wi open 1` uses SnapView for image hits
        fake_sv_exe = self.root / "SnapView.exe"
        fake_sv_exe.write_bytes(b"MZ")
        with (
            mock.patch.dict(os.environ, {**self._env(), "SNAPVIEW_EXE": str(fake_sv_exe)}, clear=False),
            mock.patch("workindex.opener._launch_mdviewer") as launch_mock,
        ):
            outcome = opener.open_search_result(config.load_config(), 1)
        self.assertEqual(outcome.mode, "snapview")
        launch_mock.assert_called_once_with(str(fake_sv_exe), str(shot_img))

        # 5. `wi ocr export --vault` generates grouped Markdown summary (zero re-OCR)
        self.stub_log.unlink(missing_ok=True)
        export_md = self.root / "ocr_summary.md"
        rc, out, err = self._run_cli(["ocr", "export", "--vault", "--out", str(export_md), "--json"])
        self.assertEqual(rc, 0, err)
        exp = json.loads(out)
        self.assertEqual(exp["image_count"], 1)
        self.assertTrue(export_md.is_file())
        md_text = export_md.read_text(encoding="utf-8")
        self.assertIn("error_shot.png", md_text)
        self.assertIn("系统告警：数据库连接超时", md_text)
        self.assertEqual(_batch_calls(self.stub_log), [])

        # 6. Incremental cache: ok & no_text hit cache; only failed bad.jpg retried
        self.stub_log.unlink(missing_ok=True)
        rc, out, err = self._run_cli(["index", "--json"])
        self.assertEqual(rc, 0, err)
        s2 = json.loads(out)
        self.assertEqual(s2["ocr_cache_hits"], 2)
        self.assertEqual(s2["ocr_called"], 1)
        self.assertEqual([Path(p).name for p in _batch_calls(self.stub_log)[0]], ["bad.jpg"])

        # 7. Fix bad.jpg -> next run 0 OCR calls; --retry-no-text retries blank.png; --full reuses cache!
        self.stub_cfg.write_text(
            json.dumps(
                {
                    "engine_version": "0.0.10",
                    "by_name": {
                        "error_shot.png": {"lines": ["系统告警：数据库连接超时", "Error: SqlTimeoutException"]},
                        "blank.png": {"no_text": True},
                        "bad.jpg": {"lines": ["恢复成功 订单异常"]},
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        rc, out, err = self._run_cli(["index", "--json"])
        self.assertEqual(rc, 0, err)
        self.stub_log.unlink(missing_ok=True)
        rc, out, err = self._run_cli(["index", "--json"])
        self.assertEqual(rc, 0, err)
        s_zero = json.loads(out)
        self.assertEqual(s_zero["ocr_called"], 0)
        self.assertEqual(s_zero["ocr_cache_hits"], 3)
        self.assertEqual(_batch_calls(self.stub_log), [])

        # --full still hits OCR cache with 0 SnapView calls!
        self.stub_log.unlink(missing_ok=True)
        rc, out, err = self._run_cli(["index", "--full", "--json"])
        self.assertEqual(rc, 0, err)
        s_full = json.loads(out)
        self.assertEqual(s_full["ocr_called"], 0)
        self.assertEqual(s_full["ocr_cache_hits"], 3)
        self.assertEqual(_batch_calls(self.stub_log), [])

        # --retry-no-text retries blank.png only
        self.stub_log.unlink(missing_ok=True)
        rc, out, err = self._run_cli(["index", "--retry-no-text", "--json"])
        self.assertEqual(rc, 0, err)
        self.assertEqual([Path(p).name for p in _batch_calls(self.stub_log)[0]], ["blank.png"])

        # 8. Clear OCR cache leaves .md doc and source images intact
        rc, out, err = self._run_cli(["ocr", "cache", "--clear", "--json"])
        self.assertEqual(rc, 0, err)
        cleared = json.loads(out)
        self.assertEqual(cleared["removed_entries"], 3)
        rc, out, err = self._run_cli(["search", "数据库连接", "--json"])
        self.assertEqual(rc, 0, err)
        after_clear = json.loads(out)
        self.assertEqual(after_clear["total_matched"], 1)
        self.assertEqual(after_clear["results"][0]["ext"], ".md")
        self.assertTrue(shot_img.is_file())


if __name__ == "__main__":
    unittest.main()
