"""配置读取、默认值与运行时路径管理。"""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import tomllib
from typing import Any


DEFAULT_VAULT_PATH = r"C:\1A.Work\Tools.Document\PersonalNote"
DEFAULT_EXCLUDE_DIRS = (
    ".obsidian",
    "_backup",
    ".trash",
    ".git",
    ".svn",
    ".hg",
    "__pycache__",
    "node_modules",
)
DEFAULT_MARKDOWN_EXTS = (".md", ".markdown")
DEFAULT_HTML_EXTS = (".htm", ".html")
DEFAULT_ORPHAN_NOTE_WHITELIST = (
    "README.md",
    "readme.md",
    "index.md",
    "INDEX.md",
    "_index.md",
    "templates/*",
    "Templates/*",
    "模板/*",
    "*/README.md",
    "*/_index.md",
)
DEFAULT_ENABLED_RULES = (
    "R-01",
    "R-02",
    "R-03",
    "R-04",
    "R-05",
    "R-06",
    "R-07",
    "R-08",
    "R-09",
    "R-10",
    "R-11",
)
DEFAULT_FIX_ACTIONS = ("F-01", "F-02", "F-04")
DEFAULT_DATE_KEYS = (
    "date",
    "created",
    "modified",
    "updated",
    "archived",
    "created_at",
    "updated_at",
    "publish_date",
)
DEFAULT_PROJECT_DIRS = {
    "d365": "_work/01-D365平台",
    "fcp-pp": "_work/02-FCP-PP",
    "tools": "_work/03-工具脚本",
}


def default_config_path() -> Path:
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "VaultJanitor" / "config.toml"
    return Path.home() / "AppData" / "Roaming" / "VaultJanitor" / "config.toml"


def default_data_dir() -> Path:
    local_appdata = os.environ.get("LOCALAPPDATA")
    if local_appdata:
        return Path(local_appdata) / "VaultJanitor"
    return Path.home() / "AppData" / "Local" / "VaultJanitor"


@dataclass
class VaultConfig:
    vault_path: Path = field(default_factory=lambda: Path(DEFAULT_VAULT_PATH))
    vault_name: str = ""
    data_dir: Path = field(default_factory=default_data_dir)
    exclude_dirs: list[str] = field(default_factory=lambda: list(DEFAULT_EXCLUDE_DIRS))
    markdown_exts: list[str] = field(default_factory=lambda: list(DEFAULT_MARKDOWN_EXTS))
    html_exts: list[str] = field(default_factory=lambda: list(DEFAULT_HTML_EXTS))
    orphan_note_whitelist: list[str] = field(
        default_factory=lambda: list(DEFAULT_ORPHAN_NOTE_WHITELIST)
    )
    enabled_rules: list[str] = field(default_factory=lambda: list(DEFAULT_ENABLED_RULES))
    default_fix_actions: list[str] = field(
        default_factory=lambda: list(DEFAULT_FIX_ACTIONS)
    )
    tag_aliases: dict[str, str] = field(default_factory=dict)
    date_keys: list[str] = field(default_factory=lambda: list(DEFAULT_DATE_KEYS))
    large_file_top_n: int = 100
    large_file_min_bytes: int = 1024 * 1024  # 1 MiB
    max_apply_files: int = 200
    max_move_files: int = 50
    max_backups: int = 10
    parse_html_resources: bool = True
    cross_source_similarity_threshold: float = 0.62
    path_length_limit: int = 240
    report_page_size: int = 100
    project_dirs: dict[str, str] = field(
        default_factory=lambda: dict(DEFAULT_PROJECT_DIRS)
    )
    intake_default_dir: str = "_work"
    config_source: Path | None = None

    def __post_init__(self) -> None:
        self.vault_path = Path(self.vault_path)
        self.data_dir = Path(self.data_dir)
        if not self.vault_name:
            self.vault_name = self.vault_path.name or "PersonalNote"
        # .obsidian 始终强制只读且排除在扫描/写入之外
        self.markdown_exts = [
            e.lower() if e.startswith(".") else f".{e.lower()}"
            for e in self.markdown_exts
        ]
        self.html_exts = [
            e.lower() if e.startswith(".") else f".{e.lower()}"
            for e in self.html_exts
        ]
        self.enabled_rules = [r.upper().strip() for r in self.enabled_rules]
        self.default_fix_actions = [a.upper().strip() for a in self.default_fix_actions]
        self.date_keys = [k.lower().strip() for k in self.date_keys]

    @property
    def cache_db_path(self) -> Path:
        return self.data_dir / "cache.db"

    @property
    def reports_dir(self) -> Path:
        return self.data_dir / "reports"

    @property
    def backups_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def quarantine_dir(self) -> Path:
        return self.data_dir / "quarantine"

    @property
    def plans_dir(self) -> Path:
        return self.data_dir / "plans"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    def is_rule_enabled(self, rule_id: str) -> bool:
        return rule_id.upper() in self.enabled_rules

    def effective_exclude_dirs(self) -> list[str]:
        """返回生效的排除目录列表；`.obsidian` 永远强制排除。"""
        seen: set[str] = set()
        result: list[str] = []
        for item in [".obsidian", *self.exclude_dirs]:
            norm = item.replace("\\", "/").strip("/")
            key = norm.lower()
            if norm and key not in seen:
                seen.add(key)
                result.append(norm)
        return result


