"""本机离线 Web 管理后台服务测试（标准库 unittest + threading 临时端口）。

不依赖网络或外部行情文件：行情使用 ``SampleProvider`` 合成序列；持仓簿、台账、
报告目录均指向临时目录。后台启动 ``HTTPServer``，用 ``urllib.request`` 校验各 JSON
API 与页面路由；测试结束关闭服务。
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


def _make_config(tmp_dir: Path) -> dict:
    config = load_config(None)
    config["data"]["provider"] = "sample"
    config["data"]["cache_dir"] = str(tmp_dir / "cache")
    config["report"]["out_dir"] = str(tmp_dir / "reports")
    config["tracking"]["ledger_file"] = str(tmp_dir / "ledger" / "signals.json")
    config["portfolio"]["file"] = str(tmp_dir / "portfolio" / "portfolio.json")
    config["pool"]["codes"] = ["DEMO01", "DEMO02", "DEMO03"]
    config["history_days"] = 120
    config["schedule"]["enabled"] = False
    return config


class TestWebServer(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        tmp_dir = Path(self._tmp.name)
        self.config = _make_config(tmp_dir)
        # 预置认证哈希；明文密码供测试登录使用。
        self._auth = ensure_auth(self.config["web"])
        self._config_file = str(tmp_dir / "user_config.json")
        self.httpd = run_server(
            self.config,
            host="127.0.0.1",
            port=0,
            config_path=self._config_file,
        )
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self._jar = http.cookiejar.CookieJar()
        self._opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self._jar)
        )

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
            with self._opener.open(self._url(path), timeout=5) as resp:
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
            with self._opener.open(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def _login(self) -> tuple[int, dict]:
        return self._post(
            "/api/login",
            {"user": self._auth["user"], "password": self._auth["password"]},
        )

    # ------------------------------------------------------------------ #
    # 公开页面路由（无需登录）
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

    # ------------------------------------------------------------------ #
    # 认证：未登录 401，登录后 200，登出后 401
    # ------------------------------------------------------------------ #

    def test_protected_routes_reject_anonymous(self) -> None:
        for path in (
            "/api/chart?code=DEMO01&period=10",
            "/api/config",
            "/api/compare",
            "/api/reports",
            "/api/export?code=DEMO01&period=10&format=json",
            "/api/meta",
            "/api/codes",
            "/api/portfolio",
        ):
            status, payload = self._get(path)
            self.assertEqual(status, 401, path)
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["error"], "unauthorized")

    def test_login_wrong_password_returns_401(self) -> None:
        status, payload = self._post(
            "/api/login", {"user": self._auth["user"], "password": "wrong-password"}
        )
        self.assertEqual(status, 401)
        self.assertFalse(payload["ok"])

    def test_login_success_me_and_logout(self) -> None:
        status, payload = self._login()
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["user"], self._auth["user"])

        status, me = self._get("/api/me")
        self.assertEqual(status, 200)
        self.assertTrue(me["authenticated"])
        self.assertEqual(me["user"], self._auth["user"])

        status, out = self._post("/api/logout", {})
        self.assertEqual(status, 200)
        self.assertTrue(out["ok"])

        status, me = self._get("/api/me")
        self.assertEqual(status, 200)
        self.assertFalse(me["authenticated"])

        status, payload = self._get("/api/chart?code=DEMO01&period=10")
        self.assertEqual(status, 401)

    # ------------------------------------------------------------------ #
    # 既有业务路由（登录后）
    # ------------------------------------------------------------------ #

    def test_meta_payload(self) -> None:
        self._login()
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
        self._login()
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
        self._login()
        status, payload = self._get("/api/chart?code=DEMO01&period=10")
        self.assertEqual(status, 200)
        self.assertTrue(payload["candles"], "合成行情应返回非空 K 线")
        for key in ("signals", "pivots", "strokes", "fractals", "divergence_notes"):
            self.assertIn(key, payload)
        self.assertEqual(payload["code"], "DEMO01")
        self.assertEqual(payload["period"], "10")

    def test_chart_unknown_code_empty_fallback(self) -> None:
        self._login()
        status, payload = self._get("/api/chart?code=NO_SUCH_CODE&period=10")
        self.assertEqual(status, 200)
        self.assertIn("candles", payload)
        self.assertIn("error", payload)

    def test_portfolio_get_empty(self) -> None:
        self._login()
        status, payload = self._get("/api/portfolio")
        self.assertEqual(status, 200)
        self.assertEqual(payload["records"], [])

    def test_portfolio_add_watch_then_list(self) -> None:
        self._login()
        status, payload = self._post("/api/portfolio", {"action": "add-watch", "code": "DEMO02"})
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        records = payload["records"]
        self.assertTrue(any(r["code"] == "DEMO02" and r["status"] == "watchlist" for r in records))

        status, listed = self._get("/api/portfolio")
        self.assertEqual(status, 200)
        self.assertTrue(any(r["code"] == "DEMO02" for r in listed["records"]))

    def test_portfolio_add_hold_missing_fields_returns_400(self) -> None:
        self._login()
        status, payload = self._post(
            "/api/portfolio", {"action": "add-hold", "code": "DEMO03", "cost": 10.0}
        )
        self.assertEqual(status, 400)
        self.assertFalse(payload["ok"])
        self.assertIn("qty", payload["error"])

    def test_portfolio_close_missing_date_returns_400(self) -> None:
        self._login()
        status, payload = self._post(
            "/api/portfolio", {"action": "close", "code": "DEMO01"}
        )
        self.assertEqual(status, 400)
        self.assertFalse(payload["ok"])

    def test_unknown_route_returns_404(self) -> None:
        self._login()
        status, payload = self._get("/api/no-such-route")
        self.assertEqual(status, 404)
        self.assertFalse(payload["ok"])

    # ------------------------------------------------------------------ #
    # 配置管理
    # ------------------------------------------------------------------ #

    def test_config_get_strips_auth(self) -> None:
        self._login()
        status, payload = self._get("/api/config")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertNotIn("auth", payload["config"]["web"])

    def test_config_update_valid_and_rejects_illegal_key(self) -> None:
        self._login()
        status, payload = self._post("/api/config", {"history_days": 200})
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["config"]["history_days"], 200)

        status, payload = self._post("/api/config", {"notify": {"mode": "webhook"}})
        self.assertEqual(status, 400)
        self.assertFalse(payload["ok"])

    # ------------------------------------------------------------------ #
    # 修改密码路由（受保护）
    # ------------------------------------------------------------------ #

    def test_password_route_rejects_anonymous(self) -> None:
        status, payload = self._post("/api/password", {"old_password": "x", "new_password": "y123456"})
        self.assertEqual(status, 401)
        self.assertFalse(payload["ok"])

    def test_password_wrong_old_returns_400(self) -> None:
        self._login()
        status, payload = self._post(
            "/api/password",
            {"old_password": "wrong-old", "new_password": "newpass-1"},
        )
        self.assertEqual(status, 400)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"], "旧密码不正确")

    def test_password_success_updates_stored(self) -> None:
        self._login()
        old_plain = self._auth["password"]
        status, payload = self._post(
            "/api/password",
            {"old_password": old_plain, "new_password": "freshpass-9"},
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        stored = self.config["web"]["auth"]
        from chanlunascan.web.auth import verify_password

        self.assertTrue(verify_password("freshpass-9", stored))
        self.assertFalse(verify_password(old_plain, stored))

    # ------------------------------------------------------------------ #
    # 策略激活闭环：POST /api/config 设置 active profile
    # ------------------------------------------------------------------ #

    def test_config_post_sets_active_profile(self) -> None:
        self._login()
        status, payload = self._post(
            "/api/config",
            {"strategy": {"active": "balanced"}},
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["config"]["strategy"]["active"], "balanced")

        status, profiles = self._get("/api/profiles")
        self.assertEqual(status, 200)
        self.assertEqual(profiles["active"], "balanced")

    # ------------------------------------------------------------------ #
    # 策略对比
    # ------------------------------------------------------------------ #

    def test_profiles_contains_default(self) -> None:
        self._login()
        status, payload = self._get("/api/profiles")
        self.assertEqual(status, 200)
        ids = [p["id"] for p in payload["profiles"]]
        self.assertIn("default", ids)
        self.assertEqual(payload["active"], "default")

    def test_compare_returns_table_and_results(self) -> None:
        self._login()
        status, payload = self._get("/api/compare?run=1")
        self.assertEqual(status, 200)
        self.assertTrue(payload["table"])
        self.assertTrue(payload["results"])
        row = payload["table"][0]
        for key in (
            "profile_id", "name", "description", "trade_count", "wins", "losses",
            "win_rate", "profit_factor", "max_drawdown", "total_return", "final_equity",
            "score", "recommended",
        ):
            self.assertIn(key, row)
        # results 项同样带 score / recommended。
        self.assertIn("score", payload["results"][0])
        self.assertIn("recommended", payload["results"][0])

    def test_compare_profile_filter(self) -> None:
        self._login()
        status, payload = self._get("/api/compare?run=1&profile=default")
        self.assertEqual(status, 200)
        for item in payload["results"]:
            self.assertEqual(item["profile_id"], "default")

    def test_compare_table_has_score_and_recommended(self) -> None:
        self._login()
        status, payload = self._get("/api/compare?run=1")
        self.assertEqual(status, 200)
        self.assertTrue(payload["table"])
        row = payload["table"][0]
        self.assertIn("score", row)
        self.assertIn("recommended", row)
        self.assertIsInstance(row["recommended"], bool)
        self.assertTrue(payload["results"])
        result = payload["results"][0]
        self.assertIn("score", result)
        self.assertIn("recommended", result)

    # ------------------------------------------------------------------ #
    # 策略激活闭环：POST /api/config 设置 strategy.active
    # ------------------------------------------------------------------ #

    def test_config_post_active_profile_closed_loop(self) -> None:
        self._login()
        status, profiles = self._get("/api/profiles")
        self.assertEqual(status, 200)
        self.assertEqual(profiles["active"], "default")
        available = [p["id"] for p in profiles["profiles"]]
        target = "balanced" if "balanced" in available else available[1]

        status, saved = self._post(
            "/api/config", {"strategy": {"active": target}}
        )
        self.assertEqual(status, 200)
        self.assertTrue(saved["ok"])
        self.assertEqual(saved["config"]["strategy"]["active"], target)

        status, after = self._get("/api/profiles")
        self.assertEqual(status, 200)
        self.assertEqual(after["active"], target)

    # ------------------------------------------------------------------ #
    # 修改密码路由
    # ------------------------------------------------------------------ #

    def test_password_anonymous_rejected(self) -> None:
        status, payload = self._post(
            "/api/password", {"old_password": "x", "new_password": "y123456"}
        )
        self.assertEqual(status, 401)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"], "unauthorized")

    def test_password_change_old_invalid_new_login_ok(self) -> None:
        from chanlunascan.web.auth import verify_password

        self._login()
        new_password = "rotated-pass-9"
        status, payload = self._post(
            "/api/password",
            {
                "old_password": self._auth["password"],
                "new_password": new_password,
            },
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])

        # 旧密码登录应失效。
        status, old_login = self._post(
            "/api/login",
            {"user": self._auth["user"], "password": self._auth["password"]},
        )
        self.assertEqual(status, 401)
        self.assertFalse(old_login["ok"])

        # 新密码登录应成功。
        status, new_login = self._post(
            "/api/login",
            {"user": self._auth["user"], "password": new_password},
        )
        self.assertEqual(status, 200)
        self.assertTrue(new_login["ok"])

        # 新哈希已落盘，旧明文无法通过校验。
        import json as _json
        persisted = _json.loads(Path(self._config_file).read_text(encoding="utf-8"))
        stored = persisted["web"]["auth"]
        self.assertTrue(verify_password(new_password, stored))
        self.assertFalse(verify_password(self._auth["password"], stored))

    def test_password_too_short_returns_400(self) -> None:
        self._login()
        status, payload = self._post(
            "/api/password",
            {"old_password": self._auth["password"], "new_password": "abc"},
        )
        self.assertEqual(status, 400)
        self.assertFalse(payload["ok"])

    # ------------------------------------------------------------------ #
    # 报表历史
    # ------------------------------------------------------------------ #

    def test_reports_empty_then_archived_count(self) -> None:
        from chanlunascan.report.archive import archive_report

        self._login()
        status, payload = self._get("/api/reports")
        self.assertEqual(status, 200)
        self.assertEqual(payload["reports"], [])

        fake_output = {
            "report": {
                "window": {"end_date": "2025-12-31"},
                "buy_candidates": {"buy1": [{"code": "DEMO01"}], "buy2": []},
                "sell_candidates": {"sell1": [], "sell2": []},
                "watchlist": [{"code": "DEMO02"}],
                "errors": [],
            },
            "markdown": "# report",
            "html": None,
        }
        archive_report(fake_output, self.config["report"]["out_dir"])

        status, payload = self._get("/api/reports")
        self.assertEqual(status, 200)
        self.assertEqual(len(payload["reports"]), 1)
        counts = payload["reports"][0]["counts"]
        self.assertEqual(counts["buy"], 1)
        self.assertEqual(counts["watchlist"], 1)

        date = payload["reports"][0]["date"]
        status, detail = self._get(f"/api/reports?date={date}")
        self.assertEqual(status, 200)
        self.assertIsNotNone(detail["report"])

    # ------------------------------------------------------------------ #
    # 原始数据导出
    # ------------------------------------------------------------------ #

    def test_export_json_and_csv(self) -> None:
        self._login()
        status, payload = self._get("/api/export?code=DEMO01&period=10&format=json")
        self.assertEqual(status, 200)
        self.assertEqual(payload["code"], "DEMO01")
        self.assertIn("records", payload)
        self.assertIn("count", payload)

        # CSV 通过原始请求读取文本表头。
        req = urllib.request.Request(
            self._url("/api/export?code=DEMO01&period=10&format=csv"), method="GET"
        )
        with self._opener.open(req, timeout=5) as resp:
            self.assertEqual(resp.headers.get("Content-Type"), "text/csv; charset=utf-8")
            csv_text = resp.read().decode("utf-8")
        header = csv_text.splitlines()[0]
        for column in ("date", "open", "high", "low", "close", "volume"):
            self.assertIn(column, header)



if __name__ == "__main__":
    unittest.main()
