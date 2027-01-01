"""模拟盘 HTTP API 路由测试：真实 HTTPServer + 临时 SQLite + 合成数据。

不依赖 2.33GB 行情库、不联网；验证鉴权、建任务、运行、详情、报表、清理保护。
"""

from __future__ import annotations

import http.cookiejar
import json
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request
from pathlib import Path

import _path  # noqa: F401

from chanlunascan.config import load_config
from chanlunascan.web.auth import ensure_auth
from chanlunascan.web.server import run_server


class PaperApiTest(unittest.TestCase):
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
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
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
            with self.opener.open(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode())

    def _get(self, path):
        return self._req("GET", path)

    def _post(self, path, body):
        return self._req("POST", path, body)

    def _login(self):
        status, data = self._post("/api/login", {
            "user": self._auth["user"], "password": self._auth["password"]})
        self.assertEqual(status, 200, data)

    def test_anonymous_rejected(self):
        opener = urllib.request.build_opener()
        try:
            opener.open(self._url("/api/paper/jobs"), timeout=5)
            self.fail("应返回 401")
        except urllib.error.HTTPError as exc:
            self.assertEqual(exc.code, 401)

    def test_job_lifecycle_and_report(self):
        st, data = self._post("/api/paper/jobs", {
            "name": "api-demo", "codes": "600000,600001,600002",
            "initial_cash": 1_000_000, "start_date": "2024-01-02",
            "end_date": "2024-12-31", "commission_rate": 0.00031,
            "min_commission": 6.0, "universe_mode": "manual"})
        self.assertEqual(st, 200, data)
        jid = data["data"]["id"]
        self.assertEqual(data["data"]["universe_mode"], "manual")

        st, data = self._post("/api/paper/jobs", {
            "name": "all-active-demo", "universe_mode": "all_active",
            "start_date": "2024-01-02", "end_date": "2024-06-30"})
        self.assertEqual(st, 200, data)
        self.assertEqual(data["data"]["universe"], [])
        self.assertEqual(data["data"]["universe_mode"], "all_active")

        st, data = self._get("/api/paper/jobs")
        self.assertEqual(st, 200)
        self.assertEqual(len(data["data"]), 2)

        st, data = self._get("/api/paper/overview?limit=5")
        self.assertEqual(st, 200, data)
        overview = data["data"]
        self.assertIn("jobs", overview)
        self.assertIn("market_data_quality", overview)
        self.assertIn("walk_forward", overview)
        self.assertGreaterEqual(overview["job_count"], 2)

        st, data = self._post(f"/api/paper/jobs/{jid}/run", {"days": 120})
        self.assertEqual(st, 200, data)
        self.assertEqual(data["data"]["status"], "completed")
        self.assertGreater(data["data"]["counts"]["fills"], 0)

        st, data = self._get(f"/api/paper/jobs/{jid}")
        self.assertEqual(st, 200)
        detail = data["data"]
        self.assertGreater(len(detail["fills"]), 0)
        self.assertGreater(len(detail["equity"]), 0)

        st, data = self._get(f"/api/paper/jobs/{jid}/report")
        self.assertEqual(st, 200)
        self.assertIn("metrics", data["data"])
        self.assertIn("paths", data["data"])

        st, data = self._get(
            f"/api/paper/jobs/{jid}/records?table=fills&page=1&page_size=5")
        self.assertEqual(st, 200, data)
        self.assertGreater(data["data"]["total"], 0)
        self.assertEqual(len(data["data"]["items"]), 5)
        self.assertIn("columns", data["data"])

        with patch(
            "chanlunascan.paper_trading.api.PaperService.job_chart",
            return_value={"chart": {"candles": [], "pivots": []}, "fills": [],
                          "signals": [], "range": {"rows": 0}},
        ) as chart_mock:
            st, data = self._get(
                f"/api/paper/jobs/{jid}/chart?code=600000.SH&window_days=30")
            self.assertEqual(st, 200, data)
            self.assertEqual(data["data"]["chart"]["candles"], [])
            self.assertEqual(chart_mock.call_args.args[1], "600000.SH")

        st, data = self._post(f"/api/paper/jobs/{jid}/reset", {"confirm": "RESET"})
        self.assertEqual(st, 200, data)
        self.assertTrue(data["data"]["archive_path"])
        self.assertEqual(data["data"]["status"], "draft")
        st, data = self._get(f"/api/paper/jobs/{jid}")
        self.assertEqual(st, 200)
        self.assertEqual(data["data"]["counts"]["fills"], 0)
        self.assertEqual(data["data"]["last_trade_date"], None)

        # 清理保护：错误确认文本拒绝
        st, data = self._post(f"/api/paper/jobs/{jid}/hard-delete",
                              {"confirm_text": "WRONG"})
        self.assertEqual(st, 400)
        # 正确确认删除
        st, data = self._post(f"/api/paper/jobs/{jid}/hard-delete",
                              {"confirm_text": "api-demo"})
        self.assertEqual(st, 200, data)
        self.assertTrue(data["data"]["audited"])
        st, data = self._get("/api/paper/jobs")
        self.assertEqual(len(data["data"]), 1)
        self.assertEqual(data["data"][0]["name"], "all-active-demo")

    def test_background_run_status_polling(self):
        st, data = self._post("/api/paper/jobs", {
            "name": "bg-demo", "codes": "600000,600001",
            "start_date": "2024-01-02", "end_date": "2024-06-30"})
        self.assertEqual(st, 200, data)
        jid = data["data"]["id"]

        st, data = self._post(f"/api/paper/jobs/{jid}/run", {
            "background": True, "data_source": "synthetic", "days": 80})
        self.assertEqual(st, 200, data)
        self.assertTrue(data["data"]["started"])

        final = None
        for _ in range(60):
            st, status = self._get(f"/api/paper/jobs/{jid}/run-status")
            self.assertEqual(st, 200, status)
            state = status["data"]["state"]
            if state in ("completed", "error"):
                final = status["data"]
                break
            threading.Event().wait(0.25)
        self.assertIsNotNone(final, "后台任务未在限定时间内结束")
        self.assertEqual(final["state"], "completed", final)
        self.assertGreater(final["result"]["counts"]["fills"], 0)


if __name__ == "__main__":
    unittest.main()
