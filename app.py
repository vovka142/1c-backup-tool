from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk
import psycopg2


APP_NAME = "1C Backup Studio"
APP_VERSION = "2.0.0"

if getattr(sys, "frozen", False):
    BASE_DIR = Path(sys.executable).resolve().parent
else:
    BASE_DIR = Path(__file__).resolve().parent

CONFIG_FILE = BASE_DIR / "config.json"
LOG_FILE = BASE_DIR / "backup.log"

DEFAULT_CONFIG = {
    "servers": [],
    "last_server": "",
    "last_port": "5432",
    "last_db_user": "",
    "last_1c_user": "",
    "last_backup_dir": "",
}


def load_config() -> dict:
    try:
        if CONFIG_FILE.exists():
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {**DEFAULT_CONFIG, **data}
    except (OSError, json.JSONDecodeError):
        pass
    return DEFAULT_CONFIG.copy()


config = load_config()


def save_config() -> None:
    """Write settings atomically so an interrupted save cannot corrupt config."""
    temp_file = CONFIG_FILE.with_suffix(".tmp")
    temp_file.write_text(
        json.dumps(config, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    temp_file.replace(CONFIG_FILE)


def find_ibcmd() -> str | None:
    roots = (
        Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "1cv8",
        Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "1cv8",
    )
    candidates = []
    for root in roots:
        if root.is_dir():
            for version_dir in root.iterdir():
                candidate = version_dir / "bin" / "ibcmd.exe"
                if candidate.is_file():
                    candidates.append(candidate)
    if not candidates:
        return None
    return str(sorted(candidates, key=lambda p: p.parent.parent.name, reverse=True)[0])


def append_log(message: str) -> None:
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with LOG_FILE.open("a", encoding="utf-8") as log:
        log.write(f"[{timestamp}] {message.rstrip()}\n")


class BackupStudio(ctk.CTk):
    def __init__(self) -> None:
        super().__init__()
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.title(f"{APP_NAME} · PostgreSQL")
        self.geometry("980x760")
        self.minsize(860, 680)
        self.configure(fg_color="#0b1120")

        self.servers = list(config.get("servers", []))
        self.worker: threading.Thread | None = None
        self.process: subprocess.Popen | None = None
        self.events: queue.Queue = queue.Queue()
        self.backup_running = False

        self.server_var = ctk.StringVar(value=config.get("last_server", ""))
        self.port_var = ctk.StringVar(value=config.get("last_port", "5432"))
        self.db_user_var = ctk.StringVar(value=config.get("last_db_user", ""))
        self.db_password_var = ctk.StringVar()
        self.db_name_var = ctk.StringVar()
        self.user_1c_var = ctk.StringVar(value=config.get("last_1c_user", ""))
        self.password_1c_var = ctk.StringVar()
        self.backup_dir_var = ctk.StringVar(value=config.get("last_backup_dir", ""))
        self.show_passwords = ctk.BooleanVar(value=False)

        self._build_ui()
        self.after(100, self._poll_events)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_ui(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, padx=30, pady=(26, 18), sticky="ew")
        header.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            header, text="1C BACKUP STUDIO",
            font=ctk.CTkFont(size=25, weight="bold"), text_color="#f1f5f9"
        ).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(
            header, text="Надёжное резервное копирование · PostgreSQL",
            font=ctk.CTkFont(size=13), text_color="#94a3b8"
        ).grid(row=1, column=0, sticky="w", pady=(4, 0))
        ctk.CTkLabel(
            header, text=f"v{APP_VERSION}", text_color="#64748b",
            font=ctk.CTkFont(size=12)
        ).grid(row=0, column=1, rowspan=2, padx=(12, 0))

        body = ctk.CTkScrollableFrame(
            self, fg_color="transparent", scrollbar_button_color="#334155"
        )
        body.grid(row=1, column=0, padx=24, pady=(0, 20), sticky="nsew")
        body.grid_columnconfigure(0, weight=1)

        self._section_title(body, "01", "Подключение к PostgreSQL", 0)
        db_card = self._card(body, 1)
        db_card.grid_columnconfigure((1, 3), weight=1)

        self._field_label(db_card, "Сервер", 0, 0)
        self.server_combo = ctk.CTkComboBox(
            db_card, variable=self.server_var, values=self.servers,
            height=38, border_color="#334155", fg_color="#111c30",
            button_color="#263750", dropdown_fg_color="#111c30"
        )
        self.server_combo.grid(row=1, column=0, columnspan=2, padx=(18, 8), pady=(0, 14), sticky="ew")
        ctk.CTkButton(
            db_card, text="+", width=38, height=38, command=self.add_server,
            fg_color="#263750", hover_color="#334b6b"
        ).grid(row=1, column=2, padx=4, pady=(0, 14))
        ctk.CTkButton(
            db_card, text="−", width=38, height=38, command=self.remove_server,
            fg_color="#263750", hover_color="#7f1d1d"
        ).grid(row=1, column=3, padx=(4, 18), pady=(0, 14), sticky="e")

        self._field_label(db_card, "Порт", 2, 0)
        self._field_label(db_card, "Пользователь БД", 2, 1)
        self._field_label(db_card, "Пароль БД", 2, 2)
        ctk.CTkEntry(db_card, textvariable=self.port_var, height=38).grid(
            row=3, column=0, padx=(18, 8), pady=(0, 14), sticky="ew"
        )
        ctk.CTkEntry(db_card, textvariable=self.db_user_var, height=38).grid(
            row=3, column=1, padx=8, pady=(0, 14), sticky="ew"
        )
        self.db_password_entry = ctk.CTkEntry(
            db_card, textvariable=self.db_password_var, show="•", height=38
        )
        self.db_password_entry.grid(
            row=3, column=2, columnspan=2, padx=(8, 18), pady=(0, 14), sticky="ew"
        )

        self._field_label(db_card, "База данных", 4, 0)
        self.db_combo = ctk.CTkComboBox(
            db_card, variable=self.db_name_var, values=[], height=38,
            border_color="#334155", fg_color="#111c30",
            dropdown_fg_color="#111c30"
        )
        self.db_combo.grid(
            row=5, column=0, columnspan=3, padx=(18, 8), pady=(0, 18), sticky="ew"
        )
        ctk.CTkButton(
            db_card, text="↻  Найти базы", height=38, width=150,
            command=self.load_databases, fg_color="#1d4ed8",
            hover_color="#1e40af"
        ).grid(row=5, column=3, padx=(8, 18), pady=(0, 18), sticky="ew")

        self._section_title(body, "02", "Учётные данные 1С", 2)
        one_c_card = self._card(body, 3)
        one_c_card.grid_columnconfigure((0, 1), weight=1)
        self._field_label(one_c_card, "Пользователь 1С", 0, 0)
        self._field_label(one_c_card, "Пароль 1С", 0, 1)
        ctk.CTkEntry(one_c_card, textvariable=self.user_1c_var, height=38).grid(
            row=1, column=0, padx=(18, 8), pady=(0, 16), sticky="ew"
        )
        self.one_c_password_entry = ctk.CTkEntry(
            one_c_card, textvariable=self.password_1c_var, show="•", height=38
        )
        self.one_c_password_entry.grid(
            row=1, column=1, padx=(8, 18), pady=(0, 16), sticky="ew"
        )
        ctk.CTkCheckBox(
            one_c_card, text="Показать пароли", variable=self.show_passwords,
            command=self.toggle_passwords, text_color="#94a3b8",
            checkbox_width=18, checkbox_height=18
        ).grid(row=2, column=0, columnspan=2, padx=18, pady=(0, 16), sticky="w")

        self._section_title(body, "03", "Резервная копия", 4)
        backup_card = self._card(body, 5)
        backup_card.grid_columnconfigure(0, weight=1)
        self._field_label(backup_card, "Папка для сохранения", 0, 0)
        path_row = ctk.CTkFrame(backup_card, fg_color="transparent")
        path_row.grid(row=1, column=0, padx=18, pady=(0, 12), sticky="ew")
        path_row.grid_columnconfigure(0, weight=1)
        ctk.CTkEntry(
            path_row, textvariable=self.backup_dir_var, height=40,
            placeholder_text="Выберите каталог для файлов .dt"
        ).grid(row=0, column=0, padx=(0, 10), sticky="ew")
        ctk.CTkButton(
            path_row, text="Обзор…", width=110, height=40,
            command=self.choose_directory, fg_color="#263750",
            hover_color="#334b6b"
        ).grid(row=0, column=1)

        self.file_preview = ctk.CTkLabel(
            backup_card, text="Имя файла будет сформировано автоматически",
            text_color="#64748b", anchor="w", font=ctk.CTkFont(size=12)
        )
        self.file_preview.grid(row=2, column=0, padx=18, pady=(0, 14), sticky="ew")

        actions = ctk.CTkFrame(backup_card, fg_color="transparent")
        actions.grid(row=3, column=0, padx=18, pady=(0, 18), sticky="ew")
        actions.grid_columnconfigure(0, weight=1)
        self.start_button = ctk.CTkButton(
            actions, text="▶   СОЗДАТЬ РЕЗЕРВНУЮ КОПИЮ",
            height=46, font=ctk.CTkFont(size=13, weight="bold"),
            command=self.start_backup, fg_color="#2563eb",
            hover_color="#1d4ed8"
        )
        self.start_button.grid(row=0, column=0, padx=(0, 10), sticky="ew")
        self.cancel_button = ctk.CTkButton(
            actions, text="ОТМЕНИТЬ", width=130, height=46,
            command=self.cancel_backup, state="disabled",
            fg_color="#7f1d1d", hover_color="#991b1b"
        )
        self.cancel_button.grid(row=0, column=1)

        self.progress = ctk.CTkProgressBar(
            backup_card, mode="indeterminate", height=7,
            progress_color="#3b82f6", fg_color="#1e293b"
        )
        self.progress.grid(row=4, column=0, padx=18, pady=(0, 10), sticky="ew")
        self.progress.set(0)

        status_row = ctk.CTkFrame(backup_card, fg_color="#111c30", corner_radius=10)
        status_row.grid(row=5, column=0, padx=18, pady=(0, 18), sticky="ew")
        status_row.grid_columnconfigure(1, weight=1)
        self.status_icon = ctk.CTkLabel(
            status_row, text="●", text_color="#64748b",
            font=ctk.CTkFont(size=18)
        )
        self.status_icon.grid(row=0, column=0, padx=(14, 8), pady=12)
        self.status_label = ctk.CTkLabel(
            status_row, text="Готово к работе", text_color="#cbd5e1",
            anchor="w", justify="left"
        )
        self.status_label.grid(row=0, column=1, padx=(0, 14), pady=12, sticky="ew")

        footer = ctk.CTkFrame(body, fg_color="transparent")
        footer.grid(row=6, column=0, sticky="ew", pady=(4, 8))
        ctk.CTkButton(
            footer, text="Открыть журнал событий", command=self.open_log,
            height=34, fg_color="transparent", border_width=1,
            border_color="#334155", hover_color="#17243a",
            text_color="#94a3b8"
        ).pack(side="left")
        ctk.CTkLabel(
            footer, text="Пароли не сохраняются в config.json и не записываются в журнал",
            text_color="#64748b", font=ctk.CTkFont(size=11)
        ).pack(side="right", padx=4)

    def _section_title(self, parent, number: str, title: str, row: int) -> None:
        line = ctk.CTkFrame(parent, fg_color="transparent")
        line.grid(row=row, column=0, sticky="ew", pady=(8, 8))
        ctk.CTkLabel(
            line, text=number, width=34, height=28, corner_radius=8,
            fg_color="#172b4d", text_color="#60a5fa",
            font=ctk.CTkFont(size=12, weight="bold")
        ).pack(side="left", padx=(2, 10))
        ctk.CTkLabel(
            line, text=title, text_color="#e2e8f0",
            font=ctk.CTkFont(size=16, weight="bold")
        ).pack(side="left")

    def _card(self, parent, row: int) -> ctk.CTkFrame:
        card = ctk.CTkFrame(
            parent, fg_color="#111c30", corner_radius=14,
            border_width=1, border_color="#1e2d45"
        )
        card.grid(row=row, column=0, sticky="ew", pady=(0, 10))
        return card

    @staticmethod
    def _field_label(parent, text: str, row: int, column: int) -> None:
        ctk.CTkLabel(
            parent, text=text, text_color="#94a3b8",
            font=ctk.CTkFont(size=12)
        ).grid(
            row=row, column=column, padx=(18 if column == 0 else 8, 8),
            pady=(14, 6), sticky="w"
        )

    def set_status(self, text: str, color: str = "#94a3b8", icon: str = "●") -> None:
        self.status_icon.configure(text=icon, text_color=color)
        self.status_label.configure(text=text, text_color=color)

    def toggle_passwords(self) -> None:
        show = "" if self.show_passwords.get() else "•"
        self.db_password_entry.configure(show=show)
        self.one_c_password_entry.configure(show=show)

    def add_server(self) -> None:
        server = self.server_var.get().strip()
        if not server:
            messagebox.showwarning("Сервер", "Введите имя или IP-адрес сервера.")
            return
        if server not in self.servers:
            self.servers.append(server)
            self.server_combo.configure(values=self.servers)
            config["servers"] = self.servers
            save_config()

    def remove_server(self) -> None:
        server = self.server_var.get().strip()
        if server not in self.servers:
            return
        if messagebox.askyesno("Удалить сервер", f"Удалить сервер «{server}» из списка?"):
            self.servers.remove(server)
            self.server_combo.configure(values=self.servers)
            self.server_var.set(self.servers[0] if self.servers else "")
            config["servers"] = self.servers
            save_config()

    def _connection_params(self) -> dict:
        host = self.server_var.get().strip()
        port = self.port_var.get().strip()
        user = self.db_user_var.get().strip()
        password = self.db_password_var.get()
        if not host or not port or not user:
            raise ValueError("Укажите сервер, порт и пользователя PostgreSQL.")
        try:
            port_number = int(port)
            if not 1 <= port_number <= 65535:
                raise ValueError
        except ValueError:
            raise ValueError("Порт должен быть числом от 1 до 65535.")
        return {
            "host": host, "port": port_number, "user": user,
            "password": password, "dbname": "postgres", "connect_timeout": 7,
        }

    def load_databases(self) -> None:
        try:
            params = self._connection_params()
        except ValueError as exc:
            messagebox.showwarning("Проверьте подключение", str(exc))
            return

        self.set_status("Подключение к PostgreSQL…", "#60a5fa", "◌")
        threading.Thread(
            target=self._database_worker, args=(params,), daemon=True
        ).start()

    def _database_worker(self, params: dict) -> None:
        try:
            with psycopg2.connect(**params) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT datname FROM pg_database "
                        "WHERE datistemplate = false ORDER BY datname"
                    )
                    databases = [row[0] for row in cur.fetchall()]
            self.events.put(("databases", databases))
        except Exception as exc:
            self.events.put(("error", "Ошибка PostgreSQL", str(exc)))

    def choose_directory(self) -> None:
        path = filedialog.askdirectory()
        if path:
            self.backup_dir_var.set(path)
            self._update_preview()

    def _update_preview(self) -> None:
        database = self.db_name_var.get().strip() or "database"
        filename = f"{database}_{datetime.now():%Y%m%d_%H%M}.dt"
        self.file_preview.configure(text=f"Будет создан файл: {filename}")

    def _save_non_secret_settings(self) -> None:
        config.update({
            "servers": self.servers,
            "last_server": self.server_var.get().strip(),
            "last_port": self.port_var.get().strip(),
            "last_db_user": self.db_user_var.get().strip(),
            "last_1c_user": self.user_1c_var.get().strip(),
            "last_backup_dir": self.backup_dir_var.get().strip(),
        })
        save_config()

    def _validate_backup(self) -> tuple[str, str, str]:
        ibcmd = find_ibcmd()
        if not ibcmd:
            raise RuntimeError(
                "Не найден ibcmd.exe. Убедитесь, что установлен клиент 1С:Предприятия."
            )
        database = self.db_name_var.get().strip()
        backup_dir = self.backup_dir_var.get().strip()
        if not database:
            raise ValueError("Выберите базу данных.")
        if not backup_dir:
            raise ValueError("Выберите каталог для резервной копии.")
        folder = Path(backup_dir)
        if not folder.is_dir():
            raise ValueError("Выбранный каталог не существует.")
        if not self.user_1c_var.get().strip():
            raise ValueError("Укажите пользователя 1С.")
        return ibcmd, database, backup_dir

    def start_backup(self) -> None:
        if self.backup_running:
            return
        try:
            ibcmd, database, backup_dir = self._validate_backup()
            params = self._connection_params()
        except (ValueError, RuntimeError) as exc:
            messagebox.showwarning("Невозможно начать", str(exc))
            return

        self._save_non_secret_settings()
        self.backup_running = True
        self.start_button.configure(state="disabled")
        self.cancel_button.configure(state="normal")
        self.progress.start()
        self.set_status("Создаётся резервная копия… Не закрывайте приложение.", "#60a5fa", "◌")

        args = [
            ibcmd, "infobase", "dump",
            f'--db-server={params["host"]}',
            '--dbms=PostgreSQL',
            f'--db-name={database}',
            f'--db-user={params["user"]}',
            f'--db-pwd={params["password"]}',
            f'--user={self.user_1c_var.get().strip()}',
            f'--password={self.password_1c_var.get()}',
        ]
        filename = f"{database}_{datetime.now():%Y%m%d_%H%M%S}.dt"
        output_file = str(Path(backup_dir) / filename)
        args.append(output_file)

        self.worker = threading.Thread(
            target=self._backup_worker, args=(args, output_file), daemon=True
        )
        self.worker.start()

    def _backup_worker(self, args: list[str], output_file: str) -> None:
        process = None
        try:
            creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            process = subprocess.Popen(
                args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                creationflags=creation_flags
            )
            self.process = process
            stdout, stderr = process.communicate()
            encoding = "cp866" if os.name == "nt" else "utf-8"
            out_text = stdout.decode(encoding, errors="replace")
            err_text = stderr.decode(encoding, errors="replace")

            # Deliberately do not log the command line: it contains credentials.
            append_log(f"Backup target: {output_file}")
            append_log(f"Exit code: {process.returncode}")
            if out_text.strip():
                append_log("STDOUT:\n" + out_text)
            if err_text.strip():
                append_log("STDERR:\n" + err_text)

            if process.returncode == 0 and Path(output_file).is_file():
                self.events.put(("success", output_file))
            elif process.returncode == 0:
                self.events.put((
                    "failure", "ibcmd завершился без ошибки, но файл .dt не найден.\n"
                    + out_text + "\n" + err_text
                ))
            else:
                self.events.put((
                    "failure", f"Код завершения: {process.returncode}\n\n"
                    + out_text + "\n" + err_text
                ))
        except Exception as exc:
            self.events.put(("failure", str(exc)))
        finally:
            self.process = None

    def cancel_backup(self) -> None:
        process = self.process
        if process and process.poll() is None:
            try:
                process.terminate()
                append_log("Backup cancellation requested by user.")
                self.set_status("Отмена резервного копирования…", "#fbbf24", "!")
                self.cancel_button.configure(state="disabled")
            except OSError as exc:
                messagebox.showerror("Ошибка отмены", str(exc))
        elif self.backup_running:
            self.set_status("Ожидание остановки процесса…", "#fbbf24", "!")

    def _poll_events(self) -> None:
        try:
            while True:
                event = self.events.get_nowait()
                kind = event[0]
                if kind == "databases":
                    databases = event[1]
                    self.db_combo.configure(values=databases)
                    if databases:
                        self.db_name_var.set(
                            self.db_name_var.get() if self.db_name_var.get() in databases
                            else databases[0]
                        )
                    self.set_status(
                        f"Подключение успешно · найдено баз: {len(databases)}",
                        "#34d399", "✓"
                    )
                    self._update_preview()
                elif kind == "error":
                    self.set_status("Не удалось получить список баз.", "#f87171", "!")
                    messagebox.showerror(event[1], event[2])
                elif kind == "success":
                    self._finish_backup()
                    self.set_status(f"Резервная копия создана:\n{event[1]}", "#34d399", "✓")
                    messagebox.showinfo("Готово", f"Резервная копия создана:\n{event[1]}")
                elif kind == "failure":
                    self._finish_backup()
                    self.set_status("Ошибка резервного копирования. Подробности в журнале.", "#f87171", "!")
                    self._show_details("Ошибка ibcmd", event[1])
                elif kind == "cancelled":
                    self._finish_backup()
                    self.set_status("Резервное копирование отменено.", "#fbbf24", "!")
        except queue.Empty:
            pass
        self.after(100, self._poll_events)

    def _finish_backup(self) -> None:
        self.backup_running = False
        self.progress.stop()
        self.progress.set(0)
        self.start_button.configure(state="normal")
        self.cancel_button.configure(state="disabled")
        self.worker = None

    def _show_details(self, title: str, details: str) -> None:
        window = ctk.CTkToplevel(self)
        window.title(title)
        window.geometry("760x440")
        window.transient(self)
        window.grid_columnconfigure(0, weight=1)
        window.grid_rowconfigure(0, weight=1)
        text = ctk.CTkTextbox(window, wrap="word", font=ctk.CTkFont(family="Consolas", size=12))
        text.grid(row=0, column=0, padx=14, pady=14, sticky="nsew")
        text.insert("1.0", details)
        text.configure(state="disabled")
        ctk.CTkButton(window, text="Закрыть", command=window.destroy).grid(
            row=1, column=0, padx=14, pady=(0, 14), sticky="e"
        )

    def open_log(self) -> None:
        if not LOG_FILE.exists():
            messagebox.showinfo("Журнал", "Журнал пока пуст.")
            return
        self._show_details("Журнал событий", LOG_FILE.read_text(encoding="utf-8", errors="replace"))

    def _on_close(self) -> None:
        if self.backup_running:
            if not messagebox.askyesno(
                "Выполняется резервное копирование",
                "Резервное копирование ещё выполняется. Остановить процесс и закрыть приложение?"
            ):
                return
            self.cancel_backup()
            self.after(500, self.destroy)
            return
        self.destroy()


if __name__ == "__main__":
    app = BackupStudio()
    app.mainloop()
