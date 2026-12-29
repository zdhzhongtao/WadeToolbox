"""报告落盘与推送。

- ``mode=file``：将报告 JSON / Markdown / HTML 写入配置的输出目录。
- ``mode=webhook``：仅当 ``webhook_url`` 非空时启用占位实现（标准库 ``urllib``），
  默认关闭；推送失败不影响本地报告，不做重试。
- 本模块**不提供任何交易下单通道**，也不涉及委托、撤单等动作。
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


def _post_webhook(url: str, payload: dict[str, Any]) -> bool:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=5):
            return True
    except (urllib.error.URLError, OSError, TimeoutError):
        return False


def push_report(
    report_data: dict[str, Any],
    markdown: str,
    html_text: str | None,
    config: dict[str, Any],
) -> dict[str, str]:
    """写出报告文件并按配置执行推送；返回已落盘文件路径与推送状态。"""
    report_cfg = config["report"]
    out_dir = Path(report_cfg["out_dir"]).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)

    written: dict[str, str] = {}

    json_path = out_dir / "report.json"
    json_path.write_text(
        json.dumps(report_data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    written["json"] = str(json_path)

    md_path = out_dir / "report.md"
    md_path.write_text(markdown, encoding="utf-8")
    written["markdown"] = str(md_path)

    if report_cfg.get("include_html") and html_text:
        html_path = out_dir / "report.html"
        html_path.write_text(html_text, encoding="utf-8")
        written["html"] = str(html_path)

    notify_cfg = config.get("notify", {})
    if notify_cfg.get("mode") == "webhook" and notify_cfg.get("webhook_url"):
        pushed = _post_webhook(notify_cfg["webhook_url"], report_data)
        written["webhook"] = "sent" if pushed else "failed"

    return written
