const passwordInput = document.querySelector("#password");
const message = document.querySelector("#message");
let selectedDeviceId = null;
let deviceItems = [];
let lightItems = [];
let currentState = null;
let isBusy = false;
let authenticated = false;
let readOnly = false;
let stateUnavailable = false;

const labels = {
  cool: "Frio",
  heat: "Quente",
  dry: "Desumidificar",
  fan: "Ventilar",
  auto: "Automático",
  high: "Alta",
  medium: "Média",
  low: "Baixa",
  turbo: "Turbo",
  mute: "Silenciosa",
  windFree: "WindFree",
  aIComfort: "Conforto com IA",
  mediumLow: "Média-baixa",
  mediumHigh: "Média-alta",
  off: "Desativada",
  fixed: "Fixa",
  vertical: "Vertical",
  horizontal: "Horizontal",
  all: "Todas as direções",
  swing: "Oscilação",
};
const featureLabels = {
  sleep: "Sono",
  eco: "Econômico",
  ionizer: "Ionizador",
  mildew: "Antimofo",
  self_clean: "Autolimpeza",
  vertical_swing: "Oscilação vertical",
  horizontal_swing: "Oscilação horizontal",
  auxiliary_heat: "Aquecimento auxiliar",
  child_lock: "Trava infantil",
  comfortable_wind: "Vento confortável",
};
const translatedErrors = {
  "invalid password": "Senha incorreta.",
  "too many login attempts; try later": "Muitas tentativas. Aguarde 15 minutos.",
  "family login is not configured": "O login familiar ainda não foi configurado.",
  "invalid API token": "Sua sessão expirou. Entre novamente.",
  "timer not found": "Timer não encontrado.",
  "timer is no longer active": "Este timer não está mais ativo.",
  "server is in read-only mode": "O painel está em modo somente leitura.",
};

function busy(value) {
  isBusy = value;
  updateControls();
}

function updateControls() {
  document.querySelectorAll("button").forEach((button) => {
    button.disabled = isBusy || button.dataset.available === "false"
      || ((readOnly || stateUnavailable) && button.matches(".command, .mode-button, .feature-button, #display-toggle, #apply, #temp-up, #temp-down, #create-timer"));
  });
  document.querySelectorAll("#target-input, #heating-input, #fan-input, #oscillation-input").forEach((input) => {
    input.disabled = isBusy || readOnly || stateUnavailable;
  });
}

function show(text, error = false) {
  message.textContent = translatedErrors[text] || text;
  message.style.color = error ? "#ff93a2" : "#f8cf7a";
}

function setConnected(value) {
  document.querySelector("#connection-dot").classList.toggle("online", value);
  document.querySelector("#connection-text").textContent = value ? "Conectado" : "Desconectado";
}

function setAuthenticated(value) {
  authenticated = value;
  document.querySelector("#login-card").hidden = value;
  document.querySelector("#control-card").hidden = !value;
  document.querySelector("#header-refresh").hidden = !value;
  if (!value) setConnected(false);
}

let smartThingsPlanError = "";

async function request(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
  });
  const body = await response.json().catch(() => ({}));
  if (path === "/api/cloud/state") {
    document.querySelector("#reconnect").hidden = !response.headers.has("X-SmartThings-Reconnect");
    smartThingsPlanError = response.headers.has("X-SmartThings-Plan")
      ? body.provider_errors?.smartthings || body.detail : "";
  }
  if (!response.ok) {
    if (response.status === 401) setAuthenticated(false);
    throw new Error(Array.isArray(body.detail) ? body.detail[0]?.msg : body.detail || `Erro HTTP ${response.status}`);
  }
  return body;
}

function selectMode(mode) {
  document.querySelector("#mode-input").value = mode ?? "";
  document.querySelectorAll(".mode-button").forEach((button) => {
    const active = button.dataset.mode === mode;
    button.classList.toggle("active", active);
    button.setAttribute("aria-pressed", String(active));
  });
}

function renderOptions(id, values, available, current) {
  const input = document.querySelector(`#${id}-input`);
  document.querySelector(`#${id}-control`).hidden = values.length === 0;
  input.replaceChildren(new Option(current ? labels[current] || current : "Selecione", ""));
  for (const value of values) {
    const option = new Option(labels[value] || value, value);
    option.disabled = !available.includes(value);
    input.add(option);
  }
  input.value = values.includes(current) ? current : "";
}

