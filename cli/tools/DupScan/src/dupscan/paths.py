"""Cross-platform data directory resolution for DupScan (no persistent config file).

The tool itself never writes to the scanned tree; reports go to the local data
directory (or an explicit ``--out-dir``). Override with ``DUPSCAN_DATA_DIR`` for
tests and CI.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "DupScan"


def get_data_dir() -> Path:
    """Return the per-user local data directory, cross-platform."""
    override = os.environ.get("DUPSCAN_DATA_DIR")
    if override:
        return Path(override)

    local_appdata = os.environ.get("LOCALAPPDATA")
    if local_appdata:
        return Path(local_appdata) / APP_NAME

    if sys.platform == "win32":
        return Path.home() / "AppData" / "Local" / APP_NAME

    # Linux / macOS fallback: XDG-style user data location.
    xdg_data = os.environ.get("XDG_DATA_HOME")
    if xdg_data:
        return Path(xdg_data) / APP_NAME
    return Path.home() / ".local" / "share" / APP_NAME


def get_reports_dir() -> Path:
    """Default directory for generated reports."""
    return get_data_dir() / "reports"
