const passwordInput = document.querySelector("#password");
const message = document.querySelector("#message");
let selectedDeviceId = null;
let deviceItems = [];
let lightItems = [];
let currentState = null;
let isBusy = false;
let authenticated = false;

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
};
const translatedErrors = {
  "invalid password": "Senha incorreta.",
  "too many login attempts; try later": "Muitas tentativas. Aguarde 15 minutos.",
  "family login is not configured": "O login familiar ainda não foi configurado.",
  "invalid API token": "Sua sessão expirou. Entre novamente.",
  "timer not found": "Timer não encontrado.",
  "timer is no longer active": "Este timer não está mais ativo.",
};

function busy(value) {
  isBusy = value;
  document.querySelectorAll("button").forEach((button) => {
    button.disabled = value;
  });
  if (!value) {
    document.querySelectorAll(".device-card").forEach((button) => {
      button.disabled = button.dataset.available !== "true";
    });
  }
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

async function request(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    if (response.status === 401) setAuthenticated(false);
    throw new Error(body.detail || `Erro HTTP ${response.status}`);
  }
  return body;
}

function selectMode(mode) {
  document.querySelector("#mode-input").value = mode;
  document.querySelectorAll(".mode-button").forEach((button) => {
    const active = button.dataset.mode === mode;
    button.classList.toggle("active", active);
    button.setAttribute("aria-pressed", String(active));
  });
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
    temp.className = "device-card-temp";
    temp.textContent = state?.power && state.target_temperature != null
      ? `${state.target_temperature} °C`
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
  const temperature = Number(state.target_temperature);
  currentState = state;
  document.querySelector("#device").textContent = item.device.name;
  document.querySelector("#power").textContent = state.power ? "Ligado" : "Desligado";
  document.querySelector("#state-pill").classList.toggle("on", state.power);
  const powerToggle = document.querySelector("#power-toggle");
  const requestedPower = !state.power;
  powerToggle.dataset.power = String(requestedPower);
  powerToggle.classList.toggle("button-primary", requestedPower);
  powerToggle.classList.toggle("button-danger", !requestedPower);
  document.querySelector("#power-action-label").textContent = requestedPower ? "Ligar" : "Desligar";
  document.querySelector("#temperature-number").textContent =
    Number.isFinite(temperature) ? temperature.toLocaleString("pt-BR") : "--";
  document.querySelector("#gauge-mode").textContent =
    `${labels[state.mode] || state.mode} · Ventilação ${String(labels[state.fan_mode] || state.fan_mode).toLowerCase()}`;
  document.querySelector("#gauge").style.setProperty(
    "--gauge",
    `${Math.max(0, Math.min(270, ((temperature - 16) / 16) * 270))}deg`,
  );
  document.querySelector("#target-input").value = temperature;
  const supportedModes = state.supported_modes || ["cool", "heat", "dry", "fan", "auto"];
  document.querySelectorAll(".mode-button").forEach((button) => {
    button.hidden = !supportedModes.includes(button.dataset.mode);
  });
  const supportedFans = state.supported_fan_modes || ["auto", "low", "medium", "high", "turbo", "mute"];
  const fanInput = document.querySelector("#fan-input");
  Array.from(fanInput.options).forEach((option) => {
    option.hidden = !supportedFans.includes(option.value);
    option.disabled = option.hidden;
  });
  fanInput.value = supportedFans.includes(state.fan_mode) ? state.fan_mode : supportedFans[0];
  document.querySelector("#fan").textContent = labels[state.fan_mode] || state.fan_mode;
  document.querySelector("#room-temperature").textContent =
    state.room_temperature == null ? "Não informado" : `${state.room_temperature} °C`;
  const sourceLabel = state.source === "smartthings" ? "Nuvem Samsung" : "Nuvem Elgin";
  document.querySelector("#source").textContent = sourceLabel;
  document.querySelector("#provider-label").textContent = sourceLabel;
  document.querySelector("#last-update").textContent =
    `Atualizado às ${new Date().toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" })}`;
  document.querySelectorAll(".feature-button").forEach((button) => {
    button.hidden = !(state.supported_features || []).includes(button.dataset.feature);
    const active = Boolean(state[button.dataset.feature]);
    button.classList.toggle("active", active);
    button.setAttribute("aria-pressed", String(active));
  });
  document.querySelector("#features-panel").hidden = !(state.supported_features || []).length;
  selectMode(state.mode);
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
  show("Aparelho selecionado.");
  try {
    await Promise.all([loadTimers(), loadHistory()]);
  } catch (error) {
    show(error.message, true);
  }
}

