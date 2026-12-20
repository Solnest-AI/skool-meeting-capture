#!/usr/bin/env python3
"""Pull new recordings by itself every few minutes, or stop.

    "$PY" scripts/schedule.py install   start the schedule (safe to run again)
    "$PY" scripts/schedule.py remove    stop it and remove it
    "$PY" scripts/schedule.py status    say what is scheduled

How often comes from settings.json (intervalMinutes, default 15). After
changing it, run `install` again.

Mac: one launchd agent in ~/Library/LaunchAgents. It runs while you are logged
in. `install` then proves the background job can really write to your notes
folder, because macOS blocks background jobs from Documents, Desktop and
Downloads unless the Python has Full Disk Access.
Windows: one Task Scheduler task for your user. Linux: prints the crontab line.

The job only runs this folder's own `capture.py run`. Because it runs the file
by its path, it always runs the newest installed version after an update.
Standard library only. MEETING_CAPTURE_LABEL changes the job name and --no-load
writes the files without starting them (both for tests).
"""
from __future__ import annotations

import argparse
import os
import plistlib
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "engine"))
import settings  # noqa: E402

LABEL = os.environ.get("MEETING_CAPTURE_LABEL") or "com.solnest.meeting-capture"
TASK_NAME = "Solnest Meeting Capture"
SCRIPT = ROOT / "capture.py"


def _minutes() -> int:
    try:
        return settings.interval_minutes(settings.load())
    except settings.SettingsError as e:
        raise SystemExit(f"[schedule] {e}")


def _python() -> Path:
    for rel in (".venv/bin/python", ".venv/Scripts/python.exe"):
        if (ROOT / rel).is_file():
            return ROOT / rel
    raise SystemExit("[schedule] no .venv in this folder yet. Run: bash scripts/ensure_env.sh")


def _path_env() -> str:
    """Where the job finds `plaud` and `node`: where they are right now, then the usual places."""
    dirs = []
    for exe in ("plaud", "node"):
        found = shutil.which(exe)
        if found:
            dirs.append(str(Path(found).parent))
    dirs += ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"]
    return ":".join(dict.fromkeys(dirs))


# ── macOS ──────────────────────────────────────────────────────────────
def _plist(label: str = LABEL) -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{label}.plist"


def _launchctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True)


def mac_install(load: bool) -> int:
    minutes, py = _minutes(), _python()
    (ROOT / "logs").mkdir(exist_ok=True)
    plist = _plist()
    plist.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "Label": LABEL,
        "ProgramArguments": [str(py), "-u", str(SCRIPT), "run"],
        "WorkingDirectory": str(ROOT),
        "RunAtLoad": True,
        "StartInterval": minutes * 60,
        "EnvironmentVariables": {"PATH": _path_env(), "HOME": str(Path.home())},
        "ProcessType": "Background",
        "StandardOutPath": str(ROOT / "logs" / "launchd-stdout.log"),
        "StandardErrorPath": str(ROOT / "logs" / "launchd-stderr.log"),
    }
    with plist.open("wb") as f:
        plistlib.dump(data, f)
    if not load:
        print(f"[schedule] every {minutes} minutes (written, not started)")
        return 0
    target = f"gui/{os.getuid()}"
    _launchctl("bootout", f"{target}/{LABEL}")
    if _launchctl("bootstrap", target, str(plist)).returncode != 0:
        raise SystemExit(f"[schedule] macOS would not load {plist.name}. Nothing is scheduled.")
    _launchctl("enable", f"{target}/{LABEL}")
    print(f"[schedule] on: pulls new recordings every {minutes} minutes while you are logged in")
    return mac_probe(py)


