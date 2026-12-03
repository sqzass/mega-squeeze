import os
import csv
import sys
import subprocess
import base64
from collections import defaultdict
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from rich.prompt import Prompt, IntPrompt
from rich.columns import Columns
from rich import box

try:
    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    ENCRYPTION_AVAILABLE = True
except ImportError:
    ENCRYPTION_AVAILABLE = False

console = Console()
ENCRYPTED_FILE = 'mega_links.encrypted'
PLAINTEXT_FILE = 'mega_links.txt'

def _get_cipher(password, salt):
    if not ENCRYPTION_AVAILABLE:
        return None
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=100000,
    )
    key = base64.urlsafe_b64encode(kdf.derive(password.encode('utf-8')))
    return Fernet(key)


def load_all_links(encrypted=True, password=None):
    links = {}
    if encrypted:
        if not ENCRYPTION_AVAILABLE or not os.path.exists(ENCRYPTED_FILE):
            return links
        with open(ENCRYPTED_FILE, 'rb') as f:
            contents = f.read()
            if len(contents) <= 16:
                return links
            salt = contents[:16]
            ciphertext = contents[16:]
            cipher = _get_cipher(password, salt)
            try:
                decrypted = cipher.decrypt(ciphertext).decode('utf-8')
                for line in decrypted.strip().split('\n'):
                    if ':::' in line:
                        n, l = line.split(':::', 1)
                        links[n] = l
            except Exception:
                return None
    else:
        if os.path.exists(PLAINTEXT_FILE):
            with open(PLAINTEXT_FILE, 'r', encoding='utf-8') as f:
                for line in f:
                    if ':::' in line:
                        n, l = line.split(':::', 1)
                        links[n] = l.strip()
    return links


def save_all_links(links, encrypted=True, password=None):
    if not links:
        if encrypted and os.path.exists(ENCRYPTED_FILE):
            os.remove(ENCRYPTED_FILE)
        elif not encrypted and os.path.exists(PLAINTEXT_FILE):
            os.remove(PLAINTEXT_FILE)
        return True

    data = '\n'.join([f"{n}:::{l}" for n, l in links.items()])
    if encrypted:
        if not ENCRYPTION_AVAILABLE:
            return False
        import os as _os
        salt = _os.urandom(16)
        cipher = _get_cipher(password, salt)
        ciphertext = cipher.encrypt(data.encode('utf-8'))
        with open(ENCRYPTED_FILE, 'wb') as f:
            f.write(salt + ciphertext)
    else:
        with open(PLAINTEXT_FILE, 'w', encoding='utf-8') as f:
            f.write(data)
    return True


def api_add_link(name, link, encrypted=True, password=None):
    links = load_all_links(encrypted, password)
    if links is None: return False
    links[name] = link
    return save_all_links(links, encrypted, password)


