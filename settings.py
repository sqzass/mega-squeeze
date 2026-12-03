import json
import os

SETTINGS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "settings.json")

CONFIRM_MODES = ("2-step", "1-step", "off")

DEFAULTS = {
    "confirm_delete": "2-step",
    "confirm_destructive": "1-step",
    "gen_number": 3,
    "gen_threads_enabled": False,
    "gen_threads": 2,
    "gen_preset_enabled": False,
    "gen_preset_file": "preset_emails.txt",
    "download_dir": "downloads",
    "max_cat_kb": 200,
}


def load_settings():
    settings = dict(DEFAULTS)
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            stored = json.load(f)
    except (OSError, ValueError):
        return settings
    if not isinstance(stored, dict):
        return settings
    for key, value in stored.items():
        if key in DEFAULTS:
            settings[key] = value
    for key in ("confirm_delete", "confirm_destructive"):
        if settings[key] not in CONFIRM_MODES:
            settings[key] = DEFAULTS[key]
    return settings


def save_settings(settings):
    clean = {key: settings.get(key, DEFAULTS[key]) for key in DEFAULTS}
    with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
        json.dump(clean, f, indent=2)
        f.write("\n")
    return clean


def confirm_mode(settings, kind):
    mode = settings.get("confirm_delete" if kind == "delete" else "confirm_destructive")
    return mode if mode in CONFIRM_MODES else DEFAULTS["confirm_delete" if kind == "delete" else "confirm_destructive"]


def ask_confirm(question, kind="delete", input_fn=input, print_fn=print):
    """Terminal version of the confirm flow, for the classic scripts.

    2-step: yes/no, then type CONFIRM. 1-step: yes/no only.
    off: no prompt at all. Returns True if the action may go ahead.
    """
    settings = load_settings()
    mode = confirm_mode(settings, kind)
    if mode == "off":
        return True
    answer = input_fn(f"{question} [y/N]: ").strip().lower()
    if answer not in ("y", "yes"):
        return False
    if mode == "2-step":
        typed = input_fn("Type CONFIRM to go ahead: ").strip()
        if typed != "CONFIRM":
            print_fn("Not confirmed -- nothing was done.")
            return False
    return True
