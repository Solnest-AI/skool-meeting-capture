#!/usr/bin/env python3
"""Meeting Capture: pulls new Plaud and Zoom recordings into a folder you pick.

Run it with the Python that `bash scripts/ensure_env.sh` prints:

    capture.py doctor                 look at this computer, change nothing
    capture.py find-folders           list Obsidian vaults found here (a good place for notes)
    capture.py configure --folder P   pick the notes folder (and --sources, --interval)
    capture.py install-plaud-cli      install Plaud's own command line tool from npm
    capture.py plaud-login            sign in to Plaud (opens the browser, one click)
    capture.py check                  read-only test of every source that is turned on
    capture.py run                    one pass: pull everything new (what the schedule runs)
    capture.py run --dry-run          say what would be written, write nothing
    capture.py status                 when it last ran and what happened
    capture.py save --source S --title T --date D   save one note from text on stdin

Exit codes: 0 ok, 2 needs the person to do one thing (it is printed), 1 failed.

Standard library only.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "engine"))
import settings  # noqa: E402

STATUS_PATH = settings.LOG_DIR / "status.json"
PROBLEM_NOTE = "Meeting Capture needs attention.md"
FAILS_BEFORE_NOTE = 3        # a short internet drop should not leave a note behind
NEEDS_HUMAN = 2
LOGIN_TIMEOUT = 330

# macOS protects these. A background job can only write there with Full Disk Access.
PROTECTED = ("Documents", "Desktop", "Downloads")


def ok(m):
    print(f"  OK    {m}")


def bad(m):
    print(f"  FAIL  {m}")


def note(m):
    print(f"  NOTE  {m}")


def _engine(source):
    if source == "plaud":
        import plaud_sync
        return plaud_sync, plaud_sync.SyncError
    import zoom_sync
    return zoom_sync, zoom_sync.ZoomError


def _run(cmd, timeout=600):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                          encoding="utf-8", errors="replace")


# ---------------------------------------------------------------- status


def load_status() -> dict:
    try:
        return json.loads(STATUS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_status(status: dict) -> None:
    STATUS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATUS_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(status, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, STATUS_PATH)


def update_problem_note(cfg: dict, status: dict) -> None:
    """Leave one plain note in the member's folder while a source keeps failing.

    A background job that dies quietly is worse than no job: the folder just
    stops filling up and nobody knows. The note goes where they already look,
    and it is removed again on the first good run.
    """
    path = settings.root_folder(cfg) / PROBLEM_NOTE
    failing = {s: v for s, v in (status.get("sources") or {}).items()
               if s in cfg["sources"] and int(v.get("fails") or 0) >= FAILS_BEFORE_NOTE}
    try:
        if not failing:
            path.unlink(missing_ok=True)
            return
        lines = ["# Meeting Capture needs attention", "",
                 "New recordings are not arriving from the sources below. This note removes "
                 "itself after the next good run.", ""]
        for s, v in failing.items():
            lines += [f"## {s.title()}", "", f"- Failing since: {v.get('failing_since', 'unknown')}",
                      f"- Last good run: {v.get('last_ok') or 'never'}",
                      f"- What it said: {str(v.get('last_error') or '').splitlines()[0][:300]}", ""]
        lines += ["Open Claude Code and say: **check meeting capture**", ""]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines), encoding="utf-8")
    except OSError:
        pass


# ---------------------------------------------------------------- discovery


def find_vaults():
    """An Obsidian vault is any folder that holds a `.obsidian` folder."""
    home = Path.home()
    roots = [home]
    icloud = home / "Library/Mobile Documents/iCloud~md~obsidian/Documents"
    if icloud.exists():
        roots.append(icloud)
    skip = {"Library", "node_modules", ".Trash", ".git", "Applications",
            ".npm", ".cache", "Pictures", "Music", "Movies", "AppData"}
    found, seen = [], set()
    for root in roots:
        # bounded walk: vaults live near the top, and an unbounded scan of a
        # home folder is slow enough to look hung
        for depth in range(1, 5):
            try:
                for p in root.glob("/".join(["*"] * depth) + "/.obsidian"):
                    v = p.parent.resolve()
                    if v in seen or (root == home and any(part in skip for part in v.relative_to(home).parts)):
                        continue
                    seen.add(v)
                    found.append(v)
            except (PermissionError, OSError, ValueError):
                continue
    return found


def notes_folder_in(vault: Path) -> Path:
    """Where notes go inside a vault. Prefer an inbox the vault already has."""
    for candidate in ("00-Inbox", "Inbox", "00 Inbox"):
        if (vault / candidate).is_dir():
            return vault / candidate / "Meetings"
    return vault / "Meetings"


def is_protected(p: Path) -> bool:
    if sys.platform != "darwin":
        return False
    p = p.expanduser().resolve()
    return any(str(p).startswith(str((Path.home() / d).resolve()) + os.sep) or p == (Path.home() / d).resolve()
               for d in PROTECTED)


def plaud_signed_in() -> bool:
    exe = shutil.which("plaud")
    if not exe:
        return False
    try:
        return _run([exe, "me"], timeout=120).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


# ---------------------------------------------------------------- commands


def cmd_doctor(args):
    print("\nMeeting Capture: this computer\n")
    rc = 0
    ok(f"Python {sys.version.split()[0]}")

    node = shutil.which("node")
    if not node:
        note("Node.js not found. Plaud needs Node.js 20 or newer (https://nodejs.org). Zoom does not need it.")
    else:
        v = _run([node, "-p", "process.versions.node.split('.')[0]"]).stdout.strip()
        if v.isdigit() and int(v) >= 20:
            ok(f"Node.js {_run([node, '--version']).stdout.strip()}")
        else:
            note(f"Node.js is too old (version {v}). Plaud needs 20 or newer.")

    if shutil.which("plaud"):
        ok("Plaud command line tool installed")
        signed = plaud_signed_in()
        (ok if signed else note)("Plaud sign-in: " + ("done" if signed else "not yet"))
    else:
        note("Plaud command line tool not installed yet (setup installs it)")

    missing = settings.zoom_keys_missing()
    if not missing:
        ok("Zoom keys: all three are in .env")
    elif len(missing) == len(settings.ZOOM_KEYS):
        note("Zoom keys: none in .env yet")
    else:
        note("Zoom keys: still empty in .env: " + ", ".join(missing))

    try:
        cfg = settings.load(required=False)
    except settings.SettingsError as e:
        cfg = None
        bad(str(e))
        rc = 1
    if cfg:
        ok(f"notes folder: {settings.root_folder(cfg)}  (sources: {', '.join(cfg['sources']) or 'none'})")
    elif rc == 0:
        note("no notes folder picked yet")
    print()
    return rc


def cmd_find_folders(args):
    vaults = find_vaults()
    if not vaults:
        print("No Obsidian vault found on this computer. Any folder works: for example ~/Meetings.")
        return 0
    print("\nObsidian vaults found:\n")
    for i, v in enumerate(vaults, 1):
        print(f"  {i}. {v}")
        print(f"     notes would go to: {notes_folder_in(v)}")
    print()
    return 0


def cmd_configure(args):
    print("\nSetting the notes folder\n")
    cfg = None
    with contextlib.suppress(settings.SettingsError):
        cfg = settings.load(required=False)
    cfg = cfg or {}
    if args.folder:
        cfg["folder"] = str(Path(os.path.expanduser(args.folder)).resolve())
    if not cfg.get("folder"):
        bad("no folder given. Use --folder \"/path/to/your/folder\"")
        return 1
    if args.sources is not None:
        wanted = [s.strip().lower() for s in args.sources.split(",") if s.strip()]
        unknown = [s for s in wanted if s not in settings.SOURCES]
        if unknown:
            bad(f"unknown source: {', '.join(unknown)}. Use plaud, zoom or both.")
            return 1
        cfg["sources"] = wanted
    if not isinstance(cfg.get("sources"), list):
        cfg["sources"] = list(settings.SOURCES)
    if args.interval:
        cfg["intervalMinutes"] = max(5, min(1440, args.interval))
    cfg.setdefault("intervalMinutes", settings.DEFAULT_INTERVAL_MINUTES)
    if args.zoom_days:
        cfg["zoomDays"] = max(1, args.zoom_days)
    cfg.setdefault("zoomDays", settings.DEFAULT_ZOOM_DAYS)

    root = settings.root_folder(cfg)
    try:
        root.mkdir(parents=True, exist_ok=True)
        probe = root / ".meeting-capture-write-test"
        probe.write_text("x", encoding="utf-8")
        probe.unlink()
    except OSError as e:
        bad(f"cannot write to {root}: {e}")
        return 1
    ok(f"notes folder ready: {root}")
    for s in cfg["sources"]:
        ok(f"{s.title()} notes go to: {settings.writable_folder(cfg, s)}")
    settings.save(cfg)
    ok(f"saved settings.json (checks every {settings.interval_minutes(cfg)} minutes once the schedule is on)")
    if is_protected(root):
        note("this folder is inside Documents, Desktop or Downloads. On a Mac the background job")
        note("needs Full Disk Access to write there. `scripts/schedule.py install` tests it for real.")
    print()
    return 0


def cmd_install_plaud_cli(args):
    print("\nInstalling Plaud's command line tool\n")
    if shutil.which("plaud"):
        ok("already installed")
        return 0
    npm = shutil.which("npm")
    if not npm:
        bad("npm not found. Install Node.js 20 or newer from https://nodejs.org, then run this again.")
        return NEEDS_HUMAN
    r = _run([npm, "install", "-g", "@plaud-ai/cli"], timeout=900)
    if r.returncode != 0 or not shutil.which("plaud"):
        bad("npm could not install it:\n" + (r.stderr or r.stdout)[-600:])
        return 1
    ok("installed @plaud-ai/cli")
    return 0


def cmd_plaud_login(args):
    """Plaud's own sign-in. It opens the browser and waits for the click on Allow."""
    print("\nSigning in to Plaud\n")
    exe = shutil.which("plaud")
    if not exe:
        bad("Plaud's command line tool is not installed. Run: capture.py install-plaud-cli")
        return 1
    if not args.force and plaud_signed_in():
        ok("already signed in")
        return 0
    print("  Your browser is opening. Sign in to Plaud if asked, then click Allow.")
    print(f"  Waiting up to {LOGIN_TIMEOUT // 60} minutes...\n", flush=True)
    try:
        subprocess.run([exe, "login"], timeout=LOGIN_TIMEOUT, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        bad("nobody clicked Allow in time. Run this again when you are at the browser.")
        return NEEDS_HUMAN
    except OSError as e:
        bad(f"could not start the Plaud sign-in: {e}")
        return 1
    if plaud_signed_in():
        ok("signed in")
        return 0
    bad("the sign-in did not finish. Run this again and click Allow in the browser.")
    return NEEDS_HUMAN


def _sources(cfg, only):
    if only:
        return [only]
    return list(cfg["sources"])


def cmd_check(args):
    print("\nChecking each source (read only)\n")
    try:
        cfg = settings.load()
    except settings.SettingsError as e:
        bad(str(e))
        return 1
    rc = 0
    for source in _sources(cfg, args.only):
        mod, err = _engine(source)
        try:
            if source == "plaud":
                cfg["_vaults"] = [settings.writable_folder(cfg, "plaud")]
            mod.check(cfg)
            ok(f"{source.title()} works")
        except (err, settings.SettingsError) as e:
            bad(f"{source.title()}: {e}")
            rc = 1
        except Exception as e:  # noqa: BLE001
            bad(f"{source.title()}: {type(e).__name__}: {e}")
            rc = 1
    if not _sources(cfg, args.only):
        note("no source is turned on. Run: capture.py configure --sources plaud,zoom")
    print()
    return rc


def cmd_run(args):
    try:
        cfg = settings.load()
    except settings.SettingsError as e:
        print(f"ERROR: {e}")
        return 1
    status = load_status()
    per = status.setdefault("sources", {})
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    rc = 0
    for source in _sources(cfg, args.only):
        mod, err = _engine(source)
        entry = per.setdefault(source, {})
        try:
            if source == "plaud":
                cfg["_vaults"] = [settings.writable_folder(cfg, "plaud")]
                result = mod.sync(cfg, full=args.full, limit=args.limit, dry_run=args.dry_run)
            else:
                result = mod.sync(cfg, days=args.days, limit=args.limit, dry_run=args.dry_run)
            mod.log(f"Done ({source}). " + " ".join(f"{k}={v}" for k, v in result.items() if k != "dry_run"))
            failed = bool(result.get("errors"))
            message = f"{result.get('errors')} recording(s) could not be saved (see logs/{source}.log)"
        except (err, settings.SettingsError) as e:
            mod.log(f"ERROR ({source}): {e}")
            failed, message, result = True, str(e), {}
        except Exception as e:  # noqa: BLE001
            mod.log(f"ERROR ({source}): {type(e).__name__}: {e}")
            failed, message, result = True, f"{type(e).__name__}: {e}", {}
        if args.dry_run:
            rc = rc or int(failed)
            continue
        entry["last_run"] = now
        entry["last_result"] = {k: v for k, v in result.items() if k != "dry_run"}
        if failed:
            rc = 1
            entry["fails"] = int(entry.get("fails") or 0) + 1
            entry.setdefault("failing_since", now)
            entry["last_error"] = message
        else:
            entry.update({"fails": 0, "last_ok": now, "last_error": ""})
            entry.pop("failing_since", None)
    if not args.dry_run:
        status["last_run"] = now
        save_status(status)
        update_problem_note(cfg, status)
    return rc


def cmd_status(args):
    print("\nMeeting Capture\n")
    try:
        cfg = settings.load()
    except settings.SettingsError as e:
        bad(str(e))
        return 1
    print(f"  Folder   {settings.root_folder(cfg)}")
    print(f"  Sources  {', '.join(cfg['sources']) or 'none'}   (every {settings.interval_minutes(cfg)} min when scheduled)")
    status = load_status()
    rc = 0
    for source in cfg["sources"]:
        v = (status.get("sources") or {}).get(source) or {}
        folder = settings.folder_for(cfg, source)
        count = len(list(folder.glob("*.md"))) if folder.is_dir() else 0
        if not v:
            note(f"{source.title()}: has not run yet  ({count} notes in {folder})")
            continue
        if int(v.get("fails") or 0):
            rc = 1
            bad(f"{source.title()}: failing since {v.get('failing_since')} ({v.get('fails')} run(s)). "
                f"{str(v.get('last_error') or '').splitlines()[0][:200]}")
        else:
            ok(f"{source.title()}: last good run {v.get('last_ok')}  {v.get('last_result') or ''}")
        print(f"        {count} notes in {folder}")
    last = status.get("last_run")
    if last:
        with contextlib.suppress(ValueError):
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(last)).total_seconds() / 60
            stale = age > 3 * settings.interval_minutes(cfg) + 5
            (note if stale else ok)(f"last pass {age:.0f} min ago" + ("  (is the schedule on? scripts/schedule.py status)" if stale else ""))
    print()
    return rc


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:80] or "recording"


