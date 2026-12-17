from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path

import psycopg2
from PySide6.QtCore import QThread, Signal, Qt
from PySide6.QtGui import QIcon, QFont
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout,
    QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMainWindow,
    QMessageBox, QPushButton, QProgressBar, QPlainTextEdit, QSizePolicy,
    QVBoxLayout, QWidget
)

APP_NAME = "1C Backup Studio"
APP_VERSION = "1.0"
BASE_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", BASE_DIR))
CONFIG_FILE = BASE_DIR / "config.json"
LOG_FILE = BASE_DIR / "backup.log"
DEFAULT_CONFIG = {
    "servers": [], "last_server": "", "last_port": "5432",
    "last_db_user": "", "last_1c_user": "", "last_backup_dir": ""
}


def load_config() -> dict:
    try:
        data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {**DEFAULT_CONFIG, **data}
    except (OSError, json.JSONDecodeError):
        pass
    return DEFAULT_CONFIG.copy()


config = load_config()


def save_config() -> None:
    temp = CONFIG_FILE.with_suffix(".tmp")
    temp.write_text(json.dumps(config, indent=2, ensure_ascii=False), encoding="utf-8")
    temp.replace(CONFIG_FILE)


def find_ibcmd() -> str | None:
    roots = (
        Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "1cv8",
        Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "1cv8",
    )
    candidates = [p / "bin" / "ibcmd.exe" for root in roots if root.is_dir()
                  for p in root.iterdir() if (p / "bin" / "ibcmd.exe").is_file()]
    if not candidates:
        return None
    return str(sorted(candidates, key=lambda p: p.parent.parent.name, reverse=True)[0])


def log(message: str) -> None:
    with LOG_FILE.open("a", encoding="utf-8") as stream:
        stream.write(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {message.rstrip()}\n")


class DatabaseWorker(QThread):
    completed = Signal(list)
    failed = Signal(str)

    def __init__(self, params: dict):
        super().__init__()
        self.params = params

    def run(self):
        try:
            with psycopg2.connect(**self.params) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT datname FROM pg_database "
                        "WHERE datistemplate = false ORDER BY datname"
                    )
                    self.completed.emit([row[0] for row in cur.fetchall()])
        except Exception as exc:
            self.failed.emit(str(exc))


def decode_process_output(data: bytes) -> str:
    """Decode ibcmd output, preferring UTF-8 and falling back to Windows code pages."""
    if not data:
        return ""
    for encoding in ("utf-8-sig", "cp866", "cp1251"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


class BackupWorker(QThread):
    succeeded = Signal(str)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, args: list[str], output_file: str):
        super().__init__()
        self.args = args
        self.output_file = output_file
        self.process: subprocess.Popen | None = None
        self.cancel_requested = threading.Event()

    def cancel(self):
        self.cancel_requested.set()
        process = self.process
        if process and process.poll() is None:
            try:
                process.terminate()
            except OSError:
                pass

    def run(self):
        try:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            self.process = subprocess.Popen(
                self.args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                creationflags=flags
            )
            stdout, stderr = self.process.communicate()
            out = decode_process_output(stdout)
            err = decode_process_output(stderr)
            # Windows may expose a failing process status as an unsigned DWORD.
            return_code = self.process.returncode
            display_code = return_code - 2**32 if return_code > 2**31 - 1 else return_code
            # Never log args: they contain database and 1C credentials.
            log(f"Backup target: {self.output_file}")
            log(f"Exit code: {display_code}")
            if out.strip():
                log("STDOUT:\n" + out)
            if err.strip():
                log("STDERR:\n" + err)
            if self.cancel_requested.is_set():
                self.cancelled.emit()
            elif return_code == 0 and Path(self.output_file).is_file():
                self.succeeded.emit(self.output_file)
            elif return_code == 0:
                self.failed.emit("ibcmd завершился без ошибки, но файл .dt не найден.\n" + out + "\n" + err)
            else:
                self.failed.emit(f"Код завершения: {display_code}\n\n{out}\n{err}")
        except Exception as exc:
            self.failed.emit(str(exc))
        finally:
            self.process = None


