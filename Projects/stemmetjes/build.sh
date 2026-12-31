#!/bin/bash
# Builds Stemmetjes.app next to this script. The old build stays, as Stemmetjes.app.<time stamp>.
# After a new build: quit Stemmetjes from its menu, and open it again.
set -e
cd "$(dirname "$0")"
swiftc -O -swift-version 5 main.swift -o Stemmetjes.bin
if [ ! -f AppIcon.icns ]; then
	ICONS="$(mktemp -d)/AppIcon.iconset"
	swift make_icon.swift "$ICONS"
	iconutil -c icns -o AppIcon.icns "$ICONS"
fi
[ -d Stemmetjes.app ] && mv Stemmetjes.app "Stemmetjes.app.$(date +%Y%m%d-%H%M%S)"
mkdir -p Stemmetjes.app/Contents/MacOS Stemmetjes.app/Contents/Resources
mv Stemmetjes.bin Stemmetjes.app/Contents/MacOS/Stemmetjes
cp AppIcon.icns Stemmetjes.app/Contents/Resources/
cat > Stemmetjes.app/Contents/Info.plist <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleIdentifier</key><string>nl.t0mm1e.stemmetjes</string>
<key>CFBundleName</key><string>Stemmetjes</string>
<key>CFBundleExecutable</key><string>Stemmetjes</string>
<key>CFBundleIconFile</key><string>AppIcon</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleShortVersionString</key><string>0.1</string>
<key>LSMinimumSystemVersion</key><string>27.0</string>
<key>LSUIElement</key><true/>
</dict></plist>
EOF
codesign --force -s - Stemmetjes.app
echo "klaar: $(pwd)/Stemmetjes.app"