function renderClimate(state) {
  const modes = state.supported_modes || [];
  const available = state.available_modes || modes;
  const modeOptions = document.querySelector("#mode-options");
  modeOptions.replaceChildren();
  for (const mode of modes) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "mode-button";
    button.dataset.mode = mode;
    button.dataset.available = String(available.includes(mode));
    button.textContent = labels[mode] || mode;
    button.addEventListener("click", () => selectMode(mode));
    modeOptions.append(button);
  }
  document.querySelector("#mode-control").hidden = modes.length === 0;
  selectMode(state.mode);

  const fans = state.supported_fan_modes || [];
  renderOptions("fan", fans, state.available_fan_modes || fans, state.fan_mode);
  const oscillations = state.supported_oscillations || [];
  renderOptions("oscillation", oscillations, state.available_oscillations || oscillations, state.oscillation);
  document.querySelector("#apply").hidden = state.target_temperature == null
    && state.heating_temperature == null && !modes.length && !fans.length && !oscillations.length;
}

function renderFeatures(state) {
  const options = document.querySelector("#feature-options");
  options.replaceChildren();
  for (const feature of state.supported_features || []) {
    if (!Object.prototype.hasOwnProperty.call(featureLabels, feature)) continue;
    const button = document.createElement("button");
    button.type = "button";
    button.className = "feature-button";
    button.dataset.feature = feature;
    button.textContent = featureLabels[feature];
    const active = state[feature] === true;
    button.classList.toggle("active", active);
    button.setAttribute("aria-pressed", String(active));
    button.addEventListener("click", () => toggleFeature(button));
    options.append(button);
  }
  document.querySelector("#features-panel").hidden = !options.childElementCount;
}

function renderDisplay(state) {
  const supported = (state.supported_features || []).includes("display")
    && typeof state.display === "boolean";
  document.querySelector("#display-control").hidden = !supported;
  document.querySelector("#display-state").textContent = state.display ? "Aceso" : "Apagado";
  document.querySelector("#display-toggle").textContent = state.display ? "Apagar visor" : "Acender visor";
  const feedback = document.querySelector("#display-feedback");
  feedback.hidden = true;
  feedback.textContent = "";
}

async function toggleDisplay() {
  if (isBusy || readOnly || !selectedDeviceId || typeof currentState?.display !== "boolean") return;
  const value = !currentState.display;
  const feedback = document.querySelector("#display-feedback");
  feedback.hidden = true;
  document.querySelector("#display-state").textContent = value ? "Acendendo…" : "Apagando…";
  busy(true);
  try {
    const result = await request("/api/cloud/feature", {
      method: "POST",
      body: JSON.stringify({ device_id: selectedDeviceId, feature: "display", value }),
    });
    currentState.display = result.after.display;
    renderDisplay(currentState);
    loadHistory().catch(() => {});
  } catch (error) {
    renderDisplay(currentState);
    feedback.textContent = error.message;
    feedback.hidden = false;
  } finally {
    busy(false);
  }
}

