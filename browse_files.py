import csv
import os
import re
import sys

import megacmd
import settings as app_settings

try:
    from rich.console import Console
    from rich.table import Table
    from rich.prompt import Prompt, IntPrompt
    from rich import box
    RICH_AVAILABLE = True
    console = Console()
except ImportError:
    RICH_AVAILABLE = False

TEXT_EXTENSIONS = {
    ".txt", ".md", ".log", ".csv", ".json", ".xml", ".html", ".htm",
    ".css", ".js", ".ts", ".py", ".ini", ".cfg", ".conf", ".yaml",
    ".yml", ".toml", ".sh", ".bat",
}
MAX_CAT_BYTES = 200_000


def print_message(message, color=None):
    if RICH_AVAILABLE and color:
        console.print(f"[{color}]{message}[/{color}]")
    else:
        print(message)


def load_accounts():
    csv_file = 'accounts.csv'
    if not os.path.exists(csv_file):
        print_message("Error: accounts.csv not found!", "red")
        return []
    accounts = []
    try:
        with open(csv_file, 'r', encoding='utf-8') as f:
            reader = csv.DictReader(f)
            for row in reader:
                if row.get('Email') and row['Email'].strip():
                    accounts.append(row)
    except Exception as e:
        print_message(f"Error loading accounts: {e}", "red")
        return []
    return accounts


def select_account(accounts):
    print_message("\nAvailable Accounts", "cyan")
    for idx, account in enumerate(accounts, start=1):
        email = account.get('Email', '').strip()
        purpose = account.get('Purpose', '-').strip() or '-'
        print(f"{idx:3}. {email:35} | Purpose: {purpose}")
    while True:
        try:
            choice = int(input("\nSelect account number (or 0 to cancel): ").strip() or "0")
            if choice == 0:
                return None
            if 1 <= choice <= len(accounts):
                return accounts[choice - 1]
            print_message(f"Please enter a number between 1 and {len(accounts)}", "red")
        except ValueError:
            print_message("Please enter a number", "red")
        except KeyboardInterrupt:
            return None


LS_RE = re.compile(r"^(\S+)\s+(\S+)\s+(\S+)\s+(\S+\s+\S+)\s+(.+)$")


def parse_ls_long(text):
    entries = []
    for line in (text or "").splitlines():
        line = line.rstrip()
        if not line or line.startswith("FLAGS"):
            continue
        match = LS_RE.match(line)
        if not match:
            entries.append({"is_dir": False, "size": None,
                            "date": "", "name": line.strip()})
            continue
        flags, _vers, size, date, name = match.groups()
        entries.append({
            "is_dir": flags.startswith("d"),
            "size": None if size == "-" else int(size) if size.isdigit() else None,
            "date": date,
            "name": name,
        })
    return entries


def parse_ls_plain(text):
    return [{"is_dir": False, "size": None, "date": "", "name": line.strip()}
            for line in (text or "").splitlines() if line.strip()]


def list_entries(remote_path):
    result = megacmd.ls(remote_path, long_format=True)
    if result.returncode != 0:
        result = megacmd.ls(remote_path)
        if result.returncode != 0:
            return None, megacmd.error_of(result)
        return parse_ls_plain(result.stdout), None
    return parse_ls_long(result.stdout), None


def format_size(size):
    if size is None:
        return "-"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024:
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} PB"


def show_entries(remote_path, entries):
    if RICH_AVAILABLE:
        table = Table(title=f"{remote_path}", box=box.ROUNDED)
        table.add_column("#", style="dim", width=4, justify="right")
        table.add_column("Type", style="cyan", width=6)
        table.add_column("Name", style="white")
        table.add_column("Size", style="green", justify="right")
        table.add_column("Date", style="dim")
        for idx, entry in enumerate(entries, start=1):
            table.add_row(
                str(idx),
                "folder" if entry["is_dir"] else "file",
                entry["name"],
                "-" if entry["is_dir"] else format_size(entry["size"]),
                entry["date"],
            )
        console.print()
        console.print(table)
        console.print()
    else:
        print(f"\n{remote_path}")
        for idx, entry in enumerate(entries, start=1):
            kind = "DIR " if entry["is_dir"] else "file"
            size = "-" if entry["is_dir"] else format_size(entry["size"])
            print(f"{idx:3}. [{kind}] {entry['name']:40} {size:>10}  {entry['date']}")


def join_path(base, name):
    if base == "/":
        return f"/{name}"
    return f"{base.rstrip('/')}/{name}"


def parent_path(path):
    if path in ("/", ""):
        return "/"
    return os.path.dirname(path.rstrip("/")) or "/"


