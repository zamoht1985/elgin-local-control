const list = document.querySelector("#light-list");
const message = document.querySelector("#message");
const settings = document.querySelector("#settings");
let lights = [];
let selected = null;
let busy = false;
let readOnly = false;
let stateUnavailable = false;
let pendingFocusId = null;
const pendingIds = new Set();

async function request(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
  });
  const body = await response.json().catch(() => ({}));
  if (path.startsWith("/api/cloud/state")) {
    document.querySelector("#reconnect").hidden = !response.headers.has("X-SmartThings-Reconnect");
  }
  if (response.status === 401) {
    window.location.href = "/";
    throw new Error("Sua sessão expirou.");
  }
  if (!response.ok) {
    throw new Error(Array.isArray(body.detail) ? body.detail[0]?.msg : body.detail || `Erro HTTP ${response.status}`);
  }
  return body;
}

function show(text, error = false) {
  const target = settings.hidden ? message : document.querySelector("#settings-message");
  target.textContent = text;
  if (target !== message) target.hidden = !text;
  target.style.color = error ? "#ff93a2" : "#f8cf7a";
}

function setBusy(value) {
  busy = value;
  document.querySelectorAll("button").forEach((button) => { button.disabled = value; });
  document.querySelector("#create-timer").disabled = busy || readOnly || stateUnavailable;
  document.querySelector("#apply-light-level").disabled = busy || readOnly || stateUnavailable;
  document.querySelector("#light-level").disabled = busy || readOnly || stateUnavailable;
  document.querySelectorAll("#timer-list [data-running]").forEach((button) => { button.disabled = true; });
  if (!value) {
    render();
    if (pendingFocusId !== null) {
      focusSettingsTrigger(pendingFocusId);
      pendingFocusId = null;
    }
  }
}

function render() {
  list.replaceChildren();
  const available = lights.filter((item) => item.state);
  const on = available.filter((item) => item.state.power).length;
  document.querySelector("#count").textContent = `${lights.length} ${lights.length === 1 ? "luz" : "luzes"}`;
  document.querySelector("#summary-title").textContent = `${on} ${on === 1 ? "luz acesa" : "luzes acesas"}`;
  document.querySelector("#summary-detail").textContent = `${available.length} de ${lights.length} disponíveis`;
  const writesDisabled = readOnly || stateUnavailable || busy;
  document.querySelector("#all-on").disabled = writesDisabled || pendingIds.size > 0 || !available.some((item) => item.state.power === false);
  document.querySelector("#all-off").disabled = writesDisabled || pendingIds.size > 0 || !available.some((item) => item.state.power === true);
  if (!lights.length) {
    const empty = document.createElement("div");
    empty.className = "empty";
    empty.textContent = stateUnavailable ? "Não foi possível consultar as luzes." : "Nenhuma luz configurada.";
    list.append(empty);
    return;
  }
  for (const item of lights) {
    const row = document.createElement("article");
    const icon = document.createElement("span");
    const copy = document.createElement("div");
    const name = document.createElement("strong");
    const state = document.createElement("span");
    const toggle = document.createElement("button");
    const more = document.createElement("button");
    const isOn = Boolean(item.state?.power);
    const isPending = pendingIds.has(item.device.endpoint_id);
    row.className = `light-row${isOn ? " on" : ""}`;
    icon.className = "light-icon";
    icon.textContent = "◉";
    copy.className = "light-copy";
    name.className = "light-name";
    name.textContent = item.device.name;
    state.className = "light-state";
    state.textContent = isPending
      ? "Atualizando…"
      : (item.state?.power != null ? (isOn ? "Acesa" : "Apagada") : "Indisponível");
    if (!isPending && isOn && item.state.level != null) state.textContent += ` · ${item.state.level}%`;
    toggle.className = `switch${isOn ? " on" : ""}`;
    toggle.type = "button";
    toggle.disabled = writesDisabled || isPending || item.state?.power == null;
    toggle.setAttribute("role", "switch");
    toggle.setAttribute("aria-checked", String(isOn));
    toggle.setAttribute("aria-label", `${isOn ? "Apagar" : "Acender"} ${item.device.name}`);
    toggle.addEventListener("click", () => setPower(item, !isOn));
    more.className = "more";
    more.type = "button";
    more.textContent = "⋮";
    more.dataset.settingsFor = item.device.endpoint_id;
    more.disabled = busy || isPending;
    more.setAttribute("aria-label", `Mais configurações de ${item.device.name}`);
    more.addEventListener("click", () => openSettings(item));
    copy.append(name, state);
    row.append(icon, copy, toggle, more);
    list.append(row);
  }
}

