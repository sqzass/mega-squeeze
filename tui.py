import csv
import os
import subprocess
import sys
import threading
from datetime import date

import megacmd

try:
    import pyperclip
    CLIPBOARD_AVAILABLE = True
except ImportError:
    CLIPBOARD_AVAILABLE = False

import mega_manager as mm
import settings as app_settings
from browse_files import (
    TEXT_EXTENSIONS,
    MAX_CAT_BYTES,
    format_size as file_format_size,
    list_entries,
)
from storage_analyzer import parse_df, format_size as storage_format_size

try:
    from textual.app import App, ComposeResult
    from textual.binding import Binding
    from textual.containers import Horizontal, Vertical, ScrollableContainer
    from textual.screen import ModalScreen, Screen
    from textual.widgets import (
        Button,
        Checkbox,
        DataTable,
        Footer,
        Header,
        Input,
        Label,
        ListItem,
        ListView,
        Log,
        ProgressBar,
        Select,
        Static,
        TextArea,
    )
except ImportError:
    print("Textual is not installed, so the TUI cannot start.")
    print("Install it with one of these, then run this again:")
    print("  pip install --user textual")
    print("  pip install --user -r requirements.txt")
    print("  python3 -m venv .venv && .venv/bin/pip install -r requirements.txt")
    print("Or use the classic menu instead: python3 mega_manager.py --classic")
    sys.exit(1)

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ACCOUNTS_CSV = "accounts.csv"


def ensure_accounts_csv():
    if not os.path.exists(ACCOUNTS_CSV):
        with open(ACCOUNTS_CSV, "w", newline="") as f:
            csv.writer(f).writerow(mm.ACCOUNTS_HEADER)


def save_accounts(accounts):
    with open(ACCOUNTS_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=mm.ACCOUNTS_HEADER)
        writer.writeheader()
        for account in accounts:
            writer.writerow({col: account.get(col, "") for col in mm.ACCOUNTS_HEADER})


def account_options(accounts):
    return [(f"{a.get('Email', '')} ({a.get('Purpose', '-').strip() or '-'})",
             a.get("Email", "")) for a in accounts]


MENU_ITEMS = [
    ("1", "Generate New Accounts", "Create new MEGA accounts"),
    ("2", "Sign In to All Accounts", "Keep accounts alive"),
    ("3", "Manage Tags / Purposes", "Organize accounts"),
    ("4", "Select Account", "Copy credentials to clipboard"),
    ("5", "Setup Auto-Login Scheduler", "Weekly signin, Sundays 03:00"),
    ("6", "Upload Folder", "Upload a local folder to an account"),
    ("7", "MEGA Links Manager", "Store MEGA links securely / plaintext"),
    ("8", "Prune Invalid Accounts", "Remove banned accounts"),
    ("9", "Browse Files", "List / view / download files in an account"),
    ("10", "Storage Analyzer", "Used / total / free per account"),
    ("11", "Import / Export Accounts", "Merge or back up accounts.csv"),
    ("12", "Settings", "Confirmations, generation presets, files"),
    ("0", "Quit", "Close manager"),
]


class ConfirmModal(ModalScreen):

    def __init__(self, question, title="Are you sure?"):
        super().__init__()
        self.question = question
        self.title = title

    def compose(self) -> ComposeResult:
        with Vertical(id="confirm-dialog"):
            yield Label(self.title, id="confirm-title")
            yield Static(self.question, id="confirm-question")
            with Horizontal(id="confirm-buttons"):
                yield Button("Yes", id="confirm-yes", variant="primary")
                yield Button("No", id="confirm-no", variant="default")

    def on_button_pressed(self, event):
        self.dismiss(event.button.id == "confirm-yes")
        event.stop()


class TypeConfirmModal(ModalScreen):

    def __init__(self, question, word="CONFIRM"):
        super().__init__()
        self.question = question
        self.word = word
        self._done = False

    def compose(self) -> ComposeResult:
        with Vertical(id="confirm-dialog"):
            yield Label("Type to confirm", id="confirm-title")
            yield Static(self.question, id="confirm-question")
            yield Label(f"Type {self.word} to go ahead.")
            yield Input(placeholder=self.word, id="type-confirm-input")
            with Horizontal(id="confirm-buttons"):
                yield Button("Confirm", id="type-confirm-ok", variant="error")
                yield Button("Cancel", id="type-confirm-cancel", variant="default")

    def _submit(self):
        if self._done:
            return
        typed = self.query_one("#type-confirm-input", Input).value.strip()
        if typed == self.word:
            self._done = True
            self.dismiss(True)
        else:
            self.app.notify(f"Type {self.word} exactly to confirm", severity="warning")

    def on_input_submitted(self, event):
        if event.input.id == "type-confirm-input":
            self._submit()
            event.stop()

    def on_button_pressed(self, event):
        if self._done:
            return
        if event.button.id == "type-confirm-ok":
            self._submit()
        else:
            self._done = True
            self.dismiss(False)
        event.stop()


def confirm_action(app, question, callback, kind="delete"):
    mode = app_settings.confirm_mode(app_settings.load_settings(), kind)
    if mode == "off":
        callback(True)
        return
    if mode == "1-step":
        app.push_screen(ConfirmModal(question), callback)
        return

    def _after_first(confirmed):
        if not confirmed:
            callback(False)
            return
        app.push_screen(TypeConfirmModal(question), callback)

    app.push_screen(ConfirmModal(question), _after_first)


class BackScreen(Screen):

    BINDINGS = [
        Binding("escape", "back", "Back"),
    ]

    def action_back(self):
        if self.app.screen is self:
            self.app.pop_screen()

    def back_button(self):
        return Button("Back", id="back-button", variant="default")

    def on_button_pressed(self, event):
        if event.button.id == "back-button":
            if self.app.screen is self:
                self.app.pop_screen()
        event.stop()