def manage_mega_links():
    clear_screen()
    console.print(Panel("[bold cyan]🔗 MEGA Links Manager[/bold cyan]", border_style="cyan"))
    
    storage_type = Prompt.ask("\nChoose storage type: [1] Encrypted  [2] Plaintext (Unencrypted)  [0] Back", choices=["1","2","0"], default="1")
    if storage_type == "0":
        return
        
    encrypted = (storage_type == "1")
    password = None
    
    if encrypted:
        if not ENCRYPTION_AVAILABLE:
            console.print("\n[red]❌ Encryption module not available![/red]")
            console.print("[yellow]Install with: pip install cryptography[/yellow]")
            console.print(f"\n[dim]Press Enter to return...[/dim]")
            input()
            return
            
        password = Prompt.ask("\n[bold yellow]🔑 Enter your master password[/bold yellow]", password=True)
        if os.path.exists(ENCRYPTED_FILE):
            check_links = load_all_links(encrypted=True, password=password)
            if check_links is None:
                console.print("\n[red]❌ Incorrect password or corrupted file![/red]")
                console.print(f"\n[dim]Press Enter to return...[/dim]")
                input()
                return

    while True:
        clear_screen()
        mode_str = "[bold green]Encrypted[/bold green] 🔒" if encrypted else "[bold yellow]Plaintext[/bold yellow] 📄"
        console.print(Panel(f"[bold cyan]MEGA Links Manager[/bold cyan] - Mode: {mode_str}", border_style="cyan"))
        
        links = load_all_links(encrypted, password)
        if links is None:
            links = {} 
        
        if links:
            table = Table(title=f"Stored Links ({len(links)})", box=box.ROUNDED)
            table.add_column("Name", style="cyan")
            table.add_column("MEGA Link", style="green")
            for name, link in links.items():
                table.add_row(name, link)
            console.print(table)
            console.print()
        else:
            console.print("[dim]📭 No links stored yet[/dim]\n")
        
        console.print("[bold yellow]Options:[/bold yellow]")
        console.print("  [cyan]1.[/cyan] Add a link")
        console.print("  [cyan]2.[/cyan] Get a specific link")
        console.print("  [cyan]3.[/cyan] Remove a link")
        console.print("  [cyan]0.[/cyan] Return to main menu")
        console.print()
        
        choice = Prompt.ask("[bold yellow]Choose an option[/bold yellow]", default="0")
        
        if choice == '1':
            name = Prompt.ask("\nEnter link name (e.g., 'My Photos')")
            link = Prompt.ask("Enter MEGA folder link")
            if name and link:
                links[name] = link
                save_all_links(links, encrypted, password)
                console.print(f"[green]✅ Added '{name}'[/green]")
                input()
        elif choice == '2':
            if not links: input()
            else:
                name = Prompt.ask("\nEnter link name")
                if name in links:
                    console.print(f"\n[green]✅ {name}:[/green] [cyan]{links[name]}[/cyan]")
                else:
                    console.print(f"\n[red]❌ Link '{name}' not found[/red]")
                input()
        elif choice == '3':
            if not links: input()
            else:
                name = Prompt.ask("\nEnter link name to remove")
                if name in links:
                    del links[name]
                    save_all_links(links, encrypted, password)
                    console.print(f"[green]✅ Removed '{name}'[/green]")
                else:
                    console.print(f"[red]❌ Link '{name}' not found[/red]")
                input()
        elif choice == '0':
            break


ACCOUNTS_HEADER = ["Email", "MEGA Password", "Mail.tm Password", "Mail.tm ID", "Purpose"]
# Magic prefix on encrypted accounts exports, so import can tell an
# encrypted file from a plain CSV without guessing.
ENCRYPTED_ACCOUNTS_MAGIC = b"MSQENC1\n"


def _encrypt_accounts_text(text, password):
    """Encrypt accounts.csv text. Password is never stored; it is run
    through PBKDF2 (see _get_cipher) to derive the Fernet key."""
    if not ENCRYPTION_AVAILABLE:
        raise RuntimeError("cryptography is not installed (pip install cryptography)")
    salt = os.urandom(16)
    cipher = _get_cipher(password, salt)
    return ENCRYPTED_ACCOUNTS_MAGIC + salt + cipher.encrypt(text.encode('utf-8'))


def _decrypt_accounts_bytes(data, password):
    """Decrypt an encrypted accounts export, or None on wrong password."""
    if not ENCRYPTION_AVAILABLE:
        raise RuntimeError("cryptography is not installed (pip install cryptography)")
    if not data.startswith(ENCRYPTED_ACCOUNTS_MAGIC):
        raise ValueError("Not an encrypted accounts export")
    rest = data[len(ENCRYPTED_ACCOUNTS_MAGIC):]
    if len(rest) <= 16:
        return None
    salt, ciphertext = rest[:16], rest[16:]
    cipher = _get_cipher(password, salt)
    try:
        return cipher.decrypt(ciphertext).decode('utf-8')
    except Exception:
        return None


