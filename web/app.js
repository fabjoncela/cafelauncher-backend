"use strict";

const serviceStatus = document.querySelector("#service-status");
const applyProfileButton = document.querySelector("#apply-profile-button");
const applyGraphicsButton = document.querySelector("#apply-graphics-button");
const playButton = document.querySelector("#play-button");
const doAllButton = document.querySelector("#do-all-button");
const logFcButton = document.querySelector("#logfc-button");
const readyRepeekButton = document.querySelector("#rdyrepeek-button");
const checkPcButton = document.querySelector("#check-pc-button");
const profileSelect = document.querySelector("#profile-select");
const profileDpi = document.querySelector("#profile-dpi");
const profilePointer = document.querySelector("#profile-pointer");
const profileCfg = document.querySelector("#profile-cfg");
const profileDisplay = document.querySelector("#profile-display");
const profileCs2Display = document.querySelector("#profile-cs2-display");
const profileRevisionDisplay = document.querySelector("#profile-revision");
const profileCfgFiles = new Map();
const pointerSpeedLevels = [1, 2, 4, 6, 8, 10, 12, 14, 16, 18, 20];
const actionButtons = [doAllButton, logFcButton, readyRepeekButton, applyProfileButton, applyGraphicsButton, playButton, checkPcButton];
const resultPanel = document.querySelector("#result-panel");
const protocolFallback = document.querySelector("#protocol-fallback");
const protocolLink = document.querySelector("#protocol-link");
const unlockButton = document.querySelector("#unlock-button");
const recoveryDialog = document.querySelector("#recovery-dialog");
const recoveryDismiss = document.querySelector("#recovery-dismiss");
const recoveryAcknowledge = document.querySelector("#recovery-acknowledge");
const cancelActionButton = document.querySelector("#cancel-action-button");
const downloadActionLogButton = document.querySelector("#download-action-log-button");
const updateRunnerLink = document.querySelector("#update-runner-link");
const updateRunnerNote = document.querySelector("#update-runner-note");
const cancelNote = document.querySelector("#cancel-note");
const currentStepTiming = document.querySelector("#current-step-timing");
const confirmDialog = document.querySelector("#confirm-dialog");
const recentStorageKey = "cafelauncher-recent-actions";
const terminalStates = new Set(["COMPLETED", "PARTIAL", "SKIPPED", "FAILED", "CANCELED", "EXPIRED", "INTERRUPTED"]);
let csrfToken = "";
let runnerReadinessMode = "off";
let activeRequest = false;
let recoveryRequired = false;
let latestActionState = null;
let displayedProgressEventId = "";
let displayedProgressStartedAt = 0;
let profileSummaryRequest = 0;
let selectedProfileRevision = null;

const siteUpdatedTime = document.querySelector("#site-updated");
if (siteUpdatedTime?.dateTime) {
  const updatedAt = new Date(siteUpdatedTime.dateTime);
  if (!Number.isNaN(updatedAt.getTime())) {
    siteUpdatedTime.textContent = new Intl.DateTimeFormat(undefined, {
      year: "numeric", month: "short", day: "numeric", hour: "numeric", minute: "2-digit", timeZoneName: "short",
    }).format(updatedAt);
  }
}

const errorReportButton = document.querySelector("#error-report-button");
const errorReportDialog = document.querySelector("#error-report-dialog");
const errorReportStatus = document.querySelector("#error-report-status");
let latestReport = null;
let approvedPreview = null;
let reportSending = false;

const reportStepByLabel = new Map([
  ["Steam discovery", "steam-discovery"], ["CS2 path discovery", "cs2-discovery"], ["PC detection", "pc-detection"],
  ["Apply profile", "apply-profile"], ["Apply game graphics", "apply-graphics"], ["Play + Exec", "play-exec"],
  ["Do All", "do-all"], ["logFc", "logfc"], ["rdyrepeek", "rdyrepeek"], ["Prepare launcher", "prepare-launcher"],
  ["PowerShell host", "powershell-host"], ["Launcher verification", "prepare-launcher"], ["Local execution", "powershell-host"], ["Validate local result", "validate-local-result"], ["Publish result", "publish-result"],
]);
const reportVersionPattern = /^(?:0|[1-9][0-9]{0,4})(?:\.(?:0|[1-9][0-9]{0,4})){2}$/;
function rememberErrorReport(component, action, step, result, elapsedMs, version) {
  // Deliberately use only allowlisted labels and bounded measurements. Don't
  // read raw log/exception text, profile details or any request identifiers.
  if (!errorReportButton || !errorReportDialog || !errorReportStatus || !reportVersionPattern.test(version)) return;
  const next = {
    component, action: Object.prototype.hasOwnProperty.call(actionLabels, action) ? action : "none",
    step, result, version,
    elapsedMs: Number.isFinite(elapsedMs) && elapsedMs >= 0 && elapsedMs <= 900000 ? Math.round(elapsedMs) : null,
  };
  if (latestReport && Object.keys(next).every((key) => next[key] === latestReport.fields[key])) return;
  latestReport = { fields: Object.freeze(next), id: null, submitted: false };
  errorReportButton.hidden = false;
  errorReportButton.disabled = reportSending;
}

function rememberDashboardError(action, step, result = "unavailable", elapsedMs = null) {
  rememberErrorReport("Dashboard", action, step, result, elapsedMs, document.querySelector("#site-version").textContent.trim());
}

function rememberRunnerError(state) {
  const outcomes = { FAILED: "failed", PARTIAL: "partial", EXPIRED: "expired", INTERRUPTED: "interrupted" };
  const result = state.runnerUpdateRequired ? "update-required" :
    state.result?.data?.executionOutcomeKnown === false ? "unknown-outcome" : outcomes[state.state];
  if (!result || typeof result !== "string") return;
  const events = Array.isArray(state.events) ? state.events : [];
  const created = parseDiagnosticTime(state.createdUtc);
  const last = parseDiagnosticTime(events.at(-1)?.createdUtc);
  const elapsed = (last !== null && created !== null) ? last - created : null;
  if (!reportVersionPattern.test(state.runnerVersion || "")) {
    // No verified runner version; do not attribute this to the runner.
    rememberDashboardError(state.action, "read-result", result, elapsed);
    return;
  }
  const failed = Array.isArray(state.result?.steps) ? state.result.steps.find((step) => ["FAILED", "PARTIAL"].includes(step?.status)) : null;
  const fallback = events.slice().reverse().find((event) => ["FAILED", "PARTIAL"].includes(event?.step?.status));
  const step = state.runnerUpdateRequired ? "runner-update" :
    reportStepByLabel.get(fallback?.step?.name) || reportStepByLabel.get(failed?.name) || "action";
  rememberErrorReport("Web Runner", state.action, step, result, elapsed, state.runnerVersion);
}

errorReportButton?.addEventListener("click", () => {
  if (!latestReport || latestReport.submitted || reportSending) return;
  if (!latestReport.id) latestReport.id = window.crypto.randomUUID().replace(/-/g, "");
  approvedPreview = latestReport;
  const r = approvedPreview.fields;
  document.querySelector("#error-report-preview").textContent = [
    "Component: " + r.component, "Version: " + r.version, "Action: " + r.action, "Step: " + r.step,
    "Result: " + r.result, "Observed elapsed time: " + (r.elapsedMs === null ? "Unavailable" : r.elapsedMs + " ms"),
    "Report ID: " + approvedPreview.id,
  ].join("\n");
  errorReportStatus.textContent = "";
  errorReportDialog.showModal();
});
document.querySelector("#error-report-cancel")?.addEventListener("click", () => errorReportDialog.close());
document.querySelector("#error-report-submit")?.addEventListener("click", async () => {
  if (!errorReportDialog?.open || !approvedPreview || reportSending) return;
  const report = approvedPreview;
  approvedPreview = null;
  reportSending = true;
  errorReportButton.disabled = true;
  errorReportDialog.close();
  errorReportStatus.textContent = "Sending report to Sentry...";
  try {
    const response = await fetch("/v1/error-reports", {
      method: "POST", credentials: "omit", cache: "no-store", referrerPolicy: "no-referrer",
      redirect: "error", signal: AbortSignal.timeout(12000),
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...report.fields, reportId: report.id }),
    });
    const outcome = await response.json();
    if (response.ok && outcome.reportId === report.id) {
      report.submitted = true;
      errorReportStatus.textContent = "Sentry accepted your report. Report ID: " + report.id;
    } else if (response.status === 429) {
      errorReportStatus.textContent = "Error reporting is busy or reached its limit. Try again later.";
    } else if (response.status === 503) {
      errorReportStatus.textContent = "Error reporting is not currently available on this dashboard.";
    } else {
      report.submitted = true;
      errorReportStatus.textContent = "Could not confirm the report. It was not retried. Report ID: " + report.id;
    }
  } catch {
    report.submitted = true;
    errorReportStatus.textContent = "Could not confirm the report. It was not retried. Report ID: " + report.id;
  } finally {
    reportSending = false;
    errorReportButton.disabled = !latestReport || latestReport.submitted;
  }
});