class RunScreen(BackScreen):

    def __init__(self, script, args=None, title="Running"):
        super().__init__()
        self.script = script
        self.args = args or []
        self.title_text = title
        self.proc = None
        self._stdin_lock = threading.Lock()
        self._finished = False

    def compose(self) -> ComposeResult:
        yield Header()
        yield Label(self.title_text, id="run-title")
        yield Log(id="run-log", highlight=True)
        with Horizontal(id="run-input-row"):
            yield Input(placeholder="Type an answer to a prompt, then Enter to send it",
                        id="run-input")
            yield Button("Send", id="run-send", variant="primary")
            yield Button("Stop", id="run-stop", variant="warning")
            yield self.back_button()
        yield Footer()

    def on_mount(self):
        self.run_worker(self._run, thread=True)

    def _run(self):
        cmd = [sys.executable, os.path.join(SCRIPT_DIR, self.script), *self.args]
        cwd = os.getcwd()
        if not os.path.exists(os.path.join(cwd, "accounts.csv")):
            cwd = SCRIPT_DIR
        try:
            self.proc = subprocess.Popen(
                cmd, cwd=cwd, stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, bufsize=1,
            )
        except Exception as exc:
            self.app.call_from_thread(self._log, f"Failed to start {self.script}: {exc}")
            self.app.call_from_thread(self._done, 1)
            return
        for line in self.proc.stdout:
            self.app.call_from_thread(self._log, line.rstrip("\n"))
        self.proc.wait()
        self.app.call_from_thread(self._done, self.proc.returncode)

    def _log(self, line):
        try:
            self.query_one("#run-log", Log).write_line(line)
        except Exception:
            pass

    def _done(self, returncode):
        self._finished = True
        try:
            log = self.query_one("#run-log", Log)
            log.write_line(f"[exit code {returncode}]")
            if returncode == 0:
                self.app.notify("Finished successfully", severity="information")
            else:
                self.app.notify(f"Finished with exit code {returncode}", severity="warning")
        except Exception:
            pass

    def _send_input(self):
        text = self.query_one("#run-input", Input).value
        self.query_one("#run-input", Input).value = ""
        if self.proc is None or self.proc.poll() is not None:
            self._log("(no running process to send that to)")
            return
        with self._stdin_lock:
            try:
                self.proc.stdin.write(text + "\n")
                self.proc.stdin.flush()
            except Exception as exc:
                self._log(f"Could not send input: {exc}")

    def on_input_submitted(self, event):
        if event.input.id == "run-input":
            self._send_input()

    def on_button_pressed(self, event):
        if event.button.id == "run-send":
            self._send_input()
        elif event.button.id == "run-stop":
            if self.proc is not None and self.proc.poll() is None:
                self.proc.terminate()
                self._log("(stopped)")
        else:
            super().on_button_pressed(event)
        event.stop()

    def on_unmount(self):
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()


class GenerateScreen(BackScreen):

    def on_mount(self):
        settings = app_settings.load_settings()
        self.query_one("#gen-number", Input).value = str(settings.get("gen_number", 3))
        self.query_one("#gen-threads-check", Checkbox).value = bool(
            settings.get("gen_threads_enabled", False))
        self.query_one("#gen-threads", Input).value = str(settings.get("gen_threads", 2))
        self.query_one("#gen-preset-check", Checkbox).value = bool(
            settings.get("gen_preset_enabled", False))
        self.query_one("#gen-preset", Input).value = settings.get(
            "gen_preset_file", "preset_emails.txt")

    def compose(self) -> ComposeResult:
        yield Header()
        yield Label("Generate New Accounts", id="screen-title")
        with Vertical(id="form"):
            yield Label("How many accounts?")
            yield Input("3", id="gen-number", type="integer")
            yield Checkbox("Use multi-threading (faster, may hit rate limits)",
                           id="gen-threads-check")
            yield Label("Threads (max 8)")
            yield Input("2", id="gen-threads", type="integer")
            yield Label("Same password for all accounts (leave blank for random)")
            yield Input("", id="gen-password", password=True)
            yield Checkbox("Use preset emails from a file (manual verification)",
                           id="gen-preset-check")
            yield Label("Preset emails file")
            yield Input("preset_emails.txt", id="gen-preset")
            yield Static(
                "Preset mode: each address in the file is used instead of a\n"
                "random disposable one. The verification mail goes to that\n"
                "address (atomicmail.io / qrypty.com / Proton Mail), so you\n"
                "open that inbox yourself and paste the link into the Run\n"
                "screen's input box when prompted. Blank skips verification.",
                id="gen-note")
            with Horizontal():
                yield Button("Generate", id="gen-run", variant="primary")
                yield self.back_button()
        yield Footer()

    def on_button_pressed(self, event):
        if event.button.id == "gen-run":
            self._run()
        else:
            super().on_button_pressed(event)
        event.stop()

    def _run(self):
        try:
            number = int(self.query_one("#gen-number", Input).value or "3")
        except ValueError:
            self.app.notify("Number of accounts must be a number", severity="error")
            return
        args = ["-n", str(number)]
        if self.query_one("#gen-threads-check", Checkbox).value:
            try:
                threads = int(self.query_one("#gen-threads", Input).value or "2")
            except ValueError:
                self.app.notify("Threads must be a number", severity="error")
                return
            args += ["-t", str(max(1, min(8, threads)))]
        password = self.query_one("#gen-password", Input).value.strip()
        if password:
            args += ["-p", password]
        if self.query_one("#gen-preset-check", Checkbox).value:
            preset = self.query_one("#gen-preset", Input).value.strip() or "preset_emails.txt"
            args += ["--preset", preset]
        self.app.push_screen(RunScreen("generate_accounts.py", args,
                                       "Generating accounts"))