def export_accounts_to(path, password=None):
    """Write accounts.csv to `path`. Plain text unless `password` is
    given, in which case the file itself is encrypted (salt + Fernet)
    and only that password can decrypt it."""
    import io as _io  # local import: keeps the top of the file tidy
    if not os.path.exists('accounts.csv'):
        raise FileNotFoundError("accounts.csv not found")
    with open('accounts.csv', 'r', encoding='utf-8') as f:
        text = f.read()
    if password:
        data = _encrypt_accounts_text(text, password)
        with open(path, 'wb') as f:
            f.write(data)
    else:
        with open(path, 'w', encoding='utf-8', newline='') as f:
            f.write(text)
    return path


def import_accounts_from(path, password=None):
    """Merge an exported accounts file into accounts.csv.

    Returns {"added": n, "skipped": n, "invalid": n}. Duplicates are
    matched by email (case-insensitive) and skipped, never overwritten.
    Encrypted exports need `password`; plain CSVs do not.
    Raises FileNotFoundError / ValueError on a bad file or password.
    """
    import io as _io
    if not os.path.exists(path):
        raise FileNotFoundError(f"Import file not found: {path}")
    with open(path, 'rb') as f:
        data = f.read()
    if data.startswith(ENCRYPTED_ACCOUNTS_MAGIC):
        if not password:
            raise ValueError("This export is encrypted -- a password is needed to import it")
        text = _decrypt_accounts_bytes(data, password)
        if text is None:
            raise ValueError("Wrong password or corrupted encrypted export")
    else:
        try:
            text = data.decode('utf-8')
        except UnicodeDecodeError:
            raise ValueError("File is not a plain-text CSV or a mega-squeeze encrypted export")
    reader = csv.DictReader(_io.StringIO(text))
    if reader.fieldnames != ACCOUNTS_HEADER:
        raise ValueError(
            f"Unexpected header {reader.fieldnames!r}; expected {ACCOUNTS_HEADER!r}")
    existing = {a.get('Email', '').strip().lower()
                for a in load_accounts()}
    added, skipped, invalid = 0, 0, 0
    new_rows = []
    for row in reader:
        email = (row.get('Email') or '').strip()
        if not email or '@' not in email:
            invalid += 1
            continue
        if email.lower() in existing:
            skipped += 1
            continue
        existing.add(email.lower())
        new_rows.append([row.get(col, '').strip() for col in ACCOUNTS_HEADER])
        added += 1
    if new_rows:
        file_exists = os.path.exists('accounts.csv')
        with open('accounts.csv', 'a', encoding='utf-8', newline='') as f:
            writer = csv.writer(f)
            if not file_exists:
                writer.writerow(ACCOUNTS_HEADER)
            writer.writerows(new_rows)
    return {"added": added, "skipped": skipped, "invalid": invalid}


def export_accounts():
    import datetime as _dt
    clear_screen()
    console.print(Panel("[bold cyan]📤 Export Accounts[/bold cyan]", border_style="cyan"))
    if not os.path.exists('accounts.csv'):
        console.print("[red]No accounts.csv found![/red]")
        input("\nPress Enter to return...")
        return
    default = f"accounts-export-{_dt.date.today().isoformat()}.csv"
    path = Prompt.ask("\nExport to", default=default).strip() or default
    encrypt = Prompt.ask("Encrypt the export with a password?",
                         choices=["y", "n"], default="n") == "y"
    password = None
    if encrypt:
        if not ENCRYPTION_AVAILABLE:
            console.print("\n[red]❌ Encryption module not available![/red]")
            console.print("[yellow]Install with: pip install cryptography[/yellow]")
            input("\nPress Enter to return...")
            return
        password = Prompt.ask("Export password", password=True)
        confirm = Prompt.ask("Confirm export password", password=True)
        if not password or password != confirm:
            console.print("[red]Passwords do not match / empty. Export cancelled.[/red]")
            input("\nPress Enter to return...")
            return
        if not path.endswith((".encrypted", ".enc")):
            path = path + ".encrypted"
    try:
        export_accounts_to(path, password=password)
    except Exception as e:
        console.print(f"[red]Export failed: {e}[/red]")
    else:
        kind = "encrypted (only this password can open it)" if password else "plain text"
        console.print(f"[green]✅ Exported {len(load_accounts())} account(s) to '{path}' ({kind})[/green]")
    input("\nPress Enter to return...")


