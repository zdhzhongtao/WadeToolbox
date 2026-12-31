from __future__ import annotations

from pathlib import Path

from chanlunascan.paper_trading.cli import _job_universe_codes, _svc, build_parser
from chanlunascan.paper_trading.service import PaperService


def test_cli_reads_persisted_job_universe(tmp_path: Path) -> None:
    db_path = tmp_path / "paper.db"
    svc = PaperService(db_path, report_dir=tmp_path / "reports")
    try:
        job = svc.create_job(
            "universe-default",
            universe=["600000"],
            start_date="2024-01-02",
            end_date="2024-06-30",
        )
    finally:
        svc.close()

    assert _job_universe_codes(db_path, job["id"]) == ["600000.SH"]


def test_cli_alert_config_from_environment(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("PAPER_ALERT_WEBHOOK_URL", "https://hooks.example.test/paper")
    monkeypatch.setenv("PAPER_ALERT_ON", "all")
    args = build_parser().parse_args(
        ["--db", str(tmp_path / "paper.db"), "list"]
    )
    svc = _svc(args)
    try:
        assert svc.alert_webhook_url == "https://hooks.example.test/paper"
        assert svc.alert_on == "all"
    finally:
        svc.close()
