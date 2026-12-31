"""只读 /api/universe 接口：鉴权、复用快照模块、缺库降级。"""

from __future__ import annotations

import http.cookiejar
import json
import sqlite3
import tempfile
import threading
import urllib.error
import urllib.request
import unittest
from pathlib import Path

import _path  # noqa: F401

from chanlunascan.config import load_config
from chanlunascan.web.auth import ensure_auth
from chanlunascan.web.server import run_server

DDL = """
CREATE TABLE stock_master (
    wind_code TEXT PRIMARY KEY, name TEXT, exchange TEXT, board TEXT,
    list_date TEXT, industry TEXT, is_st TEXT, trade_status TEXT,
    source TEXT, active_flag INTEGER
);
CREATE TABLE kline_agg (
    wind_code TEXT NOT NULL, trade_date TEXT NOT NULL, period TEXT NOT NULL,
    open REAL, close REAL, high REAL, low REAL, volume REAL, amount REAL,
    turnover_rate REAL, avg_price REAL, adjustment_type TEXT, source TEXT,
    fetched_at TEXT
);
"""


class TestUniverseAPI(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name)
        self.db = tmp / "market.sqlite"
        conn = sqlite3.connect(self.db)
        conn.executescript(DDL)
        conn.execute(
            "INSERT INTO stock_master VALUES (?,?,?,?,?,?,?,?,?,?)",
            ("000001.SZ", "平安银行", "SZ", "主板", "1991-04-03",
             "银行", "否", "正常交易中", "list_csv", 1),
        )
        conn.execute(
            "INSERT INTO kline_agg VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("000001.SZ", "2026-12-30", "10", 10.0, 10.1, 10.2, 9.9,
             1000.0, None, None, None, "2", "sina_public",
             "2026-12-30T16:00:00+08:00"),
        )
        conn.commit()
        conn.close()

        self.config = load_config(None)
        self.config["data"]["provider"] = "sample"
        self.config["data"]["sqlite_path"] = str(self.db)
        self.config["data"]["cache_dir"] = str(tmp / "cache")
        self.config["report"]["out_dir"] = str(tmp / "reports")
        self.config["tracking"]["ledger_file"] = str(tmp / "ledger.json")
        self.config["portfolio"]["file"] = str(tmp / "portfolio.json")
        self.config["pool"]["codes"] = []
        self.config["schedule"]["enabled"] = False
        self._auth = ensure_auth(self.config["web"])
        self.httpd = run_server(
            self.config, host="127.0.0.1", port=0,
            config_path=str(tmp / "user_config.json"),
        )
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self._jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self._jar)
        )

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)
        self._tmp.cleanup()

    def _get(self, path: str) -> tuple[int, dict]:
        try:
            with self.opener.open(
                f"http://127.0.0.1:{self.port}{path}", timeout=5
            ) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def _login(self) -> None:
        data = json.dumps({
            "user": self._auth["user"], "password": self._auth["password"],
        }).encode("utf-8")
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/login",
            data=data, headers={"Content-Type": "application/json"},
        )
        with self.opener.open(req, timeout=5) as resp:
            self.assertEqual(resp.status, 200)

    def test_anonymous_rejected(self) -> None:
        status, payload = self._get("/api/universe?date=2026-12-31")
        self.assertEqual(status, 401)
        self.assertFalse(payload["ok"])

    def test_authenticated_snapshot(self) -> None:
        self._login()
        status, payload = self._get("/api/universe?date=2026-12-31")
        self.assertEqual(status, 200)
        self.assertEqual(payload["snapshot_date"], "2026-12-31")
        self.assertEqual(len(payload["rows"]), 1)
        row = payload["rows"][0]
        self.assertEqual(row["wind_code"], "000001.SZ")
        self.assertEqual(row["tradability_proxy"], "quoted_tradable_proxy")
        self.assertIn("quality", payload)
        self.assertFalse(payload["truncated"])

    def test_limit_truncation(self) -> None:
        self._login()
        status, payload = self._get("/api/universe?limit=0")
        # limit 被钳制到 >=1
        self.assertEqual(status, 200)
        self.assertEqual(len(payload["rows"]), 1)


if __name__ == "__main__":
    unittest.main()