function setServiceStatus(message, kind = "") {
  serviceStatus.textContent = message;
  serviceStatus.dataset.kind = kind;
}

function formatPointerSpeedLevel(value) {
  if (!Number.isInteger(value)) return "Unavailable";
  let index = pointerSpeedLevels.indexOf(value);
  if (index < 0) {
    index = 0;
    let nearestDistance = Number.POSITIVE_INFINITY;
    for (let candidate = 0; candidate < pointerSpeedLevels.length; candidate += 1) {
      const distance = Math.abs(pointerSpeedLevels[candidate] - value);
      if (distance < nearestDistance) {
        nearestDistance = distance;
        index = candidate;
      }
    }
  }
  return `${index + 1}/11`;
}

function formatCs2Resolution(graphics) {
  const settings = graphics?.Settings || {};
  const { Width: width, Height: height, RefreshHz: refreshHz } = settings;
  if (![width, height].every((value) => Number.isInteger(value) && value > 0)) return "Unavailable";
  if (graphics?.RefreshPolicy === "Highest") return `${width}x${height} @ highest refresh`;
  if (graphics?.RefreshPolicy === "Exact" && Number.isInteger(refreshHz) && refreshHz > 0) {
    return `${width}x${height} @${refreshHz} Hz`;
  }
  return "Unavailable";
}

// Only the selected canonical profile name is persisted; never the revision,
// credentials, action state or a user-controlled style value.
const PROFILE_PREFERENCE_KEY = "cafelauncher-selected-profile";
const CANONICAL_PROFILE_NAMES = new Set(["FabMode","ArliMode","BrileMode","ArmlMode","OliMode","Provmode"]);
function listedProfile(name) {
  return typeof name === "string" && [...profileSelect.options].some(option => option.value === name);
}
function updateProfileAccent() {
  const name = profileSelect.value;
  if (CANONICAL_PROFILE_NAMES.has(name) && listedProfile(name)) profileSelect.dataset.profileColor = name;
  else delete profileSelect.dataset.profileColor;
}
function restoreSelectedProfile() {
  try {
    const name = localStorage.getItem(PROFILE_PREFERENCE_KEY);
    if (CANONICAL_PROFILE_NAMES.has(name) && listedProfile(name)) profileSelect.value = name;
  } catch { /* Browser storage may be unavailable; retain the default. */ }
  updateProfileAccent();
}
function rememberSelectedProfile() {
  const name = profileSelect.value;
  updateProfileAccent();
  if (!CANONICAL_PROFILE_NAMES.has(name) || !listedProfile(name)) return;
  try { localStorage.setItem(PROFILE_PREFERENCE_KEY, name); }
  catch { /* Selection remains usable without persistence. */ }
}
async function refreshSelectedProfileSummary() {
  const profileName = profileSelect.value;
  const requestNumber = ++profileSummaryRequest;
  selectedProfileRevision = null;
  if (!profileName) {
    for (const element of [profileDpi, profilePointer, profileCfg, profileDisplay, profileCs2Display, profileRevisionDisplay]) element.textContent = "Unavailable";
    return;
  }
  profileDpi.textContent = "Loading…";
  profilePointer.textContent = "Loading…";
  profileCfg.textContent = profileCfgFiles.get(profileName) || "Unavailable";
  profileDisplay.textContent = "Loading…";
  profileCs2Display.textContent = "Loading…";
  profileRevisionDisplay.textContent = "Loading…";
  try {
    const bundle = await readJson(await fetch(`/v1/profiles/${encodeURIComponent(profileName)}/bundle`, {
      cache: "no-store",
      headers: { Accept: "application/json" },
    }));
    if (requestNumber !== profileSummaryRequest || profileSelect.value !== profileName) return;
    const profile = bundle.profile;
    selectedProfileRevision = Number.isSafeInteger(bundle.revision) && bundle.revision > 0 ? bundle.revision : null;
    profileRevisionDisplay.textContent = selectedProfileRevision === null ? "Unavailable" : String(selectedProfileRevision);
    profileDpi.textContent = Number.isInteger(profile.LogitechDPI) ? String(profile.LogitechDPI) : "Unavailable";
    profilePointer.textContent = formatPointerSpeedLevel(profile.PointerSpeed);
    const { Width: width, Height: height, RefreshHz: refreshHz } = profile;
    profileDisplay.textContent = [width, height, refreshHz].every(Number.isInteger)
      ? `${width}x${height} @${refreshHz} Hz`
      : "Unavailable";
    profileCs2Display.textContent = formatCs2Resolution(bundle.graphics);
  } catch {
    if (requestNumber !== profileSummaryRequest || profileSelect.value !== profileName) return;
    profileDpi.textContent = "Unavailable";
    profilePointer.textContent = "Unavailable";
    profileDisplay.textContent = "Unavailable";
    profileCs2Display.textContent = "Unavailable";
    selectedProfileRevision = null;
    profileRevisionDisplay.textContent = "Unavailable";
  }
}

function setUnlockButtonVisible(visible) {
  const alreadyRequired = recoveryRequired;
  recoveryRequired = visible;
  unlockButton.hidden = !visible;
  document.body.classList.toggle("action-recovery-visible", visible);
  if (visible) {
    activeRequest = true;
    setActionsDisabled(true);
    profileSelect.disabled = true;
    if (!alreadyRequired) showRecoveryDialog();
  }
}

function showRecoveryDialog() {
  if (!recoveryRequired || recoveryDialog.open) return;
  try {
    recoveryDialog.showModal();
    recoveryDismiss.focus();
  } catch {
    // Never unlock on unavailable modal support. Keep the visible review button.
    unlockButton.focus();
  }
}

function acknowledgeRecovery() {
  if (!recoveryRequired || !recoveryDialog.open) return;
  // The only place that clears an uncertain pending request. This is local
  // acknowledgment, not a replay, automatic retry, or a new backend action.
  setUnlockButtonVisible(false);
  recoveryDialog.close();
  clearPendingRequest();
  activeRequest = false;
  setActionsDisabled(false);
  profileSelect.disabled = false;
  profileSelect.focus();
  setServiceStatus("You confirmed this PC is ready for another action.", "ready");
}

function getPendingRequest() {
  try { return sessionStorage.getItem("cafelauncher-action-request") || ""; }
  catch { return ""; }
}

function setPendingRequest(requestId) {
  try { sessionStorage.setItem("cafelauncher-action-request", requestId); }
  catch { /* The current page can still track this action in memory. */ }
}

function clearPendingRequest() {
  try { sessionStorage.removeItem("cafelauncher-action-request"); }
  catch { /* Nothing else is needed if browser storage is disabled. */ }
}

function loadRecentActions() {
  try {
    const entries = JSON.parse(sessionStorage.getItem(recentStorageKey) || "[]");
    if (!Array.isArray(entries)) return [];
    return entries.filter((entry) => entry &&
      typeof entry.requestId === "string" && /^[A-Za-z0-9_-]{43}$/.test(entry.requestId) &&
      Object.prototype.hasOwnProperty.call(actionLabels, entry.action) &&
      typeof entry.state === "string" && terminalStates.has(entry.state) &&
      typeof entry.profile === "string" && entry.profile.length <= 64 &&
      typeof entry.executionOutcomeKnown === "boolean" &&
      typeof entry.completedUtc === "string");
  } catch {
    return [];
  }
}

function canRetryRecent(entry) {
  if (entry.action === "detect-pc") return entry.state !== "INTERRUPTED";
  if (entry.state === "EXPIRED") return true;
  return entry.state === "SKIPPED" && entry.executionOutcomeKnown === true;
}


