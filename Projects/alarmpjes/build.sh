#!/bin/bash
# Builds Alarmpjes.app next to this script. The old build stays, as Alarmpjes.app.<time stamp>.
# After a new build: quit Alarmpjes from its menu, and open it again.
set -e
cd "$(dirname "$0")"
swiftc -O -swift-version 5 main.swift -o Alarmpjes.bin
if [ ! -f AppIcon.icns ]; then
	ICONS="$(mktemp -d)/AppIcon.iconset"
	swift make_icon.swift "$ICONS"
	iconutil -c icns -o AppIcon.icns "$ICONS"
fi
[ -d sounds ] || swift make_sounds.swift sounds
[ -d Alarmpjes.app ] && mv Alarmpjes.app "Alarmpjes.app.$(date +%Y%m%d-%H%M%S)"
mkdir -p Alarmpjes.app/Contents/MacOS Alarmpjes.app/Contents/Resources
mv Alarmpjes.bin Alarmpjes.app/Contents/MacOS/Alarmpjes
cp AppIcon.icns sounds/*.wav Alarmpjes.app/Contents/Resources/
cat > Alarmpjes.app/Contents/Info.plist <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleIdentifier</key><string>nl.t0mm1e.alarmpjes</string>
<key>CFBundleName</key><string>Alarmpjes</string>
<key>CFBundleExecutable</key><string>Alarmpjes</string>
<key>CFBundleIconFile</key><string>AppIcon</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleShortVersionString</key><string>0.2</string>
<key>LSMinimumSystemVersion</key><string>14.0</string>
<key>LSUIElement</key><true/>
</dict></plist>
EOF
codesign --force -s - Alarmpjes.app
echo "klaar: $(pwd)/Alarmpjes.app"