def view_file(remote_path, entry):
    name = entry["name"]
    ext = os.path.splitext(name)[1].lower()
    if ext not in TEXT_EXTENSIONS:
        print_message(
            f"\n'{name}' is not a supported text file ({ext or 'no extension'}). "
            "Download it instead with 'd <number>'.", "yellow")
        return
    if entry["size"] is not None and entry["size"] > MAX_CAT_BYTES:
        print_message(
            f"\n'{name}' is {format_size(entry['size'])} -- too large to "
            f"dump here (limit {format_size(MAX_CAT_BYTES)}). "
            "Download it instead.", "yellow")
        return
    result = megacmd.cat(remote_path)
    if result.returncode != 0:
        print_message(f"\nCould not view file: {megacmd.error_of(result)}", "red")
        return
    print_message(f"\n--- {remote_path} ---", "cyan")
    print(result.stdout or "(empty file)")
    print_message("--- end ---", "cyan")


def delete_entry(remote_path, entry):
    kind = "folder" if entry["is_dir"] else "file"
    question = f"Delete {kind} '{entry['name']}'? This can't be undone."
    if entry["is_dir"]:
        question += " Everything inside it will be deleted too."
    if not app_settings.ask_confirm(question, kind="delete"):
        print_message("\nCancelled -- nothing was deleted.", "dim")
        return
    result = megacmd.remove(remote_path)
    if result.returncode != 0:
        print_message(f"\nDelete failed: {megacmd.error_of(result)}", "red")
        return
    print_message(f"\nDeleted '{entry['name']}'.", "green")


def download(remote_path, entry):
    download_dir = app_settings.load_settings().get("download_dir", "downloads")
    default = os.path.join(download_dir, os.path.basename(remote_path))
    dest = input(f"\nDownload to [{default}]: ").strip() or default
    os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
    print_message(f"\nDownloading '{remote_path}' to '{dest}'...", "cyan")
    result = megacmd.get(remote_path, dest)
    if result.returncode != 0:
        print_message(f"\nDownload failed: {megacmd.error_of(result)}", "red")
        return
    print_message(f"\nDownloaded to '{dest}'", "green")


def browse(email, password):
    remote_path = "/"
    try:
        with megacmd.session(email, password):
            while True:
                entries, error = list_entries(remote_path)
                if entries is None:
                    print_message(f"\nCould not list {remote_path}: {error}", "red")
                    if remote_path != "/":
                        remote_path = parent_path(remote_path)
                        continue
                    return
                if not entries:
                    print_message(f"\n{remote_path} is empty.", "dim")
                else:
                    show_entries(remote_path, entries)

                print_message(
                    "Enter # to open / view, 'd #' to download, 'rm #' to delete, "
                    "'..' to go up, 'q' to quit", "dim")
                choice = input(f"\n[{remote_path}] > ").strip()
                if not choice:
                    continue
                if choice.lower() in ("q", "quit", "exit"):
                    return
                if choice == "..":
                    remote_path = parent_path(remote_path)
                    continue
                if choice.lower().startswith("d "):
                    try:
                        idx = int(choice[2:].strip())
                        entry = entries[idx - 1]
                    except (ValueError, IndexError):
                        print_message("Invalid download number.", "red")
                        continue
                    download(join_path(remote_path, entry["name"]), entry)
                    input("\nPress Enter to continue...")
                    continue
                if choice.lower().startswith("rm "):
                    try:
                        idx = int(choice[3:].strip())
                        entry = entries[idx - 1]
                    except (ValueError, IndexError):
                        print_message("Invalid delete number.", "red")
                        continue
                    delete_entry(join_path(remote_path, entry["name"]), entry)
                    input("\nPress Enter to continue...")
                    continue
                try:
                    idx = int(choice)
                    entry = entries[idx - 1]
                except (ValueError, IndexError):
                    print_message(
                        "Enter a number, 'd <number>', 'rm <number>', '..', or 'q'.",
                        "red")
                    continue
                target = join_path(remote_path, entry["name"])
                if entry["is_dir"]:
                    remote_path = target
                else:
                    view_file(target, entry)
                    input("\nPress Enter to continue...")
    except megacmd.MegaCmdError as e:
        print_message(f"\nError: {e}", "red")


def main():
    print_message("\nMEGA File Browser", "cyan")
    print_message("Browse an account's files without opening the web client.\n", "dim")
    accounts = load_accounts()
    if not accounts:
        print_message("No accounts found! Please create accounts first.", "red")
        return
    account = select_account(accounts)
    if account is None:
        return
    email = account['Email'].strip()
    password = account['MEGA Password'].strip()
    print_message(f"\nLogging in as {email}...", "cyan")
    browse(email, password)
    print_message("\nLogged out.", "dim")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print_message("\n\nCancelled.", "yellow")
        sys.exit(0)
