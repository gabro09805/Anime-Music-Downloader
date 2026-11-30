"use strict";

const form = document.querySelector("#search-form");
const searchButton = document.querySelector("#search-button");
const downloadButton = document.querySelector("#download");
const downloadStopButton = document.querySelector("#download-stop");
const selectAll = document.querySelector("#select-all");
const results = document.querySelector("#results");
const count = document.querySelector("#count");
const status = document.querySelector("#status");
const errors = document.querySelector("#errors");
const header = document.querySelector("#result-header");
const collator = new Intl.Collator("it", {numeric: true, sensitivity: "base"});
const optionsDialog = document.querySelector("#options-dialog");
const optionsButton = document.querySelector("#options-button");
const optionsForm = document.querySelector("#options-form");
const outputFormat = document.querySelector("#output-format");
const filenameTemplate = document.querySelector("#filename-template");
const animeLanguage = document.querySelector("#anime-language");
const titleTag = document.querySelector("#title-tag");
const coverArt = document.querySelector("#cover-art");
const optionsError = document.querySelector("#options-error");
const saveOptions = document.querySelector("#save-options");
const cancelOptions = document.querySelector("#cancel-options");
const storageKey = "animeMusicOutputOptions";
let options = {format: "mp3", template: "{Artist} - {Song Name}", language: "EN", titleTag: "song", cover: true};
let busy = false;
// Funzioni chiamate a ogni cambio di stato occupato (usate anche dalla scheda anison.online).
const busyListeners = [];
let sortColumn = null;
let sortAscending = true;

// Opzioni e colonne sono salvate sul server (cartella /config) e incluse
// nella pagina, così valgono in ogni browser. I valori rimasti nel browser dalle versioni precedenti
// vengono usati finché il server non ne ha e poi trasferiti sul server.
const savedSettings = (() => {
  try {
    const value = JSON.parse(document.querySelector("#saved-settings").textContent);
    return value && typeof value === "object" && !Array.isArray(value) ? value : {};
  } catch {
    return {};
  }
})();

function savedSetting(key, legacyKey) {
  if (savedSettings[key] !== undefined) return {value: savedSettings[key], legacy: false};
  const raw = localStorage.getItem(legacyKey);
  return {value: raw === null ? null : JSON.parse(raw), legacy: raw !== null};
}

function saveSetting(key, value, extra = {}) {
  return post("/api/settings", {key, value, ...extra});
}

function migrateSetting(key, legacyKey, value) {
  saveSetting(key, value).then(() => {
    try { localStorage.removeItem(legacyKey); } catch { /* il valore resta anche nel browser */ }
  }, () => { /* si riprova al prossimo caricamento */ });
}