def cmd_save(args):
    """Save one note from text Claude already has (read through a connection in chat).

    This is how a recorder with no background pull here still lands in the same
    folder: Claude reads the transcript with the member's own connection, then
    pipes it in. Deduped by --id, so saving the same meeting twice is harmless.
    """
    try:
        cfg = settings.load()
    except settings.SettingsError as e:
        bad(str(e))
        return 1
    source = slug(args.source)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", args.date or ""):
        bad("--date must look like 2026-01-31")
        return 1
    body = Path(args.file).read_text(encoding="utf-8") if args.file else sys.stdin.read()
    if not body.strip():
        bad("nothing to save: the text was empty")
        return 1
    try:
        folder = settings.writable_folder(cfg, source)
    except settings.SettingsError as e:
        bad(str(e))
        return 1
    capture_id = args.id or f"{args.date}-{slug(args.title)}"
    for existing in folder.glob("*.md"):
        with contextlib.suppress(OSError):
            head = existing.read_text(encoding="utf-8", errors="ignore")[:800]
            if re.search(rf"^capture_id:\s*{re.escape(capture_id)}\s*$", head, re.MULTILINE) and not args.replace:
                ok(f"already saved: {existing}")
                return 0
    title = args.title.replace("\\", "\\\\").replace('"', '\\"')
    path = folder / f"{source}-{args.date}-{slug(args.title)}.md"
    md = (f'---\nsource: {source}\ntype: recording\ncapture_id: {capture_id}\ntitle: "{title}"\n'
          f"date: {args.date}\n---\n\n# {args.date} {args.title}\n\n{body.strip()}\n")
    tmp = path.with_suffix(".md.tmp")
    tmp.write_text(md, encoding="utf-8")
    tmp.replace(path)
    ok(f"saved: {path}")
    return 0


