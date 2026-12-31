from __future__ import annotations

import json
import warnings
from pathlib import Path

import pandas as pd

from chanlunascan.paper_trading.fit import score_panel
from chanlunascan.paper_trading.service import PaperService
from chanlunascan.paper_trading.strategies import (
    RollingStrategySignals,
    canonical_strategy_name,
    generate_strategy_events,
)
from chanlunascan.paper_trading.synthetic import generate_synthetic_panel
from chanlunascan.strategy_lab.bt.strategies import _concat_events


def test_catalog_aliases_and_event_adapter():
    assert canonical_strategy_name("EMA_Cross") == "ema"
    assert canonical_strategy_name("ma-cross") == "strict-lab"
    df = generate_synthetic_panel(n_codes=2, n_days=120,
                                  start_date="2024-01-02",
                                  codes=["600000", "000001"])
    events = generate_strategy_events(df, "ema", {"fast": 12, "slow": 26})
    assert list(events.columns) == [
        "code", "date", "side", "strength", "reason", "signal_price"]
    assert set(events["side"]).issubset({"entry", "exit"})

    roller = RollingStrategySignals("macd", {"fast": 12, "slow": 26, "signal": 9})
    day = df[df["trade_date"] == df["trade_date"].max()]
    # 首日窗口不足时应安全返回空事件，不抛异常。
    assert roller.update(day, str(day["trade_date"].iloc[0])).empty


def test_concat_events_ignores_empty_frames_without_warning():
    columns = ["date", "side", "strength", "reason", "signal_price"]
    empty = pd.DataFrame(columns=columns)
    nonempty = pd.DataFrame({
        "date": ["2024-01-02"],
        "side": ["entry"],
        "strength": [0.7],
        "reason": ["test"],
        "signal_price": [10.0],
    })
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", FutureWarning)
        out = _concat_events(empty, nonempty)
    assert len(out) == 1
    assert not any(
        "DataFrame concatenation" in str(warning.message)
        for warning in caught
    )


def test_strategy_versions_are_immutable_and_reused(tmp_path: Path):
    svc = PaperService(tmp_path / "paper.db", report_dir=tmp_path / "reports")
    try:
        first = svc.create_job(
            "ema-a", universe=["600000"], start_date="2024-01-02", end_date="2024-06-30",
            strategy_name="ema", strategy_params={"fast": 12, "slow": 26})
        second = svc.create_job(
            "ema-b", universe=["600000"], start_date="2024-01-02", end_date="2024-06-30",
            strategy_name="ema", strategy_params={"fast": 12, "slow": 26})
        changed = svc.create_job(
            "ema-c", universe=["600000"], start_date="2024-01-02", end_date="2024-06-30",
            strategy_name="ema", strategy_params={"fast": 8, "slow": 21})
        assert first["strategy_version_id"] == second["strategy_version_id"]
        assert first["strategy_version_id"] != changed["strategy_version_id"]
        versions = svc.con.execute(
            "SELECT version,params_json,fingerprint FROM strategy_versions "
            "WHERE strategy_id='strat_ema' ORDER BY version").fetchall()
        assert [r["version"] for r in versions] == [1, 2]
        assert all(r["fingerprint"] for r in versions)
    finally:
        svc.close()


def test_daily_run_uses_selected_research_strategy(tmp_path: Path):
    svc = PaperService(tmp_path / "paper.db", report_dir=tmp_path / "reports")
    try:
        job = svc.create_job(
            "ema-run", universe=["600000", "600001"],
            start_date="2024-01-02", end_date="2024-06-30",
            strategy_name="ema", strategy_params={"fast": 12, "slow": 26})
        df = generate_synthetic_panel(
            n_codes=2, n_days=120, start_date="2024-01-02",
            codes=["600000", "600001"])
        result = svc.start_job(
            job["id"], df=df, events=None, start="2024-01-02",
            end="2024-06-30", engine_name="daily")
        assert result["status"] == "completed"
        row = svc.con.execute(
            "SELECT confirm_mode,exec_note FROM signal_events "
            "WHERE job_id=? LIMIT 1", (job["id"],)).fetchone()
        if row is not None:
            assert row["confirm_mode"] == "ema_research_close_approx"
            assert "ema 研究策略" in row["exec_note"]
    finally:
        svc.close()


def test_fit_scores_and_database_export(tmp_path: Path):
    df = generate_synthetic_panel(n_codes=3, n_days=180,
                                  start_date="2023-01-02",
                                  codes=["600000", "600001", "600002"])
    scores = score_panel(df, snapshot_date="2024-06-30")
    assert len(scores) == 3 * 5
    assert all(0 <= r["score"] <= 100 for r in scores)
    assert all(r["reasons"] for r in scores)

    svc = PaperService(tmp_path / "paper.db", report_dir=tmp_path / "reports")
    try:
        manifest = svc.export_database(tmp_path / "export")
        assert (tmp_path / "export" / "manifest.json").exists()
        assert (tmp_path / "export" / "paper_trading_dump.sql").exists()
        assert manifest["tables"]["strategy_versions"]["rows"] == 0
    finally:
        svc.close()
