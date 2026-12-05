import Capacitor
import CoreBluetooth
import CryptoKit
import UIKit

class AgrinestBridgeViewController: CAPBridgeViewController {
    override func capacitorDidLoad() {
        bridge?.registerPluginInstance(AgrinestBle())
    }
}

@objc(AgrinestBle)
public class AgrinestBle: CAPPlugin, CAPBridgedPlugin, CBCentralManagerDelegate, CBPeripheralDelegate {
    public let identifier = "AgrinestBle"
    public let jsName = "AgrinestBle"
    public let pluginMethods: [CAPPluginMethod] = [
        CAPPluginMethod(name: "status", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "readFrame", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "exchangeReceiptProbe", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "cancelMonitor", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "verifySignature", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "getCheckpoint", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "compareCheckpoint", returnType: CAPPluginReturnPromise)
    ]
    private var activeCall: CAPPluginCall?
    private var central: CBCentralManager?
    private var peripheral: CBPeripheral?
    private var selectedIdentifier: UUID?
    private var selectedService: CBUUID?
    private var selectedIDs = [CBUUID]()
    private var selectionToken: String?
    private var selectedMonitorId: String?
    private var repeatSelection = false
    private var serviceID: CBUUID?
    private var ids = [CBUUID]()
    private var candidates = [CBPeripheral]()
    private var found = [CBUUID: CBCharacteristic]()
    private var values = [String: String]()
    private var beforeValues: [String: String]?
    private var probe: ReceiptProbe?
    private var packetIndex = 0
    private var index = 0
    private var count = 1
    private var length = 0
    private var received = 0
    private var timeout: DispatchWorkItem?
    private weak var picker: UIAlertController?
    private var phase = ""
    private let maxChunk = 512
    private let maxFrame = 16384

    public override func load() {
        NotificationCenter.default.addObserver(self, selector: #selector(backgrounded),
            name: UIApplication.didEnterBackgroundNotification, object: nil)
    }

    deinit { NotificationCenter.default.removeObserver(self) }

    @objc private func backgrounded() {
        DispatchQueue.main.async { [weak self] in
            self?.clearSelection()
            self?.fail("Gateway read interrupted by app background")
        }
    }

    @objc public func status(_ call: CAPPluginCall) {
        #if targetEnvironment(simulator)
        let simulator = true
        #else
        let simulator = false
        #endif
        call.resolve(["platform": "ios", "read_only": false, "receipt_probe_only": false, "simulation_request_transfer": true,
            "execution_authorized": false, "simulator": simulator])
    }

    private func uuid(_ value: String?) -> CBUUID? {
        guard let value = value, value.range(of: "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
            options: .regularExpression) != nil else { return nil }
        return CBUUID(string: value)
    }

    private struct ReceiptProbe {
        let characteristic: CBUUID
        let deviceId: String
        let profileFingerprint: String
        let requestId: String
        let fingerprint: String
        let plcId: String
        let sessionId: String
        let publicKey: Data
        let packets: [Data]
        let simulation: Bool
        let issued: Double
        let expires: Double
        let maxSampleAge: Double

        func current() -> Bool {
            let now = Date().timeIntervalSince1970
            return issued <= now && now < expires
        }
    }

    private func boundedIdentity(_ value: String?, _ limit: Int) -> String? {
        guard let value = value, !value.isEmpty, value.utf16.count <= limit else { return nil }
        return value
    }

    private func fingerprint(_ value: String?) -> String? {
        guard let value = value, value.range(of: "^[a-f0-9]{64}$", options: .regularExpression) != nil
        else { return nil }
        return value
    }