def mac_probe(py: Path, wait: int = 30) -> int:
    """Test, from a real background job, whether the notes folder is writable.

    Writing fine from this shell proves nothing: macOS grants differ between a
    window you opened and a launchd job. So run a throwaway one-shot agent that
    only writes and deletes one file, and wait for it to say so.

    Only the job's own "OK  probe" line counts as a pass. A blocked job does
    not fail cleanly: it hangs behind a macOS permission prompt, and launchd
    reports exit status 0 for a job that has not exited yet. Reading that
    status would call a blocked job a success.
    """
    target = f"gui/{os.getuid()}"
    label = f"{LABEL}-probe"
    plist = _plist(label)
    out = ROOT / "logs" / "probe.log"
    out.unlink(missing_ok=True)
    with plist.open("wb") as f:
        plistlib.dump({"Label": label, "ProgramArguments": [str(py), str(SCRIPT), "probe-write"],
                       "WorkingDirectory": str(ROOT), "RunAtLoad": True,
                       "EnvironmentVariables": {"HOME": str(Path.home())},
                       "StandardOutPath": str(out), "StandardErrorPath": str(out)}, f)
    try:
        _launchctl("bootout", f"{target}/{label}")
        if _launchctl("bootstrap", target, str(plist)).returncode != 0:
            print("[schedule] NOT TESTED: macOS would not start the write test, so it is not known whether")
            print("[schedule] the background job can write to your notes folder. Check `capture.py status` in 20 minutes.")
            return 0
        text, deadline = "", time.time() + wait
        while time.time() < deadline:
            try:
                text = out.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                text = ""
            if "OK  probe" in text or "FAIL probe" in text or "Traceback" in text:
                break
            time.sleep(1)
        if "OK  probe" in text and "FAIL probe" not in text:
            print("[schedule] the background job can write to your notes folder")
            return 0
        print("[schedule] PROBLEM: the background job could not write to your notes folder.")
        if text.strip():
            print(f"[schedule] It said: {text.strip()[-300:]}")
        else:
            print(f"[schedule] It gave no answer in {wait} seconds. macOS is blocking it, or is showing a")
            print("[schedule] permission question on screen. If you see one, click Allow and run this install again.")
        print("[schedule] Easiest fix: pick a notes folder outside Documents, Desktop and Downloads:")
        print('[schedule]   capture.py configure --folder "~/Meetings"   then run this install again')
        print("[schedule] Or give this Python Full Disk Access in System Settings (Privacy & Security),")
        print(f"[schedule] then run this install again. The Python is: {os.path.realpath(py)}")
        return 2
    finally:
        _launchctl("bootout", f"{target}/{label}")
        plist.unlink(missing_ok=True)


def mac_remove() -> None:
    _launchctl("bootout", f"gui/{os.getuid()}/{LABEL}")
    _plist().unlink(missing_ok=True)
    print("[schedule] stopped and removed")


def mac_status() -> int:
    if not _plist().is_file():
        print("[schedule] not scheduled")
        return 1
    with _plist().open("rb") as f:
        data = plistlib.load(f)
    loaded = _launchctl("print", f"gui/{os.getuid()}/{LABEL}").returncode == 0
    here = data.get("WorkingDirectory") == str(ROOT)
    print(f"[schedule] every {int(data.get('StartInterval', 0)) // 60} minutes"
          + ("" if loaded else " (NOT loaded: run install again)")
          + ("" if here else f" (points at another folder: {data.get('WorkingDirectory')})"))
    return 0 if loaded and here else 1


# ── Windows ────────────────────────────────────────────────────────────
def win_command(py: Path) -> list[str]:
    pyw = py.with_name("pythonw.exe")       # no console window flashing up
    exe = pyw if pyw.is_file() else py
    return ["schtasks", "/Create", "/F", "/SC", "MINUTE", "/MO", str(_minutes()), "/TN", TASK_NAME,
            "/TR", f'"{exe}" "{SCRIPT}" run']


def win_install(load: bool) -> int:
    cmd = win_command(_python())
    if load:
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            raise SystemExit(f"[schedule] Windows would not create the task: {(r.stderr or r.stdout).strip()[:300]}")
    print(f"[schedule] on: pulls new recordings every {_minutes()} minutes" + ("" if load else " (not created)"))
    return 0


def win_remove() -> None:
    subprocess.run(["schtasks", "/Delete", "/F", "/TN", TASK_NAME], capture_output=True, text=True)
    print("[schedule] stopped and removed")


def win_status() -> int:
    r = subprocess.run(["schtasks", "/Query", "/TN", TASK_NAME], capture_output=True, text=True)
    print("[schedule] scheduled" if r.returncode == 0 else "[schedule] not scheduled")
    return 0 if r.returncode == 0 else 1


# ── anything else ──────────────────────────────────────────────────────
def other(_load: bool = True) -> int:
    print("[schedule] This computer is not a Mac or Windows. Add this line to your crontab (crontab -e):")
    print(f'*/{_minutes()} * * * * cd "{ROOT}" && "{_python()}" capture.py run >> logs/cron.log 2>&1')
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Schedule Meeting Capture.")
    ap.add_argument("action", choices=["install", "remove", "status"])
    ap.add_argument("--no-load", action="store_true", help="write the job files only (tests)")
    args = ap.parse_args()
    mac, win = sys.platform == "darwin", os.name == "nt"
    if args.action == "install":
        return (mac_install if mac else win_install if win else other)(not args.no_load)
    if args.action == "remove":
        (mac_remove if mac else win_remove if win else lambda: print("[schedule] remove the line from your crontab"))()
        return 0
    return mac_status() if mac else win_status() if win else 1


if __name__ == "__main__":
    raise SystemExit(main())
