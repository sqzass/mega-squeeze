import csv
import os

import megacmd

try:
    from rich.console import Console
    from rich.prompt import Prompt
    RICH_AVAILABLE = True
    console = Console()
except ImportError:
    RICH_AVAILABLE = False

def print_message(message, color=None):
    if RICH_AVAILABLE and color:
        console.print(f"[{color}]{message}[/{color}]")
    else:
        print(message)

def main():
    if not os.path.exists("accounts.csv"):
        print_message("Error: accounts.csv not found!", "red")
        return

    accounts = []
    with open("accounts.csv", "r", encoding="utf-8") as f:
        reader = csv.reader(f)
        header = next(reader, None)
        for row in reader:
            if row:
                accounts.append(row)

    if not header:
        print_message("Invalid accounts.csv format.", "red")
        return

    invalid_indices = []
    
    print_message(f"Checking {len(accounts)} accounts...", "cyan")
    for idx, row in enumerate(accounts):
        email = row[0].strip()
        password = row[1].strip()

        megacmd.logout()
        login = megacmd.login(email, password)
        if login.returncode == 0:
            ls = megacmd.ls("/")
            if ls.returncode == 0:
                print(f"> [{email}]: Valid account")
            else:
                error_msg = megacmd.error_of(ls)
                print_message(f"> [{email}]: INVALID - {error_msg}", "red")
                invalid_indices.append(idx)
        else:
            error_msg = megacmd.error_of(login)
            print_message(f"> [{email}]: INVALID - {error_msg}", "red")
            invalid_indices.append(idx)

    if not invalid_indices:
        print_message("\nAll accounts are valid!", "green")
        return

    print_message(f"\nFound {len(invalid_indices)} invalid/banned accounts.", "yellow")
    
    if RICH_AVAILABLE:
        choice = Prompt.ask("Do you want to prune (delete) these accounts from the CSV?", choices=["y", "n"], default="n")
    else:
        choice = input("Do you want to prune (delete) these accounts from the CSV? (y/n) [n]: ").strip().lower()

    if choice == 'y':
        valid_accounts = [row for i, row in enumerate(accounts) if i not in invalid_indices]
        with open("accounts.csv", "w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(header)
            for row in valid_accounts:
                writer.writerow(row)
        print_message(f"Successfully removed {len(invalid_indices)} accounts. {len(valid_accounts)} remaining.", "green")
    else:
        print_message("Pruning cancelled.", "yellow")

if __name__ == "__main__":
    main()
