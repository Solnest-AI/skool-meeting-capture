#!/usr/bin/env python3
"""
Zoom leg of Meeting Capture: pulls Zoom cloud recording transcripts into a
folder as Markdown meeting notes.

Flow, one pass:
  1. Trade the three keys in .env for a one hour access token (Zoom
     "Server-to-Server OAuth", grant_type=account_credentials).
  2. List the account owner's cloud recordings for the last N days.
  3. For each meeting that has a finished transcript and no note yet: download
     the transcript (VTT), clean it into speaker turns, fetch the Zoom AI
     Companion summary if there is one, and write one note.

Dedupes by `vtt_id` (the recording's GMT start time) stored in each note's
frontmatter, so it is safe to run as often as you like. Only text is saved:
no audio, no video.

Zoom endpoints (https://api.zoom.us/v2):
  GET /users/me/recordings?from=&to=      scope cloud_recording:read:list_user_recordings:admin
  GET /meetings/{uuid}/meeting_summary    scope meeting:read:summary:admin (optional)

Stdlib only. ZOOM_API_BASE and ZOOM_OAUTH_URL point at another server (tests only).
"""
from __future__ import annotations

import base64
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

SCRIPT_DIR = Path(__file__).resolve().parent
PKG_DIR = SCRIPT_DIR.parent
sys.path.insert(0, str(SCRIPT_DIR))
import settings  # noqa: E402
from vtt import parse_vtt_content  # noqa: E402

LOG_PATH = PKG_DIR / "logs" / "zoom.log"
UA = "solnest-meeting-capture/1.0"
WINDOW_DAYS = 30          # Zoom answers one month of recordings per request
TRANSCRIPT_TYPES = ("TRANSCRIPT", "CC")   # prefer the real transcript, fall back to captions


def _api_base():
    return (os.environ.get("ZOOM_API_BASE") or "https://api.zoom.us/v2").rstrip("/")


def _oauth_url():
    return os.environ.get("ZOOM_OAUTH_URL") or "https://zoom.us/oauth/token"


class ZoomError(Exception):
    """Fatal, with a message already phrased for a human."""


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


# ---------------------------------------------------------------- zoom api


def _zoom_message(e: urllib.error.HTTPError) -> str:
    """Zoom explains itself in the body ({"code":..,"message":..}). Never the request."""
    try:
        body = json.loads(e.read().decode("utf-8", errors="ignore"))
        return str(body.get("message") or body.get("reason") or body.get("error") or "")[:300]
    except Exception:
        return "no explanation given"


def get_token(env):
    missing = [k for k in settings.ZOOM_KEYS if not env.get(k)]
    if missing:
        raise ZoomError(
            "Zoom keys are missing from .env: " + ", ".join(missing) + ".\n"
            "  Open .env, paste them from your Zoom Server-to-Server OAuth app, and save."
        )
    creds = base64.b64encode(f"{env['ZOOM_CLIENT_ID']}:{env['ZOOM_CLIENT_SECRET']}".encode()).decode()
    data = f"grant_type=account_credentials&account_id={quote(env['ZOOM_ACCOUNT_ID'], safe='')}".encode()
    req = urllib.request.Request(
        _oauth_url(),
        data=data,
        headers={
            "Authorization": f"Basic {creds}",
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": UA,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            token = json.loads(resp.read()).get("access_token")
    except urllib.error.HTTPError as e:
        raise ZoomError(
            f"Zoom did not accept the keys in .env (HTTP {e.code}: {_zoom_message(e)}).\n"
            "  Check the three values against your Zoom app's App Credentials page, and that the app is activated."
        )
    except (urllib.error.URLError, OSError) as e:
        raise ZoomError(f"Could not reach Zoom ({e}). Check the internet connection.")
    if not token:
        raise ZoomError("Zoom answered without an access token. Check that the app is activated.")
    return token


def _get_json(url, token):
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}", "User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())


