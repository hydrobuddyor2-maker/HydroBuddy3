"""Windows-only WinRT GATT transport for the existing non-executing PLC receipt probe."""

from __future__ import annotations

import base64
import json
import os
import queue
import subprocess
import sys
import threading
import time
from contextlib import contextmanager, suppress
from pathlib import Path

from .injection_session import (
    GatewayFrame,
    GatewayProof,
    GatewayReviewRequest,
    SimulationRequestTransfer,
    WindowsBLEProbeRequest,
    _unique_json_object,
    review_gateway_frame,
    simulation_request_packets,
    simulation_request_transfer,
)

# WinRT is part of Windows; no new package, shell interpolation or actuator interface.
# The child keeps one service open across read, confirmed write and read. Python
# verifies the first signed frame before the child is given any bytes to write.
_WINRT = r"""
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$null = [Windows.Devices.Enumeration.DeviceInformation, Windows.Devices.Enumeration, ContentType=WindowsRuntime]
$null = [Windows.Devices.Bluetooth.GenericAttributeProfile.GattDeviceService, Windows.Devices.Bluetooth, ContentType=WindowsRuntime]
$null = [Windows.Devices.Bluetooth.BluetoothCacheMode, Windows.Devices.Bluetooth, ContentType=WindowsRuntime]
$null = [Windows.Devices.Bluetooth.GenericAttributeProfile.GattWriteOption, Windows.Devices.Bluetooth, ContentType=WindowsRuntime]
$null = [Windows.Devices.Bluetooth.GenericAttributeProfile.GattCommunicationStatus, Windows.Devices.Bluetooth, ContentType=WindowsRuntime]
$null = [Windows.Storage.Streams.DataReader, Windows.Storage.Streams, ContentType=WindowsRuntime]
$null = [Windows.Storage.Streams.DataWriter, Windows.Storage.Streams, ContentType=WindowsRuntime]
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethodDefinition -and
    $_.GetGenericArguments().Length -eq 1 -and $_.GetParameters().Length -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
} | Select-Object -First 1
function Await-WinRT($operation, [Type]$type) {
    $task = $asTask.MakeGenericMethod($type).Invoke($null, @($operation))
    if (-not $task.Wait(12000)) { throw 'Windows BLE operation timed out' }
    return ,($task.GetAwaiter().GetResult())
}
function Send-Message($value) {
    [Console]::WriteLine(($value | ConvertTo-Json -Compress -Depth 8))
}
function Select-Device($devices) {
    if ($devices.Count -eq 0) { throw 'No matching GATT service found; pair gateway in Windows Bluetooth settings' }
    if ($devices.Count -gt 32) { throw 'Too many matching BLE devices; narrow the paired device list' }
    $form = [Windows.Forms.Form]::new()
    try {
        $form.Text = 'Select AGRINEST BLE gateway'
        $form.ClientSize = [Drawing.Size]::new(620, 250)
        $form.StartPosition = 'CenterScreen'
        $form.TopMost = $true
        $list = [Windows.Forms.ListBox]::new()
        $list.SetBounds(10, 10, 600, 190)
        foreach ($device in $devices) {
            [void]$list.Items.Add($device.Name + ' (' + $device.Id + ')')
        }
        $ok = [Windows.Forms.Button]::new()
        $ok.Text = 'Connect'
        $ok.SetBounds(420, 210, 90, 30)
        $ok.DialogResult = 'OK'
        $cancel = [Windows.Forms.Button]::new()
        $cancel.Text = 'Cancel'
        $cancel.SetBounds(520, 210, 90, 30)
        $cancel.DialogResult = 'Cancel'
        $form.Controls.AddRange(@($list, $ok, $cancel))
        $form.AcceptButton = $ok
        $form.CancelButton = $cancel
        if ($form.ShowDialog() -ne 'OK' -or $list.SelectedIndex -lt 0) {
            throw 'BLE device selection cancelled'
        }
        return $devices[$list.SelectedIndex].Id
    } finally { $form.Dispose() }
}
function Get-Characteristic($id, $property) {
    $result = Await-WinRT ($service.GetCharacteristicsForUuidAsync(
        [Guid]$id, [Windows.Devices.Bluetooth.BluetoothCacheMode]::Uncached
    )) ([Windows.Devices.Bluetooth.GenericAttributeProfile.GattCharacteristicsResult, Windows.Devices.Bluetooth, ContentType=WindowsRuntime])
    if ($result.Status.ToString() -ne 'Success' -or $result.Characteristics.Count -ne 1) {
        throw 'Configured BLE characteristic unavailable or ambiguous'
    }
    $characteristic = $result.Characteristics[0]
    if (([int]$characteristic.CharacteristicProperties -band $property) -eq 0) {
        throw 'Configured BLE characteristic lacks required access'
    }
    return $characteristic
}
function Read-Bytes($id) {
    $characteristic = Get-Characteristic $id 2
    $result = Await-WinRT ($characteristic.ReadValueAsync(
        [Windows.Devices.Bluetooth.BluetoothCacheMode]::Uncached
    )) ([Windows.Devices.Bluetooth.GenericAttributeProfile.GattReadResult, Windows.Devices.Bluetooth, ContentType=WindowsRuntime])
    if ($result.Status.ToString() -ne 'Success' -or $result.Value.Length -lt 1 -or $result.Value.Length -gt 512) {
        throw 'Invalid BLE characteristic read'
    }
    $reader = [Windows.Storage.Streams.DataReader]::FromBuffer($result.Value)
    try {
        $bytes = [byte[]]::new([int]$result.Value.Length)
        $reader.ReadBytes($bytes)
        return ,$bytes
    } finally { $reader.Dispose() }
}
function Read-Frame {
    $values = @{}
    $manifest = Read-Bytes $config.manifest
    $values[$config.manifest] = [Convert]::ToBase64String($manifest)
    $decoded = [Text.Encoding]::UTF8.GetString($manifest) | ConvertFrom-Json
    $count = [int]$decoded.chunk_count
    if ($decoded.schema_version -ne 2 -or $count -lt 1 -or $count -gt $config.chunks.Count) {
        throw 'Invalid BLE signed manifest'
    }
    for ($i = 0; $i -lt $count; $i++) {
        $id = $config.chunks[$i]
        $values[$id] = [Convert]::ToBase64String((Read-Bytes $id))
    }
    return $values
}
$service = $null
$gattSession = $null
try {
    $config = [Console]::ReadLine() | ConvertFrom-Json
    $selector = [Windows.Devices.Bluetooth.GenericAttributeProfile.GattDeviceService]::GetDeviceSelectorFromUuid([Guid]$config.service)
    $devices = Await-WinRT ([Windows.Devices.Enumeration.DeviceInformation]::FindAllAsync($selector)) (
        [Windows.Devices.Enumeration.DeviceInformationCollection, Windows.Devices.Enumeration, ContentType=WindowsRuntime]
    )
    $selected = Select-Device $devices
    $service = Await-WinRT ([Windows.Devices.Bluetooth.GenericAttributeProfile.GattDeviceService]::FromIdAsync($selected)) (
        [Windows.Devices.Bluetooth.GenericAttributeProfile.GattDeviceService]
    )
    if ($null -eq $service -or $service.Uuid -ne [Guid]$config.service) { throw 'Selected BLE service unavailable' }
    $gattSession = $service.Session
    if ($null -eq $gattSession -or -not $gattSession.CanMaintainConnection) {
        throw 'Windows gateway cannot maintain a GATT connection'
    }
    $gattSession.MaintainConnection = $true
    Send-Message @{values = (Read-Frame)}
    $message = [Console]::ReadLine() | ConvertFrom-Json
    if ($config.simulation -eq $true) {
        $packets = @($message.packets)
        if ($packets.Count -lt 1 -or $packets.Count -gt 118) { throw 'Invalid simulation request packet count' }
    } else {
        $bytes = [Convert]::FromBase64String($message.probe_b64)
        $probe = [Text.Encoding]::UTF8.GetString($bytes) | ConvertFrom-Json
        if ($bytes.Length -lt 1 -or $bytes.Length -gt 512 -or $probe.schema_version -ne 1 -or
            $probe.purpose -ne 'receipt_probe' -or $probe.hardware_command -ne $false -or
            @($probe.PSObject.Properties).Count -ne 7) { throw 'Only bounded diagnostic receipt probes are permitted' }
        $packets = @($message.probe_b64)
    }
    $characteristic = Get-Characteristic $config.probe 8
    foreach ($encodedPacket in $packets) {
        if ([Convert]::FromBase64String($encodedPacket).Length -gt $gattSession.MaxPduSize - 3) {
            throw 'Confirmed BLE packet exceeds negotiated GATT capacity'
        }
    }
    for ($index = 0; $index -lt $packets.Count; $index++) {
        $bytes = [Convert]::FromBase64String($packets[$index])
        if ($config.simulation -eq $true -and ($bytes.Length -lt 22 -or $bytes.Length -gt 160 -or
            $bytes[0] -ne 1 -or ($bytes[17] * 256 + $bytes[18]) -ne $index -or
            ($bytes[19] * 256 + $bytes[20]) -ne $packets.Count)) {
            throw 'Invalid simulation request packet'
        }
        if ($gattSession.SessionStatus.ToString() -ne 'Active') { throw 'Gateway disconnected before write' }
        if ([DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() / 1000.0 -ge [double]$message.expires_at_s) {
            throw 'Prepared request expired'
        }
        $writer = [Windows.Storage.Streams.DataWriter]::new()
        try {
            $writer.WriteBytes($bytes)
            $status = Await-WinRT ($characteristic.WriteValueAsync(
                $writer.DetachBuffer(), [Windows.Devices.Bluetooth.GenericAttributeProfile.GattWriteOption]::WriteWithResponse
            )) ([Windows.Devices.Bluetooth.GenericAttributeProfile.GattCommunicationStatus])
            if ($status.ToString() -ne 'Success') { throw 'Confirmed BLE write failed' }
        } finally { $writer.Dispose() }
    }
    Send-Message @{values = (Read-Frame)}
} catch {
    Send-Message @{error = $_.Exception.Message}
    exit 1
} finally {
    if ($null -ne $gattSession) {
        $gattSession.MaintainConnection = $false
        $gattSession.Dispose()
    }
    if ($null -ne $service) { $service.Dispose() }
}
"""


