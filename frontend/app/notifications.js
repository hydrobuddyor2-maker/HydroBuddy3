import { qs } from "./dom.js";

// Keep clipboard behavior identical across scientific and nutrition panels.
export async function copyText(text, failureMessage = "Copy failed") {
  if (navigator.clipboard?.writeText) return navigator.clipboard.writeText(text);
  const previous = document.activeElement;
  const textArea = document.createElement("textarea");
  textArea.value = text;
  textArea.setAttribute("readonly", "");
  textArea.style.position = "fixed";
  textArea.style.opacity = "0";
  // A modal dialog makes elements outside it inert.
  const container = previous?.closest("dialog[open]") || document.querySelector("dialog[open]") || document.body;
  container.appendChild(textArea);
  try {
    textArea.focus({ preventScroll: true });
    textArea.select();
    textArea.setSelectionRange(0, textArea.value.length);
    if (!document.execCommand("copy")) throw new Error(failureMessage);
  } finally {
    textArea.remove();
    previous?.focus({ preventScroll: true });
  }
}

export function createNotifications(i18n) {
  const apiStatus = qs("#apiStatus");
  const copySolverStatus = qs("#copySolverResultsStatus");
  const copyCalculatorStatus = qs("#copyCalculatorResultsStatus");
  const copyCalculatorButton = qs("#copyCalculatorResults");
  const solverApplyStatus = qs("#solverApplyStatus");
  let apiState = "ready";
  let solverTimer;
  let calculatorTimer;
  let applyTimer;

  function setApiStatus(message, state = "ready") {
    apiState = state;
    if (!apiStatus) return;
    apiStatus.textContent = message;
    apiStatus.dataset.state = state;
  }

  function refreshApiStatus() {
    const key = apiState === "loading"
      ? "status.loadingData"
      : apiState === "error"
        ? "status.dataIncomplete"
        : "status.apiReady";
    setApiStatus(i18n.t(key), apiState);
  }

  function timedStatus(element, message, timeout, timer, setTimer) {
    if (!element) return;
    element.textContent = message;
    if (timer) window.clearTimeout(timer);
    if (!message) {
      setTimer(undefined);
      return;
    }
    setTimer(window.setTimeout(() => {
      element.textContent = "";
      setTimer(undefined);
    }, timeout));
  }

  function setCopySolverStatus(message) {
    timedStatus(copySolverStatus, message, 2000, solverTimer, (value) => { solverTimer = value; });
  }
  function setCopyCalculatorStatus(message) {
    timedStatus(
      copyCalculatorStatus,
      message,
      2000,
      calculatorTimer,
      (value) => { calculatorTimer = value; },
    );
  }
  function setSolverApplyStatus(message) {
    timedStatus(solverApplyStatus, message, 2400, applyTimer, (value) => { applyTimer = value; });
  }

  function setCalculatorResultCurrent(isCurrent) {
    if (copyCalculatorButton) copyCalculatorButton.disabled = !isCurrent;
    if (!isCurrent) setCopyCalculatorStatus("");
  }

  function reportError(error, fallback = i18n.t("errors.unknown")) {
    window.alert(error?.message || fallback);
  }

  function finishStartup(errors) {
    setApiStatus(
      i18n.t(errors.length ? "status.dataIncomplete" : "status.apiReady"),
      errors.length ? "error" : "ready",
    );
  }

  return {
    copyText: text => copyText(text, i18n.t("errors.copyFailed")),
    finishStartup,
    refreshApiStatus,
    reportError,
    setApiStatus,
    setCalculatorResultCurrent,
    setCopyCalculatorStatus,
    setCopySolverStatus,
    setSolverApplyStatus,
  };
}