class TagsScreen(BackScreen):

    def compose(self) -> ComposeResult:
        yield Header()
        yield Label("Manage Tags / Purposes", id="screen-title")
        yield DataTable(id="tags-table")
        with Horizontal(id="tags-filter-row"):
            yield Label("Filter:")
            yield Select([], id="tags-filter", prompt="All purposes")
        with Horizontal(id="tags-form-row"):
            yield Input(placeholder="Purpose / tag for the selected account",
                        id="tags-purpose")
            yield Button("Tag selected", id="tags-tag", variant="primary")
            yield Button("Clear selected", id="tags-clear", variant="warning")
            yield Button("Clear all tags", id="tags-clear-all", variant="error")
            yield self.back_button()
        yield Footer()

    def on_mount(self):
        table = self.query_one("#tags-table", DataTable)
        table.add_column("Email", width=40)
        table.add_column("Purpose")
        self._refresh()

    def _refresh(self):
        self.accounts = mm.load_accounts()
        self.visible_accounts = list(self.accounts)
        table = self.query_one("#tags-table", DataTable)
        table.clear()
        purposes = sorted({(a.get("Purpose", "-").strip() or "-")
                           for a in self.accounts if (a.get("Purpose", "-").strip() or "-") != "-"})
        for account in self.visible_accounts:
            table.add_row(account.get("Email", ""),
                          account.get("Purpose", "-").strip() or "-")
        select = self.query_one("#tags-filter", Select)
        select.set_options([("All purposes", "")] + [(p, p) for p in purposes])

    def _selected_index(self):
        table = self.query_one("#tags-table", DataTable)
        if table.cursor_row is None or table.cursor_row < 0:
            return None
        return self.accounts.index(self.visible_accounts[table.cursor_row])

    def _save(self):
        save_accounts(self.accounts)
        self._refresh()

    def on_button_pressed(self, event):
        button = event.button.id
        if button == "tags-tag":
            idx = self._selected_index()
            purpose = self.query_one("#tags-purpose", Input).value.strip()
            if idx is None:
                self.app.notify("Select an account row first", severity="warning")
            elif not purpose:
                self.app.notify("Enter a purpose first", severity="warning")
            else:
                self.accounts[idx]["Purpose"] = purpose
                self._save()
                self.app.notify(f"Tagged {self.accounts[idx].get('Email', '')} as '{purpose}'")
        elif button == "tags-clear":
            idx = self._selected_index()
            if idx is None:
                self.app.notify("Select an account row first", severity="warning")
            else:
                self.accounts[idx]["Purpose"] = "-"
                self._save()
        elif button == "tags-clear-all":
            confirm_action(self.app, "Clear the purpose tag from every account?",
                           self._clear_all_result, kind="destructive")
        else:
            super().on_button_pressed(event)
        event.stop()

    def _clear_all_result(self, confirmed):
        if confirmed:
            for account in self.accounts:
                account["Purpose"] = "-"
            self._save()
            self.app.notify("Cleared all tags")

    def on_select_changed(self, event):
        if event.select.id != "tags-filter":
            return
        wanted = event.value or ""
        self.visible_accounts = [a for a in self.accounts
                        if not wanted or (a.get("Purpose", "-").strip() or "-") == wanted]
        table = self.query_one("#tags-table", DataTable)
        table.clear()
        for account in self.visible_accounts:
            table.add_row(account.get("Email", ""),
                          account.get("Purpose", "-").strip() or "-")


class CopyScreen(BackScreen):

    def compose(self) -> ComposeResult:
        yield Header()
        yield Label("Select Account", id="screen-title")
        yield DataTable(id="copy-table")
        with Horizontal(id="copy-buttons-row"):
            yield Button("Copy email", id="copy-email", variant="primary")
            yield Button("Copy password", id="copy-password", variant="primary")
            yield Button("Copy both (email:password)", id="copy-both", variant="primary")
            yield self.back_button()
        yield Label("", id="copy-status")
        yield Footer()

    def on_mount(self):
        table = self.query_one("#copy-table", DataTable)
        table.add_column("Email", width=40)
        table.add_column("Purpose")
        self.accounts = mm.load_accounts()
        for account in self.accounts:
            table.add_row(account.get("Email", ""),
                          account.get("Purpose", "-").strip() or "-")

    def _selected(self):
        table = self.query_one("#copy-table", DataTable)
        if table.cursor_row is None or table.cursor_row < 0:
            return None
        return self.accounts[table.cursor_row]

    def _copy(self, text, label):
        if not CLIPBOARD_AVAILABLE:
            self.app.notify("pyperclip is not installed, cannot copy", severity="error")
            return
        try:
            pyperclip.copy(text)
        except Exception as exc:
            self.app.notify(f"Copy failed: {exc}", severity="error")
            return
        self.query_one("#copy-status", Label).update(f"{label} copied to clipboard.")
        self.app.notify(f"{label} copied")

    def on_button_pressed(self, event):
        account = self._selected()
        if event.button.id.startswith("copy-") and account is None:
            self.app.notify("Select an account row first", severity="warning")
            event.stop()
            return
        if event.button.id == "copy-email":
            self._copy(account.get("Email", "").strip(), "Email")
        elif event.button.id == "copy-password":
            self._copy(account.get("MEGA Password", "").strip(), "Password")
        elif event.button.id == "copy-both":
            self._copy(f"{account.get('Email', '').strip()}:{account.get('MEGA Password', '').strip()}",
                       "Email and password")
        else:
            super().on_button_pressed(event)
        event.stop()


class SchedulerScreen(BackScreen):

    def compose(self) -> ComposeResult:
        yield Header()
        yield Label("Auto-Login Scheduler", id="screen-title")
        yield Static(
            "Runs signin_accounts.py every Sunday at 03:00 so accounts\n"
            "stay alive and are not deleted for inactivity.\n\n"
            "Windows: a Task Scheduler task (MEGA_WeeklyKeepAlive).\n"
            "Linux / macOS: a cron job with the same schedule.",
            id="scheduler-note")
        with Horizontal():
            yield Button("Install scheduler", id="sched-install", variant="primary")
            yield Button("Remove scheduler", id="sched-remove", variant="warning")
            yield self.back_button()
        yield Footer()

    def on_button_pressed(self, event):
        if event.button.id == "sched-install":
            self.app.push_screen(RunScreen("setup_scheduler.py", [],
                                           "Installing scheduler"))
        elif event.button.id == "sched-remove":
            self.app.push_screen(RunScreen("setup_scheduler.py", ["--remove"],
                                           "Removing scheduler"))
        else:
            super().on_button_pressed(event)
        event.stop()


