@AGENTS.md

## Claude Code notes

- This dashboard can see the Claude Code session you're running in (its card is titled after your conversation). Don't close it from the UI.
- To check the UI, use the Chrome tools on `http://127.0.0.1:8765` in a new tab, then close the tab. Toggling grouping or collapsing groups changes the user's saved `csd:*` preferences in that browser, so put them back afterwards.
- To restart the server, run `python3 server.py --no-open` as a background command after killing the old one; the previous background task then reports exit 143, which is expected.
- When adding a field to a session, update `load_sessions()` (server) and the card rendering (`chips` / `context` / `card` in `index.html`) together, and add it to the search filter in `render()` if it's text worth searching.
- Tests: `python3 -m unittest discover tests`. How decisions were reached lives in `history.md`.

## Mac app (`mac-app/`)

- `./mac-app/build.sh` builds `build/Claude Sessions Dashboard.app` (git-ignored): a Swift/WKWebView wrapper, no Xcode project.
- On launch it copies the bundled `server.py`, `usage.py`, `index.html`, `demo/` to `~/Library/Application Support/Claude Sessions Dashboard/` and runs them with `/usr/bin/python3` on a free port, so it never clashes with a manual server on 8765 and never writes state inside the signed bundle. A new server-side module must be added to `build.sh`'s `cp` line.
- After changing `server.py`, `usage.py` or `index.html`, rerun `build.sh`: the app holds its own copy.
- External links (Jira, PRs) open in the default browser. Quitting the app terminates the server.
- Icon: `mac-app/icon.png`, drawn by `swift mac-app/make-icon.swift b mac-app/icon.png` from `mac-app/claude-logo.png` (dark tile, green/amber/red half gauge, Claude icon as a corner badge). Keep everything inside the 824px tile, or macOS wraps the icon in a grey frame. Rejected: burst as gauge hub, burst off the corner, thin burst in a tick ring (too subtle). `build.sh` turns the PNG into `AppIcon.icns`.
- Menubar app: the status item (`menuBarIcon()`, a template half gauge) is always there. Left click toggles the window; right/control click opens Show/Hide, Set Shortcut…, Reload, Quit. A normal window with a Dock icon, not a popover: closing it only hides it and switches the activation policy to `.accessory` (Dock icon goes too); showing switches back to `.regular`. A Dock click (pinned icon) also shows it, via `applicationShouldHandleReopen`. The server keeps running while hidden. Cmd-H is the plain macOS hide.
- Global shortcut: Set Shortcut… records the next key press with ⌘/⌥/⌃ (Esc cancels, "Remove Shortcut" clears it) into `UserDefaults` (`shortcutKeyCode`, `shortcutMods`, `shortcutChar`) and registers it with Carbon `RegisterEventHotKey` (no Accessibility permission needed). Hide if the dashboard is frontmost, otherwise show it.
- Usage: `pollUsage()` reads the local `/api/usage` every 60 s once the server is up. The status item is `variableLength`: `usageIcon()` draws one template image: the gauge, then two stacked 9.5 pt semibold lines, the 5-hour window's % left over the time to its reset (`91%` / `2h 53m`), 10 pt apart and centred on the bar, measured to sit on the same pixel rows as the network meter beside it, refreshed with each 60 s poll. The button has no title, so the numbers can't be read from its `name`; empty on error so stale numbers never look current. Always % left, whatever the page switch says: the page's `localStorage` is per origin and the app picks a new port each launch, so a switch-driven menu bar fell back to Used on every relaunch. Rejected: one line of menu bar text (too wide), a clock symbol (at full size it looked like a separate app, then it wasn't needed), the weekly number. Alerts come from the server's `alerts[]`; each id is posted once through `UNUserNotificationCenter` and the last 50 ids are kept in `UserDefaults` `sentAlerts`, so relaunches don't repeat them. `window.minSize` width is 960, matching the page's `min-width`.
- "Build" means the app only (`build.sh`); "build release" means the DMG too (`make-dmg.sh`, which runs `build.sh`). Signing is undecided.
- Run it from `/Applications`, not `build/`: macOS 27's MenuBarAgent files a status item from any other folder as an ad-hoc binary (by path), and a menu bar manager's bundle-id allowlist (how Ice/Icey hide on macOS 27) can't match that, so the gauge vanishes whenever the manager hides anything. Rejected: Developer ID signing and `LSUIElement`, neither changes it.
- `build.sh` therefore also installs the app to `/Applications`. It quits a running copy first and reopens it afterwards (only if one was running): a process whose bundle is replaced under it refuses every Accessibility call (-25211), so a menu bar manager can no longer list it. `make-dmg.sh` runs `build.sh`, so a release build installs too.
- DMG: `./mac-app/make-dmg.sh` runs `build.sh`, then builds `build/Claude Sessions Dashboard.dmg` (hdiutil + a Finder AppleScript, no create-dmg). Background from `make-dmg-background.swift` (1x+2x TIFF, 660×400): paper colour with the icon's green/amber/red gauge arc as the drag arrow. Icon positions in the script must match the arc. Bounds add 28 pt for the title bar, and are set twice because Finder drops them on the first pass. Light background because Finder label colour follows the system appearance, not the picture. Needs Automation permission for Finder; ad-hoc signed only, so other Macs need right-click → Open.
- Testing it: `osascript` via System Events can read or click the status item (`menu bar item 1 of menu bar 2` of process `ClaudeSessionsDashboard`; check its numbers with a `screencapture -R` crop) and press keys; `lsappinfo info -only ApplicationType` shows `Foreground` vs `UIElement`. Make sure the dashboard is frontmost before sending Cmd-W.

