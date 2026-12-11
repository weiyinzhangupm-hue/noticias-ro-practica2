import { evaluateSnapshot } from "/logic.js";

const STORAGE_KEY = "laboratorio-noticias-preferencias-v2-es";
const TIME_PATTERN = /^(?:[01]\d|2[0-3]):[0-5]\d$/;
const ZONES = new Set(["Europe/Paris", "Europe/Madrid", "UTC"]);
// El HTML asigna un id a cada control. Esta función recupera ese elemento.
function getElement(id) {
  return document.getElementById(id);
}
const form = getElement("settings-form");
const fields = {
  keywords: getElement("keywords"), excluded: getElement("excluded"),
  digest_time: getElement("digest-time"), timezone: getElement("timezone"), clock_time: getElement("clock-time"),
};
// Datos de la página: configuración, último lote RSS y resultado de los filtros.
// Los números de secuencia impiden que una respuesta antigua sustituya a la actual.
const state = {
  info: null, snapshot: null, lastAttempt: null, result: null,
  fetchSequence: 0, evaluationSequence: 0, controller: null, debounce: null,
  activeTab: "accepted", composing: false, fetching: false, evaluating: false,
  refreshAfter: 0, failureRetained: false, dataWarning: "", dataError: false,
};

function createElement(tag, className = "", text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = String(text);
  return element;
}

function nonNegativeNumber(value) {
  const result = Number(value);
  return Number.isFinite(result) && result >= 0 ? result : 0;
}

function formatNumber(value) {
  return new Intl.NumberFormat("es-ES", { maximumFractionDigits: 1 }).format(nonNegativeNumber(value));
}

function selectedSources() {
  const selectedIds = [];
  const checkedInputs = getElement("source-choices").querySelectorAll("input:checked");
  for (const input of checkedInputs) {
    selectedIds.push(input.value);
  }
  return selectedIds;
}

// Se leen los valores actuales del formulario, sin consultar ningún servidor.
function readSettings() {
  return {
    keywords: fields.keywords.value,
    excluded: fields.excluded.value,
    digest_time: fields.digest_time.value,
    timezone: fields.timezone.value,
    clock_time: fields.clock_time.value,
    sources: selectedSources(),
  };
}

// localStorage conserva las preferencias sólo en este navegador.
function saveSettings() {
  try { localStorage.setItem(STORAGE_KEY, JSON.stringify(readSettings())); }
  catch (_) { /* La persistencia opcional no debe impedir el uso de los filtros. */ }
}

function restoredSettings() {
  try {
    const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || "null");
    if (!saved || typeof saved !== "object" || Array.isArray(saved)) return {};
    const result = {};
    for (const key of ["keywords", "excluded"]) {
      if (typeof saved[key] === "string" && saved[key].length <= 2048) result[key] = saved[key];
    }
    for (const key of ["digest_time", "clock_time"]) {
      if (typeof saved[key] === "string" && TIME_PATTERN.test(saved[key])) result[key] = saved[key];
    }
    if (ZONES.has(saved.timezone)) result.timezone = saved.timezone;
    if (Array.isArray(saved.sources)) {
      const allowed = new Set((state.info?.sources || []).map((source) => source.id));
      result.sources = [...new Set(saved.sources.filter((id) => typeof id === "string" && allowed.has(id)))];
    }
    return result;
  } catch (_) { return {}; }
}

function updateControls() {
  const ready = Boolean(state.info);
  const busy = state.fetching || state.evaluating;
  const remaining = Math.max(0, Math.ceil((state.refreshAfter - Date.now()) / 1000));
  getElement("refresh-button").disabled = !ready || state.fetching || remaining > 0 || !selectedSources().length;
  getElement("refresh-button").textContent = remaining > 0 ? `Actualizar noticias (${remaining} s)` : "Actualizar noticias";
  const canSimulate = ready && Boolean(state.snapshot) && !busy && selectedSources().length > 0;
  getElement("simulate-button").disabled = !canSimulate;
  getElement("advance-button").disabled = !canSimulate;
  getElement("results").setAttribute("aria-busy", String(busy));
}

