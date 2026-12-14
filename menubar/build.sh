#!/bin/zsh
# Builds "5090 Menu.app" next to this script (needs Xcode Command Line Tools: xcode-select --install).
set -e
DIR="${0:A:h}"
APP="$DIR/5090 Menu.app"
mkdir -p "$APP/Contents/MacOS"
cat > "$APP/Contents/Info.plist" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>5090 Menu</string>
  <key>CFBundleIdentifier</key><string>com.aihub.pc5090menu</string>
  <key>CFBundleExecutable</key><string>PC5090Menu</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>LSUIElement</key><true/>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
</dict></plist>
EOF
swiftc -O -o "$APP/Contents/MacOS/PC5090Menu" "$DIR/PC5090Menu.swift"
codesign --force --sign - "$APP"
echo "Built $APP"