function renderDeviceCards() {
  const list = document.querySelector("#device-list");
  list.replaceChildren();
  document.querySelector("#device-count").textContent =
    `${deviceItems.length} ${deviceItems.length === 1 ? "ar" : "ares"} · ${lightItems.length} ${lightItems.length === 1 ? "luz" : "luzes"}`;
  for (const item of deviceItems) {
    const state = item.state;
    const button = document.createElement("button");
    button.type = "button";
    button.className = "device-card";
    button.dataset.available = String(Boolean(state));
    button.classList.toggle("selected", item.device.endpoint_id === selectedDeviceId);
    button.disabled = !state || isBusy;
    button.setAttribute("aria-pressed", String(item.device.endpoint_id === selectedDeviceId));
    const icon = document.createElement("span");
    const copy = document.createElement("span");
    const name = document.createElement("span");
    const status = document.createElement("span");
    const summary = document.createElement("span");
    const power = document.createElement("span");
    const temp = document.createElement("span");
    icon.className = "device-card-icon";
    icon.textContent = "❄";
    copy.className = "device-card-copy";
    name.className = "device-card-name";
    name.textContent = item.device.name;
    status.className = "device-card-state";
    const provider = item.device.provider === "smartthings" ? "Samsung" : "Elgin";
    status.textContent = provider;
    summary.className = "device-card-summary";
    power.className = "device-card-power";
    power.classList.toggle("on", Boolean(state?.power));
    power.textContent = state ? (state.power ? "Ligado" : "Desligado") : "Indisponível";
    if (state && state.power == null) power.textContent = "Energia desconhecida";
    temp.className = "device-card-temp";
    const target = state?.mode === "heat" ? state.heating_temperature ?? state.target_temperature : state?.target_temperature;
    temp.textContent = state?.power && target != null
      ? `${target} °C`
      : "";
    copy.append(name, status);
    summary.append(power, temp);
    button.append(icon, copy, summary);
    button.addEventListener("click", () => selectDevice(item.device.endpoint_id));
    list.append(button);
  }
  if (lightItems.length) {
    const online = lightItems.filter((item) => item.state).length;
    const on = lightItems.filter((item) => item.state?.power).length;
    const button = document.createElement("button");
    button.type = "button";
    button.className = "device-card lights-entry";
    button.dataset.available = "true";
    button.innerHTML = `
      <span class="device-card-icon" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M9 18h6M10 21h4M8.5 14.5a6 6 0 1 1 7 0c-.9.7-1.5 1.6-1.5 2.5h-4c0-.9-.6-1.8-1.5-2.5Z"/></svg></span>
      <span class="device-card-copy">
        <span class="device-card-name">Luzes</span>
        <span class="device-card-state">${online} de ${lightItems.length} disponíveis</span>
      </span>
      <span class="device-card-summary">
        <span class="device-card-power ${on ? "on" : ""}">${on} ${on === 1 ? "acesa" : "acesas"}</span>
        <span class="device-card-temp">Abrir ›</span>
      </span>`;
    button.addEventListener("click", () => { window.location.href = "/lights"; });
    list.append(button);
  }
}

function renderSelected() {
  const item = deviceItems.find((entry) => entry.device.endpoint_id === selectedDeviceId);
  if (!item || !item.state) return;
  const state = item.state;
  const temperature = state.mode === "heat" && Number.isFinite(state.heating_temperature)
    ? state.heating_temperature : state.target_temperature;
  currentState = state;
  document.querySelector("#device").textContent = item.device.name;
  document.querySelector("#power").textContent = state.power == null ? "—" : state.power ? "Ligado" : "Desligado";
  document.querySelector("#state-pill").classList.toggle("on", state.power);
  const powerToggle = document.querySelector("#power-toggle");
  powerToggle.hidden = state.power == null;
  const requestedPower = !state.power;
  powerToggle.dataset.power = String(requestedPower);
  powerToggle.classList.toggle("button-primary", requestedPower);
  powerToggle.classList.toggle("button-danger", !requestedPower);
  document.querySelector("#power-action-label").textContent = requestedPower ? "Ligar" : "Desligar";
  document.querySelector("#temperature-number").textContent =
    Number.isFinite(temperature) ? temperature.toLocaleString("pt-BR") : "--";
  document.querySelector("#gauge-mode").textContent =
    [labels[state.mode] || state.mode, state.fan_mode && `Ventilação ${labels[state.fan_mode] || state.fan_mode}`]
      .filter(Boolean).join(" · ") || "—";
  document.querySelector("#gauge").style.setProperty(
    "--gauge",
    Number.isFinite(temperature) ? `${Math.max(0, Math.min(270, ((temperature - 16) / 16) * 270))}deg` : "0deg",
  );
  document.querySelector("#target-input").value = state.target_temperature ?? "";
  document.querySelector("#target-label").textContent = state.heating_temperature == null
    ? "Temperatura desejada" : "Temperatura de resfriamento";
  document.querySelector("#temperature-control").hidden = !Number.isFinite(state.target_temperature);
  document.querySelector("#heating-input").value = state.heating_temperature ?? "";
  document.querySelector("#heating-control").hidden = !Number.isFinite(state.heating_temperature);
  renderClimate(state);
  document.querySelector("#fan").textContent = labels[state.fan_mode] || state.fan_mode || "—";
  document.querySelector("#reading-target").textContent =
    Number.isFinite(temperature) ? `${temperature.toLocaleString("pt-BR")} °C` : "Não informado";
  document.querySelector("#reading-mode").textContent = labels[state.mode] || state.mode || "—";
  document.querySelector("#oscillation-reading").hidden = !state.oscillation;
  document.querySelector("#reading-oscillation").textContent =
    labels[state.oscillation] || state.oscillation || "—";
  document.querySelector("#room-temperature").textContent =
    state.room_temperature == null ? "Não informado" : `${state.room_temperature} °C`;
  const sourceLabel = state.source === "smartthings" ? "Nuvem Samsung" : "Nuvem Elgin";
  document.querySelector("#source").textContent = sourceLabel;
  document.querySelector("#last-update").textContent =
    `Atualizado às ${new Date().toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" })}`;
  renderDisplay(state);
  renderFeatures(state);
  updateControls();
  setConnected(true);
}

