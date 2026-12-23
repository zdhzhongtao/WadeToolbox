"""Unit tests for Claude Code, Codex, and Kimi Code chat session parsers."""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "chat"
sys.path.insert(0, str(ROOT / "src"))

from aicli.chat.parsers import (
    parse_claude_session,
    parse_codex_session,
    parse_kimi_session,
)
from aicli.chat.parsers.common import TRUNCATION_SUFFIX


class TestChatParsers(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_claude_pure_tool_result_skipped_and_sticky_cwd(self) -> None:
        p = self.dir / "cc.jsonl"
        shutil.copy2(FIXTURES / "claude_chat.jsonl", p)

        parsed = parse_claude_session(p, include_thinking=False, include_subagents=False)
        self.assertEqual(parsed.session.session_id, "cc-sess-0001")
        self.assertEqual(parsed.session.cwd, r"C:\1A.Work\Carlsberg\Code\demo")
        self.assertEqual(parsed.session.project, "Carlsberg")
        self.assertEqual(parsed.session.git_branch, "main")
        self.assertEqual(parsed.session.model, "deepseek-flash")
        self.assertEqual(parsed.malformed_lines, 1)
        # Pure tool_result user row must NOT open a new turn -> strictly 2 turns!
        self.assertEqual(parsed.session.turn_count, 2)
        blob = "\n".join(m.text for m in parsed.messages)
        self.assertNotIn("TOOL_RESULT_MARKER_CLAUDE", blob)
        self.assertNotIn("ANOTHER_TOOL_RESULT_ONLY", blob)
        self.assertNotIn("SECRET_THINKING_MARKER_CLAUDE", blob)
        self.assertNotIn("SIDECHAIN_MARKER_CLAUDE", blob)
        self.assertIn("getUserProfile", blob)
        self.assertIn("user_role_id", blob)

        # Opt-in thinking and subagents
        parsed_opt = parse_claude_session(p, include_thinking=True, include_subagents=True)
        blob_opt = "\n".join(m.text for m in parsed_opt.messages)
        self.assertIn("SECRET_THINKING_MARKER_CLAUDE", blob_opt)
        self.assertIn("SIDECHAIN_MARKER_CLAUDE", blob_opt)

    def test_codex_dedup_event_msg_and_skip_developer_reasoning(self) -> None:
        p = self.dir / "rollout-demo.jsonl"
        shutil.copy2(FIXTURES / "codex_chat.jsonl", p)

        parsed = parse_codex_session(p, include_thinking=False)
        self.assertEqual(parsed.session.session_id, "cx-sess-0001")
        self.assertEqual(parsed.session.project, "Tool.Code")
        self.assertEqual(parsed.session.model, "gpt-5-codex")
        self.assertEqual(parsed.session.git_branch, "feat/chat")
        # Duplicate event_msg user_message/agent_message must NOT duplicate turns or replies
        self.assertEqual(parsed.session.turn_count, 1)
        self.assertEqual([m.role for m in parsed.messages], ["user", "assistant"])
        blob = "\n".join(m.text for m in parsed.messages)
        self.assertNotIn("DEVELOPER_SYSTEM_MARKER", blob)
        self.assertNotIn("CODEX_REASONING_MARKER", blob)
        self.assertNotIn("FUNCTION_CALL_MARKER", blob)
        self.assertNotIn("FUNCTION_OUTPUT_MARKER", blob)

        # Thinking opt-in captures reasoning
        parsed_t = parse_codex_session(p, include_thinking=True)
        self.assertIn("CODEX_REASONING_MARKER", "\n".join(m.text for m in parsed_t.messages))

    def test_codex_event_msg_fallback_when_no_response_item(self) -> None:
        p = self.dir / "rollout-fallback.jsonl"
        p.write_text(
            "\n".join([
                '{"timestamp":"2026-12-21T03:00:00Z","type":"session_meta","payload":{"id":"cx-fb","cwd":"C:\\\\1A.Work\\\\Tool.Code"}}',
                '{"timestamp":"2026-12-21T03:00:01Z","type":"event_msg","payload":{"type":"user_message","message":"Fallback user question"}}',
                '{"timestamp":"2026-12-21T03:00:02Z","type":"event_msg","payload":{"type":"agent_message","message":"Fallback assistant answer"}}',
            ]) + "\n",
            encoding="utf-8",
        )
        parsed = parse_codex_session(p)
        self.assertEqual(parsed.session.turn_count, 1)
        self.assertEqual(len(parsed.messages), 2)
        self.assertEqual(parsed.messages[0].text, "Fallback user question")
        self.assertEqual(parsed.messages[1].text, "Fallback assistant answer")

    def test_kimi_stream_concat_dedup_and_state_privacy(self) -> None:
        sess_dir = self.dir / "ws_demo" / "s1"
        wire_dir = sess_dir / "agents" / "main"
        wire_dir.mkdir(parents=True)
        shutil.copy2(FIXTURES / "kimi_state.json", sess_dir / "state.json")
        shutil.copy2(FIXTURES / "kimi_wire.jsonl", wire_dir / "wire.jsonl")

        parsed = parse_kimi_session(wire_dir / "wire.jsonl", include_thinking=False)
        self.assertEqual(parsed.session.session_id, "km-sess-0001")
        self.assertEqual(parsed.session.project, "Angel")
        self.assertEqual(parsed.session.model, "kimi-k2.5")
        self.assertEqual(parsed.session.turn_count, 1)
        # Streamed chunks concatenated into ONE assistant reply, and duplicate full message deduped
        self.assertEqual([m.role for m in parsed.messages], ["user", "assistant"])
        self.assertEqual(
            parsed.messages[1].text,
            "建议先检查 retry_policy 配置，并避免大批量同步查询。",
        )
        blob = "\n".join(m.text for m in parsed.messages)
        for forbidden in (
            "DO_NOT_READ_LAST_PROMPT_MARKER",
            "DO_NOT_READ_TITLE_MARKER",
            "SYSTEM_PROMPT_MARKER_KIMI",
            "KIMI_THINKING_MARKER",
            "TOOL_CALL_MARKER_KIMI",
            "TOOL_RESULT_MARKER_KIMI",
        ):
            self.assertNotIn(forbidden, blob)

        parsed_t = parse_kimi_session(wire_dir / "wire.jsonl", include_thinking=True)
        self.assertIn("KIMI_THINKING_MARKER", "\n".join(m.text for m in parsed_t.messages))

    def test_trailing_partial_line_and_truncation_cap(self) -> None:
        p = self.dir / "partial.jsonl"
        line1 = '{"type":"user","sessionId":"p1","timestamp":"2026-12-21T04:00:00Z","message":{"role":"user","content":"' + ("A" * 120) + '"}}\n'
        partial = '{"type":"assistant","sessionId":"p1","timestamp":"2026-12-21T04:00:01Z","message":{"role":"assistant","content":[{"type":"text","text":"incomp'
        p.write_text(line1 + partial, encoding="utf-8")

        parsed = parse_claude_session(p, max_message_chars=50)
        self.assertEqual(parsed.malformed_lines, 0)
        self.assertEqual(len(parsed.messages), 1)
        self.assertTrue(parsed.messages[0].truncated)
        self.assertTrue(parsed.messages[0].text.endswith(TRUNCATION_SUFFIX))
        self.assertEqual(len(parsed.messages[0].text), 50 + len(TRUNCATION_SUFFIX))


if __name__ == "__main__":
    unittest.main()