// Recent history is a closed, read-only projection of the existing same-session
// result API. Never persist/fallback to result.data or untrusted diagnostic text.
const recentStepNames = new Set([
  "Runner update", "CafeLauncher action", "Check this PC", "Steam", "CS2",
  "Steam discovery", "CS2 path discovery", "PC detection", "logFc", "rdyrepeek",
  "Prepare launcher", "PowerShell host", "Launcher verification", "Local execution",
  "Validate local result", "Publish result",
  "Steam detection", "CS2 detection", "Active Steam session", "CS2 config path",
  "Check pending profile changes and Steam/CS2 session", "Profile state",
  "Check profile state and refresh verified snapshot", "Verify Steam and CS2 target",
  "Steam/CS2 preflight", "Apply profile", "Apply Profile",
  "Check graphics profile state and refresh snapshot", "Load and verify graphics helper",
  "Apply CS2 video and NVIDIA graphics settings", "Apply game graphics", "Game Graphics",
  "Fetch and verify profile, graphics, and CFG bundle", "Profile snapshot",
  "Recheck Steam session and CS2 config target", "PC session recheck",
  "Install reset baseline CFG", "Reset baseline CFG", "Install selected profile CFG", "Profile CFG",
  "Start CS2 through Steam", "Steam launch", "Play + Exec", "Play + Settings",
  "Logitech helper preparation (background)", "Windows mouse speed/acceleration",
  "Desktop color settings", "NVIDIA settings", "Logitech live DPI", "CS2 profile CFG",
  "Launch apps (without G HUB; including Mouse Pointer Options)",
  "Check Steam session", "Steam session", "Steam and CS2 target", "Verify FACEIT session",
  "FACEIT verification", "Check local FACEIT settings", "FACEIT website", "FACEIT Anti-Cheat",
  "Wait for FACEIT Anti-Cheat login", "Finish FACEIT sign-in", "Do All", "Set up Repeek",
]);
const recentStepStates = new Set(["SUCCESS", "PARTIAL", "SKIPPED", "FAILED", "PENDING", "RUNNING"]);
const recentEventStates = new Set(["REQUESTED", "CLAIMED", "RUNNING", "AWAITING_LOCAL_INPUT", ...terminalStates]);
const recentOutcomeDescriptions = new Map([
  ["COMPLETED", "The runner reported completion."],
  ["PARTIAL", "The runner reported partial completion."],
  ["SKIPPED", "The action was skipped."],
  ["FAILED", "The runner reported a failure."],
  ["CANCELED", "The action was canceled."],
  ["EXPIRED", "The runner did not claim this action in time."],
  ["INTERRUPTED", "The final outcome is uncertain. Check this PC before retrying."],
]);
// Only exact stock sentences (never arbitrary text or prefix/suffix matching).
const recentSafeDetails = new Set([
  "No active Steam session was found.",
  "An active signed-in Steam account was found.",
  "Steam is active for this Windows user.",
  "No unique validated CS2 config path was found. No files were changed.",
  "A unique validated CS2 config path was detected.",
  "A unique validated CS2 config target was not found.",
  "A current primary-backend snapshot was not verified.",
  "The full bundle was verified at one backend revision.",
  "The backend revision needs review in the Windows dashboard.",
  "Pending profile changes need review before Play + Exec.",
  "The Steam session and config target still match.",
  "The Steam session or CS2 config target changed; no game CFG files were changed.",
  "The baseline CFG was installed and verified.",
  "The baseline install was not verified; Steam will not be started.",
  "The selected profile CFG was installed and verified.",
  "The selected CFG install was not verified; Steam will not be started.",
  "The active Steam session changed; Steam was not started.",
  "The selected graphics preset was read from a verified snapshot.",
  "The graphics helper passed its pinned hash check and loaded.",
  "The cached Logitech helper is already present and SHA-256 verified.",
  "Background download completed; the pinned helper passed SHA-256 verification.",
  "No profile changes were confirmed.",
  "This stage stopped before a complete result was confirmed.",
  "The graphics action stopped before a complete result was confirmed.",
  "The action stopped before CafeLauncher could confirm every setting.",
  "The sequence stopped before CafeLauncher could confirm the next step.",
  "Do All stopped before the full sequence completed.",
  "The FACEIT Anti-Cheat window shows a signed-in account and Connected status.",
  "Anti-Cheat connected as the expected profile account.",
  "No profile settings or game files were changed because FACEIT did not show a confirmed signed-in and Connected state within 10 minutes.",
  "logFc stopped. Check Chrome or FACEIT Anti-Cheat on this PC.",
]);
function recentDetailStep(step) {
  if (!step || !recentStepStates.has(step.status)) return null;
  return {
    name: recentStepNames.has(step.name) ? step.name : "Other runner step",
    status: step.status,
    detail: recentSafeDetails.has(step.detail) ? step.detail : "",
  };
}
function recentEventElapsed(created, eventTime) {
  const utc = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z(?![\s\S])/;
  if (typeof created !== "string" || typeof eventTime !== "string" ||
      !utc.test(created) || !utc.test(eventTime)) return "";
  const ms = Date.parse(eventTime) - Date.parse(created);
  return Number.isFinite(ms) && ms >= 0 && ms <= 3600000 ? `+${(ms / 1000).toFixed(2)} s | ` : "";
}
function recentDetailProjection(entry, state) {
  if (!state || !Object.prototype.hasOwnProperty.call(actionLabels, entry.action) || state.requestId !== entry.requestId || state.action !== entry.action ||
      !terminalStates.has(entry.state) || state.state !== entry.state ||
      !(state.profile === entry.profile || (state.profile === null && entry.profile === ""))) return null;
  if (state.events != null && (!Array.isArray(state.events) || state.events.length > 64)) return null;
  if (state.result?.steps != null && (!Array.isArray(state.result.steps) || state.result.steps.length > 32)) return null;
  const lines = [`Outcome: ${entry.state}`, recentOutcomeDescriptions.get(entry.state)];
  const events = Array.isArray(state.events) ? state.events : [];
  const timeline = [];
  for (const event of events) {
    if (!event || !recentEventStates.has(event.state)) continue;
    const step = recentDetailStep(event.step);
    timeline.push(recentEventElapsed(state.createdUtc, event.createdUtc) + (step ? `${event.state} | ${step.name} | ${step.status}${step.detail ? " | " + step.detail : ""}` : event.state));
  }
  lines.push("", "Progress history (server-observed elapsed time, when available):", ...(timeline.length ? timeline : ["No progress details available."]));
  const steps = (state.result?.steps || []).map(recentDetailStep).filter(Boolean);
  lines.push("", "Result steps:", ...(steps.length ? steps.map((step) =>
    `${step.status} | ${step.name}${step.detail ? " | " + step.detail : ""}`) : ["No result steps available."]));
  lines.push("", "Only recognized steps and safe messages are included. Other local diagnostic details are omitted.");
  return lines.join("\n");
}
async function readRecentDetail(entry, signal) {
  if (typeof entry.requestId !== "string" || !/^[A-Za-z0-9_-]{43}(?![\s\S])/.test(entry.requestId)) return null;
  const response = await fetch(`/v1/actions/${encodeURIComponent(entry.requestId)}`, {
    method: "GET", credentials: "same-origin", cache: "no-store", redirect: "error", signal,
  });
  if ([401, 403, 404, 410].includes(response.status)) return null;
  if (!response.ok) throw new Error("Recent details unavailable");
  return recentDetailProjection(entry, await response.json());
}
const recentDetailDisposers = new Set();
function appendRecentDetails(item, entry) {
  const details = document.createElement("details");
  details.className = "recent-details";
  const summary = document.createElement("summary");
  summary.textContent = "View steps and result";
  const output = document.createElement("pre");
  output.className = "recent-detail-output";
  output.setAttribute("aria-live", "polite");
  const download = document.createElement("button");
  download.type = "button";
  download.className = "secondary-button recent-detail-download";
  download.textContent = "Download safe log";
  download.hidden = true;
  let request = null;
  let expiry = null;
  function clear() {
    request?.abort();
    request = null;
    if (expiry !== null) clearTimeout(expiry);
    expiry = null;
    output.textContent = "";
    download.hidden = true;
  }
  recentDetailDisposers.add(clear);
  details.addEventListener("toggle", async () => {
    clear();
    if (!details.open) return;
    const controller = new AbortController();
    request = controller;
    output.textContent = "Loading recent action details...";
    const timeout = setTimeout(() => controller.abort(), 10000);
    try {
      const text = await readRecentDetail(entry, controller.signal);
      if (request !== controller || !details.open || !details.isConnected) return;
      output.textContent = text || "Details expired or unavailable for this browser session.";
      download.hidden = !text;
      // Retain only the safe projection while expanded; no browser storage/cache.
      if (text) expiry = setTimeout(() => {
        clear();
        if (details.open && details.isConnected) output.textContent = "Details cleared. Close and reopen to check availability.";
      }, 60000);
    } catch {
      if (request === controller && details.open && details.isConnected)
        output.textContent = "Details unavailable. Close and reopen to try reading them again.";
    } finally {
      clearTimeout(timeout);
      if (request === controller) request = null;
    }
  });
  download.addEventListener("click", () => {
    if (download.hidden || !details.open || !details.isConnected) return;
    const blob = new Blob([output.textContent + "\n"], {type: "text/plain;charset=utf-8"});
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "cafelauncher-recent-action.txt";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  details.append(summary, output, download);
  item.append(details);
}

function renderRecentActions() {
  const list = document.querySelector("#recent-list");
  const empty = document.querySelector("#recent-empty");
  for (const dispose of recentDetailDisposers) dispose();
  recentDetailDisposers.clear();
  list.replaceChildren();
  const entries = loadRecentActions().slice(0, 6);
  empty.hidden = entries.length > 0;
  for (const entry of entries) {
    const item = document.createElement("li");
    item.className = "recent-entry";
    const main = document.createElement("div");
    main.className = "recent-entry-main";
    const title = document.createElement("strong");
    title.className = "recent-entry-title";
    title.textContent = `${actionLabels[entry.action]}${entry.profile ? ` · ${entry.profile}` : ""}`;
    const meta = document.createElement("span");
    meta.className = "recent-entry-meta";
    const date = new Date(entry.completedUtc);
    meta.textContent = `${entry.state} · ${Number.isNaN(date.getTime()) ? "Time unavailable" : date.toLocaleString()}`;
    main.append(title, meta);
    item.append(main);
    if (canRetryRecent(entry)) {
      const retry = document.createElement("button");
      retry.type = "button";
      retry.className = "secondary-button recent-retry";
      retry.disabled = activeRequest;
      retry.textContent = "Retry";
      retry.addEventListener("click", () => startAction(entry.action, entry.profile || null));
      item.append(retry);
    }
    appendRecentDetails(item, entry);
    list.append(item);
  }
}

function recordRecentAction(state) {
  if (!terminalStates.has(state.state) || !Object.prototype.hasOwnProperty.call(actionLabels, state.action)) return;
  const entries = loadRecentActions().filter((entry) => entry.requestId !== state.requestId);
  entries.unshift({
    requestId: state.requestId,
    action: state.action,
    profile: typeof state.profile === "string" ? state.profile : "",
    state: state.state,
    executionOutcomeKnown: state.result?.data?.executionOutcomeKnown === true,
    completedUtc: new Date().toISOString(),
  });
  try { sessionStorage.setItem(recentStorageKey, JSON.stringify(entries.slice(0, 6))); }
  catch { /* Action history is optional when browser storage is unavailable. */ }
  renderRecentActions();
}

function setReadiness(id, value, kind = "unknown") {
  const element = document.querySelector(`#${id}`);
  element.textContent = value;
  element.dataset.state = kind;
}

function setReadinessOverall(value, kind = "unknown") {
  setReadiness("readiness-overall", value, kind);
}

function updateReadinessFromPcCheck(state) {
  const data = state.result?.data;
  if (!data?.steam || !data?.cs2) {
    setReadiness("readiness-runner", "No confirmed response", "error");
    setReadinessOverall("Could not check", "error");
    document.querySelector("#readiness-note").textContent = "The runner did not return PC details. Check the action result before relying on this readiness check.";
    return;
  }
  const version = typeof state.runnerVersion === "string" && state.runnerVersion ? ` · v${state.runnerVersion}` : "";
  setReadiness("readiness-runner", `Connected${version}`, "ready");
  setReadiness("readiness-steam", data.steam.status === "DETECTED" ? "Detected" : "Not detected", data.steam.status === "DETECTED" ? "ready" : "warning");
  setReadiness("readiness-session", data.steam.activeSessionPresent ? "Signed in" : "Not signed in", data.steam.activeSessionPresent ? "ready" : "warning");
  setReadiness("readiness-cs2", data.cs2.status === "DETECTED" ? "One install found" : "No unique install", data.cs2.status === "DETECTED" ? "ready" : "warning");
  const isReady = data.steam.status === "DETECTED" && data.steam.activeSessionPresent && data.cs2.status === "DETECTED";
  setReadinessOverall(isReady ? "Checks passed" : "Needs attention", isReady ? "ready" : "warning");
  document.querySelector("#readiness-note").textContent = "This read-only check does not apply settings. Each action runs its own required checks, and CafeLauncher checks for runner updates when it starts.";
}

// Setup-card connection evidence only. Existing action/readiness admission is unchanged.
// A server-stamped runner event, not a download click or protocol launch, proves contact.
const RUNNER_SETUP_FRESH_MS = 120000;
let runnerSetupFreshUntil = 0;
let runnerSetupEvidenceGeneration = 0;
function renderRunnerSetup(kind, message) {
  const card = document.querySelector("#runner-setup-card");
  const status = document.querySelector("#runner-status");
  const help = document.querySelector("#runner-setup-help");
  if (card.dataset.state !== kind) {
    // Don't hide a focused link/summary. Let the user finish reading help.
    if (kind === "ready") {
      if (!help.contains(document.activeElement)) help.open = false;
    } else {
      help.open = true;
    }
    card.dataset.state = kind;
  }
  status.dataset.state = kind;
  if (status.textContent !== message) status.textContent = message;
  if (kind === "update") {
    if (document.querySelector("#readiness-runner")) setReadiness("readiness-runner", "Update required", "warning");
    const overall = document.querySelector("#readiness-overall");
    if (overall?.textContent === "Runner connected") setReadinessOverall("Not checked");
  }
}
function clearRunnerSetupEvidence(message = "Runner connection not confirmed.") {
  ++runnerSetupEvidenceGeneration;
  runnerSetupFreshUntil = 0;
  renderRunnerSetup("unknown", message);
  if (document.querySelector("#readiness-runner")) setReadiness("readiness-runner", "Connection not confirmed");
  const overall = document.querySelector("#readiness-overall");
  if (overall?.textContent === "Runner connected") setReadinessOverall("Not checked");
}
function updateRunnerSetupFromResponse(state, requestId, serverDate, observedAt = performance.now()) {
  ++runnerSetupEvidenceGeneration;
  const version = state?.runnerVersion;
  const events = Array.isArray(state?.events) ? state.events : [];
  const lastEvent = events[events.length - 1];
  const serverTime = Date.parse(serverDate || "");
  const eventTime = typeof lastEvent?.createdUtc === "string" ? Date.parse(lastEvent.createdUtc) : NaN;
  const age = serverTime - eventTime;
  if (!state || state.requestId !== requestId || typeof version !== "string" ||
      !/^\d{1,9}\.\d{1,9}\.\d{1,9}(?![\s\S])/.test(version) ||
      !Number.isFinite(age) || age < -2000 || age >= RUNNER_SETUP_FRESH_MS ||
      !["RUNNING", "AWAITING_LOCAL_INPUT", "COMPLETED", "PARTIAL", "SKIPPED", "FAILED"].includes(state.state) ||
      !["RUNNING", "AWAITING_LOCAL_INPUT", "COMPLETED", "PARTIAL", "SKIPPED", "FAILED"].includes(lastEvent?.state)) {
    clearRunnerSetupEvidence(state?.state === "EXPIRED"
      ? "Runner did not respond. Open or download CafeLauncher if needed."
      : "Runner connection not confirmed.");
    return;
  }
  runnerSetupFreshUntil = observedAt + RUNNER_SETUP_FRESH_MS - Math.max(0, age);
  if (state.runnerUpdateRequired === true) {
    renderRunnerSetup("update", `Runner v${version} needs an update.`);
  } else if (state.runnerUpdateRequired === false) {
    renderRunnerSetup("ready", `Runner connected · v${version}`);
  } else {
    clearRunnerSetupEvidence();
  }
}
function expireRunnerSetupEvidence(now = performance.now()) {
  if (runnerSetupFreshUntil > 0 && now >= runnerSetupFreshUntil) {
    clearRunnerSetupEvidence("Runner connection not recently confirmed.");
  }
}
function updateReadinessFromRunner(state) {
  if (document.querySelector("#runner-setup-card").dataset.state !== "ready") return;
  if (typeof state.runnerVersion !== "string" || !state.runnerVersion) return;
  setReadiness("readiness-runner", `Connected · v${state.runnerVersion}`, "ready");
  if (document.querySelector("#readiness-overall").dataset.state === "unknown") {
    setReadinessOverall("Runner connected", "ready");
  }
}

function updateReadinessFromProfileApply(state) {
  const dpi = state.result?.steps?.find((step) => step.name === "Logitech live DPI");
  if (!dpi) return;
  if (dpi.status === "SUCCESS") setReadiness("readiness-logitech", "Applied and verified", "ready");
  else if (dpi.status === "SKIPPED") setReadiness("readiness-logitech", "Skipped · see action result", "warning");
  else if (["FAILED", "PARTIAL"].includes(dpi.status)) setReadiness("readiness-logitech", "Needs attention · see action result", "error");
  else setReadiness("readiness-logitech", `${dpi.status} · see action result`, "warning");
}

async function readJson(response) {
  let body;
  try {
    body = await response.json();
  } catch {
    throw new Error(`CafeLauncher returned HTTP ${response.status}.`);
  }
  if (!response.ok) {
    const error = new Error(body?.message || `CafeLauncher returned HTTP ${response.status}.`);
    error.status = response.status;
    error.code = body?.error;
    throw error;
  }
  return body;
}

async function initialize() {
  let startupStep = 'dashboard';
  const start = performance.now();
  try {
    const session = await readJson(await fetch("/v1/actions/session", {
      credentials: "same-origin",
      cache: "no-store",
    }));
    csrfToken = session.csrfToken;
    runnerReadinessMode = ["explicit", "automatic"].includes(session.runnerReadinessMode) ? session.runnerReadinessMode : "off";
    document.querySelector("#check-runner-connection").textContent =
      runnerReadinessMode === "off" ? "Refresh connection status" : "Check connection";
    // The same-origin action session is ready. Revalidate recent Runner proof
    // after initial paint, in parallel with profile/schema reads; never wait
    // for those unrelated requests or launch a protocol here.
    scheduleInitialRunnerCheck();
    startupStep = 'load-profiles';
    const schema = await readJson(await fetch("/v1/viewer-schema", { cache: "no-store" }));
    profileSelect.replaceChildren();
    for (const profile of schema.profiles || []) {
      const option = document.createElement("option");
      option.value = profile.name;
      option.textContent = profile.name;
      if (CANONICAL_PROFILE_NAMES.has(profile.name)) option.dataset.profileColor = profile.name;
      profileSelect.append(option);
      if (typeof profile.name === "string" && typeof profile.cfg === "string") profileCfgFiles.set(profile.name, profile.cfg);
    }
    if (!profileSelect.options.length) throw new Error("No CafeLauncher profiles are available.");
    restoreSelectedProfile();
    profileSelect.disabled = false;
    await refreshSelectedProfileSummary();
    setActionsDisabled(false);
    setServiceStatus("Dashboard ready. Select an action to continue.", "ready");
    const pendingRequest = getPendingRequest();
    if (pendingRequest && /^[A-Za-z0-9_-]{43}$/.test(pendingRequest)) {
      activeRequest = true;
      setActionsDisabled(true);
      profileSelect.disabled = true;
      setServiceStatus("Reconnecting to the pending CafeLauncher action…", "working");
      const finished = await watchRequest(pendingRequest);
      if (finished) {
        activeRequest = false;
        setActionsDisabled(false);
        profileSelect.disabled = false;
      }
    }
  } catch (error) {
    rememberDashboardError("none", startupStep, "unavailable", performance.now() - start);
    setServiceStatus(error.message, "error");
  }
}

function newRequestId() {
  const bytes = crypto.getRandomValues(new Uint8Array(32));
  let binary = "";
  for (const value of bytes) binary += String.fromCharCode(value);
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}

// Browser protocol launch cannot prove that a Windows handler opened. The
// installed warmup URI does not send a session-bound acknowledgement. Never
// treat it, storage, browser focus, or the backend page health as Runner contact.
function isWindowsRunnerBrowser() {
  const platform = navigator.userAgentData?.platform || navigator.platform || "";
  return typeof platform === "string" && /^(?:Windows|Win32|Win64)$/i.test(platform);
}
const runnerCheckIdPattern = /^[A-Za-z0-9_-]{43}(?![\s\S])/;
async function revalidateRunnerCheckReceipt(current, signal) {
  if (runnerReadinessMode === "off") return false;
  const startedAt = performance.now();
  try {
    const response = await fetch("/v1/actions/readiness/recent", {
      method:"GET",credentials:"same-origin",cache:"no-store",redirect:"error",signal,
    });
    const state = response.ok ? await response.json() : null;
    const observedAt = performance.now();
    if (!current() || signal.aborted) return false;
    const version = state?.runnerVersion;
    const age = Date.parse(response.headers.get("Date") || "") - Date.parse(state?.acknowledgedUtc || "");
    const seconds = state?.expiresInSeconds;
    if (state?.state === "RECENT" && typeof version === "string" &&
        /^\d{1,9}\.\d{1,9}\.\d{1,9}(?![\s\S])/.test(version) &&
        Number.isFinite(age) && age >= -2000 && age < RUNNER_SETUP_FRESH_MS &&
        Number.isInteger(seconds) && seconds > 0 && seconds <= RUNNER_SETUP_FRESH_MS / 1000) {
      // Observational only: no nonce, capability, protocol launch or action.
      // Respect both actual acknowledgment age and the server expiry.
      const freshUntil = startedAt + Math.min(seconds * 1000, RUNNER_SETUP_FRESH_MS - Math.max(0,age));
      if (freshUntil <= observedAt) return false;
      runnerSetupFreshUntil = freshUntil;
      const verifiedAt = new Date(state.acknowledgedUtc).toLocaleTimeString();
      renderRunnerSetup("ready", `Runner verified recently · v${version} · ${verifiedAt}`);
      setReadiness("readiness-runner", "Verified recently", "ready");
      return true;
    }
  } catch {}
  return false;
}
async function checkRecentRunnerOnPageOpen() {
  if (activeRequest || getPendingRequest() || readinessCheckInFlight || runnerSetupFreshUntil > performance.now()) return;
  const generation = ++runnerSetupEvidenceGeneration;
  const current = () => generation === runnerSetupEvidenceGeneration && !activeRequest && !getPendingRequest();
  if (!isWindowsRunnerBrowser()) {
    clearRunnerSetupEvidence("Runner connection not confirmed on this browser. Windows is required.");
    return;
  }
  renderRunnerSetup("checking", "Checking recent Runner connection...");
  const controller = new AbortController();
  const deadline = setTimeout(() => controller.abort(), 5000);
  try {
    if (await revalidateRunnerCheckReceipt(current, controller.signal)) return;
    if (!current()) return;
    if (controller.signal.aborted) {
      clearRunnerSetupEvidence();
      return;
    }
    const entry = loadRecentActions()[0];
    if (!entry || !runnerCheckIdPattern.test(entry.requestId || "")) {
      clearRunnerSetupEvidence(runnerReadinessMode === "off"
        ? "Runner connection not confirmed. Select Refresh connection status to try again."
        : "Runner connection not confirmed. Select Check connection to try again.");
      return;
    }
    const response = await fetch(`/v1/actions/${encodeURIComponent(entry.requestId)}`, {
      method: "GET", credentials: "same-origin", cache: "no-store", redirect: "error", signal: controller.signal,
    });
    const observedAt = performance.now();
    const state = response.ok ? await response.json() : null;
    if (!current()) return;
    if (controller.signal.aborted || !state || state.action !== entry.action || state.state !== entry.state ||
        !(state.profile === entry.profile || (state.profile === null && entry.profile === ""))) {
      clearRunnerSetupEvidence();
      return;
    }
    updateRunnerSetupFromResponse(state, entry.requestId, response.headers.get("Date"), observedAt);
    updateReadinessFromRunner(state);
  } catch {
    if (current()) clearRunnerSetupEvidence();
  } finally {
    clearTimeout(deadline);
  }
}
let readinessCheckInFlight = false;
function runnerCheckHttpMessage(status) {
  switch (status) {
    case 401: return "Runner check session expired. Refresh this page, then check again.";
    case 403: return "Runner check session or origin was rejected. Refresh this page, then check again.";
    case 429: return "A Runner check is already pending or the service is busy. Wait 20 seconds, then check again.";
    case 503: return "Runner connection check is unavailable on the server. Refresh this page, then try again later.";
    case 404: return "Runner check expired or was not found. Check again.";
    default: return "Runner connection check failed on the server. Try again later.";
  }
}
async function checkRunnerConnection(deliberate = false) {
  if (!isWindowsRunnerBrowser() || activeRequest || getPendingRequest() ||
      readinessCheckInFlight || !deliberate) return;
  if (!csrfToken) {
    clearRunnerSetupEvidence("Runner check session is not ready. Refresh this page, then check again.");
    return;
  }
  if (runnerReadinessMode === "off") {
    // The server's native challenge is deliberately disabled during rollout.
    // Manual retry can still revalidate an existing same-session receipt.
    await checkRecentRunnerOnPageOpen();
    return;
  }
  const explicitOnly = runnerReadinessMode === "explicit";
  readinessCheckInFlight = true;
  const generation = ++runnerSetupEvidenceGeneration;
  const current = () => generation === runnerSetupEvidenceGeneration && !activeRequest && !getPendingRequest();
  const button = document.querySelector("#check-runner-connection");
  button.disabled = true;
  renderRunnerSetup("checking", "Checking Runner connection...");
  const controller = new AbortController();
  const started = performance.now();
  const deadline = setTimeout(() => controller.abort(), 20000);
  const common = {credentials:"same-origin",cache:"no-store",redirect:"error",signal:controller.signal};
  try {
    const challengePath = explicitOnly ? "/v1/actions/readiness/challenge/explicit" : "/v1/actions/readiness/challenge";
    const response = await fetch(challengePath, {...common, method:"POST",
      headers:{"Content-Type":"application/json","X-Cafe-CSRF":csrfToken},body:"{}"});
    if (!current()) return;
    if (!response.ok) {
      clearRunnerSetupEvidence(runnerCheckHttpMessage(response.status));
      return;
    }
    const challenge = await response.json().catch(() => null);
    const validId = value => typeof value === "string" && /^[A-Za-z0-9_-]{43}(?![\s\S])/.test(value);
    if (!current()) return;
    if (!challenge || !validId(challenge.checkId) || !validId(challenge.ackCapability) ||
        challenge.checkId === challenge.ackCapability || !Number.isInteger(challenge.expiresInSeconds) ||
        challenge.expiresInSeconds < 0 || challenge.expiresInSeconds > 20) {
      clearRunnerSetupEvidence("Runner check received an invalid response. Check again.");
      return;
    }
    if (challenge.expiresInSeconds === 0 || controller.signal.aborted || performance.now() >= started + 20000) {
      clearRunnerSetupEvidence("Runner check expired before connecting. Check again.");
      return;
    }
    const ends = Math.min(started + 20000, performance.now() + challenge.expiresInSeconds * 1000);
    // Separate check-only URI, never the installed legacy action handler.
    window.location.href = `cafelauncher-check://v1/check/${challenge.ackCapability}`;
    while (current() && !controller.signal.aborted && performance.now() < ends) {
      const result = await fetch("/v1/actions/readiness/status", {...common,method:"GET",
        headers:{"X-Cafe-Readiness-Id":challenge.checkId}});
      if (!current()) return;
      if (!result.ok) {
        clearRunnerSetupEvidence(runnerCheckHttpMessage(result.status));
        return;
      }
      const state = await result.json().catch(() => null);
      const observedAt = performance.now();
      if (!current()) return;
      if (controller.signal.aborted || observedAt >= ends) break;
      if (!state || state.checkId !== challenge.checkId) {
        clearRunnerSetupEvidence("Runner check received an invalid response. Check again.");
        return;
      }
      if (state.state === "CONNECTED" || state.state === "UPDATE_REQUIRED") {
        const version = state.runnerVersion;
        const age = Date.parse(result.headers.get("Date") || "") - Date.parse(state.acknowledgedUtc || "");
        if (typeof version !== "string" || !/^\d{1,9}\.\d{1,9}\.\d{1,9}(?![\s\S])/.test(version) ||
            !Number.isFinite(age) || age < -2000 || age > 20000) {
          clearRunnerSetupEvidence("Runner check received an invalid or stale acknowledgment. Check again.");
          return;
        }
        runnerSetupFreshUntil = observedAt + RUNNER_SETUP_FRESH_MS - Math.max(0,age);
        if (state.state === "CONNECTED") {
          renderRunnerSetup("ready", `Runner connected · v${version}`);
          updateReadinessFromRunner({runnerVersion:version});
        } else renderRunnerSetup("update", `Runner v${version} needs an update.`);
        return;
      }
      if (state.state !== "PENDING") {
        clearRunnerSetupEvidence("Runner check received an invalid response. Check again.");
        return;
      }
      await new Promise(resolve => setTimeout(resolve, 750));
    }
    if (current()) clearRunnerSetupEvidence("Runner did not confirm within 20 seconds. Check that the current Runner is installed, then check again.");
  } catch {
    if (current()) clearRunnerSetupEvidence(controller.signal.aborted
      ? "Runner check timed out. Check again."
      : "Runner connection check could not reach the server. Check again.");
  } finally {
    clearTimeout(deadline);
    controller.abort();
    readinessCheckInFlight = false;
    button.disabled = false;
  }
}
function scheduleInitialRunnerCheck() {
  // Give the page an initial paint first. A custom protocol launch can show
  // a browser consent prompt even when the handler is installed. Only a
  // deliberate click may cross that boundary; a receipt GET is passive.
  const check = () => window.setTimeout(() => {
    if (activeRequest || getPendingRequest()) return;
    void checkRecentRunnerOnPageOpen();
  }, 0);
  if (typeof window.requestAnimationFrame === "function") window.requestAnimationFrame(check);
  else check();
}
function setActionsDisabled(disabled) {
  for (const button of actionButtons) button.disabled = disabled;
  for (const button of document.querySelectorAll("#recent-list .recent-retry")) button.disabled = disabled;
}

const actionLabels = {
  "detect-pc": "Check this PC",
  "apply-profile": "Apply profile",
  "apply-graphics": "Apply game graphics",
  "play-exec": "Play + Exec",
  "do-all": "Do All",
  logfc: "logFc",
  rdyrepeek: "rdyrepeek",
};

function confirmAction(action, profile) {
  const label = actionLabels[action];
  document.querySelector("#confirm-title").textContent = `${label} · ${profile}`;
  const descriptions = {
    "apply-profile": `CafeLauncher will apply the verified ${profile} profile to this Windows session. This can change mouse and NVIDIA settings, install the profile CFG, and set supported Logitech live DPI when the mouse is connected. It also honors the profile's LaunchApps setting: when enabled, CafeLauncher starts Steam and FACEIT Anti-Cheat, opens FACEIT matchmaking and the profile's configured website, and opens Mouse Pointer Options. G HUB stays closed so it cannot overwrite live DPI.`,
    "apply-graphics": `CafeLauncher will apply the verified ${profile} CS2 video settings and supported NVIDIA scaling. CS2 must be closed.`,
    "play-exec": `CafeLauncher will verify the current ${profile} profile and CFG, install the reset baseline and profile CFG, then ask Steam to start CS2.`,
    "do-all": `CafeLauncher opens Steam if closed, waits for your existing session, and checks the CS2 install. It then runs your configured logFc for this profile. Finish any prompts on this PC. Only after it verifies the expected FACEIT account and Anti-Cheat connection will it apply the profile, apply game graphics, and run Play + Exec. It stops on failure and rechecks Anti-Cheat before launching CS2.`,
  };
  document.querySelector("#confirm-description").textContent = descriptions[action];
  confirmDialog.showModal();
  return new Promise((resolve) => {
    confirmDialog.addEventListener("close", () => resolve(confirmDialog.returnValue === "confirm"), { once: true });
  });
}

document.querySelector("#confirm-cancel").addEventListener("click", () => confirmDialog.close("cancel"));
document.querySelector("#confirm-accept").addEventListener("click", () => confirmDialog.close("confirm"));
profileSelect.addEventListener("change", () => { rememberSelectedProfile(); void refreshSelectedProfileSummary(); });

function renderResult(state) {
  latestActionState = state;
  resultPanel.hidden = false;
  protocolFallback.hidden = state.state !== "REQUESTED";
  if (state.state === "REQUESTED") {
    protocolLink.href = `cafelauncher://v1/run/${encodeURIComponent(state.requestId)}`;
  }
  const statePill = document.querySelector("#result-state");
  statePill.textContent = state.state;
  statePill.className = "state-pill";
  if (["COMPLETED", "SUCCESS"].includes(state.state)) statePill.classList.add("success");
  else if (["FAILED", "INTERRUPTED"].includes(state.state)) statePill.classList.add("failure");
  else statePill.classList.add("warning");

  const title = document.querySelector("#result-heading");
  title.textContent = `${actionLabels[state.action] || "CafeLauncher action"}${state.profile ? ` · ${state.profile}` : ""}`;
  const result = state.result;
  const terminal = terminalStates.has(state.state);
  cancelActionButton.hidden = terminal || !state.requestId;
  cancelActionButton.disabled = Boolean(state.cancelRequested);
  cancelActionButton.textContent = state.cancelRequested ? "Stop requested…" : "Stop action";
  downloadActionLogButton.hidden = !state.requestId;
  updateRunnerLink.hidden = !state.runnerUpdateRequired;
  updateRunnerNote.hidden = !state.runnerUpdateRequired;
  cancelNote.hidden = terminal || !state.requestId;
  const fallbackSummary = state.state === "EXPIRED"
    ? "The runner did not claim this request before it expired. Check that CafeLauncher is installed on this PC, then retry."
    : state.state === "CANCELED"
      ? "The action was canceled before it started."
    : state.state === "INTERRUPTED"
      ? "The runner stopped without a final result. The action may have partly changed this PC; check it before retrying."
      : "The runner has not reported a final result yet.";
  document.querySelector("#result-summary").textContent = result?.summary || fallbackSummary;
  updateLiveActionTimer(state);

  const list = document.querySelector("#result-steps");
  list.replaceChildren();
  const steps = result?.steps || state.events?.filter((event) => event.step).map((event) => event.step) || [];
  for (const step of steps) {
    const item = document.createElement("li");
    const label = document.createElement("span");
    label.className = "step-status";
    label.textContent = step.status;
    const name = document.createElement("strong");
    name.textContent = step.name;
    const detail = document.createElement("span");
    detail.className = "step-detail";
    detail.textContent = step.detail || "";
    item.append(label, name, detail);
    list.append(item);
  }

  const data = document.querySelector("#result-data");
  if (result?.data) {
    data.hidden = false;
    data.textContent = JSON.stringify(result.data, null, 2);
  } else {
    data.hidden = true;
    data.textContent = "";
  }
}

function updateLiveActionTimer(state) {
  if (!currentStepTiming) return;
  if (!state?.requestId || terminalStates.has(state.state)) {
    currentStepTiming.hidden = true;
    displayedProgressEventId = "";
    displayedProgressStartedAt = 0;
    return;
  }
  const events = Array.isArray(state.events) ? state.events : [];
  const currentEvent = [...events].reverse().find((event) => event?.step);
  if (!currentEvent?.step) {
    currentStepTiming.textContent = "Waiting for the runner’s first progress update…";
    currentStepTiming.hidden = false;
    return;
  }
  const eventId = currentEvent.eventId || `${currentEvent.createdUtc || ""}:${currentEvent.step.name || ""}:${currentEvent.step.status || ""}`;
  if (eventId !== displayedProgressEventId) {
    displayedProgressEventId = eventId;
    displayedProgressStartedAt = performance.now();
  }
  const status = currentEvent.step.status || "RUNNING";
  const name = currentEvent.step.name || "CafeLauncher action";
  if (status !== "RUNNING") {
    currentStepTiming.textContent = status === "PENDING"
      ? `Waiting for input: ${name} · PENDING`
      : `Last stage: ${name} · ${status} · Waiting for the runner result…`;
    currentStepTiming.hidden = false;
    return;
  }
  const elapsed = formatElapsedMs(performance.now() - displayedProgressStartedAt);
  currentStepTiming.textContent = `Current stage: ${name} · RUNNING · ${elapsed}`;
  currentStepTiming.hidden = false;
}

function downloadActionLog() {
  const state = latestActionState;
  if (!state) return;
  const events = Array.isArray(state.events) ? state.events : [];
  const createdAt = parseDiagnosticTime(state.createdUtc);
  const reportDownloadedAt = new Date();
  const observedAgeMs = createdAt === null ? null : reportDownloadedAt.getTime() - createdAt;
  const lines = [
    "CafeLauncher action report",
    `Action: ${actionLabels[state.action] || state.action || "Unknown"}`,
    `Profile: ${state.profile || "None"}`,
    `State: ${state.state || "Unknown"}`,
    `Created (UTC): ${state.createdUtc || "Unknown"}`,
    `Runner version: ${state.runnerVersion || "Unknown"}`,
    `Minimum runner version: ${state.minimumRunnerVersion || "Unknown"}`,
    `Runner update required: ${state.runnerUpdateRequired ? "Yes" : "No"}`,
    `Cancel requested: ${state.cancelRequestedUtc || (state.cancelRequested ? "Yes (time unavailable)" : "No")}`,
    `Report downloaded (local): ${reportDownloadedAt.toISOString()}`,
    `Request age at download (client clock estimate): ${formatElapsedMs(observedAgeMs)}`,
    "",
    "Timeline (timestamps and intervals are server recorded):",
  ];
  if (events.length === 0) lines.push("  No runner events were received.");
  let previousEventAt = null;
  for (const event of events) {
    const step = event.step;
    const eventAt = parseDiagnosticTime(event.createdUtc);
    const sincePrevious = previousEventAt === null || eventAt === null ? "unavailable" : formatElapsedMs(eventAt - previousEventAt);
    const sinceCreated = createdAt === null || eventAt === null ? "unavailable" : formatElapsedMs(eventAt - createdAt);
    lines.push(`  ${event.createdUtc || "Time unavailable"} · +${sincePrevious} since previous event · +${sinceCreated} since request · ${event.state || "EVENT"}${step ? ` · ${redactDiagnosticText(step.name)} · ${step.status} · ${redactDiagnosticText(step.detail)}` : ""}`);
    if (eventAt !== null) previousEventAt = eventAt;
  }
  if (events.length > 0) {
    const lastEventAt = parseDiagnosticTime(events.at(-1)?.createdUtc);
    lines.push(`  Server-observed time to last event: ${createdAt === null || lastEventAt === null ? "unavailable" : formatElapsedMs(lastEventAt - createdAt)}`);
    lines.push("  These intervals include runner work and network/server reporting delay; they are not CPU-only timings.");
  } else {
    lines.push("  With no events, the report cannot identify whether time was spent before the runner reported, during network communication, or in a local prompt.");
  }
  const result = state.result;
  if (result) {
    lines.push("", `Summary: ${redactDiagnosticText(result.summary || "No summary returned.")}`, "Result steps:");
    const steps = Array.isArray(result.steps) ? result.steps : [];
    if (steps.length === 0) lines.push("  No result steps returned.");
    for (const step of steps) lines.push(`  ${step.status || "UNKNOWN"} · ${redactDiagnosticText(step.name || "Unnamed step")} · ${redactDiagnosticText(step.detail)}`);
  }
  lines.push("", "Local paths, device identifiers, and raw result data are omitted from this report.");
  const blob = new Blob([lines.join("\n") + "\n"], { type: "text/plain;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `cafelauncher-action-${state.action || "report"}-${new Date().toISOString().replace(/[:.]/g, "-")}.txt`;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function parseDiagnosticTime(value) {
  if (!value) return null;
  const parsed = Date.parse(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function formatElapsedMs(value) {
  if (!Number.isFinite(value) || value < 0) return "unavailable";
  if (value < 1000) return `${Math.round(value)} ms`;
  return `${(value / 1000).toFixed(2)} s`;
}

function redactDiagnosticText(value) {
  return String(value || "")
    .replace(/(?:\b[A-Za-z]:\\|\\\\)[^\r\n"'<>|?*]*/g, "[local path]")
    .replace(/\b\d{17}\b/g, "[account id]");
}

async function watchRequest(requestId, action = "none") {
  let delay = 700;
  while (true) {
    let state;
    try {
      const response = await fetch(`/v1/actions/${encodeURIComponent(requestId)}`, {
        credentials: "same-origin",
        cache: "no-store",
      });
      const observedAt = performance.now();
      state = await readJson(response);
      updateRunnerSetupFromResponse(state, requestId, response.headers.get("Date"), observedAt);
    } catch (error) {
      clearRunnerSetupEvidence();
      rememberDashboardError(action, "read-result");
      if (error.status && error.status < 500) {
        resultPanel.hidden = false;
        document.querySelector("#result-heading").textContent = "Action status unavailable";
        document.querySelector("#result-state").textContent = "CHECK PC";
        document.querySelector("#result-summary").textContent = `${error.message} The action may already have started. Check this PC before trying again.`;
        setUnlockButtonVisible(true);
        setServiceStatus("The request state is uncertain; action buttons stay disabled to prevent a duplicate run.", "error");
        return false;
      }
      setServiceStatus(`Connection lost while checking the action result. Retrying automatically: ${error.message}`, "notice");
      await new Promise((resolve) => setTimeout(resolve, delay));
      delay = Math.min(1000, delay + 150);
      continue;
    }
    updateReadinessFromRunner(state);
    renderResult(state);
    rememberRunnerError(state);
    if (["COMPLETED", "PARTIAL", "SKIPPED", "FAILED", "CANCELED", "EXPIRED", "INTERRUPTED"].includes(state.state)) {
      if (state.action === "detect-pc") updateReadinessFromPcCheck(state);
      if (state.action === "apply-profile") updateReadinessFromProfileApply(state);
      recordRecentAction(state);
      if (state.state === "INTERRUPTED" || state.result?.data?.executionOutcomeKnown === false) {
        setServiceStatus("The action may have changed this PC without a confirmed result. Check it before allowing another action.", "error");
        setUnlockButtonVisible(true);
        return false;
      }
      const statusText = `Action finished: ${state.state}.`;
      setServiceStatus(statusText, state.state === "COMPLETED" ? "ready" : "notice");
      clearPendingRequest();
      return true;
    }
    const events = state.events || [];
    const current = (events.length ? events[events.length - 1].state : "") || state.state;
    setServiceStatus(current === "AWAITING_LOCAL_INPUT" ? "Waiting for a Windows or device prompt on this PC…" : "Action running on this PC…", "working");
    await new Promise((resolve) => setTimeout(resolve, delay));
    delay = Math.min(1000, delay + 150);
  }
}

async function requestActionCancellation() {
  const state = latestActionState;
  if (!state?.requestId || terminalStates.has(state.state) || state.cancelRequested) return;
  if (!window.confirm("Ask CafeLauncher on this PC to stop? It may have already applied some settings. If the result is interrupted, check the PC before running another action.")) return;
  cancelActionButton.disabled = true;
  cancelActionButton.textContent = "Sending stop request…";
  try {
    const response = await readJson(await fetch(`/v1/actions/${encodeURIComponent(state.requestId)}/cancel`, {
      method: "POST",
      credentials: "same-origin",
      cache: "no-store",
      headers: { "Content-Type": "application/json", "X-Cafe-CSRF": csrfToken },
      body: "{}",
    }));
    if (response.cancelRequested) {
      renderResult({ ...state, state: response.state, cancelRequested: true, cancelRequestedUtc: state.cancelRequestedUtc || new Date().toISOString() });
      setServiceStatus(response.state === "CANCELED" ? "Canceled before the runner started." : "Stop requested. Waiting for the PC runner to respond…", "notice");
    } else {
      cancelActionButton.hidden = true;
      setServiceStatus(`The action already finished with state ${response.state}. Loading its result…`, "notice");
    }
  } catch (error) {
    cancelActionButton.disabled = false;
    cancelActionButton.textContent = "Stop action";
    rememberDashboardError(latestActionState?.action, "cancel-action");
    setServiceStatus(`Could not send the stop request: ${error.message}`, "error");
  }
}

cancelActionButton.addEventListener("click", requestActionCancellation);
downloadActionLogButton.addEventListener("click", downloadActionLog);

unlockButton.addEventListener("click", showRecoveryDialog);
recoveryDismiss.addEventListener("click", () => recoveryDialog.close());
recoveryDialog.addEventListener("close", () => {
  // Escape, dismiss, or any ordinary close is not acknowledgment.
  if (recoveryRequired) unlockButton.focus();
});
recoveryAcknowledge.addEventListener("click", acknowledgeRecovery);

async function startAction(action, profile = null) {
  if (activeRequest || !csrfToken) return;
  const reportStarted = performance.now();
  activeRequest = true;
  setActionsDisabled(true);
  profileSelect.disabled = true;
  // An explicitly chosen recent-action Retry may reference a different
  // profile. Select it and obtain a fresh revision before any action ticket.
  // A slow/failed profile refresh never reuses the previous profile revision.
  if (profile !== null) {
    if (listedProfile(profile) && profileSelect.value !== profile) {
      profileSelect.value = profile;
      rememberSelectedProfile();
      await refreshSelectedProfileSummary();
    } else if (listedProfile(profile) && !Number.isSafeInteger(selectedProfileRevision)) {
      await refreshSelectedProfileSummary();
    }
    if (!listedProfile(profile) || profileSelect.value !== profile || !Number.isSafeInteger(selectedProfileRevision) || selectedProfileRevision < 1) {
      activeRequest = false;
      setActionsDisabled(false);
      profileSelect.disabled = false;
      setServiceStatus("The selected profile revision is unavailable. Refresh and try again.", "error");
      return;
    }
  }
  // Apply Profile is a one-click action, matching the local CafeLauncher dashboard.
  // Its profile routine already applies settings and launches configured apps.
  if (action !== "detect-pc" && action !== "apply-profile" && action !== "logfc" && action !== "rdyrepeek") {
    try {
      if (!(await confirmAction(action, profile))) {
        activeRequest = false;
        setActionsDisabled(false);
        profileSelect.disabled = false;
        setServiceStatus("Action canceled before it started.", "notice");
        return;
      }
    } catch (error) {
      activeRequest = false;
      setActionsDisabled(false);
      profileSelect.disabled = false;
      rememberDashboardError(action, "request-approval", "failed", performance.now() - reportStarted);
      setServiceStatus(error.message, "error");
      return;
    }
  }
  resultPanel.hidden = true;
  setServiceStatus("Preparing a short-lived action request…", "working");
  let requestResolved = false;
  let finished = false;
  let ticket = null;
  try {
    const requestId = newRequestId();
    setPendingRequest(requestId);
    let retryDelay = 700;
    let revisionRefreshAttempted = false;
    while (!ticket) {
      try {
        ticket = await readJson(await fetch("/v1/actions", {
          method: "POST",
          credentials: "same-origin",
          cache: "no-store",
          headers: { "Content-Type": "application/json", "X-Cafe-CSRF": csrfToken },
          body: JSON.stringify({ action, profile, clientRequestId: requestId,
            profileRevision: profile === null ? null : selectedProfileRevision }),
        }));
      } catch (error) {
        if (error.code === "profile_revision_changed" && !revisionRefreshAttempted) {
          revisionRefreshAttempted = true;
          setServiceStatus("The selected profile changed. Refreshing it before starting the action…", "notice");
          await refreshSelectedProfileSummary();
          if (!Number.isSafeInteger(selectedProfileRevision) || selectedProfileRevision < 1) throw new Error("The latest profile could not be loaded. Try again when the connection is available.");
          continue;
        }
        if (error.status && error.status < 500) {
          clearPendingRequest();
          requestResolved = true;
          throw error;
        }
        rememberDashboardError(action, "queue-action", "unavailable", performance.now() - reportStarted);
        setServiceStatus(`Ticket response is uncertain. Retrying the same request safely: ${error.message}`, "notice");
        await new Promise((resolve) => setTimeout(resolve, retryDelay));
        retryDelay = Math.min(3000, retryDelay + 400);
      }
    }
    requestResolved = true;
    setPendingRequest(ticket.requestId);
    const revisionMessage = Number.isInteger(ticket.profileRevision) ? ` using backend version ${ticket.profileRevision}` : "";
    setServiceStatus(`Opening CafeLauncher on this PC${revisionMessage}…`, "working");
    window.location.href = `cafelauncher://v1/run/${encodeURIComponent(ticket.requestId)}`;
    finished = await watchRequest(ticket.requestId, action);
  } catch (error) {
    rememberDashboardError(action, ticket ? "read-result" : "queue-action", "failed", performance.now() - reportStarted);
    setServiceStatus(error.message, "error");
  } finally {
    if (requestResolved && (!ticket || finished)) {
      activeRequest = false;
      setActionsDisabled(false);
      profileSelect.disabled = false;
    }
  }
}

applyProfileButton.addEventListener("click", () => startAction("apply-profile", profileSelect.value));
applyGraphicsButton.addEventListener("click", () => startAction("apply-graphics", profileSelect.value));
playButton.addEventListener("click", () => startAction("play-exec", profileSelect.value));
doAllButton.addEventListener("click", () => startAction("do-all", profileSelect.value));
logFcButton.addEventListener("click", () => startAction("logfc", profileSelect.value));
readyRepeekButton.addEventListener("click", () => startAction("rdyrepeek"));
checkPcButton.addEventListener("click", () => startAction("detect-pc"));
document.querySelector("#clear-recent-button").addEventListener("click", () => {
  try { sessionStorage.removeItem(recentStorageKey); }
  catch { /* The visible history can still be cleared for this page. */ }
  renderRecentActions();
});
renderRecentActions();
window.setInterval(() => { updateLiveActionTimer(latestActionState); expireRunnerSetupEvidence(); }, 1000);
document.querySelector("#check-runner-connection").addEventListener("click", () => void checkRunnerConnection(true));
initialize();
