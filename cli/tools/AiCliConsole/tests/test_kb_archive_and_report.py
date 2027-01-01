"""Tests for phase-1 AI knowledge base: archive scan/save, ledger dedupe, jot, weekly report, WebUI view."""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "chat"
sys.path.insert(0, str(ROOT / "src"))

from aicli.chat.sync import sync_chat_index
from aicli.cli import main as cli_main
from aicli.kb import build_archive_view, build_report, load_ledger, load_sessions, resolve_vault
from aicli.paths import get_paths


def _write_claude_jsonl(path: Path, session_id: str, cwd: str, turns: list[tuple[str, str, list[str]]]) -> None:
    lines: list[dict] = [{"type": "mode", "sessionId": session_id}]
    for idx, (user_text, assistant_text, tools) in enumerate(turns, start=1):
        ts_user = f"2026-12-2{idx}T01:00:00.000Z"
        ts_asst = f"2026-12-2{idx}T01:00:10.000Z"
        lines.append(
            {
                "type": "user",
                "sessionId": session_id,
                "cwd": cwd,
                "timestamp": ts_user,
                "message": {"role": "user", "content": user_text},
            }
        )
        content: list[dict] = []
        for t_idx, tool_name in enumerate(tools):
            content.append(
                {
                    "type": "tool_use",
                    "id": f"call_{idx}_{t_idx}",
                    "name": tool_name,
                    "input": {"command": "echo hi"},
                }
            )
        content.append({"type": "text", "text": assistant_text})
        lines.append(
            {
                "type": "assistant",
                "sessionId": session_id,
                "timestamp": ts_asst,
                "message": {"role": "assistant", "model": "test-model", "content": content},
            }
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in lines) + "\n", encoding="utf-8")


