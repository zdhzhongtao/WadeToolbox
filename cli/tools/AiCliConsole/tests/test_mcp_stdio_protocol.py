"""End-to-end subprocess tests for zero-dependency stdio MCP Server (`aicli mcp-serve` & `aicli-mcp.cmd`)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]


def _send_ndjson(proc: subprocess.Popen[bytes], obj: dict[str, Any]) -> None:
    assert proc.stdin is not None
    raw = json.dumps(obj, ensure_ascii=False).encode("utf-8") + b"\n"
    proc.stdin.write(raw)
    proc.stdin.flush()


def _recv_ndjson(proc: subprocess.Popen[bytes]) -> dict[str, Any]:
    assert proc.stdout is not None
    line = proc.stdout.readline()
    if not line:
        raise AssertionError("Unexpected EOF reading NDJSON response")
    return json.loads(line.decode("utf-8"))


def _send_framed(proc: subprocess.Popen[bytes], obj: dict[str, Any]) -> None:
    assert proc.stdin is not None
    body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    header = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
    proc.stdin.write(header + body)
    proc.stdin.flush()


def _recv_framed(proc: subprocess.Popen[bytes]) -> dict[str, Any]:
    assert proc.stdout is not None
    headers: dict[str, str] = {}
    while True:
        line = proc.stdout.readline()
        if not line:
            raise AssertionError("Unexpected EOF reading Content-Length headers")
        stripped = line.strip()
        if not stripped:
            break
        k, v = stripped.split(b":", 1)
        headers[k.decode("ascii").strip().lower()] = v.decode("ascii").strip()
    if "content-length" not in headers:
        raise AssertionError(f"Expected Content-Length header, got {headers!r}")
    length = int(headers["content-length"])
    payload = proc.stdout.read(length)
    if len(payload) != length:
        raise AssertionError(f"Short read: expected {length}, got {len(payload)}")
    return json.loads(payload.decode("utf-8"))


class TestMcpStdioProtocol(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.env = dict(os.environ)
        self.env["AICLI_HOME"] = str(self.root / "home")
        self.env["AICLI_APPDATA_DIR"] = str(self.root / "appdata")
        self.env["AICLI_LOCALAPPDATA_DIR"] = str(self.root / "localappdata")
        self.env["PYTHONPATH"] = str(ROOT / "src")
        self.env["PYTHONUTF8"] = "1"
        self.env["PYTHONUNBUFFERED"] = "1"
        appdata = Path(self.env["AICLI_APPDATA_DIR"])
        appdata.mkdir(parents=True, exist_ok=True)
        (appdata / "config.toml").write_text(
            '[memory.scopes]\n'
            '"C:\\\\1A.Work\\\\Carlsberg*" = "client:carlsberg"\n'
            '"C:\\\\1A.Work\\\\Miele*" = "client:miele"\n'
            '"C:\\\\1A.Work\\\\XGIMI*" = "client:xgimi"\n'
            '"C:\\\\1A.Work\\\\Schneider*" = "client:schneider"\n',
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _spawn(self, extra_args: list[str] | None = None, *, use_cmd: bool = False) -> subprocess.Popen[bytes]:
        if use_cmd and os.name == "nt":
            cmd = [str(ROOT / "aicli-mcp.cmd"), *(extra_args or [])]
        else:
            cmd = [sys.executable, "-P", "-u", "-X", "utf8", "-m", "aicli", "mcp-serve", *(extra_args or [])]
        return subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=self.env,
        )

    def _close_proc(self, proc: subprocess.Popen[bytes]) -> tuple[int, bytes]:
        if proc.stdin is not None and not proc.stdin.closed:
            proc.stdin.close()
        try:
            _, stderr = proc.communicate(timeout=10)
        finally:
            if proc.stdout is not None and not proc.stdout.closed:
                proc.stdout.close()
            if proc.stderr is not None and not proc.stderr.closed:
                proc.stderr.close()
        return proc.returncode, stderr or b""

    def test_ndjson_end_to_end_and_firewall_and_redaction(self) -> None:
        carlsberg_cwd = r"C:\1A.Work\Carlsberg\Code\ChinaOnePlanGit"
        proc = self._spawn(["--default-cwd", carlsberg_cwd], use_cmd=(os.name == "nt"))
        try:
            # 1) initialize (2024-11-05 echoed back)
            _send_ndjson(
                proc,
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "clientInfo": {"name": "unittest", "version": "1.0"},
                    },
                },
            )
            init_resp = _recv_ndjson(proc)
            self.assertEqual(init_resp["id"], 1)
            self.assertEqual(init_resp["result"]["protocolVersion"], "2024-11-05")
            self.assertIn("tools", init_resp["result"]["capabilities"])

            # 2) notifications/initialized produces NO response (verify by sending ping next)
            _send_ndjson(proc, {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
            _send_ndjson(proc, {"jsonrpc": "2.0", "id": 2, "method": "ping", "params": {}})
            ping_resp = _recv_ndjson(proc)
            self.assertEqual(ping_resp, {"jsonrpc": "2.0", "id": 2, "result": {}})

            # 3) tools/list exposes exactly 5 tools
            _send_ndjson(proc, {"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {}})
            list_resp = _recv_ndjson(proc)
            tool_names = [t["name"] for t in list_resp["result"]["tools"]]
            self.assertEqual(
                tool_names,
                ["memory_search", "memory_get", "memory_list", "memory_add", "memory_update"],
            )

            # 4) memory_add normal + cross-client + secret rejection + allow_redacted
            _send_ndjson(
                proc,
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {
                        "name": "memory_add",
                        "arguments": {
                            "title": "嘉士伯 OData 接口规范",
                            "content": "Dataverse 排查使用 test-002，CorrelationId=12345678-1234-1234-1234-123456789abc。",
                            "scope": "client:carlsberg",
                            "kind": "fact",
                            "tags": ["odata", "carlsberg"],
                        },
                    },
                },
            )
            add_resp = _recv_ndjson(proc)
            self.assertFalse(add_resp["result"]["isError"])
            added_obj = json.loads(add_resp["result"]["content"][0]["text"])
            mem_id = added_obj["item"]["id"]

            _send_ndjson(
                proc,
                {
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "tools/call",
                    "params": {
                        "name": "memory_add",
                        "arguments": {
                            "title": "Miele 私有部署",
                            "content": "Dataverse Miele 专属约定。",
                            "scope": "client:miele",
                        },
                    },
                },
            )
            self.assertFalse(_recv_ndjson(proc)["result"]["isError"])

            _send_ndjson(
                proc,
                {
                    "jsonrpc": "2.0",
                    "id": 6,
                    "method": "tools/call",
                    "params": {
                        "name": "memory_add",
                        "arguments": {
                            "title": "泄露测试",
                            "content": "token sk-mcpsecretvalue1234567890",
                            "scope": "global",
                        },
                    },
                },
            )
            sec_resp = _recv_ndjson(proc)
            self.assertTrue(sec_resp["result"]["isError"])

            # 5) memory_search respects default-cwd firewall (0 Miele memories)
            _send_ndjson(
                proc,
                {
                    "jsonrpc": "2.0",
                    "id": 7,
                    "method": "tools/call",
                    "params": {"name": "memory_search", "arguments": {"query": "Dataverse"}},
                },
            )
            srch_obj = json.loads(_recv_ndjson(proc)["result"]["content"][0]["text"])
            self.assertEqual([r["id"] for r in srch_obj["results"]], [mem_id])

            # 6) memory_list respects default-cwd firewall
            _send_ndjson(
                proc,
                {
                    "jsonrpc": "2.0",
                    "id": 8,
                    "method": "tools/call",
                    "params": {"name": "memory_list", "arguments": {}},
                },
            )
            lst_obj = json.loads(_recv_ndjson(proc)["result"]["content"][0]["text"])
            self.assertEqual({it["scope"] for it in lst_obj["items"]}, {"client:carlsberg"})

            # 7) memory_get & memory_update
            _send_ndjson(
                proc,
                {
                    "jsonrpc": "2.0",
                    "id": 9,
                    "method": "tools/call",
                    "params": {"name": "memory_get", "arguments": {"id": mem_id}},
                },
            )
            get_obj = json.loads(_recv_ndjson(proc)["result"]["content"][0]["text"])
            self.assertIn("12345678-1234-1234-1234-123456789abc", get_obj["item"]["content"])

            _send_ndjson(
                proc,
                {
                    "jsonrpc": "2.0",
                    "id": 10,
                    "method": "tools/call",
                    "params": {
                        "name": "memory_update",
                        "arguments": {"id": mem_id, "tags": ["odata", "updated"]},
                    },
                },
            )
            upd_obj = json.loads(_recv_ndjson(proc)["result"]["content"][0]["text"])
            self.assertEqual(upd_obj["item"]["tags"], ["odata", "updated"])

            # 7b) Defensive handling: invalid limit (null / string) and non-string update fields must not crash
            for req_id, bad_limit in ((101, None), (102, "bad")):
                _send_ndjson(
                    proc,
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "method": "tools/call",
                        "params": {"name": "memory_search", "arguments": {"query": "Dataverse", "limit": bad_limit}},
                    },
                )
                r_bad_lim = _recv_ndjson(proc)
                self.assertFalse(r_bad_lim["result"]["isError"])

            _send_ndjson(
                proc,
                {
                    "jsonrpc": "2.0",
                    "id": 103,
                    "method": "tools/call",
                    "params": {"name": "memory_update", "arguments": {"id": mem_id, "title": 12345}},
                },
            )
            r_num_title = _recv_ndjson(proc)
            self.assertFalse(r_num_title["result"]["isError"])
            self.assertEqual(json.loads(r_num_title["result"]["content"][0]["text"])["item"]["title"], "12345")

            # 8) Error recovery: malformed JSON + unknown method + healthy ping
            assert proc.stdin is not None
            proc.stdin.write(b"{not valid json\n")
            proc.stdin.flush()
            self.assertEqual(_recv_ndjson(proc)["error"]["code"], -32700)

            _send_ndjson(proc, {"jsonrpc": "2.0", "id": 11, "method": "no/suchMethod", "params": {}})
            self.assertEqual(_recv_ndjson(proc)["error"]["code"], -32601)

            _send_ndjson(proc, {"jsonrpc": "2.0", "id": 12, "method": "ping"})
            self.assertEqual(_recv_ndjson(proc)["result"], {})
        finally:
            rc, stderr = self._close_proc(proc)
        self.assertEqual(rc, 0, stderr.decode("utf-8", errors="replace"))
        log_path = Path(self.env["AICLI_LOCALAPPDATA_DIR"]) / "logs" / "mcp_memory.log"
        self.assertTrue(log_path.is_file())
        log_text = log_path.read_text(encoding="utf-8")
        self.assertIn("mcp initialize", log_text)
        self.assertNotIn("sk-mcpsecretvalue1234567890", log_text)

    def test_content_length_framing_utf8_chinese(self) -> None:
        proc = self._spawn()
        try:
            _send_framed(
                proc,
                {
                    "jsonrpc": "2.0",
                    "id": "init-1",
                    "method": "initialize",
                    "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "cl-test"}},
                },
            )
            init_resp = _recv_framed(proc)
            self.assertEqual(init_resp["id"], "init-1")
            self.assertEqual(init_resp["result"]["protocolVersion"], "2025-06-18")

            _send_framed(proc, {"jsonrpc": "2.0", "method": "notifications/initialized"})
            _send_framed(
                proc,
                {
                    "jsonrpc": "2.0",
                    "id": "add-zh",
                    "method": "tools/call",
                    "params": {
                        "name": "memory_add",
                        "arguments": {
                            "title": "中文帧测试记忆",
                            "content": "包含多字节汉字与符号：嘉士伯、极米、美诺。",
                            "scope": "global",
                        },
                    },
                },
            )
            add_resp = _recv_framed(proc)
            self.assertFalse(add_resp["result"]["isError"])

            _send_framed(
                proc,
                {
                    "jsonrpc": "2.0",
                    "id": "srch-zh",
                    "method": "tools/call",
                    "params": {"name": "memory_search", "arguments": {"query": "多字节汉字"}},
                },
            )
            srch_resp = _recv_framed(proc)
            parsed = json.loads(srch_resp["result"]["content"][0]["text"])
            self.assertEqual(parsed["count"], 1)
            self.assertEqual(parsed["results"][0]["title"], "中文帧测试记忆")
        finally:
            rc, stderr = self._close_proc(proc)
        self.assertEqual(rc, 0, stderr.decode("utf-8", errors="replace"))

    def test_read_only_mode_hides_and_rejects_write_tools(self) -> None:
        proc = self._spawn(["--read-only"])
        try:
            _send_ndjson(
                proc,
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            )
            _recv_ndjson(proc)
            _send_ndjson(proc, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
            tools = _recv_ndjson(proc)["result"]["tools"]
            names = [t["name"] for t in tools]
            self.assertEqual(names, ["memory_search", "memory_get", "memory_list"])
            self.assertNotIn("memory_add", names)
            self.assertNotIn("memory_update", names)

            for idx, bad_tool in enumerate(("memory_add", "memory_update"), start=3):
                _send_ndjson(
                    proc,
                    {
                        "jsonrpc": "2.0",
                        "id": idx,
                        "method": "tools/call",
                        "params": {"name": bad_tool, "arguments": {}},
                    },
                )
                err = _recv_ndjson(proc)["error"]
                self.assertEqual(err["code"], -32602)
        finally:
            rc, stderr = self._close_proc(proc)
        self.assertEqual(rc, 0, stderr.decode("utf-8", errors="replace"))


if __name__ == "__main__":
    unittest.main()