def _as_str_list(value: Any, fallback: list[str]) -> list[str]:
    if isinstance(value, list):
        return [str(v) for v in value]
    return list(fallback)


def _as_str_dict(value: Any, fallback: dict[str, str]) -> dict[str, str]:
    if isinstance(value, dict):
        return {str(k): str(v) for k, v in value.items()}
    return dict(fallback)


def load_config(
    config_path: str | Path | None = None,
    *,
    vault_path: str | Path | None = None,
    data_dir: str | Path | None = None,
    include_backup: bool = False,
    extra_exclude: list[str] | None = None,
) -> VaultConfig:
    """加载 config.toml 并应用命令行覆盖。若配置文件不存在则返回默认值。"""
    cfg_file = Path(config_path) if config_path else default_config_path()
    raw: dict[str, Any] = {}
    loaded_from: Path | None = None
    if cfg_file.is_file():
        with cfg_file.open("rb") as fh:
            raw = tomllib.load(fh)
        loaded_from = cfg_file

    vault_sec = raw.get("vault", {}) if isinstance(raw.get("vault"), dict) else {}
    scan_sec = raw.get("scan", {}) if isinstance(raw.get("scan"), dict) else {}
    rules_sec = raw.get("rules", {}) if isinstance(raw.get("rules"), dict) else {}
    fix_sec = raw.get("fix", {}) if isinstance(raw.get("fix"), dict) else {}
    report_sec = raw.get("report", {}) if isinstance(raw.get("report"), dict) else {}
    intake_sec = raw.get("intake", {}) if isinstance(raw.get("intake"), dict) else {}

    cfg = VaultConfig(
        vault_path=Path(vault_sec.get("path", raw.get("vault_path", DEFAULT_VAULT_PATH))),
        vault_name=str(vault_sec.get("name", raw.get("vault_name", ""))),
        data_dir=Path(raw.get("data_dir", default_data_dir())),
        exclude_dirs=_as_str_list(
            scan_sec.get("exclude_dirs", raw.get("exclude_dirs")),
            list(DEFAULT_EXCLUDE_DIRS),
        ),
        markdown_exts=_as_str_list(
            scan_sec.get("markdown_exts"), list(DEFAULT_MARKDOWN_EXTS)
        ),
        html_exts=_as_str_list(scan_sec.get("html_exts"), list(DEFAULT_HTML_EXTS)),
        orphan_note_whitelist=_as_str_list(
            rules_sec.get("orphan_note_whitelist"), list(DEFAULT_ORPHAN_NOTE_WHITELIST)
        ),
        enabled_rules=_as_str_list(
            rules_sec.get("enabled"), list(DEFAULT_ENABLED_RULES)
        ),
        default_fix_actions=_as_str_list(
            fix_sec.get("default_actions"), list(DEFAULT_FIX_ACTIONS)
        ),
        tag_aliases=_as_str_dict(fix_sec.get("tag_aliases", raw.get("tag_aliases")), {}),
        date_keys=_as_str_list(fix_sec.get("date_keys"), list(DEFAULT_DATE_KEYS)),
        large_file_top_n=int(rules_sec.get("large_file_top_n", 100)),
        large_file_min_bytes=int(rules_sec.get("large_file_min_bytes", 1024 * 1024)),
        max_apply_files=int(fix_sec.get("max_apply_files", 200)),
        max_move_files=int(fix_sec.get("max_move_files", 50)),
        max_backups=int(fix_sec.get("max_backups", 10)),
        parse_html_resources=bool(scan_sec.get("parse_html_resources", True)),
        cross_source_similarity_threshold=float(
            rules_sec.get("cross_source_similarity_threshold", 0.62)
        ),
        path_length_limit=int(rules_sec.get("path_length_limit", 240)),
        report_page_size=int(report_sec.get("page_size", 100)),
        project_dirs=_as_str_dict(
            intake_sec.get("project_dirs"), dict(DEFAULT_PROJECT_DIRS)
        ),
        intake_default_dir=str(intake_sec.get("default_dir", "_work")),
        config_source=loaded_from,
    )

    if vault_path is not None:
        cfg.vault_path = Path(vault_path)
        if not vault_sec.get("name") and not raw.get("vault_name"):
            cfg.vault_name = cfg.vault_path.name or "PersonalNote"
    if data_dir is not None:
        cfg.data_dir = Path(data_dir)
    if include_backup:
        cfg.exclude_dirs = [
            d for d in cfg.exclude_dirs if d.replace("\\", "/").strip("/").lower() != "_backup"
        ]
    if extra_exclude:
        cfg.exclude_dirs.extend(extra_exclude)

    return cfg