function showDeviceDetails(value) {
  document.querySelectorAll(".device-detail").forEach((panel) => {
    panel.hidden = !value;
  });
}

async function selectDevice(deviceId) {
  selectedDeviceId = deviceId;
  showDeviceDetails(true);
  renderDeviceCards();
  renderSelected();
  show("");
  document.querySelector("#device").scrollIntoView({ block: "nearest" });
  for (const id of ["timer-list", "history-list"]) {
    document.getElementById(id).textContent = "Carregando…";
  }
  try {
    await Promise.all([loadTimers(), loadHistory()]);
  } catch (error) {
    show(error.message, true);
  }
}

function render(body) {
  stateUnavailable = false;
  readOnly = body.read_only === true;
  const notice = document.querySelector("#provider-notice");
  notice.textContent = [
    readOnly && "Painel em modo somente leitura.",
    ...Object.values(body.provider_errors || {}),
  ].filter(Boolean).join(" ");
  notice.hidden = !notice.textContent;
  const allItems = body.devices || [];
  deviceItems = allItems.filter((item) => (item.device.category || "air_conditioner") === "air_conditioner");
  lightItems = allItems.filter((item) => item.device.category === "light");
  if (!allItems.length) {
    selectedDeviceId = null;
    currentState = null;
    renderDeviceCards();
    showDeviceDetails(false);
    throw new Error("Nenhum equipamento disponível");
  }
  if (!deviceItems.some((item) => item.device.endpoint_id === selectedDeviceId && item.state)) {
    selectedDeviceId = null;
    currentState = null;
  }
  renderDeviceCards();
  showDeviceDetails(Boolean(selectedDeviceId));
  if (selectedDeviceId) renderSelected();
  else {
    setConnected(true);
    show(deviceItems.length ? "Selecione um ar para abrir os controles." : "Abra Luzes para controlar os interruptores.");
  }
}

async function refresh({ quiet = false } = {}) {
  if (isBusy) return;
  busy(true);
  if (!quiet) show("Consultando equipamento…");
  try {
    const skipSamsung = quiet && smartThingsPlanError;
    const body = await request(skipSamsung ? "/api/cloud/state?scope=without_smartthings" : "/api/cloud/state");
    if (skipSamsung) body.provider_errors.smartthings = smartThingsPlanError;
    render(body);
  } catch (error) {
    stateUnavailable = true;
    setConnected(false);
    show(error.message, true);
    return false;
  } finally {
    busy(false);
  }
  if (selectedDeviceId) {
    try {
      await Promise.all([loadTimers(), loadHistory()]);
      if (!quiet) show("Estado atualizado.");
    } catch (error) {
      if (!quiet) show(error.message, true);
    }
  }
  return true;
}

async function login() {
  if (!passwordInput.value) return show("Informe a senha da família.", true);
  busy(true);
  show("Entrando…");
  try {
    await request("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ password: passwordInput.value }),
    });
    passwordInput.value = "";
    setAuthenticated(true);
  } catch (error) {
    show(error.message, true);
    busy(false);
    return;
  }
  busy(false);
  await refresh();
}