    private func makeReceiptProbe(_ call: CAPPluginCall, _ reads: [CBUUID]) -> ReceiptProbe? {
        guard let characteristic = uuid(call.getString("probe_uuid")), !reads.contains(characteristic),
            let deviceId = boundedIdentity(call.getString("device_id"), 120),
            let profileFingerprint = fingerprint(call.getString("profile_fingerprint")),
            let requestId = boundedIdentity(call.getString("request_id"), 120),
            requestId.range(of: "^[a-zA-Z0-9_-]+$", options: .regularExpression) != nil,
            let requestFingerprint = fingerprint(call.getString("request_fingerprint")),
            let plcId = boundedIdentity(call.getString("plc_id"), 80),
            let sessionId = boundedIdentity(call.getString("session_id"), 120),
            let publicKey = unhex(call.getString("public_key"), 65, 65), publicKey.first == 4,
            let issued = call.getDouble("issued_at_s"), let expires = call.getDouble("expires_at_s"),
            issued.isFinite, expires.isFinite, issued >= 0, expires > issued
        else { return nil }
        let simulation = call.getString("simulation_envelope_hex") != nil
        let maxSampleAge = call.getDouble("max_sample_age_s") ?? 0
        let packets: [Data]
        if simulation {
            guard maxSampleAge.isFinite, maxSampleAge > 0,
                let envelope = unhex(call.getString("simulation_envelope_hex"), 1, maxFrame),
                let decoded = (try? JSONSerialization.jsonObject(with: envelope)) as? [String: Any],
                decoded["protocol"] as? String == "agrinest-simulation-request-v1",
                decoded["hardware_command"] as? Bool == false,
                decoded["execution_authorized"] as? Bool == false,
                let request = decoded["request"] as? [String: Any],
                request["purpose"] as? String == "diagnostic_request",
                request["hardware_command"] as? Bool == false, request["route"] as? String == "ble",
                request["request_id"] as? String == requestId,
                request["fingerprint"] as? String == requestFingerprint,
                request["profile_fingerprint"] as? String == profileFingerprint,
                request["plc_id"] as? String == plcId, request["session_id"] as? String == sessionId,
                request["issued_at_s"] as? Double == issued, request["expires_at_s"] as? Double == expires,
                let tag = unhex(requestFingerprint, 32, 32)
            else { return nil }
            packets = simulationPackets(envelope, tag: tag)
        } else {
            guard let payload = try? JSONSerialization.data(withJSONObject: [
                "schema_version": 1, "purpose": "receipt_probe", "hardware_command": false,
                "request_id": requestId, "request_fingerprint": requestFingerprint,
                "plc_id": plcId, "session_id": sessionId
            ]), !payload.isEmpty, payload.count <= maxChunk else { return nil }
            packets = [payload]
        }
        let probe = ReceiptProbe(characteristic: characteristic, deviceId: deviceId,
            profileFingerprint: profileFingerprint, requestId: requestId, fingerprint: requestFingerprint,
            plcId: plcId, sessionId: sessionId, publicKey: publicKey, packets: packets,
            simulation: simulation, issued: issued, expires: expires, maxSampleAge: maxSampleAge)
        return probe.current() ? probe : nil
    }

    private func simulationPackets(_ bytes: Data, tag: Data) -> [Data] {
        let capacity = 139
        let count = (bytes.count + capacity - 1) / capacity
        return (0..<count).map { index in
            var packet = Data([1])
            packet.append(tag.prefix(16))
            packet.append(contentsOf: [UInt8(index >> 8), UInt8(index & 255),
                UInt8(count >> 8), UInt8(count & 255)])
            packet.append(bytes.subdata(in: index * capacity..<min((index + 1) * capacity, bytes.count)))
            return packet
        }
    }

    @objc public func readFrame(_ call: CAPPluginCall) {
        startRead(call, probeMode: false)
    }

    @objc public func exchangeReceiptProbe(_ call: CAPPluginCall) {
        startRead(call, probeMode: true)
    }