def list_recordings(token, days):
    """Every recorded meeting in the last `days` days, newest window first."""
    all_meetings, seen = [], set()
    end = datetime.now(timezone.utc)
    start = end - timedelta(days=max(1, days))
    while True:
        frm = max(start, end - timedelta(days=WINDOW_DAYS))
        next_token = ""
        while True:
            url = (f"{_api_base()}/users/me/recordings?from={frm:%Y-%m-%d}&to={end:%Y-%m-%d}"
                   f"&page_size=50")
            if next_token:
                url += f"&next_page_token={quote(next_token, safe='')}"
            try:
                data = _get_json(url, token)
            except urllib.error.HTTPError as e:
                msg = _zoom_message(e)
                hint = ""
                if e.code in (400, 401, 403) and "scope" in msg.lower():
                    hint = ("\n  Add the scope cloud_recording:read:list_user_recordings:admin "
                            "to your Zoom app, then try again.")
                raise ZoomError(f"Zoom would not list recordings (HTTP {e.code}: {msg}).{hint}")
            except (urllib.error.URLError, OSError) as e:
                raise ZoomError(f"Could not reach Zoom ({e}). Check the internet connection.")
            for m in data.get("meetings", []) or []:
                key = m.get("uuid") or (m.get("id"), m.get("start_time"))
                if key not in seen:
                    seen.add(key)
                    all_meetings.append(m)
            next_token = data.get("next_page_token", "")
            if not next_token:
                break
        if frm <= start:
            break
        end = frm           # windows share one day; `seen` drops the repeats
    return all_meetings


def fetch_meeting_summary(token: str, meeting_uuid: str):
    """Zoom AI Companion summary, or None when there is none (or no scope for it)."""
    if not meeting_uuid:
        return None
    # A UUID that starts with / or holds // has to be encoded twice.
    enc = quote(quote(meeting_uuid, safe=""), safe="")
    try:
        return _get_json(f"{_api_base()}/meetings/{enc}/meeting_summary", token)
    except urllib.error.HTTPError as e:
        if e.code in (400, 401, 403, 404):
            return None
        raise


def download_text(url: str, token: str) -> str:
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}", "User-Agent": UA})
    with urllib.request.urlopen(req, timeout=120) as resp:
        return resp.read().decode("utf-8", errors="replace")


# ---------------------------------------------------------------- notes


def meeting_gmt_id(meeting) -> str:
    st = meeting.get("start_time", "")
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})", st)
    if not m:
        return ""
    return f"{m.group(1)}{m.group(2)}{m.group(3)}-{m.group(4)}{m.group(5)}{m.group(6)}"


