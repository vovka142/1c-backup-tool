from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QFont, QIcon
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout,
    QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMainWindow,
    QMessageBox, QPushButton, QProgressBar, QPlainTextEdit, QScrollArea,
    QSizePolicy, QStackedWidget, QVBoxLayout, QWidget,
)

from backup_studio.config import APP_NAME, APP_VERSION, CONFIG_FILE, LOG_FILE, load_config, save_config
from backup_studio.services import find_ibcmd, safe_backup_name, write_log
from backup_studio.workers import BackupWorker, DatabaseWorker, UpdateCheckWorker

BASE_DIR = Path(__file__).resolve().parent
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", BASE_DIR))

DARK_QSS = r"""
* { font-family: "Segoe UI Variable", "Segoe UI", sans-serif; font-size: 13px; }
QMainWindow, QWidget#root { background: #f5f5f7; color: #1d1d1f; }
QWidget#sidebar { background: #ececf0; border-right: 1px solid #dedee3; }
QLabel { background: transparent; }
QLabel#brand { font-size: 17px; font-weight: 700; color: #202024; }
QLabel#brandMark { background: #e5484d; color: white; border-radius: 11px; font-size: 15px; font-weight: 800; }
QLabel#muted { color: #85858d; }
QLabel#eyebrow { color: #85858d; font-size: 11px; font-weight: 700; letter-spacing: 1px; }
QLabel#pageTitle { font-size: 29px; font-weight: 750; color: #1d1d1f; }
QLabel#cardTitle { font-size: 15px; font-weight: 700; color: #242428; }
QFrame#card { background: #ffffff; border: 1px solid #e6e6eb; border-radius: 15px; }
QFrame#metric { background: #ffffff; border: 1px solid #e6e6eb; border-radius: 13px; }
QLabel#metricValue { font-size: 23px; font-weight: 750; color: #202024; }
QLabel#metricCaption { color: #85858d; font-size: 12px; }
QLineEdit, QComboBox, QPlainTextEdit { background: #fbfbfd; color: #222226; border: 1px solid #d8d8df; border-radius: 9px; padding: 9px 11px; min-height: 21px; selection-background-color: #b9d5ff; }
QLineEdit:hover, QComboBox:hover { border-color: #b9b9c2; }
QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus { background: #ffffff; border: 1px solid #0a84ff; }
QComboBox::drop-down { border: 0; width: 28px; }
QComboBox QAbstractItemView { background: #fff; color: #222226; border: 1px solid #dedee5; selection-background-color: #e5f1ff; selection-color: #075fba; padding: 5px; }
QPushButton { background: #e9e9ee; color: #252529; border: 1px solid #dedee5; border-radius: 9px; padding: 9px 14px; min-height: 20px; font-weight: 600; }
QPushButton:hover { background: #dedee5; }
QPushButton:pressed { background: #d1d1d9; }
QPushButton:disabled { color: #a7a7ae; background: #f0f0f3; border-color: #e9e9ed; }
QPushButton#primary { background: #0a84ff; color: white; border: 1px solid #0a84ff; font-weight: 700; }
QPushButton#primary:hover { background: #0077ed; border-color: #0077ed; }
QPushButton#primary:pressed { background: #0066cc; }
QPushButton#destructive { background: #fff0ef; color: #c9342d; border: 1px solid #f4d0cd; }
QPushButton#nav { background: transparent; color: #55555d; border: 0; text-align: left; padding: 10px 12px; font-weight: 600; }
QPushButton#nav:hover { background: #e2e2e8; }
QPushButton#nav:checked { background: #d9eaff; color: #0866c6; }
QProgressBar { background: #e8e8ed; border: 0; border-radius: 4px; height: 7px; text-align: center; }
QProgressBar::chunk { background: #0a84ff; border-radius: 4px; }
QCheckBox { color: #55555d; spacing: 8px; }
QScrollArea { border: 0; background: transparent; }
"""