def default_config_template(vault_path: str | Path = DEFAULT_VAULT_PATH) -> str:
    vp = str(vault_path).replace("\\", "\\\\")
    return f'''# Vault Janitor 配置文件（默认位于 %APPDATA%\\VaultJanitor\\config.toml）

[vault]
path = "{vp}"
name = "PersonalNote"

[scan]
# .obsidian 始终强制排除且只读，即使从此处移除也不会被写入或扫描
exclude_dirs = [".obsidian", "_backup", ".trash", ".git", ".svn", ".hg", "__pycache__", "node_modules"]
parse_html_resources = true

[rules]
enabled = ["R-01", "R-02", "R-03", "R-04", "R-05", "R-06", "R-07", "R-08", "R-09", "R-10", "R-11"]
orphan_note_whitelist = ["README.md", "readme.md", "index.md", "INDEX.md", "_index.md", "templates/*", "Templates/*", "模板/*", "*/README.md", "*/_index.md"]
large_file_top_n = 100
large_file_min_bytes = 1048576
path_length_limit = 240
cross_source_similarity_threshold = 0.62

[fix]
default_actions = ["F-01", "F-02", "F-04"]
max_apply_files = 200
max_move_files = 50
max_backups = 10

# 显式标签别名映射（仅配置在此处的规则会被 F-05 执行）
[fix.tag_aliases]
# "fcp_pp" = "fcp-pp"
# "D365" = "d365"

[report]
page_size = 100

[intake]
default_dir = "_work"

[intake.project_dirs]
d365 = "_work/01-D365平台"
fcp-pp = "_work/02-FCP-PP"
tools = "_work/03-工具脚本"
'''