function status(kind, message, { retry = false, stale = false, staleMessage = "" } = {}) {
  getElement("request-status").className = `request-status is-${kind}`;
  getElement("status-text").textContent = message;
  getElement("retry-button").hidden = !retry;
  if (state.result) {
    getElement("results-content").dataset.state = stale ? "stale" : "ready";
    getElement("stale-notice").hidden = !stale;
    getElement("stale-notice").textContent = staleMessage || (kind === "error"
      ? "La actualización no se completó. Estos son los últimos resultados válidos; pueden no reflejar los cambios actuales."
      : "Actualizando: se conservan temporalmente los resultados del lote anterior.");
  }
  updateControls();
}

function readableError(error, fallback) {
  if (error?.name === "AbortError") return "La consulta tardó demasiado. Puedes volver a intentarlo.";
  if (error instanceof TypeError && /fetch|network|load/i.test(error.message)) {
    return "No se pudo conectar con el servicio de noticias. Revisa la conexión y vuelve a intentarlo.";
  }
  const message = typeof error?.message === "string" ? error.message : "";
  if (/at most 20/i.test(message)) return "Puedes indicar como máximo 20 intereses o exclusiones.";
  if (/at most 60/i.test(message)) return "Cada término puede contener como máximo 60 caracteres.";
  return message || fallback;
}

async function jsonResponse(response) {
  let data;
  try { data = await response.json(); }
  catch (_) { throw new Error("El servicio devolvió una respuesta que no se pudo leer."); }
  if (!response.ok || data.error) {
    throw new Error(typeof data.error === "string" ? data.error : `La consulta no se completó (HTTP ${response.status}).`);
  }
  return data;
}

function stopPendingEvaluation() {
  window.clearTimeout(state.debounce);
  state.debounce = null;
  state.evaluationSequence += 1;
}

function normalizedTerms(value) {
  return String(value || "").split(/[,，]/).map((part) => part.trim().toLocaleLowerCase())
    .filter(Boolean).sort().join("\u0000");
}

function updatePresets() {
  const settings = readSettings();
  for (const button of getElement("preset-buttons").querySelectorAll("button")) {
    const preset = (state.info?.presets || []).find((item) => item.id === button.dataset.preset);
    const selected = preset && normalizedTerms(settings.keywords) === normalizedTerms(preset.keywords)
      && normalizedTerms(settings.excluded) === normalizedTerms(preset.excluded);
    button.setAttribute("aria-pressed", String(Boolean(selected)));
  }
}

function renderSources(catalog, selected) {
  const selectedIds = new Set(selected);
  const fragment = document.createDocumentFragment();
  for (const source of catalog) {
    const label = createElement("label", "source-choice");
    const input = createElement("input");
    input.type = "checkbox";
    input.name = "sources";
    input.value = source.id;
    input.checked = selectedIds.has(source.id);
    input.setAttribute("aria-describedby", "sources-help");
    const text = createElement("span");
    text.append(createElement("b", "", source.name), createElement("small", "", source.category || "Fuente RSS"));
    label.append(input, text);
    input.addEventListener("change", () => { saveSettings(); fetchSources(false); });
    fragment.append(label);
  }
  getElement("source-choices").replaceChildren(fragment);
}

function renderPresets(presets) {
  const fragment = document.createDocumentFragment();
  for (const preset of presets) {
    const button = createElement("button", "preset-button", preset.label);
    button.type = "button";
    button.dataset.preset = preset.id;
    button.setAttribute("aria-pressed", "false");
    button.addEventListener("click", () => {
      fields.keywords.value = String(preset.keywords || "");
      fields.excluded.value = String(preset.excluded || "");
      queueEvaluation(0);
    });
    fragment.append(button);
  }
  getElement("preset-buttons").replaceChildren(fragment);
}

