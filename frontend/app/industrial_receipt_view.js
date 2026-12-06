import { exchangeGatewayReceiptProbe, receiptTransportKind, selectWebGatewayDevice } from "./ble_gateway.js";
import { isLocalRuntime } from "../runtime/client.js";
import { diagnosticLabel, diagnosticWarning, industrialError } from "./industrial_display.js";

let receiptTransferActive = false;

export function receiptProbeControls({ report, profile, api, textElement, current, t, simulation = false }) {
  const request = report.plc_panel_request?.request;
  const binding = profile?.ble_binding;
  if (request?.route !== "ble" || !(simulation ? binding?.simulation_request_uuid : binding?.receipt_probe_uuid)) return [];
  const label = t(simulation ? "industrial.sendSimulation" : "industrial.testReceipt");
  const button = textElement("button", label, "btn btn--outline");
  button.type = "button";
  button.id = simulation ? "stockSendSimulationRequest" : "stockTestReceipt";
  const status = textElement("p", "");
  status.setAttribute("role", "status");
  button.addEventListener("click", async () => {
    if (!current() || button.disabled) return;
    if (receiptTransferActive) {
      status.textContent = t("industrial.busy");
      return;
    }
    receiptTransferActive = true;
    button.disabled = true;
    let exchangeStarted = false;
    try {
      const transport = receiptTransportKind(isLocalRuntime());
      const windowsDesktop = transport === "windows";
      const device = transport === "web" ? await selectWebGatewayDevice(binding) : null;
      if (!current()) return;
      const transfer = simulation && !windowsDesktop
        ? await api.prepareSimulationRequest({ profile, reference: request }, t("stock.failed")) : null;
      if (!current()) return;
      exchangeStarted = true;
      const result = windowsDesktop
        ? await api.exchangeWindowsReceiptProbe({ profile, reference: request, simulation }, t("stock.failed"))
        : await exchangeGatewayReceiptProbe(binding, request,
          globalThis.navigator?.bluetooth, globalThis.crypto, undefined, current, transfer, device);
      if (!current()) return;
      const before = result.previous_evidence;
      const evaluated_at_s = Date.now() / 1000;
      const initial = await api.reviewGatewayFrame({ profile, evaluated_at_s, frame: before.frame, proof: before.proof },
        t("stock.failed"));
      if (!current()) return;
      if (!initial.accepted || !initial.device_authentication_verified) throw new Error(t("industrial.initialEvidence"));
      const review = await api.acceptGatewayFrame({ profile, frame: result.frame, proof: result.proof,
        previous: initial.checkpoint, panel_receipt_reference: request }, t("stock.failed"));
      if (!current()) return;
      if (!review.accepted || !review.device_authentication_verified || !review.panel_receipt_review?.matched
          || review.history_persisted !== true || review.boot_recovered !== false
          || review.hardware_command !== false) throw new Error(t("industrial.receiptRejected"));
      status.textContent = t("industrial.receiptConfirmed", {
        status: diagnosticLabel(t, "status", review.panel_receipt_review.status),
      });
    } catch (error) {
      if (current()) {
        status.textContent = t("industrial.receiptFailed");
        status.title = industrialError(t, error);
      }
    } finally {
      receiptTransferActive = false;
      // Only allow an explicit retry before any exchange could reach the PLC.
      if (!exchangeStarted && current() && Date.now() / 1000 < request.expires_at_s) button.disabled = false;
    }
  });
  return [button, status];
}

export function panelRequestStatus(report, textElement, t) {
  const request = report.plc_panel_request;
  const receipt = report.gateway_review?.panel_receipt_review;
  const rows = [];
  if (request) rows.push(textElement("p", t("industrial.requestStatus", {
    status: diagnosticLabel(t, "status", request.status),
    reasons: request.reasons.map(reason => diagnosticWarning(t, reason)).join(" "),
  })));
  if (receipt) rows.push(textElement("p", t("industrial.bleReceiptStatus", {
    status: diagnosticLabel(t, "status", receipt.status),
    reasons: receipt.reasons.map(reason => diagnosticWarning(t, reason)).join(" "),
  })));
  return rows;
}
