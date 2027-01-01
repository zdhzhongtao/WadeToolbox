#!/usr/bin/env python3
"""本机 Chromium E2E 冒烟：登录后台、创建模拟任务、校验 A3 总览渲染。

默认不被 pytest 收集；需要真实浏览器时执行：

    RUN_BROWSER_E2E=1 python3 scripts/e2e_paper_dashboard.py \
        --screenshot .scratch/e2e/paper-dashboard.png

脚本使用临时 SQLite 与 sample 行情，不连接生产库、不启动真实交易。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from chanlunascan.config import load_config  # noqa: E402
from chanlunascan.web.auth import ensure_auth  # noqa: E402
from chanlunascan.web.server import run_server  # noqa: E402


def _post(opener, url: str, payload: dict) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with opener.open(req, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main() -> int:
    if os.getenv("RUN_BROWSER_E2E") != "1":
        print("skip: set RUN_BROWSER_E2E=1 to run Chromium E2E smoke")
        return 0

    parser = argparse.ArgumentParser()
    parser.add_argument("--screenshot", default="")
    parser.add_argument(
        "--chromium",
        default=os.getenv("CHROMIUM_PATH") or shutil.which("chromium") or "",
        help="Chromium/Chrome 可执行文件；默认使用 PATH 中的系统浏览器",
    )
    args = parser.parse_args()

    from playwright.sync_api import sync_playwright

    with tempfile.TemporaryDirectory(prefix="chanlun-e2e-") as tmp:
        root = Path(tmp)
        config = load_config(None)
        config["data"]["provider"] = "sample"
        config["data"]["cache_dir"] = str(root / "cache")
        config["report"]["out_dir"] = str(root / "reports")
        config["portfolio"]["file"] = str(root / "portfolio.json")
        config["schedule"]["enabled"] = False
        config["paper_trading"] = {"db_path": str(root / "paper.db")}
        auth = ensure_auth(config["web"])
        httpd = run_server(
            config,
            host="127.0.0.1",
            port=0,
            config_path=str(root / "user_config.json"),
        )
        port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{port}"
        try:
            with sync_playwright() as p:
                launch_kwargs = {
                    "headless": True,
                    "args": ["--no-sandbox", "--disable-dev-shm-usage"],
                }
                if args.chromium:
                    launch_kwargs["executable_path"] = args.chromium
                browser = p.chromium.launch(**launch_kwargs)
                page = browser.new_page(viewport={"width": 1440, "height": 1000})
                errors: list[str] = []
                page.on("pageerror", lambda exc: errors.append(str(exc)))
                page.goto(base, wait_until="domcontentloaded", timeout=30000)
                page.wait_for_selector("#login-view", timeout=10000)
                page.fill("#login-user", auth["user"])
                page.fill("#login-password", auth["password"])
                page.click("#login-submit")
                page.wait_for_selector("#login-view", state="hidden", timeout=10000)
                page.click('button[data-tab="paper"]')
                page.wait_for_selector("#pane-paper", state="visible", timeout=10000)
                page.wait_for_selector("#paper-jobs-table", timeout=10000)
                job_name = "browser-e2e-a3-overview"
                page.fill("#paper-name", job_name)
                page.fill("#paper-codes", "600000.SH,600001.SZ")
                page.click("#paper-create")
                page.wait_for_function(
                    f"document.querySelector('#paper-jobs-table tbody')?.innerText.includes({json.dumps(job_name)})",
                    timeout=15000,
                )

                page.click("#paper-overview-refresh")
                page.wait_for_function(
                    "const b=document.querySelector('#paper-overview-body');"
                    "b && !b.innerText.includes('加载中') && b.innerText.includes('最近 Job')",
                    timeout=15000,
                )
                overview = page.locator("#paper-overview-body").inner_text(timeout=5000)
                if "最近 Job 耗时" not in overview:
                    raise AssertionError("A3 总览未渲染 Job 摘要")
                if job_name not in page.locator("#paper-jobs-table").inner_text():
                    raise AssertionError("新建任务未出现在任务列表")

                if args.screenshot:
                    shot = Path(args.screenshot)
                    shot.parent.mkdir(parents=True, exist_ok=True)
                    page.screenshot(path=str(shot), full_page=True)
                    print(f"screenshot={shot.resolve()}")
                browser.close()

            if errors:
                raise AssertionError(f"browser page errors: {errors}")
            print("browser_e2e=ok login_create_job_overview")
            return 0
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=2)


if __name__ == "__main__":
    raise SystemExit(main())
