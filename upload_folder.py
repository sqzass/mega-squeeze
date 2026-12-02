import csv
import os
import sys
from pathlib import Path

import megacmd

try:
    from rich.console import Console
    from rich.table import Table
    from rich.prompt import Prompt, IntPrompt
    from rich import box
    RICH_AVAILABLE = True
    console = Console()
except ImportError:
    RICH_AVAILABLE = False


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


def print_message(message, color=None):
    if RICH_AVAILABLE and color:
        console.print(f"[{color}]{message}[/{color}]")
    else:
        print(message)


def display_accounts_table(accounts):
    if RICH_AVAILABLE:
        table = Table(title="Available Accounts", box=box.ROUNDED)
        table.add_column("#", style="dim", width=4, justify="right")
        table.add_column("Email", style="cyan")
        table.add_column("Purpose", style="magenta")
        
        for idx, account in enumerate(accounts, start=1):
            email = account.get('Email', '').strip()
            purpose = account.get('Purpose', '-').strip() or '-'
            
            table.add_row(str(idx), email, purpose)
        
        console.print()
        console.print(table)
        console.print()
    else:
        print("\n" + "="*70)
        print("AVAILABLE ACCOUNTS")
        print("="*70)
        for idx, account in enumerate(accounts, start=1):
            email = account.get('Email', '').strip()
            purpose = account.get('Purpose', '-').strip() or '-'
            print(f"{idx:3}. {email:35} | Purpose: {purpose:15}")
        print("="*70 + "\n")


def select_account(accounts):
    display_accounts_table(accounts)
    
    while True:
        try:
            if RICH_AVAILABLE:
                choice = IntPrompt.ask("Select account number", default=1)
            else:
                choice = int(input("Select account number: ").strip() or "1")
            
            if 1 <= choice <= len(accounts):
                return accounts[choice - 1]
            else:
                print_message(f"Please enter a number between 1 and {len(accounts)}", "red")
        except ValueError:
            print_message("Please enter a valid number", "red")
        except KeyboardInterrupt:
            print_message("\n\nCancelled.", "yellow")
            sys.exit(0)


def select_folder():
    if RICH_AVAILABLE:
        print_message("\nEnter the folder path to upload:", "cyan")
        folder_path = Prompt.ask("Folder path")
    else:
        folder_path = input("\nEnter the folder path to upload: ").strip()
    
    folder_path = folder_path.strip('"').strip("'")
    
    if not os.path.exists(folder_path):
        print_message(f"Error: Folder '{folder_path}' does not exist!", "red")
        return None
    
    if not os.path.isdir(folder_path):
        print_message(f"Error: '{folder_path}' is not a folder!", "red")
        return None
    
    return folder_path


def get_remote_path():
    if RICH_AVAILABLE:
        print_message("\nEnter the remote path on MEGA (e.g., /Root/backups):", "cyan")
        print_message("Leave empty to upload to /Root", "dim")
        remote_path = Prompt.ask("Remote path", default="/Root")
    else:
        print("\nEnter the remote path on MEGA (e.g., /Root/backups)")
        print("Leave empty to upload to /Root")
        remote_path = input("Remote path: ").strip() or "/Root"
    
    if not remote_path.startswith('/'):
        remote_path = '/' + remote_path
    
    return remote_path


def upload_folder(folder_path, account, remote_path):
    email = account['Email'].strip()
    password = account['MEGA Password'].strip()

    folder_name = os.path.basename(folder_path.rstrip('\\/'))
    target = f"{remote_path.rstrip('/')}/{folder_name}"

    if RICH_AVAILABLE:
        console.print()
        console.print(f"[bold cyan]Uploading '{folder_name}' to {email}...[/bold cyan]")
        console.print(f"[dim]Local path: {folder_path}[/dim]")
        console.print(f"[dim]Remote path: {target}[/dim]")
        console.print()
    else:
        print(f"\nUploading '{folder_name}' to {email}...")
        print(f"Local path: {folder_path}")
        print(f"Remote path: {target}\n")

    try:
        # MEGAcmd holds a single session, so log out before switching account.
        login = megacmd.switch_account(email, password)
        if login.returncode != 0:
            print_message(f"\n✗ Login failed: {megacmd.error_of(login)}", "red")
            return False

        megacmd.mkdir(remote_path)

        # put <local> <remote> nests under <remote>; put -c <local> <remote>/<name>
        # targets the folder exactly, but nests again if it already exists.
        existing = megacmd.ls(target)
        if existing.returncode == 0:
            if RICH_AVAILABLE:
                replace = Prompt.ask(
                    f"\n[yellow]'{target}' already exists. Replace it?[/yellow]",
                    choices=["yes", "no"],
                    default="no",
                )
            else:
                replace = input(f"\n'{target}' already exists. Replace it? (yes/no): ").strip().lower()
            if replace != "yes":
                print_message("Upload cancelled.", "yellow")
                return False
            megacmd.remove(target)

        result = megacmd.put(folder_path, target, create_parents=False)
        if result.returncode != 0:
            print_message(f"\n✗ Upload failed: {megacmd.error_of(result)}", "red")
            return False

        print_message(f"\n✓ Successfully uploaded '{folder_name}' to {email}!", "green")
        return True
    except megacmd.MegaCmdError as e:
        print_message(f"\n✗ Error: {e}", "red")
        return False
    except Exception as e:
        print_message(f"\n✗ Error during upload: {e}", "red")
        return False