const columns = [
  {key:"info", label:"Info", action:true, visible:true},
  {key:"row", label:"Row Number", value:(s, i) => i + 1},
  {key:"annId", label:"ANN ID", value:s => s.details.annId},
  {key:"annSongId", label:"ANN Song ID", value:s => s.id},
  {key:"amqSongId", label:"AMQ Song ID", value:s => s.details.amqSongId},
  {key:"lists", label:"Anime Lists", action:true},
  {key:"season", label:"Season", value:s => s.season, visible:true},
  {key:"year", label:"Anno", value:s => s.year, visible:true},
  {key:"animeType", label:"Anime Type", value:s => s.details.animeType},
  {key:"anime", label:"Anime", value:s => animeName(s), visible:true},
  {key:"broadcast", label:"Broadcast", value:s => broadcast(s.details)},
  {key:"type", label:"Song Type", value:s => s.type, visible:true},
  {key:"performance", label:"Performance", value:s => s.details.songCategory},
  {key:"title", label:"Song Name", value:s => s.title, visible:true},
  {key:"artist", label:"Artist", value:s => s.artist, visible:true},
  {key:"composer", label:"Composer", value:s => s.details.songComposer},
  {key:"arranger", label:"Arranger", value:s => s.details.songArranger},
  {key:"difficulty", label:"Difficulty", value:s => s.details.songDifficulty},
  {key:"length", label:"Length", value:s => s.details.songLength},
  {key:"links", label:"Song Links", action:true},
  {key:"source", label:"Sorgente", value:s => s.source || "Non disponibile", visible:true},
  {key:"play", label:"Play Audio", action:true}
];
const columnsKey = "animeMusicColumns";
const columnOrderKey = "animeMusicColumnOrder";
let visibleColumns = new Set(columns.filter(column => column.visible).map(column => column.key));
let songsByRow = new WeakMap();
try {
  const {value: parsed, legacy} = savedSetting("columns", columnsKey);
  if (parsed !== null) {
    if (!Array.isArray(parsed) || parsed.some(key => typeof key !== "string" || !columns.some(c => c.key === key))) {
      throw new Error("Elenco colonne non valido.");
    }
    visibleColumns = new Set(parsed);
    if (legacy) migrateSetting("columns", columnsKey, parsed);
  }
} catch (error) {
  errors.textContent = `Impossibile leggere le colonne salvate: ${error.message}`;
}
try {
  const {value: order, legacy} = savedSetting("columnOrder", columnOrderKey);
  if (order !== null) {
    if (!Array.isArray(order) || order.some(key => typeof key !== "string") || new Set(order).size !== order.length) {
      throw new Error("Ordine delle colonne non valido.");
    }
    const byKey = new Map(columns.map(column => [column.key, column]));
    const restored = order.map(key => byKey.get(key)).filter(Boolean);
    const included = new Set(restored.map(column => column.key));
    columns.splice(0, columns.length, ...restored, ...columns.filter(column => !included.has(column.key)));
    if (legacy) migrateSetting("columnOrder", columnOrderKey, order);
  }
} catch (error) {
  errors.textContent = `Impossibile leggere l'ordine delle colonne: ${error.message}`;
}

function animeName(song) {
  const data = song.details;
  return options.language === "JP" ? data.animeJPName || data.animeENName || "" : data.animeENName || data.animeJPName || "";
}

function broadcast(song) {
  return song.isDub && song.isRebroadcast ? "Dub/Rebroadcast" : song.isDub ? "Dub" : song.isRebroadcast ? "Rebroadcast" : "Normal";
}

function mediaUrl(value) {
  if (typeof value !== "string" || !value.trim()) return "";
  const clean = value.trim();
  if (/^https:\/\//i.test(clean)) {
    try {
      const url = new URL(clean);
      return url.protocol === "https:" && !url.username && !url.password ? url.href : "";
    } catch { return ""; }
  }
  if (clean.includes("..") || /[\/\\]/.test(clean) || clean.includes(":")) return "";
  return `https://eudist.animemusicquiz.com/${encodeURIComponent(clean)}`;
}

function addLink(container, label, url) {
  if (!url) return;
  const link = document.createElement("a");
  link.textContent = label;
  link.href = url;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  container.append(link, document.createTextNode(" "));
}

function listLinks(container, song) {
  const ids = song.details.linked_ids || {};
  const sites = [
    ["ANN", song.details.annId, "https://www.animenewsnetwork.com/encyclopedia/anime.php?id="],
    ["MAL", ids.myanimelist, "https://myanimelist.net/anime/"],
    ["AniDB", ids.anidb, "https://anidb.net/anime/"],
    ["AniList", ids.anilist, "https://anilist.co/anime/"],
    ["Kitsu", ids.kitsu, "https://kitsu.app/anime/"]
  ];
  for (const [label, id, base] of sites) if (Number.isSafeInteger(id) && id > 0) addLink(container, label, base + id);
}

function mediaLinks(container, song) {
  for (const [label, field] of [["720p", "HQ"], ["480p", "MQ"], ["Audio", "audio"]]) {
    addLink(container, label, mediaUrl(song.details[field]));
  }
}

