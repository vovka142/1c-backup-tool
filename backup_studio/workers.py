from __future__ import annotations

import subprocess
import threading
import json
import re
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import psycopg2
from PySide6.QtCore import QThread, Signal

from .services import write_log


def decode_process_output(data: bytes) -> str:
    if not data:
        return ""
    for encoding in ("utf-8-sig", "cp866", "cp1251"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            pass
    return data.decode("utf-8", errors="replace")


class DatabaseWorker(QThread):
    completed = Signal(list)
    failed = Signal(str)

    def __init__(self, params: dict):
        super().__init__()
        self.params = params.copy()

    def run(self) -> None:
        try:
            with psycopg2.connect(**self.params) as conn:
                with conn.cursor() as cursor:
                    cursor.execute("SELECT datname FROM pg_database WHERE datistemplate = false ORDER BY datname")
                    self.completed.emit([row[0] for row in cursor.fetchall()])
        except Exception as exc:
            self.failed.emit(str(exc))


class BackupWorker(QThread):
    succeeded = Signal(str, int)
    failed = Signal(str)
    cancelled = Signal()
    progress_text = Signal(str)

    def __init__(self, args: list[str], output_file: str, secrets: list[str] | None = None):
        super().__init__()
        self.args = args.copy()
        self.output_file = output_file
        self.secrets = [value for value in (secrets or []) if value]
        self._cancel = threading.Event()
        self._process: subprocess.Popen | None = None

    def cancel(self) -> None:
        self._cancel.set()
        process = self._process
        if process and process.poll() is None:
            try:
                process.terminate()
            except OSError:
                pass

    def run(self) -> None:
        try:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            self._process = subprocess.Popen(
                self.args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                creationflags=flags, shell=False,
            )
            while True:
                try:
                    stdout, stderr = self._process.communicate(timeout=0.35)
                    break
                except subprocess.TimeoutExpired:
                    if self._cancel.is_set():
                        try:
                            self._process.terminate()
                        except OSError:
                            pass
                        try:
                            stdout, stderr = self._process.communicate(timeout=3)
                        except subprocess.TimeoutExpired:
                            self._process.kill()
                            stdout, stderr = self._process.communicate()
                        break
            out, err = decode_process_output(stdout), decode_process_output(stderr)
            for secret in self.secrets:
                out = out.replace(secret, "••••••")
                err = err.replace(secret, "••••••")
            code = self._process.returncode
            display_code = code - 2**32 if code is not None and code > 2**31 - 1 else code
            # Never write command-line arguments: they contain database credentials.
            write_log(f"Backup target: {self.output_file}")
            write_log(f"Process exit code: {display_code}")
            if out.strip():
                write_log("STDOUT:\n" + out)
            if err.strip():
                write_log("STDERR:\n" + err)
            if self._cancel.is_set():
                Path(self.output_file).unlink(missing_ok=True)
                self.cancelled.emit()
            elif code == 0 and Path(self.output_file).is_file() and Path(self.output_file).stat().st_size > 0:
                size = Path(self.output_file).stat().st_size
                self.succeeded.emit(self.output_file, size)
            elif code == 0:
                self.failed.emit("ibcmd завершился без ошибки, но файл .dt отсутствует или пуст.\n\n" + out + "\n" + err)
            else:
                self.failed.emit(f"Код завершения: {display_code}\n\n{out}\n{err}".strip())
        except Exception as exc:
            self.failed.emit(str(exc))
        finally:
            self._process = None


class UpdateCheckWorker(QThread):
    """Check the latest stable GitHub Release without blocking the GUI."""

    update_available = Signal(str, str, str)
    up_to_date = Signal(str)
    failed = Signal(str)

    RELEASE_API = "https://api.github.com/repos/vovka142/1c-backup-tool/releases/latest"

    def __init__(self, current_version: str):
        super().__init__()
        self.current_version = current_version

    @staticmethod
    def _version_tuple(value: str) -> tuple[int, int, int, int]:
        match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)(?:\.(\d+))?", value.strip(), re.IGNORECASE)
        if not match:
            raise ValueError(f"Неподдерживаемый формат версии: {value!r}")
        return tuple(int(part or 0) for part in match.groups())

    def run(self) -> None:
        request = Request(
            self.RELEASE_API,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": "1C-Backup-Studio-Update-Checker",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        try:
            with urlopen(request, timeout=7) as response:
                payload = json.loads(response.read(1024 * 1024).decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("GitHub вернул неожиданный формат ответа.")
            tag = str(payload.get("tag_name", "")).strip()
            release_url = str(payload.get("html_url", "")).strip()
            notes = str(payload.get("body", "")).strip()
            if not tag or not release_url.startswith("https://github.com/vovka142/1c-backup-tool/releases/"):
                raise ValueError("GitHub вернул некорректные данные о выпуске.")
            latest = self._version_tuple(tag)
            current = self._version_tuple(self.current_version)
            if latest > current:
                self.update_available.emit(tag.lstrip("v"), release_url, notes)
            else:
                self.up_to_date.emit(self.current_version)
        except HTTPError as exc:
            if exc.code == 404:
                self.failed.emit("На GitHub пока нет опубликованных стабильных выпусков.")
            elif exc.code == 403:
                self.failed.emit("GitHub временно ограничил запросы. Попробуйте проверить обновления позже.")
            else:
                self.failed.emit(f"GitHub вернул ошибку HTTP {exc.code}.")
        except (URLError, TimeoutError) as exc:
            self.failed.emit(f"Не удалось связаться с GitHub: {exc}")
        except (OSError, UnicodeError, json.JSONDecodeError, ValueError, TypeError) as exc:
            self.failed.emit(f"Не удалось проверить обновления: {exc}")
