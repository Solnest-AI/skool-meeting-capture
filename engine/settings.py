"""Where Meeting Capture keeps the member's choices, and how the engines read them.

settings.json (in the tool folder, written by `capture.py configure`, never
touched by an update):

    {"folder": "~/Meetings", "sources": ["plaud", "zoom"], "intervalMinutes": 15, "zoomDays": 30}

Plaud notes go to <folder>/Plaud and Zoom notes to <folder>/Zoom. Optional
"plaudFolder" / "zoomFolder" send one source somewhere else.

.env (same folder, also never touched by an update) holds the three Zoom keys.
Plaud needs no key: its sign-in is kept by Plaud's own command line tool.

Standard library only. MEETING_CAPTURE_SETTINGS and MEETING_CAPTURE_ENV_FILE
point at other files (tests only).
"""
from __future__ import annotations

import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOG_DIR = ROOT / "logs"
SOURCES = ("plaud", "zoom")
SUBFOLDER = {"plaud": "Plaud", "zoom": "Zoom"}
ZOOM_KEYS = ("ZOOM_ACCOUNT_ID", "ZOOM_CLIENT_ID", "ZOOM_CLIENT_SECRET")
DEFAULT_INTERVAL_MINUTES = 15
DEFAULT_ZOOM_DAYS = 30


class SettingsError(Exception):
    """A settings problem, already worded for a person."""


def settings_path() -> Path:
    return Path(os.environ.get("MEETING_CAPTURE_SETTINGS") or (ROOT / "settings.json"))


def env_path() -> Path:
    return Path(os.environ.get("MEETING_CAPTURE_ENV_FILE") or (ROOT / ".env"))


def load(required: bool = True) -> dict | None:
    path = settings_path()
    if not path.is_file():
        if not required:
            return None
        raise SettingsError("No folder picked yet. Run: capture.py configure --folder \"/path/to/your/folder\"")
    try:
        cfg = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise SettingsError(f"{path.name} could not be read ({e}). Run `capture.py configure` again.")
    if not isinstance(cfg, dict) or not str(cfg.get("folder") or "").strip():
        raise SettingsError(f"{path.name} has no folder. Run `capture.py configure --folder ...` again.")
    wanted = cfg.get("sources")
    if not isinstance(wanted, list):        # never set: both. An empty list means none, on purpose.
        wanted = list(SOURCES)
    cfg["sources"] = [s for s in wanted if s in SOURCES]
    return cfg


def save(cfg: dict) -> None:
    path = settings_path()
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({k: v for k, v in cfg.items() if not k.startswith("_")}, indent=2) + "\n",
                   encoding="utf-8")
    os.replace(tmp, path)


def root_folder(cfg: dict) -> Path:
    return Path(os.path.expanduser(str(cfg["folder"])))


def folder_for(cfg: dict, source: str) -> Path:
    """The folder one source writes into."""
    own = cfg.get(f"{source}Folder")
    if own:
        return Path(os.path.expanduser(str(own)))
    return root_folder(cfg) / SUBFOLDER.get(source, source.title())


def writable_folder(cfg: dict, source: str) -> Path:
    """folder_for, made if missing, or a SettingsError that says what to do."""
    p = folder_for(cfg, source)
    try:
        p.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise SettingsError(f"Could not make the notes folder {p}: {e}")
    if not os.access(p, os.W_OK):
        raise SettingsError(
            f"The notes folder is not writable: {p}\n"
            "  On a Mac this is usually Full Disk Access for the background job.\n"
            "  Run: scripts/schedule.py install  (it tests this and prints the fix)."
        )
    return p


def interval_minutes(cfg: dict) -> int:
    try:
        return max(5, min(1440, int(cfg.get("intervalMinutes") or DEFAULT_INTERVAL_MINUTES)))
    except (TypeError, ValueError):
        return DEFAULT_INTERVAL_MINUTES


def load_env() -> dict:
    """KEY=value lines from .env. Missing file means no keys, not an error."""
    env = {}
    try:
        lines = env_path().read_text(encoding="utf-8").splitlines()
    except OSError:
        return env
    for raw in lines:
        raw = raw.strip()
        if not raw or raw.startswith("#") or "=" not in raw:
            continue
        k, v = raw.split("=", 1)
        env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def zoom_keys_missing() -> list[str]:
    env = load_env()
    return [k for k in ZOOM_KEYS if not env.get(k)]