function creditText(person) {
  if (!person || typeof person !== "object") return "";
  const names = Array.isArray(person.names) ? person.names.filter(name => typeof name === "string").join(" / ") : "";
  const groups = Array.isArray(person.groups) ? person.groups.map(creditText).filter(Boolean).join(", ") : "";
  const members = Array.isArray(person.members) ? person.members.map(creditText).filter(Boolean).join(", ") : "";
  return [names, groups && `Gruppi: ${groups}`, members && `Membri: ${members}`].filter(Boolean).join(" — ");
}

function actionButton(label, callback) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "row-action";
  button.textContent = label;
  button.addEventListener("click", callback);
  return button;
}

function playSong(song) {
  const url = mediaUrl(song.details.audio || song.details.MQ || song.details.HQ);
  if (!url) { errors.textContent = "Nessun file riproducibile disponibile."; return; }
  const player = document.querySelector("#audio-player");
  player.hidden = false;
  player.src = url;
  player.play().catch(error => { errors.textContent = `Riproduzione non riuscita: ${error.message}`; });
}

function showInfo(song) {
  const data = song.details;
  document.querySelector("#info-title").textContent = song.title || "Dettagli traccia";
  const content = document.querySelector("#info-content");
  content.replaceChildren();
  const groups = [
    ["Anime", [["English", data.animeENName], ["Japanese", data.animeJPName],
      ["Alt Title", Array.isArray(data.animeAltName) ? data.animeAltName.join(", ") : ""],
      ["Season", song.season], ["Type", data.animeType], ["Category", data.animeCategory], ["ANN ID", data.annId]]],
    ["Song", [["Song Type", song.type], ["Artist", song.artist], ["Composer", data.songComposer],
      ["Arranger", data.songArranger], ["Difficulty", data.songDifficulty], ["Broadcast", broadcast(data)],
      ["Performance", data.songCategory], ["ANN Song ID", song.id], ["AMQ Song ID", data.amqSongId], ["Length (s)", data.songLength]]]
  ];
  for (const [title, fields] of groups) {
    const group = document.createElement("div"); group.className = "info-group";
    const heading = document.createElement("h3"); heading.textContent = title; group.appendChild(heading);
    const list = document.createElement("dl"); group.appendChild(list);
    for (const [label, value] of fields) {
      const dt = document.createElement("dt"); dt.textContent = label;
      const dd = document.createElement("dd"); dd.textContent = value === null || value === undefined || value === "" ? "—" : String(value);
      list.append(dt, dd);
    }
    content.appendChild(group);
  }
  for (const [title, build] of [["Anime Lists", listLinks], ["Links", mediaLinks]]) {
    const group = document.createElement("div"); group.className = "info-group";
    const heading = document.createElement("h3"); heading.textContent = title;
    const links = document.createElement("p"); build(links, song);
    if (!links.hasChildNodes()) links.textContent = "—";
    group.append(heading, links);
    content.appendChild(group);
  }
  for (const [title, key] of [["Artists", "artists"], ["Composers", "composers"], ["Arrangers", "arrangers"]]) {
    const group = document.createElement("div"); group.className = "info-group";
    const heading = document.createElement("h3"); heading.textContent = title;
    const text = document.createElement("p");
    text.textContent = Array.isArray(data[key]) ? data[key].map(creditText).filter(Boolean).join("; ") || "—" : "—";
    group.append(heading, text);
    content.appendChild(group);
  }
  document.querySelector("#info-dialog").showModal();
}
document.querySelector("#close-info").addEventListener("click", () => document.querySelector("#info-dialog").close());
document.querySelector("#audio-player").addEventListener("error", () => {
  errors.textContent = "Impossibile riprodurre il file audio nel browser.";
});

