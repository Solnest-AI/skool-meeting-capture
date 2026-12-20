#!/usr/bin/env python3
"""
Plaud leg of Meeting Capture: mirrors a Plaud library into a folder as Markdown.

It talks to Plaud's *official* developer API (platform.plaud.ai) using the
sign-in kept by Plaud's own command line tool (`@plaud-ai/cli`, installed from
npm by setup, not shipped here). There is no token in this folder and nothing
to re-extract when it expires: the CLI owns auth and refreshes it, we just
borrow the current access token.

Auth model
----------
  1. `plaud login` (once, interactive) writes ~/.plaud/tokens.json
  2. Every run shells out to `plaud me`, which forces the CLI to refresh the
     access token if it is within 60s of expiry, then rewrites tokens.json
  3. We read the fresh access_token and call the documented REST endpoints

That keeps Plaud's OAuth client credentials entirely inside their own CLI —
we never embed or reimplement them.

Endpoints (from @plaud-ai/cli, base https://platform.plaud.ai/developer/api):
  GET /open/third-party/users/current
  GET /open/third-party/files/?page=N&page_size=M
  GET /open/third-party/files/{file_id}

Stdlib only. No pip install on the member's computer.
"""

import argparse
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

SCRIPT_DIR = Path(__file__).resolve().parent
PKG_DIR = SCRIPT_DIR.parent
sys.path.insert(0, str(SCRIPT_DIR))
import settings  # noqa: E402

LOG_PATH = PKG_DIR / "logs" / "plaud.log"
STATE_PATH = PKG_DIR / "logs" / "plaud-state.json"

API_BASE = (os.environ.get("PLAUD_API_BASE") or "https://platform.plaud.ai/developer/api").rstrip("/")  # override: tests only
TOKEN_FILE = Path.home() / ".plaud" / "tokens.json"

# A recording can exist with audio but no transcript for a long time. We write
# the note anyway (so it shows up in the vault) and re-check it later, giving up
# after this many attempts so a permanently-untranscribed file stops costing calls.
MAX_REHYDRATE_ATTEMPTS = 24

PAGE_SIZE = 100
MIN_PAGE_SIZE = 10   # API returns 422 below this
MAX_PAGES = 1000


# ---------------------------------------------------------------- logging


def log(msg):
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


class SyncError(Exception):
    """Fatal, with a message already phrased for a human."""


# ---------------------------------------------------------------- config


def load_config():
    """The member's settings, with the Plaud notes folder resolved and ready."""
    try:
        cfg = settings.load()
        cfg["_vaults"] = [settings.writable_folder(cfg, "plaud")]
    except settings.SettingsError as e:
        raise SyncError(str(e))
    return cfg


def load_state():
    try:
        with open(STATE_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"synced_ids": [], "last_run": None, "backfill_complete": False}


def save_state(state):
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_PATH.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)
    tmp.replace(STATE_PATH)


# ---------------------------------------------------------------- auth


def plaud_cli():
    """Locate the official CLI. Prefer a global install, fall back to npx.

    shutil.which gives the full path, which is what lets Windows run the
    `plaud.cmd` that npm installs there.
    """
    found = shutil.which("plaud")
    if found:
        try:
            r = subprocess.run([found, "version"], capture_output=True, timeout=60)
            if r.returncode == 0:
                return [found]
        except (OSError, subprocess.TimeoutExpired):
            pass
    # npx works but is slow; warn so the missing global install gets noticed.
    npx = shutil.which("npx")
    if npx:
        try:
            r = subprocess.run(
                [npx, "-y", "@plaud-ai/cli@latest", "version"], capture_output=True, timeout=300
            )
            if r.returncode == 0:
                log("  note: using npx fallback. `npm install -g @plaud-ai/cli` is much faster.")
                return [npx, "-y", "@plaud-ai/cli@latest"]
        except (OSError, subprocess.TimeoutExpired):
            pass
    raise SyncError(
        "Plaud's command line tool was not found.\n"
        "  Install Node.js 20 or newer, then: npm install -g @plaud-ai/cli"
    )