## Windows port (`windows-build` branch)

- In progress; the plan, order and open questions are in `docs/windows-port.md`. Developed and tested in a Windows 11 ARM VM (UTM) because the wrapper's tray, window and notifications can't be checked from the Mac. A Mac session reruns the tests and `build.sh` on the branch so shared `server.py` keeps working on macOS.
- Platform differences go behind `sys.platform` checks inside the existing functions, not a forked server. Still stdlib only.

## Grouping

- Age groups (`AGE` in `index.html`) bucket by time since `updatedAt` (else `startedAt`): 0–12 h, 12–24 h, 1–3 days, 3+ days. Ended sessions are bucketed by age too, not split out.
- Switching to Age always starts oldest-first; clicking Age while active flips the order (`csd:ageOldestFirst`).

## Location chip

- Each card shows one location chip (`location` from `location_of()`): the working folder name; for a Desktop "No folder" (scratch) session, its sidebar section; if it has no section either, its Desktop environment (Local by default). Folder sessions don't show their section, by choice.

## Usage sidebar

- One overview of usage and sessions. The limits logic in `usage.py` is ported from israelio/claude-usage-widget (MIT), credited in the README; nothing links to it at runtime. Design: `docs/superpowers/specs/2026-11-29-usage-sidebar-design.md`.
- `usage.py` (stdlib): `CostIndex` scans `~/.claude/projects/**/*.jsonl` (rglob, so subagent logs count), de-dups by `message.id:requestId`, re-reads only files whose size/mtime changed (cold scan ~2.6 s, rescans ~4 ms). It has a lock because the threaded server ran scans in parallel and `summary()` crashed.
- `Limits` calls `/api/oauth/usage` and `/api/oauth/profile` with the token from `security find-generic-password -s "Claude Code-credentials" -w`. Never a direct Keychain read: that prompts.
- Fetch gaps: 300 s while any registry session is `busy`, 900 s otherwise; 429 waits `max(Retry-After, 600 s)` because a short Retry-After let the 60 s polls hammer the endpoint; login, HTTP, network and bad-JSON errors back off 300 s. A failed `/profile` is silent and retried after a day, so it can't hide fresh usage. State is cached in `usage-cache.json` (git-ignored) so restarts don't refetch. Each fetch appends a line to `usage-fetch.log` beside it (time, sha256 token prefix, ok / http=… retry-after=… / error), rolled to `.old` past 256 KB, so a long 429 streak can be traced; never the token itself. Anthropic rate-limits this endpoint hard; don't shorten the gaps.
- Pace verdict: elapsed % of the window; "Will run out" when pct / max(elapsed, 5) > 110 %, else "Ahead of pace" when pct > elapsed, else "On track". The 10 % margin is what lets "Ahead of pace" show at all.
- Alerts: 50/75/90 % thresholds, plus "will run out" only from pct >= 20 (early bursts always project over 100 %). Alert ids round `resets_at` to 10 min because it jitters between fetches.
- `/api/usage` returns `windows`, `plan`, `updatedAt`, `error`, `alerts` and `spend`; the page polls it every 60 s. `byProject` names use `project_of()`, so they match the group names.
- Spend period: one shared period, Today → 7 → 30 days (`csd:spendDays`), cycled by clicking any accent-coloured period label (the spend card's row, "By project ·", "By model ·"). The period total, By project, By model and the project group headers follow it; the Today row and the 7 day bars don't. Group headers show the period but aren't clickable (they're already buttons). `spend.periods` (`usage.PERIODS` = 1, 7, 30) holds `cost`, `tokens`, `byProject` and `byModel` per period, by calendar days ending today (1 = today). Rejected: 90 days, dropped for Today.
- Limits view: "Limits · Remaining / Used" switch (`csd:limitView`, default used). Remaining shows `100 − pct` "left", the bar fills by remaining and the pace tick moves to `100 − elapsed`; bar colour still follows used %. It no longer drives the menu bar. Like every `csd:*` key it resets in the Mac app on each launch (new port, new origin).
- Spend unit: the section heading is the switch, "Spend / Tokens", each word a button, the chosen one in the accent colour (`csd:spendUnit`). It flips Today, 7 days, the day bars, By project and the group headers; By model shows `tokenShare`. `spend` therefore carries `todayTokens`, `weekTokens` and `tokens` on each day and project. Tokens count all four kinds, cache reads included (as on the cards), so totals reach billions (`fmtTokens` has a `B` step). Cards show both. Rejected: a small `$ · Tokens` pair at the heading's edge, because it went unnoticed.
- Layout: the sidebar is a fixed 300px column that never stacks, and `body` has `min-width: 960px`, because stacking stretched the usage boxes full width. It sticks under the header via `--head-h`, set by a ResizeObserver because the header wraps to two rows near 960px.
- Removed on purpose: the "Started with" block and the asks/tools/files `<details>` row; from the usage app, the pace chart, token table, Usage window, CSV export, widgets, digests, quiet hours and self-update.
- Known gaps: card cost leaves out subagent logs (cards don't sum to the sidebar); the countdown can go negative while offline; in the Mac app, `csd:*` preferences reset on each launch because the port (and so the origin) changes.

## Toolbar

- Compact: icon `#compact` (`csd:compact`) adds `body.compact`, which hides each card's `.context` (Latest ask, Claude's last reply), leaving title, chips and footer. Pure CSS.
- Text size: `#large` ("aA", `csd:large`, off by default) adds `body.large`: `zoom: 1.15` on `main` and on the sidebar's children (not the sticky `aside` itself, so its `top` stays right), sidebar column 330px. Zoom because font sizes are px everywhere. The header keeps its size.
- Search: in `.search-slot` (`flex: 1`, `min-width: 140px`), centered in the free space between the stats and the Group label; grows to 232px (the whole placeholder) when there's room and 280px on focus. Its flex basis is 0, so it never makes the 1280px bar wrap; the bar's column gap is 10px for the same reason.