function changeTemperature(delta) {
  const input = document.querySelector("#target-input");
  const current = Number(input.value) || 22;
  input.value = Math.max(16, Math.min(32, current + delta));
}

function climateChanges() {
  if (!currentState) return {};
  const changes = {};
  const temperature = document.querySelector("#target-input").valueAsNumber;
  if (Number.isFinite(temperature) && temperature !== currentState.target_temperature) {
    changes.temperature = temperature;
  }
  const heating = document.querySelector("#heating-input").valueAsNumber;
  if (Number.isFinite(heating) && heating !== currentState.heating_temperature) {
    changes.heating_temperature = heating;
  }
  for (const [input, field, stateField] of [
    ["mode", "mode", "mode"], ["fan", "fan", "fan_mode"],
    ["oscillation", "oscillation", "oscillation"],
  ]) {
    const value = document.querySelector(`#${input}-input`).value;
    if (value && value !== currentState[stateField]) changes[field] = value;
  }
  return changes;
}

async function sendDeviceCommand(path, fields, pending, success) {
  if (isBusy || readOnly || stateUnavailable || !selectedDeviceId) return;
  busy(true);
  show(pending);
  try {
    const result = await request(path, {
      method: "POST",
      body: JSON.stringify({ device_id: selectedDeviceId, ...fields }),
    });
    const item = deviceItems.find((entry) => entry.device.endpoint_id === selectedDeviceId);
    if (item && result.after) {
      item.state = result.after;
      renderDeviceCards();
      renderSelected();
    }
    show(success);
    loadHistory().catch(() => {});
  } catch (error) {
    show(error.message, true);
  } finally {
    busy(false);
  }
}

async function sendPower(requested) {
  if (!selectedDeviceId) return show("Selecione um aparelho.", true);
  if (requested === currentState?.power) {
    return show(`O aparelho já está ${requested ? "ligado" : "desligado"}.`);
  }
  await sendDeviceCommand("/api/cloud/power", { value: requested },
    requested ? "Ligando…" : "Desligando…", "Comando confirmado pelo equipamento.");
}

async function toggleFeature(button) {
  if (!selectedDeviceId || !currentState) return show("Selecione um aparelho.", true);
  const feature = button.dataset.feature;
  const value = !Boolean(currentState[feature]);
  await sendDeviceCommand("/api/cloud/feature", { feature, value },
    value ? "Ativando função…" : "Desativando função…", "Função confirmada pelo equipamento.");
}

