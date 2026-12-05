#!/usr/bin/env bash
set -euo pipefail
sdk="${ANDROID_HOME:?ANDROID_HOME not set}"
export PATH="$sdk/platform-tools:$sdk/emulator:$PATH"
id=org.agrinest.horticalc
apk="$1"
out="$2"
mkdir -p "$out"
out="$(cd "$out" && pwd)"
sdkmanager="$sdk/cmdline-tools/latest/bin/sdkmanager"
avdmanager="$sdk/cmdline-tools/latest/bin/avdmanager"
image="system-images;android-35;google_apis;x86_64"
echo "Checking Android emulator acceleration"
test -e /dev/kvm
sudo chmod 666 /dev/kvm
"$sdkmanager" "$image" "platform-tools" "emulator"
# Use a single absolute AVD home for both Android tools. The previous runner
# created an AVD in a different location than the emulator searched.
avd_root="$(mktemp -d "${RUNNER_TEMP:-/tmp}/horticalc-avd.XXXXXX")"
export ANDROID_USER_HOME="$avd_root/user"
export ANDROID_AVD_HOME="$ANDROID_USER_HOME/avd"
mkdir -p "$ANDROID_AVD_HOME"
printf 'no\n' | "$avdmanager" create avd -n horticalc-p0 -k "$image" --path "$ANDROID_AVD_HOME/horticalc-p0.avd" --force
"$avdmanager" list avd
"$sdk/emulator/emulator" -list-avds | tee "$out/avds.txt"
test -f "$ANDROID_AVD_HOME/horticalc-p0.ini"
grep -qx horticalc-p0 "$out/avds.txt"
"$sdk/emulator/emulator" -accel-check
"$sdk/emulator/emulator" -avd horticalc-p0 -no-window -no-audio -no-snapshot -gpu swiftshader_indirect -no-boot-anim > "$out/emulator.log" 2>&1 &
emulator_pid=$!
cleanup() {
  local status=$?
  if (( status != 0 )); then
    tail -100 "$out/emulator.log" || true
    adb devices -l || true
    timeout 15 adb logcat -d > "$out/failure-logcat.txt" 2>&1 || true
  fi
  if [[ -n "${canary_pid:-}" ]]; then kill "$canary_pid" 2>/dev/null || true; fi
  adb emu kill >/dev/null 2>&1 || true
  kill "$emulator_pid" 2>/dev/null || true
  return "$status"
}
trap cleanup EXIT
# Detect a crashed emulator immediately rather than hiding its log for 4 min.
for attempt in $(seq 1 120); do
  kill -0 "$emulator_pid" || { echo "Emulator exited before adb became ready"; exit 1; }
  if adb devices | grep -Eq '^emulator-[0-9]+[[:space:]]+device([[:space:]]|$)'; then break; fi
  sleep 2
done
adb devices -l
timeout 15 adb wait-for-device
for attempt in $(seq 1 180); do
  [[ "$(adb shell getprop sys.boot_completed | tr -d '\r')" == "1" ]] && break
  sleep 2
done
[[ "$(adb shell getprop sys.boot_completed | tr -d '\r')" == "1" ]]
# Prepare root on the disposable Google APIs emulator before installing or
# launching the app. Restarting adbd halfway through the test can sever its
# transport and invalidate collection of the isolation evidence.
prepare_root_transport() {
  local attempt uid
  for attempt in $(seq 1 6); do
    echo "Prepare emulator ADB root transport: attempt $attempt"
    if timeout 20 adb wait-for-device; then
      uid="$(timeout 10 adb shell id -u 2>/dev/null | tr -d '\r')" || uid=""
      if [[ "$uid" == "0" ]]; then
        echo "P0_ADB_ROOT_READY"
        return 0
      fi
      # adb root itself restarts adbd. A closed transport is not success:
      # the next iteration must independently prove a live UID 0 shell.
      if ! timeout 15 adb root; then
        echo "ADB root request interrupted; checking actual transport state"
      fi
    fi
    sleep 3
  done
  echo "Could not establish a live root ADB transport" >&2
  return 1
}
prepare_root_transport
[[ "$(adb shell getprop sys.boot_completed | tr -d '\r')" == "1" ]]
adb shell input keyevent 82
adb install "$apk"
# Start the real network probe in the app process, not the adb shell domain.
mkdir -p "$out/canary"
printf 'HORTICALC_P0_NETWORK_CANARY\n' > "$out/canary/probe.txt"
python3 -m http.server 18765 --bind 127.0.0.1 --directory "$out/canary" > "$out/canary-server.log" 2>&1 &
canary_pid=$!
for attempt in $(seq 1 20); do
  curl -fs http://127.0.0.1:18765/probe.txt >/dev/null && break
  sleep 1