def ensure_token():
    """Force the CLI to refresh if needed, then read the current access token.

    `plaud me` calls getAccessToken() internally, which refreshes any token
    within 60s of expiry and rewrites ~/.plaud/tokens.json before returning.
    """
    cli = plaud_cli()
    try:
        r = subprocess.run(cli + ["me"], capture_output=True, text=True, timeout=180)
    except subprocess.TimeoutExpired:
        raise SyncError("Timed out running `plaud me`. Check network connectivity.")

    if r.returncode != 0:
        detail = (r.stderr or r.stdout or "").strip()[:400]
        raise SyncError(
            "Not authenticated with Plaud.\n"
            f"  `plaud me` exited {r.returncode}: {detail}\n"
            "  Fix: run `capture.py plaud-login` and click Allow in the browser."
        )

    if not TOKEN_FILE.exists():
        raise SyncError(f"{TOKEN_FILE} missing even though `plaud me` succeeded.")

    with open(TOKEN_FILE, encoding="utf-8") as f:
        tok = json.load(f)
    access = tok.get("access_token")
    if not access:
        raise SyncError(f"No access_token in {TOKEN_FILE}. Run `plaud login` again.")

    exp = tok.get("expires_at")
    if isinstance(exp, (int, float)) and exp:
        mins = (exp / 1000 - time.time()) / 60
        if mins < 0:
            raise SyncError("Access token is expired and refresh did not take. Run `plaud login`.")
    return access


# ---------------------------------------------------------------- api


def api_get(path, token, params=None, retries=3):
    url = f"{API_BASE}{path}"
    if params:
        url = f"{url}{'&' if '?' in path else '?'}{urlencode(params)}"
    req = Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "User-Agent": "solnest-meeting-capture/1.0",
        },
    )
    ctx = ssl.create_default_context()
    last = None
    for attempt in range(retries):
        try:
            with urlopen(req, timeout=60, context=ctx) as resp:
                return json.loads(resp.read())
        except HTTPError as e:
            if e.code in (401, 403):
                raise SyncError(
                    f"Plaud API returned {e.code}. The token was rejected.\n"
                    "  Fix: run `plaud login` to re-authorize."
                )
            if e.code == 429:
                wait = 30 * (attempt + 1)
                log(f"  rate limited, waiting {wait}s")
                time.sleep(wait)
                last = e
                continue
            if 500 <= e.code < 600:
                time.sleep(5 * (attempt + 1))
                last = e
                continue
            # Anything else is a request we got wrong. Surface the server's own
            # explanation rather than a traceback.
            try:
                body = " ".join(e.read().decode("utf-8", errors="ignore").split())[:200]
            except Exception:
                body = ""
            if body.lstrip().startswith("<"):
                body = "(the answer was a web page, not Plaud's API)"
            raise SyncError(f"Plaud API {e.code} on {path.split('?')[0]}\n  {body}")
        except URLError as e:
            time.sleep(5 * (attempt + 1))
            last = e
    raise SyncError(f"GET {path} failed after {retries} attempts: {last}")


def unwrap(payload, list_keys=("data", "items", "files", "data_file_list", "payload", "results")):
    """Plaud wraps list payloads inconsistently. Return the first list we find."""
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for k in list_keys:
            v = payload.get(k)
            if isinstance(v, list):
                return v
        for k in list_keys:
            v = payload.get(k)
            if isinstance(v, dict):
                inner = unwrap(v, list_keys)
                if inner:
                    return inner
    return []


def unwrap_obj(payload):
    if isinstance(payload, dict):
        for k in ("data", "payload", "result"):
            v = payload.get(k)
            if isinstance(v, dict):
                return v
    return payload if isinstance(payload, dict) else {}


def list_page(token, page, page_size=PAGE_SIZE):
    # The API rejects anything outside 10-100 with a 422.
    page_size = max(MIN_PAGE_SIZE, min(PAGE_SIZE, page_size))
    return unwrap(api_get(f"/open/third-party/files/?page={page}&page_size={page_size}", token))


def get_detail(token, file_id):
    return unwrap_obj(api_get(f"/open/third-party/files/{file_id}", token))