// Al abrir la página: obtener el catálogo, restaurar preferencias y descargar RSS.
async function initialize() {
  stopPendingEvaluation();
  if (state.controller) state.controller.abort();
  const sequence = ++state.fetchSequence;
  state.fetching = true;
  state.evaluating = false;
  getElement("settings-fields").disabled = true;
  fields.clock_time.disabled = true;
  status("loading", "Preparando las fuentes de noticias…", { stale: Boolean(state.result) });
  const controller = new AbortController();
  state.controller = controller;
  const timeout = window.setTimeout(() => controller.abort(), 45000);
  try {
    const info = await jsonResponse(await fetch("/api/info", {
      signal: controller.signal, credentials: "same-origin", cache: "no-store",
    }));
    if (sequence !== state.fetchSequence) return;
    if (!info.defaults || !Array.isArray(info.sources)) throw new Error("La configuración de las fuentes no está disponible.");
    state.info = info;
    const settings = { ...info.defaults, ...restoredSettings() };
    for (const [key, element] of Object.entries(fields)) element.value = typeof settings[key] === "string" ? settings[key] : "";
    if (!ZONES.has(fields.timezone.value)) fields.timezone.value = "Europe/Paris";
    const sources = Array.isArray(settings.sources) ? settings.sources : info.sources.map((source) => source.id);
    renderSources(info.sources, sources);
    renderPresets(info.presets || []);
    updatePresets();
    getElement("settings-fields").disabled = false;
    fields.clock_time.disabled = false;
    state.fetching = false;
    await fetchSources(false);
  } catch (error) {
    if (sequence !== state.fetchSequence) return;
    state.fetching = false;
    status("error", readableError(error, "No se pudo iniciar el lector de noticias."), { retry: true, stale: Boolean(state.result) });
  } finally {
    window.clearTimeout(timeout);
    if (state.controller === controller) state.controller = null;
  }
}

function dateLabel(value, includeDate = true) {
  if (!value) return "Sin fecha disponible";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "Sin fecha disponible";
  try {
    return new Intl.DateTimeFormat("es-ES", {
      ...(includeDate ? { dateStyle: "short" } : {}), timeStyle: "short",
      timeZone: ZONES.has(fields.timezone.value) ? fields.timezone.value : "Europe/Paris",
    }).format(date);
  } catch (_) { return "Sin fecha disponible"; }
}

function renderSourceStatus(snapshot) {
  const labels = { ok: "Actualizada", cached: "En caché", stale: "Datos anteriores", error: "No disponible" };
  const fragment = document.createDocumentFragment();
  for (const source of snapshot.sources || []) {
    const card = createElement("div", "source-status-card");
    const top = createElement("div", "source-status-top");
    const badge = createElement("span", "source-status-tag", labels[source.status] || "Sin confirmar");
    badge.dataset.kind = source.status || "error";
    top.append(createElement("span", "source-status-name", source.name || source.id), badge);
    card.append(top, createElement("p", "source-status-meta", `${nonNegativeNumber(source.count)} artículos · Datos: ${dateLabel(source.fetched_at)}`));
    if (source.checked_at) card.append(createElement("p", "source-status-meta", `Última consulta: ${dateLabel(source.checked_at)}`));
    if (source.status === "error" || source.status === "stale") {
      const httpCode = String(source.error || "").match(/\bHTTP\s*(\d{3})\b/i);
      card.append(createElement("p", "source-status-error", source.status === "stale"
        ? "No se obtuvo una versión nueva; se usa el contenido anterior."
        : httpCode ? `El medio respondió con HTTP ${httpCode[1]}.` : "No se pudo obtener contenido de esta fuente."));
    }
    fragment.append(card);
  }
  if (!fragment.childNodes.length) fragment.append(createElement("p", "field-help", "No hay fuentes seleccionadas."));
  getElement("source-status-list").replaceChildren(fragment);
  getElement("last-updated").textContent = snapshot.fetched_at ? `Consulta del lote: ${dateLabel(snapshot.fetched_at)}` : "Sin consultar todavía";
}

function snapshotWarnings(snapshot) {
  const sources = snapshot.sources || [];
  const errors = sources.filter((source) => source.status === "error").length;
  const old = sources.filter((source) => source.status === "stale").length;
  if (!sources.length || (errors === sources.length && !snapshot.articles.length)) {
    return { error: true, warning: "No se pudo obtener contenido de ninguna fuente. Cambia la selección o vuelve a intentarlo." };
  }
  const notes = [];
  if (errors) notes.push(`${errors} ${errors === 1 ? "fuente no está disponible" : "fuentes no están disponibles"}`);
  if (old) notes.push(`${old} ${old === 1 ? "fuente usa datos anteriores" : "fuentes usan datos anteriores"}`);
  return { error: false, warning: notes.length ? `Lote parcial: ${notes.join("; ")}. Consulta los estados antes de interpretar los resultados.` : "" };
}