def import_accounts():
    clear_screen()
    console.print(Panel("[bold cyan]📥 Import Accounts[/bold cyan]", border_style="cyan"))
    path = Prompt.ask("\nImport from (accounts.csv or an encrypted export)").strip()
    if not path:
        return
    password = None
    try:
        with open(path, 'rb') as f:
            is_encrypted = f.read(len(ENCRYPTED_ACCOUNTS_MAGIC)) == ENCRYPTED_ACCOUNTS_MAGIC
    except FileNotFoundError:
        console.print(f"[red]File not found: {path}[/red]")
        input("\nPress Enter to return...")
        return
    if is_encrypted:
        password = Prompt.ask("This export is encrypted -- enter its password", password=True)
    try:
        result = import_accounts_from(path, password=password)
    except Exception as e:
        console.print(f"[red]Import failed: {e}[/red]")
    else:
        console.print(
            f"[green]✅ Imported {result['added']} new account(s), "
            f"skipped {result['skipped']} duplicate(s), "
            f"ignored {result['invalid']} invalid row(s).[/green]")
    input("\nPress Enter to return...")


def manage_accounts_io():
    while True:
        clear_screen()
        console.print(Panel("[bold cyan]🔄 Import / Export Accounts[/bold cyan]", border_style="cyan"))
        console.print(f"[dim]Current file: accounts.csv ({len(load_accounts())} account(s))[/dim]\n")
        console.print("[bold yellow]Options:[/bold yellow]")
        console.print("  [cyan]1.[/cyan] Export accounts (plain text, or password-encrypted)")
        console.print("  [cyan]2.[/cyan] Import accounts (plain CSV, or an encrypted export)")
        console.print("  [cyan]0.[/cyan] Return to main menu")
        console.print()
        choice = Prompt.ask("[bold yellow]Choose an option[/bold yellow]", default="0")
        if choice == '1':
            export_accounts()
        elif choice == '2':
            import_accounts()
        elif choice == '0':
            break


def clear_screen():
    os.system('cls' if os.name == 'nt' else 'clear')


def load_accounts():
    csv_file = 'accounts.csv'
    if not os.path.exists(csv_file):
        return []
    
    accounts = []
    try:
        with open(csv_file, 'r', encoding='utf-8') as f:
            reader = csv.DictReader(f)
            for row in reader:
                if row.get('Email') and row['Email'].strip():
                    accounts.append(row)
    except Exception as e:
        console.print(f"[red]Error loading accounts: {e}[/red]")
        return []
    
    return accounts

def get_dashboard_stats(accounts):
    stats = {
        'total_accounts': len(accounts),
        'tagged_accounts': 0,
        'purposes': defaultdict(int),
    }
    
    for account in accounts:
        purpose = account.get('Purpose', '-').strip() or '-'
        if purpose != '-':
            stats['tagged_accounts'] += 1
            stats['purposes'][purpose] += 1
    return stats


def display_header():
    title = Text()
    title.append("mega-", style="bold white")
    title.append("squeeze", style="bold purple")
    
    subtitle = Text("dashboard", style="italic dim")
    
    header = Panel(
        Columns([title, subtitle], align="center", expand=True),
        style="bold blue",
        box=box.DOUBLE,
        padding=(1, 2)
    )
    
    console.print(header)
    console.print()