class LinksScreen(BackScreen):

    def compose(self) -> ComposeResult:
        yield Header()
        yield Label("MEGA Links Manager", id="screen-title")
        with Horizontal(id="links-unlock-row"):
            yield Select([("Encrypted", "enc"), ("Plaintext", "plain")],
                         value="enc", id="links-mode")
            yield Input(placeholder="Master password (encrypted mode)",
                        password=True, id="links-password")
            yield Button("Unlock / Load", id="links-load", variant="primary")
            yield self.back_button()
        yield DataTable(id="links-table")
        with Horizontal(id="links-form-row"):
            yield Input(placeholder="Link name (e.g. My Photos)", id="links-name")
            yield Input(placeholder="MEGA folder link", id="links-url")
            yield Button("Add link", id="links-add", variant="primary")
            yield Button("Remove selected", id="links-remove", variant="warning")
            yield Button("Copy selected link", id="links-copy", variant="default")
        yield Label("", id="links-status")
        yield Footer()

    def on_mount(self):
        table = self.query_one("#links-table", DataTable)
        table.add_column("Name", width=30)
        table.add_column("MEGA Link")
        self.links = {}
        self.encrypted = True
        self.password = None

    def _refresh_table(self):
        table = self.query_one("#links-table", DataTable)
        table.clear()
        for name, link in self.links.items():
            table.add_row(name, link)

    def _save(self):
        if not mm.save_all_links(self.links, self.encrypted, self.password):
            self.app.notify("Could not save links (cryptography missing?)", severity="error")
            return False
        return True

    def on_button_pressed(self, event):
        button = event.button.id
        if button == "links-load":
            self.encrypted = self.query_one("#links-mode", Select).value == "enc"
            self.password = self.query_one("#links-password", Input).value or None
            if self.encrypted and not mm.ENCRYPTION_AVAILABLE:
                self.app.notify("cryptography is not installed (pip install cryptography)",
                                severity="error")
                event.stop()
                return
            links = mm.load_all_links(self.encrypted, self.password)
            if links is None:
                self.app.notify("Incorrect password or corrupted file", severity="error")
                self.links = {}
            else:
                self.links = links
                self.app.notify(f"Loaded {len(links)} link(s)")
            self._refresh_table()
        elif button == "links-add":
            name = self.query_one("#links-name", Input).value.strip()
            url = self.query_one("#links-url", Input).value.strip()
            if not name or not url:
                self.app.notify("Enter both a name and a link", severity="warning")
            elif self.password is None and self.encrypted and os.path.exists(mm.ENCRYPTED_FILE):
                self.app.notify("Unlock the encrypted store first", severity="warning")
            else:
                self.links[name] = url
                if self._save():
                    self._refresh_table()
                    self.query_one("#links-name", Input).value = ""
                    self.query_one("#links-url", Input).value = ""
        elif button in ("links-remove", "links-copy"):
            table = self.query_one("#links-table", DataTable)
            if table.cursor_row is None or table.cursor_row < 0:
                self.app.notify("Select a link row first", severity="warning")
                event.stop()
                return
            name = list(self.links.keys())[table.cursor_row]
            if button == "links-remove":
                del self.links[name]
                if self._save():
                    self._refresh_table()
            else:
                if CLIPBOARD_AVAILABLE:
                    try:
                        pyperclip.copy(self.links[name])
                        self.query_one("#links-status", Label).update(f"Copied '{name}'.")
                    except Exception as exc:
                        self.app.notify(f"Copy failed: {exc}", severity="error")
                else:
                    self.app.notify("pyperclip is not installed", severity="error")
        else:
            super().on_button_pressed(event)
        event.stop()


class ImportExportScreen(BackScreen):

    def compose(self) -> ComposeResult:
        yield Header()
        yield Label("Import / Export Accounts", id="screen-title")
        yield Label("Export")
        with Horizontal():
            yield Input(f"accounts-export-{date.today().isoformat()}.csv",
                        id="io-export-path")
            yield Checkbox("Encrypt with a password", id="io-encrypt")
            yield Input(placeholder="Export password", password=True, id="io-export-password")
            yield Button("Export", id="io-export", variant="primary")
        yield Label("Import")
        with Horizontal():
            yield Input(placeholder="Path to an accounts.csv or encrypted export",
                        id="io-import-path")
            yield Input(placeholder="Password (encrypted exports only)",
                        password=True, id="io-import-password")
            yield Button("Import", id="io-import", variant="primary")
            yield self.back_button()
        yield Label("", id="io-status")
        yield Footer()

    def _status(self, text):
        self.query_one("#io-status", Label).update(text)

    def on_button_pressed(self, event):
        if event.button.id == "io-export":
            path = self.query_one("#io-export-path", Input).value.strip()
            password = None
            if self.query_one("#io-encrypt", Checkbox).value:
                password = self.query_one("#io-export-password", Input).value
                if not password:
                    self.app.notify("Enter an export password", severity="warning")
                    event.stop()
                    return
                if not path.endswith((".encrypted", ".enc")):
                    path += ".encrypted"
            try:
                mm.export_accounts_to(path, password=password)
            except Exception as exc:
                self._status(f"Export failed: {exc}")
                self.app.notify(f"Export failed: {exc}", severity="error")
            else:
                kind = "encrypted" if password else "plain text"
                self._status(f"Exported to '{path}' ({kind}).")
                self.app.notify("Export done")
        elif event.button.id == "io-import":
            path = self.query_one("#io-import-path", Input).value.strip()
            password = self.query_one("#io-import-password", Input).value or None
            if not path:
                self.app.notify("Enter a file to import", severity="warning")
                event.stop()
                return
            try:
                result = mm.import_accounts_from(path, password=password)
            except Exception as exc:
                self._status(f"Import failed: {exc}")
                self.app.notify(f"Import failed: {exc}", severity="error")
            else:
                self._status(
                    f"Imported {result['added']} new, skipped {result['skipped']} "
                    f"duplicate(s), ignored {result['invalid']} invalid row(s).")
                self.app.notify("Import done")
        else:
            super().on_button_pressed(event)
        event.stop()


class ViewScreen(BackScreen):

    def __init__(self, title, text):
        super().__init__()
        self.file_title = title
        self.file_text = text

    def compose(self) -> ComposeResult:
        yield Header()
        yield Label(self.file_title, id="screen-title")
        yield TextArea(self.file_text, read_only=True, id="view-text")
        with Horizontal():
            yield self.back_button()
        yield Footer()


