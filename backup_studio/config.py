from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

APP_NAME = "1C Backup Studio"
APP_VERSION = "2.1.1"


def data_directory() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    elif sys_platform() == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    path = base / "1C Backup Studio"
    path.mkdir(parents=True, exist_ok=True)
    return path


def sys_platform() -> str:
    import sys
    return sys.platform


DATA_DIR = data_directory()
CONFIG_FILE = DATA_DIR / "config.json"
LOG_FILE = DATA_DIR / "backup.log"
DEFAULT_CONFIG: dict[str, Any] = {
    "servers": [], "last_server": "", "last_port": "5432",
    "last_db_user": "", "last_1c_user": "", "last_backup_dir": "",
    "theme": "system", "recent_backups": [],
}


def load_config() -> dict[str, Any]:
    try:
        raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("Configuration root must be an object")
        result = {**DEFAULT_CONFIG, **raw}
        result["servers"] = list(dict.fromkeys(str(x) for x in result.get("servers", []) if str(x).strip()))
        result["recent_backups"] = list(result.get("recent_backups", []))[:100]
        return result
    except (OSError, json.JSONDecodeError, ValueError, TypeError):
        return DEFAULT_CONFIG.copy()


def save_config(config: dict[str, Any]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(config, ensure_ascii=False, indent=2)
    fd, temp_name = tempfile.mkstemp(prefix="config-", suffix=".tmp", dir=DATA_DIR)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        Path(temp_name).replace(CONFIG_FILE)
    except Exception:
        Path(temp_name).unlink(missing_ok=True)
        raise