function buildRow(song, index) {
  const row = document.createElement("tr");
  songsByRow.set(row, song);
  const td = document.createElement("td");
  const checkbox = document.createElement("input");
  checkbox.type = "checkbox"; checkbox.value = song.id;
  checkbox.dataset.available = String(Number.isSafeInteger(song.id) && song.id > 0 && Boolean(song.source));
  checkbox.dataset.title = song.title || "Senza titolo";
  checkbox.dataset.rowNumber = String(index + 1);
  checkbox.disabled = true;
  checkbox.setAttribute("aria-label", `Seleziona ${checkbox.dataset.title}`);
  checkbox.addEventListener("change", updateSelection);
  td.appendChild(checkbox); row.appendChild(td);
  for (const column of columns) {
    const item = document.createElement("td");
    item.hidden = !visibleColumns.has(column.key);
    item.dataset.columnKey = column.key;
    if (column.value) {
      const value = column.value(song, index);
      item.dataset.sortValue = value === null || value === undefined ? "" : String(value);
      item.textContent = item.dataset.sortValue || "—";
    } else if (column.key === "info") item.appendChild(actionButton("Info", () => showInfo(song)));
    else if (column.key === "play") {
      if (song.source) item.appendChild(actionButton("▶", () => playSong(song)));
      else item.textContent = "—";
    } else {
      if (column.key === "lists") listLinks(item, song);
      if (column.key === "links") mediaLinks(item, song);
      if (!item.hasChildNodes()) item.textContent = "—";
    }
    row.appendChild(item);
  }
  return row;
}

function updateAnimeNames() {
  for (const row of results.rows) {
    const item = row.querySelector('[data-column-key="anime"]');
    const name = animeName(songsByRow.get(row));
    item.dataset.sortValue = name; item.textContent = name || "—";
  }
  if (sortColumn === "anime") resetSort();
}

function applyColumns() {
  for (const [index, column] of columns.entries()) {
    header.cells[index + 1].hidden = !visibleColumns.has(column.key);
    for (const row of results.rows) row.cells[index + 1].hidden = !visibleColumns.has(column.key);
  }
  document.querySelector("#columns-button").textContent = `Colonne (${visibleColumns.size}/${columns.length})`;
}

const columnOptions = document.querySelector("#column-options");
const columnOrderError = document.querySelector("#column-order-error");
const columnHeaders = new Map();
const columnControls = new Map();

function moveColumn(key, direction) {
  const index = columns.findIndex(column => column.key === key);
  const target = index + direction;
  if (target < 0 || target >= columns.length) return;
  const next = [...columns];
  [next[index], next[target]] = [next[target], next[index]];
  columnOrderError.textContent = "";
  saveSetting("columnOrder", next.map(column => column.key)).catch(error => {
    columnOrderError.textContent = `Impossibile salvare l'ordine delle colonne: ${error.message}`;
  });
  columns.splice(0, columns.length, ...next);
  for (const column of columns) {
    header.appendChild(columnHeaders.get(column.key));
    columnOptions.appendChild(columnControls.get(column.key).row);
  }
  for (const row of results.rows) {
    const cells = new Map([...row.cells].slice(1).map(item => [item.dataset.columnKey, item]));
    for (const column of columns) row.appendChild(cells.get(column.key));
  }
  updateMoveButtons();
  applyColumns();
  const controls = columnControls.get(key);
  const button = direction < 0 ? controls.up : controls.down;
  (button.disabled ? (direction < 0 ? controls.down : controls.up) : button).focus();
}

function updateMoveButtons() {
  columns.forEach((column, index) => {
    const controls = columnControls.get(column.key);
    controls.up.disabled = index === 0;
    controls.down.disabled = index === columns.length - 1;
  });
}