    private func startRead(_ call: CAPPluginCall, probeMode: Bool) {
        DispatchQueue.main.async {
            guard self.activeCall == nil else { call.reject("BLE transaction already active"); return }
            guard let service = self.uuid(call.getString("service")),
                let manifest = self.uuid(call.getString("manifest")),
                let chunks = call.getArray("chunks", String.self), (1...32).contains(chunks.count)
            else { call.reject("Invalid BLE binding"); return }
            let parsed = chunks.compactMap { self.uuid($0) }
            guard parsed.count == chunks.count, Set([manifest] + parsed).count == chunks.count + 1
            else { call.reject("Invalid or duplicate BLE UUID"); return }
            let token = call.getString("selection_token")
            if probeMode {
                guard token == nil, call.getString("monitor_id") == nil,
                    let probe = self.makeReceiptProbe(call, [manifest] + parsed)
                else { call.reject("Invalid or expired receipt probe binding"); return }
                self.probe = probe
            } else {
                self.probe = nil
            }
            if let token = token {
                guard token == self.selectionToken, self.selectedIdentifier != nil,
                    call.getString("monitor_id") == self.selectedMonitorId,
                    service == self.selectedService, [manifest] + parsed == self.selectedIDs
                else { call.reject("BLE monitoring selection expired or changed"); return }
                self.repeatSelection = true
            } else {
                self.clearSelection()
                self.selectedMonitorId = call.getString("monitor_id")
                self.repeatSelection = false
            }
            self.activeCall = call
            self.serviceID = service
            self.ids = [manifest] + parsed
            self.phase = "radio"
            self.schedule(15) { self.fail("Bluetooth authorization or radio timed out") }
            self.central = CBCentralManager(delegate: self, queue: .main)
        }
    }

    @objc public func cancelMonitor(_ call: CAPPluginCall) {
        DispatchQueue.main.async {
            guard let id = call.getString("monitor_id"), !id.isEmpty else {
                call.reject("Monitor identifier required"); return
            }
            if self.activeCall?.getString("monitor_id") == id {
                self.fail("Gateway monitoring cancelled")
            } else if self.selectedMonitorId == id {
                self.clearSelection()
            }
            call.resolve(["cancelled": true])
        }
    }

    private func schedule(_ seconds: Double, _ action: @escaping () -> Void) {
        timeout?.cancel()
        let call = activeCall
        let work = DispatchWorkItem { [weak self] in
            guard let self = self, self.activeCall === call, call != nil else { return }
            action()
        }
        timeout = work
        DispatchQueue.main.asyncAfter(deadline: .now() + seconds, execute: work)
    }

    public func centralManagerDidUpdateState(_ manager: CBCentralManager) {
        guard manager === central, activeCall != nil else { return }
        switch manager.state {
        case .poweredOn:
            guard phase == "radio", let service = serviceID else { return }
            if repeatSelection {
                guard let id = selectedIdentifier,
                    let device = manager.retrievePeripherals(withIdentifiers: [id]).first
                else { fail("Selected gateway unavailable"); return }
                phase = "select"
                connect(device)
                return
            }
            phase = "scan"
            manager.scanForPeripherals(withServices: [service], options: [CBCentralManagerScanOptionAllowDuplicatesKey: false])
            schedule(4) { self.choose() }
        case .unknown, .resetting:
            if phase != "radio" { fail("Bluetooth radio reset during read") }
        default:
            fail("Bluetooth radio unavailable or permission denied")
        }
    }

    public func centralManager(_ manager: CBCentralManager, didDiscover device: CBPeripheral,
        advertisementData: [String: Any], rssi RSSI: NSNumber) {
        guard manager === central, phase == "scan", candidates.count < 32,
            !candidates.contains(where: { $0.identifier == device.identifier }) else { return }
        candidates.append(device)
    }

    private func choose() {
        central?.stopScan()
        guard !candidates.isEmpty else { fail("No gateway advertising the configured service"); return }
        guard let controller = bridge?.viewController, controller.presentedViewController == nil
        else { fail("Gateway selection unavailable"); return }
        phase = "select"
        let alert = UIAlertController(title: "Select BLE gateway", message: nil, preferredStyle: .alert)
        for device in candidates {
            let label = (device.name ?? "BLE") + " (" + device.identifier.uuidString + ")"
            alert.addAction(UIAlertAction(title: label, style: .default) { [weak self] _ in self?.connect(device) })
        }
        alert.addAction(UIAlertAction(title: "Cancel", style: .cancel) { [weak self] _ in self?.fail("Gateway selection cancelled") })
        picker = alert
        controller.present(alert, animated: true)
        schedule(30) { self.fail("Gateway selection timed out") }
    }