def export_link(account, remote_path, folder_name):
    target = f"{remote_path.rstrip('/')}/{folder_name}"
    print_message(f"\nGenerating public link for {target}...", "cyan")

    link = megacmd.ensure_export(target)

    if link:
        print_message("✓ Link generated successfully!", "green")
        print_message(f"Link: {link}", "cyan")
        try:
            import mega_manager
            if RICH_AVAILABLE:
                choice = Prompt.ask("\nSave this link using MEGA Links Manager?", choices=["yes", "no"], default="yes")
            else:
                choice = input("\nSave this link using MEGA Links Manager? (yes/no): ").strip().lower() or "yes"
            if choice == "yes":
                name = input("Enter a name for this link: ").strip() if not RICH_AVAILABLE else Prompt.ask("Enter a name for this link")
                if name:
                    import os
                    encrypted = True
                    if os.path.exists('mega_links.encrypted') or not os.path.exists('mega_links.txt'):
                        sc = input("Save as [1] Encrypted or [2] Plaintext? [1]: ") if not RICH_AVAILABLE else Prompt.ask("Save as [1] Encrypted or [2] Plaintext?", choices=["1", "2"], default="1")
                        encrypted = (sc == "1")
                    else:
                        encrypted = False
                    pwd = None
                    if encrypted:
                        pwd = input("Enter master password: ") if not RICH_AVAILABLE else Prompt.ask("Enter master password", password=True)
                    success = mega_manager.api_add_link(name, link, encrypted=encrypted, password=pwd)
                    if success:
                        print_message(f"✓ Saved '{name}' to MEGA Links Manager!", "green")
                    else:
                        print_message("✗ Failed to save link. Master password might be incorrect.", "red")
        except Exception as e:
            print_message(f"Error saving link: {e}", "red")
    else:
        print_message("✗ Failed to generate link.", "red")


def main():
    if RICH_AVAILABLE:
        console.print()
        console.print("[bold cyan]MEGA Folder Upload Tool[/bold cyan]")
        console.print("[dim]Upload local folders to your MEGA accounts[/dim]")
        console.print()
    else:
        print("\n" + "="*70)
        print("MEGA FOLDER UPLOAD TOOL")
        print("Upload local folders to your MEGA accounts")
        print("="*70 + "\n")
    
    accounts = load_accounts()
    if not accounts:
        print_message("No accounts found! Please create accounts first.", "red")
        return
    
    account = select_account(accounts)
    
    folder_path = select_folder()
    if not folder_path:
        return
    
    remote_path = get_remote_path()
    
    if RICH_AVAILABLE:
        confirm = Prompt.ask(
            f"\n[yellow]Upload '{os.path.basename(folder_path)}' to {account['Email'].strip()}?[/yellow]",
            choices=["yes", "no"],
            default="yes"
        )
    else:
        confirm = input(f"\nUpload '{os.path.basename(folder_path)}' to {account['Email'].strip()}? (yes/no): ").strip().lower() or "yes"
    
    if confirm != "yes":
        print_message("Upload cancelled.", "yellow")
        return
    
    success = upload_folder(folder_path, account, remote_path)
    
    if success:
        print_message("\n✓ Done!", "green")
        export_link(account, remote_path, os.path.basename(folder_path))
    else:
        print_message("\n✗ Upload failed.", "red")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print_message("\n\nUpload cancelled by user.", "yellow")
        sys.exit(0)
