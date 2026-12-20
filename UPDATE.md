# Meeting Capture

## Updates and recovery

Ask Claude Code to run these commands from the installed folder with the Python used during setup.

- `classroom.py check` shows the installed and latest released versions.
- `classroom.py update` checks immediately. Otherwise the shared runner checks when Claude Code starts and roughly a day has passed. Keep Bash installed. Restart long-running services after a code update and verify the last completed job.
- `classroom.py status` reports updater registration and last results. See `~/.solnest/autoupdate.log` for errors. A disabled hook requires a manual update check.
- `classroom.py stop-updates` unregisters this tool only. Stopping the actual work is separate. See START HERE.md.
- `classroom.py undo` restores the previous code when a backup exists. Stop updates first if you want to stay on that version. This cannot reverse account actions.

Keep personal instructions in `~/.solnest/skool-meeting-capture/my-instructions.md`. Read them when available. Keep account settings in the private locations described by START HERE.md. The installer stops on conflicting code edits and leaves member files alone. Share only redacted errors for support.