def display_dashboard(accounts):
    stats = get_dashboard_stats(accounts)
    
    account_info = Table.grid(padding=(0, 2))
    account_info.add_column(style="cyan", justify="right")
    account_info.add_column(style="bold white")
    
    account_info.add_row("Total Accounts:", str(stats['total_accounts']))
    account_info.add_row("Tagged Accounts:", str(stats['tagged_accounts']))
    account_info.add_row("Untagged:", str(stats['total_accounts'] - stats['tagged_accounts']))
    
    purpose_info = Table.grid(padding=(0, 2))
    purpose_info.add_column(style="cyan", justify="right")
    purpose_info.add_column(style="bold white")
    
    if stats['purposes']:
        sorted_purposes = sorted(stats['purposes'].items(), key=lambda x: x[1], reverse=True)
        for purpose, count in sorted_purposes[:5]:
            purpose_info.add_row(f"{purpose}:", str(count))
    else:
        purpose_info.add_row("No tags yet", "")
    
    panels = [
        Panel(account_info, title="[bold]📊 Accounts[/bold]", border_style="blue", box=box.ROUNDED),
        Panel(purpose_info, title="[bold]🏷️  Top Purposes[/bold]", border_style="magenta", box=box.ROUNDED),
    ]
    
    console.print(Columns(panels, equal=True, expand=True))
    console.print()


def display_menu():
    menu = Table(show_header=False, box=box.SIMPLE, padding=(0, 2))
    menu.add_column(style="bold cyan", justify="right", width=3)
    menu.add_column(style="white")
    menu.add_column(style="dim")
    
    menu.add_row("1.", "Generate New Accounts", "Create new MEGA accounts")
    menu.add_row("2.", "Sign In to All Accounts", "Keep accounts alive")
    menu.add_row("3.", "Manage Tags/Purposes", "Organize accounts")
    menu.add_row("4.", "Select Account", "Copy credentials to clipboard")
    menu.add_row("5.", "Setup Auto-Login Scheduler", "Configure weekly signin")
    menu.add_row("6.", "View All Accounts", "List accounts with logins")
    menu.add_row("7.", "Upload Folder", "Upload local folder to account")
    menu.add_row("8.", "MEGA Links Manager", "Store MEGA links securely/plaintext")
    menu.add_row("9.", "Prune Invalid Accounts", "Remove banned accounts")
    menu.add_row("10.", "Browse Files", "List / view / download files in an account")
    menu.add_row("11.", "Storage Analyzer", "Used / total / free per account")
    menu.add_row("12.", "Import / Export Accounts", "Merge or back up accounts.csv")
    menu.add_row("0.", "Exit", "Close manager")
    
    console.print(Panel(menu, title="[bold]Main Menu[/bold]", border_style="yellow", box=box.ROUNDED))
    console.print()


def run_script(script_name, args=None):
    console.print(f"\n[bold cyan]Running {script_name}...[/bold cyan]\n")
    
    try:
        cmd = [sys.executable, script_name]
        if args:
            cmd.extend(args)
        
        result = subprocess.run(cmd, cwd=os.path.dirname(os.path.abspath(__file__)))
        
        if result.returncode != 0:
            console.print(f"\n[dim]Press Enter to return to menu...[/dim]")
            input()
        return result.returncode == 0
    except Exception as e:
        console.print(f"[red]Error running {script_name}: {e}[/red]")
        console.print(f"\n[dim]Press Enter to return to menu...[/dim]")
        input()
        return False


def view_all_accounts(accounts):
    if not accounts:
        console.print("[yellow]No accounts found![/yellow]")
        console.print(f"\n[dim]Press Enter to return to menu...[/dim]")
        input()
        return
    
    table = Table(title="All Accounts", box=box.ROUNDED, show_lines=True)
    table.add_column("#", style="dim", width=4, justify="right")
    table.add_column("Email", style="cyan")
    table.add_column("Password", style="cyan")
    
    for idx, account in enumerate(accounts, start=1):
        email = account.get('Email', '').strip()
        password = account.get('MEGA Password', '').strip()
        
        table.add_row(
            str(idx),
            email,
            password,
        )
    
    console.print()
    console.print(table)
    console.print()


