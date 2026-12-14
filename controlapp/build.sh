#!/bin/zsh
# Builds "5090 Control.app" next to this script (needs Xcode Command Line Tools: xcode-select --install).
set -e
DIR="${0:A:h}"
HUB="${DIR:h}"
APP="$DIR/5090 Control.app"
PORT=$(/usr/bin/python3 -c "import json,sys; print(int(json.load(open(sys.argv[1])).get('app_port', 5090)))" "$HUB/config.json" 2>/dev/null || echo 5090)
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>5090 Control</string>
  <key>CFBundleDisplayName</key><string>5090 Control</string>
  <key>CFBundleIdentifier</key><string>com.aihub.control5090</string>
  <key>CFBundleExecutable</key><string>Control5090</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>ControlPort</key><integer>$PORT</integer>
  <key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
</dict></plist>
PLIST
swiftc -O -o "$APP/Contents/MacOS/Control5090" "$DIR/Control5090.swift"
# the icon: one drawing, scaled to the sizes macOS asks for
TMP=$(mktemp -d)
if swift "$DIR/make_icon.swift" "$TMP/icon.png" 2>/dev/null; then
  mkdir "$TMP/AppIcon.iconset"
  for s in 16 32 128 256 512; do
    sips -z $s $s "$TMP/icon.png" --out "$TMP/AppIcon.iconset/icon_${s}x${s}.png" >/dev/null
    sips -z $((s*2)) $((s*2)) "$TMP/icon.png" --out "$TMP/AppIcon.iconset/icon_${s}x${s}@2x.png" >/dev/null
  done
  iconutil -c icns "$TMP/AppIcon.iconset" -o "$APP/Contents/Resources/AppIcon.icns"
else
  echo "  (icon not drawn; the app works without it)"
fi
rm -rf "$TMP"
codesign --force --sign - "$APP"
echo "Built $APP"
