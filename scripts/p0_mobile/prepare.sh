#!/usr/bin/env bash
# Generate the native projects from pinned upstream Capacitor templates.
set -euo pipefail
if [[ $# != 3 || ( "$1" != ios && "$1" != android ) ]]; then
  echo "Usage: bash $0 {android|ios} WEB_BUNDLE NEW_PROJECT" >&2
  exit 2
fi
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
platform="$1"
bundle="$(cd "$2" && pwd)"
dest="$3"
[[ -s "$bundle/index.html" && -s "$bundle/product.zip" && -s "$bundle/bundle-integrity.json" ]] || {
  echo "Expected the complete offline web bundle from scripts/build_offline_web.py" >&2
  exit 1
}
mkdir -p "$dest"
if [[ -n "$(ls -A "$dest")" ]]; then
  echo "Choose an empty native project directory: $dest" >&2
  exit 1
fi
cd "$dest"
cp "$root/scripts/p0_mobile/package.json" .
cp "$root/scripts/p0_mobile/capacitor.config.json" .
cp -R "$bundle" www
npm install --no-audit --no-fund
if [[ "$platform" == ios ]]; then
  npx cap add ios --packagemanager SPM
  printf '\n' >> ios/App/App/AppDelegate.swift
  cat "$root/scripts/p0_mobile/AgrinestBle.swift" >> ios/App/App/AppDelegate.swift
  python3 - <<'PY'
from pathlib import Path
import plistlib
import re

app = Path("ios/App/App")
storyboard = app / "Base.lproj/Main.storyboard"
source = storyboard.read_text(encoding="utf-8")
source, count = re.subn(
    r'customClass="CAPBridgeViewController"\s+customModule="Capacitor"',
    'customClass="AgrinestBridgeViewController" customModule="App" customModuleProvider="target"',
    source,
)
assert count == 1, "Unexpected Capacitor bridge storyboard"
storyboard.write_text(source, encoding="utf-8")
# Capacitor 8.6's SPM template constructs its root controller in SceneDelegate,
# overriding the storyboard. Both launch paths must use the real BLE controller.
scene = app / "SceneDelegate.swift"
scene_source = scene.read_text(encoding="utf-8")
scene_source, count = re.subn(
    r'(window\?\.rootViewController\s*=\s*)CAPBridgeViewController\(\)',
    r'\1AgrinestBridgeViewController()',
    scene_source,
)
assert count == 1, "Unexpected Capacitor scene root controller"
scene.write_text(scene_source, encoding="utf-8")
info = app / "Info.plist"
with info.open("rb") as stream:
    values = plistlib.load(stream)
values["CFBundleDisplayName"] = "Agrinest NutriLab"
values["NSBluetoothAlwaysUsageDescription"] = "Read the explicitly selected irrigation gateway and send diagnostic receipt probes; no pump commands."
with info.open("wb") as stream:
    plistlib.dump(values, stream, sort_keys=False)
PY
else
  npx cap add android
  java_dir=android/app/src/main/java/org/agrinest/horticalc
  cp "$root/scripts/p0_mobile/AgrinestBle.java" "$java_dir/AgrinestBle.java"
  python3 - "$java_dir/MainActivity.java" <<'PY'
from pathlib import Path
import re
import sys

activity = Path(sys.argv[1])
source = activity.read_text(encoding="utf-8")
source, count = re.subn(
    r"(public class MainActivity extends BridgeActivity\s*\{)",
    r"""\1
    @Override
    public void onCreate(android.os.Bundle savedInstanceState) {
        registerPlugin(AgrinestBle.class);
        super.onCreate(savedInstanceState);
    }
""",
    source,
)
assert count == 1, "Unexpected Capacitor activity template"
activity.write_text(source, encoding="utf-8")
manifest = Path("android/app/src/main/AndroidManifest.xml")
source = manifest.read_text(encoding="utf-8")
assert source.count("</manifest>") == 1
permissions = """
    <uses-feature android:name="android.hardware.bluetooth_le" android:required="false" />
    <uses-permission android:name="android.permission.BLUETOOTH" android:maxSdkVersion="30" />
    <uses-permission android:name="android.permission.BLUETOOTH_ADMIN" android:maxSdkVersion="30" />
    <uses-permission android:name="android.permission.ACCESS_FINE_LOCATION" android:maxSdkVersion="30" />
    <uses-permission android:name="android.permission.BLUETOOTH_SCAN" android:usesPermissionFlags="neverForLocation" />
    <uses-permission android:name="android.permission.BLUETOOTH_CONNECT" />
"""
manifest.write_text(source.replace("</manifest>", permissions + "</manifest>"), encoding="utf-8")
PY
fi
npx cap sync "$platform"
