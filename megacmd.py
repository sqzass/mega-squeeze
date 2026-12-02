"""Thin wrapper around the MEGAcmd client used by the account scripts.

MEGAcmd keeps a single active session, so every account switch has to
log out first. Commands are validated by exit code: MEGAcmd happily prints
quota/progress banners on stderr even when the command succeeded.

Cross-platform notes
--------------------
MEGAcmd is *not* Windows-only, but the way you invoke it differs by OS:

* Windows -- a single client, ``MegaClient.exe`` (usually in
  ``%LOCALAPPDATA%\\MEGAcmd``), that takes the command as its first
  argument: ``MegaClient.exe login user@example.com password``.
* Linux / macOS -- scriptable commands, one executable per command,
  all prefixed with ``mega-`` and normally on ``PATH`` in ``/usr/bin``:
  ``mega-login``, ``mega-logout``, ``mega-whoami``, ``mega-put``, and so
  on. There is also ``mega-exec``, a single dispatcher that takes the
  command as its first argument (``mega-exec login ...``), which works
  the same way as ``MegaClient.exe`` on Windows.

This module detects which form is available at call time and hides the
difference, so the rest of the code just calls ``megacmd.login(...)``,
``megacmd.put(...)``, etc. on any OS. Nothing here assumes Windows or
Linux: detection is based on what is actually installed, not on
``os.name`` / ``sys.platform``.

Overrides (for unusual installs / testing):

* ``MEGACMD`` -- full path to a single-client executable
  (``MegaClient.exe`` on Windows, ``mega-exec`` on Linux/macOS), or a
  directory containing one. This is the old behaviour and still wins.
* ``MEGACMD_MODE`` -- ``single`` or ``scriptable``, to force one form
  instead of auto-detecting it.
"""

import os
import platform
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


def _install_hint():
    """OS-specific hint for the 'client not found' error."""
    system = platform.system()
    if system == "Windows":
        return (
            "Install MEGAcmd from https://mega.nz/cmd "
            "(MegaClient.exe is normally in %LOCALAPPDATA%\\MEGAcmd) "
            "or set MEGACMD to the full path of MegaClient.exe."
        )
    if system == "Darwin":
        return (
            "Install MEGAcmd from https://mega.nz/cmd, then add "
            "/Applications/MEGAcmd.app/Contents/MacOS to PATH "
            "or set MEGACMD to the full path of mega-exec."
        )
    # Linux (and anything else POSIX): the scriptable mega-* commands
    # are the normal install, e.g. `sudo apt install megacmd` after
    # adding the MEGA repo, or the .deb from https://mega.nz/cmd.
    return (
        "Install MEGAcmd from https://mega.nz/cmd "
        "(Linux: add the MEGA repo for your distro and "
        "`sudo apt install megacmd`, or install the .deb; the "
        "scriptable commands mega-login, mega-logout, ... should then "
        "be on PATH in /usr/bin) or set MEGACMD to the full path of "
        "mega-exec."
    )


def _single_client_candidates():
    """Yield paths of single-client executables, in priority order.

    A 'single client' takes the MEGAcmd command as its first argument,
    e.g. ``MegaClient.exe login ...`` / ``mega-exec login ...``.
    """
    env = os.environ.get("MEGACMD")
    if env:
        path = Path(env).expanduser()
        if path.is_file():
            yield path
        elif path.is_dir():
            # MEGACMD pointing at the install folder, not the binary.
            for name in ("MegaClient.exe", "mega-exec", "mega"):
                candidate = path / name
                if candidate.is_file():
                    yield candidate
        else:
            # Not a file or a directory (yet): still yield it so a
            # clear 'not found' error names what the user configured,
            # instead of silently falling through to another client.
            yield path

    local = os.environ.get("LOCALAPPDATA")
    if local:
        yield Path(local) / "MEGAcmd" / "MegaClient.exe"
    program_files = os.environ.get("ProgramFiles")
    if program_files:
        yield Path(program_files) / "MEGAcmd" / "MegaClient.exe"

    for name in ("MegaClient.exe", "mega-exec", "mega"):
        found = shutil.which(name)
        if found:
            yield Path(found)


def _find_single_client():
    for candidate in _single_client_candidates():
        if candidate.is_file():
            return str(candidate)
    return None


def _scriptable_available():
    """True if the per-command `mega-*` executables are on PATH."""
    return shutil.which("mega-login") is not None


def _detect():
    """Return (kind, path): kind is 'single' or 'scriptable'.

    'single' carries the executable path; 'scriptable' carries None
    because each command resolves to its own `mega-<command>` binary
    at call time. Detection runs on every call (it is cheap) so a
    client installed after import is picked up, and so tests can
    change PATH / env vars between calls.
    """
    forced = os.environ.get("MEGACMD_MODE", "").strip().lower()
    if forced not in ("", "single", "scriptable"):
        raise MegaCmdError(
            f"Invalid MEGACMD_MODE={forced!r}: expected 'single' or 'scriptable'."
        )

    if forced != "scriptable":
        single = _find_single_client()
        if single:
            return "single", single
        if forced == "single":
            raise MegaCmdError(
                "MEGAcmd client not found (MEGACMD_MODE=single). "
                + _install_hint()
            )

    if _scriptable_available():
        return "scriptable", None

    raise MegaCmdError("MEGAcmd client not found. " + _install_hint())


def client_path():
    """Path of the MEGAcmd client, for callers that need a path.

    In single-client mode this is the client executable itself. In
    scriptable mode there is no single executable, so this returns
    ``mega-exec`` when present, otherwise ``mega-login`` -- a real
    MEGAcmd binary on PATH, useful for existence checks and messages.
    Prefer :func:`run` for actually running commands.
    """
    kind, path = _detect()
    if kind == "single":
        return path
    for name in ("mega-exec", "mega-login"):
        found = shutil.which(name)
        if found:
            return found
    # _detect() already proved a scriptable command exists, so this
    # should be unreachable, but keep the error honest if it happens.
    raise MegaCmdError("MEGAcmd client not found. " + _install_hint())


def _command_argv(args):
    kind, path = _detect()
    if kind == "single":
        return [path, *args]
    # Scriptable mode: `run("login", email, pw)` -> `mega-login email pw`.
    command = args[0]
    exe = shutil.which(f"mega-{command}")
    if exe is None:
        raise MegaCmdError(
            f"MEGAcmd command 'mega-{command}' not found on PATH. "
            + _install_hint()
        )
    return [exe, *args[1:]]


def run(*args, timeout=DEFAULT_TIMEOUT):
    if not args:
        raise ValueError("megacmd.run() needs at least a command name")
    with _lock:
        return subprocess.run(
            _command_argv(args),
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


def ls(path="/", long_format=False):
    if long_format:
        return run("ls", "-l", path)
    return run("ls", path)


def df(human_readable=True):
    if human_readable:
        return run("df", "-h")
    return run("df")


def cat(remote_path):
    return run("cat", remote_path)


def get(remote_path, local_path):
    return run("get", remote_path, local_path)


def du(path="/"):
    return run("du", path)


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
