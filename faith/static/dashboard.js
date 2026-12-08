"use strict";

const $ = (id) => document.getElementById(id);
const state = {
  currentPath: "/SD/",
  mediaEntries: [],
  streaming: false,
  streamStarting: false,
  connected: false,
  mock: false,
  capabilities: {},
  storage: null,
  sdRecording: false,
  recordStartedAt: null,
  localRecording: null,
  localActionError: null,
  statusLoading: false,
  statusErrorSignature: null,
  mediaLoading: false,
  actionBusy: false,
  localActionBusy: false,
  telemetryLoading: false,
  activity: [],
};

const ICONS = {
  info: "i-info",
  success: "i-check",
  error: "i-alert",
  camera: "i-camera",
  video: "i-video",
  folder: "i-folder",
  file: "i-file",
  refresh: "i-refresh",
};

function icon(name, className = "icon") {
  return `<svg class="${className}" aria-hidden="true"><use href="#${name}"></use></svg>`;
}

function escHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function fmtKb(value) {
  if (value === null || value === undefined || !Number.isFinite(Number(value))) return "—";
  const kb = Number(value);
  if (kb >= 1024 * 1024) return `${(kb / (1024 * 1024)).toFixed(1)} GB`;
  if (kb >= 1024) return `${(kb / 1024).toFixed(1)} MB`;
  return `${Math.round(kb)} KB`;
}

function fmtBytes(value) {
  if (!Number.isFinite(Number(value))) return "0 B";
  const bytes = Number(value);
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(2)} GB`;
  if (bytes >= 1024 ** 2) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${bytes} B`;
}