    private func connect(_ device: CBPeripheral) {
        guard phase == "select", let manager = central, activeCall != nil else { return }
        phase = "connect"
        peripheral = device
        selectedIdentifier = device.identifier
        selectedService = serviceID
        selectedIDs = ids
        if selectionToken == nil { selectionToken = UUID().uuidString }
        device.delegate = self
        schedule(probe == nil ? 15 : 25) { self.fail("Gateway transaction timed out") }
        manager.connect(device, options: nil)
    }

    public func centralManager(_ manager: CBCentralManager, didConnect device: CBPeripheral) {
        guard manager === central, device === peripheral, phase == "connect", let service = serviceID else { return }
        phase = "services"
        device.discoverServices([service])
    }

    public func centralManager(_ manager: CBCentralManager, didFailToConnect device: CBPeripheral, error: Error?) {
        if manager === central && device === peripheral { fail("Gateway connection failed") }
    }

    public func centralManager(_ manager: CBCentralManager, didDisconnectPeripheral device: CBPeripheral, error: Error?) {
        if manager === central && device === peripheral { fail("Gateway disconnected") }
    }

    public func peripheral(_ device: CBPeripheral, didDiscoverServices error: Error?) {
        guard device === peripheral, phase == "services" else { return }
        guard error == nil, let service = device.services?.first(where: { $0.uuid == serviceID })
        else { fail("Configured BLE service unavailable"); return }
        phase = "characteristics"
        let discoverIDs = ids + (probe.map { [$0.characteristic] } ?? [])
        device.discoverCharacteristics(discoverIDs, for: service)
    }

    public func peripheral(_ device: CBPeripheral, didDiscoverCharacteristicsFor service: CBService, error: Error?) {
        guard device === peripheral, phase == "characteristics", service.uuid == serviceID else { return }
        guard error == nil else { fail("Service discovery failed"); return }
        for characteristic in service.characteristics ?? [] { found[characteristic.uuid] = characteristic }
        phase = "read"
        readNext()
    }

    private func readNext() {
        guard let device = peripheral, index < ids.count,
            let characteristic = found[ids[index]], characteristic.properties.contains(.read)
        else { fail("Configured characteristic is not readable"); return }
        device.readValue(for: characteristic)
    }

    public func peripheral(_ device: CBPeripheral, didUpdateValueFor characteristic: CBCharacteristic, error: Error?) {
        guard device === peripheral, phase == "read", index < ids.count else { return }
        guard error == nil, characteristic.uuid == ids[index], let data = characteristic.value,
            (1...maxChunk).contains(data.count) else { fail("Invalid gateway read"); return }
        if index == 0 {
            guard let manifest = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
                manifest["schema_version"] as? Int == 2, let chunks = manifest["chunk_count"] as? Int,
                let bytes = manifest["length"] as? Int, (1..<ids.count).contains(chunks),
                (1...maxFrame).contains(bytes), bytes <= chunks * maxChunk
            else { fail("Invalid signed gateway manifest"); return }
            count = chunks
            length = bytes
        } else {
            received += data.count
            if received > length { fail("Invalid payload length"); return }
        }
        values[characteristic.uuid.uuidString.lowercased()] = hex(data)
        index += 1
        if index > count {
            guard received == length, let call = activeCall else { fail("Invalid payload length"); return }
            if let probe = probe, beforeValues == nil {
                startProbeWrite(device, probe)
            } else if probe != nil {
                guard let before = beforeValues else { fail("Missing initial BLE evidence"); return }
                let result = values
                clearSelection()
                close()
                call.resolve(["before_values": before, "values": result])
            } else {
                let result = values
                let token = selectionToken ?? ""
                close()
                call.resolve(["values": result, "selection_token": token])
            }
        } else {
            readNext()
        }
    }