class _NativeSession:
    def __init__(self, process, deadline):
        self.process = process
        self.deadline = deadline
        self.responses = queue.Queue(maxsize=3)
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        try:
            for _ in range(2):
                line = self.process.stdout.readline(65537)
                if not line or len(line) > 65536:
                    raise ValueError("Missing or oversized Windows BLE response")
                self.responses.put(json.loads(line, object_pairs_hook=_unique_json_object))
        except (OSError, ValueError) as exc:
            self.responses.put(exc)

    def send(self, message):
        if time.monotonic() >= self.deadline:
            raise ValueError("Windows BLE transaction timed out")
        self.process.stdin.write(json.dumps(message, ensure_ascii=True, allow_nan=False) + "\n")
        self.process.stdin.flush()

    def read(self):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise ValueError("Windows BLE transaction timed out")
        try:
            result = self.responses.get(timeout=remaining)
        except queue.Empty as exc:
            raise ValueError("Windows BLE transaction timed out") from exc
        if isinstance(result, Exception):
            raise ValueError("Windows BLE transport failed") from result
        if not isinstance(result, dict):
            raise ValueError("Invalid Windows BLE transport response")
        if set(result) != {"values"} or not isinstance(result["values"], dict):
            raise ValueError("Windows BLE transport rejected request: " + str(result.get("error", ""))[:240])
        return result["values"]


