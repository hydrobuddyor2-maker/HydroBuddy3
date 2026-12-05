#!/usr/bin/env bash
set -euo pipefail
id=org.agrinest.horticalc
app="$1"
out="$2"
mkdir -p "$out"
out="$(cd "$out" && pwd)"
# Use a real installed iOS simulator runtime, never a desktop viewport.
udid="$(xcrun simctl list devices available -j | python3 -c 'import json,sys; d=json.load(sys.stdin)["devices"]; print(next(x["udid"] for k,v in sorted(d.items(),reverse=True) if ".iOS-" in k for x in v if x["isAvailable"] and "iPhone" in x["name"]))')"
xcrun simctl boot "$udid" || true
xcrun simctl bootstatus "$udid" -b
xcrun simctl install "$udid" "$app"
data="$(xcrun simctl get_app_container "$udid" "$id" data)"
wait_report() {
  local name="$1"
  for attempt in $(seq 1 150); do
    local failed
    failed="$(find "$data/Documents" "$data/Library" -name failed.json -type f -print -quit 2>/dev/null || true)"
    if [[ -n "$failed" ]]; then cp "$failed" "$out/failed.json"; cat "$failed"; return 1; fi
    local report
    report="$(find "$data/Documents" "$data/Library" -name "$name.json" -type f -print -quit 2>/dev/null || true)"
    if [[ -n "$report" ]]; then
      cp "$report" "$out/$name.json"
      python3 -m json.tool "$out/$name.json" && return 0
    fi
    sleep 2
  done
  xcrun simctl spawn "$udid" log show --last 10m --predicate 'eventMessage CONTAINS "P0_NATIVE"' > "$out/native.log" || true
  return 1
}
xcrun simctl launch "$udid" "$id"
wait_report connected
xcrun simctl io "$udid" screenshot "$out/connected.png"
xcrun simctl terminate "$udid" "$id"
# iOS simulator shares its host's network. This tests a cold relaunch of the
# bundled, CSP-local-only runtime, not a radio-level offline device.
xcrun simctl launch "$udid" "$id"
wait_report relaunch
xcrun simctl io "$udid" screenshot "$out/relaunch.png"
python3 - "$out" <<'PY'
import json
import sys
from pathlib import Path
root = Path(sys.argv[1])
a = json.loads((root / "connected.json").read_text())
b = json.loads((root / "relaunch.json").read_text())
assert a["platform"] == b["platform"] == "ios"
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
print("P0_IOS_SIMULATOR_RELAUNCH_PASS; radio isolation not verified")
PY