# ---------------------------------------------------------------- extraction
#
# The developer API documents `source_list` (transcript segments) and
# `note_list` (AI notes in Markdown) but not their inner field names, so every
# reader below tries the plausible keys and degrades to empty rather than
# raising. Same defensive posture as the original poller.


def _first_str(d, keys):
    for k in keys:
        v = d.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


def file_id_of(item):
    return _first_str(item, ("id", "file_id", "fileId"))


DEFAULT_TITLE = "Plaud Recording"


def title_of(item, default=DEFAULT_TITLE):
    """Recording title, or `default` when the payload carries no name.

    Same caveat as date_of: detail responses omit `name`.
    """
    return _first_str(item, ("name", "title", "filename", "file_name")) or default


def _to_epoch_seconds(val):
    if isinstance(val, (int, float)) and val > 0:
        return val / 1000 if val > 1e12 else val
    if isinstance(val, str) and val.strip():
        s = val.strip().replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(s)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.timestamp()
        except ValueError:
            pass
    return None


def date_of(item, default=None):
    """Recording date, or `default` when the payload carries no usable timestamp.

    Detail responses (`GET /files/{id}`) do not repeat the list-level timestamp
    fields, so callers must be able to tell "no date here" from "today".
    """
    for key in ("start_at", "start_time", "created_at", "create_time"):
        secs = _to_epoch_seconds(item.get(key))
        if secs:
            return datetime.fromtimestamp(secs).strftime("%Y-%m-%d")
    return default


