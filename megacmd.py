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

_lock = threading.RLock()


class MegaCmdError(RuntimeError):
    pass


def _install_hint():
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
    return (
        "Install MEGAcmd from https://mega.nz/cmd "
        "(Linux: add the MEGA repo for your distro and "
        "`sudo apt install megacmd`, or install the .deb; the "
        "scriptable commands mega-login, mega-logout, ... should then "
        "be on PATH in /usr/bin) or set MEGACMD to the full path of "
        "mega-exec."
    )


def _single_client_candidates():
    env = os.environ.get("MEGACMD")
    if env:
        path = Path(env).expanduser()
        if path.is_file():
            yield path
        elif path.is_dir():
            for name in ("MegaClient.exe", "mega-exec", "mega"):
                candidate = path / name
                if candidate.is_file():
                    yield candidate
        else:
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
    return shutil.which("mega-login") is not None


def _detect():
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
    kind, path = _detect()
    if kind == "single":
        return path
    for name in ("mega-exec", "mega-login"):
        found = shutil.which(name)
        if found:
            return found
    raise MegaCmdError("MEGAcmd client not found. " + _install_hint())


def _command_argv(args):
    kind, path = _detect()
    if kind == "single":
        return [path, *args]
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
    with _lock:
        logout()
        return login(email, password)


@contextmanager
def session(email, password):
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
    with _lock:
        logout()
        args = ["signup", email, password]
        if name:
            args.append(f"--name={name}")
        return run(*args)


def confirm(link, email, password):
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
    result = run("export", "-a", remote_path, "-f")
    if result.returncode == 0:
        match = LINK_RE.search(result.stdout or "")
        if match:
            return match.group(0)

    result = run("export", remote_path)
    if result.returncode == 0:
        match = LINK_RE.search(result.stdout or "")
        if match:
            return match.group(0)
    return None
