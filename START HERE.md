# Meeting Capture

**Solnest AI  |  AI Employees  |  Member edition 1.0**

Every 15 minutes after activation.

## Start here

A Plaud or Zoom account with access to the recordings. Use only meetings you are authorized to process.

Open the installed Meeting Capture folder in Claude Code. Ask it to read CLAUDE.md and set up this agent using your accounts. Start with the first check and leave recurring work off until you understand the result.

The installer puts the working copy in `~/solnest/ai-employees/meeting-capture`. Your operating system account must remain logged in and the computer awake for the local schedule. Claude and third-party usage may incur costs. Check your plan and access before running anything on real data.

## Setup and controls

1. Run `python capture.py doctor`. Choose a private notes folder. Run `python capture.py configure --folder "~/Meetings" --sources plaud,zoom --interval 15`. Specify only the providers the member actually uses. A private path outside synced or protected folders is preferable for unattended jobs.
2. For Plaud, check Node.js 20 or newer, then use `python capture.py install-plaud-cli` and `python capture.py plaud-login`. The member signs into their own Plaud account. The provider CLI manages its session.
3. For Zoom, the member needs access to cloud recordings with audio transcripts enabled. Have the account owner or admin create a Server-to-Server OAuth app at [Zoom Marketplace](https://marketplace.zoom.us/). The recording listing scope is cloud_recording:read:list_user_recordings:admin. For optional AI Companion summaries use meeting:read:summary:admin. Activate the app. Copy .env.example to .env only if missing. The member fills in ZOOM_ACCOUNT_ID, ZOOM_CLIENT_ID and ZOOM_CLIENT_SECRET locally from App Credentials.
4. Run `python capture.py check`. Confirm the intended account. With permission to save notes, run `python capture.py run --limit 1` twice, then `python capture.py status`. Check the actual title and transcript. Available summaries depend on the provider. Missing audio transcripts may mean a recording is still being processed.
5. Schedule with `python scripts/schedule.py install` and inspect `python scripts/schedule.py status`. Confirm a completed pass in the logs. Stop using `python scripts/schedule.py remove`. This package polls the member’s accounts directly. It does not mirror a private Drive archive or delete recordings. The notes under Zoom and Plaud can feed Action Items or Echo.

## Keep it working

Check the first real result against a source you know. Repeat one input and check for duplicates. Treat a failed sign-in or stale date as a failed run. Check logs and the last completed output after sleep, restart or an account change. A listed job alone proves only registration. No independent uptime monitor is included.

New releases are checked when Claude Code starts and a check is due. Keep your settings, authorizations, transcripts, transaction history and logs private. Never re-share the installed directory. A new member should use the link in Skool.