@contextmanager
def _native_session(config):
    if sys.platform != "win32":
        raise ValueError("Native WinRT BLE is available only on Windows")
    root = os.environ.get("SYSTEMROOT")
    if not root:
        raise ValueError("Windows system directory is unavailable")
    executable = Path(root) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    encoded = base64.b64encode(_WINRT.encode("utf-16-le")).decode("ascii")
    process = subprocess.Popen(
        [str(executable), "-NoProfile", "-NonInteractive", "-STA", "-EncodedCommand", encoded],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    try:
        session = _NativeSession(process, time.monotonic() + 75)
        session.send(config)
        yield session
    finally:
        with suppress(OSError):
            process.stdin.close()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        process.stdout.close()


def _decode_evidence(binding, values):
    def decode(identifier):
        data = base64.b64decode(values[identifier], validate=True)
        if not 1 <= len(data) <= 512:
            raise ValueError("Invalid BLE chunk size")
        return data

    try:
        manifest = json.loads(decode(binding.characteristic_uuid), object_pairs_hook=_unique_json_object)
        count, length = manifest["chunk_count"], manifest["length"]
        if (
            manifest["schema_version"] != 2
            or type(count) is not int
            or type(length) is not int
            or not 1 <= count <= len(binding.frame_characteristic_uuids)
            or not 1 <= length <= min(count * 512, 16384)
        ):
            raise ValueError("Invalid signed BLE manifest")
        identifiers = binding.frame_characteristic_uuids[:count]
        if set(values) != {binding.characteristic_uuid, *identifiers}:
            raise ValueError("Unexpected BLE frame characteristics")
        payload = b"".join(decode(identifier) for identifier in identifiers)
        if len(payload) != length:
            raise ValueError("BLE payload length mismatch")
        proof = GatewayProof(payload_hex=payload.hex(), signature_hex=manifest["signature"])
        frame = GatewayFrame.model_validate(json.loads(payload, object_pairs_hook=_unique_json_object))
        return frame, proof
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Invalid Windows signed BLE evidence") from exc


def _require_simulation_capability(frame, binding):
    capability = frame.simulation_request_capability
    if capability is None or capability.characteristic_uuid != binding.simulation_request_uuid:
        raise ValueError("Signed simulation-only PLC mailbox not confirmed")


def exchange_windows_receipt_probe(settings: WindowsBLEProbeRequest, *, open_session=_native_session):
    """Actual native GATT transport; the existing core owns signed frame and receipt review."""
    profile, reference = settings.profile, settings.reference
    binding = profile.ble_binding
    if (
        binding is None
        or binding.public_key_hex is None
        or (binding.simulation_request_uuid if settings.simulation else binding.receipt_probe_uuid) is None
        or profile.plc_id != reference.plc_id
        or profile.descriptor()["fingerprint"] != reference.profile_fingerprint
        or not reference.fingerprint_valid()
        or not reference.issued_at_s <= time.time() < reference.expires_at_s
    ):
        raise ValueError("Explicit authenticated, unexpired BLE receipt binding required")
    config = {
        "service": binding.service_uuid,
        "manifest": binding.characteristic_uuid,
        "chunks": binding.frame_characteristic_uuids,
        "probe": binding.simulation_request_uuid if settings.simulation else binding.receipt_probe_uuid,
        "simulation": settings.simulation,
    }
    body = {
        "schema_version": 1,
        "purpose": "receipt_probe",
        "hardware_command": False,
        "request_id": reference.request_id,
        "request_fingerprint": reference.fingerprint,
        "plc_id": reference.plc_id,
        "session_id": reference.session_id,
    }
    probe = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
    transfer_packets = None
    if settings.simulation:
        transfer = simulation_request_transfer(
            SimulationRequestTransfer(profile=profile, reference=reference), now=time.time()
        )
        transfer_packets = simulation_request_packets(bytes.fromhex(transfer["envelope_hex"]), reference.fingerprint)
    if len(probe) > 512 and not settings.simulation:
        raise ValueError("Receipt probe exceeds declared frame size")
    with open_session(config) as session:
        before, before_proof = _decode_evidence(binding, session.read())
        initial = review_gateway_frame(
            GatewayReviewRequest(profile=profile, frame=before, proof=before_proof, evaluated_at_s=time.time())
        )
        if not initial["accepted"] or not initial["device_authentication_verified"]:
            raise ValueError("Initial Windows BLE PLC evidence rejected")
        receipt = before.panel_receipt
        if receipt is not None and receipt.request_fingerprint == reference.fingerprint:
            raise ValueError("PLC already reported this request; no repeated write")
        if not reference.issued_at_s <= time.time() < reference.expires_at_s:
            raise ValueError("Prepared receipt probe expired")
        if transfer_packets is not None:
            _require_simulation_capability(before, binding)
            session.send(
                {
                    "packets": [base64.b64encode(packet).decode("ascii") for packet in transfer_packets],
                    "expires_at_s": reference.expires_at_s,
                }
            )
        else:
            session.send({"probe_b64": base64.b64encode(probe).decode("ascii"), "expires_at_s": reference.expires_at_s})
        after, after_proof = _decode_evidence(binding, session.read())
        if settings.simulation:
            _require_simulation_capability(after, binding)
        now = time.time()
        if now >= reference.expires_at_s:
            raise ValueError("Receipt probe response expired")
        review = review_gateway_frame(
            GatewayReviewRequest(
                profile=profile,
                frame=after,
                proof=after_proof,
                previous=initial["checkpoint"],
                panel_receipt_reference=reference,
                evaluated_at_s=now,
            )
        )
        receipt_review = review.get("panel_receipt_review") or {}
        if not review["accepted"] or not review["device_authentication_verified"] or not receipt_review.get("matched"):
            raise ValueError("Windows BLE PLC receipt not confirmed")
    return {
        "frame": after.model_dump(mode="json"),
        "proof": after_proof.model_dump(mode="json"),
        "previous_evidence": {"frame": before.model_dump(mode="json"), "proof": before_proof.model_dump(mode="json")},
        "evidence_scope": "signed_non_executing_receipt",
        "physical_approval": False,
        "hardware_command": False,
        "execution_authorized": False,
    }