// Una petición nueva invalida la anterior. Sólo se envían fuentes y refresco.
async function fetchSources(refresh) {
  if (!state.info) return;
  stopPendingEvaluation();
  if (state.controller) state.controller.abort();
  const sequence = ++state.fetchSequence;
  const sources = selectedSources();
  state.evaluating = false;
  state.fetching = false;
  if (!sources.length) {
    state.failureRetained = Boolean(state.snapshot);
    state.dataError = true;
    state.dataWarning = "Selecciona al menos una fuente RSS para obtener noticias.";
    status("error", state.dataWarning, { stale: Boolean(state.result) });
    return;
  }
  if (refresh && state.refreshAfter > Date.now()) {
    status("warning", "Espera a que termine el intervalo de actualización manual.");
    return;
  }
  if (refresh) state.refreshAfter = Date.now() + 30000;
  saveSettings();
  state.fetching = true;
  status("loading", refresh ? "Actualizando las fuentes seleccionadas…" : "Consultando las fuentes RSS seleccionadas…", { stale: Boolean(state.result) });
  const controller = new AbortController();
  state.controller = controller;
  const timeout = window.setTimeout(() => controller.abort(), 45000);
  try {
    // Los intereses, las exclusiones y las horas permanecen en el navegador.
    const snapshot = await jsonResponse(await fetch("/api/feeds", {
      method: "POST", credentials: "same-origin", cache: "no-store", signal: controller.signal,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sources, refresh: Boolean(refresh) }),
    }));
    if (sequence !== state.fetchSequence) return;
    if (!Array.isArray(snapshot.articles) || !Array.isArray(snapshot.sources)) {
      throw new Error("El lote de noticias está incompleto. Puedes volver a intentarlo.");
    }
    state.lastAttempt = snapshot;
    renderSourceStatus(snapshot);
    const health = snapshotWarnings(snapshot);
    state.dataWarning = health.warning;
    state.dataError = health.error;
    if (health.error && state.snapshot && state.snapshot.articles.length) {
      state.failureRetained = true;
      state.fetching = false;
      status("error", `${health.warning} Se conserva el lote anterior.`, {
        retry: true, stale: true,
        staleMessage: "La descarga falló. Los artículos visibles pertenecen al lote anterior, que puede contener otras fuentes.",
      });
      return;
    }
    state.snapshot = snapshot;
    state.failureRetained = false;
    state.fetching = false;
    await calculate(false);
  } catch (error) {
    if (sequence !== state.fetchSequence) return;
    state.fetching = false;
    state.failureRetained = Boolean(state.snapshot);
    state.dataError = true;
    state.dataWarning = readableError(error, "No se pudieron consultar las fuentes.");
    const failed = {
      fetched_at: new Date().toISOString(),
      sources: sources.map((id) => ({
        ...(state.info.sources.find((source) => source.id === id) || { id }),
        status: "error", count: 0, checked_at: new Date().toISOString(),
      })),
    };
    state.lastAttempt = failed;
    renderSourceStatus(failed);
    status("error", state.dataWarning, { retry: true, stale: Boolean(state.result),
      staleMessage: "No se pudo obtener un lote nuevo. Se muestran los últimos resultados disponibles." });
  } finally {
    window.clearTimeout(timeout);
    if (state.controller === controller) state.controller = null;
    if (sequence === state.fetchSequence) updateControls();
  }
}

// Esperar 400 ms evita recalcular por cada pulsación mientras se escribe.
function queueEvaluation(delay = 400) {
  if (!state.info) return;
  stopPendingEvaluation();
  saveSettings();
  updatePresets();
  if (state.lastAttempt) renderSourceStatus(state.lastAttempt);
  if (state.fetching) {
    status("loading", "Descargando noticias. Después se aplicarán tus preferencias actuales…", { stale: Boolean(state.result) });
    return;
  }
  if (!state.snapshot) {
    status("error", "Todavía no hay un lote disponible. Consulta alguna fuente antes de aplicar los filtros.", { retry: true });
    return;
  }
  state.evaluating = true;
  status("loading", state.composing ? "Termina de escribir para aplicar los filtros…" : "Recalculando en tu navegador, sin volver a descargar noticias…", { stale: Boolean(state.result) });
  if (!state.composing) state.debounce = window.setTimeout(() => calculate(false), delay);
}