function formatDate(value) {
  return new Date(value).toLocaleString("pt-BR", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

async function loadTimers() {
  const deviceId = selectedDeviceId;
  if (!deviceId) return;
  const body = await request(`/api/timers?device_id=${encodeURIComponent(deviceId)}`);
  if (deviceId !== selectedDeviceId) return;
  const list = document.querySelector("#timer-list");
  list.replaceChildren();
  const active = body.timers.filter((timer) => ["pending", "running"].includes(timer.status));
  if (!active.length) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    empty.textContent = "Nenhum timer ativo.";
    list.append(empty);
    return;
  }
  for (const timer of active) {
    const item = document.createElement("div");
    item.className = "compact-item";
    const copy = document.createElement("div");
    const title = document.createElement("strong");
    const detail = document.createElement("small");
    const cancel = document.createElement("button");
    title.textContent = timer.action ? "Ligar" : "Desligar";
    detail.textContent = `${formatDate(timer.execute_at)} · ${timer.status === "running" ? "executando" : "agendado"}`;
    cancel.type = "button";
    cancel.dataset.available = String(timer.status === "pending");
    cancel.disabled = timer.status !== "pending";
    cancel.textContent = "Cancelar";
    cancel.addEventListener("click", () => cancelTimer(timer.id));
    copy.append(title, detail);
    item.append(copy, cancel);
    list.append(item);
  }
}

async function createTimer() {
  const item = deviceItems.find((entry) => entry.device.endpoint_id === selectedDeviceId);
  const delay = Number(document.querySelector("#timer-delay").value);
  const action = document.querySelector("#timer-action").value === "on";
  if (!item) return show("Selecione um aparelho.", true);
  if (!Number.isInteger(delay) || delay < 1 || delay > 1440) {
    return show("Informe de 1 a 1440 minutos.", true);
  }
  busy(true);
  show("Criando timer…");
  try {
    await request("/api/timers", {
      method: "POST",
      body: JSON.stringify({
        device_id: selectedDeviceId,
        device_name: item.device.name,
        action,
        delay_minutes: delay,
      }),
    });
    await Promise.all([loadTimers(), loadHistory()]);
    show("Timer criado.");
  } catch (error) {
    show(error.message, true);
  } finally {
    busy(false);
  }
}

async function cancelTimer(timerId) {
  busy(true);
  try {
    await request(`/api/timers/${encodeURIComponent(timerId)}`, { method: "DELETE" });
    await Promise.all([loadTimers(), loadHistory()]);
    show("Timer cancelado.");
  } catch (error) {
    show(error.message, true);
  } finally {
    busy(false);
  }
}

async function loadHistory() {
  const deviceId = selectedDeviceId;
  if (!deviceId) return;
  const body = await request(`/api/history?device_id=${encodeURIComponent(deviceId)}&limit=50`);
  if (deviceId !== selectedDeviceId) return;
  const list = document.querySelector("#history-list");
  list.replaceChildren();
  if (!body.events.length) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    empty.textContent = "O histórico começará na próxima leitura do aparelho.";
    list.append(empty);
    return;
  }
  for (const event of body.events) {
    const item = document.createElement("div");
    item.className = "timeline-item";
    const dot = document.createElement("span");
    const copy = document.createElement("div");
    const title = document.createElement("strong");
    const device = document.createElement("small");
    const when = document.createElement("time");
    dot.className = "timeline-dot";
    copy.className = "timeline-copy";
    title.textContent = event.summary;
    device.textContent = event.device_name;
    when.className = "timeline-time";
    when.dateTime = event.created_at;
    when.textContent = formatDate(event.created_at);
    copy.append(title, device);
    item.append(dot, copy, when);
    list.append(item);
  }
}

document.querySelector("#login").addEventListener("click", login);
passwordInput.addEventListener("keydown", (event) => {
  if (event.key === "Enter") login();
});
document.querySelector("#temp-down").addEventListener("click", () => changeTemperature(-0.5));
document.querySelector("#temp-up").addEventListener("click", () => changeTemperature(0.5));
document.querySelector("#refresh").addEventListener("click", refresh);
document.querySelector("#display-toggle").addEventListener("click", toggleDisplay);
document.querySelector("#header-refresh").addEventListener("click", refresh);
document.querySelector("#create-timer").addEventListener("click", createTimer);
document.querySelector("#apply").addEventListener("click", async () => {
  if (!selectedDeviceId) return show("Selecione um aparelho.", true);
  const changes = climateChanges();
  const invalidTemperature = [changes.temperature, changes.heating_temperature].some(
    (value) => value != null && (value < 16 || value > 32 || (value * 2) % 1 !== 0),
  );
  if (invalidTemperature) {
    return show("Use uma temperatura entre 16 e 32 °C, em passos de 0,5 °C.", true);
  }
  if (!Object.keys(changes).length) return show("Altere um ajuste antes de aplicar.");
  await sendDeviceCommand("/api/cloud/climate", changes,
    "Aplicando ajustes…", "Ajustes confirmados pelo equipamento.");
});
document.querySelectorAll(".command").forEach((button) => {
  button.addEventListener("click", () => sendPower(button.dataset.power === "true"));
});
document.querySelector("#logout").addEventListener("click", async () => {
  try {
    await request("/api/auth/logout", { method: "POST" });
    setAuthenticated(false);
    show("Sessão encerrada.");
  } catch (error) {
    show(error.message, true);
  }
});

function updateClock() {
  document.querySelector("#clock").textContent = new Date().toLocaleTimeString("pt-BR", {
    hour: "2-digit",
    minute: "2-digit",
  });
}

updateClock();
setInterval(updateClock, 30000);
setInterval(() => {
  if (!document.hidden && authenticated && selectedDeviceId && !isBusy && !Object.keys(climateChanges()).length) {
    refresh({ quiet: true });
  }
}, 60000);
request("/api/auth/session")
  .then((session) => {
    setAuthenticated(session.authenticated);
    if (session.authenticated) refresh();
  })
  .catch((error) => show(error.message, true));