class TestKbArchiveAndReport(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.old_env = {
            k: os.environ.get(k)
            for k in ("AICLI_HOME", "AICLI_APPDATA_DIR", "AICLI_LOCALAPPDATA_DIR", "AICLI_KB_VAULT")
        }
        os.environ["AICLI_HOME"] = str(self.root / "home")
        os.environ["AICLI_APPDATA_DIR"] = str(self.root / "appdata")
        os.environ["AICLI_LOCALAPPDATA_DIR"] = str(self.root / "localappdata")
        os.environ["AICLI_KB_VAULT"] = str(self.root / "PersonalNote" / "_ai")
        self.paths = get_paths()
        self.vault = resolve_vault(self.paths)

        cc_root = self.paths.claude_projects / "demo"
        cc_root.mkdir(parents=True, exist_ok=True)
        self.rich_file = cc_root / "rich-0001.jsonl"
        _write_claude_jsonl(
            self.rich_file,
            "rich-0001",
            r"C:\1A.Work\Carlsberg\Code\demo",
            [
                (
                    "Power Automate Flow 不执行，报错 401 Unauthorized，帮我排查一下 trigger 的连接配置",
                    "先看 Flow 的运行历史，确认 trigger 这一步有没有拿到请求。401 Unauthorized 一般不是流程里的表达式问题，"
                    "而是 trigger 使用的连接器连接中凭据过期、被禁用，或者所用账号已经失去对目标站点的访问权限。"
                    "请到 Power Automate 的「连接」页面检查该连接的状态，再到对应环境里确认连接绑定的账号仍有权限读取列表；"
                    "如果连接显示正常，再对比运行历史里 trigger 的输出，看请求头里的 Authorization 是否为空、请求地址是否指向了正确的环境。"
                    "把这两处结果发我，我再判断是重新连接、重建 trigger，还是需要管理员放开连接策略。",
                    ["Bash"],
                ),
                (
                    "检查了，仍然 failed，异常提示 timeout，是不是环境变量配置有问题？",
                    "连接状态正常的话，下一步看是不是自定义连接器里的环境变量没有生效。timeout 通常说明请求打不到目标服务："
                    "先确认自定义连接器定义里的 host 和环境变量名是否一致，再看环境中该变量的当前值是否指向正确地址（注意别选成沙箱或测试地址）。"
                    "另外检查网关和防火墙是否放行，以及连接是否被管理员策略禁用。把环境变量的值和运行历史里的请求地址对一下，"
                    "如果确实写错，改成正确地址后重新保存连接，再到 Flow 里刷新一次 trigger 即可。",
                    ["Read"],
                ),
                (
                    "修复后又报错吗？给我一个验证的命令",
                    "已修复，附验证命令和检查步骤：\n```powershell\nGet-FlowRun -EnvironmentId $envId -FlowName 'Dyn_HistoricalDemand'\n```\n"
                    "执行后看最近一次运行的 trigger 输出：如果 status 为 Succeeded 且请求头里带上了新凭据，说明修复完成；"
                    "如果仍然失败，把运行 ID 和时间点发我，我继续往下看动作层里的表达式。",
                    ["Bash", "Read"],
                ),
                (
                    "确认解决，把可以复用的排查方案整理一下",
                    "根因已解决，workaround 已记录。可复用的排查方案：1）先看运行历史定位是 trigger 还是动作层；"
                    "2）401 优先查连接凭据和账号权限；3）timeout 优先查环境变量配置、自定义连接器 host 和网关放行；"
                    "4）修改配置后重新保存连接，并跑一次最小验证。以后遇到同类报错按这个顺序走，不要一开始就改流程里的表达式。",
                    [],
                ),
            ],
        )
        self.plain_file = cc_root / "plain-0001.jsonl"
        _write_claude_jsonl(
            self.plain_file,
            "plain-0001",
            r"C:\1A.Work\Carlsberg\Code\demo",
            [("你好，介绍下自己", "你好，我是本地助手。", [])],
        )

    def tearDown(self) -> None:
        for k, v in self.old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def _run_cli(self, argv: list[str], *, stdin_text: str | None = None) -> tuple[int, str, str]:
        out_buf, err_buf = io.StringIO(), io.StringIO()
        old_stdin = sys.stdin
        if stdin_text is not None:
            sys.stdin = io.StringIO(stdin_text)
        try:
            with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
                code = cli_main(argv)
        finally:
            sys.stdin = old_stdin
        return code, out_buf.getvalue(), err_buf.getvalue()

    def _inbox_md(self) -> list[Path]:
        inbox = self.vault / "01-收件箱"
        return sorted(inbox.glob("*.md")) if inbox.exists() else []

    def test_recommendation_is_topic_agnostic(self) -> None:
        """设计方案类会话不含任何排障词，也必须能拿到推荐（打分不再只认排障）。"""
        design_file = self.paths.claude_projects / "demo" / "design-0001.jsonl"
        _write_claude_jsonl(
            design_file,
            "design-0001",
            r"C:\1A.Work\Carlsberg\Code\demo",
            [
                (
                    "帮我设计一下预提单自动生成模块的整体架构方案，先给结构，不写代码",
                    "建议先按四层来设计：接入层负责接收单据事件，编排层负责校验预提规则，计算层产出分录，写入层对接目标表。"
                    "模块之间只通过明确的输入输出约定通信，避免跨层直接读写。第一阶段先把编排层的流程和配置抽出来，"
                    "让规则可以按环境切换；第二阶段再补充计算层的缓存与批量写入。这样拆分后每一层都能单独验证，后续换实现时影响面也可控。"
                    "另外建议先约定好每层的输入输出结构和配置开关，编排层不直接依赖计算层内部实现，避免测试和上线互相牵制，迁移时可按层逐步替换。",
                    ["Read"],
                ),
                (
                    "这几个候选方案的取舍怎么评估？要不要按环境拆成两套配置？",
                    "方案 A 简单，所有逻辑放一个模块里，前期快，但规则一多就难维护；方案 B 按层拆分，前期多写几层接口约定，"
                    "好处是每层可以独立测试、独立演进。评估的重点是规则变化频率和团队并行度：如果规则每月都改，建议选方案 B；"
                    "只是临时用一次，方案 A 足够。环境拆分建议做，把环境相关的配置抽到独立文件里，流程代码里不再写死地址和开关，"
                    "这样测试与生产可以使用同一套流程，只替换配置。评估时建议同时列出每层的负责人、交付物和验收方式，"
                    "把取舍写进方案文档里，后续复盘时能直接对照。\n```text\n配置结构：\n  env/\n    test.json\n    prod.json\n  flow/编排.py\n  rule/规则.json\n```",
                    ["Read", "Bash"],
                ),
                (
                    "好，按推荐的方案落地，给我分阶段的步骤",
                    "结论：采用按层拆分的方案 B，并做环境配置分离。落地步骤：1）先建目录结构和配置约定，把现有规则整理成配置；"
                    "2）补编排层的单元测试，覆盖空输入、单行、多行三种场景；3）迁移计算层并对比新旧输出，确认结果一致；"
                    "4）最后接入写入层，做一次端到端验证。每一步完成后做一次小结，发现问题按层次回退，不要一次改完再回归。"
                    "验收要点：新旧输出逐字段对比一致、环境切换只改配置不改流程代码、单层测试可以独立跑通。",
                    ["Bash"],
                ),
            ],
        )
        sync_chat_index(self.paths)
        indexed, sessions = load_sessions(self.paths)
        self.assertTrue(indexed)
        by_id = {s["session_id"]: s for s in sessions}
        design = by_id["design-0001"]
        self.assertGreaterEqual(design["score"], 7)
        self.assertTrue(design["recommended"], design["reasons"])
        self.assertEqual(design["topic"], "方案设计")
        self.assertTrue(any(r.startswith("主题：方案设计") for r in design["reasons"]), design["reasons"])
        # 排障会话也仍然被推荐（两类并存，不是二选一）
        self.assertTrue(by_id["rich-0001"]["recommended"], by_id["rich-0001"]["reasons"])
        self.assertEqual(by_id["rich-0001"]["topic"], "排障")
        self.assertFalse(by_id["plain-0001"]["recommended"])

    def test_jot_creates_skeleton_and_inbox_note(self) -> None:
        code, out, _ = self._run_cli(["jot", "Flow 不执行排查", "-k", "fix", "--json"])
        self.assertEqual(code, 0, out)
        data = json.loads(out)
        self.assertTrue(data["ok"])
        for rel in ("00-索引", "01-收件箱", "02-知识库/_周报", "05-日志"):
            self.assertTrue((self.vault / rel).is_dir(), rel)
        ledger_path = self.vault / "00-索引" / "ledger.json"
        self.assertTrue(ledger_path.is_file())

        files = self._inbox_md()
        self.assertEqual(len(files), 1)
        text = files[0].read_text(encoding="utf-8")
        self.assertIn('kind: "fix"', text)
        self.assertIn('source: "jot"', text)
        self.assertIn('status: "inbox"', text)
        self.assertIn("# Flow 不执行排查", text)

        ledger = load_ledger(self.vault)
        self.assertEqual(len(ledger["entries"]), 1)
        self.assertEqual(ledger["entries"][0]["source"], "jot")
        self.assertEqual(ledger["entries"][0]["decision"], "saved")
        self.assertEqual(ledger["entries"][0]["note_path"], f"01-收件箱/{files[0].name}")

        # collision -> -2 suffix
        code, out, _ = self._run_cli(["jot", "Flow 不执行排查", "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(len(self._inbox_md()), 2)

        # -p paste: title derived from first line
        code, out, _ = self._run_cli(["jot", "-p", "--json"], stdin_text="粘贴报错日志\n第二行细节\n")
        self.assertEqual(code, 0, out)
        pasted = json.loads(out)
        self.assertEqual(pasted["title"], "粘贴报错日志")
        pasted_file = Path(pasted["path"])
        self.assertIn("第二行细节", pasted_file.read_text(encoding="utf-8"))
        self.assertEqual(len(self._inbox_md()), 3)

    def test_scan_save_dedupe_and_auto_evaluate(self) -> None:
        sync_chat_index(self.paths)
        indexed, sessions = load_sessions(self.paths)
        self.assertTrue(indexed)
        by_id = {s["session_id"]: s for s in sessions}
        self.assertTrue(by_id["rich-0001"]["recommended"])
        self.assertFalse(by_id["plain-0001"]["recommended"])

        code, out, _ = self._run_cli(["archive", "scan", "--json"])
        self.assertEqual(code, 0, out)
        scan = json.loads(out)
        self.assertEqual(scan["indexed"], True)
        self.assertEqual(scan["pending_count"], 2)
        self.assertEqual(scan["recommended_count"], 1)
        self.assertEqual(scan["candidates"][0]["session_id"], "rich-0001")
        self.assertEqual(scan["candidates"][0]["index"], 1)
        self.assertEqual(scan["candidates"][0]["state"], "recommended")

        # single save by scan index 1
        code, out, _ = self._run_cli(["archive", "save", "1", "--json"])
        self.assertEqual(code, 0, out)
        saved = json.loads(out)
        self.assertEqual(len(saved["saved"]), 1)
        note_path = saved["saved"][0]["note_path"]
        self.assertTrue(note_path.startswith("01-收件箱/"))
        self.assertTrue(note_path.endswith(".md"))
        md_file = self.vault / note_path
        self.assertTrue(md_file.is_file())
        text = md_file.read_text(encoding="utf-8")
        self.assertIn('kind: "chat"', text)
        self.assertIn('tool: "claude"', text)
        self.assertIn('session_id: "rich-0001"', text)
        self.assertIn("> 工具调用（1 次）：Bash", text)
        self.assertIn("> 工具调用（2 次）：Bash、Read", text)
        self.assertIn("# ", text)

        # rescan -> only plain remains pending; archived excluded
        code, out, _ = self._run_cli(["archive", "scan", "--json"])
        scan2 = json.loads(out)
        self.assertEqual(scan2["pending_count"], 1)
        self.assertEqual(scan2["archived_count"], 1)
        self.assertEqual(scan2["candidates"][0]["session_id"], "plain-0001")
        # scan --all includes archived with state archived
        code, out, _ = self._run_cli(["archive", "scan", "--all", "--json"])
        scan_all = json.loads(out)
        states = {c["session_id"]: c["state"] for c in scan_all["candidates"]}
        self.assertEqual(states["rich-0001"], "archived")

        # saving again auto-skips and does not duplicate the file
        before = len(self._inbox_md())
        code, out, _ = self._run_cli(["archive", "save", "--id", "rich-0001", "--json"])
        self.assertEqual(code, 0)
        dup = json.loads(out)
        self.assertEqual(len(dup["saved"]), 0)
        self.assertEqual(dup["skipped"][0]["reason"], "already_archived")
        self.assertEqual(len(self._inbox_md()), before)

        # --current --auto with already-saved session skips fast via ledger
        payload = json.dumps({"session_id": "rich-0001", "transcript_path": str(self.rich_file)})
        code, out, _ = self._run_cli(["archive", "save", "--current", "--auto", "--json"], stdin_text=payload)
        self.assertEqual(code, 0, out)
        cur = json.loads(out)
        self.assertEqual(cur["saved"], [])
        self.assertEqual(cur["skipped"][0]["reason"], "already_archived")

        # --current --auto on non-recommended session only records evaluated
        payload_plain = json.dumps({"session_id": "plain-0001", "transcript_path": str(self.plain_file)})
        code, out, _ = self._run_cli(["archive", "save", "--current", "--auto", "--json"], stdin_text=payload_plain)
        self.assertEqual(code, 0, out)
        auto_plain = json.loads(out)
        self.assertEqual(auto_plain["saved"], [])
        self.assertEqual(auto_plain["skipped"][0]["reason"], "not_recommended")
        self.assertEqual(len(self._inbox_md()), before)
        ledger = load_ledger(self.vault)
        plain_entry = next(e for e in ledger["entries"] if e["session_id"] == "plain-0001")
        self.assertEqual(plain_entry["decision"], "evaluated")
        self.assertEqual(plain_entry["note_path"], "")
        # second auto call skips as evaluated
        code, out, _ = self._run_cli(["archive", "save", "--current", "--auto", "--json"], stdin_text=payload_plain)
        self.assertEqual(json.loads(out)["skipped"][0]["reason"], "evaluated")

        # manual batch --ids saves the non-recommended one (with title override when single)
        code, out, _ = self._run_cli(["archive", "save", "--id", "plain-0001", "--title", "闲聊示例", "--json"])
        self.assertEqual(code, 0, out)
        manual = json.loads(out)
        self.assertEqual(len(manual["saved"]), 1)
        self.assertEqual(manual["saved"][0]["title"], "闲聊示例")
        self.assertIn("闲聊示例", manual["saved"][0]["note_path"])
        self.assertEqual(len(self._inbox_md()), before + 1)

        # list + status
        code, out, _ = self._run_cli(["archive", "list", "--json"])
        listing = json.loads(out)
        self.assertEqual(listing["total_saved"], 2)
        self.assertTrue(all(e["note_path"] for e in listing["entries"]))
        code, out, _ = self._run_cli(["archive", "status", "--json"])
        status = json.loads(out)
        self.assertEqual(status["archived"], 2)
        self.assertEqual(status["inbox_untriaged"], 2)
        self.assertEqual(status["pending"], 0)

    def test_save_rec_and_report_and_view(self) -> None:
        sync_chat_index(self.paths)
        code, out, _ = self._run_cli(["archive", "save", "--rec", "--json"])
        self.assertEqual(code, 0, out)
        rec = json.loads(out)
        self.assertEqual([i["session_id"] for i in rec["saved"]], ["rich-0001"])
        # second --rec saves nothing
        code, out, _ = self._run_cli(["archive", "save", "--rec", "--json"])
        self.assertEqual(json.loads(out)["saved"], [])

        # jot twice, then tag one of them manually (simulating weekly AI tagging)
        self._run_cli(["jot", "速记一", "--json"])
        self._run_cli(["jot", "速记二", "--json"])
        files = self._inbox_md()
        tag_file = next(p for p in files if "速记一" in p.name)
        tag_file.write_text(tag_file.read_text(encoding="utf-8").replace('status: "inbox"', 'status: "tagged"'), encoding="utf-8")

        code, out, _ = self._run_cli(["archive", "report", "--json"])
        self.assertEqual(code, 0, out)
        report = json.loads(out)
        self.assertTrue(report["report_written"])
        self.assertEqual(report["blocks"]["inbox"]["total"], 3)
        self.assertEqual(report["blocks"]["inbox"]["untriaged"], 2)
        self.assertEqual(report["blocks"]["inbox"]["tagged"], 1)
        self.assertEqual(report["totals"]["archived"], 3)
        shares = {row["source"]: row for row in report["totals"]["by_source"]}
        self.assertEqual(shares["cc"]["count"], 1)
        self.assertEqual(shares["jot"]["count"], 2)
        self.assertAlmostEqual(sum(row["share"] for row in report["totals"]["by_source"]), 100.0, delta=0.2)
        report_path = Path(report["report_path"])
        self.assertTrue(report_path.is_file())
        self.assertEqual(report_path.name, f"{date.today().isocalendar().year}-W{date.today().isocalendar().week:02d}.md")
        md = report_path.read_text(encoding="utf-8")
        self.assertIn("知识库周报", md)
        self.assertIn("总量与来源占比", md)

        # view: default ordering + states + stats
        code, out, _ = self._run_cli(["archive", "view", "--json"])
        self.assertEqual(code, 0, out)
        view = json.loads(out)
        self.assertTrue(view["ok"])
        self.assertTrue(view["indexed"])
        self.assertEqual(view["stats"]["archived"], 1)
        self.assertEqual(view["stats"]["recommended"], 0)
        self.assertEqual(view["stats"]["unsaved"], 1)
        states = [s["state"] for s in view["sessions"]]
        self.assertEqual(states[0], "unsaved")  # plain session (not recommended, not archived)
        self.assertEqual(states[-1], "archived")
        archived = view["sessions"][-1]
        self.assertTrue(archived["archived"])
        self.assertTrue(archived["note_path"].startswith("01-收件箱/"))
        self.assertEqual(view["report"]["blocks"]["inbox"]["untriaged"], 2)
        self.assertEqual(view["filters"]["tab"], "sessions")

        # view with status/tab filters
        code, out, _ = self._run_cli(["archive", "view", "--status", "saved", "--tab", "report", "--json"])
        tab_view = json.loads(out)
        self.assertEqual(tab_view["filters"]["status"], "archived")
        self.assertEqual(tab_view["filters"]["tab"], "report")
        self.assertTrue(all(s["state"] == "archived" for s in tab_view["sessions"]))

        # build_archive_view direct (report computed without writing)
        direct = build_archive_view(self.paths, vault=self.vault, status="recommended")
        self.assertEqual(direct["sessions"], [])
        # build_report(data only) does not flip report_exists on disk
        report2 = build_report(self.paths, self.vault, write=False)
        self.assertFalse(report2["report_written"])

    def test_view_manifest_and_isolation(self) -> None:
        manifest_path = ROOT / "web_manifest.json"
        m = json.loads(manifest_path.read_text(encoding="utf-8"))
        cmds = {c["id"]: c for c in m["commands"]}
        self.assertIn("archive-view", cmds)
        self.assertEqual(cmds["archive-view"]["argv"], ["archive", "view"])
        self.assertEqual(cmds["archive-view"]["view_path"], "webui/views/archive.js")
        self.assertTrue((ROOT / "webui" / "views" / "archive.js").is_file())
        self.assertIn("archive-save", cmds)
        self.assertIn("archive-report", cmds)
        js_text = (ROOT / "webui" / "views" / "archive.js").read_text(encoding="utf-8")
        self.assertNotIn("innerHTML", js_text)
        self.assertNotIn("http://", js_text)
        self.assertNotIn("https://", js_text)

        # kb package must stay independent from secrets / usage store
        forbidden = ("secrets.dat", "usage.db")
        for py_file in (ROOT / "src" / "aicli" / "kb").rglob("*.py"):
            source = py_file.read_text(encoding="utf-8")
            for bad in forbidden:
                self.assertNotIn(bad, source, f"Forbidden token '{bad}' in {py_file}")
            self.assertNotIn("from ..secrets", source)
            self.assertNotIn("usage.store", source)


if __name__ == "__main__":
    unittest.main()