class BrowseScreen(BackScreen):

    def compose(self) -> ComposeResult:
        yield Header()
        yield Label("Browse Files", id="screen-title")
        with Horizontal(id="browse-account-row"):
            yield Select([], id="browse-account", prompt="Select an account")
            yield Button("Log in", id="browse-login", variant="primary")
            yield self.back_button()
        yield Label("/", id="browse-path")
        yield DataTable(id="browse-table")
        with Horizontal(id="browse-actions-row"):
            yield Button("Open / View selected", id="browse-open", variant="primary")
            yield Button("Up", id="browse-up", variant="default")
            yield Button("Refresh", id="browse-refresh", variant="default")
            yield Input(placeholder="Download to (local path)", id="browse-dest")
            yield Button("Download selected", id="browse-download", variant="primary")
            yield Button("Delete selected", id="browse-delete", variant="error")
        yield Label("", id="browse-status")
        yield Footer()

    def on_mount(self):
        table = self.query_one("#browse-table", DataTable)
        table.add_column("Type", width=6)
        table.add_column("Name")
        table.add_column("Size", width=12)
        table.add_column("Date", width=20)
        self.accounts = mm.load_accounts()
        self.query_one("#browse-account", Select).set_options(
            account_options(self.accounts))
        self.email = None
        self.password = None
        self.remote_path = "/"
        self.entries = []

    def _status(self, text):
        try:
            self.query_one("#browse-status", Label).update(text)
        except Exception:
            pass

    def _refresh_table(self):
        table = self.query_one("#browse-table", DataTable)
        table.clear()
        for entry in self.entries:
            table.add_row(
                "folder" if entry["is_dir"] else "file",
                entry["name"],
                "-" if entry["is_dir"] else file_format_size(entry["size"]),
                entry["date"],
            )
        self.query_one("#browse-path", Label).update(self.remote_path)

    def _list(self):
        entries, error = list_entries(self.remote_path)
        if entries is None:
            self.app.call_from_thread(self._status, f"Could not list {self.remote_path}: {error}")
            return
        self.entries = entries
        self.app.call_from_thread(self._refresh_table)

    def _login_and_list(self):
        result = megacmd.switch_account(self.email, self.password)
        if result.returncode != 0:
            self.app.call_from_thread(
                self._status, f"Login failed: {megacmd.error_of(result)}")
            return
        self.app.call_from_thread(self._status, f"Logged in as {self.email}")
        self._list()

    def on_button_pressed(self, event):
        button = event.button.id
        if button == "browse-login":
            select = self.query_one("#browse-account", Select)
            if not select.value:
                self.app.notify("Select an account first", severity="warning")
                event.stop()
                return
            account = next(a for a in self.accounts
                           if a.get("Email", "") == select.value)
            self.email = account.get("Email", "").strip()
            self.password = account.get("MEGA Password", "").strip()
            self.remote_path = "/"
            self.run_worker(self._login_and_list, thread=True)
        elif button == "browse-refresh":
            if self.email:
                self.run_worker(self._list, thread=True)
        elif button == "browse-up":
            if self.email:
                self.remote_path = self._parent_remote(self.remote_path)
                self.run_worker(self._list, thread=True)
        elif button == "browse-open":
            self._open_selected()
        elif button == "browse-download":
            self._download_selected()
        elif button == "browse-delete":
            self._delete_selected()
        else:
            super().on_button_pressed(event)
        event.stop()

    def _delete_selected(self):
        entry = self._selected_entry()
        if entry is None:
            self.app.notify("Select a row first", severity="warning")
            return
        kind = "folder" if entry["is_dir"] else "file"
        target = self._join_remote(self.remote_path, entry["name"])
        question = f"Delete {kind} '{entry['name']}'? This can't be undone."
        if entry["is_dir"]:
            question += " Everything inside it will be deleted too."
        confirm_action(self.app, question,
                       lambda ok: self._do_delete(target, entry["name"]) if ok else None,
                       kind="delete")

    def _do_delete(self, target, name):
        self.run_worker(lambda: self._remove(target, name), thread=True)

    def _remove(self, target, name):
        result = megacmd.remove(target)
        if result.returncode != 0:
            self.app.call_from_thread(
                self._status, f"Delete failed: {megacmd.error_of(result)}")
            return
        self.app.call_from_thread(self._status, f"Deleted '{name}'")
        self.app.call_from_thread(self.app.notify, f"Deleted '{name}'")
        self._list()

    @staticmethod
    def _join_remote(base, name):
        return f"/{name}" if base == "/" else f"{base.rstrip('/')}/{name}"

    @staticmethod
    def _parent_remote(path):
        if path in ("/", ""):
            return "/"
        return os.path.dirname(path.rstrip("/")) or "/"

    def _selected_entry(self):
        table = self.query_one("#browse-table", DataTable)
        if table.cursor_row is None or table.cursor_row < 0:
            return None
        return self.entries[table.cursor_row]

    def _open_selected(self):
        entry = self._selected_entry()
        if entry is None:
            self.app.notify("Select a row first", severity="warning")
            return
        target = self._join_remote(self.remote_path, entry["name"])
        if entry["is_dir"]:
            self.remote_path = target
            self.run_worker(self._list, thread=True)
            return
        ext = os.path.splitext(entry["name"])[1].lower()
        if ext not in TEXT_EXTENSIONS:
            self.app.notify("Not a text file -- download it instead", severity="warning")
            return
        max_bytes = app_settings.load_settings().get("max_cat_kb", 200) * 1024
        if entry["size"] is not None and entry["size"] > max_bytes:
            self.app.notify("File is too large to view here -- download it instead",
                            severity="warning")
            return
        self.run_worker(lambda: self._cat(target), thread=True)

    def _cat(self, target):
        result = megacmd.cat(target)
        if result.returncode != 0:
            self.app.call_from_thread(
                self._status, f"Could not view file: {megacmd.error_of(result)}")
            return
        text = result.stdout or "(empty file)"
        self.app.call_from_thread(
            self.app.push_screen, ViewScreen(target, text))

    def _download_selected(self):
        entry = self._selected_entry()
        if entry is None:
            self.app.notify("Select a row first", severity="warning")
            return
        dest = self.query_one("#browse-dest", Input).value.strip()
        if not dest:
            download_dir = app_settings.load_settings().get("download_dir", "downloads")
            dest = os.path.join(download_dir, entry["name"])
        target = self._join_remote(self.remote_path, entry["name"])
        self.run_worker(lambda: self._download(target, dest), thread=True)

    def _download(self, target, dest):
        parent = os.path.dirname(dest)
        if parent:
            os.makedirs(parent, exist_ok=True)
        result = megacmd.get(target, dest)
        if result.returncode != 0:
            self.app.call_from_thread(
                self._status, f"Download failed: {megacmd.error_of(result)}")
            return
        self.app.call_from_thread(self._status, f"Downloaded to '{dest}'")
        self.app.call_from_thread(
            self.app.notify, f"Downloaded to '{dest}'")

    def on_unmount(self):
        if self.email:
            self.run_worker(lambda: megacmd.logout(), thread=True)


