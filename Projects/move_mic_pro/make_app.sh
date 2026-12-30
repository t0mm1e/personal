#!/bin/bash
# Builds "Move MIC PRO.app" next to this script. The app does nothing but start move_mic_pro.py and wait for it: macOS
# gives access to removable disks and the local network to an app, and not to a bare script that launchd starts.
#
# It is a bit of C, and not an AppleScript applet like Transcribe MIC PRO.app. All applets have the same UUID, and macOS
# goes by that for the local network: it asked about Transcribe MIC PRO, and went on blocking this one.
#
# Needed once. After a new build macOS asks for that access again; the old build stays, with a time stamp.
#
# https://claude.ai/chat/7de6cb58-508a-3a7d-bfad-8ef4f34919ce
set -e
cd "$(dirname "$0")"
APP="Move MIC PRO.app"
[ -d "$APP" ] && mv "$APP" "$APP.$(date +%Y%m%d-%H%M%S)"
mkdir -p "$APP/Contents/MacOS"
cc -Wall -Wextra -Os -o "$APP/Contents/MacOS/move_mic_pro" -x c - <<'C'
#include <spawn.h>
#include <sys/wait.h>
extern char **environ;
int main(void) {
	char *command[] = {"/bin/sh", "-c", "exec /usr/bin/python3 \"$HOME/Projects/move_mic_pro/move_mic_pro.py\""
		" 2>>\"$HOME/Library/Logs/move-mic-pro.log\"", 0};
	pid_t script;
	int status = 1;
	if (posix_spawn(&script, command[0], 0, 0, command, environ) == 0)
		waitpid(script, &status, 0);  // as long as this runs, macOS sees what the script does as done by this app
	return status != 0;
}
C
cat > "$APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>CFBundleIdentifier</key>
	<string>nl.t0mm1e.move-mic-pro</string>
	<key>CFBundleName</key>
	<string>Move MIC PRO</string>
	<key>CFBundleExecutable</key>
	<string>move_mic_pro</string>
	<key>CFBundlePackageType</key>
	<string>APPL</string>
	<key>CFBundleShortVersionString</key>
	<string>2</string>
	<key>LSUIElement</key>
	<true/>
	<key>NSRemovableVolumesUsageDescription</key>
	<string>Om de opnames van je MIC PRO te halen.</string>
	<key>NSLocalNetworkUsageDescription</key>
	<string>Om de opnames van je MIC PRO op GREENSTORAGE te zetten.</string>
</dict>
</plist>
PLIST
plutil -lint -s "$APP/Contents/Info.plist"
codesign --force -s - "$APP"
echo "klaar: $(pwd)/$APP"
