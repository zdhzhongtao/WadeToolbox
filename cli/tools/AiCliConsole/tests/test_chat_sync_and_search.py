"""Unit tests for chat incremental sync, FTS5 search, filters, exclusions, and source invariance."""

from __future__ import annotations

import hashlib
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "chat"
sys.path.insert(0, str(ROOT / "src"))

from aicli.chat.search import get_stats, list_failures, search_messages
from aicli.chat.sync import sync_chat_index
from aicli.paths import get_paths


def _file_fingerprint(path: Path) -> tuple[str, int, int]:
    st = path.stat()
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return digest, st.st_size, st.st_mtime_ns


class TestChatSyncAndSearch(unittest.TestCase):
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

        # Claude main session + ignored tool-results/ + ignored subagents/
        cc_dir = self.paths.claude_projects / "demo"
        cc_dir.mkdir(parents=True, exist_ok=True)
        self.cc_file = cc_dir / "cc-sess-0001.jsonl"
        shutil.copy2(FIXTURES / "claude_chat.jsonl", self.cc_file)

        tr_dir = cc_dir / "tool-results"
        tr_dir.mkdir(parents=True, exist_ok=True)
        (tr_dir / "big.jsonl").write_text(
            '{"type":"user","sessionId":"tr-skip","timestamp":"2026-12-20T01:00:00Z","message":{"role":"user","content":"IGNORED_TOOL_RESULTS_DIR"}}\n',
            encoding="utf-8",
        )
        sub_dir = cc_dir / "subagents"
        sub_dir.mkdir(parents=True, exist_ok=True)
        (sub_dir / "sub.jsonl").write_text(
            '{"type":"user","sessionId":"sub-skip","timestamp":"2026-12-20T01:00:00Z","message":{"role":"user","content":"IGNORED_SUBAGENT_DIR"}}\n',
            encoding="utf-8",
        )

        # Codex session
        cx_dir = self.paths.codex_sessions / "2026" / "12" / "21"
        cx_dir.mkdir(parents=True, exist_ok=True)
        self.cx_file = cx_dir / "rollout-2026-12-21-demo.jsonl"
        shutil.copy2(FIXTURES / "codex_chat.jsonl", self.cx_file)

        # Kimi main + skipped subagent
        km_sess = self.paths.kimi_sessions / "ws_demo" / "km-sess-0001"
        km_main = km_sess / "agents" / "main"
        km_sub = km_sess / "agents" / "sub1"
        km_main.mkdir(parents=True, exist_ok=True)
        km_sub.mkdir(parents=True, exist_ok=True)
        shutil.copy2(FIXTURES / "kimi_state.json", km_sess / "state.json")
        self.km_file = km_main / "wire.jsonl"
        shutil.copy2(FIXTURES / "kimi_wire.jsonl", self.km_file)
        (km_sub / "wire.jsonl").write_text(
            '{"type":"context.append_message","message":{"role":"user","content":[{"type":"text","text":"IGNORED_KIMI_SUBAGENT"}]},"time":1766286010000}\n',
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        for k, v in self.old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def test_full_incremental_modify_delete_and_source_invariance(self) -> None:
        before_fps = {
            str(p): _file_fingerprint(p) for p in (self.cc_file, self.cx_file, self.km_file)
        }

        res1 = sync_chat_index(self.paths, full=True)
        self.assertTrue(res1["ok"])
        self.assertEqual(res1["added"], 3)
        self.assertEqual(res1["updated"], 0)
        self.assertEqual(res1["failed"], 0)
        self.assertEqual(res1["malformed_lines"], 1)

        # Second incremental run skips all 3 unchanged files
        res2 = sync_chat_index(self.paths)
        self.assertEqual(res2["added"], 0)
        self.assertEqual(res2["updated"], 0)
        self.assertEqual(res2["unchanged"], 3)

        # Verify source files untouched (hash + size + mtime_ns)
        for p_str, fp in before_fps.items():
            self.assertEqual(_file_fingerprint(Path(p_str)), fp)

        # Verify index log exists and contains NO message正文
        log_text = self.paths.chat_log_path.read_text(encoding="utf-8")
        self.assertNotIn("Dataverse 提交失败", log_text)
        self.assertNotIn("PowerAutomate", log_text)
        self.assertNotIn("sk-abcdef", log_text)

        # Modify Codex file -> only 1 updated, 2 unchanged
        with self.cx_file.open("a", encoding="utf-8") as fh:
            fh.write(
                '{"timestamp":"2026-12-21T02:05:00.000Z","type":"response_item","payload":{"type":"message","role":"user","content":[{"type":"input_text","text":"补充关键词 MODIFIED_TOKEN_XYZ"}]}}\n'
            )
        res3 = sync_chat_index(self.paths)
        self.assertEqual(res3["updated"], 1)
        self.assertEqual(res3["unchanged"], 2)
        srch_mod = search_messages(self.paths, query="MODIFIED_TOKEN_XYZ")
        self.assertEqual(srch_mod["count"], 1)
        self.assertEqual(srch_mod["results"][0]["tool"], "codex")

        # Delete Kimi file -> removed from index
        self.km_file.unlink()
        res4 = sync_chat_index(self.paths)
        self.assertEqual(res4["deleted"], 1)
        stats = get_stats(self.paths)
        self.assertEqual(stats["session_count"], 2)
        self.assertEqual(stats["by_tool"]["kimi"], 0)

    def test_search_cjk_english_phrase_negation_filters_and_exclusions(self) -> None:
        sync_chat_index(self.paths, full=True)

        # Ignored dirs/subagents absent
        for marker in ("IGNORED_TOOL_RESULTS_DIR", "IGNORED_SUBAGENT_DIR", "IGNORED_KIMI_SUBAGENT"):
            self.assertEqual(search_messages(self.paths, query=marker)["count"], 0)

        # CJK bigram search
        r_cjk = search_messages(self.paths, query="提交失败")
        self.assertEqual(r_cjk["count"], 1)
        self.assertEqual(r_cjk["results"][0]["tool"], "claude")
        self.assertEqual(r_cjk["results"][0]["project"], "Carlsberg")
        # Plain UUID preserved, sk- key masked!
        self.assertIn("12345678-1234-1234-1234-123456789abc", r_cjk["results"][0]["snippet"])

        # CamelCase / snake_case subword search
        self.assertEqual(search_messages(self.paths, query="getUserProfile")["count"], 1)
        self.assertEqual(search_messages(self.paths, query="profile")["count"], 1)
        self.assertEqual(search_messages(self.paths, query="retry_policy")["count"], 1)
        self.assertEqual(search_messages(self.paths, query="policy")["count"], 1)

        # Phrase & negation & filters
        r_phrase = search_messages(self.paths, query='"Access Denied"')
        self.assertEqual(r_phrase["count"], 1)
        r_neg = search_messages(self.paths, query="Dataverse -提交失败")
        self.assertEqual(r_neg["count"], 0)
        r_role = search_messages(self.paths, query="确认完成", role="assistant")
        self.assertEqual(r_role["count"], 1)
        self.assertEqual(search_messages(self.paths, query="确认完成", role="user")["count"], 0)
        r_tool = search_messages(self.paths, query="配置", tool="kimi")
        self.assertEqual(r_tool["count"], 1)
        r_path = search_messages(self.paths, query="配置", path_substr="Carlsberg")
        self.assertEqual(r_path["count"], 1)
        # Punctuation safety (must not throw FTS5 syntax error)
        r_punct = search_messages(self.paths, query='(test: "unclosed')
        self.assertTrue(r_punct["ok"])

        # Exclude rule in config.toml [chat]
        self.paths.appdata_dir.mkdir(parents=True, exist_ok=True)
        self.paths.config_path.write_text(
            '[chat]\nexclude_projects = ["Angel"]\n',
            encoding="utf-8",
        )
        res_ex = sync_chat_index(self.paths, full=True)
        self.assertEqual(res_ex["added"], 2)
        self.assertEqual(res_ex["skipped"], 1)
        fails = list_failures(self.paths)
        self.assertTrue(any("excluded_project:Angel" in f["reason"] for f in fails["failures"]))


if __name__ == "__main__":
    unittest.main()
