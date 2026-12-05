package org.agrinest.horticalc;

import android.Manifest;
import android.app.AlertDialog;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothGatt;
import android.bluetooth.BluetoothGattCallback;
import android.bluetooth.BluetoothGattCharacteristic;
import android.bluetooth.BluetoothGattService;
import android.bluetooth.BluetoothManager;
import android.bluetooth.BluetoothProfile;
import android.bluetooth.BluetoothStatusCodes;
import android.bluetooth.le.BluetoothLeScanner;
import android.bluetooth.le.ScanCallback;
import android.bluetooth.le.ScanFilter;
import android.bluetooth.le.ScanResult;
import android.bluetooth.le.ScanSettings;
import android.content.Context;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.os.ParcelUuid;
import com.getcapacitor.JSObject;
import com.getcapacitor.PermissionState;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import com.getcapacitor.annotation.Permission;
import com.getcapacitor.annotation.PermissionCallback;
import org.json.JSONArray;
import org.json.JSONObject;
import java.io.ByteArrayOutputStream;
import java.math.BigInteger;
import java.nio.charset.StandardCharsets;
import java.security.AlgorithmParameters;
import java.security.KeyFactory;
import java.security.Signature;
import java.security.spec.ECGenParameterSpec;
import java.security.spec.ECParameterSpec;
import java.security.spec.ECPoint;
import java.security.spec.ECPublicKeySpec;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.UUID;

