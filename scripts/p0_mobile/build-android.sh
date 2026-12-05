#!/usr/bin/env bash
# Build the installable Android debug APK and the unsigned release bundle.
set -euo pipefail
if [[ $# != 3 ]]; then
  echo "Usage: bash $0 WEB_BUNDLE NEW_PROJECT OUTPUT_DIRECTORY" >&2
  exit 2
fi

scripts="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
project="$2"
output="$3"
bash "$scripts/prepare.sh" android "$1" "$project"
(cd "$project/android" && ./gradlew --no-daemon assembleDebug bundleRelease)
mkdir -p "$output"
cp "$project/android/app/build/outputs/apk/debug/app-debug.apk" "$output/HortiCalc-android-debug.apk"
cp "$project/android/app/build/outputs/bundle/release/app-release.aab" "$output/HortiCalc-android-unsigned.aab"
cp "$project/package-lock.json" "$output/android-package-lock.json"