async function refresh(silent = false) {
  if (busy || pendingIds.size) return;
  setBusy(true);
  if (!silent) show("Atualizando luzes…");
  try {
    const body = await request("/api/cloud/state?scope=lights");
    stateUnavailable = false;
    readOnly = body.read_only === true;
    const notice = document.querySelector("#light-notice");
    notice.textContent = [
      readOnly && "Painel em modo somente leitura.",
      ...Object.values(body.provider_errors || {}),
    ].filter(Boolean).join(" ");
    notice.hidden = !notice.textContent;
    lights = (body.devices || []).filter((item) => item.device.category === "light");
    if (!silent) show("Luzes atualizadas.");
  } catch (error) {
    stateUnavailable = true;
    show(error.message, true);
  } finally {
    setBusy(false);
  }
}

async function setPower(item, value) {
  const deviceId = item.device.endpoint_id;
  if (pendingIds.has(deviceId) || readOnly || stateUnavailable) return;
  pendingIds.add(deviceId);
  render();
  show(value ? `Acendendo ${item.device.name}…` : `Apagando ${item.device.name}…`);
  try {
    const result = await request("/api/cloud/power", {
      method: "POST",
      body: JSON.stringify({ device_id: deviceId, value }),
    });
    item.state = result.after;
    show(`${item.device.name} ${value ? "acesa" : "apagada"}.`);
  } catch (error) {
    show(error.message, true);
  } finally {
    pendingIds.delete(deviceId);
    render();
  }
}

async function setAll(value) {
  if (busy || pendingIds.size || readOnly || stateUnavailable) return;
  const pending = lights.filter((item) => item.state?.power === !value);
  if (!pending.length) return;
  if (!window.confirm(`${value ? "Acender" : "Apagar"} ${pending.length} ${pending.length === 1 ? "luz" : "luzes"}?`)) return;
  setBusy(true);
  show(value ? "Acendendo as luzes…" : "Apagando as luzes…");
  try {
    let confirmed = 0;
    for (const item of pending) {
      try {
        const result = await request("/api/cloud/power", {
          method: "POST",
          body: JSON.stringify({ device_id: item.device.endpoint_id, value }),
        });
        item.state = result.after;
        confirmed += 1;
      } catch {
        // Continue with the remaining lights and report the count that confirmed.
      }
    }
    if (confirmed === pending.length) show(value ? "Luzes acesas." : "Luzes apagadas.");
    else show(`${confirmed} de ${pending.length} luzes confirmaram o comando.`, true);
  } finally {
    setBusy(false);
  }
}

function formatDate(value) {
  return new Date(value).toLocaleString("pt-BR", { day:"2-digit", month:"2-digit", hour:"2-digit", minute:"2-digit" });
}

async function openSettings(item) {
  selected = item;
  document.querySelector("#settings-title").textContent = item.device.name;
  const provider = item.device.provider === "ewelink" ? "eWeLink" : "SmartThings";
  document.querySelector("#settings-status").textContent = `${item.state ? (item.state.power ? "Acesa" : "Apagada") : "Indisponível"} · ${provider}`;
  document.querySelector("#alias").value = item.device.name;
  renderLevel(item.state);
  document.querySelector("#level-message").textContent = "";
  settings.hidden = false;
  show("");
  document.body.style.overflow = "hidden";
  document.querySelector("#lights-page").inert = true;
  document.querySelector("#close-settings").focus();
  document.querySelector("#timer-list").textContent = "Carregando…";
  document.querySelector("#history-list").textContent = "Carregando…";
  await loadDetails();
}

function renderLevel(state) {
  document.querySelector("#level-control").hidden = !state?.supported_features?.includes("level");
  document.querySelector("#light-level").value = state?.power === false ? 0 : state?.level ?? "";
}

async function applyLevel() {
  if (busy || readOnly || stateUnavailable || !selected) return;
  const item = selected;
  const status = document.querySelector("#level-message");
  const value = document.querySelector("#light-level").valueAsNumber;
  if (!Number.isInteger(value) || value < 0 || value > 100) {
    status.textContent = "Informe um nível inteiro de 0 a 100%.";
    return;
  }
  setBusy(true);
  status.textContent = "Ajustando brilho…";
  try {
    const result = await request("/api/cloud/light-level", {
      method: "POST",
      body: JSON.stringify({ device_id: item.device.endpoint_id, value }),
    });
    item.state = result.after;
    if (selected === item) {
      renderLevel(item.state);
      document.querySelector("#settings-status").textContent = `${item.state.power ? "Acesa" : "Apagada"} · SmartThings`;
      status.textContent = "Brilho confirmado.";
      await loadDetails();
    }
  } catch (error) {
    if (selected === item) status.textContent = error.message;
  } finally {
    setBusy(false);
  }
}