done
curl -fs http://127.0.0.1:18765/probe.txt >/dev/null
adb shell cmd connectivity airplane-mode disable
adb shell svc wifi enable
adb shell svc data enable
# Enabling the radios is asynchronous. Wait for an actual host response before
# starting the independent TCP baseline from the installed app's own UID.
for attempt in $(seq 1 60); do
  if printf 'GET /probe.txt HTTP/1.0\r\n\r\n' | timeout 5 adb shell nc -w 3 10.0.2.2 18765 > "$out/network-ready.txt" &&
      grep -q HORTICALC_P0_NETWORK_CANARY "$out/network-ready.txt"; then
    break
  fi
  sleep 2
done
grep -q HORTICALC_P0_NETWORK_CANARY "$out/network-ready.txt"
adb shell ip route > "$out/connected-routes.txt"
adb shell dumpsys connectivity > "$out/connected-connectivity.txt"
# The local host is preferred; also test a known reachable public HTTPS TCP
# endpoint if the emulator NAT alias is unavailable. No payload or user data.
public_ip="$(getent ahostsv4 github.com | awk 'NR==1 { ip=$1 } END { print ip }')"
[[ "$public_ip" =~ ^[0-9]+(\.[0-9]+){3}$ ]]
curl --fail --silent --show-error --max-time 15 --resolve "github.com:443:$public_ip" https://github.com/ -o /dev/null
endpoints="10.0.2.2:18765,$public_ip:443"
adb shell am start -n "$id/.MainActivity" --es p0_network_stage connected --es p0_network_endpoints "$endpoints"
wait_report() {
  local name="$1"
  for attempt in $(seq 1 150); do
    if adb shell run-as "$id" cat "files/failed.json" > "$out/failed.json" 2>/dev/null; then
      cat "$out/failed.json"; return 1
    fi
    if adb shell run-as "$id" cat "files/$name.json" > "$out/$name.json" 2>/dev/null; then
      python3 -m json.tool "$out/$name.json" && return 0
    fi
    sleep 2
  done
  adb logcat -d > "$out/logcat.txt"
  return 1
}
wait_report connected
wait_report network-connected
adb exec-out screencap -p > "$out/connected.png"
# Require a genuine successful TCP connection from this process before
# isolation. Do not interpret missing connectivity as an offline success.
endpoint="$(python3 - "$out/network-connected.json" <<'PY'
import json
import sys
from pathlib import Path
report = json.loads(Path(sys.argv[1]).read_text())
assert report["connected"] is True, report
assert report["uid"] >= 10000 and report["pid"] > 0
print(report["endpoint"])
PY
)"
adb shell am force-stop "$id"
# Do not restart adbd while the application acceptance run is in progress.
timeout 30 adb wait-for-device
[[ "$(adb shell id -u | tr -d '\r')" == "0" ]]
app_uid="$(adb shell run-as "$id" id -u | tr -d '\r')"
[[ "$app_uid" =~ ^[0-9]+$ && "$app_uid" -ge 10000 ]]
python3 - "$out/network-connected.json" "$app_uid" <<'PY'
import json
import sys
from pathlib import Path
assert json.loads(Path(sys.argv[1]).read_text())["uid"] == int(sys.argv[2])
PY
# Deny every non-loopback IPv4/IPv6 packet owned by the installed app UID.
# Other runner processes and the ADB control connection are not modified.
for firewall in iptables ip6tables; do
  adb shell "$firewall -I OUTPUT 1 ! -o lo -m owner --uid-owner $app_uid -j REJECT"
  adb shell "$firewall -C OUTPUT ! -o lo -m owner --uid-owner $app_uid -j REJECT"
  adb shell "$firewall -L OUTPUT -n -v" > "$out/$firewall-before.txt"