def cmd_probe_write(args):
    """Write and delete one file in each notes folder. No network, no sign-in.

    The schedule runs this as a background job to test macOS Full Disk Access:
    os.access() can say writable while the real open() is still blocked.
    """
    try:
        cfg = settings.load()
        for source in cfg["sources"] or ["plaud"]:
            folder = settings.writable_folder(cfg, source)
            probe = folder / ".meeting-capture-probe"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            print(f"OK  probe: wrote and removed a file in {folder}")
    except (settings.SettingsError, OSError) as e:
        print(f"FAIL probe: {e}")
        return 1
    return 0


def main():
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError, ValueError):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Pull new Plaud and Zoom recordings into a folder you pick.")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("doctor")
    sub.add_parser("find-folders")
    c = sub.add_parser("configure")
    c.add_argument("--folder", help="the folder your meeting notes go in")
    c.add_argument("--sources", help="plaud, zoom, or plaud,zoom")
    c.add_argument("--interval", type=int, help="minutes between checks (default 15)")
    c.add_argument("--zoom-days", type=int, help="how many days back Zoom looks each run (default 30)")
    sub.add_parser("install-plaud-cli")
    s = sub.add_parser("plaud-login")
    s.add_argument("--force", action="store_true", help="sign in again even if already signed in")
    for name in ("check", "run"):
        s = sub.add_parser(name)
        s.add_argument("--only", choices=settings.SOURCES, help="just this source")
        if name == "run":
            s.add_argument("--dry-run", action="store_true", help="say what would be written, write nothing")
            s.add_argument("--limit", type=int, help="at most N new recordings per source (a first test)")
            s.add_argument("--full", action="store_true", help="Plaud: walk the whole library again")
            s.add_argument("--days", type=int, help="Zoom: look this many days back (for older meetings)")
    sub.add_parser("status")
    s = sub.add_parser("save")
    s.add_argument("--source", required=True, help="where it came from, for example zoom or fireflies")
    s.add_argument("--title", required=True)
    s.add_argument("--date", required=True, help="the meeting date, like 2026-01-31")
    s.add_argument("--id", help="the recorder's own id for this meeting (stops duplicates)")
    s.add_argument("--file", help="read the text from this file instead of stdin")
    s.add_argument("--replace", action="store_true", help="write again even if this id is already saved")
    sub.add_parser("probe-write")
    args = ap.parse_args()

    fns = {"doctor": cmd_doctor, "find-folders": cmd_find_folders, "configure": cmd_configure,
           "install-plaud-cli": cmd_install_plaud_cli, "plaud-login": cmd_plaud_login, "check": cmd_check,
           "run": cmd_run, "status": cmd_status, "save": cmd_save, "probe-write": cmd_probe_write}
    if not args.cmd:
        ap.print_help()
        return 1
    try:
        return fns[args.cmd](args)
    except KeyboardInterrupt:
        print("\nInterrupted.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
