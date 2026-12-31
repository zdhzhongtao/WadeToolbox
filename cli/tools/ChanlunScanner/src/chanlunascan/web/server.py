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

import atexit
import datetime as dt
import json
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qs, urlparse

from chanlunascan.backtest.compare import compare_table, run_compare
from chanlunascan.backtest.engine import run_backtest
from chanlunascan.cli import _linked_analyzer
from chanlunascan.portfolio.book import PortfolioBook
from chanlunascan.report.archive import archive_report, list_reports, load_report
from chanlunascan.report.backtest_report import render_backtest_markdown
from chanlunascan.screening.pool import merge_pool
from chanlunascan.strategy import get_strategy
from chanlunascan.strategy.profiles import get_active_profile_id, list_profiles
from chanlunascan.web.auth import (
    SessionStore,
    change_password,
    ensure_auth,
    verify_password,
)
from chanlunascan.web.config_store import (
    get_public_config,
    save_user_config,
    update_config,
)
from chanlunascan.web.export_data import build_export, records_to_csv
from chanlunascan.web.scheduler import ReportScheduler

STATIC_DIR = Path(__file__).resolve().parent / "static"
# 静态资源白名单：除 index.html 外一律拒绝，避免目录穿越读取其它文件。
STATIC_WHITELIST = {"index.html"}

PERIOD_LABELS = {"10": "日K", "11": "周K", "12": "月K"}

COOKIE_NAME = "cs_session"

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


def _build_benchmark_payload(config: dict[str, Any], results: list[dict[str, Any]]) -> dict[str, Any]:
    """读取基准缓存行情，归一化净值曲线并汇总对照；基准无数据时返回空结构，不报错。"""
    bt_cfg = config.get("backtest", {}) or {}
    code = bt_cfg.get("benchmark_code")
    payload: dict[str, Any] = {"code": code, "summary": None, "curve": []}
    if not code:
        return payload
    try:
        from chanlunascan.report import benchmark as benchmark_mod

        provider = _provider(config)
        period = str(config.get("period", "10"))
        begin = bt_cfg.get("begin_date")
        end = bt_cfg.get("end_date")
        records = provider.fetch_records(code, period, begin, end)
        if not records:
            return payload
        initial_cash = bt_cfg.get("initial_cash", 1_000_000.0)
        curve = benchmark_mod.benchmark_equity(records, initial_cash)
        strategy_curve: list[dict[str, Any]] = []
        if results:
            strategy_curve = results[0].get("equity_curve") or []
        aligned = benchmark_mod.align_equity(strategy_curve, curve)
        payload["summary"] = benchmark_mod.benchmark_summary(aligned, initial_cash)
        payload["curve"] = curve
    except Exception:
        payload["summary"] = None
        payload["curve"] = []
    return payload


def _compare_cache_path(config: dict[str, Any]) -> Path:
    out_dir = Path(config["report"]["out_dir"]).expanduser()
    return out_dir / "compare.json"


def _load_compare_cache(cache_path: Path) -> Optional[list[dict[str, Any]]]:
    if not cache_path.exists():
        return None
    try:
        data = json.loads(cache_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError, UnicodeDecodeError):
        return None
    return data if isinstance(data, list) else None


def _save_compare_cache(cache_path: Path, results: list[dict[str, Any]]) -> None:
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
    )


# --------------------------------------------------------------------------- #
# HTTP Handler
# --------------------------------------------------------------------------- #


