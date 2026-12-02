"""Storage analyzer: used / total / free per MEGA account, plus totals.

Logs into every account in accounts.csv one at a time (MEGAcmd holds
a single session) and runs `mega-df -h`, which reports e.g.:

    Cloud drive:               3.78 GB in      19 file(s) and       4 folder(s)
    Inbox:                     0.00  B in       0 file(s) and       0 folder(s)
    Rubbish bin:               0.00  B in       0 file(s) and       0 folder(s)
    ---------------------------------------------------------------------------
    USED STORAGE:              3.78 GB                       18.88% of 20.00 GB
    ---------------------------------------------------------------------------
    Total size taken up by file versions:      0.00  B

Accounts that fail to log in are listed as errors and skipped, so
one bad account does not stop the rest.
"""

import csv
import os
import re
import sys

import megacmd

try:
    from rich.console import Console
    from rich.table import Table
    from rich import box
    RICH_AVAILABLE = True
    console = Console()
except ImportError:
    RICH_AVAILABLE = False

UNITS = {"B": 1, "KB": 1024, "MB": 1024 ** 2, "GB": 1024 ** 3, "TB": 1024 ** 4}

# e.g. "USED STORAGE:  3.78 GB  18.88% of 20.00 GB"
USED_RE = re.compile(
    r"USED STORAGE:\s+([\d.]+)\s*(\w+)\s+([\d.]+)%\s+of\s+([\d.]+)\s*(\w+)"
)
# e.g. "Cloud drive:  3.78 GB in  19 file(s) and  4 folder(s)"
SECTION_RE = re.compile(
    r"^(Cloud drive|Inbox|Rubbish bin):\s+([\d.]+)\s*(\w+)\s+in\s+(\d+)\s+file\(s\)"
)


def parse_size(value, unit):
    return int(float(value) * UNITS.get(unit.upper(), 1))


def parse_df(text):
    """Parse `mega-df -h` output -> dict, or None if unrecognised.

    Returns used/total/free in bytes, percent used, and the per-section
    sizes (cloud / inbox / rubbish) when present.
    """
    match = USED_RE.search(text or "")
    if not match:
        return None
    used_value, used_unit, percent, total_value, total_unit = match.groups()
    used = parse_size(used_value, used_unit)
    total = parse_size(total_value, total_unit)
    sections = {}
    for line in (text or "").splitlines():
        section = SECTION_RE.match(line.strip())
        if section:
            name, value, unit, _files = section.groups()
            sections[name] = parse_size(value, unit)
    return {
        "used": used,
        "total": total,
        "free": max(total - used, 0),
        "percent": float(percent),
        "sections": sections,
    }


def format_size(size_bytes):
    size = float(size_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024:
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.2f} {unit}"
        size /= 1024
    return f"{size:.2f} PB"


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
    except Exception:
        return []
    return accounts


def analyze_account(account):
    email = account['Email'].strip()
    password = account['MEGA Password'].strip()
    try:
        with megacmd.session(email, password):
            result = megacmd.df()
    except megacmd.MegaCmdError as e:
        return {"email": email, "error": str(e)}
    if result.returncode != 0:
        return {"email": email, "error": megacmd.error_of(result)}
    parsed = parse_df(result.stdout)
    if parsed is None:
        return {"email": email, "error": "Could not parse 'mega-df' output",
                "raw": result.stdout}
    parsed["email"] = email
    parsed["purpose"] = account.get('Purpose', '-').strip() or '-'
    return parsed


def show_results(results):
    ok = [r for r in results if "error" not in r]
    errors = [r for r in results if "error" in r]

    if RICH_AVAILABLE:
        table = Table(title="Storage per Account", box=box.ROUNDED)
        table.add_column("Account", style="cyan")
        table.add_column("Used", style="white", justify="right")
        table.add_column("Total", style="white", justify="right")
        table.add_column("Free", style="green", justify="right")
        table.add_column("Used %", style="yellow", justify="right")
        for row in ok:
            table.add_row(
                row["email"],
                format_size(row["used"]),
                format_size(row["total"]),
                format_size(row["free"]),
                f"{row['percent']:.1f}%",
            )
        if ok:
            total_used = sum(r["used"] for r in ok)
            total_cap = sum(r["total"] for r in ok)
            total_free = sum(r["free"] for r in ok)
            pct = (total_used / total_cap * 100) if total_cap else 0
            table.add_row(
                "[bold]TOTAL[/bold]",
                f"[bold]{format_size(total_used)}[/bold]",
                f"[bold]{format_size(total_cap)}[/bold]",
                f"[bold]{format_size(total_free)}[/bold]",
                f"[bold]{pct:.1f}%[/bold]",
            )
        console.print()
        console.print(table)
        console.print()
    else:
        print("\nStorage per Account")
        for row in ok:
            print(f"{row['email']:35} used {format_size(row['used']):>10} / "
                  f"{format_size(row['total']):>10}  free {format_size(row['free']):>10}  "
                  f"{row['percent']:.1f}%")
        if ok:
            total_used = sum(r["used"] for r in ok)
            total_cap = sum(r["total"] for r in ok)
            total_free = sum(r["free"] for r in ok)
            pct = (total_used / total_cap * 100) if total_cap else 0
            print(f"{'TOTAL':35} used {format_size(total_used):>10} / "
                  f"{format_size(total_cap):>10}  free {format_size(total_free):>10}  "
                  f"{pct:.1f}%")

    for row in errors:
        print(f"> [{row['email']}]: ERROR - {row['error']}", file=sys.stderr)
        if "raw" in row:
            print(row["raw"], file=sys.stderr)


def main():
    accounts = load_accounts()
    if not accounts:
        print("No accounts found! Please create accounts first.", file=sys.stderr)
        return 1
    print(f"Checking storage for {len(accounts)} account(s)...")
    results = []
    for account in accounts:
        email = account.get('Email', '').strip()
        print(f"> [{email}]: checking...", flush=True)
        results.append(analyze_account(account))
    show_results(results)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        sys.exit(1)