for (const column of columns) {
  const th = document.createElement("th");
  if (column.value) {
    const button = actionButton(column.label, () => sortResults(column.key));
    button.className = "sort"; button.dataset.column = column.key; th.appendChild(button);
  } else th.textContent = column.label;
  header.appendChild(th);
  columnHeaders.set(column.key, th);
  const row = document.createElement("div"); row.className = "column-option";
  const label = document.createElement("label");
  const checkbox = document.createElement("input"); checkbox.type = "checkbox"; checkbox.checked = visibleColumns.has(column.key);
  checkbox.addEventListener("change", () => {
    const next = new Set(visibleColumns);
    if (checkbox.checked) next.add(column.key); else next.delete(column.key);
    visibleColumns = next;
    applyColumns();
    saveSetting("columns", [...next]).catch(error => {
      errors.textContent = `Impossibile salvare le colonne: ${error.message}`;
    });
  });
  label.append(checkbox, document.createTextNode(column.label));
  const up = actionButton("↑", () => moveColumn(column.key, -1));
  const down = actionButton("↓", () => moveColumn(column.key, 1));
  up.setAttribute("aria-label", `Sposta ${column.label} verso l'alto`);
  down.setAttribute("aria-label", `Sposta ${column.label} verso il basso`);
  row.append(label, up, down);
  columnOptions.appendChild(row);
  columnControls.set(column.key, {row, up, down});
}
updateMoveButtons();
applyColumns();
document.querySelector("#columns-button").addEventListener("click", () => document.querySelector("#columns-dialog").showModal());
document.querySelector("#close-columns").addEventListener("click", () => document.querySelector("#columns-dialog").close());

const advanced = document.querySelector("#advanced");
document.querySelector("#advanced-button").addEventListener("click", event => {
  advanced.hidden = !advanced.hidden;
  event.currentTarget.setAttribute("aria-expanded", String(!advanced.hidden));
  event.currentTarget.textContent = advanced.hidden ? "Ricerca avanzata" : "Ricerca semplice";
});
advanced.addEventListener("keydown", event => {
  if (event.key === "Enter" && event.target.tagName === "INPUT" && event.target.type !== "checkbox") {
    event.preventDefault();
    form.requestSubmit();
  }
});
const fieldContainer = document.querySelector("#advanced-fields");
for (const name of ["Anime", "Titolo", "Artista", "Compositore"]) {
  const label = document.createElement("label"); label.textContent = name;
  const input = document.createElement("input"); input.type = "search"; input.maxLength = 500; input.dataset.field = name;
  const select = document.createElement("select"); select.dataset.match = name;
  for (const [value, text] of [["partial","Partial Match"], ["exact","Exact Match"], ["partial_case","Partial + Case"], ["exact_case","Exact + Case"]]) {
    const option = document.createElement("option"); option.value = value; option.textContent = text; select.appendChild(option);
  }
  label.append(input, select); fieldContainer.appendChild(label);
}
const filterDefs = [
  ["song_types", "Song Type", [["opening","OP"],["ending","ED"],["insert","INS"]]],
  ["broadcasts", "Broadcast", [["normal","Normal"],["dub","Dubs"],["rebroadcast","Rebroadcasts"]]],
  ["song_categories", "Performance", [["standard","Standard"],["character","Character"],["chanting","Chanting"],["instrumental","Instrumental"]]],
  ["anime_types", "Anime Type", [["tv","TV"],["movie","Movie"],["ova","OVA"],["ona","ONA"],["special","Special"],["other","Other"]]]
];
for (const [group, title, values] of filterDefs) {
  const fieldset = document.createElement("fieldset");
  const legend = document.createElement("legend"); legend.textContent = title; fieldset.appendChild(legend);
  for (const [value, text] of values) {
    const label = document.createElement("label");
    const input = document.createElement("input"); input.type = "checkbox"; input.checked = true; input.value = value; input.dataset.filter = group;
    label.append(input, document.createTextNode(text)); fieldset.appendChild(label);
  }
  document.querySelector("#filter-groups").appendChild(fieldset);
}
function searchPayload() {
  if (advanced.hidden) return {query: document.querySelector("#query").value, category: document.querySelector("#category").value};
  const fields = {};
  for (const input of fieldContainer.querySelectorAll("input")) {
    fields[input.dataset.field] = {text: input.value, mode: fieldContainer.querySelector(`select[data-match="${input.dataset.field}"]`).value};
  }
  const filters = {};
  for (const [group] of filterDefs) {
    filters[group] = [...document.querySelectorAll(`input[data-filter="${group}"]:checked`)].map(input => input.value);
  }
  if (filters.song_categories.includes("standard")) filters.song_categories.push("other");
  filters.season = document.querySelector("#season-range").value;
  filters.difficulty = document.querySelector("#difficulty-range").value;
  const maxOther = document.querySelector("#max-other");
  const groupSize = document.querySelector("#group-size");
  if (!maxOther.value || !maxOther.validity.valid || !groupSize.value || !groupSize.validity.valid) {
    throw new Error("Il numero di artisti e membri deve essere un intero tra 0 e 99.");
  }
  return {advanced: {fields, filters, and_logic: document.querySelector("#and-logic").checked,
    arrangement: document.querySelector("#arrangement").checked, include_no_links: document.querySelector("#include-no-links").checked,
    ignore_duplicate: document.querySelector("#ignore-duplicate").checked,
    max_other_artist: Number(maxOther.value), group_granularity: Number(groupSize.value)}};
}