done
adb shell cmd connectivity airplane-mode enable
adb shell svc wifi disable
adb shell svc data disable
adb shell settings get global airplane_mode_on | tr -d '\r' | grep -qx 1
adb shell dumpsys connectivity > "$out/offline-connectivity.txt"
verify_isolation() {
  local stage="$1"
  for firewall in iptables ip6tables; do
    adb shell "$firewall -C OUTPUT ! -o lo -m owner --uid-owner $app_uid -j REJECT"
    adb shell "$firewall -L OUTPUT -n -v" > "$out/$firewall-$stage.txt"
  done
  printf 'P0_ANDROID_UID_EGRESS_BLOCKED stage=%s uid=%s\n' "$stage" "$app_uid"
}
verify_isolation before-relaunch
adb shell am start -n "$id/.MainActivity" --es p0_network_stage relaunch --es p0_network_endpoints "$endpoint"
wait_report relaunch
wait_report network-relaunch
verify_isolation after-relaunch
# ADB transport can briefly disconnect even though the isolated app completed.
# Verify the saved results first, then acquire every required evidence file.
python3 - "$out" <<'PY'
import json
import sys
from pathlib import Path
root = Path(sys.argv[1])
a = json.loads((root / "connected.json").read_text())
b = json.loads((root / "relaunch.json").read_text())
assert a["platform"] == b["platform"] == "android"
assert a["ui"] and b["ui"] and b["parity"] and b["reopened"]
safety_a = a["uiResult"]["sessionSafety"]
safety_b = b["uiResult"]["sessionSafety"]
assert safety_a == safety_b, "C15 session safety changed after cold relaunch"
acid_a = a["uiResult"]["acidSessionSafety"]
acid_b = b["uiResult"]["acidSessionSafety"]
assert acid_a == acid_b, "C16.7 acid session safety changed after cold relaunch"
assert acid_a["restored_receipt"] and acid_a["disconnect_latched"] and acid_a["hardware_command"] is False
assert safety_a["modes"] == ["proportional", "fixed_session", "target_ec", "hybrid"]
assert safety_a["fault_reasons"] == [
    "insufficient_main_flow",
    "A:invalid_sample_quality_or_unit",
    "communication_lost",
    "A:session_inventory_exhausted",
    "previous_stop_latched",
    "main:invalid_sample_time",
    "A:invalid_sample_time",
    "B:missing_meter_or_sample",
    "A:counter_discontinuity",
    "pressure:invalid_or_outside_limits",
    "level:invalid_or_outside_limits",
    "temperature:invalid_or_outside_limits",
]
assert safety_a["trace_latched"] is True and safety_a["recipe_preserved"] is True
assert safety_a["hardware_command"] is False and safety_a["physical_validation"] is False
assert a["fertilizers"] == b["fertilizers"]
for report in (a, b):
    ble = report["ble"]
    assert all(ble[key] is True for key in ("bridge", "signature", "tamper_rejected", "invalid_binding_rejected", "checkpoint"))
    assert ble["physical_gatt_verified"] is False
    assert ble["core_signature_verified"] is True
assert a["ble"]["checkpoint_reopened"] is False and b["ble"]["checkpoint_reopened"] is True
print("C10_NATIVE_BLE_BRIDGE_CRYPTO_CHECKPOINT_PASS; physical GATT not verified")
assert a["uiResult"]["fingerprint"] == b["uiResult"]["fingerprint"], "UI input fingerprint changed"
print("WebView online hint (diagnostic only):", b["onlineSignal"])
network_a = json.loads((root / "network-connected.json").read_text())
network_b = json.loads((root / "network-relaunch.json").read_text())
assert network_a["connected"] is True and network_b["connected"] is False
assert network_a["uid"] == network_b["uid"]
assert network_a["pid"] != network_b["pid"], "No cold restart"
assert len(network_b["attempts"]) == 1
assert network_b["attempts"][0]["endpoint"] == network_a["endpoint"]
assert network_b["attempts"][0]["connected"] is False
assert network_b["attempts"][0]["error"], "Missing native socket failure evidence"
print("P0_ANDROID_NUMERIC_AND_NATIVE_NETWORK_ASSERTIONS_PASS")
PY

capture_evidence() {
  local destination="$1"
  shift
  local attempt
  for attempt in $(seq 1 6); do
    echo "Collecting $(basename "$destination"), attempt $attempt"
    if timeout 20 adb wait-for-device; then
      if timeout 25 adb "$@" > "$destination.tmp"; then
        if [[ -s "$destination.tmp" ]]; then
          mv "$destination.tmp" "$destination"
          return 0
        fi
      fi
    fi
    adb devices -l
    sleep 3
  done
  echo "Failed to collect required evidence: $destination" >&2
  return 1
}
capture_evidence "$out/offline.png" exec-out screencap -p
python3 - "$out/offline.png" <<'PY'
import sys
from pathlib import Path
data = Path(sys.argv[1]).read_bytes()
assert data.startswith(bytes.fromhex("89504e470d0a1a0a")), "Invalid PNG screenshot"
assert data.endswith(bytes.fromhex("0000000049454e44ae426082")), "Incomplete PNG screenshot"
PY
capture_evidence "$out/logcat.txt" logcat -d
# Reconfirm the app UID rules after evidence collection. Never restore internet
# or substitute synthetic evidence to pass this acceptance gate.
verify_isolation after-evidence
echo "P0_ANDROID_INSTALLED_OFFLINE_PASS"
rm -f "$out/failed.json"