## Asleep chats

- Desktop stops a chat's process when it goes idle, so it drops out of `~/.claude/sessions/`; without these the dashboard looks empty. `asleep_desktop()` adds every unarchived chat from `claude-code-sessions/*/*/local_*.json` (`cliSessionId` → transcript, `title`, `createdAt`, `lastActivityAt`, `isArchived`), skipping any already in the registry.
- They get a stable negative stand-in pid (from the `local_…` id) to key cards and `find()`; the POST route accepts `-?\d+` for it. Status `asleep` (`--sleep`); Open uses the Desktop deep link, which wakes the chat; no Close (the server refuses it too).
- Toolbar knob `#asleep`, labelled "Sleepers", shows them. Off on every load, so it isn't saved (an old `csd:asleep` key is ignored); the card's status chip still says "Asleep".

## Groups

- Alt-clicking a group header applies that group's new collapsed/expanded state to every group (any grouping mode).
- Project groups have an "Explorer" / "Finder" chip (folder icon + label, accent coloured so it stands out) after the path (`.reveal`, a `span role="button"` because it sits inside the header `<button>`): it POSTs `/api/reveal/<pid>` for the group's first session, and `reveal_folder()` opens that session's cwd in Explorer (`os.startfile`) or Finder (`open`). None on the Desktop scratch group, whose sessions don't share a folder.
- Project names: `~` + the path relative to home; a folder outside home (`C:\src\…`) is its full path.

## Cards

- Clicking anywhere on a card does what its primary button does (Open, Open in Desktop, Attach or Resume): the `#root` click handler falls back to the card's `data-act="open"` button. Not when the click hits a link, a button or the Close overlay, or ends a text selection; the reply block still expands on click.
