#!/bin/bash
# Builds "Move MIC PRO.app" next to this script. The app does nothing but start move_mic_pro.py: macOS gives access to
# removable disks and the local network to an app, and not to a bare script that launchd starts.
# Needed once. After a new build macOS asks for that access again; the old build stays, with a time stamp.
#
# https://claude.ai/chat/7de6cb58-508a-3a7d-bfad-8ef4f34919ce
set -e
cd "$(dirname "$0")"
APP="Move MIC PRO.app"
[ -d "$APP" ] && mv "$APP" "$APP.$(date +%Y%m%d-%H%M%S)"
osacompile -o "$APP" <<'SCRIPT'
try
	do shell script "exec /usr/bin/python3 \"$HOME/Projects/move_mic_pro/move_mic_pro.py\" 2>>\"$HOME/Library/Logs/move-mic-pro.log\""
end try
SCRIPT
PLIST="$APP/Contents/Info.plist"
plutil -replace CFBundleIdentifier -string nl.t0mm1e.move-mic-pro "$PLIST"
plutil -replace LSUIElement -bool true "$PLIST"  # no icon in the Dock
plutil -replace NSRemovableVolumesUsageDescription -string "Om de opnames van je MIC PRO te halen." "$PLIST"
plutil -replace NSLocalNetworkUsageDescription -string "Om de opnames van je MIC PRO op GREENSTORAGE te zetten." "$PLIST"
codesign --force -s - "$APP"
echo "klaar: $(pwd)/$APP"
