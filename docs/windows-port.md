# Windows port plan

Goal: the dashboard and a tray app on Windows 11 (x64 and ARM64), with the macOS build unchanged. Work happens on the `windows-build` branch, developed and tested inside a Windows 11 ARM VM (UTM). A Mac session pulls the branch now and then and runs `python3 -m unittest discover tests` and `./mac-app/build.sh` so shared code keeps working on macOS.

Read `AGENTS.md` and `CLAUDE.md` first. The rules still hold: stdlib Python only, no pip/npm dependencies, no frameworks, `index.html` stays one self-contained page.

## Order

1. Server port, tested with `python server.py` and the browser. Smallest useful step.
2. Wrapper app (tray, window, shortcut, notifications).
3. Bundled Python and packaging.

## 1. Server (`server.py`, `usage.py`)

Branch on `sys.platform == "win32"` inside the existing functions; no separate Windows module unless a function grows unreadable. `index.html` should need no change.

| Mac today | Windows |
|---|---|
| `ps_info(pid)`: `ps -o tty=,command=` | Command line from PowerShell `Get-CimInstance Win32_Process -Filter "ProcessId=<pid>"` (or `tasklist` for liveness). No ttys: return `""` for tty. Mind the cost: one PowerShell call per pid is slow, so batch all pids in one call per poll. |
| `host_app(pid)`: walks parents with `ps -o ppid=` | `ParentProcessId` from the same CIM query; host is the parent's exe name (`WindowsTerminal.exe`, `Code.exe`, `claude.exe`...). |
| `DESKTOP_DIR` = `~/Library/Application Support/Claude` | `%APPDATA%\Claude` (verify; may be `%LOCALAPPDATA%`). Same JSON files expected: `claude_desktop_config.json`, `ccd-session-presets.json`, `claude-code-sessions/`. |
| `SCRATCH` (Desktop "No folder" sessions) | Find the Windows scratch-workspaces path. |
| `usage.read_token()`: `security find-generic-password` | `~/.claude/.credentials.json` (`claudeAiOauth.accessToken`, a CLI signed in from a terminal); else Claude Desktop's own sealed token cache (`win_desktop_token`). Done. |
| `subprocess.run(["open", url])`, `open -a Claude` | `os.startfile(url)`; `claude://code/continue?session=…` should work through the registered handler. |
| Terminal.app / iTerm AppleScript tab focus | Dropped. Open brings the host app forward at best (or just reports the host). |
| `launch_in_terminal` (Resume / Attach) | `wt.exe -d <cwd> cmd /k <command>` when Windows Terminal exists, else `cmd /c start`. Quote with `subprocess.list2cmdline`, never string-joined. |
| Orca (`ORCA_BIN`, `ORCA_HOOKS`) | Skip unless Orca ships for Windows with the same CLI; guard so missing Orca is silent. |
| `close_session`: `os.kill(pid, SIGTERM)` | Works on Windows (it is TerminateProcess, a hard kill). Acceptable; note it. |
| Transcript slug (`transcript_path`) | Check what Claude Code uses for `C:\Users\…` cwd paths in `~/.claude/projects/`. |

Tests: add Windows-path cases to the existing `tests/` where the logic is pure (slug, Desktop paths); keep tests passing on macOS.

## 2. Wrapper app (`win-app/`)

Mirror the Mac app's behaviour (see `CLAUDE.md` → Mac app), with these Windows parts:

- C# (.NET 8), WinForms + WebView2 (ships with Windows 11). `dotnet publish -r win-x64` / `win-arm64`, self-contained single file. Free SDK; no Visual Studio project needed beyond a `.csproj`.
- On launch: copy `server.py`, `usage.py`, `index.html`, `demo/` to `%LOCALAPPDATA%\Claude Sessions Dashboard\`, run them with the bundled Python on a free port, kill the server on quit.
- Tray icon (`NotifyIcon`) in place of the menu bar item: left click toggles the window, right click menu Show/Hide, Set Shortcut…, Reload, Quit. Tooltip or icon shows the 5-hour % left and time to reset from `/api/usage` every 60 s.
- Closing the window hides it; the server keeps running.
- Global shortcut with `RegisterHotKey`.
- Alerts from `/api/usage` `alerts[]` as Windows toast notifications, each id once (keep the last 50 ids, like `sentAlerts`).
- External links open in the default browser.
- Window minimum width 960.

## 3. Python and packaging

- Bundle the official "embeddable" Python zip (python.org, free, ~10 MB) for the target arch; users install nothing.
- Package as a zip first; Inno Setup (free) installer later if wanted.
- Unsigned: SmartScreen shows "unknown publisher". Signing undecided, as on the Mac.
- Build script `win-app/build.ps1`, the counterpart of `mac-app/build.sh`.

## Open questions (verify in the VM)

- Where Claude Desktop keeps its state on Windows, and whether the formats match.
- How `~/.claude/projects/` slugs Windows paths.
- Whether `~/.claude/sessions/<pid>.json` exists on Windows with the same fields.
- How fast the batched process query is with ~20 sessions.

### Answers (Windows 11 ARM VM, Claude Desktop 19.28495 Store build, Claude Code 2.1.347)

- **Credentials**: on a machine signed in only through Desktop, `~/.claude/.credentials.json` holds just `mcpOAuth`, and Desktop hands Claude Code its login in memory (no env var), so the Mac-style read found nothing and Limits stayed empty while the Mac showed numbers. Desktop keeps its tokens in `Claude-Data\claude_<id>\config.json` `oauth:tokenCacheV2`, sealed by Electron safeStorage (`v10` + nonce + AES-256-GCM, key DPAPI-wrapped in `Local State`). `win_desktop_token` unwraps it with ctypes (crypt32 + bcrypt, still stdlib) and takes the unexpired `user:profile` token, preferring the `user:sessions:claude_code` one; it returns the same numbers as the Mac (checked 2026-12-17: HTTP 200). Desktop refreshes the token itself; we only read it on each fetch. The CLI file still wins when it has a login. Not yet checked: a CLI signed in from a terminal.
