#!/usr/bin/env bash
# Install the production offline web bundle on a paired development iPhone.
# Usage: bash scripts/p0_mobile/install-ios-device.sh WEB_BUNDLE TEAM_ID DEVICE_UDID [OUTPUT.ipa]
# Sign in to Xcode on the Mac first. Unlock the device and enable Developer Mode.
set -euo pipefail
if [[ $# != 3 && $# != 4 ]]; then
  echo "Usage: bash $0 WEB_BUNDLE TEAM_ID DEVICE_UDID [OUTPUT.ipa]" >&2
  exit 2
fi
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
bundle="$(cd "$1" && pwd)"
team="$2"
device="$3"
ipa="${4:-}"
if [[ -n "$ipa" && ( "$ipa" != *.ipa || -e "$ipa" || -L "$ipa" ) ]]; then
  echo "Choose a new output path ending in .ipa" >&2
  exit 2
fi
[[ -s "$bundle/index.html" ]] || { echo "Missing offline web index.html" >&2; exit 1; }
xcrun --find devicectl >/dev/null
work="$(mktemp -d)"
echo "Build directory: $work"
bash "$root/scripts/p0_mobile/prepare.sh" ios "$bundle" "$work/project"
xcodebuild -project "$work/project/ios/App/App.xcodeproj" -scheme App \
  -configuration Release -destination "platform=iOS,id=$device" \
  -derivedDataPath "$work/build" -allowProvisioningUpdates \
  -allowProvisioningDeviceRegistration CODE_SIGN_STYLE=Automatic \
  DEVELOPMENT_TEAM="$team" build
app="$work/build/Build/Products/Release-iphoneos/App.app"
codesign --verify --strict "$app"
identifier="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$app/Info.plist")"
xcrun devicectl device install app --device "$device" "$app"
xcrun devicectl device process launch --device "$device" "$identifier"
if [[ -n "$ipa" ]]; then
  [[ -s "$app/embedded.mobileprovision" ]] || { echo "Missing embedded device provisioning profile" >&2; exit 1; }
  mkdir "$work/Payload"
  ditto "$app" "$work/Payload/App.app"
  ditto -c -k --keepParent "$work/Payload" "$work/HortiCalc.ipa"
  cp -n "$work/HortiCalc.ipa" "$ipa"
  shasum -a 256 "$ipa"
fi