def build_handler(
    config: dict[str, Any],
    config_path: Optional[str] = None,
    sessions: Optional[SessionStore] = None,
    scheduler: Optional[ReportScheduler] = None,
) -> type[BaseHTTPRequestHandler]:
    """依据配置构造请求处理类；配置通过闭包绑定，便于测试注入临时目录。

    :param config: 运行期配置字典。
    :param config_path: 用户配置文件路径；非空时配置更新后写回该文件。
    :param sessions: 进程内会话表；缺省新建。
    :param scheduler: 已构造并启动的调度器；服务关闭时一并停止。
    """

    class WebHandler(BaseHTTPRequestHandler):
        handler_config = config
        handler_config_path = config_path
        handler_sessions = sessions if sessions is not None else SessionStore()
        handler_scheduler = scheduler

        # 静默默认访问日志，避免后台启动时刷控制台。
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        # ------------------------------------------------------------------ #
        # 响应辅助
        # ------------------------------------------------------------------ #

        def _send_json(
            self,
            status: int,
            payload: dict[str, Any],
            set_cookie: Optional[str] = None,
            clear_cookie: bool = False,
        ) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            if set_cookie:
                self.send_header(
                    "Set-Cookie",
                    f"{COOKIE_NAME}={set_cookie}; Path=/; HttpOnly",
                )
            if clear_cookie:
                self.send_header(
                    "Set-Cookie",
                    f"{COOKIE_NAME}=; Path=/; HttpOnly; Max-Age=0",
                )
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

        def _read_body(self) -> Optional[dict[str, Any]]:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b""
            try:
                body = json.loads(raw.decode("utf-8")) if raw else {}
            except (json.JSONDecodeError, UnicodeDecodeError):
                self._send_json(400, {"ok": False, "error": "请求体不是合法 JSON"})
                return None
            if not isinstance(body, dict):
                self._send_json(400, {"ok": False, "error": "请求体必须为 JSON 对象"})
                return None
            return body

        # ------------------------------------------------------------------ #
        # 认证辅助
        # ------------------------------------------------------------------ #

        def _session_id(self) -> Optional[str]:
            cookie_header = self.headers.get("Cookie") or ""
            for piece in cookie_header.split(";"):
                piece = piece.strip()
                if not piece:
                    continue
                name, _, value = piece.partition("=")
                if name.strip() == COOKIE_NAME:
                    return value.strip() or None
            return None

        def _current_user(self) -> Optional[str]:
            sid = self._session_id()
            if not sid:
                return None
            return self.handler_sessions.get(sid)

        def _is_public_route(self, route: str, method: str) -> bool:
            if method == "GET" and route in ("/", "/static/index.html"):
                return True
            if route in ("/api/login", "/api/me"):
                return True
            return False

        def _require_auth(self, route: str, method: str) -> bool:
            if self._is_public_route(route, method):
                return True
            sid = self._session_id()
            user = self.handler_sessions.get(sid) if sid else None
            if user is not None:
                # 确认登录后刷新空闲超时时间戳。
                self.handler_sessions.touch(sid)
                return True
            self._send_json(401, {"ok": False, "error": "unauthorized"})
            return False

        def _set_session_cookie(self, sid: str) -> None:
            # 由 :meth:`_send_json` 在响应头阶段统一写出；保留方法供可读性。
            return

        def _clear_session_cookie(self) -> None:
            return

        # ------------------------------------------------------------------ #
        # GET 路由
        # ------------------------------------------------------------------ #

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            route = parsed.path
            query = parse_qs(parsed.query)

            if not self._require_auth(route, "GET"):
                return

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
            if route == "/api/me":
                self._handle_me()
                return
            if route == "/api/config":
                self._handle_config_get()
                return
            if route == "/api/profiles":
                self._handle_profiles()
                return
            if route == "/api/compare":
                profile = query.get("profile", [None])[0]
                run_flag = query.get("run", ["0"])[0] == "1"
                self._handle_compare(profile, run_flag)
                return
            if route == "/api/reports":
                date = query.get("date", [None])[0]
                self._handle_reports(date)
                return
            if route == "/api/export":
                code = query.get("code", [""])[0]
                period = query.get("period", [None])[0]
                fmt = query.get("format", ["json"])[0]
                self._handle_export(code, period, fmt)
                return
            if route == "/api/universe":
                self._handle_universe(query)
                return

            # 模拟盘（历史/仿真研究）API；未命中 /api/paper 时返回 False。
            from chanlunascan.paper_trading.api import dispatch_paper
            if dispatch_paper(self, "GET", route, query, None):
                return

            self._send_json(404, {"ok": False, "error": f"未知路径：{route}"})

        # ------------------------------------------------------------------ #
        # POST 路由
        # ------------------------------------------------------------------ #

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            route = parsed.path

            if not self._require_auth(route, "POST"):
                return

            if route == "/api/login":
                body = self._read_body()
                if body is not None:
                    self._handle_login(body)
                return
            if route == "/api/logout":
                self._handle_logout()
                return
            if route == "/api/config":
                body = self._read_body()
                if body is not None:
                    self._handle_config_post(body)
                return
            if route == "/api/password":
                body = self._read_body()
                if body is not None:
                    self._handle_password(body)
                return
            if route == "/api/portfolio":
                body = self._read_body()
                if body is not None:
                    self._handle_portfolio_post(body)
                return

            # 模拟盘（历史/仿真研究）写操作；仅对 /api/paper 读取 JSON body。
            if route.startswith("/api/paper/"):
                body = self._read_body()
                if body is None:
                    return
                from chanlunascan.paper_trading.api import dispatch_paper
                if dispatch_paper(self, "POST", route, {}, body):
                    return

            self._send_json(404, {"ok": False, "error": f"未知路径：{route}"})

        # ------------------------------------------------------------------ #
        # API 处理：认证
        # ------------------------------------------------------------------ #

        def _handle_login(self, body: dict[str, Any]) -> None:
            cfg = self.handler_config
            web_cfg = cfg.get("web", {}) or {}
            expected_user = str(web_cfg.get("admin_user") or "admin")
            stored = web_cfg.get("auth") or {}
            user = str(body.get("user") or "")
            password = str(body.get("password") or "")

            if user != expected_user or not verify_password(password, stored):
                self._send_json(401, {"ok": False, "error": "用户名或密码错误"})
                return

            sid = self.handler_sessions.create(user)
            # 登录签发会话后立即记录活动时间，纳入空闲超时管理。
            self.handler_sessions.touch(sid)
            self._send_json(200, {"ok": True, "user": user}, set_cookie=sid)

        def _handle_logout(self) -> None:
            sid = self._session_id()
            if sid:
                self.handler_sessions.destroy(sid)
            self._send_json(200, {"ok": True}, clear_cookie=True)

        def _handle_me(self) -> None:
            user = self._current_user()
            self._send_json(
                200,
                {"authenticated": user is not None, "user": user},
            )

        # ------------------------------------------------------------------ #
        # API 处理：元信息 / 代码 / 图表 / 持仓 / 回测（既有行为保留）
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

        # ------------------------------------------------------------------ #
        # API 处理：配置管理
        # ------------------------------------------------------------------ #

        def _handle_config_get(self) -> None:
            self._send_json(200, {"ok": True, "config": get_public_config(self.handler_config)})

        def _handle_config_post(self, body: dict[str, Any]) -> None:
            cfg = self.handler_config
            try:
                update_config(cfg, body)
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
                return
            if self.handler_config_path:
                save_user_config(cfg, self.handler_config_path)
            self._send_json(
                200,
                {"ok": True, "config": get_public_config(cfg)},
            )

        # ------------------------------------------------------------------ #
        # API 处理：修改登录密码
        # ------------------------------------------------------------------ #

        def _handle_password(self, body: dict[str, Any]) -> None:
            cfg = self.handler_config
            web_cfg = cfg.get("web", {}) or {}
            old_password = str(body.get("old_password") or "")
            new_password = str(body.get("new_password") or "")
            stored = web_cfg.get("auth") or {}

            try:
                new_stored = change_password(stored, old_password, new_password)
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
                return

            web_cfg["auth"] = new_stored
            cfg["web"] = web_cfg
            if self.handler_config_path:
                save_user_config(cfg, self.handler_config_path)
            self._send_json(200, {"ok": True})

        # ------------------------------------------------------------------ #
        # API 处理：多策略对比
        # ------------------------------------------------------------------ #

        def _handle_profiles(self) -> None:
            cfg = self.handler_config
            self._send_json(
                200,
                {
                    "active": get_active_profile_id(cfg),
                    "profiles": list_profiles(cfg),
                },
            )

        def _handle_compare(self, profile: Optional[str], run: bool) -> None:
            cfg = self.handler_config
            cache_path = _compare_cache_path(cfg)

            results: Optional[list[dict[str, Any]]] = None
            if not run:
                results = _load_compare_cache(cache_path)

            if results is None:
                period = str(cfg["period"])
                bt_cfg = cfg.get("backtest", {}) or {}
                begin = bt_cfg.get("begin_date")
                end = bt_cfg.get("end_date")
                provider = _provider(cfg)
                records_by_code: dict[str, list[dict[str, Any]]] = {}
                for code in merge_pool(cfg):
                    try:
                        records = provider.fetch_records(code, period, begin, end)
                    except Exception:
                        records = []
                    if records:
                        records_by_code[code] = records

                book = _portfolio_book(cfg)
                try:
                    analyzer = _linked_analyzer(cfg, None)
                    results = run_compare(records_by_code, cfg, book=book, analyzer=analyzer)
                    _save_compare_cache(cache_path, results)
                except Exception as exc:  # 顶层异常兜底；单项异常已由 compare 模块记 errors
                    self._send_json(
                        200,
                        {"table": [], "results": [], "errors": [{"error": f"{type(exc).__name__}: {exc}"}]},
                    )
                    return
            else:
                # 缓存结果也应在内存中对齐；不重复落盘。
                pass

            filtered = results
            if profile:
                filtered = [item for item in results if item.get("profile_id") == profile]

            benchmark_payload = _build_benchmark_payload(cfg, filtered)
            self._send_json(
                200,
                {"table": compare_table(filtered), "results": filtered, "benchmark": benchmark_payload},
            )

        # ------------------------------------------------------------------ #
        # API 处理：报表历史
        # ------------------------------------------------------------------ #

        def _handle_reports(self, date: Optional[str]) -> None:
            cfg = self.handler_config
            out_dir = cfg["report"]["out_dir"]
            if date:
                report = load_report(out_dir, date)
                self._send_json(200, {"report": report})
                return
            self._send_json(200, {"reports": list_reports(out_dir)})

        # ------------------------------------------------------------------ #
        # API 处理：原始数据导出
        # ------------------------------------------------------------------ #

        def _handle_export(self, code: str, period: Optional[str], fmt: str) -> None:
            cfg = self.handler_config
            period = str(period or cfg.get("period", "10"))
            bt_cfg = cfg.get("backtest", {}) or {}
            begin = bt_cfg.get("begin_date")
            end = bt_cfg.get("end_date")
            provider = _provider(cfg)
            try:
                records = provider.fetch_records(code, period, begin, end)
            except Exception:
                records = []

            fmt = (fmt or "json").lower()
            if fmt == "csv":
                csv_text = records_to_csv(records)
                body = csv_text.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header(
                    "Content-Disposition",
                    f'attachment; filename="{code or "export"}.csv"',
                )
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            payload = build_export(records, code, period)
            self._send_json(200, payload)

        def _handle_universe(self, query: dict[str, list[str]]) -> None:
            """只读宇宙快照；复用 data.universe_snapshot，不写源库。"""
            from chanlunascan.data.universe_snapshot import (
                build_universe_snapshot,
            )

            cfg = self.handler_config
            db_path = (cfg.get("data", {}) or {}).get("sqlite_path")
            date = query.get("date", [None])[0] or None
            active_only = query.get("active_only", ["0"])[0].lower() in (
                "1", "true", "yes",
            )
            try:
                limit = int(query.get("limit", ["500"])[0])
            except (TypeError, ValueError):
                limit = 500
            limit = max(1, min(limit, 10000))

            try:
                report = build_universe_snapshot(
                    db_path, snapshot_date=date, active_only=active_only
                )
            except Exception as exc:  # 防御：快照模块自身已处理缺库/坏库
                self._send_json(503, {
                    "ok": False,
                    "error": f"宇宙快照生成失败: {type(exc).__name__}",
                })
                return

            rows = report.get("rows", [])
            report["truncated"] = len(rows) > limit
            report["limit"] = limit
            report["rows"] = rows[:limit]
            self._send_json(200, report)

    return WebHandler