// Se reutiliza el lote descargado: cambiar un filtro no requiere otra descarga.
async function calculate(simulate, manual = false) {
  stopPendingEvaluation();
  const sequence = state.evaluationSequence;
  if (state.fetching) return;
  if (!state.snapshot || !selectedSources().length) {
    state.evaluating = false;
    status("error", "Selecciona al menos una fuente y espera a que se reciban noticias.", { retry: true, stale: Boolean(state.result) });
    return;
  }
  if (!form.checkValidity()) {
    state.evaluating = false;
    status("error", "Indica una hora válida para el resumen y el reloj simulado.", { stale: Boolean(state.result) });
    if (manual) form.reportValidity();
    return;
  }
  const settings = readSettings();
  if (!TIME_PATTERN.test(settings.clock_time) || !TIME_PATTERN.test(settings.digest_time) || !ZONES.has(settings.timezone)) {
    state.evaluating = false;
    status("error", "Las horas deben tener el formato HH:MM. Elige una zona horaria de la lista.", { stale: Boolean(state.result) });
    return;
  }
  saveSettings();
  updatePresets();
  state.evaluating = true;
  status("loading", simulate ? "Calculando la prueba de horario en tu navegador…" : "Aplicando los intereses al lote actual…", { stale: Boolean(state.result) });
  try {
    const { sources: selectedSourceIds, ...preferences } = settings;
    const result = await evaluateSnapshot(preferences, state.snapshot, { simulate: Boolean(simulate) });
    if (sequence !== state.evaluationSequence || state.fetching) return;
    if (!result?.stats?.totals || !Array.isArray(result.articles) || !result.schedule) {
      throw new Error("No se pudo calcular una selección completa.");
    }
    state.result = result;
    renderResult(result);
    state.evaluating = false;
    if (state.failureRetained) {
      status("warning", "Preferencias aplicadas al lote anterior: no fue posible obtener noticias nuevas.", {
        retry: true, stale: true,
        staleMessage: "Los filtros actuales sí están aplicados, pero los datos son del lote anterior y pueden proceder de otras fuentes.",
      });
    } else if (state.dataWarning) {
      status(state.dataError ? "error" : "warning", state.dataWarning, { retry: true });
    } else {
      const count = nonNegativeNumber(result.stats.totals.matched);
      status("success", simulate ? "Prueba completada. Es una simulación: no se ha enviado ninguna noticia."
        : `${count} ${count === 1 ? "noticia seleccionada" : "noticias seleccionadas"}. Los filtros se han aplicado en tu navegador.`);
    }
  } catch (error) {
    if (sequence !== state.evaluationSequence) return;
    state.evaluating = false;
    status("error", readableError(error, "No se pudieron aplicar estas preferencias."), { stale: Boolean(state.result) });
  } finally {
    if (sequence === state.evaluationSequence) updateControls();
  }
}

// Actualizar contadores, gráficos, tarjetas y vista previa con un mismo resultado.
function renderResult(data) {
  const totals = data.stats.totals;
  const collected = nonNegativeNumber(totals.collected);
  const matched = nonNegativeNumber(totals.matched);
  const filtered = nonNegativeNumber(totals.filtered);
  const rate = collected ? matched / collected * 100 : 0;
  const dataset = data.dataset || {};
  getElement("metric-total").textContent = formatNumber(collected);
  getElement("metric-matched").textContent = formatNumber(matched);
  getElement("metric-filtered").textContent = formatNumber(filtered);
  getElement("metric-rate").textContent = `${formatNumber(rate)} %`;
  const duplicates = nonNegativeNumber(dataset.duplicate_count);
  getElement("metric-dedup").textContent = duplicates ? `${formatNumber(duplicates)} registros repetidos agrupados` : "Sin enlaces repetidos en este lote";
  getElement("dataset-caption").textContent = `${nonNegativeNumber(dataset.raw_count ?? state.snapshot?.articles.length)} registros RSS · Lote ${dateLabel(state.snapshot?.fetched_at)}`;
  getElement("selection-total").textContent = `${formatNumber(collected)} artículos`;
  getElement("legend-selected").textContent = formatNumber(matched);
  getElement("legend-filtered").textContent = formatNumber(filtered);
  getElement("selected-segment").style.width = `${Math.max(0, Math.min(100, rate))}%`;
  getElement("filtered-segment").style.width = `${collected ? Math.max(0, Math.min(100, filtered / collected * 100)) : 0}%`;
  getElement("selection-bar").setAttribute("aria-label", `${collected} artículos únicos: ${matched} seleccionados y ${filtered} filtrados. Selección: ${formatNumber(rate)} por ciento.`);
  renderKeywordChart(data.stats.by_keyword || {}, data.preferences?.keywords || []);
  getElement("tab-count-accepted").textContent = formatNumber(data.articles.filter((article) => article.accepted).length);
  getElement("tab-count-filtered").textContent = formatNumber(data.articles.filter((article) => !article.accepted).length);
  getElement("tab-count-all").textContent = formatNumber(data.articles.length);
  renderArticles();
  renderSchedule(data);
  renderPreview(data.preview_html || "");
}