function focusSettingsTrigger(deviceId) {
  const button = [...list.querySelectorAll("[data-settings-for]")]
    .find((entry) => entry.dataset.settingsFor === deviceId);
  (button || document.querySelector("#refresh")).focus();
}

function closeSettings() {
  const deviceId = selected?.device.endpoint_id;
  settings.hidden = true;
  document.body.style.overflow = "";
  document.querySelector("#lights-page").inert = false;
  selected = null;
  if (busy) pendingFocusId = deviceId ?? "";
  else focusSettingsTrigger(deviceId);
}

async function loadDetails() {
  if (!selected) return;
  const item = selected;
  const id = encodeURIComponent(item.device.endpoint_id);
  try {
    const [timers, history] = await Promise.all([
      request(`/api/timers?device_id=${id}`),
      request(`/api/history?device_id=${id}&limit=10`),
    ]);
    if (selected !== item) return;
    renderTimers(timers.timers || []);
    renderHistory(history.events || []);
  } catch (error) {
    if (selected === item) show(error.message, true);
  }
}

function renderTimers(timers) {
  const target = document.querySelector("#timer-list");
  target.replaceChildren();
  const active = timers.filter((timer) => ["pending", "running"].includes(timer.status));
  for (const timer of active) {
    const row = document.createElement("div");
    row.className = "mini-item";
    const text = document.createElement("span");
    const cancel = document.createElement("button");
    text.textContent = `${timer.action ? "Acender" : "Apagar"} · ${formatDate(timer.execute_at)}`;
    cancel.textContent = "Cancelar";
    if (timer.status === "running") {
      cancel.dataset.running = "";
      cancel.disabled = true;
    }
    cancel.addEventListener("click", () => cancelTimer(timer.id));
    row.append(text, cancel);
    target.append(row);
  }
  if (!active.length) target.innerHTML = '<div class="mini-item"><small>Nenhum timer ativo.</small></div>';
}

function renderHistory(events) {
  const target = document.querySelector("#history-list");
  target.replaceChildren();
  for (const event of events) {
    const row = document.createElement("div");
    row.className = "mini-item";
    const text = document.createElement("span");
    const when = document.createElement("small");
    text.textContent = event.summary;
    when.textContent = formatDate(event.created_at);
    row.append(text, when);
    target.append(row);
  }
  if (!events.length) target.innerHTML = '<div class="mini-item"><small>Sem atividade registrada.</small></div>';
}

async function saveAlias() {
  if (!selected) return;
  const item = selected;
  const alias = document.querySelector("#alias").value.trim();
  if (!alias) return show("Informe um nome para a luz.", true);
  try {
    const result = await request(`/api/devices/${encodeURIComponent(item.device.endpoint_id)}/preferences`, {
      method: "PUT", body: JSON.stringify({ alias }),
    });
    item.device.original_name ??= item.device.name;
    item.device.name = result.alias;
    render();
    if (selected === item) closeSettings();
    show("Nome atualizado.");
  } catch (error) { show(error.message, true); }
}

async function createTimer() {
  if (!selected || readOnly || stateUnavailable) return;
  const delay = Number(document.querySelector("#timer-delay").value);
  const action = document.querySelector("#timer-action").value === "on";
  if (!Number.isInteger(delay) || delay < 1 || delay > 1440) return show("Use de 1 a 1440 minutos.", true);
  try {
    await request("/api/timers", {
      method:"POST",
      body:JSON.stringify({ device_id:selected.device.endpoint_id, device_name:selected.device.name, action, delay_minutes:delay }),
    });
    await loadDetails();
    show("Timer criado.");
  } catch (error) { show(error.message, true); }
}

async function cancelTimer(timerId) {
  try {
    await request(`/api/timers/${encodeURIComponent(timerId)}`, { method:"DELETE" });
    await loadDetails();
    show("Timer cancelado.");
  } catch (error) { show(error.message, true); }
}

document.querySelector("#refresh").addEventListener("click", () => refresh());
document.querySelector("#all-on").addEventListener("click", () => setAll(true));
document.querySelector("#all-off").addEventListener("click", () => setAll(false));
document.querySelector("#close-settings").addEventListener("click", closeSettings);
document.querySelector("#save-alias").addEventListener("click", saveAlias);
document.querySelector("#create-timer").addEventListener("click", createTimer);
document.querySelector("#apply-light-level").addEventListener("click", applyLevel);
settings.addEventListener("click", (event) => { if (event.target === settings) closeSettings(); });
document.addEventListener("keydown", (event) => { if (event.key === "Escape" && !settings.hidden) closeSettings(); });

request("/api/auth/session").then((session) => {
  if (!session.authenticated) window.location.href = "/";
  else refresh();
}).catch((error) => show(error.message, true));
