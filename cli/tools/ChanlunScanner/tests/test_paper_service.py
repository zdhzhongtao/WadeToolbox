"""模拟盘服务：建任务、成交、费用、T+1、拒单、账本、幂等、清理保护。

全部使用合成数据与临时 SQLite，不依赖 2.33GB 行情库、不联网。
"""

from __future__ import annotations

import csv
import sqlite3
import tempfile
import unittest
from pathlib import Path

import _path  # noqa: F401

from chanlunascan.paper_trading import db as db_mod
from chanlunascan.paper_trading.market import DataFrameDayStream
from chanlunascan.paper_trading.service import PaperService
from chanlunascan.notify.webhook import WebhookDelivery
from chanlunascan.paper_trading.synthetic import (
    generate_synthetic_panel,
    ma_cross_events,
    normalize_code,
)


class PaperServiceTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db = Path(self._tmp.name) / "paper.db"
        self.reports = Path(self._tmp.name) / "reports"
        self.svc = PaperService(self.db, report_dir=self.reports)
        self.df = generate_synthetic_panel(n_codes=3, n_days=120,
                                           start_date="2024-01-02")
        self.events = ma_cross_events(self.df)

    def tearDown(self) -> None:
        self.svc.close()
        self._tmp.cleanup()

    def _create(self, **overrides) -> str:
        name = overrides.pop("name", "unit-demo")
        universe = overrides.pop(
            "universe", ["600000", "600001", "600002"]
        )
        job = self.svc.create_job(
            name=name,
            universe=universe,
            initial_cash=1_000_000,
            start_date="2024-01-02",
            end_date="2024-12-31",
            **overrides,
        )
        return job["id"]

    def _run(self, job_id: str, *, svc=None, **kw):
        runner = svc or self.svc
        return runner.start_job(
            job_id, df=self.df, events=self.events,
            start="2024-01-02", end="2024-12-31", **kw)

    def _notify_service(self, calls, *, alert_on="all", url="http://example.test/hook",
                        poster=None):
        delivery = WebhookDelivery(
            url,
            state_dir=self.reports / "notify-state",
            backoff=(0, 0, 0),
            sleep_fn=lambda _seconds: None,
            poster=poster or (lambda posted_url, payload, timeout: (
                calls.append((posted_url, payload)) or (True, "HTTP 200")
            )),
        )
        svc = PaperService(
            self.db,
            report_dir=self.reports,
            alert_webhook_url=url,
            alert_on=alert_on,
            notify_state_dir=self.reports / "notify-state",
            webhook_delivery=delivery,
        )
        self.addCleanup(svc.close)
        return svc

    def _create_job_with(self, svc, name):
        return svc.create_job(
            name=name, universe=["600000"], initial_cash=1_000_000,
            start_date="2024-01-02", end_date="2024-12-31",
        )["id"]

    def test_success_notification_skipped_by_default_and_sent_when_enabled(self):
        jid = self._create()
        result = self._run(jid)
        self.assertEqual(
            result["notification"]["status"], "skipped",
        )
        self.assertEqual(
            result["notification"]["reason"], "alert_webhook_url_not_configured",
        )

        disabled = self._notify_service([], alert_on="failure")
        jid = self._create_job_with(disabled, "notify-success-disabled")
        result = self._run(jid, svc=disabled)
        self.assertEqual(
            result["notification"]["reason"], "success_notify_disabled",
        )

        calls: list[tuple[str, dict]] = []
        enabled = self._notify_service(calls, alert_on="all")
        jid = self._create_job_with(enabled, "notify-success")
        result = self._run(jid, svc=enabled)
        self.assertEqual(result["notification"]["status"], "delivered")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], "http://example.test/hook")
        self.assertEqual(calls[0][1]["event_type"], "paper_job_run_terminal")
        self.assertEqual(calls[0][1]["status"], "success")
        self.assertEqual(calls[0][1]["run_id"], result["run_id"])

    def test_failure_notification_is_sent_before_reraise(self):
        calls: list[tuple[str, dict]] = []
        svc = self._notify_service(calls, alert_on="failure")
        jid = self._create_job_with(svc, "notify-failure")
        with self.assertRaises(RuntimeError):
            self._run(
                jid, svc=svc, engine_name="daily", crash_after_days=1,
            )
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1]["status"], "failed")
        self.assertIn("error_summary", calls[0][1])

    def test_notification_dispatch_failure_does_not_mask_run_error(self):
        def bad_poster(url, payload, timeout):
            raise OSError("network unavailable")

        svc = self._notify_service([], poster=bad_poster)
        jid = self._create_job_with(svc, "notify-dispatch-error")
        result = self._run(jid, svc=svc)
        self.assertEqual(result["notification"]["status"], "failed")
        self.assertEqual(
            result["notification"]["last_error"],
            "OSError: network unavailable",
        )

    def test_create_and_persist_fills_fees_t1(self):
        jid = self._create()
        result = self._run(jid)
        self.assertEqual(result["status"], "completed")
        self.assertGreater(result["counts"]["fills"], 0)

        con = sqlite3.connect(self.db)
        con.row_factory = sqlite3.Row
        orders = con.execute("SELECT * FROM orders").fetchall()
        fills = con.execute("SELECT * FROM fills").fetchall()
        self.assertGreaterEqual(len(fills), 2)
        # 整数手
        for f in fills:
            self.assertEqual(f["shares"] % 100, 0)
        # 卖出有印花税；所有成交佣金为正
        sell_fee = [f for f in fills if f["stamp_tax"] > 0]
        self.assertTrue(sell_fee, "应至少有一笔卖出印花税")
        self.assertTrue(all(f["commission"] > 0 for f in fills))
        # T+1：每笔买入成交日都严格晚于该代码此前最近的入场信号日。
        ev = self.events[self.events["side"] == "entry"]
        # fills 表无 side 列，用 orders 关联判断买入。
        buy_dates_by_code: dict[str, list[str]] = {}
        for r in con.execute(
                "SELECT o.wind_code c, f.fill_date d FROM fills f "
                "JOIN orders o ON o.id=f.order_id WHERE o.side='buy'"):
            buy_dates_by_code.setdefault(r["c"], []).append(r["d"])
        for code, dates in buy_dates_by_code.items():
            sig_dates = ev[ev["code"] == code]["date"].astype(str).tolist()
            for fd in dates:
                prior = [sd for sd in sig_dates if sd < fd]
                self.assertTrue(prior, f"{code} 买入 {fd} 缺少更早的入场信号（T+1 违规）")
                self.assertGreater(fd, max(prior))
        # 权益快照覆盖整个窗口
        n_eq = con.execute("SELECT COUNT(*) FROM equity_snapshots").fetchone()[0]
        self.assertEqual(n_eq, len(self.df["trade_date"].unique()))
        # 现金流水连续性 + 余额回填
        ledger = con.execute(
            "SELECT amount,balance_after FROM cash_ledger "
            "ORDER BY trade_date,id").fetchall()
        self.assertTrue(all(r["balance_after"] is not None for r in ledger))
        prev = 1_000_000.0
        for r in ledger:
            self.assertAlmostEqual(prev + r["amount"], r["balance_after"], places=1)
            prev = r["balance_after"]
        eq_cash = con.execute(
            "SELECT cash FROM equity_snapshots ORDER BY trade_date DESC LIMIT 1"
        ).fetchone()[0]
        self.assertAlmostEqual(prev, eq_cash, delta=1.0)  # 四舍五入近似
        con.close()

    def test_report_exports_trades_cash_equity_and_positions(self):
        jid = self._create()
        self._run(jid)
        report = self.svc.build_report([jid])
        paths = report["paths"]
        for key in ("summary_csv", "equity_csv", "trades_csv", "cash_csv",
                    "positions_csv", "markdown", "html"):
            self.assertTrue(Path(paths[key]).exists(), key)
            self.assertGreater(Path(paths[key]).stat().st_size, 0, key)

        with Path(paths["trades_csv"]).open(encoding="utf-8-sig", newline="") as fh:
            trades = list(csv.DictReader(fh))
        with Path(paths["cash_csv"]).open(encoding="utf-8-sig", newline="") as fh:
            cash = list(csv.DictReader(fh))
        with Path(paths["equity_csv"]).open(encoding="utf-8-sig", newline="") as fh:
            equity = list(csv.DictReader(fh))
        self.assertGreater(len(trades), 0)
        self.assertGreater(len(cash), 0)
        self.assertEqual(len(equity), len(self.df["trade_date"].unique()))
        self.assertIn("side", trades[0])
        self.assertIn("commission", trades[0])
        self.assertIn("balance_after", cash[0])
        self.assertIn("drawdown", equity[0])

    def test_idempotent_rerun_no_duplicate(self):
        jid = self._create()
        first = self._run(jid)
        n_orders_1 = first["counts"]["orders"]
        self.assertGreater(n_orders_1, 0)
        second = self.svc.resume_job(
            jid, df=self.df, events=self.events,
            start="2024-01-02", end="2024-12-31")
        self.assertEqual(second["counts"]["orders"], 0)
        self.assertEqual(second["counts"]["fills"], 0)
        self.assertEqual(second["counts"]["equity"], 0)

        con = sqlite3.connect(self.db)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM orders").fetchone()[0],
                         n_orders_1)
        # 幂等键唯一约束存在且未被破坏
        self.assertEqual(
            con.execute("SELECT COUNT(DISTINCT idempotency_key) FROM orders").fetchone()[0],
            n_orders_1)
        con.close()

    def test_daily_crash_resume_is_incremental_and_consistent(self):
        jid = self._create()
        with self.assertRaises(RuntimeError):
            self.svc.start_job(
                jid, df=self.df, events=self.events,
                start="2024-01-02", end="2024-12-31",
                engine_name="daily",
                market_meta={"source": "unit-test"},
                crash_after_days=20)

        con = sqlite3.connect(self.db)
        watermark = con.execute(
            "SELECT MAX(trade_date) FROM equity_snapshots WHERE job_id=?",
            (jid,)).fetchone()[0]
        self.assertIsNotNone(watermark)
        date_col = {
            "fills": "fill_date",
            "cash_ledger": "trade_date",
            "equity_snapshots": "trade_date",
        }
        before = {
            table: con.execute(
                f"SELECT COUNT(*) FROM {table} WHERE job_id=? AND "
                f"{date_col[table]}<=?",
                (jid, watermark)).fetchone()[0]
            for table in date_col
        }
        con.close()

        result = self.svc.resume_job(
            jid, df=self.df, events=self.events,
            engine_name="daily", market_meta={"source": "unit-test"})
        self.assertEqual(result["status"], "completed")
        self.assertEqual(
            result["watermark"], str(self.df["trade_date"].max()))

        con = sqlite3.connect(self.db)
        run = con.execute(
            "SELECT status,error_summary FROM job_runs WHERE id=?",
            (result["run_id"],),
        ).fetchone()
        self.assertEqual(run[0], "success")
        self.assertIsNone(run[1])
        for table in date_col:
            count = con.execute(
                f"SELECT COUNT(*) FROM {table} WHERE job_id=? AND "
                f"{date_col[table]}<=?",
                (jid, watermark)).fetchone()[0]
            self.assertEqual(count, before[table],
                             f"checkpoint 前的 {table} 被重复写入")
        self.assertEqual(
            con.execute(
                "SELECT COUNT(*) FROM equity_snapshots WHERE job_id=?",
                (jid,)).fetchone()[0],
            self.df["trade_date"].nunique())
        bad_fills = con.execute(
            """
            SELECT COUNT(*)
            FROM fills f
            JOIN orders o ON o.id = f.order_id
            WHERE f.shares > o.requested_shares
               OR f.shares != o.filled_shares
            """).fetchone()[0]
        self.assertEqual(bad_fills, 0)
        ledger = con.execute(
            "SELECT amount,balance_after FROM cash_ledger "
            "WHERE job_id=? ORDER BY rowid", (jid,)).fetchall()
        prev = 1_000_000.0
        for amount, balance_after in ledger:
            self.assertAlmostEqual(
                prev + amount, balance_after, places=1)
            prev = balance_after
        source = con.execute(
            "SELECT param_value FROM job_parameters "
            "WHERE job_id=? AND param_key='market_source'", (jid,)).fetchone()
        self.assertIsNotNone(source)
        con.close()

    def test_streaming_daily_filters_to_persisted_universe(self):
        jid = self._create(name="subset-universe", universe=["600000"])
        result = self.svc.start_job(
            jid,
            start="2024-01-02",
            end="2024-12-31",
            engine_name="daily",
            stream_source=DataFrameDayStream(self.df),
        )
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["counts"]["codes"], 1)

        con = sqlite3.connect(self.db)
        try:
            for table in ("signal_events", "orders", "fills", "positions"):
                codes = {
                    row[0]
                    for row in con.execute(
                        f"SELECT DISTINCT wind_code FROM {table} "
                        "WHERE job_id=?",
                        (jid,),
                    )
                }
                self.assertTrue(
                    codes <= {normalize_code("600000")},
                    f"{table} 出现任务股票池外代码：{codes}",
                )
        finally:
            con.close()

    def test_streaming_daily_matches_batch_daily(self):
        batch_id = self._create(name="batch-daily")
        stream_id = self._create(name="stream-daily")
        batch = self.svc.start_job(
            batch_id, df=self.df, events=self.events,
            start="2024-01-02", end="2024-12-31",
            engine_name="daily", market_meta={"source": "unit-batch"})
        stream_source = DataFrameDayStream(self.df)
        streamed = self.svc.start_job(
            stream_id, start="2024-01-02", end="2024-12-31",
            engine_name="daily", market_meta={"source": "unit-stream"},
            stream_source=stream_source)

        self.assertTrue(streamed["streaming"])
        self.assertEqual(
            batch["counts"]["fills"], streamed["counts"]["fills"])
        self.assertEqual(
            batch["counts"]["equity"], streamed["counts"]["equity"])

        def ledger_snapshot(job_id):
            con = sqlite3.connect(self.db)
            try:
                equity = con.execute(
                    "SELECT trade_date,cash,market_value,equity,"
                    "position_count FROM equity_snapshots "
                    "WHERE job_id=? ORDER BY trade_date", (job_id,)).fetchall()
                fills = con.execute(
                    """
                    SELECT f.fill_date,o.wind_code,o.side,f.shares,
                           f.fill_price,f.commission,f.stamp_tax
                    FROM fills f JOIN orders o ON o.id=f.order_id
                    WHERE f.job_id=? ORDER BY f.fill_date,o.wind_code,o.side
                    """, (job_id,)).fetchall()
                return equity, fills
            finally:
                con.close()

        batch_equity, batch_fills = ledger_snapshot(batch_id)
        stream_equity, stream_fills = ledger_snapshot(stream_id)
        self.assertEqual(batch_equity, stream_equity)
        self.assertEqual(batch_fills, stream_fills)

    def test_streaming_crash_resume_uses_watermark_and_warmup(self):
        baseline_id = self._create(name="stream-baseline")
        crash_id = self._create(name="stream-crash-resume")
        baseline = self.svc.start_job(
            baseline_id, start="2024-01-02", end="2024-12-31",
            engine_name="daily",
            stream_source=DataFrameDayStream(self.df))

        with self.assertRaises(RuntimeError):
            self.svc.start_job(
                crash_id, start="2024-01-02", end="2024-12-31",
                engine_name="daily", crash_after_days=20,
                stream_source=DataFrameDayStream(self.df))

        con = sqlite3.connect(self.db)
        watermark = con.execute(
            "SELECT MAX(trade_date) FROM equity_snapshots WHERE job_id=?",
            (crash_id,)).fetchone()[0]
        con.close()
        self.assertIsNotNone(watermark)

        resumed = self.svc.resume_job(
            crash_id, engine_name="daily",
            stream_source=DataFrameDayStream(self.df))
        self.assertEqual(resumed["status"], "completed")
        self.assertEqual(resumed["watermark"], str(self.df["trade_date"].max()))

        def snapshot(job_id):
            con = sqlite3.connect(self.db)
            try:
                equity = con.execute(
                    "SELECT trade_date,cash,market_value,equity,"
                    "position_count FROM equity_snapshots "
                    "WHERE job_id=? ORDER BY trade_date", (job_id,)).fetchall()
                fills = con.execute(
                    """
                    SELECT f.fill_date,o.wind_code,o.side,f.shares,
                           f.fill_price,f.commission,f.stamp_tax
                    FROM fills f JOIN orders o ON o.id=f.order_id
                    WHERE f.job_id=? ORDER BY f.fill_date,o.wind_code,o.side
                    """, (job_id,)).fetchall()
                signals = con.execute(
                    "SELECT wind_code,signal_date,kind FROM signal_events "
                    "WHERE job_id=? ORDER BY signal_date,wind_code,kind",
                    (job_id,)).fetchall()
                return equity, fills, signals
            finally:
                con.close()

        base = snapshot(baseline_id)
        recovered = snapshot(crash_id)
        self.assertEqual(base[0], recovered[0])
        self.assertEqual(base[1], recovered[1])
        self.assertEqual(base[2], recovered[2])

    def test_reset_archives_ledger_and_allows_full_rerun(self):
        jid = self._create(name="reset-demo")
        first = self.svc.start_job(
            jid, df=self.df, events=self.events,
            start="2024-01-02", end="2024-12-31", engine_name="daily")
        self.assertGreater(first["counts"]["orders"], 0)
        con = sqlite3.connect(self.db)
        orders_before = con.execute(
            "SELECT COUNT(*) FROM orders WHERE job_id=?", (jid,)).fetchone()[0]
        con.close()

        with self.assertRaises(ValueError):
            self.svc.reset_job_ledger(jid, "WRONG-CONFIRM")

        result = self.svc.reset_job_ledger(jid, "reset-demo")
        self.assertTrue(result["archive_path"].endswith(".sqlite"))
        self.assertEqual(result["deleted_counts"]["orders"], orders_before)

        con = sqlite3.connect(self.db)
        for table in ("orders", "fills", "cash_ledger", "positions",
                      "equity_snapshots", "signal_events"):
            self.assertEqual(
                con.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE job_id=?",
                    (jid,)).fetchone()[0], 0)
        job = con.execute(
            "SELECT status,last_trade_date,last_run_id FROM paper_jobs WHERE id=?",
            (jid,)).fetchone()
        self.assertEqual(job[0], "draft")
        self.assertIsNone(job[1])
        self.assertIsNone(job[2])
        con.close()

        archive = sqlite3.connect(result["archive_path"])
        self.assertGreater(
            archive.execute(
                "SELECT COUNT(*) FROM orders WHERE job_id=?", (jid,)).fetchone()[0],
            0)
        archive.close()

        rerun = self.svc.start_job(
            jid, df=self.df, events=self.events,
            start="2024-01-02", end="2024-12-31", engine_name="daily")
        self.assertEqual(rerun["status"], "completed")
        self.assertEqual(
            rerun["counts"]["equity"], self.df["trade_date"].nunique())

    def test_liquidity_rejection(self):
        jid = self._create(liquidity={
            "amount_window": 20, "min_amount": 1e12,
            "max_turnover": 30.0, "use_volume_proxy": True,
            "require_liquidity": True})
        result = self._run(jid)
        self.assertGreater(result["rejects"], 0)
        con = sqlite3.connect(self.db)
        rejected = con.execute(
            "SELECT COUNT(*) FROM orders WHERE status='rejected'").fetchone()[0]
        fills = con.execute("SELECT COUNT(*) FROM fills").fetchone()[0]
        self.assertGreater(rejected, 0)
        self.assertEqual(fills, 0)
        con.close()

    def test_pause_stop_lifecycle(self):
        jid = self._create()
        self._run(jid)
        # completed 不能 pause/stop
        with self.assertRaises(ValueError):
            self.svc.pause_job(jid)
        with self.assertRaises(ValueError):
            self.svc.stop_job(jid)
        # 模拟运行中：running -> paused -> stopped
        con = sqlite3.connect(self.db)
        con.execute("UPDATE paper_jobs SET status='running' WHERE id=?", (jid,))
        con.commit()
        con.close()
        self.assertEqual(self.svc.pause_job(jid)["status"], "paused")
        self.assertEqual(self.svc.stop_job(jid)["status"], "stopped")
        # stop 后可 resume（窗口幂等重算）
        self.svc.resume_job(
            jid, df=self.df, events=self.events,
            start="2024-01-02", end="2024-12-31")
        self.assertEqual(self.svc.get_job(jid)["status"], "completed")

    def test_cleanup_preview_soft_hard_and_audit(self):
        jid = self._create()
        self._run(jid)
        preview = self.svc.preview_cleanup(jid)
        self.assertIn("orders", preview["child_counts"])
        self.assertGreater(preview["child_counts"]["orders"], 0)

        # 错误确认文本必须被拒
        with self.assertRaises(ValueError):
            self.svc.hard_delete_job(jid, "NOT-THE-NAME")
        # 软删除后列表默认隐藏
        self.svc.soft_delete_job(jid)
        self.assertEqual([j["id"] for j in self.svc.list_jobs()], [])
        # 软删后 get_job 默认过滤，抛 KeyError
        with self.assertRaises(KeyError):
            self.svc.get_job(jid)
        # 恢复后硬删
        con = sqlite3.connect(self.db)
        con.execute("UPDATE paper_jobs SET deleted_at=NULL WHERE id=?", (jid,))
        con.commit()
        con.close()
        name = self.svc.get_job(jid)["name"]
        out = self.svc.hard_delete_job(jid, name)
        self.assertEqual(out["mode"], "hard")
        self.assertTrue(out["job_runs_retained"])
        con = sqlite3.connect(self.db)
        self.assertEqual(con.execute(
            "SELECT COUNT(*) FROM paper_jobs WHERE id=?", (jid,)).fetchone()[0], 0)
        # job_runs 保留并置空 job_id（系统审计）
        self.assertGreaterEqual(con.execute(
            "SELECT COUNT(*) FROM job_runs WHERE job_id IS NULL").fetchone()[0], 1)
        audit = con.execute(
            "SELECT scope,confirm_text FROM cleanup_audit WHERE job_id=?",
            (jid,)).fetchall()
        self.assertTrue(any(r[0] == "job_hard_delete" for r in audit))
        con.close()

    def test_report_files_and_metrics(self):
        jid = self._create()
        self._run(jid)
        out = self.svc.build_report([jid])
        for key in ("summary_csv", "equity_csv", "markdown", "html"):
            p = Path(out["paths"][key])
            self.assertTrue(p.exists())
        m = out["metrics"][0]
        for key in ("total_return", "max_drawdown", "sharpe", "fees",
                    "rejects", "win_rate", "fills"):
            self.assertIn(key, m)
        self.assertIn("不自动下单", out["disclaimer"])

    def test_forbidden_market_db_name(self):
        with self.assertRaises(ValueError):
            db_mod.resolve_db_path("/data/market_archive.sqlite")
        self.assertTrue(db_mod.is_market_archive_path(
            "/x/market_archive.sqlite-wal"))


if __name__ == "__main__":
    unittest.main()
