import { qs } from "./dom.js";
import { buildReviewedSolverPrintableText } from "./solver_printable.js";
import { createLatestRequestGate } from "../request_gate.js";

const HISTORY_DEFAULT_LIMIT = 1000;
const HISTORY_PREVIEW_MAX_LINES = 18;

function finiteTarget(value) {
  const number = Number(value);
  return Number.isFinite(number) ? number : 0;
}

export function formatSolverHistorySummary(entry, { locale, units }) {
  const date = new Date(entry?.created_at);
  const timestamp = Number.isNaN(date.getTime())
    ? "–"
    : new Intl.DateTimeFormat(locale, {
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    }).format(date);
  const targets = entry?.targets_mg_per_l || {};
  const formatTarget = (value) => String(Math.round(finiteTarget(value) * 10) / 10);
  const volume = units.formatVolumeValue(units.litersToDisplayVolume(Number(entry?.liters) || 0));
  const volumeUnit = units.getVolumeUnitDefinition().symbol;
  const nutrients = ["N_total", "P", "K"]
    .map((key) => `${key === "N_total" ? "N" : key}${formatTarget(targets[key])}`)
    .join("/");
  return `${timestamp} · ${volume} ${volumeUnit} · ${nutrients}`;
}

export function compactSolverHistoryPreview(text, moreLabel, maxLines = HISTORY_PREVIEW_MAX_LINES) {
  const lines = String(text || "").split("\n");
  if (lines.length <= maxLines) return lines.join("\n");
  return `${lines.slice(0, maxLines).join("\n")}\n\n… ${moreLabel}`;
}