class DetailsDialog(QDialog):
    def __init__(self, title: str, content: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(760, 480)
        layout = QVBoxLayout(self)
        view = QPlainTextEdit()
        view.setReadOnly(True)
        view.setPlainText(content)
        view.setFont(QFont("Cascadia Code", 10))
        layout.addWidget(view)
        actions = QHBoxLayout()
        actions.addStretch()
        close = QPushButton("Закрыть")
        close.clicked.connect(self.accept)
        actions.addWidget(close)
        layout.addLayout(actions)


class BackupStudio(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} · {APP_VERSION}")
        self.setMinimumSize(980, 700)
        self.resize(1180, 800)
        icon = RESOURCE_DIR / "1c.svg"
        if icon.is_file():
            self.setWindowIcon(QIcon(str(icon)))
        self.config = load_config()
        self.servers = list(self.config.get("servers", []))
        self.db_worker: DatabaseWorker | None = None
        self.backup_worker: BackupWorker | None = None
        self.update_worker: UpdateCheckWorker | None = None
        self._build_ui()
        self._load_settings()
        self._refresh_dashboard()

    def _build_ui(self):
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        shell = QHBoxLayout(root)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)

        sidebar = QWidget()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(224)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(16, 22, 16, 18)
        side.setSpacing(8)
        brand_row = QHBoxLayout()
        mark = QLabel("1C")
        mark.setObjectName("brandMark")
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mark.setFixedSize(34, 34)
        brand = QLabel("Backup Studio")
        brand.setObjectName("brand")
        brand_row.addWidget(mark)
        brand_row.addWidget(brand)
        brand_row.addStretch()
        side.addLayout(brand_row)
        side.addSpacing(25)
        nav_label = QLabel("РАБОЧЕЕ ПРОСТРАНСТВО")
        nav_label.setObjectName("eyebrow")
        side.addWidget(nav_label)
        self.nav_buttons: list[QPushButton] = []
        nav_items = [("⌂", "Обзор"), ("↥", "Резервирование"), ("▤", "История"), ("◉", "Серверы"), ("⚙", "Настройки")]
        for index, (symbol, label) in enumerate(nav_items):
            button = QPushButton(f"{symbol}    {label}")
            button.setObjectName("nav")
            button.setCheckable(True)
            button.setChecked(index == 0)
            button.clicked.connect(lambda checked=False, i=index: self._navigate(i))
            side.addWidget(button)
            self.nav_buttons.append(button)
        side.addStretch()
        footer = QLabel(f"Версия {APP_VERSION}\nPostgreSQL · ibcmd")
        footer.setObjectName("muted")
        side.addWidget(footer)
        shell.addWidget(sidebar)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(30, 25, 30, 24)
        content_layout.setSpacing(18)
        self.pages = QStackedWidget()
        content_layout.addWidget(self.pages)
        shell.addWidget(content, 1)

        self.pages.addWidget(self._build_overview_page())
        self.pages.addWidget(self._build_backup_page())
        self.pages.addWidget(self._build_history_page())
        self.pages.addWidget(self._build_servers_page())
        self.pages.addWidget(self._build_settings_page())
        self.setStyleSheet(DARK_QSS)

    def _page(self, eyebrow: str, title: str, subtitle: str = "") -> tuple[QWidget, QVBoxLayout]:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(16)
        top = QVBoxLayout()
        top.setSpacing(5)
        label = QLabel(eyebrow.upper())
        label.setObjectName("eyebrow")
        heading = QLabel(title)
        heading.setObjectName("pageTitle")
        top.addWidget(label)
        top.addWidget(heading)
        if subtitle:
            sub = QLabel(subtitle)
            sub.setObjectName("muted")
            top.addWidget(sub)
        layout.addLayout(top)
        return page, layout

    @staticmethod
    def _card(title: str | None = None) -> tuple[QFrame, QVBoxLayout]:
        frame = QFrame()
        frame.setObjectName("card")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(20, 18, 20, 20)
        layout.setSpacing(13)
        if title:
            label = QLabel(title)
            label.setObjectName("cardTitle")
            layout.addWidget(label)
        return frame, layout

    @staticmethod
    def _field(label: str, widget: QWidget) -> QWidget:
        wrapper = QWidget()
        layout = QVBoxLayout(wrapper)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        caption = QLabel(label)
        caption.setObjectName("muted")
        layout.addWidget(caption)
        layout.addWidget(widget)
        return wrapper

    def _build_overview_page(self) -> QWidget:
        page, layout = self._page("Рабочее пространство", "Добро пожаловать", "Состояние резервного копирования информационных баз 1С.")
        metrics = QGridLayout()
        metrics.setSpacing(12)
        self.metric_last = self._metric("Последняя копия", "Пока нет данных")
        self.metric_count = self._metric("В истории", "0 операций")
        self.metric_tool = self._metric("Утилита 1С", "Проверка…")
        metrics.addWidget(self.metric_last, 0, 0)
        metrics.addWidget(self.metric_count, 0, 1)
        metrics.addWidget(self.metric_tool, 0, 2)
        layout.addLayout(metrics)
        card, body = self._card("Быстрый запуск")
        body.addWidget(QLabel("Создайте резервную копию выбранной информационной базы."))
        self.overview_status = QLabel("Готово к работе")
        self.overview_status.setObjectName("muted")
        body.addWidget(self.overview_status)
        actions = QHBoxLayout()
        go = QPushButton("Перейти к резервированию  →")
        go.setObjectName("primary")
        go.clicked.connect(lambda: self._navigate(1))
        actions.addWidget(go)
        actions.addStretch()
        body.addLayout(actions)
        layout.addWidget(card)
        layout.addStretch()
        return page

    def _metric(self, caption: str, value: str) -> QFrame:
        frame = QFrame()
        frame.setObjectName("metric")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(16, 15, 16, 16)
        layout.setSpacing(8)
        value_label = QLabel(value)
        value_label.setObjectName("metricValue")
        caption_label = QLabel(caption)
        caption_label.setObjectName("metricCaption")
        layout.addWidget(value_label)
        layout.addWidget(caption_label)
        frame.value_label = value_label
        return frame

    def _build_backup_page(self) -> QWidget:
        page, layout = self._page("Резервные копии", "Резервирование", "Подключитесь к PostgreSQL и сохраните базу 1С в формате .dt.")
        db_card, db_layout = self._card("Подключение к PostgreSQL")
        # Keep the connection fields at their natural height. Without explicit
        # row minima Qt may compress the grid when the window is short or DPI-scaled.
        db_card.setMinimumHeight(238)
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(12)
        grid.setRowMinimumHeight(0, 66)
        grid.setRowMinimumHeight(1, 66)
        self.server = QComboBox()
        self.server.setEditable(True)
        self.port = QLineEdit("5432")
        self.db_user = QLineEdit()
        self.db_password = QLineEdit()
        self.db_password.setEchoMode(QLineEdit.EchoMode.Password)
        grid.addWidget(self._field("Сервер или IP-адрес", self.server), 0, 0, 1, 2)
        grid.addWidget(self._field("Порт", self.port), 0, 2)
        grid.addWidget(self._field("Пользователь БД", self.db_user), 1, 0)
        grid.addWidget(self._field("Пароль БД", self.db_password), 1, 1)
        self.load_button = QPushButton("Найти базы данных")
        self.load_button.setMinimumHeight(42)
        self.load_button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.load_button.clicked.connect(self.load_databases)
        grid.addWidget(self.load_button, 1, 2, alignment=Qt.AlignmentFlag.AlignBottom)
        db_layout.addLayout(grid)
        db_row = QHBoxLayout()
        self.database = QComboBox()
        self.database.setPlaceholderText("Сначала найдите базы данных")
        self.database.currentTextChanged.connect(self.update_preview)
        db_row.addWidget(self._field("Информационная база", self.database), 1)
        db_layout.addLayout(db_row)
        layout.addWidget(db_card)

        credentials, credentials_layout = self._card("Учётная запись 1С")
        form = QGridLayout()
        form.setHorizontalSpacing(12)
        self.onec_user = QLineEdit()
        self.onec_password = QLineEdit()
        self.onec_password.setEchoMode(QLineEdit.EchoMode.Password)
        form.addWidget(self._field("Пользователь 1С", self.onec_user), 0, 0)
        form.addWidget(self._field("Пароль 1С", self.onec_password), 0, 1)
        self.show_passwords = QCheckBox("Показать пароли")
        self.show_passwords.toggled.connect(self.toggle_passwords)
        form.addWidget(self.show_passwords, 1, 0, 1, 2)
        credentials_layout.addLayout(form)
        layout.addWidget(credentials)

        output, output_layout = self._card("Место сохранения")
        path_row = QHBoxLayout()
        self.backup_dir = QLineEdit()
        self.backup_dir.setPlaceholderText("Выберите папку для файлов .dt")
        browse = QPushButton("Обзор…")
        browse.clicked.connect(self.choose_directory)
        path_row.addWidget(self.backup_dir, 1)
        path_row.addWidget(browse)
        output_layout.addLayout(path_row)
        self.preview = QLabel("Имя файла будет сформировано автоматически")
        self.preview.setObjectName("muted")
        self.preview.setWordWrap(True)
        output_layout.addWidget(self.preview)
        layout.addWidget(output)

        self.status = QLabel("●  Готово к работе")
        self.status.setObjectName("muted")
        layout.addWidget(self.status)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setVisible(False)
        layout.addWidget(self.progress)
        buttons = QHBoxLayout()
        buttons.addStretch()
        self.cancel_button = QPushButton("Отменить")
        self.cancel_button.setObjectName("destructive")
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self.cancel_backup)
        self.start_button = QPushButton("Создать резервную копию")
        self.start_button.setObjectName("primary")
        self.start_button.clicked.connect(self.start_backup)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.start_button)
        layout.addLayout(buttons)
        layout.addStretch()

        # A scroll container prevents cards and form rows from being clipped on
        # compact displays, high-DPI screens, and non-maximized windows.
        page.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(page)
        return scroll

    def _build_history_page(self) -> QWidget:
        page, layout = self._page("Операции", "История резервирования", "Недавние резервные копии, созданные на этом компьютере.")
        card, body = self._card("Последние операции")
        self.history_view = QPlainTextEdit()
        self.history_view.setReadOnly(True)
        self.history_view.setMinimumHeight(300)
        body.addWidget(self.history_view)
        refresh = QPushButton("Обновить")
        refresh.clicked.connect(self._refresh_history)
        body.addWidget(refresh, alignment=Qt.AlignmentFlag.AlignRight)
        layout.addWidget(card)
        layout.addStretch()
        return page

    def _build_servers_page(self) -> QWidget:
        page, layout = self._page("Подключения", "Сохранённые серверы", "Управляйте списком серверов PostgreSQL для быстрого доступа.")
        card, body = self._card("Список серверов")
        self.server_list = QComboBox()
        self.server_list.setEditable(True)
        body.addWidget(self.server_list)
        actions = QHBoxLayout()
        add = QPushButton("Добавить текущий сервер")
        add.clicked.connect(self.add_server)
        remove = QPushButton("Удалить выбранный")
        remove.setObjectName("destructive")
        remove.clicked.connect(self.remove_server)
        actions.addWidget(add)
        actions.addWidget(remove)
        actions.addStretch()
        body.addLayout(actions)
        layout.addWidget(card)
        layout.addStretch()
        return page

    def _build_settings_page(self) -> QWidget:
        page, layout = self._page("Приложение", "Настройки", "Расположение локальных данных и диагностическая информация.")
        card, body = self._card("Локальные данные")
        body.addWidget(QLabel(f"Настройки: {CONFIG_FILE}"))
        body.addWidget(QLabel(f"Журнал: {LOG_FILE}"))
        body.addWidget(QLabel("Пароли не сохраняются в файле настроек."))
        open_log = QPushButton("Открыть журнал событий")
        open_log.clicked.connect(self.open_log)
        body.addWidget(open_log, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(card)

        updates, updates_layout = self._card("Обновления приложения")
        self.update_version_label = QLabel(f"Установлена версия {APP_VERSION}")
        self.update_version_label.setObjectName("muted")
        self.update_status_label = QLabel("Проверяйте наличие новых стабильных выпусков на GitHub.")
        self.update_status_label.setWordWrap(True)
        self.update_status_label.setObjectName("muted")
        updates_layout.addWidget(self.update_version_label)
        updates_layout.addWidget(self.update_status_label)
        update_actions = QHBoxLayout()
        self.check_updates_button = QPushButton("Проверить обновления")
        self.check_updates_button.setObjectName("primary")
        self.check_updates_button.clicked.connect(self.check_for_updates)
        update_actions.addWidget(self.check_updates_button)
        update_actions.addStretch()
        updates_layout.addLayout(update_actions)
        layout.addWidget(updates)
        layout.addStretch()
        return page

    def check_for_updates(self):
        if self.update_worker and self.update_worker.isRunning():
            return
        self.check_updates_button.setEnabled(False)
        self.update_status_label.setText("Подключение к GitHub…")
        self.update_worker = UpdateCheckWorker(APP_VERSION)
        self.update_worker.update_available.connect(self._show_update_available)
        self.update_worker.up_to_date.connect(self._show_up_to_date)
        self.update_worker.failed.connect(self._show_update_error)
        self.update_worker.finished.connect(self._update_check_finished)
        self.update_worker.start()

    def _show_update_available(self, version: str, release_url: str, notes: str):
        self.update_status_label.setText(f"Доступна новая версия {version}.")
        details = notes[:3500] if notes else "Описание изменений для этого выпуска не опубликовано."
        message = QMessageBox(self)
        message.setIcon(QMessageBox.Icon.Information)
        message.setWindowTitle("Доступно обновление")
        message.setText(f"Найдена новая версия 1C Backup Studio: {version}")
        message.setInformativeText("Текущая версия: " + APP_VERSION + "\n\n" + details)
        open_button = message.addButton("Открыть страницу загрузки", QMessageBox.ButtonRole.AcceptRole)
        message.addButton("Позже", QMessageBox.ButtonRole.RejectRole)
        message.exec()
        if message.clickedButton() is open_button:
            QDesktopServices.openUrl(QUrl(release_url))

    def _show_up_to_date(self, version: str):
        if UpdateCheckWorker._version_tuple(APP_VERSION) == UpdateCheckWorker._version_tuple(version):
            self.update_status_label.setText(f"Установлена последняя версия ({APP_VERSION}).")
            message = f"Установлена последняя версия 1C Backup Studio — {APP_VERSION}."
        else:
            self.update_status_label.setText(f"Установленная версия {APP_VERSION} новее последнего стабильного выпуска ({version}).")
            message = (f"Установленная версия ({APP_VERSION}) новее последнего опубликованного "
                       f"стабильного выпуска ({version}). Обновление не требуется.")
        QMessageBox.information(self, "Обновления", message)

    def _show_update_error(self, details: str):
        self.update_status_label.setText("Не удалось проверить обновления. Попробуйте позже.")
        QMessageBox.warning(self, "Проверка обновлений", details)

    def _update_check_finished(self):
        self.check_updates_button.setEnabled(True)
        self.update_worker = None

    def _navigate(self, index: int):
        self.pages.setCurrentIndex(index)
        for i, button in enumerate(self.nav_buttons):
            button.setChecked(i == index)
        if index == 2:
            self._refresh_history()
        elif index == 3:
            self._refresh_servers()
        elif index == 0:
            self._refresh_dashboard()

    def _load_settings(self):
        self.server.addItems(self.servers)
        self.server.setCurrentText(self.config.get("last_server", ""))
        self.port.setText(str(self.config.get("last_port", "5432")))
        self.db_user.setText(self.config.get("last_db_user", ""))
        self.onec_user.setText(self.config.get("last_1c_user", ""))
        self.backup_dir.setText(self.config.get("last_backup_dir", ""))
        self._refresh_servers()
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
        host = self.server.currentText().strip() or self.server_list.currentText().strip()
        if not host:
            QMessageBox.warning(self, "Сервер", "Введите имя или IP-адрес сервера.")
            return
        if host.casefold() not in {x.casefold() for x in self.servers}:
            self.servers.append(host)
            self.config["servers"] = self.servers
            self._persist_config()
        self._refresh_servers()

    def remove_server(self):
        host = self.server_list.currentText().strip()
        if host in self.servers:
            self.servers.remove(host)
            self.config["servers"] = self.servers
            self._persist_config()
            self._refresh_servers()

    def _refresh_servers(self):
        if not hasattr(self, "server_list"):
            return
        current = self.server_list.currentText()
        self.server_list.blockSignals(True)
        self.server_list.clear()
        self.server_list.addItems(self.servers)
        self.server_list.setCurrentText(current if current in self.servers else "")
        self.server_list.blockSignals(False)

    def load_databases(self):
        if self.db_worker and self.db_worker.isRunning():
            return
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
        if current in names:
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
        if not hasattr(self, "preview"):
            return
        database = self.database.currentText().strip() or "database"
        self.preview.setText(f"Будет создан файл: {safe_backup_name(database)}")

    def _persist_config(self):
        try:
            save_config(self.config)
        except OSError as exc:
            QMessageBox.warning(self, "Настройки", f"Не удалось сохранить настройки:\n{exc}")

    def save_non_secret_settings(self):
        self.config.update({
            "servers": self.servers,
            "last_server": self.server.currentText().strip(),
            "last_port": self.port.text().strip(),
            "last_db_user": self.db_user.text().strip(),
            "last_1c_user": self.onec_user.text().strip(),
            "last_backup_dir": self.backup_dir.text().strip(),
        })
        self._persist_config()

    def start_backup(self):
        if self.backup_worker and self.backup_worker.isRunning():
            return
        ibcmd = find_ibcmd()
        database = self.database.currentText().strip()
        folder = Path(self.backup_dir.text().strip()) if self.backup_dir.text().strip() else None
        if not ibcmd:
            QMessageBox.warning(self, "Невозможно начать", "Не найден ibcmd.exe. Проверьте установку платформы 1С.")
            return
        if not database:
            QMessageBox.warning(self, "Невозможно начать", "Выберите информационную базу.")
            return
        if folder is None or not folder.is_dir():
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
        output = str(folder / safe_backup_name(database))
        args = [ibcmd, "infobase", "dump", f'--db-server={params["host"]} port={params["port"]}',
                "--dbms=PostgreSQL", f"--db-name={database}", f'--db-user={params["user"]}',
                f'--db-pwd={params["password"]}', f"--user={self.onec_user.text().strip()}",
                f"--password={self.onec_password.text()}", output]
        self.start_button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.progress.setVisible(True)
        self.set_status("Создаётся резервная копия…", "busy")
        self.overview_status.setText(f"Выполняется резервное копирование базы {database}")
        self.backup_worker = BackupWorker(args, output, [params["password"], self.onec_password.text()])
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
        colors = {"info": "#777780", "busy": "#0a84ff", "success": "#248a3d", "warning": "#b36b00", "error": "#d12f2f"}
        self.status.setText(f"●  {message}")
        self.status.setStyleSheet(f"color: {colors.get(kind, colors['info'])}; font-weight: 600;")
        self.overview_status.setText(message)

    def backup_succeeded(self, path: str, size: int):
        self.config.setdefault("recent_backups", []).insert(0, {"path": path, "size": size, "created": datetime.now().isoformat(timespec="seconds")})
        self.config["recent_backups"] = self.config["recent_backups"][:100]
        self._persist_config()
        self.set_status(f"Резервная копия создана · {size / (1024 * 1024):.1f} МБ", "success")
        self._refresh_dashboard()
        QMessageBox.information(self, "Готово", f"Резервная копия создана:\n{path}\n\nРазмер: {size / (1024 * 1024):.1f} МБ")

    def backup_failed(self, details: str):
        self.set_status("Ошибка резервного копирования · подробности в журнале", "error")
        DetailsDialog("Ошибка ibcmd", details, self).exec()

    def backup_cancelled(self):
        self.set_status("Резервное копирование отменено", "warning")

    def backup_finished(self):
        self.start_button.setEnabled(True)
        self.cancel_button.setEnabled(False)
        self.progress.setVisible(False)
        self._refresh_dashboard()

    def _refresh_dashboard(self):
        if not hasattr(self, "metric_last"):
            return
        recent = self.config.get("recent_backups", [])
        self.metric_count.value_label.setText(f"{len(recent)} операций")
        self.metric_last.value_label.setText(recent[0].get("created", "—").replace("T", " ") if recent else "Пока нет данных")
        self.metric_tool.value_label.setText("Найдена" if find_ibcmd() else "Не найдена")

    def _refresh_history(self):
        records = self.config.get("recent_backups", [])
        lines = []
        for item in records:
            lines.append(f"{item.get('created', 'Дата неизвестна')}  ·  {item.get('size', 0) / (1024 * 1024):.1f} МБ\n{item.get('path', '')}")
        self.history_view.setPlainText("\n\n".join(lines) if lines else "История пока пуста.")

    def open_log(self):
        if not LOG_FILE.exists():
            QMessageBox.information(self, "Журнал", "Журнал пока пуст.")
            return
        DetailsDialog("Журнал событий", LOG_FILE.read_text(encoding="utf-8", errors="replace"), self).exec()

    def closeEvent(self, event):
        if self.update_worker and self.update_worker.isRunning():
            self.update_worker.wait(7500)
            if self.update_worker.isRunning():
                event.ignore()
                QMessageBox.warning(self, "Проверка обновлений", "Дождитесь завершения проверки обновлений перед закрытием приложения.")
                return
        workers = [worker for worker in (self.db_worker, self.backup_worker) if worker and worker.isRunning()]
        if not workers:
            event.accept()
            return
        answer = QMessageBox.question(self, "Выполняется операция", "Остановить активные операции и закрыть приложение?")
        if answer != QMessageBox.StandardButton.Yes:
            event.ignore()
            return
        if self.backup_worker and self.backup_worker.isRunning():
            self.backup_worker.cancel()
        for worker in workers:
            worker.wait(6000)
            if worker.isRunning():
                event.ignore()
                QMessageBox.warning(self, "Операция ещё выполняется", "Дождитесь завершения операции перед закрытием приложения.")
                return
        event.accept()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("1C Backup Studio")
    app.setStyle("Fusion")
    app.setFont(QFont("Segoe UI", 10))
    icon = RESOURCE_DIR / "1c.svg"
    if icon.is_file():
        app.setWindowIcon(QIcon(str(icon)))
    window = BackupStudio()
    window.show()
    sys.exit(app.exec())
