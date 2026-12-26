#!/bin/bash
# Builds "Transcribe MIC PRO.app" next to this script. The app does nothing but start transcribe_mic_pro.py: macOS
# gives access to Documents and to a NAS to an app, and not to a bare script that launchd starts.
# Needed once. After a new build macOS asks for that access again; the old build stays, with a time stamp.
#
# https://claude.ai/chat/c6d977be-f643-3ab3-aa30-d26e8ef168a5
set -e
cd "$(dirname "$0")"
APP="Transcribe MIC PRO.app"
[ -d "$APP" ] && mv "$APP" "$APP.$(date +%Y%m%d-%H%M%S)"
osacompile -o "$APP" <<'SCRIPT'
try
	do shell script "exec /usr/bin/python3 \"$HOME/Projects/transcribe_mic_pro/transcribe_mic_pro.py\" 2>>\"$HOME/Library/Logs/transcribe-mic-pro.log\""
end try
SCRIPT
PLIST="$APP/Contents/Info.plist"
plutil -replace CFBundleIdentifier -string nl.t0mm1e.transcribe-mic-pro "$PLIST"
plutil -replace LSUIElement -bool true "$PLIST"  # no icon in the Dock
plutil -replace NSNetworkVolumesUsageDescription -string "Om 's nachts je MIC PRO-opnames op GREENSTORAGE te lezen." "$PLIST"
plutil -replace NSDocumentsFolderUsageDescription -string "Om de transcripties in Documents/Plaud te zetten." "$PLIST"
codesign --force -s - "$APP"
echo "klaar: $(pwd)/$APP"
