"""Thin wrapper around the MEGAcmd client used by the account scripts.

MEGAcmd keeps a single active session, so every account switch has to
log out first. Commands are validated by exit code: MEGAcmd happily prints
quota/progress banners on stderr even when the command succeeded.
"""

import os
import re
import shutil
import subprocess
import threading
from contextlib import contextmanager
from pathlib import Path

DEFAULT_TIMEOUT = 120
UPLOAD_TIMEOUT = 3600

LINK_RE = re.compile(r"https://mega\.nz/[^\s)\"'<>]+")

# MEGAcmd talks to a single shared client process, so concurrent commands
# from several threads would interleave. Serialise them.
_lock = threading.RLock()


class MegaCmdError(RuntimeError):
    pass


def _candidates():
    env = os.environ.get("MEGACMD")
    if env:
        yield Path(env)
    local = os.environ.get("LOCALAPPDATA")
    if local:
        yield Path(local) / "MEGAcmd" / "MegaClient.exe"
    program_files = os.environ.get("ProgramFiles")
    if program_files:
        yield Path(program_files) / "MEGAcmd" / "MegaClient.exe"
    for name in ("MegaClient.exe", "mega"):
        found = shutil.which(name)
        if found:
            yield Path(found)


def client_path():
    for candidate in _candidates():
        if candidate.is_file():
            return str(candidate)
    raise MegaCmdError(
        "MEGAcmd client not found. Install MEGAcmd or set the MEGACMD "
        "environment variable to the full path of MegaClient.exe."
    )


def run(*args, timeout=DEFAULT_TIMEOUT):
    with _lock:
        return subprocess.run(
            [client_path(), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )


def error_of(result):
    """Best-effort human readable error for a failed command."""
    for stream in (result.stderr, result.stdout):
        text = (stream or "").strip()
        if text:
            return "\n".join(line for line in text.splitlines() if "cmd ERR" in line or line.strip())[-500:]
    return f"exit code {result.returncode}"


def logout():
    return run("logout")


def login(email, password):
    return run("login", email, password)


def switch_account(email, password):
    """MEGAcmd holds one session, so log out before logging in as someone else."""
    with _lock:
        logout()
        return login(email, password)


@contextmanager
def session(email, password):
    """Log in as `email` for the duration of the block, then log out again."""
    with _lock:
        logout()
        result = login(email, password)
        if result.returncode != 0:
            raise MegaCmdError(f"Login failed for {email}: {error_of(result)}")
        try:
            yield result
        finally:
            logout()


def whoami():
    return run("whoami")


def current_account():
    result = whoami()
    if result.returncode != 0:
        return None
    match = re.search(r"Account e-mail:\s*(\S+)", result.stdout)
    return match.group(1) if match else None


def ls(path="/"):
    return run("ls", path)


def signup(email, password, name=None):
    # signup refuses to run while a session is active.
    with _lock:
        logout()
        args = ["signup", email, password]
        if name:
            args.append(f"--name={name}")
        return run(*args)


def confirm(link, email, password):
    # confirm only works for the logged out account, otherwise MEGAcmd
    # rejects it with "Access denied".
    with _lock:
        logout()
        return run("confirm", link, email, password)


def mkdir(remote_path):
    return run("mkdir", "-p", remote_path)


def put(local_path, remote_path, create_parents=True, timeout=UPLOAD_TIMEOUT):
    args = ["put"]
    if create_parents:
        args.append("-c")
    args += [local_path, remote_path]
    return run(*args, timeout=timeout)


def remove(remote_path):
    return run("rm", "-r", "-f", remote_path)


def ensure_export(remote_path):
    """Export a folder and return its public link (or None)."""
    result = run("export", "-a", remote_path, "-f")
    if result.returncode == 0:
        match = LINK_RE.search(result.stdout or "")
        if match:
            return match.group(0)

    # Already exported: ask MEGAcmd for the existing link instead.
    result = run("export", remote_path)
    if result.returncode == 0:
        match = LINK_RE.search(result.stdout or "")
        if match:
            return match.group(0)
    return None