function render(body) {
  const allItems = body.devices || [];
  deviceItems = allItems.filter((item) => (item.device.category || "air_conditioner") === "air_conditioner");
  lightItems = allItems.filter((item) => item.device.category === "light");
  if (!allItems.length) {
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

async function refresh() {
  if (isBusy) return;
  busy(true);
  show("Consultando equipamento…");
  try {
    render(await request("/api/cloud/state"));
    if (selectedDeviceId) {
      await Promise.all([loadTimers(), loadHistory()]);
      show("Estado atualizado.");
    }
  } catch (error) {
    setConnected(false);
    show(error.message, true);
  } finally {
    busy(false);
  }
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

async function sendPower(requested) {
  if (!selectedDeviceId) return show("Selecione um aparelho.", true);
  if (requested === currentState?.power) {
    return show(`O aparelho já está ${requested ? "ligado" : "desligado"}.`);
  }
  busy(true);
  show(requested ? "Ligando…" : "Desligando…");
  try {
    await request("/api/cloud/power", {
      method: "POST",
      body: JSON.stringify({ device_id: selectedDeviceId, value: requested }),
    });
  } catch (error) {
    show(error.message, true);
    busy(false);
    return;
  }
  busy(false);
  await refresh();
  show("Comando confirmado pelo equipamento.");
}

async function toggleFeature(button) {
  if (!selectedDeviceId || !currentState) return show("Selecione um aparelho.", true);
  const feature = button.dataset.feature;
  const value = !Boolean(currentState[feature]);
  busy(true);
  show(`${value ? "Ativando" : "Desativando"} função…`);
  try {
    await request("/api/cloud/feature", {
      method: "POST",
      body: JSON.stringify({ device_id: selectedDeviceId, feature, value }),
    });
  } catch (error) {
    show(error.message, true);
    busy(false);
    return;
  }
  busy(false);
  await refresh();
  show("Função confirmada pelo equipamento.");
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
  if (!selectedDeviceId) return;
  const body = await request(`/api/timers?device_id=${encodeURIComponent(selectedDeviceId)}`);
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
  if (!selectedDeviceId) return;
  const body = await request(`/api/history?device_id=${encodeURIComponent(selectedDeviceId)}&limit=50`);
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
document.querySelectorAll(".mode-button").forEach((button) => {
  button.addEventListener("click", () => selectMode(button.dataset.mode));
});
document.querySelectorAll(".feature-button").forEach((button) => {
  button.addEventListener("click", () => toggleFeature(button));
});
document.querySelector("#refresh").addEventListener("click", refresh);
document.querySelector("#header-refresh").addEventListener("click", refresh);
document.querySelector("#create-timer").addEventListener("click", createTimer);
document.querySelector("#apply").addEventListener("click", async () => {
  const temperature = Number(document.querySelector("#target-input").value);
  const mode = document.querySelector("#mode-input").value;
  const fan = document.querySelector("#fan-input").value;
  if (!selectedDeviceId) return show("Selecione um aparelho.", true);
  if (temperature < 16 || temperature > 32 || (temperature * 2) % 1 !== 0) {
    return show("Use uma temperatura entre 16 e 32 °C, em passos de 0,5 °C.", true);
  }
  busy(true);
  show("Aplicando ajustes…");
  try {
    await request("/api/cloud/climate", {
      method: "POST",
      body: JSON.stringify({ device_id: selectedDeviceId, temperature, mode, fan }),
    });
  } catch (error) {
    show(error.message, true);
    busy(false);
    return;
  }
  busy(false);
  await refresh();
  show("Ajustes confirmados pelo equipamento.");
});
document.querySelectorAll(".command").forEach((button) => {
  button.addEventListener("click", () => sendPower(button.dataset.power === "true"));
});
document.querySelector("#logout").addEventListener("click", async () => {
  await request("/api/auth/logout", { method: "POST" });
  setAuthenticated(false);
  show("Sessão encerrada.");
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
  if (authenticated && selectedDeviceId && !isBusy) refresh();
}, 60000);
request("/api/auth/session")
  .then((session) => {
    setAuthenticated(session.authenticated);
    if (session.authenticated) refresh();
  })
  .catch((error) => show(error.message, true));
