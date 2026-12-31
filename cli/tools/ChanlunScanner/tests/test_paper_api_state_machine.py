"""逐日状态机 HTTP 闭环测试：真实 HTTPServer + 合成数据。

覆盖：同步崩溃模拟返回 500 且 checkpoint 保留 -> resume 续跑完成 ->
详情返回信号/订单关联与数据缺口声明。不联网、不连主行情库。
"""

from __future__ import annotations

import http.cookiejar
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

import _path  # noqa: F401

from chanlunascan.config import load_config
from chanlunascan.web.auth import ensure_auth
from chanlunascan.web.server import run_server


class PaperStateMachineApiTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.config = load_config(None)
        self.config["data"]["provider"] = "sample"
        self.config["data"]["cache_dir"] = str(root / "cache")
        self.config["report"]["out_dir"] = str(root / "reports")
        self.config["portfolio"]["file"] = str(root / "portfolio.json")
        self.config["schedule"]["enabled"] = False
        self.config["paper_trading"] = {"db_path": str(root / "paper.db")}
        self._auth = ensure_auth(self.config["web"])
        self.httpd = run_server(
            self.config, host="127.0.0.1", port=0,
            config_path=str(root / "user_config.json"))
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(
            target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self._jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self._jar))
        self._login()

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)
        self._tmp.cleanup()

    def _url(self, path: str) -> str:
        return f"http://127.0.0.1:{self.port}{path}"

    def _req(self, method: str, path: str, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(
            self._url(path), data=data, method=method,
            headers={"Content-Type": "application/json"})
        try:
            with self.opener.open(req, timeout=15) as resp:
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode())

    def _post(self, path, body):
        return self._req("POST", path, body)

    def _get(self, path):
        return self._req("GET", path)

    def _login(self):
        st, data = self._post("/api/login", {
            "user": self._auth["user"], "password": self._auth["password"]})
        self.assertEqual(st, 200, data)

    def test_crash_checkpoint_resume_and_detail_traceability(self):
        st, data = self._post("/api/paper/jobs", {
            "name": "api-crash-resume",
            "codes": "600000,600001",
            "initial_cash": 1_000_000,
            "start_date": "2024-01-02",
            "end_date": "2024-12-31",
            "universe_mode": "manual",
        })
        self.assertEqual(st, 200, data)
        jid = data["data"]["id"]

        # 前 15 个交易日提交后模拟进程崩溃：同步接口返回 500。
        st, data = self._post(f"/api/paper/jobs/{jid}/run", {
            "days": 120,
            "engine_name": "daily",
            "crash_after_days": 15,
        })
        self.assertEqual(st, 500, data)
        self.assertIn("崩溃", data.get("error", ""))

        # checkpoint 已提交：详情中应有 <=15 个权益日。
        st, detail = self._get(f"/api/paper/jobs/{jid}")
        self.assertEqual(st, 200, detail)
        before_eq = len(detail["data"]["equity"])
        self.assertGreater(before_eq, 0)
        self.assertLessEqual(before_eq, 15)

        # resume 续跑至完成，不得重复成交/记账。
        st, data = self._post(f"/api/paper/jobs/{jid}/resume", {
            "days": 120,
            "engine_name": "daily",
        })
        self.assertEqual(st, 200, data)
        self.assertEqual(data["data"]["status"], "completed")

        st, detail = self._get(f"/api/paper/jobs/{jid}")
        self.assertEqual(st, 200, detail)
        d = detail["data"]
        self.assertGreater(len(d["equity"]), before_eq)
        self.assertGreater(len(d["fills"]), 0)
        self.assertGreater(len(d["orders"]), 0)

        # 数据缺口/近似声明随详情返回。
        dq = d.get("data_quality")
        self.assertIsNotNone(dq)
        self.assertTrue(dq["approximate"])
        self.assertTrue(dq["static_notices"])
        self.assertEqual(dq["corporate_actions"]["status"],
                         "unsupported_no_adjustment")
        self.assertEqual(dq["survivorship_bias"]["status"],
                         "not_corrected")

        # 信号确认说明与订单->信号关联可追溯。
        self.assertTrue(d["signals"])
        for sig in d["signals"]:
            self.assertEqual(sig["confirm_mode"], "ma_cross_close_approx")
            self.assertTrue(sig["exec_note"])
        linked = [o for o in d["orders"] if o.get("signal_event_id")]
        self.assertTrue(linked, "daily 订单应关联 signal_event_id")
        sig_ids = {s["id"] for s in d["signals"]}
        for o in linked:
            self.assertIn(o["signal_event_id"], sig_ids)

        # 订单包含冻结/等待/拒单原因字段（schema v3）。
        sample = d["orders"][0]
        for col in ("frozen_shares", "last_wait_date", "wait_reason",
                    "reject_reason"):
            self.assertIn(col, sample)


if __name__ == "__main__":
    unittest.main()
