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
  - Icon (`UsageIcon`): a pie of the % left over a grey disc, filling clockwise from 12 o'clock in 10 % steps (every started 10 % counts, so only 0 % is empty), with a white 8-spoke Claude asterisk on top. Colour by % left: green above 50, amber above 30, red from 30 down, using the page's light or dark tokens to match the taskbar (`SystemUsesLightTheme`). No number in the icon (the tooltip has it). Tray icons are 16 px at 100 % scale, the same slot as Windows Update, so it fills the whole square. Rejected: a coloured tile with the % left as digits; a half-arc gauge over the Claude burst, which used only the top three quarters and was unreadable at 16 px; a 240° ring and a ring with the % as digits (less bold than the pie).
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

- **Desktop state**: `%LOCALAPPDATA%\Claude-Data\claude_<package id>\` (Store/MSIX build; `claude_pzs8sxrjxfjjc` here). Its README says older builds left files in `%APPDATA%\Claude`, which now only holds a marker. `claude_desktop_config.json`, `ccd-session-presets.json` and `claude-code-sessions/<a>/<b>/local_*.json` are there with the same fields. `desktop_dir()` globs `Claude-Data/claude_*` and falls back to `%APPDATA%\Claude`.
- **Scratch folders**: `<Desktop state>\scratch-workspaces\…`.
- **Credentials**: on a machine signed in only through Desktop, `~/.claude/.credentials.json` holds just `mcpOAuth`, and Desktop hands Claude Code its login in memory (no env var), so the Mac-style read found nothing and Limits stayed empty while the Mac showed numbers. Desktop keeps its tokens in `Claude-Data\claude_<id>\config.json` `oauth:tokenCacheV2`, sealed by Electron safeStorage (`v10` + nonce + AES-256-GCM, key DPAPI-wrapped in `Local State`). `win_desktop_token` unwraps it with ctypes (crypt32 + bcrypt, still stdlib) and takes the unexpired `user:profile` token, preferring the `user:sessions:claude_code` one; it returns the same numbers as the Mac (checked 2026-12-17: HTTP 200). Desktop refreshes the token itself; we only read it on each fetch. The CLI file still wins when it has a login. Not yet checked: a CLI signed in from a terminal.
- **Slugs**: same rule, every non-alphanumeric character becomes `-`: `C:\Users\me\x` → `C--Users-me-x`.
- **Session registry**: `~/.claude/sessions/<pid>.json` exists with the same fields, plus `pidDomain` (`win32:<host>`), `procStart` and `messagingSocketPath` (a named pipe). A `<pid>.<hash>.key` file sits beside it; the `*.json` glob skips it.
- **Process query**: one `Get-CimInstance Win32_Process` call took ~1.6 s here, per poll. The port uses stdlib `ctypes` instead: a Toolhelp snapshot (pid, parent, exe name; ~3 ms for all processes) and `NtQueryInformationProcess` for one pid's command line. `load_sessions()` takes ~40 ms with one session.
- **Hosts**: a Desktop session's parents are `claude.exe` (the CLI) → `Claude.exe` (Desktop) → `explorer.exe`. Windows won't let another process bring a window forward, so Open on a terminal session reports its host (`Running in WindowsTerminal`) instead of focusing it.