try {
  const {value: parsed, legacy} = savedSetting("options", storageKey);
  if (parsed !== null) {
    // Il vecchio formato "originale" non esiste più: equivale a MP3, che non riconverte un MP3 di origine.
    if (parsed && parsed.format === "originale") parsed.format = "mp3";
    if (!parsed || typeof parsed.format !== "string" || typeof parsed.template !== "string" ||
        !["mp3", "aac"].includes(parsed.format)) {
      throw new Error("Impostazioni salvate non valide.");
    }
    options = {format: parsed.format, template: parsed.template, language: parsed.language === "JP" ? "JP" : "EN",
               titleTag: parsed.titleTag === "anime-song" ? "anime-song" : "song", cover: parsed.cover !== false};
    if (legacy) migrateSetting("options", storageKey, options);
  }
} catch (error) {
  errors.textContent = `Impossibile leggere le opzioni salvate; vengono usate quelle predefinite: ${error.message}`;
}

function openOptions() {
  outputFormat.value = options.format;
  filenameTemplate.value = options.template;
  animeLanguage.value = options.language;
  titleTag.value = options.titleTag;
  coverArt.checked = options.cover;
  optionsError.textContent = "";
  optionsDialog.showModal();
}
optionsButton.addEventListener("click", openOptions);

cancelOptions.addEventListener("click", () => optionsDialog.close());
optionsDialog.addEventListener("cancel", event => {
  if (saveOptions.disabled) event.preventDefault();
});
optionsForm.addEventListener("submit", async event => {
  event.preventDefault();
  const next = {format: outputFormat.value, template: filenameTemplate.value, language: animeLanguage.value,
                titleTag: titleTag.value, cover: coverArt.checked};
  saveOptions.disabled = true;
  cancelOptions.disabled = true;
  optionsError.textContent = "";
  try {
    await saveSetting("options", next);
    options = next;
    updateAnimeNames();
    optionsDialog.close();
  } catch (error) {
    optionsError.textContent = `Impossibile salvare le opzioni: ${error.message}`;
  } finally {
    saveOptions.disabled = false;
    cancelOptions.disabled = false;
  }
});

function resetSort() {
  sortColumn = null;
  sortAscending = true;
  header.querySelectorAll(".sort").forEach(button => button.parentElement.removeAttribute("aria-sort"));
}

function sortResults(column) {
  sortAscending = sortColumn === column ? !sortAscending : true;
  sortColumn = column;
  header.querySelectorAll(".sort").forEach(button => {
    if (button.dataset.column === column) {
      button.parentElement.setAttribute("aria-sort", sortAscending ? "ascending" : "descending");
    } else {
      button.parentElement.removeAttribute("aria-sort");
    }
  });
  const index = columns.findIndex(item => item.key === column) + 1;
  const rows = [...results.rows];
  rows.sort((a, b) => {
    const left = a.cells[index].dataset.sortValue;
    const right = b.cells[index].dataset.sortValue;
    if (!left || !right) return left ? -1 : right ? 1 : 0;
    return collator.compare(left, right) * (sortAscending ? 1 : -1);
  });
  results.append(...rows);
}