// La barra más larga ocupa el 100%; las demás guardan la misma proporción.
function renderKeywordChart(byKeyword, keywords) {
  const entries = Object.entries(byKeyword).filter(([, value]) => nonNegativeNumber(value) > 0).sort((a, b) => nonNegativeNumber(b[1]) - nonNegativeNumber(a[1]));
  const fragment = document.createDocumentFragment();
  if (!entries.length) {
    fragment.append(createElement("p", "chart-empty", keywords.length ? "Este lote no coincide con los intereses actuales." : "Sin filtro de intereses: no se contabilizan coincidencias por palabra."));
  } else {
    const maximum = Math.max(...entries.map(([, value]) => nonNegativeNumber(value)));
    for (const [keyword, value] of entries) {
      const row = createElement("div", "keyword-row");
      const name = createElement("span", "keyword-name", keyword);
      name.title = keyword;
      const track = createElement("span", "keyword-track");
      track.setAttribute("aria-hidden", "true");
      const fill = createElement("span", "keyword-fill");
      fill.style.width = `${nonNegativeNumber(value) / maximum * 100}%`;
      track.append(fill);
      row.append(name, track, createElement("span", "keyword-count", formatNumber(value)));
      row.setAttribute("aria-label", `${keyword}: ${nonNegativeNumber(value)} artículos`);
      fragment.append(row);
    }
  }
  getElement("keyword-bars").replaceChildren(fragment);
}

function reasonText(reason) {
  const value = String(reason);
  if (value === "no interest filter") return "Sin restricción de intereses";
  if (value === "no interest keyword matched") return "No coincide con tus intereses";
  if (value.startsWith("excluded: ")) return `Exclusión: ${value.slice(10)}`;
  if (value.startsWith("title: ")) return `En el título: ${value.slice(7)}`;
  if (value.startsWith("summary: ")) return `En el resumen: ${value.slice(9)}`;
  return value;
}