class DetailsDialog(QDialog):
    def __init__(self, title: str, content: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(760, 440)
        layout = QVBoxLayout(self)
        view = QPlainTextEdit()
        view.setFont(QFont("Cascadia Mono", 10))
        view.setReadOnly(True)
        view.setPlainText(content)
        layout.addWidget(view)
        close = QPushButton("Закрыть")
        close.clicked.connect(self.accept)
        layout.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)


class BackupStudio(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} · Версия 1 · PostgreSQL")
        icon_path = RESOURCE_DIR / "1c.svg"
        if icon_path.is_file():
            self.setWindowIcon(QIcon(str(icon_path)))
        self.resize(1180, 860)
        self.setMinimumSize(1040, 760)
        self.servers = list(config.get("servers", []))
        self.db_worker: DatabaseWorker | None = None
        self.backup_worker: BackupWorker | None = None
        self._build_ui()
        self._load_settings()

    def _build_ui(self):
        root = QWidget()
        self.setCentralWidget(root)
        shell = QHBoxLayout(root)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)

        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(224)
        side_layout = QVBoxLayout(sidebar)
        side_layout.setContentsMargins(20, 26, 18, 22)
        side_layout.setSpacing(12)

        brand = QLabel("1C")
        brand.setObjectName("brandMark")
        brand.setAlignment(Qt.AlignmentFlag.AlignCenter)
        brand.setFixedSize(42, 42)
        brand_row = QHBoxLayout()
        brand_row.addWidget(brand)
        brand_names = QVBoxLayout()
        brand_title = QLabel("BACKUP STUDIO")
        brand_title.setObjectName("brandTitle")
        brand_subtitle = QLabel("ИНСТРУМЕНТЫ 1С")
        brand_subtitle.setObjectName("brandSubtitle")
        brand_names.addWidget(brand_title)
        brand_names.addWidget(brand_subtitle)
        brand_row.addLayout(brand_names)
        brand_row.addStretch()
        side_layout.addLayout(brand_row)
        side_layout.addSpacing(28)

        nav_caption = QLabel("РАБОЧЕЕ ПРОСТРАНСТВО")
        nav_caption.setObjectName("sideCaption")
        side_layout.addWidget(nav_caption)
        nav_item = QLabel("▣   Резервное копирование")
        nav_item.setObjectName("navActive")
        nav_item.setMinimumHeight(42)
        side_layout.addWidget(nav_item)
        side_layout.addStretch()

        side_status = QFrame()
        side_status.setObjectName("sideStatus")
        status_layout = QVBoxLayout(side_status)
        status_layout.setContentsMargins(13, 12, 13, 12)
        status_label = QLabel("СОСТОЯНИЕ")
        status_label.setObjectName("sideCaption")
        status_value = QLabel("●  Готово к работе")
        status_value.setObjectName("sideStatusValue")
        status_hint = QLabel("PostgreSQL · ibcmd")
        status_hint.setObjectName("sideStatusHint")
        status_layout.addWidget(status_label)
        status_layout.addWidget(status_value)
        status_layout.addWidget(status_hint)
        side_layout.addWidget(side_status)
        side_footer = QLabel("1C Backup Studio  ·  v1.0")
        side_footer.setObjectName("sideFooter")
        side_layout.addWidget(side_footer)
        shell.addWidget(sidebar)

        content = QWidget()
        content.setObjectName("content")
        shell.addWidget(content, 1)
        outer = QVBoxLayout(content)
        outer.setContentsMargins(30, 25, 30, 24)
        outer.setSpacing(14)

        header = QHBoxLayout()
        titles = QVBoxLayout()
        eyebrow = QLabel("РАБОЧЕЕ ПРОСТРАНСТВО  /  1С")
        eyebrow.setObjectName("eyebrow")
        title = QLabel("Резервное копирование")
        title.setObjectName("appTitle")
        subtitle = QLabel("Создание резервных копий информационных баз на PostgreSQL")
        subtitle.setObjectName("muted")
        titles.addWidget(eyebrow)
        titles.addWidget(title)
        titles.addWidget(subtitle)
        header.addLayout(titles)
        header.addStretch()
        version = QLabel("v1.0")
        version.setObjectName("versionBadge")
        header.addWidget(version, 0, Qt.AlignmentFlag.AlignTop)
        outer.addLayout(header)

        db_card = self._card("01  Подключение к PostgreSQL")
        grid = QGridLayout(db_card)
        grid.setContentsMargins(20, 18, 20, 20)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(10)
        for column in range(4):
            grid.setColumnStretch(column, 1)
        grid.addWidget(self._section_heading("01  Подключение к PostgreSQL"), 0, 0, 1, 4)
        self.server = QComboBox()
        self.server.setEditable(True)
        self.server.addItems(self.servers)
        add = QPushButton("+")
        remove = QPushButton("−")
        add.setFixedWidth(42)
        remove.setFixedWidth(42)
        add.clicked.connect(self.add_server)
        remove.clicked.connect(self.remove_server)
        grid.addWidget(self._label("Сервер"), 1, 0)
        grid.addWidget(self._label("Порт"), 1, 1)
        grid.addWidget(self._label("Пользователь БД"), 1, 2)
        grid.addWidget(self._label("Пароль БД"), 1, 3)
        server_row = QHBoxLayout()
        server_row.addWidget(self.server, 1)
        server_row.addWidget(add)
        server_row.addWidget(remove)
        grid.addLayout(server_row, 2, 0)
        self.port = QLineEdit("5432")
        self.db_user = QLineEdit()
        self.db_password = QLineEdit()
        self.db_password.setEchoMode(QLineEdit.EchoMode.Password)
        grid.addWidget(self.port, 2, 1)
        grid.addWidget(self.db_user, 2, 2)
        grid.addWidget(self.db_password, 2, 3)
        grid.addWidget(self._label("База данных"), 3, 0)
        self.database = QComboBox()
        self.database.setEditable(False)
        self.database.setPlaceholderText("Сначала нажмите «Найти базы»")
        self.database.currentTextChanged.connect(self.update_preview)
        grid.addWidget(self.database, 4, 0, 1, 3)
        self.load_button = QPushButton("↻  Найти базы")
        self.load_button.clicked.connect(self.load_databases)
        grid.addWidget(self.load_button, 4, 3)
        outer.addWidget(db_card)

        onec_card = self._card("02  Учётные данные 1С")
        form = QFormLayout(onec_card)
        form.setContentsMargins(20, 18, 20, 20)
        form.setHorizontalSpacing(18)
        form.setVerticalSpacing(10)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.addRow(self._section_heading("02  Учётные данные 1С"))
        self.onec_user = QLineEdit()
        self.onec_password = QLineEdit()
        self.onec_password.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("Пользователь 1С", self.onec_user)
        form.addRow("Пароль 1С", self.onec_password)
        self.show_passwords = QCheckBox("Показать пароли")
        self.show_passwords.toggled.connect(self.toggle_passwords)
        form.addRow("", self.show_passwords)
        outer.addWidget(onec_card)

        backup_card = self._card("03  Резервная копия")
        backup_layout = QVBoxLayout(backup_card)
        backup_layout.setContentsMargins(20, 16, 20, 18)
        backup_layout.setSpacing(8)
        backup_layout.addWidget(self._section_heading("03  Резервная копия"))
        backup_layout.addWidget(self._label("Папка для сохранения"))
        path_row = QHBoxLayout()
        self.backup_dir = QLineEdit()
        self.backup_dir.setPlaceholderText("Выберите каталог для файлов .dt")
        browse = QPushButton("Обзор…")
        browse.clicked.connect(self.choose_directory)
        path_row.addWidget(self.backup_dir, 1)
        path_row.addWidget(browse)
        backup_layout.addLayout(path_row)
        self.preview = QLabel("Имя файла будет сформировано автоматически")
        self.preview.setObjectName("muted")
        self.preview.setWordWrap(True)
        self.preview.setMinimumHeight(30)
        self.preview.setMaximumHeight(38)
        self.preview.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        backup_layout.addWidget(self.preview)
        self.status = QLabel("●  Готово к работе")
        self.status.setObjectName("status")
        self.status.setFixedHeight(24)
        self.status.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        backup_layout.addWidget(self.status)

        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setFixedHeight(6)
        self.progress.setVisible(False)
        backup_layout.addWidget(self.progress)

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        buttons.setContentsMargins(0, 0, 0, 0)
        self.start_button = QPushButton("▶  СОЗДАТЬ РЕЗЕРВНУЮ КОПИЮ")
        self.start_button.setObjectName("primary")
        self.start_button.setMinimumWidth(0)
        self.start_button.setFixedHeight(44)
        self.start_button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.start_button.clicked.connect(self.start_backup)
        self.cancel_button = QPushButton("ОТМЕНИТЬ")
        self.cancel_button.setObjectName("danger")
        self.cancel_button.setFixedWidth(132)
        self.cancel_button.setFixedHeight(44)
        self.cancel_button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self.cancel_backup)
        buttons.addWidget(self.start_button, 1)
        buttons.addWidget(self.cancel_button)
        backup_layout.addLayout(buttons)
        outer.addWidget(backup_card)

        footer = QHBoxLayout()
        journal = QPushButton("Открыть журнал событий")
        journal.clicked.connect(self.open_log)
        footer.addWidget(journal)
        footer.addStretch()
        note = QLabel("Пароли не сохраняются в config.json и не записываются в журнал")
        note.setObjectName("muted")
        footer.addWidget(note)
        outer.addLayout(footer)

        self.setStyleSheet("""
            QWidget { background: #f3f6f9; color: #1a1c22; font-family: "Segoe UI"; font-size: 10pt; }
            QMainWindow { background: #f3f6f9; }
            QLabel { background: transparent; }
            QFrame#sidebar { background: #f6f6f8; border: 0; border-right: 1px solid #e8ebf0; }
            QWidget#content { background: #f3f6f9; }
            QLabel#brandMark { background: #0e65ef; color: white; border-radius: 12px; font-size: 18pt; font-weight: 800; }
            QLabel#brandTitle { color: #1a1c22; font-size: 10pt; font-weight: 800; letter-spacing: 1px; }
            QLabel#brandSubtitle { color: #858b98; font-size: 7pt; font-weight: 700; letter-spacing: 1px; }
            QLabel#sideCaption { color: #969ba6; font-size: 8pt; font-weight: 700; letter-spacing: 1px; }
            QLabel#navActive { background: #e6efff; color: #0f4cb6; border-radius: 9px; padding: 10px 12px; font-weight: 650; }
            QFrame#sideStatus { background: white; border: 1px solid #e7eaf0; border-radius: 11px; }
            QLabel#sideStatusValue { color: #087466; font-weight: 700; padding-top: 5px; }
            QLabel#sideStatusHint, QLabel#sideFooter { color: #9298a4; font-size: 8pt; }
            QLabel#appTitle { font-size: 22pt; font-weight: 750; color: #1a1c22; padding-top: 2px; }
            QLabel#eyebrow { color: #0e65ef; font-size: 8pt; font-weight: 750; letter-spacing: 1px; }
            QLabel#muted { color: #717987; }
            QLabel#versionBadge { color: #536176; background: white; border: 1px solid #e5e9f0; border-radius: 10px; padding: 7px 12px; font-weight: 650; }
            QLabel#section { color: #202b3b; font-size: 11pt; font-weight: 700; padding-bottom: 5px; }
            QLabel#status { background: transparent; border: none; padding: 5px 2px; color: #087466; font-weight: 650; }
            QFrame#card { background: white; border: 1px solid #e6eaf0; border-radius: 13px; }
            QLineEdit, QComboBox, QPlainTextEdit { background: #fff; color: #263449; border: 1px solid #dce2ea; border-radius: 8px; padding: 9px 11px; min-height: 22px; selection-background-color: #c9ddff; }
            QLineEdit:hover, QComboBox:hover { border-color: #b7c5d8; }
            QLineEdit:focus, QComboBox:focus { border: 1px solid #0e65ef; }
            QComboBox::drop-down { border: 0; width: 28px; }
            QComboBox QAbstractItemView { background: white; color: #263449; border: 1px solid #d9e2ee; selection-background-color: #e6efff; selection-color: #0f4cb6; padding: 5px; }
            QPushButton { background: #f1f3f6; color: #334155; border: 1px solid #e1e6ed; border-radius: 8px; padding: 9px 15px; min-height: 20px; font-weight: 650; }
            QPushButton:hover { background: #e8edf5; border-color: #d2dbe8; }
            QPushButton:pressed { background: #dce5f1; }
            QPushButton:disabled { color: #a0a8b4; background: #f4f5f7; border-color: #e8ebef; }
            QPushButton#primary { background: #0e65ef; color: white; border: 1px solid #0e65ef; font-weight: 750; padding: 11px 18px; }
            QPushButton#primary:hover { background: #0053d5; border-color: #0053d5; }
            QPushButton#primary:pressed { background: #0b45a8; }
            QPushButton#danger { background: #fff1f1; color: #b42318; border: 1px solid #f4d5d5; }
            QPushButton#danger:hover { background: #fee7e7; border-color: #efc1c1; }
            QProgressBar { background: #e9edf3; border: 0; border-radius: 3px; height: 6px; text-align: center; }
            QProgressBar::chunk { background: #0e65ef; border-radius: 3px; }
            QCheckBox { background: transparent; color: #536176; spacing: 8px; }
        """)
    def _card(self, heading: str) -> QFrame:
        frame = QFrame()
        frame.setObjectName("card")
        return frame

    @staticmethod
    def _section_heading(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("section")
        return label

    @staticmethod
    def _label(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("muted")
        return label

    def _load_settings(self):
        self.server.setCurrentText(config.get("last_server", ""))
        self.port.setText(config.get("last_port", "5432"))
        self.db_user.setText(config.get("last_db_user", ""))
        self.onec_user.setText(config.get("last_1c_user", ""))
        self.backup_dir.setText(config.get("last_backup_dir", ""))
        self.update_preview()

    def connection_params(self) -> dict:
        host, port, user = self.server.currentText().strip(), self.port.text().strip(), self.db_user.text().strip()
        if not host or not port or not user:
            raise ValueError("Укажите сервер, порт и пользователя PostgreSQL.")
        try:
            port_num = int(port)
            if not 1 <= port_num <= 65535:
                raise ValueError
        except ValueError:
            raise ValueError("Порт должен быть числом от 1 до 65535.")
        return {"host": host, "port": port_num, "user": user, "password": self.db_password.text(),
                "dbname": "postgres", "connect_timeout": 7}

    def add_server(self):
        host = self.server.currentText().strip()
        if not host:
            QMessageBox.warning(self, "Сервер", "Введите имя или IP-адрес сервера.")
            return
        if host not in self.servers:
            self.servers.append(host)
            self.server.addItem(host)
            config["servers"] = self.servers
            save_config()

    def remove_server(self):
        host = self.server.currentText().strip()
        if host in self.servers:
            self.servers.remove(host)
            self.server.removeItem(self.server.findText(host))
            config["servers"] = self.servers
            save_config()

    def load_databases(self):
        try:
            params = self.connection_params()
        except ValueError as exc:
            QMessageBox.warning(self, "Проверьте подключение", str(exc))
            return
        self.load_button.setEnabled(False)
        self.set_status("Подключение к PostgreSQL…", "busy")
        self.db_worker = DatabaseWorker(params)
        self.db_worker.completed.connect(self.databases_loaded)
        self.db_worker.failed.connect(self.database_failed)
        self.db_worker.finished.connect(lambda: self.load_button.setEnabled(True))
        self.db_worker.start()

    def databases_loaded(self, names: list):
        current = self.database.currentText()
        self.database.clear()
        self.database.addItems(names)
        if current and current in names:
            self.database.setCurrentText(current)
        self.set_status(f"Подключение успешно · найдено баз: {len(names)}", "success")
        self.update_preview()
        if names:
            self.database.setFocus()
            self.database.showPopup()

    def database_failed(self, error: str):
        self.set_status("Не удалось получить список баз", "error")
        QMessageBox.critical(self, "Ошибка PostgreSQL", error)

    def toggle_passwords(self, visible: bool):
        mode = QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password
        self.db_password.setEchoMode(mode)
        self.onec_password.setEchoMode(mode)

    def choose_directory(self):
        folder = QFileDialog.getExistingDirectory(self, "Папка для резервной копии", self.backup_dir.text())
        if folder:
            self.backup_dir.setText(folder)
            self.update_preview()

    def update_preview(self):
        name = self.database.currentText().strip() or "database"
        self.preview.setText(f"Будет создан файл: {name}_{datetime.now():%Y%m%d_%H%M}.dt")

    def save_non_secret_settings(self):
        config.update({
            "servers": self.servers, "last_server": self.server.currentText().strip(),
            "last_port": self.port.text().strip(), "last_db_user": self.db_user.text().strip(),
            "last_1c_user": self.onec_user.text().strip(), "last_backup_dir": self.backup_dir.text().strip()
        })
        save_config()

    def start_backup(self):
        if self.backup_worker and self.backup_worker.isRunning():
            return
        ibcmd = find_ibcmd()
        database = self.database.currentText().strip()
        folder = self.backup_dir.text().strip()
        if not ibcmd:
            QMessageBox.warning(self, "Невозможно начать", "Не найден ibcmd.exe. Проверьте установку платформы 1С.")
            return
        if not database:
            QMessageBox.warning(self, "Невозможно начать", "Выберите базу данных.")
            return
        if not folder or not Path(folder).is_dir():
            QMessageBox.warning(self, "Невозможно начать", "Выберите существующий каталог для резервной копии.")
            return
        if not self.onec_user.text().strip():
            QMessageBox.warning(self, "Невозможно начать", "Укажите пользователя 1С.")
            return
        try:
            params = self.connection_params()
        except ValueError as exc:
            QMessageBox.warning(self, "Проверьте подключение", str(exc))
            return

        self.save_non_secret_settings()
        output = str(Path(folder) / f"{database}_{datetime.now():%Y%m%d_%H%M%S}.dt")
        args = [ibcmd, "infobase", "dump", f'--db-server={params["host"]}', "--dbms=PostgreSQL",
                f"--db-name={database}", f'--db-user={params["user"]}', f'--db-pwd={params["password"]}',
                f"--user={self.onec_user.text().strip()}", f"--password={self.onec_password.text()}", output]
        self.start_button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.progress.setVisible(True)
        self.set_status("Создаётся резервная копия…", "busy")
        self.backup_worker = BackupWorker(args, output)
        self.backup_worker.succeeded.connect(self.backup_succeeded)
        self.backup_worker.failed.connect(self.backup_failed)
        self.backup_worker.cancelled.connect(self.backup_cancelled)
        self.backup_worker.finished.connect(self.backup_finished)
        self.backup_worker.start()

    def cancel_backup(self):
        if self.backup_worker and self.backup_worker.isRunning():
            self.backup_worker.cancel()
            self.cancel_button.setEnabled(False)
            self.set_status("Запрошена отмена резервного копирования…", "warning")

    def set_status(self, message: str, kind: str = "info"):
        colors = {
            "info": "#52657d", "busy": "#28538b", "success": "#216e42",
            "warning": "#8a5a12", "error": "#a52b23",
        }
        foreground = colors.get(kind, colors["info"])
        self.status.setText(f"●  {message}")
        self.status.setStyleSheet(
            f"background: transparent; border: none; padding: 5px 2px; "
            f"color: {foreground}; font-weight: 600;"
        )

    def backup_succeeded(self, path: str):
        self.set_status(f"Резервная копия создана: {path}", "success")
        QMessageBox.information(self, "Готово", f"Резервная копия создана:\n{path}")

    def backup_failed(self, details: str):
        self.set_status("Ошибка резервного копирования · подробности в журнале", "error")
        DetailsDialog("Ошибка ibcmd", details, self).exec()

    def backup_cancelled(self):
        self.set_status("Резервное копирование отменено", "warning")

    def backup_finished(self):
        self.start_button.setEnabled(True)
        self.cancel_button.setEnabled(False)
        self.progress.setVisible(False)

    def open_log(self):
        if not LOG_FILE.exists():
            QMessageBox.information(self, "Журнал", "Журнал пока пуст.")
            return
        DetailsDialog("Журнал событий", LOG_FILE.read_text(encoding="utf-8", errors="replace"), self).exec()

    def closeEvent(self, event):
        worker = self.backup_worker
        if worker and worker.isRunning():
            answer = QMessageBox.question(
                self, "Выполняется резервное копирование",
                "Остановить процесс резервного копирования и закрыть приложение?"
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            worker.cancel()
            worker.wait(5000)
        event.accept()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setFont(QFont("Segoe UI", 10))
    icon_path = BASE_DIR / "1c.svg"
    if icon_path.is_file():
        app.setWindowIcon(QIcon(str(icon_path)))
    window = BackupStudio()
    window.show()
    sys.exit(app.exec())
