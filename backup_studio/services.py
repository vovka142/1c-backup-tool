from __future__ import annotations

import os
import threading
from datetime import datetime
from pathlib import Path

from .config import LOG_FILE

_log_lock = threading.Lock()


def find_ibcmd() -> str | None:
    roots = (
        Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "1cv8",
        Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "1cv8",
    )
    candidates: list[Path] = []
    for root in roots:
        if not root.is_dir():
            continue
        try:
            candidates.extend(p / "bin" / "ibcmd.exe" for p in root.iterdir()
                              if p.is_dir() and (p / "bin" / "ibcmd.exe").is_file())
        except OSError:
            continue
    if not candidates:
        return None
    # Version directory names are normally numeric; tuple sorting avoids 8.3 < 8.30.
    def version_key(path: Path) -> tuple:
        parts = path.parent.parent.name.split(".")
        return tuple((0, int(p)) if p.isdigit() else (1, p.lower()) for p in parts)
    return str(max(candidates, key=version_key))


def write_log(message: str) -> None:
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    line = f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {message.rstrip()}\n"
    with _log_lock:
        with LOG_FILE.open("a", encoding="utf-8") as stream:
            stream.write(line)


def safe_backup_name(database: str, timestamp: datetime | None = None) -> str:
    # Database names are external input; never allow them to become path components.
    cleaned = "".join(c if c.isalnum() or c in "-_." else "_" for c in database).strip("._")
    if not cleaned:
        cleaned = "database"
    stamp = (timestamp or datetime.now()).strftime("%Y%m%d_%H%M%S")
    return f"{cleaned}_{stamp}.dt"