function choices() {
  return [...results.querySelectorAll('input[type="checkbox"]:not(:disabled)')];
}

function updateSelection() {
  const boxes = choices();
  const selected = boxes.filter(box => box.checked).length;
  selectAll.checked = boxes.length > 0 && selected === boxes.length;
  selectAll.indeterminate = selected > 0 && selected < boxes.length;
  downloadButton.disabled = busy || selected === 0;
  downloadButton.textContent = selected ? `Scarica selezionati (${selected})` : "Scarica selezionati";
}

function setBusy(value) {
  busy = value;
  searchButton.disabled = value;
  optionsButton.disabled = value;
  selectAll.disabled = value;
  document.querySelector("#history-clear").disabled = value;
  busyListeners.forEach(listener => listener(value));
  results.querySelectorAll('input[type="checkbox"]').forEach(box => {
    box.disabled = value || box.dataset.available !== "true";
  });
  updateSelection();
}

document.getElementById("logout-button").addEventListener("click", async () => {
  try {
    await post("/api/logout", {});
  } finally {
    location.replace("/login");
  }
});

async function post(path, body) {
  const response = await fetch(path, {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(body)
  });
  const data = await response.json();
  if (response.status === 401 && data.code === "accesso_richiesto") {
    // Accesso scaduto o revocato: si torna alla pagina di login.
    location.replace("/login");
  }
  if (!response.ok) {
    const error = new Error(data.error || `Errore HTTP ${response.status}`);
    error.code = data.code;
    throw error;
  }
  return data;
}

function cell(row, value) {
  const td = document.createElement("td");
  td.dataset.sortValue = value || "";
  td.textContent = value || "—";
  row.appendChild(td);
}

form.addEventListener("submit", async event => {
  event.preventDefault();
  if (busy) return;
  setBusy(true);
  status.textContent = "Ricerca in corso...";
  errors.textContent = "";
  try {
    const data = await post("/api/search", {
      ...searchPayload()
    });
    results.replaceChildren();
    resetSort();
    data.songs.forEach((song, index) => results.appendChild(buildRow(song, index)));
    count.textContent = `${data.songs.length} risultati`;
    status.textContent = data.songs.length ? "Seleziona le tracce da scaricare." : "Nessun risultato trovato.";
  } catch (error) {
    status.textContent = "Ricerca non riuscita.";
    errors.textContent = error.message;
  } finally {
    setBusy(false);
  }
});

selectAll.addEventListener("change", () => {
  choices().forEach(box => { box.checked = selectAll.checked; });
  updateSelection();
});

// Impostato da «Ferma download»: la coda si interrompe dopo il brano in corso.
let downloadStopRequested = false;

downloadStopButton.addEventListener("click", () => {
  downloadStopRequested = true;
  downloadStopButton.disabled = true;
  status.textContent = "Interruzione dei download dopo il brano in corso...";
});

