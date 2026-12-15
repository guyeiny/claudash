# History

How decisions were reached. Newest first within each section. `CLAUDE.md` holds only the current rules.

## Usage sidebar

- **2026-11-29 · Merge usage with sessions.** Guy asked for one overview of usage and open sessions, built on this repo, after comparing it with israelio/claude-usage-widget. A clickable mockup offered A (usage strip above the cards) and B (usage sidebar); Guy picked B. Dropped from the usage app: pace chart, token table, Usage window, CSV export, widgets, digests, quiet hours, self-update; alerts kept as thresholds plus "will run out". Rejected approaches: linking the usage app's Swift `UsageCore` into the Mac app (two languages, Mac-only), reading the usage app's snapshot file (needs that app running). Picked: port the needed logic to stdlib Python (`usage.py`).
- **2026-11-29 · Min width, no stacking.** In the mockup the sidebar stacked under 900px and the usage boxes went full width; Guy flagged it, so the sidebar never stacks and the page/window minimum is 960px.
- **2026-11-29 · Built and verified.** Live fetch worked with `/usr/bin/python3` 3.9 and no Keychain prompt. The browser was checked at 1280 and 960, light and dark. The Mac app was checked via System Events: menu bar title, the 960 minimum, alerts with a temporary 1 % threshold (posted once, not again after relaunch). Not verified: that the banner shows on screen (depends on notification permission). README screenshots weren't retaken (the browser pane only gives low-res captures).
- **2026-11-29 · Review fixes.** A fresh whole-branch review found a `CostIndex` race (reproduced with two threads), a short `Retry-After` causing a 60 s fetch loop, `http.client` errors escaping without back-off, a failed `/profile` hiding fresh usage and blanking the menu bar, "will run out" alerts on early bursts, and alert ids changing with `resets_at` jitter. All were fixed with tests that failed first. An odd API shape breaking `/api/usage` was moved up from minor and fixed too. Deferred minors are listed under Known gaps in `CLAUDE.md`.
- **2026-11-29 · Spend period and unit.** Another session added the 7 → 30 → 90 day cycle and the Spend / Tokens switch. A small `$ · Tokens` pair at the heading's edge was tried first; Guy didn't notice the `$`, so the heading words became the switch.
- **2026-12-03 · Today/7/30 periods and Remaining/Used.** Guy asked for the period labels (spend card, By project, By model) to be highlighted and clickable, cycling Today → 7 → 30 days. 90 days was dropped. He chose one shared period, still driven by the picker on the graph card. He also asked for a Remaining / Used switch next to Limits that the menu bar follows. By model now has per-period shares (`periods[*].byModel`). Verified in the browser at 1280: cycling, label text, group header text, Remaining showing `100 − pct`. The Mac app was built, but its menu bar switch wasn't checked on screen.

## Toolbar

- **2026-11-29 · Compact came back.** Removed with the usage sidebar, then restored at Guy's request; it now hides Latest ask and Claude's last reply.
- **2026-11-29 · Larger text.** Guy asked for a small/large text toggle. Done with CSS `zoom` (sizes are px everywhere). The new button wrapped the 1280px toolbar, so the search box shrank to 140px and the gap to 10px; another session later made the search slot flexible and centered it.

## Asleep chats

- **2026-11-29 · Open returned "not found".** Guy reported that asleep chats (e.g. "Morning: sessions with uncommitted changes") answered "not found" on click. Cause: the POST route checked `isdigit()`, which rejects their negative stand-in pids. Fixed to `-?\d+`; `tests/test_server_actions.py` reproduced it first. Verified by opening that chat through the running app.
- **2026-11-29 · Keep them, off by default.** Guy wondered whether asleep chats are needed, then kept them. Another session renamed the toggle "Sleepers" and made it off on every load.

## Cards

- **2026-11-29 · Click a card to open.** Added by another session: a click anywhere on a card runs its primary button.

## Mac app

- **2026-11-30 · DMG with a drawn background.** Guy asked for a DMG with a background based on what the app does, not too busy. Picked hdiutil + Finder AppleScript (create-dmg not installed, no new dependency) and a background drawn in Swift like the icon: warm paper, the icon's gauge arc bending from the app to Applications as the arrow, one hint line. Light, not dark, because Guy's Mac is in light mode and Finder's label colour doesn't follow the background. First build: Finder kept its own window size and the bounds didn't count the title bar, so the hint was cut off; fixed by setting bounds again after a reopen and adding 28 pt. Verified by mounting the DMG and screenshotting the window. Not checked: dark mode, another Mac.
- **2026-11-30 · Build vs build release.** Guy: "build" builds just the app, "build release" builds the DMG too. Signing to be discussed later.
- **2026-12-14 · Dock click reopens the window.** Guy reported that clicking the Dock icon with the window closed showed the running dot but no window. Cause: no `applicationShouldHandleReopen`, so the reopen event only activated the hidden app. Added it, calling `showDashboard()`. Verified by hiding through the status item and sending `open` (the same reopen event): window back, app frontmost. Not tried: a real Dock click.

- **2026-12-15 · Ice hid the gauge: run from /Applications.** Guy reported that Ice (his build is an early `leonardovida/icey` fork, 0.11.13-dev.2a, on macOS 27.2.1) did not recognize the menu bar icon and hid it. Ice hides on macOS 27 by giving MenuBarAgent an allowlist of bundle ids and lists items over Accessibility. Tested with a throwaway app holding the same allowlist (`MBAssessmentModeAssertion`): Dropbox stayed when allowed, the dashboard run from `build/` did not. Tried and ruled out on copies run from `build/`: Developer ID signing, `LSUIElement`, allowing the process name. The same unchanged ad-hoc build run from `/Applications` stayed visible. Reason found in `group.com.apple.controlcenter` `trackedApplications`: apps outside `/Applications` have `menuItemLocations` of kind `adhocBinary` (a path), the rest `bundle`. Second cause of "not recognized": the running instance had been started 79 s before `build.sh` replaced its bundle, and such a process answers every Accessibility call with -25211. Installed to `/Applications` and relaunched; verified with the stand-in allowlist. Open: whether `~/Applications` counts (test apps there were filed as ad-hoc). Guy then asked for `build.sh` to install after each build: it now quits a running copy (Apple Event quit, so the server stops too), builds, copies to `/Applications` and reopens the app if it was running. Verified by running it with the app open: old pid gone, new one running from `/Applications`, one server, Accessibility answering. Guy then tested the installed app with Ice running: the gauge works as expected, both when Ice shows it and when Ice hides it.

## README

- 2026-12-13: Guy asked to refresh the README and screenshots for the menu bar, usage sidebar and keyboard shortcut. Regenerated the three demo screenshots (the first pass came out all dark and mid fade-in, so the recipe now forces the colour scheme and reduced motion), added a menu bar crop `docs/menubar.png` from the running app, and documented Remaining/Used, Spend/Tokens, period cycling, Sleepers, compact/large text, card click, alerts, the shortcut and the DMG.
- 2026-12-13: Repo renamed on GitHub to `claudash`. Guy asked to credit the original: README now says it is forked from yanivb-wix/claude-sessions-dashboard (the GitHub fork parent).
- 2026-12-13: Guy asked to also credit israelio/claude-usage-widget: README says the quota code in `usage.py` is ported from it.
