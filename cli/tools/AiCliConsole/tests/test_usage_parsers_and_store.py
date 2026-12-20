import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
sys.path.insert(0, str(ROOT / "src"))

from aicli.paths import get_paths
from aicli.usage import resolve_project
from aicli.usage.pricetable import set_model_price, load_price_table
from aicli.usage.store import UsageStore


class TestUsageParsersAndStore(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.old_env = {
            k: os.environ.get(k)
            for k in ("AICLI_HOME", "AICLI_APPDATA_DIR", "AICLI_LOCALAPPDATA_DIR")
        }
        os.environ["AICLI_HOME"] = str(self.root / "home")
        os.environ["AICLI_APPDATA_DIR"] = str(self.root / "appdata")
        os.environ["AICLI_LOCALAPPDATA_DIR"] = str(self.root / "localappdata")
        self.paths = get_paths()

        # Populate isolated fixture logs
        cc_dir = self.paths.claude_projects / "demo"
        cc_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(FIXTURES / "claude_session.jsonl", cc_dir / "sess-cc-0001.jsonl")

        cx_dir = self.paths.codex_sessions / "2026" / "08" / "03"
        cx_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(FIXTURES / "codex_rollout.jsonl", cx_dir / "rollout-2026-08-03-demo.jsonl")

        km_sess_dir = self.paths.kimi_sessions / "wd_demo" / "session_kimi-0001"
        km_wire_dir = km_sess_dir / "agents" / "main"
        km_wire_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(FIXTURES / "kimi_state.json", km_sess_dir / "state.json")
        shutil.copy2(FIXTURES / "kimi_wire.jsonl", km_wire_dir / "wire.jsonl")

    def tearDown(self) -> None:
        for k, v in self.old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def test_project_mapping(self) -> None:
        self.assertEqual(resolve_project(r"C:\1A.Work\Carlsberg.BCM.BattleCapManagement\Code\BCM"), "Carlsberg.BCM")
        self.assertEqual(resolve_project(r"C:\1A.Work\Carlsberg\Code\demo"), "Carlsberg")
        self.assertEqual(resolve_project(r"C:\1A.Work\Tool.Code\WadeToolbox\cli\tools\AiCliConsole"), "Tool.Code")
        self.assertEqual(resolve_project(r"D:\Random\Unknown"), "其他")

    def test_sync_dedup_exact_totals_and_privacy(self) -> None:
        with UsageStore(self.paths.usage_db_path) as store:
            st1 = store.sync(self.paths)
            self.assertEqual(st1.files_scanned, 3)
            # Unrecognized: claude has 2 (bad json + corrupted usage), codex has 1 (bad info), kimi has 1 (invalid usage)
            self.assertEqual(st1.unrecognized_lines_total, 4)

            by_tool = {r["key"]: r for r in store.query_summary(group_by="tool")["rows"]}

            # Claude: msg-cc-001 deduplicated (25850, 521, 0, 100) + msg-cc-002 (1278, 370, 26368, 0)
            cc = by_tool["claude"]
            self.assertEqual(cc["events"], 2)
            self.assertEqual(cc["input_tokens"], 25850 + 1278)
            self.assertEqual(cc["output_tokens"], 521 + 370)
            self.assertEqual(cc["cache_read_tokens"], 26368)
            self.assertEqual(cc["cache_write_tokens"], 100)

            # Codex: deduped duplicate total_token_usage; input_tokens subtracts cached_input_tokens!
            # Event 1: raw_in=13473, cached=4608 -> non_cached=8865, out=2942
            # Event 2: raw_in=16458, cached=13440 -> non_cached=3018, out=69
            cx = by_tool["codex"]
            self.assertEqual(cx["events"], 2)
            self.assertEqual(cx["input_tokens"], 8865 + 3018)
            self.assertEqual(cx["cache_read_tokens"], 4608 + 13440)
            self.assertEqual(cx["output_tokens"], 2942 + 69)
            self.assertEqual(cx["total_tokens"], 16415 + 16527)

            # Kimi: 3 valid usage.record events (2 turn + 1 session)
            km = by_tool["kimi"]
            self.assertEqual(km["events"], 3)
            self.assertEqual(km["input_tokens"], 9046 + 313 + 1257)
            self.assertEqual(km["output_tokens"], 47 + 216 + 2199)
            self.assertEqual(km["cache_read_tokens"], 12288 + 22784 + 206208)
            self.assertEqual(km["cache_write_tokens"], 16)

            # Second sync skips all unchanged files and yields identical numbers
            sum1 = store.query_summary(group_by="model")
            st2 = store.sync(self.paths)
            self.assertEqual(st2.files_scanned, 0)
            self.assertEqual(st2.files_skipped, 3)
            sum2 = store.query_summary(group_by="model")
            self.assertEqual(sum1, sum2)

            # Privacy: no prompt/title marker stored anywhere in SQLite
            raw_db = sqlite3.connect(str(self.paths.usage_db_path))
            try:
                rows = raw_db.execute("SELECT * FROM usage_events").fetchall()
                blob = json.dumps(rows, ensure_ascii=False)
                self.assertNotIn("[REDACTED]", blob)
                self.assertNotIn("lastPrompt", blob)
            finally:
                raw_db.close()

    def test_incremental_append_partial_line_and_truncation(self) -> None:
        cc_file = self.paths.claude_projects / "demo" / "sess-cc-0001.jsonl"
        with UsageStore(self.paths.usage_db_path) as store:
            store.sync(self.paths)
            # Append a genuinely truncated JSON line without trailing newline -> must not parse yet
            full_line = '{"type":"assistant","sessionId":"sess-cc-0001","cwd":"C:\\\\1A.Work\\\\Tool.Code","timestamp":"2026-12-19T01:00:00.000Z","message":{"id":"msg-cc-003","model":"deepseek-flash","usage":{"input_tokens":100,"cache_creation_input_tokens":0,"cache_read_input_tokens":50,"output_tokens":20}}}'
            partial = full_line[:-8]
            with cc_file.open("a", encoding="utf-8") as fh:
                fh.write(partial)
            store.sync(self.paths)
            cc_before = {r["key"]: r for r in store.query_summary(group_by="tool")["rows"]}["claude"]
            self.assertEqual(cc_before["events"], 2)

            # Complete the line with remaining bytes + '\n' -> incremental read picks up msg-cc-003
            with cc_file.open("a", encoding="utf-8") as fh:
                fh.write(full_line[-8:] + "\n")
            store.sync(self.paths)
            cc_after = {r["key"]: r for r in store.query_summary(group_by="tool")["rows"]}["claude"]
            self.assertEqual(cc_after["events"], 3)
            self.assertEqual(cc_after["output_tokens"], 521 + 370 + 20)

            # Truncate file -> triggers full rescan
            single = '{"type":"assistant","sessionId":"sess-cc-0001","cwd":"C:\\\\1A.Work\\\\Tool.Code","timestamp":"2026-12-19T02:00:00.000Z","message":{"id":"msg-cc-999","model":"deepseek-flash","usage":{"input_tokens":10,"cache_creation_input_tokens":0,"cache_read_input_tokens":0,"output_tokens":5}}}\n'
            cc_file.write_text(single, encoding="utf-8")
            st_reset = store.sync(self.paths)
            self.assertEqual(st_reset.files_reset, 1)
            cc_trunc = {r["key"]: r for r in store.query_summary(group_by="tool")["rows"]}["claude"]
            self.assertEqual(cc_trunc["events"], 1)
            self.assertEqual(cc_trunc["total_tokens"], 15)

    def test_rebuild_only_selected_tool_keeps_other_tools(self) -> None:
        with UsageStore(self.paths.usage_db_path) as store:
            store.sync(self.paths)
            before = {r["key"]: r for r in store.query_summary(group_by="tool")["rows"]}
            self.assertEqual(set(before), {"claude", "codex", "kimi"})
            stats = store.sync(self.paths, tools=("claude",), rebuild=True)
            self.assertEqual(stats.files_scanned, 1)
            after = {r["key"]: r for r in store.query_summary(group_by="tool")["rows"]}
            self.assertEqual(after["codex"], before["codex"])
            self.assertEqual(after["kimi"], before["kimi"])
            self.assertEqual(after["claude"]["events"], before["claude"]["events"])

    def test_cli_usage_tool_rebuild_preserves_other_tools(self) -> None:
        import contextlib
        import io
        from aicli.cli import main

        with UsageStore(self.paths.usage_db_path) as store:
            store.sync(self.paths)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main(["usage", "--tool", "claude", "--rebuild", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out.getvalue())
        self.assertEqual([r["key"] for r in payload["rows"]], ["claude"])
        conn = sqlite3.connect(str(self.paths.usage_db_path))
        try:
            by_tool = dict(conn.execute("SELECT tool, COUNT(*) FROM usage_events GROUP BY tool").fetchall())
        finally:
            conn.close()
        self.assertEqual(by_tool.get("claude"), 2)
        self.assertEqual(by_tool.get("codex"), 2)
        self.assertEqual(by_tool.get("kimi"), 3)

    def test_rewritten_file_with_same_size_is_rescanned(self) -> None:
        cc_dir = self.paths.claude_projects / "demo"
        for old in cc_dir.glob("*.jsonl"):
            old.unlink()
        cc_file = cc_dir / "sess-rewrite.jsonl"
        line_a = (
            '{"type":"assistant","sessionId":"sess-rw","cwd":"C:////1A.Work////Tool.Code",'
            '"timestamp":"2026-12-19T03:00:00.000Z","message":{"id":"msg-rw-1","model":"model-a1",'
            '"usage":{"input_tokens":10,"cache_creation_input_tokens":0,"cache_read_input_tokens":0,"output_tokens":5}}}\n'
        )
        line_b = (
            line_a.replace("msg-rw-1", "msg-rw-2")
            .replace("model-a1", "model-b2")
            .replace('"input_tokens":10', '"input_tokens":40')
        )
        self.assertEqual(len(line_a), len(line_b))
        cc_file.write_text(line_a, encoding="utf-8")
        with UsageStore(self.paths.usage_db_path) as store:
            store.sync(self.paths, tools=("claude",))
            s1 = store.query_summary(group_by="model", tool_filter="claude")
            self.assertEqual(s1["totals"]["events"], 1)
            self.assertEqual(s1["rows"][0]["key"], "model-a1")
            self.assertEqual(s1["totals"]["total_tokens"], 15)

            # Same-size rewrite with different content: stale events must be dropped
            cc_file.write_text(line_b, encoding="utf-8")
            st = store.sync(self.paths, tools=("claude",))
            self.assertEqual(st.files_reset, 1)
            s2 = store.query_summary(group_by="model", tool_filter="claude")
            self.assertEqual(s2["totals"]["events"], 1)
            self.assertEqual(s2["rows"][0]["key"], "model-b2")
            self.assertEqual(s2["totals"]["total_tokens"], 45)

    def test_deleted_log_file_removes_cached_events_and_state(self) -> None:
        cx_file = self.paths.codex_sessions / "2026" / "08" / "03" / "rollout-2026-08-03-demo.jsonl"
        with UsageStore(self.paths.usage_db_path) as store:
            store.sync(self.paths)
            before = {r["key"]: r for r in store.query_summary(group_by="tool")["rows"]}
            self.assertIn("codex", before)
            cx_file.unlink()
            st = store.sync(self.paths)
            self.assertEqual(st.files_removed, 1)
            after = {r["key"]: r for r in store.query_summary(group_by="tool")["rows"]}
            self.assertNotIn("codex", after)
            self.assertIn("claude", after)
            self.assertIn("kimi", after)
            r1 = store.conn.execute("SELECT COUNT(*) FROM file_state WHERE source_file = ?", (str(cx_file),)).fetchone()
            self.assertEqual(int(r1[0]), 0)
            r2 = store.conn.execute("SELECT COUNT(*) FROM usage_events WHERE source_file = ?", (str(cx_file),)).fetchone()
            self.assertEqual(int(r2[0]), 0)


if __name__ == "__main__":
    unittest.main()
