# Meeting Capture | Solnest AI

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

## Tool instructions

# Set up Meeting Capture

Read START HERE.md in this folder and use its setup and removal instructions. Do the work locally with the member’s accounts. Use the classroom installer to handle updates. Preserve existing files and other agents.

1. Check the platform, disk, Python 3.14 and the prerequisites in the guide. If needed, guide local installation from https://www.python.org/downloads/ and https://code.claude.com/docs/en/quickstart. Verify versions instead of assuming they work.
2. On Mac use python3.14 install.py from this installed folder. On Windows use py -3.14 install.py. This creates an isolated environment in the permanent working directory. If it fails, report the exact stage without exposing credentials. Do not continue with a partial installation.
3. Change to the reported working folder, normally ~/solnest/ai-employees/meeting-capture. Every subsequent python command in START HERE.md means the exact interpreter the installer printed, .venv/bin/python on Mac or .venv/Scripts/python.exe on Windows. Always quote paths. Work from that folder. The extracted guide remains your reference.
4. Walk through the numbered setup in START HERE.md. Open private settings in a local editor for the member. Never read secret values back, ask for them in chat or copy them from another computer. Use approved accounts only. A dedicated test account or sample folder is best.
5. Verify the intended destination and sample result before activating recurring work. Explain the data the agent reads, modifies and sends. Use the member's ordinary confirmation for live operations. Never send something to a third party to prove the installation.
6. After activation, verify the OS job, expected trigger and a completed run. Report what actually ran and what is still untested. Give the exact status and stop commands for this machine. If the member only requested a preview, leave the jobs off.