def local_date(start_time: str) -> str:
    """The meeting's date on this computer's clock (Zoom reports GMT)."""
    try:
        dt = datetime.fromisoformat(start_time.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone().strftime("%Y-%m-%d")
    except (ValueError, AttributeError):
        m = re.match(r"(\d{4}-\d{2}-\d{2})", start_time or "")
        return m.group(1) if m else datetime.now().strftime("%Y-%m-%d")


def safe_title(title: str) -> str:
    t = re.sub(r'[<>:"/\\|?*\n\r\t]', "-", title or "")
    t = re.sub(r"\s+", " ", t)[:80].strip(" .")
    return t if t and t.strip("-") else "Zoom Meeting"


def transcript_file(meeting):
    """The finished transcript file of a meeting, or None."""
    files = meeting.get("recording_files", []) or []
    for wanted in TRANSCRIPT_TYPES:
        for rf in files:
            if (str(rf.get("file_type", "")).upper() == wanted and rf.get("status") == "completed"
                    and rf.get("download_url")):
                return rf
    return None


def known_notes(folder: Path):
    """({vtt_id}, {filename: vtt_id}) for the Zoom notes already in the folder."""
    ids, names = set(), {}
    if not folder.exists():
        return ids, names
    for md in folder.glob("*.md"):
        try:
            head = md.read_text(encoding="utf-8", errors="ignore")[:800]
        except Exception:
            continue
        if not re.search(r"^source:\s*zoom", head, re.MULTILINE):
            continue
        m = re.search(r"^vtt_id:\s*(\S+)", head, re.MULTILINE)
        names[md.name] = m.group(1) if m else ""
        if m:
            ids.add(m.group(1))
    return ids, names


def render_summary_sections(summary) -> str:
    if not summary:
        return "_No Zoom AI summary for this meeting._"

    overview = (summary.get("summary_overview") or "").strip()
    details = summary.get("summary_details") or []
    next_steps = summary.get("next_steps") or []
    doc_url = (summary.get("summary_doc_url") or "").strip()

    parts = []
    if overview:
        parts.append("### Overview\n" + overview)
    if next_steps:
        steps_md = "\n".join(f"- [ ] {s}" for s in next_steps)
        parts.append("### Action Items & Next Steps\n" + steps_md)
    if details:
        topic_chunks = []
        for d in details:
            label = (d.get("label") or "Topic").strip()
            body = (d.get("summary") or "").strip()
            topic_chunks.append(f"#### {label}\n{body}")
        parts.append("### Topic-by-Topic Breakdown\n" + "\n\n".join(topic_chunks))
    if doc_url:
        parts.append(f"[Full Zoom AI summary doc]({doc_url})")

    return "\n\n".join(parts) if parts else "_Zoom summary was empty._"


def yaml_escape(s):
    return s.replace("\\", "\\\\").replace('"', '\\"')


def build_markdown(date_str, title, vtt_id, duration_min, transcript, summary=None):
    transcript_block = transcript or "_The transcript file was empty._"
    summary_block = render_summary_sections(summary)
    duration = f"{duration_min} min" if isinstance(duration_min, (int, float)) and duration_min else ""
    return f"""---
date: "{date_str}"
type: meeting-note
source: zoom
topic: "{yaml_escape(title)}"
duration: {duration}
tags: [meeting, zoom]
vtt_id: {vtt_id}
---

# {title} - {date_str}

## Summary
{summary_block}

## Transcript
{transcript_block}
"""


def note_filename(date_str, title, gmt_id, names):
    """`date-title.md`, or with the start time added when that name is another meeting."""
    base = f"{date_str}-{safe_title(title)}.md"
    if base not in names or names[base] == gmt_id:
        return base
    suffix = gmt_id.split("-")[1] if "-" in gmt_id else gmt_id[-6:]
    return f"{date_str}-{safe_title(title)}-{suffix}.md"


# ---------------------------------------------------------------- sync


def sync(cfg, days=None, limit=None, dry_run=False):
    folder = settings.writable_folder(cfg, "zoom")
    days = int(days or cfg.get("zoomDays") or settings.DEFAULT_ZOOM_DAYS)
    token = get_token(settings.load_env())
    meetings = list_recordings(token, days)
    known_ids, names = known_notes(folder)
    log(f"Zoom: {len(meetings)} recorded meeting(s) in the last {days} days, "
        f"{len(known_ids)} note(s) already in the folder.")

    written = waiting = no_transcript = errors = 0
    for m in sorted(meetings, key=lambda x: x.get("start_time", "")):
        gmt = meeting_gmt_id(m)
        if not gmt or gmt in known_ids:
            continue
        files = m.get("recording_files", []) or []
        rf = transcript_file(m)
        if not rf:
            if any(str(f.get("file_type", "")).upper() in TRANSCRIPT_TYPES for f in files) \
                    or any(f.get("status") == "processing" for f in files):
                waiting += 1        # Zoom is still working on it; a later run picks it up
            else:
                no_transcript += 1
            continue
        if limit and written >= limit:
            break

        topic = (m.get("topic") or "Zoom Meeting").strip() or "Zoom Meeting"
        date_str = local_date(m.get("start_time", ""))
        filename = note_filename(date_str, topic, gmt, names)
        if dry_run:
            log(f"  [dry-run] would write: {filename}")
            written += 1
            continue
        try:
            transcript = parse_vtt_content(download_text(rf["download_url"], token))
            try:
                summary = fetch_meeting_summary(token, m.get("uuid", ""))
            except Exception as e:
                summary = None
                log(f"    note: no summary for {filename} ({type(e).__name__})")
            md = build_markdown(date_str, topic, gmt, m.get("duration"), transcript, summary)
            tmp = folder / (filename + ".tmp")
            tmp.write_text(md, encoding="utf-8")
            tmp.replace(folder / filename)
            known_ids.add(gmt)
            names[filename] = gmt
            written += 1
            log(f"  + {filename}{'' if summary else '  (no Zoom AI summary)'}")
        except Exception as e:
            errors += 1
            log(f"  ! {filename}: {type(e).__name__}: {e}")

    if no_transcript:
        log(f"  note: {no_transcript} recording(s) have no transcript. Turn on "
            "\"Create audio transcript\" in your Zoom recording settings to get them from now on.")
    return {"written": written, "waiting": waiting, "no_transcript": no_transcript,
            "errors": errors, "dry_run": dry_run}


def check(cfg):
    """Read-only: the keys work, the folder is writable, the recording list answers."""
    folder = settings.writable_folder(cfg, "zoom")
    token = get_token(settings.load_env())
    log("OK  auth: Zoom accepted the keys")
    log(f"OK  folder writable: {folder}")
    meetings = list_recordings(token, 7)
    log(f"OK  api: recording list reachable ({len(meetings)} recording(s) in the last 7 days)")
    return 0