downloadButton.addEventListener("click", async () => {
  if (busy) return;
  const selected = choices().filter(box => box.checked);
  setBusy(true);
  errors.textContent = "";
  downloadStopRequested = false;
  downloadStopButton.disabled = false;
  downloadStopButton.hidden = false;
  const failures = [];
  let completed = 0;
  let skipped = 0;
  let processed = 0;
  for (const [index, box] of selected.entries()) {
    if (downloadStopRequested) break;
    const label = `Download ${index + 1}/${selected.length}: ${box.dataset.title}`;
    const started = Date.now();
    status.textContent = label;
    // Le tracce video vanno scaricate per intero e convertite: mostra che il lavoro è ancora in corso.
    const timer = setInterval(() => {
      status.textContent = `${label} (${Math.round((Date.now() - started) / 1000)} s)`;
    }, 1000);
    try {
      const result = await post("/api/download", {id: Number(box.value), row_number: Number(box.dataset.rowNumber), ...options});
      box.checked = false;
      if (result.status === "saltato") skipped++; else completed++;
    } catch (error) {
      failures.push(`${box.dataset.title}: ${error.message}`);
    } finally {
      clearInterval(timer);
    }
    processed++;
    await loadHistory();
  }
  downloadStopButton.hidden = true;
  const stopped = processed < selected.length;
  status.textContent = `${stopped ? "Download interrotti" : "Download terminati"}: ${completed} scaricati, ` +
    `${skipped} saltati perché già presenti, ${failures.length} non riusciti (su ${selected.length}` +
    `${stopped ? `; ${selected.length - processed} non scaricati, ancora selezionati` : ""}). Dettagli nella cronologia.`;
  errors.textContent = failures.join("\n");
  setBusy(false);
});

const historyDialog = document.querySelector("#history-dialog");
const historyBody = document.querySelector("#history");
const historySummary = document.querySelector("#history-summary");
const historyError = document.querySelector("#history-error");
const historyFilter = document.querySelector("#history-filter");
const historyClear = document.querySelector("#history-clear");
const statusLabels = {"scaricato": "Scaricato", "saltato": "Saltato", "non riuscito": "Non riuscito"};
const dateFormat = new Intl.DateTimeFormat("it", {dateStyle: "short", timeStyle: "medium"});
let historyEntries = [];

function renderHistory() {
  const filter = historyFilter.value;
  const shown = historyEntries.filter(entry => !filter || entry.status === filter);
  historyBody.replaceChildren(...shown.map(entry => {
    const row = document.createElement("tr");
    const date = new Date(entry.time);
    cell(row, Number.isNaN(date.getTime()) ? entry.time : dateFormat.format(date));
    const result = document.createElement("td");
    const badge = document.createElement("span");
    badge.className = `badge badge-${String(entry.status).replace(/\s+/g, "-")}`;
    badge.textContent = statusLabels[entry.status] || entry.status || "—";
    result.appendChild(badge);
    row.appendChild(result);
    cell(row, entry.title || (entry.annSongId ? `ANN Song ID ${entry.annSongId}` : ""));
    cell(row, entry.artist);
    cell(row, entry.anime);
    cell(row, [entry.file, entry.message].filter(Boolean).join(" — "));
    return row;
  }));
  const counts = Object.fromEntries(Object.keys(statusLabels).map(key => [key, 0]));
  for (const entry of historyEntries) if (entry.status in counts) counts[entry.status]++;
  historySummary.textContent = historyEntries.length
    ? `${counts["scaricato"]} scaricati, ${counts["saltato"]} saltati, ${counts["non riuscito"]} non riusciti`
    : "Nessun download registrato.";
}

async function loadHistory() {
  try {
    historyEntries = (await post("/api/history", {})).entries;
    historyError.textContent = "";
    renderHistory();
  } catch (error) {
    historyError.textContent = `Impossibile caricare la cronologia: ${error.message}`;
  }
}

function openHistory() {
  loadHistory();
  historyDialog.showModal();
}

for (const button of document.querySelectorAll(".history-button")) button.addEventListener("click", openHistory);
document.querySelector("#history-close").addEventListener("click", () => historyDialog.close());
historyFilter.addEventListener("change", renderHistory);
document.querySelector("#history-refresh").addEventListener("click", loadHistory);
historyClear.addEventListener("click", async () => {
  if (busy) return;
  if (!confirm("Svuotare la cronologia? I file scaricati restano nella cartella e i duplicati verranno comunque riconosciuti dal nome del file.")) return;
  historyClear.disabled = true;
  try {
    await post("/api/history/clear", {});
    await loadHistory();
  } catch (error) {
    historyError.textContent = `Impossibile svuotare la cronologia: ${error.message}`;
  } finally {
    historyClear.disabled = false;
  }
});
loadHistory();
