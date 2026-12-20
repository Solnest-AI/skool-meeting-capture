# Meeting Capture

Capture authorized Zoom and Plaud transcripts as searchable notes.

Paste this into Claude Code.

```text
https://github.com/Solnest-AI/skool-meeting-capture
Set this up with my own accounts and start with a practice run.
```

See [the guide](START%20HERE.md) for service requirements, account costs and platform limits.

## Claude Code setup

When a member pastes this link with “set this up”, do the work for them.

1. Identify the computer, check for an existing installation and explain the shared update hook. Use the member’s own account. Keep credentials out of chat. The default working folder is `~/solnest/ai-employees/meeting-capture`. Never upload local files to GitHub or publish anything.
2. Get the latest tagged release from https://github.com/Solnest-AI/skool-meeting-capture/releases/latest. Download its source ZIP into a fresh temporary folder and extract it including dotfiles. Do not clone a working Git repo. When already in an extracted release containing member-release.json, use it directly. Read CLAUDE.md before running code.
3. Check Python and Bash. On Windows use Git Bash for the startup hook. Agent tools use Python 3.14 (Mac python3.14, Windows py -3.14). STR tools use uv and Python 3.13. Use a trusted package manager for missing dependencies.
4. Run `python3.14 -B classroom.py install` in that release, with the platform equivalent above. The classroom installer already runs install.py. Leave background work off until the member is ready. It registers a shared update check at Claude Code session start. Preserve any conflicting edits and show the member the affected path.
5. Switch to the working folder printed by setup. Read START HERE.md for the actual account steps, skipping duplicate local preparation. Guide the owner through sign-in and a practice run. Keep tokens in their own private settings. Never start a schedule, send, modify prices, spend credits or change a database without the member's approval.
6. Check the result, then use `python3.14 -B classroom.py status` from the installed folder. Report the working path, update status, what was verified and exactly how to stop this tool. A registered connection still needs a successful account read.

## Updates and recovery

Ask Claude Code to run these commands from the installed folder with the Python used during setup.

- `classroom.py check` shows the installed and latest released versions.
- `classroom.py update` checks immediately. Otherwise the shared runner checks when Claude Code starts and roughly a day has passed. Keep Bash installed. Restart long-running services after a code update and verify the last completed job.
- `classroom.py status` reports updater registration and last results. See `~/.solnest/autoupdate.log` for errors. A disabled hook requires a manual update check.
- `classroom.py stop-updates` unregisters this tool only. Stopping the actual work is separate. See START HERE.md.
- `classroom.py undo` restores the previous code when a backup exists. Stop updates first if you want to stay on that version. This cannot reverse account actions.

Keep personal instructions in `~/.solnest/skool-meeting-capture/my-instructions.md`. Read them when available. Keep account settings in the private locations described by START HERE.md. The installer stops on conflicting code edits and leaves member files alone. Share only redacted errors for support.