class StorageScreen(BackScreen):

    def compose(self) -> ComposeResult:
        yield Header()
        yield Label("Storage Analyzer", id="screen-title")
        with Horizontal():
            yield Button("Run analysis", id="storage-run", variant="primary")
            yield self.back_button()
        yield ProgressBar(id="storage-progress", show_eta=False)
        yield DataTable(id="storage-table")
        yield Label("", id="storage-total")
        yield Log(id="storage-log")
        yield Footer()

    def on_mount(self):
        table = self.query_one("#storage-table", DataTable)
        table.add_column("Account", width=40)
        table.add_column("Used")
        table.add_column("Total")
        table.add_column("Free")
        table.add_column("Used %")
        self.accounts = mm.load_accounts()

    def on_button_pressed(self, event):
        if event.button.id == "storage-run":
            table = self.query_one("#storage-table", DataTable)
            table.clear()
            self.query_one("#storage-total", Label).update("")
            progress = self.query_one("#storage-progress", ProgressBar)
            progress.update(total=len(self.accounts), progress=0)
            self.run_worker(self._analyze, thread=True)
        else:
            super().on_button_pressed(event)
        event.stop()

    def _add_row(self, email, used, total, free, percent):
        self.query_one("#storage-table", DataTable).add_row(
            email, storage_format_size(used), storage_format_size(total),
            storage_format_size(free), f"{percent:.1f}%")

    def _log_line(self, text):
        self.query_one("#storage-log", Log).write_line(text)

    def _set_progress(self, value):
        self.query_one("#storage-progress", ProgressBar).update(progress=value)

    def _set_total(self, text):
        self.query_one("#storage-total", Label).update(text)

    def _analyze(self):
        total_used = total_cap = 0
        for idx, account in enumerate(self.accounts):
            email = account.get("Email", "").strip()
            password = account.get("MEGA Password", "").strip()
            try:
                with megacmd.session(email, password):
                    result = megacmd.df()
            except megacmd.MegaCmdError as exc:
                self.app.call_from_thread(self._log_line, f"[{email}]: ERROR - {exc}")
            else:
                if result.returncode != 0:
                    self.app.call_from_thread(
                        self._log_line, f"[{email}]: ERROR - {megacmd.error_of(result)}")
                else:
                    parsed = parse_df(result.stdout)
                    if parsed is None:
                        self.app.call_from_thread(
                            self._log_line,
                            f"[{email}]: ERROR - could not parse 'mega-df' output")
                    else:
                        total_used += parsed["used"]
                        total_cap += parsed["total"]
                        self.app.call_from_thread(
                            self._add_row, email, parsed["used"], parsed["total"],
                            parsed["free"], parsed["percent"])
            self.app.call_from_thread(self._set_progress, idx + 1)
        if total_cap:
            pct = total_used / total_cap * 100
            self.app.call_from_thread(
                self._set_total,
                f"TOTAL: used {storage_format_size(total_used)} / "
                f"{storage_format_size(total_cap)}  "
                f"free {storage_format_size(total_cap - total_used)}  ({pct:.1f}%)")


class UploadScreen(BackScreen):

    def compose(self) -> ComposeResult:
        yield Header()
        yield Label("Upload Folder", id="screen-title")
        with Vertical(id="upload-form"):
            yield Select([], id="upload-account", prompt="Select an account")
            yield Input(placeholder="Local folder path", id="upload-folder")
            yield Input("/Root", id="upload-remote")
            with Horizontal():
                yield Button("Upload", id="upload-run", variant="primary")
                yield self.back_button()
            yield Log(id="upload-log")
            yield Label("", id="upload-link-label")
            with Horizontal(id="upload-save-row"):
                yield Input(placeholder="Name for the public link",
                            id="upload-link-name")
                yield Select([("Encrypted", "enc"), ("Plaintext", "plain")],
                             value="enc", id="upload-link-mode")
                yield Input(placeholder="Master password", password=True,
                            id="upload-link-password")
                yield Button("Save link", id="upload-save-link", variant="default")
        yield Footer()

    def on_mount(self):
        self.accounts = mm.load_accounts()
        self.query_one("#upload-account", Select).set_options(
            account_options(self.accounts))
        self._link = None

    def _log(self, line):
        try:
            self.query_one("#upload-log", Log).write_line(line)
        except Exception:
            pass

    def _set_link_label(self, text):
        self.query_one("#upload-link-label", Label).update(text)

    def on_button_pressed(self, event):
        if event.button.id == "upload-run":
            self._start_upload()
        elif event.button.id == "upload-save-link":
            self._save_link()
        else:
            super().on_button_pressed(event)
        event.stop()

    def _start_upload(self):
        select = self.query_one("#upload-account", Select)
        if not select.value:
            self.app.notify("Select an account first", severity="warning")
            return
        folder = self.query_one("#upload-folder", Input).value.strip().strip('"').strip("'")
        remote = self.query_one("#upload-remote", Input).value.strip() or "/Root"
        if not remote.startswith("/"):
            remote = "/" + remote
        if not folder or not os.path.isdir(folder):
            self.app.notify("Enter a local folder that exists", severity="warning")
            return
        account = next(a for a in self.accounts if a.get("Email", "") == select.value)
        self._pending = (account, folder, remote)
        self.run_worker(self._check_target, thread=True)

    def _check_target(self):
        account, folder, remote = self._pending
        email = account.get("Email", "").strip()
        password = account.get("MEGA Password", "").strip()
        folder_name = os.path.basename(folder.rstrip("\\/"))
        target = f"{remote.rstrip('/')}/{folder_name}"
        self._pending_target = target
        self.app.call_from_thread(self._log, f"Logging in as {email}...")
        login = megacmd.switch_account(email, password)
        if login.returncode != 0:
            self.app.call_from_thread(
                self._log, f"Login failed: {megacmd.error_of(login)}")
            return
        megacmd.mkdir(remote)
        existing = megacmd.ls(target)
        if existing.returncode == 0:
            self.app.call_from_thread(
                confirm_action,
                self.app,
                f"'{target}' already exists. Replace it?",
                self._replace_result,
                "destructive")
        else:
            self.run_worker(lambda: self._put(replace=False), thread=True)

    def _replace_result(self, replace):
        if not replace:
            self._log("Upload cancelled.")
            return
        self.run_worker(lambda: self._put(replace=True), thread=True)

    def _put(self, replace):
        account, folder, remote = self._pending
        target = self._pending_target
        if replace:
            megacmd.remove(target)
        result = megacmd.put(folder, target, create_parents=False)
        if result.returncode != 0:
            self.app.call_from_thread(
                self._log, f"Upload failed: {megacmd.error_of(result)}")
            return
        self.app.call_from_thread(self._log, "Upload finished. Generating public link...")
        link = megacmd.ensure_export(target)
        if link:
            self._link = link
            self.app.call_from_thread(self._set_link_label, f"Link: {link}")
            self.app.call_from_thread(self._log, f"Link: {link}")
        else:
            self.app.call_from_thread(self._log, "Could not generate a public link.")

    def _save_link(self):
        if not self._link:
            self.app.notify("No link to save yet -- upload first", severity="warning")
            return
        name = self.query_one("#upload-link-name", Input).value.strip()
        if not name:
            self.app.notify("Enter a name for the link", severity="warning")
            return
        encrypted = self.query_one("#upload-link-mode", Select).value == "enc"
        password = self.query_one("#upload-link-password", Input).value or None
        if mm.api_add_link(name, self._link, encrypted=encrypted, password=password):
            self.app.notify(f"Saved '{name}' to MEGA Links Manager")
        else:
            self.app.notify("Failed to save link -- wrong master password?",
                            severity="error")