def duration_of(item):
    d = item.get("duration", item.get("recording_duration", 0))
    if isinstance(d, (int, float)) and d > 0:
        secs = d / 1000 if d > 1000 else d  # API documents milliseconds
        minutes, rem = int(secs // 60), int(secs % 60)
        if minutes and rem:
            return f"{minutes} min {rem} sec"
        if minutes:
            return f"{minutes} min"
        return f"{int(secs)} sec"
    if isinstance(d, str) and d.strip():
        return d.strip()
    return ""


def _source_blocks(detail):
    v = detail.get("source_list")
    return [b for b in (v or []) if isinstance(b, dict)] if isinstance(v, list) else []


def _note_blocks(detail):
    v = detail.get("note_list")
    return [b for b in (v or []) if isinstance(b, dict)] if isinstance(v, list) else []


def _block_type(block):
    return _first_str(block, ("data_type", "type", "data_id", "label", "name")).lower()


def _find_block(blocks, wanted):
    """Exact data_type match first, then substring, so unknown prefixes still hit."""
    for b in blocks:
        if _block_type(b) == wanted:
            return b
    for b in blocks:
        if wanted in _block_type(b):
            return b
    return None


def _fetch_link(url):
    """Blocks can defer their payload to a signed URL, sometimes gzipped."""
    try:
        req = Request(url, headers={"Accept": "*/*", "User-Agent": "solnest-meeting-capture/1.0"})
        with urlopen(req, timeout=60, context=ssl.create_default_context()) as r:
            raw = r.read()
        if raw[:2] == b"\x1f\x8b":
            import gzip
            raw = gzip.decompress(raw)
        return raw.decode("utf-8", errors="ignore")
    except Exception:
        return ""


def _block_payload(block):
    """Inline data_content when present, else fetch data_link."""
    if not block:
        return ""
    raw = block.get("data_content") or ""
    if isinstance(raw, str) and raw.strip():
        return raw
    link = block.get("data_link") or ""
    return _fetch_link(link) if isinstance(link, str) and link.strip() else ""


def _segments(raw):
    """Transcript payloads are a JSON-encoded list of segment dicts."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if isinstance(parsed, list) and parsed and isinstance(parsed[0], dict):
        return parsed
    return None


def extract_transcript(detail):
    """Speaker-labelled transcript.

    source_list holds typed *blocks*, not segments. Prefer `transaction_polish`
    (AI-cleaned, matches what the old poller wrote) and fall back to the raw
    `transaction`. Polish usually ships its payload behind a signed link with an
    empty data_content, so _block_payload handles both.
    """
    blocks = _source_blocks(detail)
    for wanted in ("transaction_polish", "transaction"):
        block = _find_block(blocks, wanted)
        if not block:
            continue
        raw = _block_payload(block)
        segs = _segments(raw)
        if segs:
            lines = []
            for seg in segs:
                text = _first_str(seg, ("content", "text", "value"))
                if not text:
                    continue
                speaker = _first_str(seg, ("speaker", "original_speaker", "speaker_name"))
                lines.append(f"{speaker}: {text}" if speaker else text)
            if lines:
                return "\n".join(lines)
        if isinstance(raw, str) and raw.strip() and not raw.lstrip().startswith(("[", "{")):
            return raw.strip()
    return ""


def extract_summary(detail):
    """AI summary markdown from note_list (`auto_sum_note`)."""
    blocks = _note_blocks(detail)
    block = _find_block(blocks, "auto_sum_note") or _find_block(blocks, "auto_sum")
    for candidate in ([block] if block else []) + blocks:
        raw = _block_payload(candidate)
        if not isinstance(raw, str) or not raw.strip():
            continue
        raw = raw.strip()
        # Older payloads double-encode the markdown inside a JSON envelope.
        if raw.startswith("{") and "ai_content" in raw:
            try:
                inner = _first_str(json.loads(raw), ("ai_content", "summary", "content"))
                if inner:
                    return inner
            except json.JSONDecodeError:
                pass
        return raw
    return ""


def extract_highlights(detail):
    """Moments flagged with the device's highlight button (`mark_memo`).

    Lives in source_list alongside the transcript blocks, not in note_list.
    Recordings made without pressing the button have no such block at all.
    """
    block = _find_block(_source_blocks(detail), "mark_memo")
    raw = _block_payload(block)
    items = []
    segs = _segments(raw)
    if segs:
        for seg in segs:
            t = _first_str(seg, ("content", "text", "memo", "value", "topic"))
            if t:
                items.append(t)
    elif isinstance(raw, str) and raw.strip():
        items.extend(
            ln.strip().lstrip("-*\u2022 ").strip() for ln in raw.splitlines() if ln.strip()
        )
    seen, out = set(), []
    for i in items:
        if i and i not in seen:
            seen.add(i)
            out.append(i)
    return out


# ---------------------------------------------------------------- markdown


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:80] or "recording"


def yaml_escape(s):
    return s.replace("\\", "\\\\").replace('"', '\\"')


def format_markdown(detail, file_id, attempts=0, fallback_title=None, fallback_date=None):
    """Render one recording. Fallbacks come from the note already on disk, so a
    rehydrate pass on a detail-only payload cannot rename a note to
    'plaud-<today>-plaud-recording.md' and collide with every other one."""
    title = title_of(detail, default=None) or fallback_title or DEFAULT_TITLE
    date_str = date_of(detail) or fallback_date or datetime.now().strftime("%Y-%m-%d")
    duration_str = duration_of(detail)

    summary = extract_summary(detail)
    transcript = extract_transcript(detail)
    highlights = extract_highlights(detail)
    hl_text = "\n".join(f"- {h}" for h in highlights) if highlights else "- No highlights extracted."

    fm = [
        "---",
        "source: plaud",
        "type: recording",
        f"file_id: {file_id}",
        f'title: "{yaml_escape(title)}"',
        f"date: {date_str}",
        f"duration: {duration_str}",
    ]
    # Only carry the counter while the note is still incomplete, so finished
    # notes stay clean and the rehydrator skips them.
    if not transcript or not summary:
        fm.append(f"rehydrate_attempts: {attempts}")
    fm.append("---")

    md = "\n".join(fm) + f"""

# {date_str} {title}

## Summary
{summary if summary else "No summary available yet."}

## Highlights
{hl_text}

## Transcript
{transcript if transcript else "No transcript available yet."}
"""
    return md, title, date_str, bool(transcript and summary)


# ---------------------------------------------------------------- vault io


FILE_ID_RE = re.compile(r"^file_id:\s*(\S+)\s*$", re.MULTILINE)
ATTEMPTS_RE = re.compile(r"^rehydrate_attempts:\s*(\d+)\s*$", re.MULTILINE)
TITLE_RE = re.compile(r'^title:\s*"(.*)"\s*$', re.MULTILINE)
DATE_RE = re.compile(r"^date:\s*(\d{4}-\d{2}-\d{2})\s*$", re.MULTILINE)
DURATION_RE = re.compile(r"^duration:\s*(.*?)\s*$", re.MULTILINE)


def scan_vault(vaults):
    """Map file_id -> metadata for every note already written.

    Title/date/duration are carried forward because detail responses omit them;
    without this a rehydrate pass would rewrite the note with placeholder values.
    """
    known = {}
    for vault in vaults:
        for note in vault.glob("plaud-*.md"):
            try:
                head = note.read_text(encoding="utf-8", errors="ignore")[:4000]
            except Exception:
                continue
            m = FILE_ID_RE.search(head)
            if not m:
                continue
            fid = m.group(1)
            entry = known.setdefault(
                fid,
                {"paths": [], "attempts": 0, "complete": True,
                 "title": None, "date": None, "duration": ""},
            )
            entry["paths"].append(note)

            t = TITLE_RE.search(head)
            if t and t.group(1) and not entry["title"]:
                entry["title"] = t.group(1).replace('\\"', '"').replace("\\\\", "\\")
            d = DATE_RE.search(head)
            if d and not entry["date"]:
                entry["date"] = d.group(1)
            dur = DURATION_RE.search(head)
            if dur and dur.group(1) and not entry["duration"]:
                entry["duration"] = dur.group(1)

            a = ATTEMPTS_RE.search(head)
            if a:
                # presence of the counter means the note was incomplete when written
                entry["complete"] = False
                entry["attempts"] = max(entry["attempts"], int(a.group(1)))
    return known


def write_note(vaults, filename, content):
    written = []
    for vault in vaults:
        path = vault / filename
        tmp = path.with_suffix(".md.tmp")
        tmp.write_text(content, encoding="utf-8")
        tmp.replace(path)
        written.append(path)
    return written


def note_filename(date_str, title):
    return f"plaud-{date_str}-{slug(title)}.md"


# ---------------------------------------------------------------- sync


def sync(cfg, full=False, limit=None, dry_run=False):
    vaults = cfg["_vaults"]
    state = load_state()
    token = ensure_token()

    known = scan_vault(vaults)
    log(f"Folder holds {len(known)} Plaud recording(s).")

    backfill = full or not state.get("backfill_complete")
    log("Mode: FULL BACKFILL" if backfill else "Mode: incremental")

    listed, new_ids, stale_pages = [], [], 0
    for page in range(1, MAX_PAGES + 1):
        batch = list_page(token, page)
        if not batch:
            break
        listed.extend(batch)
        page_new = [f for f in batch if file_id_of(f) and file_id_of(f) not in known]
        new_ids.extend(page_new)
        log(f"  page {page}: {len(batch)} listed, {len(page_new)} new")

        if not backfill:
            # Incremental: stop once we are two consecutive pages past anything
            # new. One page is not enough — page 1 always contains the newest
            # already-synced recording, so it can never be the stopping signal.
            stale_pages = stale_pages + 1 if not page_new else 0
            if stale_pages >= 2:
                break
        if len(batch) < PAGE_SIZE:
            break
        if limit and len(new_ids) >= limit:
            break

    if limit:
        new_ids = new_ids[:limit]

    # Anything already on disk but written incomplete gets another look.
    rehydrate = [
        fid
        for fid, meta in known.items()
        if not meta["complete"] and meta["attempts"] < MAX_REHYDRATE_ATTEMPTS
    ]

    log(f"To fetch: {len(new_ids)} new, {len(rehydrate)} to rehydrate.")
    if dry_run:
        for f in new_ids[:20]:
            log(f"  [dry-run] would write: {title_of(f)}  ({date_of(f)})")
        if len(new_ids) > 20:
            log(f"  [dry-run] ...and {len(new_ids) - 20} more")
        return {"written": 0, "rehydrated": 0, "incomplete": 0, "errors": 0, "dry_run": True}

    written = rehydrated = incomplete = errors = 0

    for item in new_ids:
        fid = file_id_of(item)
        try:
            detail = get_detail(token, fid) or {}
            for k, v in item.items():
                detail.setdefault(k, v)
            md, title, date_str, complete = format_markdown(detail, fid, attempts=0)
            write_note(vaults, note_filename(date_str, title), md)
            written += 1
            if not complete:
                incomplete += 1
            log(f"  + {date_str} {title}{'' if complete else '  (awaiting transcript)'}")
        except SyncError:
            raise
        except Exception as e:
            errors += 1
            log(f"  ! {fid}: {e}")

    # Detail responses carry no name/start_at/duration, so re-merge the list row
    # when we have it and fall back to the note's own frontmatter when we do not
    # (incremental runs stop paging early and may never list an older recording).
    listed_by_id = {file_id_of(f): f for f in listed if file_id_of(f)}

    for fid in rehydrate:
        meta = known[fid]
        attempts = meta["attempts"] + 1
        try:
            detail = get_detail(token, fid) or {}
            for k, v in listed_by_id.get(fid, {}).items():
                detail.setdefault(k, v)
            if not duration_of(detail) and meta["duration"]:
                detail.setdefault("duration", meta["duration"])
            md, title, date_str, complete = format_markdown(
                detail,
                fid,
                attempts=attempts,
                fallback_title=meta["title"],
                fallback_date=meta["date"],
            )
            new_name = note_filename(date_str, title)
            write_note(vaults, new_name, md)
            # Title can change once Plaud finishes naming the recording; drop
            # the old filename so the vault does not end up with both.
            for old in meta["paths"]:
                if old.name != new_name:
                    try:
                        old.unlink()
                    except OSError:
                        pass
            if complete:
                rehydrated += 1
                log(f"  ~ filled in: {date_str} {title}")
            else:
                incomplete += 1
        except SyncError:
            raise
        except Exception as e:
            errors += 1
            log(f"  ! rehydrate {fid}: {e}")

    if backfill and not errors:
        state["backfill_complete"] = True
    state["last_run"] = datetime.now(timezone.utc).isoformat()
    state["total_seen"] = len(listed)
    save_state(state)

    return {
        "written": written,
        "rehydrated": rehydrated,
        "incomplete": incomplete,
        "errors": errors,
        "dry_run": False,
    }


# ---------------------------------------------------------------- entry


def check(cfg):
    """Read-only: sign-in works, the folder is writable, the file list answers."""
    token = ensure_token()
    me = unwrap_obj(api_get("/open/third-party/users/current", token))
    # The account name is not logged: logs can end up in a support message.
    log("OK  auth: signed in to Plaud" if me else "OK  auth: token accepted")
    for v in cfg["_vaults"]:
        log(f"OK  folder writable: {v}")
    page = list_page(token, 1, page_size=MIN_PAGE_SIZE)
    log(f"OK  api: file list reachable ({len(page)} row sample)")
    return 0


def main():
    ap = argparse.ArgumentParser(description="Pull Plaud recordings into your notes folder.")
    ap.add_argument("--full", action="store_true", help="Force a full re-walk of the library")
    ap.add_argument("--limit", type=int, help="Only fetch N new recordings (for testing)")
    ap.add_argument("--dry-run", action="store_true", help="List what would be written, write nothing")
    ap.add_argument("--check", action="store_true", help="Verify sign-in + folder only, then exit")
    args = ap.parse_args()

    try:
        cfg = load_config()
        if args.check:
            return check(cfg)

        result = sync(cfg, full=args.full, limit=args.limit, dry_run=args.dry_run)
        log(
            "Done. written={written} rehydrated={rehydrated} "
            "incomplete={incomplete} errors={errors}".format(**result)
        )
        return 1 if result["errors"] else 0

    except SyncError as e:
        log(f"ERROR: {e}")
        return 2
    except KeyboardInterrupt:
        log("Interrupted.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