    private func verifyProbeBefore(_ probe: ReceiptProbe) throws -> Bool {
        guard let manifestData = unhex(values[ids[0].uuidString.lowercased()], 1, maxChunk),
            let manifest = (try? JSONSerialization.jsonObject(with: manifestData)) as? [String: Any],
            let signature = unhex(manifest["signature"] as? String, 64, 64)
        else { return false }
        var payload = Data()
        for identifier in ids.dropFirst().prefix(count) {
            guard let chunk = unhex(values[identifier.uuidString.lowercased()], 1, maxChunk) else { return false }
            payload.append(chunk)
        }
        guard payload.count == length,
            try verifySignatureBytes(probe.publicKey, payload, signature),
            let frame = (try? JSONSerialization.jsonObject(with: payload)) as? [String: Any],
            frame["device_id"] as? String == probe.deviceId,
            frame["plc_id"] as? String == probe.plcId,
            frame["profile_fingerprint"] as? String == probe.profileFingerprint
        else { return false }
        if probe.simulation {
            guard let capability = frame["simulation_request_capability"] as? [String: Any],
                capability["protocol"] as? String == "agrinest-simulation-request-v1",
                capability["characteristic_uuid"] as? String == probe.characteristic.uuidString.lowercased(),
                frame["schema_version"] as? Int == 1,
                let boot = frame["boot_id"] as? String, !boot.isEmpty,
                let sequence = frame["sequence"] as? Int, sequence >= 0,
                let samples = frame["samples"] as? [String: Any], samples["main"] != nil,
                freshSimulationSamples(samples, limit: 14, maxAge: probe.maxSampleAge)
            else { return false }
            if let process = frame["process"] {
                guard let readings = process as? [String: Any],
                    freshSimulationSamples(readings, limit: 8, maxAge: probe.maxSampleAge)
                else { return false }
            }
        }
        if let receipt = frame["panel_receipt"] as? [String: Any],
            receipt["request_id"] as? String == probe.requestId,
            receipt["request_fingerprint"] as? String == probe.fingerprint,
            receipt["plc_id"] as? String == probe.plcId,
            receipt["session_id"] as? String == probe.sessionId {
            return false
        }
        return probe.current()
    }

    private func freshSimulationSamples(_ readings: [String: Any], limit: Int, maxAge: Double) -> Bool {
        guard readings.count <= limit else { return false }
        let now = Date().timeIntervalSince1970
        return readings.values.allSatisfy { value in
            guard let sample = value as? [String: Any], let at = sample["sampled_at_s"] as? Double,
                at.isFinite else { return false }
            return at <= now && now - at <= maxAge
        }
    }

    private func startProbeWrite(_ device: CBPeripheral, _ probe: ReceiptProbe) {
        do {
            guard try verifyProbeBefore(probe) else { fail("Receipt probe identity, signature, expiry or replay rejected"); return }
            guard let characteristic = found[probe.characteristic], characteristic.properties.contains(.write),
                probe.packets.allSatisfy({ $0.count <= device.maximumWriteValueLength(for: .withResponse) })
            else { fail("Confirmed BLE write unsupported by characteristic or MTU"); return }
            guard probe.current() else { fail("Prepared receipt probe expired"); return }
            beforeValues = values
            packetIndex = 0
            phase = "write"
            writeNextProbePacket(device, characteristic, probe)
        } catch {
            fail("Initial receipt probe evidence rejected")
        }
    }

    private func writeNextProbePacket(_ device: CBPeripheral, _ characteristic: CBCharacteristic, _ probe: ReceiptProbe) {
        guard probe.current(), packetIndex < probe.packets.count
        else { fail("Prepared request expired; transfer stopped"); return }
        device.writeValue(probe.packets[packetIndex], for: characteristic, type: .withResponse)
    }

    public func peripheral(_ device: CBPeripheral, didWriteValueFor characteristic: CBCharacteristic, error: Error?) {
        guard device === peripheral, phase == "write" else { return }
        guard let probe = probe, characteristic.uuid == probe.characteristic, error == nil
        else { fail("Confirmed receipt probe write failed; outcome uncertain"); return }
        packetIndex += 1
        if packetIndex < probe.packets.count {
            writeNextProbePacket(device, characteristic, probe)
            return
        }
        values.removeAll()
        index = 0
        count = 1
        length = 0
        received = 0
        phase = "read"
        readNext()
    }

    private func clearSelection() {
        selectedIdentifier = nil
        selectedService = nil
        selectedIDs.removeAll()
        selectionToken = nil
        selectedMonitorId = nil
    }

    private func fail(_ message: String) {
        clearSelection()
        guard let call = activeCall else { return }
        close()
        call.reject(message)
    }