SETTINGS_CATEGORIES = [
    ("Confirmations", "Delete and destructive-action confirmations"),
    ("Generation", "Defaults for generating accounts"),
    ("Files", "Downloads and file viewing"),
]

CONFIRM_OPTIONS = [
    ("2-step -- confirm, then type CONFIRM", "2-step"),
    ("1-step -- one confirmation", "1-step"),
    ("Off -- no warning at all", "off"),
]


class SettingsScreen(BackScreen):

    def compose(self) -> ComposeResult:
        yield Header()
        yield Label("Settings", id="screen-title")
        with Horizontal(id="settings-layout"):
            with Vertical(id="settings-cats"):
                yield ListView(*[ListItem(Label(name)) for name, _desc in SETTINGS_CATEGORIES],
                               id="settings-list")
            with Vertical(id="settings-options"):
                with Vertical(id="settings-confirmations"):
                    yield Label("Delete confirmation")
                    yield Select(CONFIRM_OPTIONS, id="set-confirm-delete")
                    yield Label("Other destructive actions (clear all tags, replace on upload)")
                    yield Select(CONFIRM_OPTIONS, id="set-confirm-destructive")
                    yield Static("2-step is the default for deletes: press Delete, confirm, "
                                 "then type CONFIRM. Off deletes with no warning at all.",
                                 id="settings-note")
                with Vertical(id="settings-generation"):
                    yield Label("Default number of accounts")
                    yield Input("", id="set-gen-number", type="integer")
                    yield Checkbox("Multi-threading by default",
                                   id="set-gen-threads-check")
                    yield Label("Default threads (max 8)")
                    yield Input("", id="set-gen-threads", type="integer")
                    yield Checkbox("Use preset emails by default",
                                   id="set-gen-preset-check")
                    yield Label("Preset emails file")
                    yield Input("", id="set-gen-preset")
                    yield Static("These prefill the Generate screen. The same-password "
                                 "field is never saved.", id="settings-note")
                with Vertical(id="settings-files"):
                    yield Label("Default download folder")
                    yield Input("", id="set-download-dir")
                    yield Label("Largest file to view in the browser (KB)")
                    yield Input("", id="set-max-cat-kb", type="integer")
                    yield Static("Downloads go to <folder>/<file name> when you leave the "
                                 "destination blank.", id="settings-note")
        yield Label("", id="settings-status")
        with Horizontal():
            yield self.back_button()
        yield Footer()

    def on_mount(self):
        self.settings = app_settings.load_settings()
        settings = self.settings
        self.query_one("#set-confirm-delete", Select).value = settings.get(
            "confirm_delete", "2-step")
        self.query_one("#set-confirm-destructive", Select).value = settings.get(
            "confirm_destructive", "1-step")
        self.query_one("#set-gen-number", Input).value = str(settings.get("gen_number", 3))
        self.query_one("#set-gen-threads-check", Checkbox).value = bool(
            settings.get("gen_threads_enabled", False))
        self.query_one("#set-gen-threads", Input).value = str(settings.get("gen_threads", 2))
        self.query_one("#set-gen-preset-check", Checkbox).value = bool(
            settings.get("gen_preset_enabled", False))
        self.query_one("#set-gen-preset", Input).value = settings.get(
            "gen_preset_file", "preset_emails.txt")
        self.query_one("#set-download-dir", Input).value = settings.get(
            "download_dir", "downloads")
        self.query_one("#set-max-cat-kb", Input).value = str(settings.get("max_cat_kb", 200))

    def _status(self, text):
        try:
            self.query_one("#settings-status", Label).update(text)
        except Exception:
            pass

    def _save(self):
        self.settings = app_settings.save_settings(self.settings)
        self._status("Saved.")

    def _show_category(self, index):
        for panel_id, visible in (("#settings-confirmations", index == 0),
                                  ("#settings-generation", index == 1),
                                  ("#settings-files", index == 2)):
            self.query_one(panel_id, Vertical).display = visible
        self._status("")

    def on_list_view_selected(self, event):
        if event.list_view.id == "settings-list":
            self._show_category(event.list_view.index)

    def on_select_changed(self, event):
        if event.select.id == "set-confirm-delete":
            self.settings["confirm_delete"] = event.select.value
            self._save()
        elif event.select.id == "set-confirm-destructive":
            self.settings["confirm_destructive"] = event.select.value
            self._save()
        event.stop()

    def on_input_changed(self, event):
        input_id = event.input.id
        value = event.input.value
        if input_id == "set-gen-number":
            try:
                number = int(value or "3")
            except ValueError:
                self._status("Number of accounts must be a number.")
                return
            self.settings["gen_number"] = max(1, number)
            self._save()
        elif input_id == "set-gen-threads":
            try:
                threads = int(value or "2")
            except ValueError:
                self._status("Threads must be a number.")
                return
            self.settings["gen_threads"] = max(1, min(8, threads))
            self._save()
        elif input_id == "set-gen-preset":
            self.settings["gen_preset_file"] = value.strip() or "preset_emails.txt"
            self._save()
        elif input_id == "set-download-dir":
            self.settings["download_dir"] = value.strip() or "downloads"
            self._save()
        elif input_id == "set-max-cat-kb":
            try:
                kb = int(value or "200")
            except ValueError:
                self._status("Largest file to view must be a number.")
                return
            self.settings["max_cat_kb"] = max(1, kb)
            self._save()
        event.stop()

    def on_checkbox_changed(self, event):
        if event.checkbox.id == "set-gen-threads-check":
            self.settings["gen_threads_enabled"] = event.checkbox.value
            self._save()
        elif event.checkbox.id == "set-gen-preset-check":
            self.settings["gen_preset_enabled"] = event.checkbox.value
            self._save()
        event.stop()