// Las noticias sólo pueden abrir enlaces HTTP o HTTPS.
function safeUrl(value) {
  if (typeof value !== "string" || !/^https?:\/\//i.test(value.trim())) return null;
  try {
    const url = new URL(value.trim());
    return (url.protocol === "http:" || url.protocol === "https:") && url.hostname ? url.href : null;
  } catch (_) { return null; }
}

function shorten(value, limit = 380) {
  const characters = Array.from(String(value || ""));
  return characters.length <= limit ? characters.join("") : characters.slice(0, limit).join("").trimEnd() + "…";
}

function articleCard(article) {
  const card = createElement("article", `article-card${article.accepted ? "" : " is-filtered"}`);
  const topline = createElement("div", "article-topline");
  topline.append(createElement("span", "article-status", article.accepted ? "Seleccionada" : "Filtrada"), createElement("span", "article-score", `${formatNumber(article.score)} ${Number(article.score) === 1 ? "punto" : "puntos"}`));
  const media = createElement("div", "article-media");
  media.append(createElement("span", "article-media-name", article.source || "Fuente RSS"));
  const time = createElement("time", "", dateLabel(article.published_at));
  if (article.published_at && !Number.isNaN(new Date(article.published_at).getTime())) time.dateTime = new Date(article.published_at).toISOString();
  media.append(time);
  card.append(topline, media, createElement("h3", "", article.title || "Sin título"), createElement("p", "article-summary", shorten(article.summary) || "Esta fuente no incluye una descripción RSS."));
  const reasons = createElement("div", "article-reasons");
  for (const reason of Array.isArray(article.reasons) ? article.reasons : []) reasons.append(createElement("span", "reason-chip", reasonText(reason)));
  card.append(reasons);
  const url = safeUrl(article.url);
  if (url) {
    const link = createElement("a", "article-original", "Leer artículo original");
    link.href = url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.setAttribute("aria-label", `Leer artículo original: ${article.title || "Sin título"}. Se abre en otra pestaña.`);
    card.append(link);
  } else card.append(createElement("p", "article-link-unavailable", "La fuente no proporcionó un enlace válido al artículo."));
  const details = createElement("details", "article-details");
  details.append(createElement("summary", "", nonNegativeNumber(article.duplicate_count) > 0 ? "Fuente y enlaces repetidos · registros agrupados" : "Fuente y tratamiento de enlaces"));
  details.append(createElement("p", "", nonNegativeNumber(article.duplicate_count) > 0
    ? "Este artículo aparece en varios registros RSS con el mismo enlace normalizado. Se cuenta una sola vez."
    : "No se encontró otro registro con el mismo enlace normalizado en este lote."));
  details.append(createElement("p", "", "Se eliminan parámetros de seguimiento; los parámetros con significado propio se conservan. Esto no agrupa automáticamente noticias distintas sobre un mismo tema."));
  details.append(createElement("code", "source-url", article.url || "Sin enlace disponible."));
  details.append(createElement("p", "", "El texto mostrado es una descripción del RSS, no una copia del artículo completo."));
  card.append(details);
  return card;
}

function renderArticles() {
  if (!state.result) return;
  const articles = state.result.articles.filter((article) => state.activeTab === "all" || (state.activeTab === "accepted" ? article.accepted : !article.accepted))
    .slice().sort((a, b) => (state.activeTab === "all" ? Number(b.accepted) - Number(a.accepted) : 0) || nonNegativeNumber(b.score) - nonNegativeNumber(a.score));
  const fragment = document.createDocumentFragment();
  if (articles.length) {
    for (const article of articles) fragment.append(articleCard(article));
  } else {
    const empty = createElement("div", "empty-state");
    const noData = !state.result.articles.length;
    empty.append(createElement("h3", "", noData ? "No hay noticias en este lote" : state.activeTab === "filtered" ? "Ninguna noticia se ha filtrado" : "No hay coincidencias por ahora"),
      createElement("p", "", noData ? "Revisa el estado de las fuentes, selecciona otras o vuelve a consultar más tarde." : state.activeTab === "filtered" ? "Abre la pestaña «Selección» para revisar las noticias incluidas." : "Prueba intereses más amplios, reduce las exclusiones o elige el perfil de todos los temas."));
    fragment.append(empty);
  }
  getElement("article-list").replaceChildren(fragment);
}

function selectTab(tab, focus = false) {
  state.activeTab = tab;
  for (const button of getElement("article-tabs").querySelectorAll("[role=tab]")) {
    const selected = button.dataset.tab === tab;
    button.setAttribute("aria-selected", String(selected));
    button.tabIndex = selected ? 0 : -1;
    if (selected && focus) button.focus();
  }
  getElement("article-list").setAttribute("aria-labelledby", `tab-${tab}`);
  renderArticles();
}

function renderSchedule(data) {
  const schedule = data.schedule;
  getElement("schedule-digest").textContent = schedule.digest_time || data.preferences?.digest_time || "—";
  getElement("schedule-zone").textContent = `${schedule.timezone || data.preferences?.timezone || ""} · ${data.dataset?.date || state.info?.date || "Prueba del lote actual"}`;
  getElement("pending-count").textContent = formatNumber(data.stats.totals.pending);
  getElement("sent-count").textContent = formatNumber(data.stats.totals.sent);
  let kind = schedule.status || "preview";
  let label;
  let description;
  if (schedule.simulated && kind === "sent") {
    label = "Resumen preparado en la simulación";
    description = `${nonNegativeNumber(schedule.delivered_articles)} artículos incluidos. No se ha enviado ningún mensaje real.`;
  } else if (schedule.simulated && kind === "empty") {
    label = "No habría noticias para enviar";
    description = "La prueba no genera un resumen vacío. Puedes ajustar los intereses y repetirla.";
  } else if (schedule.simulated && kind === "waiting") {
    label = "Todavía no sería la hora";
    description = `Faltan ${nonNegativeNumber(schedule.minutes_until)} minutos en el reloj simulado.`;
  } else {
    kind = "preview";
    label = schedule.due ? "La hora elegida ya se ha alcanzado" : "Esperando en la simulación";
    description = schedule.due ? "Pulsa «Simular comprobación» para preparar un ejemplo de resumen."
      : `Faltan ${nonNegativeNumber(schedule.minutes_until)} minutos. Puedes adelantar el reloj de la prueba.`;
  }
  getElement("schedule-state").dataset.kind = kind;
  getElement("schedule-state-label").textContent = label;
  getElement("schedule-state-description").textContent = description;
}

function renderPreview(html) {
  // Se analiza en un fragmento inerte y se reconstruyen sólo texto, b, br y
  // enlaces HTTP(S) seguros. No se trasladan atributos ni recursos del RSS.
  const template = document.createElement("template");
  template.innerHTML = String(html);
  const fragment = document.createDocumentFragment();
  const blocked = new Set(["SCRIPT", "STYLE", "IFRAME", "OBJECT", "EMBED", "IMG", "SVG", "MATH", "LINK", "META"]);
  function appendSafe(source, parent) {
    if (source.nodeType === Node.TEXT_NODE) {
      parent.append(document.createTextNode(source.nodeValue || ""));
    } else if (source.nodeType === Node.ELEMENT_NODE && !blocked.has(source.tagName)) {
      let destination = parent;
      if (source.tagName === "B" || source.tagName === "STRONG") {
        destination = createElement("b");
        parent.append(destination);
      } else if (source.tagName === "BR") {
        parent.append(document.createElement("br"));
        return;
      } else if (source.tagName === "A") {
        const url = safeUrl(source.getAttribute("href"));
        if (url) {
          destination = createElement("a");
          destination.href = url;
          destination.target = "_blank";
          destination.rel = "noopener noreferrer";
          destination.title = "Abrir el artículo original en otra pestaña";
          parent.append(destination);
        }
      }
      for (const child of source.childNodes) appendSafe(child, destination);
    }
  }
  for (const child of template.content.childNodes) appendSafe(child, fragment);
  if (!fragment.textContent.trim()) fragment.append(createElement("p", "", "No hay noticias para mostrar en la vista previa."));
  getElement("digest-preview").replaceChildren(fragment);
}

form.addEventListener("submit", (event) => { event.preventDefault(); calculate(false, true); });
for (const [key, element] of Object.entries(fields)) {
  element.addEventListener("input", () => queueEvaluation(key === "keywords" || key === "excluded" ? 400 : 350));
  if (element.tagName === "TEXTAREA") {
    element.addEventListener("compositionstart", () => { state.composing = true; queueEvaluation(); });
    element.addEventListener("compositionend", () => { state.composing = false; queueEvaluation(); });
  }
}
getElement("refresh-button").addEventListener("click", () => fetchSources(true));
getElement("simulate-button").addEventListener("click", () => calculate(true, true));
getElement("advance-button").addEventListener("click", () => { fields.clock_time.value = fields.digest_time.value; calculate(true, true); });
getElement("retry-button").addEventListener("click", () => state.info ? fetchSources(false) : initialize());
getElement("article-tabs").addEventListener("click", (event) => {
  const button = event.target.closest("[role=tab]");
  if (button) selectTab(button.dataset.tab);
});
getElement("article-tabs").addEventListener("keydown", (event) => {
  const tabs = ["accepted", "filtered", "all"];
  const current = tabs.indexOf(state.activeTab);
  let next;
  if (event.key === "ArrowRight") next = (current + 1) % tabs.length;
  else if (event.key === "ArrowLeft") next = (current + tabs.length - 1) % tabs.length;
  else if (event.key === "Home") next = 0;
  else if (event.key === "End") next = tabs.length - 1;
  else return;
  event.preventDefault();
  selectTab(tabs[next], true);
});
window.addEventListener("pagehide", () => {
  stopPendingEvaluation();
  state.fetchSequence += 1;
  if (state.controller) state.controller.abort();
});
window.setInterval(updateControls, 1000);
initialize();