@CapacitorPlugin(name = "AgrinestBle", permissions = {
    @Permission(alias = "nearby", strings = {Manifest.permission.BLUETOOTH_SCAN, Manifest.permission.BLUETOOTH_CONNECT}),
    @Permission(alias = "location", strings = {Manifest.permission.ACCESS_FINE_LOCATION})
})
public class AgrinestBle extends Plugin {
    private static final String UUID_PATTERN = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}";
    private static final int MAX_CHUNK = 512;
    private static final int MAX_FRAME = 16384;
    private final Handler main = new Handler(Looper.getMainLooper());
    private Session active;
    private boolean permissionPending;
    private String permissionMonitorId;
    private boolean permissionCancelled;
    private boolean permissionProbeMode;
    private String selectedMonitorId;
    private BluetoothDevice selectedDevice;
    private Binding selectedBinding;
    private String selectionToken;

    private static UUID uuid(String value) {
        if (value == null || !value.matches(UUID_PATTERN)) throw new IllegalArgumentException("Invalid BLE UUID");
        return UUID.fromString(value);
    }

    private static class Binding {
        final UUID service;
        final List<UUID> characteristics = new ArrayList<>();
        final ReceiptProbe probe;
        Binding(PluginCall call, boolean probeMode) throws Exception {
            service = uuid(call.getString("service"));
            characteristics.add(uuid(call.getString("manifest")));
            JSONArray chunks = call.getArray("chunks");
            if (chunks == null || chunks.length() < 1 || chunks.length() > 32)
                throw new IllegalArgumentException("Invalid BLE chunks");
            for (int i = 0; i < chunks.length(); i++) {
                UUID id = uuid(chunks.getString(i));
                if (characteristics.contains(id)) throw new IllegalArgumentException("Duplicate BLE UUID");
                characteristics.add(id);
            }
            probe = probeMode ? new ReceiptProbe(call, characteristics) : null;
        }
    }

    // The platform writes either a diagnostic receipt probe or the full request to a
    // separately declared, signed simulation-only mailbox. Neither authorizes real actuation.
    private static final class ReceiptProbe {
        final UUID characteristic;
        final String deviceId, profileFingerprint, requestId, fingerprint, plcId, sessionId;
        final byte[] publicKey;
        final List<byte[]> packets;
        final boolean simulation;
        final double issued, expires, maxSampleAge;

        ReceiptProbe(PluginCall call, List<UUID> reads) throws Exception {
            characteristic = uuid(call.getString("probe_uuid"));
            if (reads.contains(characteristic)) throw new IllegalArgumentException("Invalid receipt probe characteristic");
            deviceId = identity(call.getString("device_id"), 120);
            profileFingerprint = fingerprint(call.getString("profile_fingerprint"));
            requestId = identity(call.getString("request_id"), 120);
            if (!requestId.matches("[a-zA-Z0-9_-]+")) throw new IllegalArgumentException("Invalid receipt probe request ID");
            fingerprint = fingerprint(call.getString("request_fingerprint"));
            plcId = identity(call.getString("plc_id"), 80);
            sessionId = identity(call.getString("session_id"), 120);
            publicKey = unhex(call.getString("public_key"), 65, 65);
            if (publicKey[0] != 4) throw new IllegalArgumentException("Invalid receipt probe key");
            Object start = call.getData().opt("issued_at_s");
            Object end = call.getData().opt("expires_at_s");
            if (!(start instanceof Number) || !(end instanceof Number))
                throw new IllegalArgumentException("Invalid receipt probe expiry");
            issued = ((Number) start).doubleValue();
            expires = ((Number) end).doubleValue();
            if (!Double.isFinite(issued) || !Double.isFinite(expires) || issued < 0 || expires <= issued)
                throw new IllegalArgumentException("Invalid receipt probe expiry");
            requireCurrent();
            String envelope = call.getString("simulation_envelope_hex");
            simulation = envelope != null;
            Object maxAge = call.getData().opt("max_sample_age_s");
            maxSampleAge = maxAge instanceof Number ? ((Number)maxAge).doubleValue() : 0;
            if (simulation) {
                if (!Double.isFinite(maxSampleAge) || maxSampleAge <= 0)
                    throw new IllegalArgumentException("Invalid simulation gateway sample age");
                packets = simulationPackets(unhex(envelope, 1, MAX_FRAME));
            } else {
                byte[] payload = new JSONObject().put("schema_version", 1).put("purpose", "receipt_probe")
                    .put("hardware_command", false).put("request_id", requestId)
                    .put("request_fingerprint", fingerprint).put("plc_id", plcId)
                    .put("session_id", sessionId).toString().getBytes(StandardCharsets.UTF_8);
                if (payload.length > MAX_CHUNK) throw new IllegalArgumentException("Invalid receipt probe length");
                packets = Collections.singletonList(payload);
            }
        }

        private List<byte[]> simulationPackets(byte[] bytes) throws Exception {
            JSONObject envelope = new JSONObject(new String(bytes, StandardCharsets.UTF_8));
            JSONObject request = envelope.getJSONObject("request");
            if (!"agrinest-simulation-request-v1".equals(envelope.optString("protocol"))
                || !Boolean.FALSE.equals(envelope.opt("hardware_command"))
                || !Boolean.FALSE.equals(envelope.opt("execution_authorized"))
                || !"diagnostic_request".equals(request.optString("purpose"))
                || !Boolean.FALSE.equals(request.opt("hardware_command"))
                || !"ble".equals(request.optString("route"))
                || !requestId.equals(request.optString("request_id"))
                || !fingerprint.equals(request.optString("fingerprint"))
                || !profileFingerprint.equals(request.optString("profile_fingerprint"))
                || !plcId.equals(request.optString("plc_id"))
                || !sessionId.equals(request.optString("session_id"))
                || request.getDouble("issued_at_s") != issued || request.getDouble("expires_at_s") != expires) {
                throw new IllegalArgumentException("Invalid simulation request envelope");
            }
            byte[] tag = unhex(fingerprint, 32, 32);
            int capacity = 139;
            int count = (bytes.length + capacity - 1) / capacity;
            List<byte[]> result = new ArrayList<>();
            for (int index = 0; index < count; index++) {
                int offset = index * capacity;
                int size = Math.min(capacity, bytes.length - offset);
                byte[] packet = new byte[21 + size];
                packet[0] = 1;
                System.arraycopy(tag, 0, packet, 1, 16);
                packet[17] = (byte)(index >> 8); packet[18] = (byte)index;
                packet[19] = (byte)(count >> 8); packet[20] = (byte)count;
                System.arraycopy(bytes, offset, packet, 21, size);
                result.add(packet);
            }
            return result;
        }

        private static String identity(String value, int limit) {
            if (value == null || value.isEmpty() || value.length() > limit)
                throw new IllegalArgumentException("Invalid receipt probe identity");
            return value;
        }

        private static String fingerprint(String value) {
            if (value == null || !value.matches("[0-9a-f]{64}"))
                throw new IllegalArgumentException("Invalid receipt probe fingerprint");
            return value;
        }

        void requireCurrent() {
            double now = System.currentTimeMillis() / 1000.0;
            if (now < issued || now >= expires) throw new IllegalArgumentException("Prepared receipt probe expired");
        }

        void verifyBefore(JSObject values, List<UUID> reads, int count, int expectedLength) throws Exception {
            JSONObject manifest = new JSONObject(new String(unhex(values.getString(reads.get(0).toString()),
                1, MAX_CHUNK), StandardCharsets.UTF_8));
            ByteArrayOutputStream buffer = new ByteArrayOutputStream(expectedLength);
            for (int i = 1; i <= count; i++) {
                byte[] chunk = unhex(values.getString(reads.get(i).toString()), 1, MAX_CHUNK);
                buffer.write(chunk, 0, chunk.length);
            }
            byte[] frameBytes = buffer.toByteArray();
            if (frameBytes.length != expectedLength || !verifySignatureBytes(publicKey, frameBytes,
                unhex(manifest.getString("signature"), 64, 64)))
                throw new IllegalArgumentException("Receipt probe gateway signature failed");
            JSONObject frame = new JSONObject(new String(frameBytes, StandardCharsets.UTF_8));
            if (!deviceId.equals(frame.optString("device_id")) || !plcId.equals(frame.optString("plc_id"))
                || !profileFingerprint.equals(frame.optString("profile_fingerprint")))
                throw new IllegalArgumentException("Receipt probe PLC identity mismatch");
            if (simulation) {
                JSONObject capability = frame.optJSONObject("simulation_request_capability");
                if (capability == null
                    || !"agrinest-simulation-request-v1".equals(capability.optString("protocol"))
                    || !characteristic.toString().equals(capability.optString("characteristic_uuid"))) {
                    throw new IllegalArgumentException("Signed simulation-only PLC mailbox not confirmed");
                }
                JSONObject samples = frame.optJSONObject("samples");
                if (frame.optInt("schema_version", 0) != 1 || frame.optString("boot_id").isEmpty()
                    || frame.optLong("sequence", -1) < 0 || samples == null || !samples.has("main")) {
                    throw new IllegalArgumentException("Invalid simulation gateway evidence");
                }
                verifyFreshSamples(samples, 14);
                if (frame.has("process")) verifyFreshSamples(frame.getJSONObject("process"), 8);
            }
            JSONObject receipt = frame.optJSONObject("panel_receipt");
            if (receipt != null && requestId.equals(receipt.optString("request_id"))
                && fingerprint.equals(receipt.optString("request_fingerprint"))
                && plcId.equals(receipt.optString("plc_id")) && sessionId.equals(receipt.optString("session_id")))
                throw new IllegalArgumentException("PLC already reported this request; no repeated write");
            requireCurrent();
        }

        private void verifyFreshSamples(JSONObject readings, int limit) throws Exception {
            if (readings.length() > limit) throw new IllegalArgumentException("Invalid simulation gateway mapping");
            double now = System.currentTimeMillis() / 1000.0;
            java.util.Iterator<String> keys = readings.keys();
            while (keys.hasNext()) {
                Object time = readings.getJSONObject(keys.next()).opt("sampled_at_s");
                if (!(time instanceof Number)) throw new IllegalArgumentException("Invalid simulation gateway timestamp");
                double at = ((Number)time).doubleValue();
                if (!Double.isFinite(at) || at > now || now - at > maxSampleAge)
                    throw new IllegalArgumentException("Stale simulation gateway evidence");
            }
        }
    }

    @PluginMethod
    public void status(PluginCall call) {
        call.resolve(new JSObject().put("platform", "android").put("read_only", false)
            .put("receipt_probe_only", false).put("simulation_request_transfer", true).put("execution_authorized", false)
            .put("radio_supported", getContext().getPackageManager().hasSystemFeature(PackageManager.FEATURE_BLUETOOTH_LE)));
    }

    @PluginMethod
    public void readFrame(PluginCall call) {
        startRead(call, false);
    }

    @PluginMethod
    public void exchangeReceiptProbe(PluginCall call) {
        startRead(call, true);
    }

    private void startRead(PluginCall call, boolean probeMode) {
        main.post(() -> {
            if (active != null || permissionPending) { call.reject("BLE transaction already active"); return; }
            try {
                Binding binding = new Binding(call, probeMode);
                String alias = Build.VERSION.SDK_INT >= 31 ? "nearby" : "location";
                if (getPermissionState(alias) != PermissionState.GRANTED) {
                    permissionPending = true;
                    permissionProbeMode = probeMode;
                    permissionMonitorId = call.getString("monitor_id");
                    permissionCancelled = false;
                    requestPermissionForAlias(alias, call, "permissionResult");
                    return;
                }
                begin(call, binding);
            } catch (Exception error) { permissionPending = false; permissionMonitorId = null; permissionCancelled = false; call.reject("Invalid or unavailable BLE binding: " + error.getMessage()); }
        });
    }

    @PermissionCallback
    private void permissionResult(PluginCall call) {
        main.post(() -> {
            boolean probeMode = permissionProbeMode;
            permissionPending = false;
            permissionProbeMode = false;
            permissionMonitorId = null;
            if (permissionCancelled || getActivity() == null || getActivity().isFinishing() || getActivity().isDestroyed()) {
                permissionCancelled = false;
                call.reject("Gateway monitoring cancelled"); return;
            }
            if (active != null) { call.reject("BLE transaction already active"); return; }
            String alias = Build.VERSION.SDK_INT >= 31 ? "nearby" : "location";
            if (getPermissionState(alias) != PermissionState.GRANTED) { call.reject("Bluetooth permission denied"); return; }
            try { begin(call, new Binding(call, probeMode)); }
            catch (Exception error) { call.reject("BLE binding unavailable: " + error.getMessage()); }
        });
    }

    private void begin(PluginCall call, Binding binding) {
        BluetoothManager manager = (BluetoothManager) getContext().getSystemService(Context.BLUETOOTH_SERVICE);
        BluetoothAdapter adapter = manager == null ? null : manager.getAdapter();
        if (adapter == null || !adapter.isEnabled() || adapter.getBluetoothLeScanner() == null) {
            call.reject("Bluetooth radio unavailable or disabled"); return;
        }
        String token = call.getString("selection_token");
        if (binding.probe != null && (token != null || call.getString("monitor_id") != null)) {
            call.reject("Receipt probe requires explicit device selection"); return;
        }
        if (token != null) {
            if (!token.equals(selectionToken) || selectedDevice == null || selectedBinding == null
                || !java.util.Objects.equals(selectedMonitorId, call.getString("monitor_id"))
                || !selectedBinding.service.equals(binding.service)
                || !selectedBinding.characteristics.equals(binding.characteristics)) {
                call.reject("BLE monitoring selection expired or changed"); return;
            }
            active = new Session(call, binding, adapter.getBluetoothLeScanner());
            active.connect(selectedDevice);
        } else {
            clearSelection();
            selectedMonitorId = call.getString("monitor_id");
            active = new Session(call, binding, adapter.getBluetoothLeScanner());
            active.scan();
        }
    }

    private void clearSelection() {
        selectedDevice = null; selectedBinding = null; selectionToken = null; selectedMonitorId = null;
    }

    @PluginMethod
    public void cancelMonitor(PluginCall call) {
        main.post(() -> {
            String id = call.getString("monitor_id");
            if (id == null || id.isEmpty()) { call.reject("Monitor identifier required"); return; }
            if (permissionPending && id.equals(permissionMonitorId)) permissionCancelled = true;
            if (active != null && id.equals(active.call.getString("monitor_id"))) {
                active.fail("Gateway monitoring cancelled");
            } else if (id.equals(selectedMonitorId)) {
                clearSelection();
            }
            call.resolve(new JSObject().put("cancelled", true));
        });
    }

    private final class Session {
        final PluginCall call;
        final Binding binding;
        final BluetoothLeScanner scanner;
        final LinkedHashMap<String, BluetoothDevice> devices = new LinkedHashMap<>();
        JSObject values = new JSObject();
        JSObject beforeValues;
        int mtu = 23;
        int packetIndex;
        String phase = "";
        BluetoothGatt gatt;
        AlertDialog picker;
        Runnable deadline;
        BluetoothGattService service;
        boolean scanning;
        int index;
        int count = 1;
        int total = 0;
        int expectedLength;
        Session(PluginCall call, Binding binding, BluetoothLeScanner scanner) {
            this.call = call; this.binding = binding; this.scanner = scanner;
        }
        boolean current() { return active == this; }
        void timeout(long ms, Runnable action) {
            if (deadline != null) main.removeCallbacks(deadline);
            deadline = () -> { if (current()) action.run(); };
            main.postDelayed(deadline, ms);
        }
        final ScanCallback discovery = new ScanCallback() {
            @Override public void onScanResult(int type, ScanResult result) {
                main.post(() -> {
                    if (!current() || !scanning || devices.size() >= 32) return;
                    try { devices.putIfAbsent(result.getDevice().getAddress(), result.getDevice()); }
                    catch (SecurityException error) { fail("Bluetooth permission lost"); }
                });
            }
            @Override public void onScanFailed(int code) { main.post(() -> { if (current()) fail("BLE scan failed: " + code); }); }
        };
        void scan() {
            try {
                scanning = true;
                scanner.startScan(Collections.singletonList(new ScanFilter.Builder()
                    .setServiceUuid(new ParcelUuid(binding.service)).build()),
                    new ScanSettings.Builder().setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY).build(), discovery);
                timeout(4000, this::choose);
            } catch (Exception error) { fail("BLE scan unavailable"); }
        }
        void stopScan() {
            if (scanning) {
                scanning = false;
                try { scanner.stopScan(discovery); } catch (RuntimeException ignored) { }
            }
        }
        void choose() {
            stopScan();
            if (devices.isEmpty()) { fail("No gateway advertising the configured service"); return; }
            try {
                List<BluetoothDevice> found = new ArrayList<>(devices.values());
                String[] labels = new String[found.size()];
                for (int i = 0; i < found.size(); i++) {
                    BluetoothDevice device = found.get(i);
                    String name = device.getName();
                    labels[i] = (name == null ? "BLE" : name) + " (" + device.getAddress() + ")";
                }
                picker = new AlertDialog.Builder(getActivity()).setTitle("Select BLE gateway")
                    .setItems(labels, (dialog, selected) -> connect(found.get(selected)))
                    .setNegativeButton(android.R.string.cancel, (dialog, which) -> fail("Gateway selection cancelled"))
                    .setOnCancelListener(dialog -> fail("Gateway selection cancelled")).create();
                picker.show();
                timeout(30000, () -> fail("Gateway selection timed out"));
            } catch (RuntimeException error) { fail("Gateway selection unavailable"); }
        }
        void connect(BluetoothDevice device) {
            if (!current()) return;
            selectedDevice = device;
            selectedBinding = binding;
            if (selectionToken == null) selectionToken = UUID.randomUUID().toString();
            try {
                phase = "connect";
                timeout(binding.probe == null ? 15000 : 25000, () -> fail("Gateway transaction timed out"));
                gatt = device.connectGatt(getContext(), false, callback, BluetoothDevice.TRANSPORT_LE);
                if (gatt == null) fail("Gateway connection failed");
            } catch (RuntimeException error) { fail("Gateway connection failed"); }
        }
        final BluetoothGattCallback callback = new BluetoothGattCallback() {
            @Override public void onConnectionStateChange(BluetoothGatt source, int status, int state) {
                main.post(() -> {
                    if (!current() || source != gatt) return;
                    if (status != BluetoothGatt.GATT_SUCCESS || state != BluetoothProfile.STATE_CONNECTED) { fail("Gateway disconnected"); return; }
                    if (!phase.equals("connect")) return;
                    try {
                        if (binding.probe == null) discoverServices();
                        else {
                            phase = "mtu";
                            if (!source.requestMtu(517)) fail("BLE MTU negotiation failed");
                        }
                    } catch (RuntimeException error) { fail("Gateway discovery failed"); }
                });
            }
            @Override public void onMtuChanged(BluetoothGatt source, int negotiated, int status) {
                main.post(() -> {
                    if (!current() || source != gatt || !phase.equals("mtu")) return;
                    if (status != BluetoothGatt.GATT_SUCCESS || negotiated < 23 || negotiated > 517) {
                        fail("BLE MTU negotiation failed"); return;
                    }
                    mtu = negotiated;
                    discoverServices();
                });
            }
            @Override public void onServicesDiscovered(BluetoothGatt source, int status) {
                main.post(() -> {
                    if (!current() || source != gatt || !phase.equals("services")) return;
                    try {
                        service = status == BluetoothGatt.GATT_SUCCESS ? source.getService(binding.service) : null;
                        if (service == null) fail("Configured BLE service unavailable");
                        else { phase = "read"; readNext(); }
                    } catch (RuntimeException error) { fail("Service discovery failed"); }
                });
            }
            @Override public void onCharacteristicRead(BluetoothGatt source, BluetoothGattCharacteristic characteristic, byte[] value, int status) {
                byte[] copy = value == null ? null : value.clone();
                main.post(() -> received(source, characteristic, copy, status));
            }
            @SuppressWarnings("deprecation")
            @Override public void onCharacteristicRead(BluetoothGatt source, BluetoothGattCharacteristic characteristic, int status) {
                if (Build.VERSION.SDK_INT >= 33) return;
                byte[] value = characteristic.getValue();
                byte[] copy = value == null ? null : value.clone();
                main.post(() -> received(source, characteristic, copy, status));
            }
            @Override public void onCharacteristicWrite(BluetoothGatt source, BluetoothGattCharacteristic characteristic, int status) {
                main.post(() -> {
                    if (!current() || source != gatt || !phase.equals("write")) return;
                    if (binding.probe == null || !binding.probe.characteristic.equals(characteristic.getUuid())
                        || status != BluetoothGatt.GATT_SUCCESS) {
                        fail("Confirmed receipt probe write failed; outcome uncertain"); return;
                    }
                    packetIndex++;
                    if (packetIndex < binding.probe.packets.size()) {
                        try { writeNextProbePacket(characteristic); }
                        catch (Exception error) { fail("Simulation transfer stopped; outcome uncertain"); }
                        return;
                    }
                    values = new JSObject();
                    index = 0; count = 1; total = 0; expectedLength = 0;
                    phase = "read";
                    readNext();
                });
            }
        };
        void discoverServices() {
            phase = "services";
            try { if (!gatt.discoverServices()) fail("Service discovery failed"); }
            catch (RuntimeException error) { fail("Service discovery failed"); }
        }
        void readNext() {
            try {
                BluetoothGattCharacteristic characteristic = service.getCharacteristic(binding.characteristics.get(index));
                if (characteristic == null || (characteristic.getProperties() & BluetoothGattCharacteristic.PROPERTY_READ) == 0
                    || !gatt.readCharacteristic(characteristic)) fail("Configured characteristic is not readable");
            } catch (RuntimeException error) { fail("Gateway read failed"); }
        }
        void received(BluetoothGatt source, BluetoothGattCharacteristic characteristic, byte[] value, int status) {
            if (!current() || source != gatt || !phase.equals("read")) return;
            if (index >= binding.characteristics.size() || status != BluetoothGatt.GATT_SUCCESS || value == null || value.length == 0 || value.length > MAX_CHUNK
                || !characteristic.getUuid().equals(binding.characteristics.get(index))) { fail("Invalid gateway read"); return; }
            try {
                if (index == 0) {
                    JSONObject manifest = new JSONObject(new String(value, StandardCharsets.UTF_8));
                    count = manifest.getInt("chunk_count");
                    expectedLength = manifest.getInt("length");
                    if (manifest.getInt("schema_version") != 2 || count < 1 || count >= binding.characteristics.size()
                        || expectedLength < 1 || expectedLength > MAX_FRAME || expectedLength > count * MAX_CHUNK)
                        throw new IllegalArgumentException("Invalid manifest");
                } else {
                    total += value.length;
                    if (total > expectedLength) throw new IllegalArgumentException("Invalid payload length");
                }
                values.put(characteristic.getUuid().toString(), hex(value));
                index++;
                if (index > count) {
                    if (total != expectedLength) throw new IllegalArgumentException("Invalid payload length");
                    if (binding.probe != null && beforeValues == null) {
                        startProbeWrite();
                    } else if (binding.probe != null) {
                        JSObject result = new JSObject().put("before_values", beforeValues).put("values", values);
                        clearSelection();
                        close();
                        call.resolve(result);
                    } else {
                        close();
                        call.resolve(new JSObject().put("values", values).put("selection_token", selectionToken));
                    }
                } else readNext();
            } catch (Exception error) { fail("Invalid gateway manifest, payload or receipt probe: " + error.getMessage()); }
        }
        @SuppressWarnings("deprecation")
        void startProbeWrite() throws Exception {
            ReceiptProbe probe = binding.probe;
            probe.verifyBefore(values, binding.characteristics, count, expectedLength);
            BluetoothGattCharacteristic characteristic = service.getCharacteristic(probe.characteristic);
            if (characteristic == null || (characteristic.getProperties() & BluetoothGattCharacteristic.PROPERTY_WRITE) == 0) {
                fail("Confirmed BLE write unsupported by characteristic"); return;
            }
            for (byte[] packet : probe.packets) {
                if (packet.length > mtu - 3) { fail("Confirmed BLE write exceeds negotiated MTU"); return; }
            }
            probe.requireCurrent();
            beforeValues = values;
            packetIndex = 0;
            phase = "write";
            writeNextProbePacket(characteristic);
        }
        @SuppressWarnings("deprecation")
        void writeNextProbePacket(BluetoothGattCharacteristic characteristic) {
            ReceiptProbe probe = binding.probe;
            probe.requireCurrent();
            byte[] packet = probe.packets.get(packetIndex);
            boolean started;
            if (Build.VERSION.SDK_INT >= 33) {
                started = gatt.writeCharacteristic(characteristic, packet, BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT)
                    == BluetoothStatusCodes.SUCCESS;
            } else {
                characteristic.setWriteType(BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT);
                started = characteristic.setValue(packet) && gatt.writeCharacteristic(characteristic);
            }
            if (!started) fail("Confirmed BLE write could not start; no retry");
        }
        void fail(String message) { if (current()) { clearSelection(); close(); call.reject(message); } }
        void close() {
            if (!current()) return;
            active = null;
            if (deadline != null) main.removeCallbacks(deadline);
            stopScan();
            if (picker != null) picker.dismiss();
            if (gatt != null) {
                try { gatt.disconnect(); } catch (RuntimeException ignored) { }
                try { gatt.close(); } catch (RuntimeException ignored) { }
            }
        }
    }

    @Override protected void handleOnPause() {
        main.post(() -> {
            // A runtime permission dialog may pause the Activity. Do not cancel
            // its own pending request; explicit cancellation or destruction does.
            if (permissionPending) return;
            clearSelection(); if (active != null) active.fail("Gateway read interrupted by app pause");
        });
    }

    @Override protected void handleOnDestroy() {
        main.post(() -> {
            if (permissionPending) permissionCancelled = true;
            clearSelection();
            if (active != null) active.fail("Gateway read interrupted by app shutdown");
        });
    }

    private static String hex(byte[] bytes) {
        StringBuilder text = new StringBuilder(bytes.length * 2);
        for (byte value : bytes) text.append(Character.forDigit((value >> 4) & 15, 16)).append(Character.forDigit(value & 15, 16));
        return text.toString();
    }

    private static byte[] unhex(String value, int minimum, int maximum) {
        if (value == null || value.length() % 2 != 0 || value.length() < minimum * 2 || value.length() > maximum * 2
            || !value.matches("[0-9a-f]+")) throw new IllegalArgumentException("Invalid hex bytes");
        byte[] bytes = new byte[value.length() / 2];
        for (int i = 0; i < bytes.length; i++) bytes[i] = (byte) Integer.parseInt(value.substring(2 * i, 2 * i + 2), 16);
        return bytes;
    }

    // Only the standard P1363-to-DER encoding is performed here. JCA verifies ECDSA.
    private static byte[] der(byte[] raw) {
        byte[] r = new BigInteger(1, Arrays.copyOfRange(raw, 0, 32)).toByteArray();
        byte[] s = new BigInteger(1, Arrays.copyOfRange(raw, 32, 64)).toByteArray();
        byte[] result = new byte[6 + r.length + s.length];
        result[0] = 0x30; result[1] = (byte) (result.length - 2);
        result[2] = 2; result[3] = (byte) r.length;
        System.arraycopy(r, 0, result, 4, r.length);
        result[4 + r.length] = 2; result[5 + r.length] = (byte) s.length;
        System.arraycopy(s, 0, result, 6 + r.length, s.length);
        return result;
    }

    private static boolean verifySignatureBytes(byte[] key, byte[] payload, byte[] signature) throws Exception {
        if (key[0] != 4) throw new IllegalArgumentException("Invalid public key");
        AlgorithmParameters parameters = AlgorithmParameters.getInstance("EC");
        parameters.init(new ECGenParameterSpec("secp256r1"));
        ECPoint point = new ECPoint(new BigInteger(1, Arrays.copyOfRange(key, 1, 33)),
            new BigInteger(1, Arrays.copyOfRange(key, 33, 65)));
        Signature verifier = Signature.getInstance("SHA256withECDSA");
        verifier.initVerify(KeyFactory.getInstance("EC").generatePublic(new ECPublicKeySpec(point,
            parameters.getParameterSpec(ECParameterSpec.class))));
        verifier.update(payload);
        return verifier.verify(der(signature));
    }

    @PluginMethod
    public void verifySignature(PluginCall call) {
        try {
            byte[] key = unhex(call.getString("public_key"), 65, 65);
            byte[] payload = unhex(call.getString("payload"), 1, MAX_FRAME);
            byte[] signature = unhex(call.getString("signature"), 64, 64);
            call.resolve(new JSObject().put("verified", verifySignatureBytes(key, payload, signature)));
        } catch (Exception error) { call.reject("BLE signature verification failed"); }
    }

    private static final Object CHECKPOINT_LOCK = new Object();
    private String checkpointKey(PluginCall call) {
        String key = call.getString("key");
        if (key == null || !key.matches("[a-f0-9]{64}")) throw new IllegalArgumentException("Invalid checkpoint key");
        return key;
    }

    @PluginMethod
    public void getCheckpoint(PluginCall call) {
        try {
            synchronized (CHECKPOINT_LOCK) {
                String value = getContext().getSharedPreferences("agrinest_ble", Context.MODE_PRIVATE).getString(checkpointKey(call), null);
                call.resolve(new JSObject().put("value", value == null ? JSONObject.NULL : value));
            }
        } catch (Exception error) { call.reject("BLE checkpoint read failed"); }
    }

    @PluginMethod
    public void compareCheckpoint(PluginCall call) {
        try {
            String key = checkpointKey(call);
            String expected = call.getString("expected");
            String next = call.getString("next");
            if (next == null || next.isEmpty() || next.length() > 8192) throw new IllegalArgumentException("Invalid checkpoint");
            synchronized (CHECKPOINT_LOCK) {
                android.content.SharedPreferences store = getContext().getSharedPreferences("agrinest_ble", Context.MODE_PRIVATE);
                boolean matched = java.util.Objects.equals(store.getString(key, null), expected);
                boolean saved = matched && store.edit().putString(key, next).commit();
                call.resolve(new JSObject().put("saved", saved));
            }
        } catch (Exception error) { call.reject("BLE checkpoint update failed"); }
    }
}