def main():
    while True:
        clear_screen()
        display_header()
        
        accounts = load_accounts()
        
        display_dashboard(accounts)
        
        display_menu()
        
        try:
            choice = Prompt.ask("[bold yellow]Choose an option[/bold yellow]", default="0")
            
            if choice == "1":
                console.print("\n[bold]Generate New Accounts[/bold]")
                num_accounts = IntPrompt.ask("How many accounts to generate?", default=3)
                
                use_threads = Prompt.ask("Use multi-threading? (faster but may hit rate limits)", 
                                        choices=["y", "n"], default="n")
                
                args = ["-n", str(num_accounts)]
                if use_threads == "y":
                    threads = IntPrompt.ask("Number of threads (max 8 - default 2)?", default=2)
                    args.extend(["-t", str(threads)])
                
                use_same_password = Prompt.ask("Use the same password for all accounts?", 
                                              choices=["y", "n"], default="n")
                if use_same_password == "y":
                    password = Prompt.ask("Enter password")
                    args.extend(["-p", password])

                use_preset = Prompt.ask("Use preset emails from a file? (manual verification)",
                                        choices=["y", "n"], default="n")
                if use_preset == "y":
                    preset_file = Prompt.ask("Preset emails file", default="preset_emails.txt")
                    args.extend(["--preset", preset_file])

                run_script("generate_accounts.py", args)
                
            elif choice == "2":
                run_script("signin_accounts.py")
                
            elif choice == "3":
                run_script("manage_tags.py")
                
            elif choice == "4":
                run_script("account_selector.py")
                
            elif choice == "5":
                console.print("\n[bold]Setup Auto-Login Scheduler[/bold]")
                action = Prompt.ask("Install or remove scheduler?", 
                                   choices=["install", "remove"], default="install")
                
                if action == "remove":
                    run_script("setup_scheduler.py", ["--remove"])
                else:
                    run_script("setup_scheduler.py")
                
            elif choice == "6":
                view_all_accounts(accounts)
                
            elif choice == "7":
                run_script("upload_folder.py")
            
            elif choice == "8":
                manage_mega_links()
                
            elif choice == "9":
                run_script("prune_accounts.py")

            elif choice == "10":
                run_script("browse_files.py")

            elif choice == "11":
                run_script("storage_analyzer.py")

            elif choice == "12":
                manage_accounts_io()

            elif choice == "0":
                console.print("\n[bold green]Thanks for using MEGA Account Manager![/bold green]")
                console.print("[dim purple]mega-squeeze[/dim purple]\n")
                break
                
            else:
                console.print("[red]Invalid option![/red]")
                console.print(f"\n[dim]Press Enter to continue...[/dim]")
                input()
                
        except KeyboardInterrupt:
            console.print("\n\n[yellow]Interrupted. Returning to menu...[/yellow]")
            console.print(f"\n[dim]Press Enter to continue...[/dim]")
            input()
        except Exception as e:
            console.print(f"\n[red]Error: {e}[/red]")
            console.print(f"\n[dim]Press Enter to continue...[/dim]")
            input()


def launch_tui():
    """Run the Textual TUI if it is available, else fall back.

    Returns True if the TUI ran, False if the classic menu should run
    instead (Textual missing, or --classic was given).
    """
    if "--classic" in sys.argv:
        return False
    try:
        import tui
    except ImportError as e:
        console.print(f"[yellow]Textual TUI not available ({e}). "
                      "Falling back to the classic menu.[/yellow]")
        console.print("[dim]Install it with: pip install textual[/dim]\n")
        return False
    tui.main()
    return True


if __name__ == "__main__":
    if not os.path.exists("accounts.csv"):
        console.print("[yellow]No accounts.csv found. Creating new file...[/yellow]")
        with open("accounts.csv", "w", newline='') as csvfile:
            csvwriter = csv.writer(csvfile)
            csvwriter.writerow(["Email", "MEGA Password", "Mail.tm Password", "Mail.tm ID", "Purpose"])
        console.print("[green]Created accounts.csv[/green]\n")

    # Default is the Textual TUI (tui.py); --classic keeps the old menu.
    if not launch_tui():
        main()