    private func close() {
        activeCall = nil
        timeout?.cancel()
        timeout = nil
        if let alert = picker, alert.presentingViewController != nil { alert.dismiss(animated: true) }
        picker = nil
        central?.stopScan()
        if let device = peripheral {
            device.delegate = nil
            central?.cancelPeripheralConnection(device)
        }
        central?.delegate = nil
        central = nil
        peripheral = nil
        serviceID = nil
        ids.removeAll()
        candidates.removeAll()
        found.removeAll()
        values.removeAll()
        beforeValues = nil
        probe = nil
        packetIndex = 0
        index = 0
        count = 1
        length = 0
        received = 0
        phase = ""
    }

    private func hex(_ data: Data) -> String {
        data.map { String(format: "%02x", $0) }.joined()
    }

    private func unhex(_ value: String?, _ minimum: Int, _ maximum: Int) -> Data? {
        guard let value = value, value.utf8.count % 2 == 0,
            (minimum * 2...maximum * 2).contains(value.utf8.count),
            value.utf8.allSatisfy({ (48...57).contains($0) || (97...102).contains($0) }) else { return nil }
        var result = Data()
        let bytes = Array(value.utf8)
        func digit(_ byte: UInt8) -> UInt8 { byte <= 57 ? byte - 48 : byte - 87 }
        for i in stride(from: 0, to: bytes.count, by: 2) { result.append(digit(bytes[i]) * 16 + digit(bytes[i + 1])) }
        return result
    }

    private func verifySignatureBytes(_ key: Data, _ payload: Data, _ signature: Data) throws -> Bool {
        let publicKey = try P256.Signing.PublicKey(x963Representation: key)
        let signed = try P256.Signing.ECDSASignature(rawRepresentation: signature)
        return publicKey.isValidSignature(signed, for: payload)
    }

    @objc public func verifySignature(_ call: CAPPluginCall) {
        guard let key = unhex(call.getString("public_key"), 65, 65), key.first == 4,
            let payload = unhex(call.getString("payload"), 1, maxFrame),
            let signature = unhex(call.getString("signature"), 64, 64)
        else { call.reject("Invalid BLE signature or public key"); return }
        do {
            call.resolve(["verified": try verifySignatureBytes(key, payload, signature)])
        } catch { call.reject("BLE signature verification failed") }
    }

    private let checkpointQueue = DispatchQueue(label: "org.agrinest.ble.checkpoint")
    private func checkpointFile(_ key: String?) throws -> URL {
        guard let key = key, key.range(of: "^[a-f0-9]{64}$", options: .regularExpression) != nil
        else { throw NSError(domain: "AgrinestBle", code: 1) }
        let folder = try FileManager.default.url(for: .applicationSupportDirectory, in: .userDomainMask,
            appropriateFor: nil, create: true).appendingPathComponent("agrinest_ble", isDirectory: true)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        return folder.appendingPathComponent(key + ".json")
    }

    private func savedCheckpoint(_ file: URL) throws -> String? {
        do { return try String(contentsOf: file, encoding: .utf8) }
        catch let error as NSError {
            if error.domain == NSCocoaErrorDomain && error.code == NSFileReadNoSuchFileError { return nil }
            throw error
        }
    }

    @objc public func getCheckpoint(_ call: CAPPluginCall) {
        let key = call.getString("key")
        checkpointQueue.async {
            do {
                let value = try self.savedCheckpoint(self.checkpointFile(key))
                call.resolve(["value": value.map { $0 as Any } ?? NSNull()])
            } catch { call.reject("BLE checkpoint read failed") }
        }
    }

    @objc public func compareCheckpoint(_ call: CAPPluginCall) {
        let key = call.getString("key")
        let expected = call.getString("expected")
        guard let next = call.getString("next"), !next.isEmpty, next.utf8.count <= 8192
        else { call.reject("Invalid checkpoint"); return }
        checkpointQueue.async {
            do {
                let file = try self.checkpointFile(key)
                guard try self.savedCheckpoint(file) == expected else { call.resolve(["saved": false]); return }
                try Data(next.utf8).write(to: file, options: .atomic)
                call.resolve(["saved": true])
            } catch { call.reject("BLE checkpoint update failed") }
        }
    }
}
