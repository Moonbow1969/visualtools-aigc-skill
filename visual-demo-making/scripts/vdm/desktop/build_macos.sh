#!/bin/bash
# Build + install the desktop helpers on a target Mac. Usage:  build_macos.sh [ssh-host]   (default: this machine)
#   ~/.vdm/VDMAgent.app   GUI-session agent (capture + AX + input) — needs the user's Accessibility + Screen Recording grants
#   ~/.vdm/vdmctl         CLI for debugging over SSH (menus only; windows are invisible to AX from an SSH session)
# The agent keeps its grants only while its code hash is unchanged (ad-hoc signature), so it is rebuilt only when
# core.swift/agent_main.swift changed (FORCE_AGENT=1 to force). After a rebuild the user must re-enable both toggles.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
HOST="${1:-}"
run() { if [ -n "$HOST" ]; then ssh "$HOST" "$@"; else bash -c "$*"; fi; }
put() { if [ -n "$HOST" ]; then scp -q "$1" "$HOST:$2"; else cp "$1" "${2/#\~/$HOME}"; fi; }

run 'mkdir -p ~/.vdm/src'
for f in core.swift vdmctl_main.swift agent_main.swift; do put "$HERE/$f" "~/.vdm/src/$f"; done
# the newest CLT SDK can be ahead of the CLT compiler (mac-host 2026-11-08: SDK 27 vs Swift 6.3.3) → pin a 26.x SDK
run 'set -e; cd ~/.vdm/src
SDK=$(ls -d /Library/Developer/CommandLineTools/SDKs/MacOSX26*.sdk 2>/dev/null | sort -V | tail -1); [ -n "$SDK" ] || SDK=$(xcrun --show-sdk-path)
mkdir -p cli agent; cp core.swift cli/; cp vdmctl_main.swift cli/main.swift; cp core.swift agent/; cp agent_main.swift agent/main.swift   # top-level code must live in main.swift
swiftc -sdk "$SDK" -O -o ~/.vdm/vdmctl cli/core.swift cli/main.swift 2>&1 | grep -E "error" || true; test -x ~/.vdm/vdmctl
H=$(cat core.swift agent_main.swift | shasum | cut -c1-12)
APP=~/.vdm/VDMAgent.app
if [ "${FORCE_AGENT:-0}" != 1 ] && [ -x "$APP/Contents/MacOS/VDMAgent" ] && [ -f "$APP/Contents/Resources/src.sha" ] && [ "$(cat "$APP/Contents/Resources/src.sha")" = "$H" ]; then
  echo "VDMAgent unchanged ($H) — kept (grants stay valid)"; exit 0; fi
pkill -x VDMAgent 2>/dev/null || true
rm -rf "$APP"; mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
swiftc -sdk "$SDK" -O -o "$APP/Contents/MacOS/VDMAgent" agent/core.swift agent/main.swift 2>&1 | grep -E "error" || true
test -x "$APP/Contents/MacOS/VDMAgent" || { echo "VDMAgent build FAILED"; rm -rf "$APP"; exit 1; }
cat > "$APP/Contents/Info.plist" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleIdentifier</key><string>com.frederickpi.vdmagent</string>
<key>CFBundleName</key><string>VDMAgent</string>
<key>CFBundleExecutable</key><string>VDMAgent</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleShortVersionString</key><string>1.0</string>
<key>LSUIElement</key><true/>
<key>LSMinimumSystemVersion</key><string>14.0</string>
<key>NSScreenCaptureUsageDescription</key><string>Records demo videos for visual-demo-making.</string>
</dict></plist>
PL
echo "$H" > "$APP/Contents/Resources/src.sha"
codesign --force --sign - --identifier com.frederickpi.vdmagent "$APP"
echo "built VDMAgent $H — the user must (re-)enable it under Accessibility and Screen & System Audio Recording"'
