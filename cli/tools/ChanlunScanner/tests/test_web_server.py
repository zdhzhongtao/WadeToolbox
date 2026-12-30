"""本机离线 Web 管理后台服务测试（标准库 unittest + threading 临时端口）。

不依赖网络或外部行情文件：行情使用 ``SampleProvider`` 合成序列；持仓簿、台账、
报告目录均指向临时目录。后台启动 ``HTTPServer``，用 ``urllib.request`` 校验各 JSON
API 与页面路由；测试结束关闭服务。
"""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

import _path  # noqa: F401

from chanlunascan.config import load_config
from chanlunascan.web.server import run_server


def _make_config(tmp_dir: Path) -> dict:
    config = load_config(None)
    config["data"]["provider"] = "sample"
    config["data"]["cache_dir"] = str(tmp_dir / "cache")
    config["report"]["out_dir"] = str(tmp_dir / "reports")
    config["tracking"]["ledger_file"] = str(tmp_dir / "ledger" / "signals.json")
    config["portfolio"]["file"] = str(tmp_dir / "portfolio" / "portfolio.json")
    config["pool"]["codes"] = ["DEMO01", "DEMO02", "DEMO03"]
    config["history_days"] = 120
    return config


class TestWebServer(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        tmp_dir = Path(self._tmp.name)
        self.config = _make_config(tmp_dir)
        self.httpd = run_server(self.config, host="127.0.0.1", port=0)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)
        self._tmp.cleanup()

    # ------------------------------------------------------------------ #
    # 请求辅助
    # ------------------------------------------------------------------ #

    def _url(self, path: str) -> str:
        return f"http://127.0.0.1:{self.port}{path}"

    def _get(self, path: str) -> tuple[int, dict]:
        try:
            with urllib.request.urlopen(self._url(path), timeout=5) as resp:
                body = resp.read().decode("utf-8")
                return resp.status, json.loads(body)
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def _post(self, path: str, body: dict) -> tuple[int, dict]:
        data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(
            self._url(path),
            data=data,
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    # ------------------------------------------------------------------ #
    # 用例
    # ------------------------------------------------------------------ #

    def test_index_page_served(self) -> None:
        with urllib.request.urlopen(self._url("/"), timeout=5) as resp:
            body = resp.read().decode("utf-8")
            self.assertEqual(resp.status, 200)
            self.assertIn("缠论扫描", body)
            self.assertIn("不构成投资建议", body)

    def test_static_index_route_whitelisted(self) -> None:
        with urllib.request.urlopen(self._url("/static/index.html"), timeout=5) as resp:
            body = resp.read().decode("utf-8")
            self.assertEqual(resp.status, 200)
            self.assertIn("缠论扫描", body)

    def test_meta_payload(self) -> None:
        status, payload = self._get("/api/meta")
        self.assertEqual(status, 200)
        self.assertEqual(payload["period"], "10")
        self.assertEqual(payload["periods"], {"10": "日K", "11": "周K", "12": "月K"})
        self.assertEqual(payload["strategy"], "default")
        screening = payload["screening"]
        for key in (
            "min_strength", "max_results", "enable_buy1",
            "enable_buy2", "enable_sell1", "enable_sell2",
        ):
            self.assertIn(key, screening)
        self.assertIn("backtest", payload)
        self.assertEqual(payload["pool"], ["DEMO01", "DEMO02", "DEMO03"])

    def test_codes_list_has_data_flag(self) -> None:
        status, payload = self._get("/api/codes?period=10")
        self.assertEqual(status, 200)
        codes = payload["codes"]
        self.assertEqual(len(codes), 3)
        for item in codes:
            self.assertIn("code", item)
            self.assertIn("has_data", item)
            self.assertIsInstance(item["has_data"], bool)
        self.assertTrue(all(item["has_data"] for item in codes))

    def test_chart_payload_structure(self) -> None:
        status, payload = self._get("/api/chart?code=DEMO01&period=10")
        self.assertEqual(status, 200)
        self.assertTrue(payload["candles"], "合成行情应返回非空 K 线")
        for key in ("signals", "pivots", "strokes", "fractals", "divergence_notes"):
            self.assertIn(key, payload)
        self.assertEqual(payload["code"], "DEMO01")
        self.assertEqual(payload["period"], "10")

    def test_chart_unknown_code_empty_fallback(self) -> None:
        status, payload = self._get("/api/chart?code=NO_SUCH_CODE&period=10")
        self.assertEqual(status, 200)
        # 合成 Provider 对任意代码均生成记录；此处仅校验结构兜底键存在。
        self.assertIn("candles", payload)
        self.assertIn("error", payload)

    def test_portfolio_get_empty(self) -> None:
        status, payload = self._get("/api/portfolio")
        self.assertEqual(status, 200)
        self.assertEqual(payload["records"], [])

    def test_portfolio_add_watch_then_list(self) -> None:
        status, payload = self._post("/api/portfolio", {"action": "add-watch", "code": "DEMO02"})
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        records = payload["records"]
        self.assertTrue(any(r["code"] == "DEMO02" and r["status"] == "watchlist" for r in records))

        status, listed = self._get("/api/portfolio")
        self.assertEqual(status, 200)
        self.assertTrue(any(r["code"] == "DEMO02" for r in listed["records"]))

    def test_portfolio_add_hold_missing_fields_returns_400(self) -> None:
        status, payload = self._post(
            "/api/portfolio", {"action": "add-hold", "code": "DEMO03", "cost": 10.0}
        )
        self.assertEqual(status, 400)
        self.assertFalse(payload["ok"])
        self.assertIn("qty", payload["error"])

    def test_portfolio_close_missing_date_returns_400(self) -> None:
        status, payload = self._post(
            "/api/portfolio", {"action": "close", "code": "DEMO01"}
        )
        self.assertEqual(status, 400)
        self.assertFalse(payload["ok"])

    def test_unknown_route_returns_404(self) -> None:
        status, payload = self._get("/api/no-such-route")
        self.assertEqual(status, 404)
        self.assertFalse(payload["ok"])


if __name__ == "__main__":
    unittest.main()