export function createHistoryController({ api, i18n, notifications, units, onRestore }) {
  const card = qs("#solverHistoryCard");
  const list = qs("#solverHistoryList");
  const empty = qs("#solverHistoryEmpty");
  const count = qs("#solverHistoryCount");
  const dialog = qs("#solverHistoryDialog");
  const dialogMeta = qs("#solverHistoryDialogMeta");
  const dialogOutput = qs("#solverHistoryDialogOutput");
  const dialogStatus = qs("#solverHistoryDialogStatus");
  const copyButton = qs("#copySolverHistoryEntry");
  const restoreButton = qs("#restoreSolverHistoryEntry");
  const detailCache = new Map();
  const listRequests = createLatestRequestGate();
  const dialogRequests = createLatestRequestGate();
  const t = (key, params) => i18n.t(key, params);
  const versionControls = document.createElement("div");
  versionControls.hidden = true;
  let entries = [];
  let limit = HISTORY_DEFAULT_LIMIT;
  let activePreviewId = "";
  let activeDialogDetail = null;
  let preview = null;
  let mounted = false;

  function detailText(detail) {
    const setup = detail?.setup || {};
    return buildReviewedSolverPrintableText({
      result: detail?.result || {},
      calculation: detail?.calculation || {},
      liters: setup.liters ?? detail?.result?.liters,
      osmosisPercent: setup.water_profile?.osmosis_percent || 0,
      fertilizerKinds: detail?.fertilizer_kinds || {},
      t,
      units,
    });
  }

  function renderEmpty(messageKey = limit === 0 ? "history.disabled" : "history.empty") {
    empty.textContent = t(messageKey);
    empty.dataset.i18n = messageKey;
    empty.classList.toggle("is-hidden", entries.length > 0);
  }

  function positionPreview(button) {
    const anchor = button.getBoundingClientRect();
    const bounds = preview.getBoundingClientRect();
    const gap = 10;
    let left = anchor.right + gap;
    if (left + bounds.width > window.innerWidth - gap) left = anchor.left - bounds.width - gap;
    left = Math.max(gap, Math.min(left, window.innerWidth - bounds.width - gap));
    const top = Math.max(gap, Math.min(anchor.top, window.innerHeight - bounds.height - gap));
    preview.style.left = `${left}px`;
    preview.style.top = `${top}px`;
  }

  async function fetchDetail(entryId) {
    if (!detailCache.has(entryId)) {
      detailCache.set(
        entryId,
        api.fetchSolverHistoryEntry(entryId, t("errors.loadSolverHistoryEntry"))
          .catch((error) => {
            detailCache.delete(entryId);
            throw error;
          }),
      );
    }
    return detailCache.get(entryId);
  }

  async function showPreview(button, entryId) {
    if (!window.matchMedia("(hover: hover)").matches) return;
    activePreviewId = entryId;
    preview.textContent = t("status.loadingData");
    preview.classList.remove("is-hidden");
    positionPreview(button);
    try {
      const detail = await fetchDetail(entryId);
      if (activePreviewId !== entryId) return;
      preview.textContent = compactSolverHistoryPreview(
        detailText(detail),
        t("history.previewMore"),
      );
      positionPreview(button);
    } catch {
      if (activePreviewId === entryId) preview.textContent = t("history.previewUnavailable");
    }
  }

  function hidePreview(entryId) {
    if (activePreviewId !== entryId) return;
    activePreviewId = "";
    preview.classList.add("is-hidden");
  }

  function restoreEvidenceMessage(detail) {
    const evidence = detail.restore_evidence;
    if (evidence?.status === "changed") {
      return t("history.restoreMaterialsChanged", { names: evidence.materials.join(", ") });
    }
    if (evidence?.status === "unverifiable") return t("history.restoreEvidenceUnavailable");
    return "";
  }

  async function openDetail(entry) {
    const version = dialogRequests.reserve();
    activePreviewId = "";
    preview.classList.add("is-hidden");
    activeDialogDetail = null;
    versionControls.hidden = true;
    dialogMeta.textContent = formatSolverHistorySummary(entry, { locale: i18n.getLocale(), units });
    dialogOutput.textContent = t("status.loadingData");
    dialogStatus.textContent = "";
    copyButton.disabled = true;
    restoreButton.disabled = true;
    if (typeof dialog.showModal === "function") dialog.showModal();
    else dialog.setAttribute("open", "");
    try {
      const detail = await fetchDetail(entry.id);
      if (!dialogRequests.isCurrent(version) || !dialog.hasAttribute("open")) return;
      activeDialogDetail = detail;
      dialogOutput.textContent = detailText(detail);
      renderVersionControls(detail);
      copyButton.disabled = false;
      const restoreProblem = restoreEvidenceMessage(detail);
      restoreButton.disabled = Boolean(restoreProblem);
      dialogStatus.textContent = restoreProblem;
    } catch (error) {
      if (!dialogRequests.isCurrent(version) || !dialog.hasAttribute("open")) return;
      dialogOutput.textContent = t("history.previewUnavailable");
      notifications.reportError(error, t("errors.loadSolverHistoryEntry"));
    }
  }

  function renderEntries() {
    const locale = i18n.getLocale();
    list.replaceChildren(...entries.map((entry) => {
      const row = document.createElement("div");
      row.className = "rail-history-row";
      row.setAttribute("role", "listitem");

      const pinButton = document.createElement("button");
      pinButton.type = "button";
      pinButton.className = "rail-history-pin";
      pinButton.textContent = entry.pinned ? "★" : "☆";
      pinButton.setAttribute("aria-pressed", String(Boolean(entry.pinned)));
      const pinLabel = t(entry.pinned ? "history.unpin" : "history.pin");
      pinButton.setAttribute("aria-label", pinLabel);
      pinButton.title = pinLabel;
      pinButton.addEventListener("click", async () => {
        pinButton.disabled = true;
        try {
          await api.setSolverHistoryPinned(
            entry.id,
            !entry.pinned,
            t("errors.pinSolverHistory"),
          );
          await refresh();
        } catch (error) {
          pinButton.disabled = false;
          notifications.reportError(error, t("errors.pinSolverHistory"));
        }
      });

      const button = document.createElement("button");
      button.type = "button";
      button.className = "rail-history-entry";
      button.dataset.historyId = entry.id;
      button.textContent = formatSolverHistorySummary(entry, { locale, units });
      button.addEventListener("pointerenter", () => showPreview(button, entry.id));
      button.addEventListener("pointerleave", () => hidePreview(entry.id));
      button.addEventListener("focus", () => showPreview(button, entry.id));
      button.addEventListener("blur", () => hidePreview(entry.id));
      button.addEventListener("click", () => openDetail(entry));
      row.append(pinButton, button);
      return row;
    }));
    count.textContent = String(entries.length);
    renderEmpty();
  }

  async function refresh() {
    const version = listRequests.reserve();
    try {
      const data = await api.fetchSolverHistory(t("errors.loadSolverHistory"));
      if (!listRequests.isCurrent(version)) return;
      entries = Array.isArray(data?.entries) ? data.entries : [];
      limit = Number.isInteger(data?.limit) ? data.limit : HISTORY_DEFAULT_LIMIT;
      renderEntries();
    } catch {
      if (!listRequests.isCurrent(version)) return;
      entries = [];
      renderEntries();
      renderEmpty("history.unavailable");
    }
  }

  function refreshDisplay() {
    renderEntries();
    if (activeDialogDetail) dialogOutput.textContent = detailText(activeDialogDetail);
  }

  function renderVersionControls(detail) {
    versionControls.replaceChildren();
    versionControls.hidden = !detail.fingerprint;
    if (!detail.fingerprint) return;
    const stamp = document.createElement("code");
    stamp.textContent = detail.fingerprint.slice(0, 12);
    stamp.title = detail.fingerprint;
    versionControls.append(stamp);
    if (!detail.acceptance) {
      const reason = document.createElement("input");
      reason.placeholder = t("history.acceptReason");
      reason.setAttribute("aria-label", reason.placeholder);
      const accept = document.createElement("button");
      accept.type = "button";
      accept.textContent = t("history.acceptVersion");
      accept.disabled = true;
      reason.addEventListener("input", () => { accept.disabled = !reason.value.trim(); });
      accept.addEventListener("click", async () => {
        accept.disabled = true;
        try {
          const record = await api.acceptSolverVersion(detail.id, { fingerprint: detail.fingerprint, reason: reason.value.trim() }, t("errors.loadSolverHistoryEntry"));
          if (activeDialogDetail !== detail) return;
          detail.acceptance = record;
          renderVersionControls(detail);
          dialogStatus.textContent = t("history.versionAccepted");
          await refresh();
        } catch (error) {
          accept.disabled = false;
          notifications.reportError(error, t("errors.loadSolverHistoryEntry"));
        }
      });
      versionControls.append(reason, accept);
    } else {
      const note = document.createElement("p");
      note.textContent = `${t("history.versionAccepted")} ${detail.acceptance.reason}`;
      versionControls.append(note);
    }
    const versions = document.createElement("select");
    versions.setAttribute("aria-label", t("history.compareVersion"));
    function addVersionOption(label, value) {
      const option = document.createElement("option");
      option.value = value;
      option.textContent = label;
      versions.append(option);
    }
    addVersionOption(t("history.compareVersionPrompt"), "");
    for (const entry of entries) {
      if (entry.id !== detail.id && entry.fingerprint) addVersionOption(entry.created_at, entry.id);
    }
    if (versions.options.length > 1) {
      const comparisonRequests = createLatestRequestGate();
      versions.addEventListener("change", async () => {
        const version = comparisonRequests.reserve();
        const isCurrent = () => comparisonRequests.isCurrent(version)
          && activeDialogDetail === detail && dialog.hasAttribute("open") && versions.isConnected;
        const otherId = versions.value;
        dialogOutput.textContent = detailText(detail);
        if (!otherId) return;
        try {
          const comparison = await api.compareSolverVersions(detail.id, otherId, t("errors.loadSolverHistoryEntry"));
          if (!isCurrent()) return;
          dialogOutput.textContent = comparison.changes.length
            ? comparison.changes.map(({path, before, after, before_present, after_present}) => `${path.join(".")}: ${before_present === false ? "—" : JSON.stringify(before)} → ${after_present === false ? "—" : JSON.stringify(after)}`).join("\n")
            : t("history.noChanges");
        } catch (error) {
          if (isCurrent()) notifications.reportError(error, t("errors.loadSolverHistoryEntry"));
        }
      });
      versionControls.append(versions);
    }
  }

  function bindDialog() {
    copyButton.addEventListener("click", async () => {
      try {
        await notifications.copyText(dialogOutput.textContent);
        dialogStatus.textContent = t("status.copied");
      } catch (error) {
        notifications.reportError(error, t("errors.copyFailed"));
        dialogStatus.textContent = t("status.copyFailed");
      }
    });
    restoreButton.addEventListener("click", async () => {
      const selected = activeDialogDetail;
      if (!selected || !dialog.hasAttribute("open") || restoreButton.disabled) return;
      const version = dialogRequests.reserve();
      const isCurrent = () => dialogRequests.isCurrent(version)
        && selected === activeDialogDetail && dialog.hasAttribute("open");
      restoreButton.disabled = true;
      try {
        const detail = selected.fingerprint
          ? await api.fetchSolverHistoryEntry(selected.id, t("errors.loadSolverHistoryEntry"))
          : selected;
        if (!isCurrent()) return;
        const restoreProblem = restoreEvidenceMessage(detail);
        if (restoreProblem) {
          restoreButton.disabled = true;
          dialogStatus.textContent = restoreProblem;
          return;
        }
        await onRestore(detail.setup || {});
        if (!isCurrent()) return;
        notifications.setSolverApplyStatus(t("history.restored"));
        if (typeof dialog.close === "function") dialog.close();
        else dialog.removeAttribute("open");
      } catch (error) {
        if (!isCurrent()) return;
        restoreButton.disabled = false;
        notifications.reportError(error, t("errors.restoreSolverHistory"));
      }
    });
    dialog.addEventListener("close", () => {
      if (dialog.hasAttribute("open")) return;
      dialogRequests.invalidate();
      activeDialogDetail = null;
      copyButton.disabled = true;
      restoreButton.disabled = true;
      dialogStatus.textContent = "";
    });
  }

  function mount() {
    if (mounted) return;
    mounted = true;
    dialogOutput.before(versionControls);
    preview = document.createElement("pre");
    preview.className = "solver-history-preview is-hidden";
    preview.setAttribute("aria-hidden", "true");
    document.body.appendChild(preview);
    bindDialog();
    if (card) card.open = true;
    refresh();
  }

  return {
    mount,
    refresh,
    refreshDisplay,
    refreshLocalized: refreshDisplay,
  };
}