function fmtDuration(seconds) {
  const elapsed = Math.max(0, Math.floor(Number(seconds) || 0));
  const hours = Math.floor(elapsed / 3600);
  const minutes = Math.floor((elapsed % 3600) / 60);
  const secs = elapsed % 60;
  return hours > 0
    ? `${String(hours).padStart(2, "0")}:${String(minutes).padStart(2, "0")}:${String(secs).padStart(2, "0")}`
    : `${String(minutes).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

function fmtAge(seconds) {
  if (seconds === null || seconds === undefined || !Number.isFinite(Number(seconds))) return "—";
  const age = Number(seconds);
  return age < 1 ? "just now" : `${age.toFixed(age < 10 ? 1 : 0)} s ago`;
}

function numberOrNull(value) {
  if (value === null || value === undefined || value === "" || typeof value === "boolean") return null;
  return Number.isFinite(Number(value)) ? Number(value) : null;
}

function clamp(value, min, max) {
  return Math.min(max, Math.max(min, value));
}

function basename(path) {
  const clean = String(path || "").replace(/\\/g, "/").replace(/\/+$/, "");
  return clean.split("/").pop() || clean;
}

function timeNow() {
  return new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

function makeApiError(data, fallback = "The app could not complete the request.", status = 0) {
  const payload = data && typeof data === "object" ? data : {};
  const error = new Error(payload.error || fallback);
  error.data = payload;
  error.code = payload.error_code || "app_request_failed";
  error.hint = payload.hint || null;
  error.status = status;
  return error;
}

async function fetchJson(url, options = {}) {
  let response;
  try {
    response = await fetch(url, options);
  } catch (cause) {
    throw makeApiError({
      ok: false,
      error: "The browser could not reach the Faith App server on this computer.",
      error_code: "app_server_unreachable",
      hint: "Check that faith_app.py is still running and that the phone/laptop is still on the same local network. This is not proof of a drone failure.",
      stage: "app_server",
    });
  }
  let data;
  try {
    data = await response.json();
  } catch (_) {
    throw makeApiError({
      ok: false,
      error: `The Faith App server returned an unreadable response (HTTP ${response.status}).`,
      error_code: "app_invalid_response",
      hint: "Reload the page. If this continues, check the terminal running faith_app.py for a server-side error before troubleshooting the drone.",
      stage: "app_server",
    }, "Invalid app server response", response.status);
  }
  if (!data || typeof data !== "object" || Array.isArray(data)) {
    throw makeApiError({
      ok: false,
      error: "The Faith App server returned JSON in an unexpected format.",
      error_code: "app_invalid_response",
      hint: "Check the app server logs before troubleshooting the drone.",
      stage: "app_server",
    }, "Invalid app server response", response.status);
  }
  if (!response.ok || data.ok === false) {
    throw makeApiError(data, `Request failed (HTTP ${response.status})`, response.status);
  }
  return data;
}

function errorText(error, fallback = "The action could not be completed.") {
  const data = error && error.data ? error.data : {};
  const message = data.error || (error && error.message) || fallback;
  const hint = data.hint || (error && error.hint);
  return hint && !message.includes(hint) ? `${message} ${hint}` : message;
}

function showError(error, fallback) {
  const text = errorText(error, fallback);
  showToast(text, "error");
  return text;
}

function cameraErrorTitle(code) {
  const titles = {
    camera_unreachable: "Camera bridge path unavailable",
    camera_control_refused: "Camera control connection refused",
    camera_disconnected: "Camera control disconnected",
    camera_response_timeout: "Camera accepted the connection but did not answer",
    camera_protocol_error: "Camera returned an unreadable response",
    camera_session_failed: "Camera session could not start",
    camera_command_rejected: "Camera rejected the command",
    app_server_unreachable: "Faith App server unavailable",
    app_invalid_response: "Faith App server response error",
  };
  return titles[code] || "Camera status unavailable";
}

function showAppError(title, message, hint = "", warning = false) {
  $("appErrorBanner").hidden = false;
  $("appErrorBanner").classList.toggle("warning", warning);
  $("appErrorTitle").textContent = title;
  $("appErrorText").textContent = message;
  $("appErrorHint").textContent = hint || "";
  $("appErrorHint").hidden = !hint;
}

function hideAppError() {
  $("appErrorBanner").hidden = true;
  $("appErrorText").textContent = "";
  $("appErrorHint").textContent = "";
}

function showToast(message, type = "info") {
  const toast = document.createElement("div");
  toast.className = `toast ${type}`;
  toast.setAttribute("role", type === "error" ? "alert" : "status");
  toast.innerHTML = `${icon(ICONS[type] || ICONS.info)}<p>${escHtml(message)}</p><button type="button" aria-label="Dismiss notification">${icon("i-x")}</button>`;
  const remove = () => toast.remove();
  toast.querySelector("button").addEventListener("click", remove);
  $("toastRegion").appendChild(toast);
  window.setTimeout(remove, type === "error" ? 6500 : 4200);
}

function renderActivity() {
  const list = $("activityList");
  if (!state.activity.length) {
    list.innerHTML = '<li class="activity-empty">No events in this session yet.</li>';
    return;
  }
  list.innerHTML = state.activity.map((item) => `
    <li class="activity-item">
      <span class="activity-symbol ${item.type}">${icon(ICONS[item.type] || ICONS.info)}</span>
      <p class="activity-message" title="${escHtml(item.message)}">${escHtml(item.message)}</p>
      <time class="activity-time">${escHtml(item.time)}</time>
    </li>
  `).join("");
}

function addActivity(message, type = "info") {
  state.activity.unshift({ message, type, time: timeNow() });
  state.activity = state.activity.slice(0, 12);
  $("actionLog").textContent = message;
  renderActivity();
}

function setConnectionUi(status, data = {}) {
  const badge = $("modeBadge");
  badge.className = `connection-badge ${status}`;
  $("headerStatusDot").className = `status-dot ${status === "demo" ? "online" : status}`;
  $("sideStatusDot").className = `status-dot ${status === "demo" ? "online" : status}`;

  if (status === "online") {
    $("modeBadgeText").textContent = "Camera connected";
    $("sideStatus").textContent = "Connected";
    $("sideMode").textContent = "LIVE";
    $("linkState").textContent = "Online";
    $("linkState").className = "metric-tag online";
    $("apiEndpointState").textContent = "Online";
    $("apiEndpointState").className = "endpoint-state online";
  } else if (status === "demo") {
    $("modeBadgeText").textContent = "Explicit demo mode";
    $("sideStatus").textContent = "Simulated camera only";
    $("sideMode").textContent = "DEMO";
    $("linkState").textContent = "Demo";
    $("linkState").className = "metric-tag online";
    $("apiEndpointState").textContent = "Demo";
    $("apiEndpointState").className = "endpoint-state online";
  } else if (status === "offline") {
    const appServerError = ["app_server_unreachable", "app_invalid_response"].includes(data.error_code);
    $("modeBadgeText").textContent = appServerError ? "Faith App server unavailable" : "Camera offline";
    $("sideStatus").textContent = appServerError ? "Local app server unavailable" : "Camera bridge path unavailable";
    $("sideMode").textContent = "OFF";
    $("linkState").textContent = appServerError ? "App offline" : "Offline";
    $("linkState").className = "metric-tag offline";
    $("apiEndpointState").textContent = appServerError ? "Unknown" : "Offline";
    $("apiEndpointState").className = "endpoint-state offline";
  } else {
    $("modeBadgeText").textContent = "Connecting to camera";
    $("sideStatus").textContent = "Checking connection";
    $("sideMode").textContent = "—";
  }

  if (data.drone_ip) {
    $("stHost").textContent = data.drone_ip;
    $("controlEndpoint").textContent = `${data.drone_ip}:7878`;
    $("videoEndpoint").textContent = `${data.drone_ip}:554`;
    $("mediaEndpoint").textContent = `${data.drone_ip}:80`;
  }
  if (data.rtsp_url) $("rtspUrl").textContent = data.rtsp_url;
}

function resetCameraUi() {
  $("stStorageFree").textContent = "—";
  $("stStorageTotal").textContent = "Storage data unavailable";
  $("storageStateTag").textContent = "NO LINK";
  $("storageStateTag").className = "metric-tag offline";
  $("storageBar").style.width = "0%";
  $("stCameraState").textContent = "Offline";
  $("cameraStateTag").textContent = "NO LINK";
  $("cameraStateTag").className = "metric-tag offline";
  $("stModel").textContent = "Connect to the aircraft to read camera state";
  $("stToken").textContent = "—";
  $("stResolution").textContent = "—";
  $("lastUpdated").textContent = "Last camera update failed";
}

function updateRecordTimer() {
  $("recordTimer").textContent = state.recordStartedAt
    ? fmtDuration((Date.now() - state.recordStartedAt) / 1000)
    : "--:--";
  if (state.sdRecording) {
    $("recordTimerOverlay").textContent = state.recordStartedAt
      ? fmtDuration((Date.now() - state.recordStartedAt) / 1000)
      : "--:--";
  } else if (state.localRecording && state.localRecording.active) {
    $("recordTimerOverlay").textContent = fmtDuration(state.localRecording.elapsed_seconds);
  }
}

function updateRecordingOverlay() {
  const sdActive = state.sdRecording;
  const localActive = Boolean(state.localRecording && state.localRecording.active);
  $("recordingOverlay").hidden = !(sdActive || localActive);
  $("recordingKind").textContent = sdActive ? "MICROSD REC" : "HOST REC";
  updateRecordTimer();
}

function setSdRecording(recording) {
  if (recording && !state.sdRecording) state.recordStartedAt = Date.now();
  if (!recording) state.recordStartedAt = null;
  state.sdRecording = recording;
  $("recordingStatus").hidden = !recording;
  $("recordingMiniStatus").textContent = recording ? "Recording" : "Ready";
  $("recordingMiniStatus").style.color = recording ? "var(--danger)" : "";
  updateRecordingOverlay();
  updateCaptureState();
}

function updateCaptureState() {
  const captureVerified = Boolean(state.capabilities.sd_photo || state.capabilities.sd_recording);
  const cardPresent = Boolean(state.storage && state.storage.present);
  const showControls = state.connected && captureVerified && cardPresent;
  $("sdCaptureControls").hidden = !showControls;
  $("sdNotice").hidden = showControls;
  if (!showControls) {
    let message = "Connect to the camera to check microSD storage.";
    if (state.connected && !cardPresent) message = "No microSD card detected in the drone.";
    else if (state.connected && !captureVerified) message = "microSD detected. Capture controls stay hidden until verified on this drone.";
    $("sdNotice").querySelector("p").textContent = message;
  }
  const canControl = showControls && !state.actionBusy;
  $("photoBtn").disabled = !canControl || !state.capabilities.sd_photo;
  $("recordStartBtn").disabled = !canControl || !state.capabilities.sd_recording || state.sdRecording;
  $("recordStopBtn").disabled = !canControl || !state.capabilities.sd_recording || !state.sdRecording;
  $("stCameraState").textContent = state.connected ? (state.sdRecording ? "Recording" : "Connected") : "Offline";
  $("cameraStateTag").textContent = state.connected ? (state.sdRecording ? "REC" : "ONLINE") : "NO LINK";
  $("cameraStateTag").className = `metric-tag ${state.sdRecording ? "offline" : state.connected ? "online" : "offline"}`;
  updateRecordingOverlay();
}

async function refreshStatus({ silent = false } = {}) {
  if (state.statusLoading) return;
  const wasConnected = state.connected;
  state.statusLoading = true;
  $("refreshBtn").disabled = true;
  $("refreshBtn").querySelector("svg").classList.add("is-spinning");
  if (!silent) addActivity("Refreshing real camera and storage state…", "refresh");

  try {
    const data = await fetchJson("/api/status", { cache: "no-store" });
    state.capabilities = data.capabilities || state.capabilities;
    setConnectionUi(data.mock ? "demo" : "online", data);

    state.connected = true;
    state.statusErrorSignature = null;
    state.mock = Boolean(data.mock);
    state.storage = data.storage || null;
    const storage = state.storage || {};
    const free = numberOrNull(storage.free_kb);
    const total = numberOrNull(storage.total_kb);
    if (storage.present) {
      $("stStorageFree").textContent = fmtKb(free);
      $("stStorageTotal").textContent = `${fmtKb(free)} free of ${fmtKb(total)}`;
      $("storageStateTag").textContent = "DETECTED";
      $("storageStateTag").className = "metric-tag online";
      const usedPercent = free !== null && total > 0 ? clamp(((total - free) / total) * 100, 0, 100) : 0;
      $("storageBar").style.width = `${usedPercent}%`;
    } else {
      $("stStorageFree").textContent = total === 0 ? "No card" : "—";
      $("stStorageTotal").textContent = total === 0 ? "No microSD card detected" : "Storage capacity unavailable";
      $("storageStateTag").textContent = total === 0 ? "NO CARD" : "NO DATA";
      $("storageStateTag").className = "metric-tag offline";
      $("storageBar").style.width = "0%";
    }

    const resolution = data.camera && data.camera.video_resolution;
    $("stModel").textContent = resolution ? `Faith Mini · ${resolution}` : "Faith Mini camera";
    $("stModel").title = $("stModel").textContent;
    $("stModelSide").textContent = "Faith Mini";
    $("stToken").textContent = data.token ?? "—";
    $("stResolution").textContent = resolution || "Unavailable";
    $("lastUpdated").textContent = `Camera updated ${timeNow()}`;
    $("localRecorder").hidden = !state.capabilities.local_recording;
    updateCaptureState();
    renderLocalRecorder();

    const warnings = Array.isArray(data.warnings) ? data.warnings : [];
    if (warnings.length) {
      const first = warnings[0];
      $("modeBadgeText").textContent = data.mock ? "Demo connected · data warning" : "Camera connected · data warning";
      $("lastUpdated").textContent = `${warnings.length} camera data warning${warnings.length === 1 ? "" : "s"}`;
      showAppError(
        "Camera connected, but some data is unavailable",
        first.error || "One or more camera values could not be read.",
        first.hint || "Values that could not be read are marked unavailable; the rest of the app remains usable.",
        true,
      );
    } else {
      hideAppError();
    }

    if (!wasConnected) {
      addActivity(data.mock ? "Explicit camera demo started; no telemetry is simulated." : `Connected to the real camera at ${data.drone_ip}.`, "success");
    } else if (!silent) {
      addActivity("Camera and storage state updated.", "success");
    }
    if (!silent) {
      showToast(
        warnings.length ? "Camera connected, but some values could not be refreshed." : "Real camera status is up to date.",
        warnings.length ? "info" : "success",
      );
    }
  } catch (error) {
    state.connected = false;
    state.storage = null;
    const data = error.data || {};
    state.capabilities = data.capabilities || state.capabilities;
    const code = error.code || data.error_code || "camera_error";
    const title = cameraErrorTitle(code);
    setConnectionUi("offline", data);
    resetCameraUi();
    $("lastUpdated").textContent = title;
    setSdRecording(false);
    updateCaptureState();
    showAppError(title, data.error || error.message, data.hint || error.hint || "");
    const signature = `${code}:${data.error || error.message}`;
    if (!silent || state.statusErrorSignature !== signature) {
      addActivity(`${title}: ${errorText(error)}`, "error");
    }
    state.statusErrorSignature = signature;
    if (!silent) showError(error, title);
  } finally {
    state.statusLoading = false;
    $("refreshBtn").disabled = false;
    $("refreshBtn").querySelector("svg").classList.remove("is-spinning");
  }
}

function renderTelemetry(data) {
  const flight = data.flight || {};
  const remote = data.remote || {};
  const messages = Array.isArray(data.messages) ? data.messages : [];
  const errors = Array.isArray(data.errors) ? data.errors : [];
  const flightEvidence = flight.age_seconds !== null && flight.age_seconds !== undefined;
  const remoteEvidence = remote.age_seconds !== null && remote.age_seconds !== undefined;
  $("flight").hidden = data.enabled === false;

  const badgeLabels = {
    live: "Live data",
    partial: "Partial data",
    stale: "Stale data",
    listener_error: "Listener error",
    waiting: "Listening",
    demo: "Demo · no telemetry",
    disabled: "Disabled",
  };
  $("telemetryBadge").textContent = badgeLabels[data.telemetry_status] || "Telemetry status";
  $("telemetryBadge").classList.toggle("live", data.telemetry_status === "live");

  if (flight.connected || flightEvidence) {
    const live = Boolean(flight.connected);
    const autopilot = flight.autopilot_label || flight.autopilot_name || (flight.autopilot === 3 ? "ArduPilot" : "Flight controller");
    const vehicle = flight.vehicle_label || flight.vehicle_type_name || (flight.type === 2 ? "Quadrotor" : "");
    const identity = `${autopilot}${vehicle ? ` · ${vehicle}` : ""}`;
    $("stFlight").textContent = live ? "Online" : "Stale";
    $("stFlightCaption").textContent = live ? identity : `Last heartbeat ${fmtAge(flight.age_seconds)}`;
    $("flightStateTag").textContent = live ? "HEARTBEAT" : "STALE";
    $("flightStateTag").className = `metric-tag ${live ? "online" : "offline"}`;
    $("flightControllerIdentity").textContent = live ? identity : `${identity} · last known`;
    const sysid = flight.system_id ?? flight.sysid;
    const compid = flight.component_id ?? flight.compid;
    $("fcSystem").textContent = sysid === undefined ? "—" : `System ${sysid}${compid === undefined ? "" : ` · component ${compid}`}`;
    const isKnownCopter = flight.autopilot === 3 && flight.type === 2;
    const mode = isKnownCopter && flight.custom_mode === 0 ? "STABILIZE (0)" : `Custom mode ${flight.custom_mode ?? "—"}`;
    $("fcMode").textContent = live ? mode : `Last: ${mode}`;
    const armState = flight.armed === true ? "ARMED" : flight.armed === false ? "DISARMED" : "—";
    $("fcArmed").textContent = live ? armState : `Last: ${armState}`;
    $("fcArmed").className = live && flight.armed === true ? "danger-text" : "";
    $("fcHeartbeatAge").textContent = fmtAge(flight.age_seconds);
  } else {
    $("stFlight").textContent = "No data";
    $("stFlightCaption").textContent = data.message || "No heartbeat packets received yet";
    $("flightStateTag").textContent = data.telemetry_status === "listener_error" ? "LISTENER" : "WAITING";
    $("flightStateTag").className = "metric-tag";
    $("flightControllerIdentity").textContent = "Waiting for first heartbeat";
    $("fcSystem").textContent = "—";
    $("fcMode").textContent = "—";
    $("fcArmed").textContent = "—";
    $("fcArmed").className = "";
    $("fcHeartbeatAge").textContent = "—";
  }

  const channels = remote.channels || {};
  for (const channel of ["ch1", "ch2", "ch9"]) {
    const raw = channels[channel];
    const valid = (remote.connected || remoteEvidence) && raw !== null && raw !== undefined && Number.isFinite(Number(raw));
    $(`${channel}Value`).textContent = valid ? String(raw) : "—";
    const percent = valid ? clamp(((Number(raw) - 1000) / 1000) * 100, 0, 100) : 0;
    $(`${channel}Bar`).style.width = `${percent}%`;
  }
  $("remoteState").textContent = remote.connected
    ? `Receiving physical remote frames · ${Object.keys(channels).length} channels`
    : remoteEvidence ? "Physical remote channels are stale · last known values" : "Waiting for first remote frames";
  $("remoteAge").textContent = remote.connected
    ? `Last frame ${fmtAge(remote.age_seconds)}. Raw channel values; no commands are sent.`
    : remoteEvidence
      ? `Last frame ${fmtAge(remote.age_seconds)}. Values are not live; no replacement data is generated.`
      : "The app never sends stick or arming commands.";

  if (messages.length) {
    $("flightMessages").innerHTML = messages.map((message) => {
      const severity = Number(message.severity);
      const level = severity <= 3 ? "critical" : severity === 4 ? "warning" : "info";
      const count = Number(message.count) > 1 ? ` ×${Number(message.count)}` : "";
      return `<li class="flight-message ${level}"><span class="message-severity">${escHtml(message.severity_name || `SEVERITY ${severity}`)}</span><p>${escHtml(message.text)}${escHtml(count)}</p><time>${escHtml(fmtAge(message.age_seconds))}</time></li>`;
    }).join("");
  } else {
    $("flightMessages").innerHTML = '<li class="flight-message-empty">No controller messages received in this app session.</li>';
  }

  const footer = [];
  if (data.message) footer.push(data.message);
  else footer.push("Telemetry status is unavailable.");
  if (data.hint) footer.push(data.hint);
  if (errors.length) footer.push(`Listener detail: ${errors.join(" · ")}`);
  $("telemetryFooter").textContent = footer.join(" ");
}

async function refreshTelemetry() {
  if (state.telemetryLoading) return;
  state.telemetryLoading = true;
  try {
    const data = await fetchJson("/api/telemetry", { cache: "no-store" });
    renderTelemetry(data);
  } catch (error) {
    $("telemetryBadge").textContent = "Status unavailable";
    $("telemetryBadge").classList.remove("live");
    $("stFlight").textContent = "Unknown";
    $("stFlightCaption").textContent = "Could not read telemetry from the app server";
    $("flightStateTag").textContent = "APP ERROR";
    $("flightStateTag").className = "metric-tag offline";
    $("telemetryFooter").textContent = errorText(error, "Telemetry status could not be read from the app server.");
  } finally {
    state.telemetryLoading = false;
  }
}

async function doCameraAction(action) {
  if (state.actionBusy || !state.connected) return;
  const actions = {
    photo: { url: "/api/photo", pending: "Capturing photo to microSD…" },
    start: { url: "/api/record/start", pending: "Starting microSD recording…" },
    stop: { url: "/api/record/stop", pending: "Stopping microSD recording…" },
  };
  const config = actions[action];
  if (!config) return;

  state.actionBusy = true;
  updateCaptureState();
  addActivity(config.pending, action === "photo" ? "camera" : "video");
  try {
    const data = await fetchJson(config.url, { method: "POST" });
    const savedPath = data.result && typeof data.result.param === "string" ? data.result.param : "";
    if (action === "photo") {
      addActivity(savedPath ? `Photo saved: ${basename(savedPath)}` : "Drone acknowledged the photo command.", "success");
      showToast(savedPath ? `Photo saved as ${basename(savedPath)}` : "Photo command acknowledged by the drone.", "success");
      loadMedia(state.currentPath, { silent: true });
    } else if (action === "start") {
      setSdRecording(true);
      addActivity("Drone acknowledged microSD recording start.", "success");
      showToast("MicroSD recording started.", "success");
    } else {
      setSdRecording(false);
      addActivity(savedPath ? `Recording saved: ${basename(savedPath)}` : "Drone acknowledged recording stop.", "success");
      showToast(savedPath ? `Video saved as ${basename(savedPath)}` : "MicroSD recording stopped.", "success");
      loadMedia(state.currentPath, { silent: true });
    }
  } catch (error) {
    const text = showError(error, "The camera action failed before the drone confirmed success.");
    addActivity(`${config.pending.replace("…", "")} failed: ${text}`, "error");
  } finally {
    state.actionBusy = false;
    updateCaptureState();
  }
}

function updateStreamUi() {
  const button = $("streamBtn");
  button.disabled = state.streamStarting;
  button.querySelector("span").textContent = state.streamStarting
    ? "Checking video route…"
    : state.streaming ? "Stop live preview" : "Start live preview";
  button.querySelector("use").setAttribute("href", state.streaming ? "#i-stop" : "#i-play");
  $("videoStream").hidden = !state.streaming;
  $("videoPlaceholder").hidden = state.streaming;
  $("streamState").textContent = state.streaming ? "Relay active" : "Idle";
  $("streamState").classList.toggle("live", state.streaming);
  $("streamOverlayState").textContent = state.streaming ? "MJPEG RELAY ACTIVE" : "PREVIEW OFFLINE";
}

function stopStream({ silent = false } = {}) {
  if (!state.streaming && !state.streamStarting) return;
  state.streaming = false;
  state.streamStarting = false;
  $("videoStream").removeAttribute("src");
  $("videoPlaceholderTitle").textContent = "Live feed standing by";
  $("videoPlaceholderText").textContent = "Start the local preview when you’re ready.";
  updateStreamUi();
  if (!silent) addActivity("Local video preview stopped.", "info");
}

async function toggleStream() {
  if (state.streaming || state.streamStarting) {
    stopStream();
    return;
  }
  if (state.localRecording && state.localRecording.active) {
    showToast("Stop the host recording before starting preview on the current single-stream bridge.", "error");
    return;
  }
  state.streamStarting = true;
  updateStreamUi();
  try {
    const health = await fetchJson("/api/stream/health", { cache: "no-store" });
    if (!health.available) throw makeApiError(health, "The RTSP video route is unavailable.");
    if (!state.streamStarting) return;
    state.streaming = true;
    $("videoStream").src = `/stream.mjpeg?t=${Date.now()}`;
    addActivity("Real local MJPEG preview started.", "video");
  } catch (error) {
    const text = errorText(error, "The video route could not be opened.");
    $("videoPlaceholderTitle").textContent = (error.data || {}).error_code === "ffmpeg_missing"
      ? "ffmpeg is required on this host"
      : "Drone video route unavailable";
    $("videoPlaceholderText").textContent = text;
    addActivity(`Video preview failed: ${text}`, "error");
    showToast(text, "error");
  } finally {
    state.streamStarting = false;
    updateStreamUi();
  }
}

function handleStreamError() {
  if (!state.streaming) return;
  stopStream({ silent: true });
  $("videoPlaceholderTitle").textContent = "Video relay unavailable";
  $("videoPlaceholderText").textContent = "The browser preview ended without a usable image. Check the drone video service and UDP 50000 relay, and make sure host recording or another preview is not competing for the current video route.";
  addActivity("Video preview failed to load frames.", "error");
  showToast("The video preview could not be started.", "error");
}

function renderLocalRecorder() {
  const recording = state.localRecording;
  $("localRecorder").hidden = !state.capabilities.local_recording;
  if (!recording || !state.capabilities.local_recording) return;
  const active = Boolean(recording.active);
  $("localRecordState").textContent = recording.statusError
    ? "Status unavailable"
    : recording.state === "recording"
      ? `Recording · ${fmtDuration(recording.elapsed_seconds)}`
      : recording.state.charAt(0).toUpperCase() + recording.state.slice(1);
  $("localRecordState").className = active ? "danger-text" : "";
  $("localRecordStartBtn").hidden = active;
  $("localRecordStartBtn").disabled = state.localActionBusy;
  $("localRecordStopBtn").hidden = !active;
  $("localRecordStopBtn").disabled = state.localActionBusy || recording.state === "stopping";
  $("localRecordDownload").hidden = recording.state !== "ready";
  const processError = recording.error
    ? `${recording.error}${recording.hint ? ` ${recording.hint}` : ""}`
    : "";
  const visibleError = recording.statusError || state.localActionError || processError;
  const hasMeta = Boolean(recording.filename || visibleError);
  $("localRecordMeta").hidden = !hasMeta;
  $("localRecordMeta").classList.toggle("error-text", Boolean(visibleError));
  $("localRecordMeta").title = recording.detail || "";
  $("localRecordMeta").textContent = visibleError
    || `${recording.filename || "Recording"} · ${fmtBytes(recording.size_bytes)} · ${fmtDuration(recording.elapsed_seconds)}`;
  updateRecordingOverlay();
}

async function refreshLocalRecording() {
  if (!state.capabilities.local_recording) return;
  try {
    const data = await fetchJson("/api/local-record/status", { cache: "no-store" });
    state.localRecording = data.recording;
    renderLocalRecorder();
  } catch (error) {
    const previous = state.localRecording || {
      state: "unknown",
      active: false,
      elapsed_seconds: 0,
      size_bytes: 0,
      filename: null,
    };
    state.localRecording = {
      ...previous,
      statusError: errorText(error, "The app server could not report host recording status."),
    };
    renderLocalRecorder();
  }
}

async function startLocalRecording() {
  if (state.localActionBusy) return;
  state.localActionBusy = true;
  state.localActionError = null;
  if (state.streaming || state.streamStarting) {
    stopStream({ silent: true });
    addActivity("Preview stopped before host recording to avoid competing for the current UDP relay.", "info");
    await new Promise((resolve) => window.setTimeout(resolve, 500));
  }
  renderLocalRecorder();
  try {
    const data = await fetchJson("/api/local-record/start", { method: "POST" });
    state.localRecording = data.recording;
    addActivity(`Host recording started: ${data.recording.filename}`, "video");
    showToast("Real host recording started.", "success");
  } catch (error) {
    state.localActionError = errorText(error, "The host recording could not be started.");
    addActivity(`Host recording failed: ${state.localActionError}`, "error");
    showToast(state.localActionError, "error");
  } finally {
    state.localActionBusy = false;
    await refreshLocalRecording();
    renderLocalRecorder();
  }
}

async function stopLocalRecording() {
  if (state.localActionBusy) return;
  state.localActionBusy = true;
  state.localActionError = null;
  renderLocalRecorder();
  try {
    const data = await fetchJson("/api/local-record/stop", { method: "POST" });
    state.localRecording = data.recording;
    if (data.recording.state === "ready") {
      addActivity(`Host recording saved: ${data.recording.filename} (${fmtBytes(data.recording.size_bytes)}).`, "success");
      showToast("Recording finalized and ready to download.", "success");
    } else {
      state.localActionError = `${data.recording.error || "Recording did not finalize cleanly."}${data.recording.hint ? ` ${data.recording.hint}` : ""}`;
      addActivity(`Host recording stopped with an error: ${state.localActionError}`, "error");
      showToast(state.localActionError, "error");
    }
  } catch (error) {
    state.localActionError = errorText(error, "The host recording stop request failed.");
    addActivity(`Could not stop host recording: ${state.localActionError}`, "error");
    showToast(state.localActionError, "error");
  } finally {
    state.localActionBusy = false;
    await refreshLocalRecording();
    renderLocalRecorder();
  }
}

async function copyRtsp() {
  const text = $("rtspUrl").textContent;
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
    } else {
      const field = document.createElement("textarea");
      field.value = text;
      field.style.position = "fixed";
      field.style.opacity = "0";
      document.body.appendChild(field);
      field.select();
      const copied = document.execCommand("copy");
      field.remove();
      if (!copied) throw new Error("Copy unavailable");
    }
    showToast("RTSP address copied to clipboard.", "success");
    addActivity("RTSP address copied.", "success");
  } catch (_) {
    showToast(`Copy unavailable. RTSP address: ${text}`, "error");
  }
}

async function toggleFullscreen() {
  try {
    if (document.fullscreenElement) await document.exitFullscreen();
    else if ($("videoShell").requestFullscreen) await $("videoShell").requestFullscreen();
    else showToast("Fullscreen is not supported by this browser.", "error");
  } catch (_) {
    showToast("Fullscreen could not be opened.", "error");
  }
}

function fileMetadata(entry) {
  if (entry.is_dir) return { type: "Folder", icon: "i-folder", className: "folder", preview: false };
  const extension = entry.name.split(".").pop().toLowerCase();
  if (["jpg", "jpeg", "png", "dng"].includes(extension)) return { type: `${extension.toUpperCase()} image`, icon: "i-library", className: "image", preview: extension !== "dng" };
  if (["mp4", "mov", "mkv", "avi"].includes(extension)) return { type: `${extension.toUpperCase()} video`, icon: "i-video", className: "video", preview: true };
  return { type: extension ? `${extension.toUpperCase()} file` : "File", icon: "i-file", className: "", preview: false };
}

function renderMediaRows() {
  const filter = $("mediaSearch").value.trim().toLowerCase();
  const entries = state.mediaEntries.filter((entry) => entry.name.toLowerCase().includes(filter));
  const tbody = $("mediaRows");
  if (!entries.length) {
    const message = state.mediaEntries.length ? "No files match this filter." : "This folder is empty.";
    tbody.innerHTML = `<tr><td colspan="4"><div class="table-message">${icon("i-search")}${message}</div></td></tr>`;
  } else {
    tbody.innerHTML = entries.map((entry) => {
      const meta = fileMetadata(entry);
      const encodedPath = encodeURIComponent(entry.path);
      let actions;
      if (entry.is_dir) {
        actions = `<button class="table-action" type="button" data-open-path="${escHtml(entry.path)}">${icon("i-folder")}Open</button>`;
      } else {
        const preview = meta.preview
          ? `<button class="table-action" type="button" data-preview-path="${escHtml(entry.path)}">${icon("i-play")}Preview</button>`
          : "";
        actions = `<div class="media-actions">${preview}<a class="table-action" href="/api/media/download?path=${encodedPath}" download>${icon("i-download")}Download</a></div>`;
      }
      return `<tr>
        <td><div class="file-name"><span class="file-icon ${meta.className}">${icon(meta.icon)}</span><span class="file-name-text" title="${escHtml(entry.path)}">${escHtml(entry.name)}</span></div></td>
        <td class="file-type">${escHtml(meta.type)}</td>
        <td class="file-size">${entry.is_dir ? "—" : escHtml(entry.size)}</td>
        <td>${actions}</td>
      </tr>`;
    }).join("");
  }
  const total = state.mediaEntries.length;
  $("mediaSummary").textContent = filter ? `${entries.length} of ${total} items shown` : `${total} item${total === 1 ? "" : "s"} in ${state.currentPath}`;
  $("mediaCountBadge").textContent = `${total} item${total === 1 ? "" : "s"}`;
  $("navMediaCount").hidden = total === 0;
  $("navMediaCount").textContent = total > 99 ? "99+" : String(total);
}

async function loadMedia(path, { silent = false } = {}) {
  if (state.mediaLoading) return;
  state.mediaLoading = true;
  state.currentPath = path || "/";
  $("curPath").textContent = state.currentPath;
  $("curPath").title = state.currentPath;
  $("mediaRows").innerHTML = `<tr><td colspan="4"><div class="table-message"><span class="spinner"></span>Loading ${escHtml(state.currentPath)}…</div></td></tr>`;
  $("mediaReloadBtn").disabled = true;
  $("mediaReloadBtn").querySelector("svg").classList.add("is-spinning");
  try {
    const data = await fetchJson(`/api/media?path=${encodeURIComponent(state.currentPath)}`, { cache: "no-store" });
    state.currentPath = data.path || state.currentPath;
    state.mediaEntries = Array.isArray(data.entries) ? data.entries : [];
    $("curPath").textContent = state.currentPath;
    $("mediaSearch").value = "";
    renderMediaRows();
    if (!silent) addActivity(`Loaded ${state.mediaEntries.length} real items from ${state.currentPath}.`, "folder");
  } catch (error) {
    state.mediaEntries = [];
    const text = errorText(error, "The drone media folder could not be loaded.");
    $("mediaRows").innerHTML = `<tr><td colspan="4"><div class="table-message media-error-message">${icon("i-alert")}<span><strong>Media unavailable</strong><br>${escHtml(text)}</span></div></td></tr>`;
    $("mediaSummary").textContent = (error.data || {}).error_code === "media_not_found"
      ? "File or folder not found on the drone"
      : "Media path or server unavailable";
    $("mediaCountBadge").textContent = "Unavailable";
    $("navMediaCount").hidden = true;
    if (!silent) {
      addActivity(`Media request failed: ${text}`, "error");
      showToast(text, "error");
    }
  } finally {
    state.mediaLoading = false;
    $("mediaReloadBtn").disabled = false;
    $("mediaReloadBtn").querySelector("svg").classList.remove("is-spinning");
  }
}

function openMediaPreview(path) {
  const entry = state.mediaEntries.find((item) => item.path === path && !item.is_dir);
  if (!entry) return;
  const meta = fileMetadata(entry);
  if (!meta.preview) return;
  const contentUrl = `/api/media/content?path=${encodeURIComponent(entry.path)}`;
  const extension = entry.name.split(".").pop().toLowerCase();
  $("mediaPreviewTitle").textContent = entry.name;
  $("mediaPreviewPath").textContent = entry.path;
  $("mediaPreviewDownload").href = `/api/media/download?path=${encodeURIComponent(entry.path)}`;
  $("mediaPreviewBody").innerHTML = '<div class="settings-loading"><span class="spinner"></span><p>Loading real media from the drone…</p></div>';
  $("mediaDialog").showModal();

  if (["jpg", "jpeg", "png"].includes(extension)) {
    const image = document.createElement("img");
    image.className = "media-preview-image";
    image.alt = entry.name;
    image.addEventListener("load", () => {
      $("mediaPreviewBody").replaceChildren(image);
    }, { once: true });
    image.addEventListener("error", () => {
      $("mediaPreviewBody").innerHTML = `<div class="settings-error">${icon("i-alert")}<p>The drone did not provide a readable image. Reload the folder or try Download. If the file disappeared, check the media bridge and microSD card.</p></div>`;
    }, { once: true });
    image.src = contentUrl;
  } else {
    const video = document.createElement("video");
    video.className = "media-preview-video";
    video.controls = true;
    video.playsInline = true;
    video.preload = "metadata";
    video.addEventListener("loadedmetadata", () => {
      $("mediaPreviewBody").replaceChildren(video);
    }, { once: true });
    video.addEventListener("error", () => {
      $("mediaPreviewBody").innerHTML = `<div class="settings-error">${icon("i-alert")}<p>Video preview failed. The browser may not support this codec/container, or the media transfer may have been interrupted. Download the original and try VLC or ffplay.</p></div>`;
    }, { once: true });
    video.src = contentUrl;
  }
}

function closeMediaPreview() {
  const video = $("mediaPreviewBody").querySelector("video");
  if (video) {
    video.pause();
    video.removeAttribute("src");
    video.load();
  }
  $("mediaPreviewBody").replaceChildren();
}

function goParent() {
  const trimmed = state.currentPath.replace(/\/+$/, "");
  if (!trimmed) {
    loadMedia("/");
    return;
  }
  const index = trimmed.lastIndexOf("/");
  loadMedia(index <= 0 ? "/" : trimmed.slice(0, index + 1));
}

function toggleTheme() {
  const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = next;
  $("themeBtn").setAttribute("aria-label", `Switch to ${next === "dark" ? "light" : "dark"} theme`);
  document.querySelector('meta[name="theme-color"]').setAttribute("content", next === "dark" ? "#171717" : "#fafafa");
  try { localStorage.setItem("faith-theme", next); } catch (_) {}
}

function closeMobileNav() {
  document.body.classList.remove("sidebar-open");
  $("menuBtn").setAttribute("aria-expanded", "false");
}

function bindEvents() {
  $("refreshBtn").addEventListener("click", () => refreshStatus());
  $("themeBtn").addEventListener("click", toggleTheme);
  $("photoBtn").addEventListener("click", () => doCameraAction("photo"));
  $("recordStartBtn").addEventListener("click", () => doCameraAction("start"));
  $("recordStopBtn").addEventListener("click", () => doCameraAction("stop"));
  $("streamBtn").addEventListener("click", toggleStream);
  $("videoStream").addEventListener("error", handleStreamError);
  $("fullscreenBtn").addEventListener("click", toggleFullscreen);
  $("localRecordStartBtn").addEventListener("click", startLocalRecording);
  $("localRecordStopBtn").addEventListener("click", stopLocalRecording);
  $("copyRtspBtn").addEventListener("click", copyRtsp);
  $("copyRtspSideBtn").addEventListener("click", copyRtsp);
  $("mediaReloadBtn").addEventListener("click", () => loadMedia(state.currentPath));
  $("parentBtn").addEventListener("click", goParent);
  $("mediaSearch").addEventListener("input", renderMediaRows);
  $("mediaRows").addEventListener("click", (event) => {
    const openButton = event.target.closest("[data-open-path]");
    const previewButton = event.target.closest("[data-preview-path]");
    if (openButton) loadMedia(openButton.dataset.openPath);
    if (previewButton) openMediaPreview(previewButton.dataset.previewPath);
  });
  document.querySelectorAll("[data-media-path]").forEach((button) => {
    button.addEventListener("click", () => loadMedia(button.dataset.mediaPath));
  });
  $("closeMediaBtn").addEventListener("click", () => $("mediaDialog").close());
  $("doneMediaBtn").addEventListener("click", () => $("mediaDialog").close());
  $("mediaDialog").addEventListener("close", closeMediaPreview);
  $("clearActivityBtn").addEventListener("click", () => {
    state.activity = [];
    renderActivity();
  });
  $("menuBtn").addEventListener("click", () => {
    const open = document.body.classList.toggle("sidebar-open");
    $("menuBtn").setAttribute("aria-expanded", String(open));
  });
  $("sidebarScrim").addEventListener("click", closeMobileNav);
  document.querySelectorAll("[data-nav-item]").forEach((item) => {
    item.addEventListener("click", () => {
      document.querySelectorAll("[data-nav-item]").forEach((nav) => nav.classList.remove("active"));
      item.classList.add("active");
      closeMobileNav();
    });
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") closeMobileNav();
  });
}

function init() {
  bindEvents();
  renderActivity();
  updateCaptureState();
  updateStreamUi();
  const theme = document.documentElement.dataset.theme;
  $("themeBtn").setAttribute("aria-label", `Switch to ${theme === "dark" ? "light" : "dark"} theme`);
  addActivity("Faith App initialized with real hardware state.", "info");
  refreshStatus({ silent: true }).finally(refreshLocalRecording);
  refreshTelemetry();
  loadMedia("/SD/", { silent: true });
  window.setInterval(refreshTelemetry, 1000);
  window.setInterval(refreshLocalRecording, 2000);
  window.setInterval(() => {
    if (!document.hidden) refreshStatus({ silent: true });
  }, 15000);
  window.setInterval(updateRecordTimer, 1000);
}

init();
