"""本机离线 Web 管理后台服务（仅标准库 ``http.server`` / ``json`` / ``urllib``）。

职责边界：

- 只读取本地缓存行情与本地持仓簿，**不联网**；不连接交易账户，不产生委托、成交或撤单。
- 页面与 JSON API 均在本机 ``127.0.0.1`` 上提供；结构结果为技术分析候选，不构成投资建议。
- 服务可通过 :func:`build_handler` 注入配置，便于单元测试在临时端口后台启动。

公开入口：

- :func:`build_handler`：依据配置构造 ``BaseHTTPRequestHandler`` 子类；
- :func:`run_server`：绑定地址端口并返回已启动监听的 ``HTTPServer`` 实例，由调用方
  决定是否阻塞调用 ``serve_forever``。
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qs, urlparse

from chanlunascan.backtest.engine import run_backtest
from chanlunascan.portfolio.book import PortfolioBook
from chanlunascan.report.backtest_report import render_backtest_markdown
from chanlunascan.screening.pool import merge_pool
from chanlunascan.strategy import get_strategy

STATIC_DIR = Path(__file__).resolve().parent / "static"
# 静态资源白名单：除 index.html 外一律拒绝，避免目录穿越读取其它文件。
STATIC_WHITELIST = {"index.html"}

PERIOD_LABELS = {"10": "日K", "11": "周K", "12": "月K"}

_SCREENING_KEYS = (
    "min_strength",
    "max_results",
    "enable_buy1",
    "enable_buy2",
    "enable_sell1",
    "enable_sell2",
)


# --------------------------------------------------------------------------- #
# 配置派生的辅助构造
# --------------------------------------------------------------------------- #


def _provider(config: dict[str, Any]) -> Any:
    """按配置选择行情 Provider；与 CLI 默认取数逻辑保持一致。"""
    data_cfg = config.get("data", {}) or {}
    cache_dir = data_cfg.get("cache_dir") or str(
        Path(config["report"]["out_dir"]).expanduser().parent / "cache"
    )
    if data_cfg.get("provider") == "sample":
        from chanlunascan.data.sample_provider import SampleProvider

        return SampleProvider()
    from chanlunascan.data.wind_export import WindExportProvider

    return WindExportProvider(cache_dir)


def _portfolio_book(config: dict[str, Any]) -> PortfolioBook:
    pcfg = config.get("portfolio", {}) or {}
    book_file = pcfg.get("file")
    if not book_file:
        book_file = str(
            Path(config["report"]["out_dir"]).expanduser().parent / "portfolio" / "portfolio.json"
        )
    return PortfolioBook(book_file)


def _record_to_dict(record: Any) -> dict[str, Any]:
    return asdict(record)


def _opt_float(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _history_window(config: dict[str, Any]) -> tuple[str, str]:
    today = dt.date.today()
    begin = (today - dt.timedelta(days=int(config.get("history_days", 320)))).isoformat()
    return begin, today.isoformat()


def _empty_chart_payload(code: str, period: str, error: str) -> dict[str, Any]:
    """空行情 / 分析异常时的兜底图表结构，字段与 :func:`build_chart_payload` 对齐。"""
    from chanlunascan.chanlun.engine import analyze
    from chanlunascan.web.chart_data import build_chart_payload

    result = analyze([])
    result.code = code
    result.period = period
    payload = build_chart_payload(result, period=period)
    payload["error"] = error
    return payload


def _build_chart(config: dict[str, Any], provider: Any, code: str, period: str) -> dict[str, Any]:
    period = str(period or config.get("period", "10"))
    begin, end = _history_window(config)
    try:
        records = provider.fetch_records(code, period, begin, end)
    except Exception as exc:  # Provider 异常不返回 500，写入 payload.error
        return _empty_chart_payload(code, period, f"{type(exc).__name__}: {exc}")

    if not records:
        return _empty_chart_payload(code, period, "缓存中无行情记录")

    try:
        from chanlunascan.chanlun.bars import from_records
        from chanlunascan.chanlun.engine import analyze
        from chanlunascan.web.chart_data import build_chart_payload

        bars = from_records(records)
        result = analyze(bars, config.get("engine"))
        if not getattr(result, "code", ""):
            result.code = code
        if not getattr(result, "period", ""):
            result.period = period
        return build_chart_payload(result, period=period)
    except Exception as exc:
        return _empty_chart_payload(code, period, f"{type(exc).__name__}: {exc}")


def _backtest_paths(config: dict[str, Any]) -> tuple[Path, Path]:
    out_dir = Path(config["report"]["out_dir"]).expanduser()
    return out_dir / "backtest.json", out_dir / "backtest.md"


def _read_backtest_file(json_path: Path) -> dict[str, Any]:
    fallback: dict[str, Any] = {
        "trades": [],
        "equity_curve": [],
        "stats": {},
        "config": {},
        "errors": [],
    }
    if not json_path.exists():
        return fallback
    try:
        data = json.loads(json_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError, UnicodeDecodeError):
        return fallback
    if not isinstance(data, dict):
        return fallback
    for key in fallback:
        data.setdefault(key, fallback[key])
    return data


def _run_and_save_backtest(config: dict[str, Any]) -> dict[str, Any]:
    """基于本地缓存行情重算离线模拟盘回测，并落盘 JSON 与 Markdown 摘要。

    取数思路复用 CLI ``backtest`` 命令，但不改动 CLI 既有命令行为。
    """
    period = str(config["period"])
    bt_cfg: dict[str, Any] = dict(config.get("backtest", {}) or {})
    provider = _provider(config)
    records_by_code: dict[str, list[dict[str, Any]]] = {}
    for code in merge_pool(config):
        records = provider.fetch_records(
            code, period, bt_cfg.get("begin_date"), bt_cfg.get("end_date")
        )
        if records:
            records_by_code[code] = records

    strategy = get_strategy((config.get("strategy") or {}).get("name", "default"))
    book = _portfolio_book(config)
    result = run_backtest(
        records_by_code,
        strategy,
        config["screening"],
        bt_cfg,
        book=book,
        engine_params=config["engine"],
    )

    json_path, md_path = _backtest_paths(config)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(
        json.dumps(result.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    md_path.write_text(render_backtest_markdown(result), encoding="utf-8")
    return result.to_dict()


# --------------------------------------------------------------------------- #
# HTTP Handler
# --------------------------------------------------------------------------- #


def build_handler(config: dict[str, Any]) -> type[BaseHTTPRequestHandler]:
    """依据配置构造请求处理类；配置通过闭包绑定，便于测试注入临时目录。"""

    class WebHandler(BaseHTTPRequestHandler):
        handler_config = config

        # 静默默认访问日志，避免后台启动时刷控制台。
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        # ------------------------------------------------------------------ #
        # 响应辅助
        # ------------------------------------------------------------------ #

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_static(self, name: str) -> None:
            if name not in STATIC_WHITELIST or ".." in Path(name).parts:
                self._send_json(404, {"ok": False, "error": "静态资源不存在"})
                return
            file_path = STATIC_DIR / name
            try:
                body = file_path.read_bytes()
            except OSError:
                self._send_json(404, {"ok": False, "error": "静态资源不存在"})
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        # ------------------------------------------------------------------ #
        # GET 路由
        # ------------------------------------------------------------------ #

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            route = parsed.path
            query = parse_qs(parsed.query)

            if route == "/" or route == "/static/index.html":
                self._send_static("index.html")
                return
            if route == "/api/meta":
                self._handle_meta()
                return
            if route == "/api/codes":
                period = query.get("period", [None])[0]
                self._handle_codes(period)
                return
            if route == "/api/chart":
                code = query.get("code", [""])[0]
                period = query.get("period", [None])[0]
                self._handle_chart(code, period)
                return
            if route == "/api/backtest":
                run_flag = query.get("run", ["0"])[0] == "1"
                self._handle_backtest(run_flag)
                return
            if route == "/api/portfolio":
                self._handle_portfolio_get()
                return

            self._send_json(404, {"ok": False, "error": f"未知路径：{route}"})

        # ------------------------------------------------------------------ #
        # POST 路由
        # ------------------------------------------------------------------ #

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path != "/api/portfolio":
                self._send_json(404, {"ok": False, "error": f"未知路径：{parsed.path}"})
                return

            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b""
            try:
                body = json.loads(raw.decode("utf-8")) if raw else {}
            except (json.JSONDecodeError, UnicodeDecodeError):
                self._send_json(400, {"ok": False, "error": "请求体不是合法 JSON"})
                return
            if not isinstance(body, dict):
                self._send_json(400, {"ok": False, "error": "请求体必须为 JSON 对象"})
                return
            self._handle_portfolio_post(body)

        # ------------------------------------------------------------------ #
        # API 处理
        # ------------------------------------------------------------------ #

        def _handle_meta(self) -> None:
            cfg = self.handler_config
            screening = cfg.get("screening", {}) or {}
            screening_out = {key: screening.get(key) for key in _SCREENING_KEYS}
            payload = {
                "period": str(cfg.get("period", "10")),
                "periods": dict(PERIOD_LABELS),
                "strategy": (cfg.get("strategy") or {}).get("name", "default"),
                "screening": screening_out,
                "backtest": cfg.get("backtest", {}) or {},
                "pool": merge_pool(cfg),
            }
            self._send_json(200, payload)

        def _handle_codes(self, period: Optional[str]) -> None:
            cfg = self.handler_config
            period = str(period or cfg.get("period", "10"))
            provider = _provider(cfg)
            begin, end = _history_window(cfg)
            codes: list[dict[str, Any]] = []
            for code in merge_pool(cfg):
                try:
                    records = provider.fetch_records(code, period, begin, end)
                    has_data = bool(records)
                except Exception:
                    has_data = False
                codes.append({"code": code, "has_data": has_data})
            self._send_json(200, {"codes": codes})

        def _handle_chart(self, code: str, period: Optional[str]) -> None:
            provider = _provider(self.handler_config)
            payload = _build_chart(self.handler_config, provider, code, period or "")
            self._send_json(200, payload)

        def _handle_backtest(self, run: bool) -> None:
            json_path, _md_path = _backtest_paths(self.handler_config)
            if run:
                try:
                    payload = _run_and_save_backtest(self.handler_config)
                except Exception as exc:
                    payload = _read_backtest_file(json_path)
                    payload["errors"] = list(payload.get("errors", []))
                    payload["errors"].append(
                        {"error": f"{type(exc).__name__}: {exc}"}
                    )
                self._send_json(200, payload)
                return
            self._send_json(200, _read_backtest_file(json_path))

        def _handle_portfolio_get(self) -> None:
            book = _portfolio_book(self.handler_config)
            records = [_record_to_dict(record) for record in book.list_records()]
            self._send_json(200, {"records": records})

        def _handle_portfolio_post(self, body: dict[str, Any]) -> None:
            action = str(body.get("action") or "").strip()
            code = str(body.get("code") or "").strip()
            name = str(body.get("name") or "").strip()
            qty_raw = body.get("qty")
            cost_raw = body.get("cost")
            date = str(body.get("date") or "").strip()
            price_raw = body.get("price")
            book = _portfolio_book(self.handler_config)

            if action == "add-hold":
                qty = _opt_float(qty_raw)
                cost = _opt_float(cost_raw)
                if not code or qty is None or cost is None:
                    self._send_json(400, {"ok": False, "error": "add-hold 需要 code、qty、cost"})
                    return
                book.add_holding(code, name or code, qty, cost, date)
            elif action == "add-watch":
                if not code:
                    self._send_json(400, {"ok": False, "error": "add-watch 需要 code"})
                    return
                book.add_watch(code, name or code)
            elif action == "close":
                if not code or not date:
                    self._send_json(400, {"ok": False, "error": "close 需要 code、date"})
                    return
                exit_price = _opt_float(price_raw)
                if not book.close(code, date, exit_price):
                    self._send_json(400, {"ok": False, "error": f"未找到持仓记录：{code}"})
                    return
            else:
                self._send_json(400, {"ok": False, "error": f"未知动作：{action}"})
                return

            records = [_record_to_dict(record) for record in book.list_records()]
            self._send_json(200, {"ok": True, "records": records})

    return WebHandler


# --------------------------------------------------------------------------- #
# 服务启动
# --------------------------------------------------------------------------- #


def run_server(
    config: dict[str, Any],
    host: Optional[str] = None,
    port: Optional[int] = None,
) -> HTTPServer:
    """绑定监听地址并返回 ``HTTPServer`` 实例；调用方再调用 ``serve_forever`` 阻塞运行。

    默认仅绑定 ``127.0.0.1``，不开放公网访问；端口缺省取配置 ``web.port``。
    """
    web_cfg = config.get("web", {}) or {}
    resolved_host = host or web_cfg.get("host") or "127.0.0.1"
    resolved_port = int(port if port is not None else web_cfg.get("port") or 8765)
    handler = build_handler(config)
    httpd = HTTPServer((resolved_host, resolved_port), handler)
    return httpd
