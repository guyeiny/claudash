#!/bin/sh
# Builds "Claude Sessions Dashboard.app" in build/ with server.py, index.html and demo/ bundled,
# then installs it in /Applications and reopens it if it was running.
set -e
cd "$(dirname "$0")/.."
APP="build/Claude Sessions Dashboard.app"
DEST="/Applications/Claude Sessions Dashboard.app"
# Quit a running copy first: a process whose bundle is replaced under it refuses every Accessibility call.
WAS_RUNNING="$(pgrep -f "Claude Sessions Dashboard.app/Contents/MacOS/" || true)"
if [ -n "$WAS_RUNNING" ]; then
  osascript -e 'quit app id "local.claude-sessions-dashboard"' || true
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    pgrep -f "Claude Sessions Dashboard.app/Contents/MacOS/" >/dev/null || break
    sleep 0.5
  done
fi
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources/server"
cp mac-app/Info.plist "$APP/Contents/"
cp server.py usage.py index.html "$APP/Contents/Resources/server/"
cp -R demo "$APP/Contents/Resources/server/"
# App icon: mac-app/icon.png (drawn by make-icon.swift) -> AppIcon.icns
ICONSET="$(mktemp -d)/AppIcon.iconset"; mkdir -p "$ICONSET"
for s in 16 32 128 256 512; do
  sips -z $s $s mac-app/icon.png --out "$ICONSET/icon_${s}x${s}.png" >/dev/null
  sips -z $((s*2)) $((s*2)) mac-app/icon.png --out "$ICONSET/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o "$APP/Contents/Resources/AppIcon.icns"
swiftc -O -o "$APP/Contents/MacOS/ClaudeSessionsDashboard" mac-app/main.swift
codesign --force --sign - "$APP"
echo "Built $APP"
# Run it from /Applications: on macOS 27 a menu bar manager hides the gauge of an app run from anywhere else.
rm -rf "$DEST"
cp -R "$APP" "$DEST"
echo "Installed $DEST"
[ -z "$WAS_RUNNING" ] || open "$DEST"
