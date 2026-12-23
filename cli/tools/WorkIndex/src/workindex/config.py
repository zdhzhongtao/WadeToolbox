"""Configuration and runtime path management for WorkIndex.

Stores config in %APPDATA%\\WorkIndex\\config.toml and index/cache/logs in
%LOCALAPPDATA%\\WorkIndex\\ so indexed directories stay strictly untouched.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import tomllib

from .ocr import (
    DEFAULT_OCR_BATCH_SIZE,
    DEFAULT_OCR_EXTENSIONS,
    DEFAULT_OCR_MAX_EDGE,
    DEFAULT_OCR_MAX_FILE_BYTES,
    DEFAULT_OCR_PER_IMAGE_TIMEOUT,
    DEFAULT_OCR_PROBE_TIMEOUT,
)

APP_NAME = "WorkIndex"

DEFAULT_ROOT = r"C:\1A.Work"

DEFAULT_EXCLUDE_DIRS: tuple[str, ...] = (
    "node_modules",
    ".git",
    "bin",
    "obj",
    "dist",
    ".vs",
    ".next",
    ".venv",
    "__pycache__",
    "packages",
    ".gradle",
    ".idea",
)

DEFAULT_IGNORE_FILES: tuple[str, ...] = (
    "*.min.js",
    "*.map",
    "*.lock",
    "*.pfx",
    "*.pem",
    "*.key",
    ".env*",
    "*.dll",
    "*.exe",
    "*.zip",
    "*.7z",
    "switch_*_model.*",
)

DEFAULT_EXTENSIONS: tuple[str, ...] = (
    # Documents
    ".md",
    ".markdown",
    ".txt",
    ".rst",
    # Scripts (includes .scratch one-off scripts)
    ".ps1",
    ".psm1",
    ".bat",
    ".cmd",
    ".sh",
    ".py",
    ".js",
    ".ts",
    ".vbs",
    # Source code
    ".cs",
    ".xaml",
    ".java",
    ".kt",
    ".sql",
    ".css",
    ".scss",
    ".vue",
    # Config and data
    ".json",
    ".yaml",
    ".yml",
    ".toml",
    ".ini",
    ".config",
    ".xml",
    ".csv",
    ".tsv",
    ".csproj",
    # Web / clippings
    ".html",
    ".htm",
)

DEFAULT_MAX_FILE_BYTES = 1 * 1024 * 1024  # 1 MB

DEFAULT_EXT_MAX_BYTES: dict[str, int] = {
    ".md": 2 * 1024 * 1024,
    ".markdown": 2 * 1024 * 1024,
    ".txt": 2 * 1024 * 1024,
    ".docx": 16 * 1024 * 1024,
    ".xlsx": 16 * 1024 * 1024,
    ".pptx": 16 * 1024 * 1024,
}

DEFAULT_VAULT_REL_PREFIX = "Tools.Document/PersonalNote"
DEFAULT_OBSIDIAN_VAULT_NAME = "PersonalNote"
DEFAULT_BATCH_SIZE = 200


@dataclass(slots=True)
class Config:
    root: str = DEFAULT_ROOT
    exclude_dirs: list[str] = field(default_factory=lambda: list(DEFAULT_EXCLUDE_DIRS))
    ignore_files: list[str] = field(default_factory=lambda: list(DEFAULT_IGNORE_FILES))
    extensions: list[str] = field(default_factory=lambda: list(DEFAULT_EXTENSIONS))
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES
    ext_max_bytes: dict[str, int] = field(default_factory=lambda: dict(DEFAULT_EXT_MAX_BYTES))
    vault_rel_prefix: str = DEFAULT_VAULT_REL_PREFIX
    obsidian_vault_path: str = ""
    obsidian_vault_name: str = DEFAULT_OBSIDIAN_VAULT_NAME
    mdviewer_path: str = ""
    batch_size: int = DEFAULT_BATCH_SIZE
    office_enabled: bool = True
    ocr_enabled: bool = True
    ocr_include_prefixes: list[str] = field(default_factory=lambda: [DEFAULT_VAULT_REL_PREFIX])
    ocr_extensions: list[str] = field(default_factory=lambda: list(DEFAULT_OCR_EXTENSIONS))
    ocr_max_file_bytes: int = DEFAULT_OCR_MAX_FILE_BYTES
    ocr_snapview_path: str = ""
    ocr_lang: str = ""
    ocr_batch_size: int = DEFAULT_OCR_BATCH_SIZE
    ocr_max_edge: int = DEFAULT_OCR_MAX_EDGE
    ocr_per_image_timeout: int = DEFAULT_OCR_PER_IMAGE_TIMEOUT
    ocr_probe_timeout: int = DEFAULT_OCR_PROBE_TIMEOUT
    ocr_skip_version_check: bool = False

    def effective_extensions(self) -> list[str]:
        """Configured extension whitelist plus Office OOXML extensions when enabled."""
        exts = list(self.extensions)
        if self.office_enabled:
            for ext in (".docx", ".xlsx", ".pptx"):
                if ext not in exts:
                    exts.append(ext)
        return exts

    def resolved_vault_path(self) -> Path:
        if self.obsidian_vault_path:
            return Path(self.obsidian_vault_path)
        return Path(self.root) / Path(*self.vault_rel_prefix.split("/"))

    def normalized_vault_prefix(self) -> str:
        prefix = self.vault_rel_prefix.replace("\\", "/").strip("/")
        return prefix


def normalize_ext(ext: str) -> str:
    value = ext.strip().lower()
    if not value:
        return ""
    if not value.startswith("."):
        value = "." + value
    return value


def get_config_dir() -> Path:
    override = os.environ.get("WORKINDEX_CONFIG_DIR")
    if override:
        return Path(override)
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / APP_NAME
    return Path.home() / "AppData" / "Roaming" / APP_NAME


def get_data_dir() -> Path:
    override = os.environ.get("WORKINDEX_DATA_DIR")
    if override:
        return Path(override)
    local_appdata = os.environ.get("LOCALAPPDATA")
    if local_appdata:
        return Path(local_appdata) / APP_NAME
    return Path.home() / "AppData" / "Local" / APP_NAME


def get_config_path() -> Path:
    return get_config_dir() / "config.toml"


def get_db_path() -> Path:
    return get_data_dir() / "index.db"


def get_last_results_path() -> Path:
    return get_data_dir() / "last.json"


def get_log_path() -> Path:
    return get_data_dir() / "logs" / "index.log"


def get_exports_dir() -> Path:
    return get_data_dir() / "exports"


def default_mdviewer_path() -> str:
    local_appdata = os.environ.get("LOCALAPPDATA")
    if not local_appdata:
        return ""
    candidate = Path(local_appdata) / "Programs" / "MdViewer" / "MdViewer.exe"
    return str(candidate) if candidate.is_file() else ""


def _toml_str(value: str) -> str:
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\r", "\\r")
        .replace("\n", "\\n")
        .replace("\t", "\\t")
    )
    return f'"{escaped}"'


def _toml_str_list(values: list[str]) -> str:
    if not values:
        return "[]"
    lines = ["["]
    for item in values:
        lines.append(f"  {_toml_str(item)},")
    lines.append("]")
    return "\n".join(lines)


def render_config_toml(cfg: Config) -> str:
    ext_limits_lines = ["[limits.ext_max_bytes]"]
    for ext, limit in sorted(cfg.ext_max_bytes.items()):
        ext_limits_lines.append(f"{_toml_str(normalize_ext(ext))} = {int(limit)}")

    parts = [
        "# WorkIndex configuration",
        "# Indexed directories are always treated as read-only.",
        "",
        f"root = {_toml_str(cfg.root)}",
        f"batch_size = {int(cfg.batch_size)}",
        "",
        "[office]",
        "# Extract text from .docx/.xlsx/.pptx via stdlib zip+XML (no third-party deps)",
        f"enabled = {'true' if cfg.office_enabled else 'false'}",
        "",
        "[ocr]",
        "# Extract text from images via SnapView.exe ocr (>= 0.0.10, zero third-party deps)",
        f"enabled = {'true' if cfg.ocr_enabled else 'false'}",
        "# Relative path prefixes under root to OCR (empty list [] means scan all images)",
        f"include_prefixes = {_toml_str_list(cfg.ocr_include_prefixes)}",
        f"extensions = {_toml_str_list(cfg.ocr_extensions)}",
        f"max_file_bytes = {int(cfg.ocr_max_file_bytes)}",
        f"snapview_path = {_toml_str(cfg.ocr_snapview_path)}",
        f"lang = {_toml_str(cfg.ocr_lang)}",
        f"batch_size = {int(cfg.ocr_batch_size)}",
        f"max_edge = {int(cfg.ocr_max_edge)}",
        f"per_image_timeout = {int(cfg.ocr_per_image_timeout)}",
        f"probe_timeout = {int(cfg.ocr_probe_timeout)}",
        f"skip_version_check = {'true' if cfg.ocr_skip_version_check else 'false'}",
        "",
        "[scan]",
        "# Do NOT add .scratch here; it holds high-value troubleshooting scripts.",
        f"exclude_dirs = {_toml_str_list(cfg.exclude_dirs)}",
        f"ignore_files = {_toml_str_list(cfg.ignore_files)}",
        f"extensions = {_toml_str_list(cfg.extensions)}",
        "",
        "[limits]",
        f"max_file_bytes = {int(cfg.max_file_bytes)}",
        "",
        "\n".join(ext_limits_lines),
        "",
        "[vault]",
        f"rel_prefix = {_toml_str(cfg.normalized_vault_prefix())}",
        f"obsidian_vault_name = {_toml_str(cfg.obsidian_vault_name)}",
        f"obsidian_vault_path = {_toml_str(cfg.obsidian_vault_path)}",
        "",
        "[opener]",
        f"mdviewer_path = {_toml_str(cfg.mdviewer_path)}",
        "",
    ]
    return "\n".join(parts)


def write_default_config(
    *,
    root: str | None = None,
    force: bool = False,
    config_path: Path | None = None,
) -> tuple[Path, bool]:
    """Write default config.toml and ensure data/log directories exist.

    Returns (config_path, created_or_overwritten).
    """
    cfg_path = config_path or get_config_path()
    data_dir = get_data_dir()
    log_dir = data_dir / "logs"

    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    log_dir.mkdir(parents=True, exist_ok=True)

    if cfg_path.exists() and not force:
        return cfg_path, False

    cfg = Config(
        root=root or DEFAULT_ROOT,
        mdviewer_path=default_mdviewer_path(),
    )
    # 原子写入：先写同目录临时文件再 os.replace，避免中途中断留下半截 config.toml
    tmp_path = cfg_path.with_name(cfg_path.name + f".{os.getpid()}.tmp")
    try:
        tmp_path.write_text(render_config_toml(cfg), encoding="utf-8")
        os.replace(tmp_path, cfg_path)
    except BaseException:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise
    return cfg_path, True


def load_config(config_path: Path | None = None) -> Config:
    """Load config.toml if present, otherwise return default Config."""
    cfg_path = config_path or get_config_path()
    cfg = Config(mdviewer_path=default_mdviewer_path())
    if not cfg_path.is_file():
        return cfg

    with cfg_path.open("rb") as fh:
        raw = tomllib.load(fh)

    if isinstance(raw.get("root"), str) and raw["root"].strip():
        cfg.root = raw["root"].strip()
    if isinstance(raw.get("batch_size"), int) and raw["batch_size"] > 0:
        cfg.batch_size = raw["batch_size"]

    office = raw.get("office")
    if isinstance(office, dict) and isinstance(office.get("enabled"), bool):
        cfg.office_enabled = office["enabled"]

    ocr = raw.get("ocr")
    if isinstance(ocr, dict):
        if isinstance(ocr.get("enabled"), bool):
            cfg.ocr_enabled = ocr["enabled"]
        if isinstance(ocr.get("include_prefixes"), list):
            cfg.ocr_include_prefixes = [
                str(x).replace("\\", "/").strip().strip("/")
                for x in ocr["include_prefixes"]
                if str(x).strip()
            ]
        if isinstance(ocr.get("extensions"), list):
            exts = [
                norm for norm in (normalize_ext(str(x)) for x in ocr["extensions"]) if norm
            ]
            if exts:
                cfg.ocr_extensions = list(dict.fromkeys(exts))
        if isinstance(ocr.get("max_file_bytes"), int) and not isinstance(ocr.get("max_file_bytes"), bool) and ocr["max_file_bytes"] > 0:
            cfg.ocr_max_file_bytes = ocr["max_file_bytes"]
        if isinstance(ocr.get("snapview_path"), str):
            cfg.ocr_snapview_path = ocr["snapview_path"].strip()
        if isinstance(ocr.get("lang"), str):
            cfg.ocr_lang = ocr["lang"].strip()
        if isinstance(ocr.get("batch_size"), int) and not isinstance(ocr.get("batch_size"), bool) and ocr["batch_size"] > 0:
            cfg.ocr_batch_size = min(1000, ocr["batch_size"])
        if isinstance(ocr.get("max_edge"), int) and not isinstance(ocr.get("max_edge"), bool):
            cfg.ocr_max_edge = max(512, min(4096, ocr["max_edge"]))
        if isinstance(ocr.get("per_image_timeout"), int) and not isinstance(ocr.get("per_image_timeout"), bool):
            cfg.ocr_per_image_timeout = max(1, min(3600, ocr["per_image_timeout"]))
        if isinstance(ocr.get("probe_timeout"), int) and not isinstance(ocr.get("probe_timeout"), bool):
            cfg.ocr_probe_timeout = max(1, min(120, ocr["probe_timeout"]))
        if isinstance(ocr.get("skip_version_check"), bool):
            cfg.ocr_skip_version_check = ocr["skip_version_check"]

    scan = raw.get("scan")
    if isinstance(scan, dict):
        if isinstance(scan.get("exclude_dirs"), list):
            cfg.exclude_dirs = [str(x) for x in scan["exclude_dirs"] if str(x).strip()]
        if isinstance(scan.get("ignore_files"), list):
            cfg.ignore_files = [str(x) for x in scan["ignore_files"] if str(x).strip()]
        if isinstance(scan.get("extensions"), list):
            cfg.extensions = [
                norm for norm in (normalize_ext(str(x)) for x in scan["extensions"]) if norm
            ]

    limits = raw.get("limits")
    if isinstance(limits, dict):
        if isinstance(limits.get("max_file_bytes"), int) and limits["max_file_bytes"] > 0:
            cfg.max_file_bytes = limits["max_file_bytes"]
        ext_max = limits.get("ext_max_bytes")
        if isinstance(ext_max, dict):
            # 以默认上限为基线覆盖，避免用户只写一项时丢掉内置的 .md/Office 放宽上限
            merged: dict[str, int] = dict(DEFAULT_EXT_MAX_BYTES)
            for k, v in ext_max.items():
                norm_k = normalize_ext(str(k))
                if norm_k and isinstance(v, int) and v > 0:
                    merged[norm_k] = v
            cfg.ext_max_bytes = merged

    vault = raw.get("vault")
    if isinstance(vault, dict):
        if isinstance(vault.get("rel_prefix"), str) and vault["rel_prefix"].strip():
            cfg.vault_rel_prefix = vault["rel_prefix"].strip()
        if isinstance(vault.get("obsidian_vault_name"), str) and vault["obsidian_vault_name"].strip():
            cfg.obsidian_vault_name = vault["obsidian_vault_name"].strip()
        if isinstance(vault.get("obsidian_vault_path"), str):
            cfg.obsidian_vault_path = vault["obsidian_vault_path"].strip()

    opener = raw.get("opener")
    if isinstance(opener, dict):
        if isinstance(opener.get("mdviewer_path"), str) and opener["mdviewer_path"].strip():
            cfg.mdviewer_path = opener["mdviewer_path"].strip()

    return cfg