# --------------------------------------------------------------------------- #
# 服务启动
# --------------------------------------------------------------------------- #


def _make_run_scan_callable(config: dict[str, Any]) -> Any:
    """构造调度器回调：调用 CLI ``run_scan``，成功产物归档到报告历史目录。"""
    from chanlunascan.cli import run_scan

    out_dir = Path(config["report"]["out_dir"]).expanduser()

    def _callback(runtime_config: dict[str, Any]) -> None:
        try:
            output = run_scan(runtime_config)
            archive_report(output, out_dir)
        except Exception:
            # 调度器既有容错口径：异常吞入，不使后台线程退出。
            return

    return _callback


def run_server(
    config: dict[str, Any],
    host: Optional[str] = None,
    port: Optional[int] = None,
    config_path: Optional[str] = None,
    start_scheduler: bool = False,
) -> HTTPServer:
    """绑定监听地址并返回 ``HTTPServer`` 实例；调用方再调用 ``serve_forever`` 阻塞运行。

    默认仅绑定 ``127.0.0.1``，不开放公网访问；端口缺省取配置 ``web.port``。

    :param config_path: 用户配置文件路径；非空时 ``/api/config`` 更新后写回。
    :param start_scheduler: 为 ``True`` 且 ``schedule.enabled`` 为真时，随服务启动后台
        扫描调度线程；服务关闭时一并停止。
    """
    web_cfg = config.get("web", {}) or {}
    resolved_host = host or web_cfg.get("host") or "127.0.0.1"
    resolved_port = int(port if port is not None else web_cfg.get("port") or 8765)

    sessions = SessionStore()
    scheduler: Optional[ReportScheduler] = None

    schedule_cfg = config.get("schedule") or {}
    if start_scheduler and bool(schedule_cfg.get("enabled", False)):
        out_dir = Path(config["report"]["out_dir"]).expanduser()
        state_file = out_dir / "scheduler_state.json"
        scheduler = ReportScheduler(
            config,
            _make_run_scan_callable(config),
            state_file=state_file,
        )
        scheduler.start()

    handler = build_handler(config, config_path=config_path, sessions=sessions, scheduler=scheduler)
    httpd = ThreadingHTTPServer((resolved_host, resolved_port), handler)
    httpd.daemon_threads = True

    if scheduler is not None:
        def _stop_scheduler() -> None:
            scheduler.stop(timeout=5.0)

        atexit.register(_stop_scheduler)
        original_close = httpd.server_close

        def _server_close() -> None:
            scheduler.stop(timeout=5.0)
            original_close()

        httpd.server_close = _server_close  # type: ignore[method-assign]

    return httpd