class MainScreen(Screen):

    BINDINGS = [
        Binding("q", "quit_app", "Quit"),
        Binding("r", "refresh", "Refresh"),
    ]

    def compose(self) -> ComposeResult:
        yield Header()
        with Horizontal(id="main-layout"):
            with Vertical(id="sidebar"):
                yield Label("mega-squeeze", id="sidebar-title")
                yield ListView(*[ListItem(Label(f"{num}. {name}"))
                                 for num, name, _desc in MENU_ITEMS],
                               id="menu-list")
                yield Button("Quit", id="menu-quit", variant="error")
            with Vertical(id="main-pane"):
                yield Static("", id="dashboard")
                yield DataTable(id="accounts-table")
                yield Label("Click a menu item, or press its number. "
                            "q quits, r refreshes.", id="main-hint")
        yield Footer()

    def on_mount(self):
        table = self.query_one("#accounts-table", DataTable)
        table.add_column("Email", width=40)
        table.add_column("Purpose")
        table.add_column("Mail ID")
        self._refresh()

    def action_quit_app(self):
        self.app.exit()

    def action_refresh(self):
        self._refresh()

    def _refresh(self):
        self.accounts = mm.load_accounts()
        stats = mm.get_dashboard_stats(self.accounts)
        top = sorted(stats["purposes"].items(), key=lambda kv: kv[1], reverse=True)[:5]
        top_text = "  ".join(f"{name}: {count}" for name, count in top) or "No tags yet"
        self.query_one("#dashboard", Static).update(
            f"Accounts: {stats['total_accounts']}   "
            f"Tagged: {stats['tagged_accounts']}   "
            f"Untagged: {stats['total_accounts'] - stats['tagged_accounts']}\n"
            f"Top purposes: {top_text}")
        table = self.query_one("#accounts-table", DataTable)
        table.clear()
        for account in self.accounts:
            table.add_row(account.get("Email", ""),
                          account.get("Purpose", "-").strip() or "-",
                          account.get("Mail.tm ID", ""))

    def _open(self, index):
        key = MENU_ITEMS[index][0]
        if key == "1":
            self.app.push_screen(GenerateScreen())
        elif key == "2":
            self.app.push_screen(RunScreen("signin_accounts.py", [],
                                           "Signing in to all accounts"))
        elif key == "3":
            self.app.push_screen(TagsScreen())
        elif key == "4":
            self.app.push_screen(CopyScreen())
        elif key == "5":
            self.app.push_screen(SchedulerScreen())
        elif key == "6":
            self.app.push_screen(UploadScreen())
        elif key == "7":
            self.app.push_screen(LinksScreen())
        elif key == "8":
            self.app.push_screen(RunScreen("prune_accounts.py", [],
                                           "Pruning invalid accounts"))
        elif key == "9":
            self.app.push_screen(BrowseScreen())
        elif key == "10":
            self.app.push_screen(StorageScreen())
        elif key == "11":
            self.app.push_screen(ImportExportScreen())
        elif key == "12":
            self.app.push_screen(SettingsScreen())
        elif key == "0":
            self.app.exit()

    def on_list_view_selected(self, event):
        self._open(event.list_view.index)

    def on_button_pressed(self, event):
        if event.button.id == "menu-quit":
            self.app.exit()
        event.stop()

    def on_key(self, event):
        if event.key in "123456789":
            self._open(int(event.key) - 1)
        elif event.key == "0":
            self.app.exit()


class MegaSqueezeApp(App):
    TITLE = "mega-squeeze"
    CSS = """
    Screen { overflow-y: auto; }
    DataTable { height: 12; }
    #accounts-table { height: 1fr; }
    #links-mode { width: 18; }
    #links-password { width: 28; }
    #links-name { width: 28; }
    #links-url { width: 1fr; }
    #browse-account { width: 1fr; }
    #browse-dest { width: 30; }
    #io-export-path, #io-import-path { width: 40; }
    #io-export-password, #io-import-password { width: 24; }
    #tags-purpose { width: 40; }
    #upload-link-name { width: 28; }
    #upload-link-mode { width: 18; }
    #upload-link-password { width: 24; }
    #run-input { width: 1fr; }
    #main-layout { height: 1fr; }
    #sidebar { width: 34; border-right: solid $primary; }
    #sidebar-title { text-style: bold; color: $accent; padding: 1 1 0 1; }
    #menu-list { height: 1fr; }
    #main-pane { width: 1fr; }
    #dashboard { padding: 1 2; background: $surface; }
    #accounts-table { height: 1fr; }
    #screen-title { text-style: bold; padding: 1 1 0 1; }
    #run-log, #storage-log, #upload-log { height: 1fr; border: solid $primary; }
    #run-title { padding: 1 1 0 1; }
    #form, #upload-form { padding: 1 2; }
    #gen-note, #scheduler-note { color: $text-muted; padding: 1 0; }
    #confirm-dialog { width: 80%; max-width: 70; height: auto; border: solid $warning;
                     background: $surface; padding: 1 2; align: center middle; }
    #confirm-question { width: 100%; }
    #settings-layout { height: 1fr; }
    #settings-cats { width: 30; border-right: solid $primary; }
    #settings-options { width: 1fr; padding: 1 2; }
    #settings-options Select, #settings-options Input { width: 50; }
    #settings-generation, #settings-files { display: none; }
    #settings-note { color: $text-muted; padding: 1 0; }
    #settings-status { color: $success; padding: 0 1; }
    #confirm-title { text-style: bold; }
    #view-text { height: 1fr; border: solid $primary; }
    """

    BINDINGS = [
        Binding("q", "quit", "Quit"),
    ]

    def __init__(self, *args, settings_mode=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.settings_mode = settings_mode

    def on_mount(self):
        ensure_accounts_csv()
        self.push_screen(MainScreen())
        if self.settings_mode:
            self.push_screen(SettingsScreen())


def main(settings_mode=False):
    ensure_accounts_csv()
    MegaSqueezeApp(settings_mode=settings_mode).run()


if __name__ == "__main__":
    main(settings_mode="--settings" in sys.argv)
