"use strict";

// Scheda Libreria: i brani della cartella dei download con copertina e metadati. Usa le funzioni
// condivise di app.js (post, setBusy, busy, busyListeners, actionButton, loadHistory, savedSettings, saveSetting).
(() => {
  const $ = selector => document.querySelector(selector);
  const panel = $("#panel-library");
  const form = $("#library-form");
  const queryInput = $("#library-query");
  const filterSelect = $("#library-filter");
  const refreshButton = $("#library-refresh");
  const addAllButton = $("#library-add-all");
  const stopButton = $("#library-stop");
  const editButton = $("#library-edit");
  const tagsDialog = $("#tags-dialog");
  const tagsForm = $("#tags-form");
  const tagsError = $("#tags-error");
  const tagsSave = $("#tags-save");
  const body = $("#library-results");
  const count = $("#library-count");
  const status = $("#library-status");
  const errors = $("#library-errors");
  const collator = new Intl.Collator("it", {numeric: true, sensitivity: "base"});
  const fields = ["title", "artist", "album", "date", "comment", "composer", "genre"];
  // Esiti di /api/library/cover e relativo stile del badge.
  const outcomes = {
    "aggiunta": ["Copertina aggiunta", "trovata"], "già presente": ["Già presente", "trovata"],
    "copertina non trovata": ["Copertina non trovata", "verificare"],
    "traccia non trovata": ["Traccia non trovata", "nessuna"], "errore": ["Non riuscito", "nessuna"]
  };
  let states = [];
  let loaded = false;
  let loading = false;
  let stopRequested = false;
  // La modifica dei metadati va attivata ogni volta con «Abilita modifica metadati» (non viene ricordata).
  let editing = false;
  let editState = null;
  // Colonne che si possono nascondere e riordinare (salvate sul server come quelle della scheda AnisongDB);
  // la colonna Azione resta sempre visibile e in fondo.
  const columns = [
    {key: "cover", label: "Copertina"}, {key: "title", label: "Titolo"}, {key: "artist", label: "Artista"},
    {key: "album", label: "Anime (album)"}, {key: "date", label: "Anno"}, {key: "comment", label: "Commento"},
    {key: "composer", label: "Compositore"}, {key: "genre", label: "Genere"}, {key: "file", label: "File"}
  ];
  const columnKeys = new Set(columns.map(column => column.key));
  let visibleColumns = new Set(columnKeys);
  try {
    const visible = savedSettings.libraryColumns;
    if (visible !== undefined) {
      if (!Array.isArray(visible) || visible.some(key => !columnKeys.has(key))) throw new Error("Elenco colonne non valido.");
      visibleColumns = new Set(visible);
    }
    const order = savedSettings.libraryColumnOrder;
    if (order !== undefined) {
      if (!Array.isArray(order) || order.some(key => typeof key !== "string") || new Set(order).size !== order.length) {
        throw new Error("Ordine delle colonne non valido.");
      }
      const byKey = new Map(columns.map(column => [column.key, column]));
      const restored = order.map(key => byKey.get(key)).filter(Boolean);
      const included = new Set(restored.map(column => column.key));
      columns.splice(0, columns.length, ...restored, ...columns.filter(column => !included.has(column.key)));
    }
  } catch (error) {
    errors.textContent = `Impossibile leggere le colonne salvate della libreria: ${error.message}`;
  }
  const viaText = {cronologia: "riconosciuta dalla cronologia dei download", metadati: "riconosciuta dai metadati",
                   manuale: "scelta a mano"};

  const coverUrl = file => `/library/cover?file=${encodeURIComponent(file)}&v=${Date.now()}`;

  function clippedCell(value) {
    const td = document.createElement("td");
    const span = document.createElement("span");
    span.className = "clip";
    span.textContent = value || "—";
    if (value) span.title = value;
    td.appendChild(span);
    return td;
  }

  // Mette le celle (una per chiave di colonna) nell'ordine scelto, nasconde quelle non visibili e
  // lascia per ultima la cella dell'azione.
  function arrangeCells(row, cells, last) {
    for (const column of columns) {
      const cell = cells.get(column.key);
      cell.hidden = !visibleColumns.has(column.key);
      row.appendChild(cell);
    }
    row.appendChild(last);
  }

  function buildRow(entry) {
    const row = document.createElement("tr");
    const state = {entry, row, outcome: null, buttons: [], cells: new Map()};
    state.coverCell = document.createElement("td");
    state.coverCell.className = "cover-cell";
    state.cells.set("cover", state.coverCell);
    for (const field of fields) state.cells.set(field, clippedCell(entry[field]));
    const file = clippedCell(entry.file);
    state.cells.set("file", file);
    if (entry.error) {
      file.appendChild(document.createElement("br"));
      const warning = document.createElement("span");
      warning.className = "errors";
      warning.textContent = entry.error;
      file.appendChild(warning);
    }
    state.actionCell = document.createElement("td");
    arrangeCells(row, state.cells, state.actionCell);
    renderCover(state);
    renderAction(state);
    return state;
  }

  function renderCover(state) {
    const cell = state.coverCell;
    cell.replaceChildren();
    if (!state.entry.cover) {
      const empty = document.createElement("span");
      empty.className = "cover-missing";
      empty.textContent = "Nessuna";
      cell.appendChild(empty);
      return;
    }
    const url = coverUrl(state.entry.file);
    const link = document.createElement("a");
    link.href = url; link.target = "_blank"; link.rel = "noopener noreferrer";
    link.title = "Apri la copertina a dimensione intera";
    const image = document.createElement("img");
    image.src = url; image.loading = "lazy"; image.alt = `Copertina di ${state.entry.title || state.entry.file}`;
    image.className = "cover-thumb";
    link.appendChild(image);
    cell.appendChild(link);
  }

  function renderAction(state) {
    const cell = state.actionCell;
    cell.replaceChildren();
    const wrap = document.createElement("div");
    wrap.className = "match-cell";
    if (state.outcome) {
      const [text, kind] = outcomes[state.outcome.status] || [state.outcome.status, "attesa"];
      const badge = document.createElement("span");
      badge.className = `badge badge-${kind}`;
      badge.textContent = text;
      const match = state.outcome.match;
      badge.title = [state.outcome.message, match && `Traccia: ${match.title} — ${match.artist} (${match.anime}), ` +
        `${viaText[match.via] || viaText.metadati}`].filter(Boolean).join("\n");
      wrap.appendChild(badge);
    }
    state.buttons = [];
    if (!state.entry.cover) {
      state.buttons.push(actionButton(state.outcome ? "Riprova" : "Aggiungi copertina", () => addSingle(state)));
    }
    // Traccia non riconosciuta o copertina sbagliata: si sceglie a mano la traccia su AnisongDB.
    const search = actionButton("Cerca traccia", () => openSearch(state));
    search.title = "Cerca a mano la traccia su AnisongDB e usa la copertina del suo anime" +
      (state.entry.cover ? " al posto di quella presente" : "");
    state.buttons.push(search);
    if (editing) {
      const edit = actionButton("Modifica", () => openTagsEditor(state));
      edit.title = "Modifica a mano titolo, artista, anime e gli altri metadati del file";
      state.buttons.push(edit);
    }
    for (const button of state.buttons) {
      button.disabled = busy;
      wrap.appendChild(button);
    }
    cell.appendChild(wrap);
  }

  const matchesText = (entry, text) => !text ||
    [entry.title, entry.artist, entry.album, entry.file].some(value => String(value || "").toLowerCase().includes(text));

  // Filtri applicati nascondendo le righe, così le copertine già caricate non vengono richieste di nuovo.
  function applyFilter() {
    const filter = filterSelect.value;
    const text = queryInput.value.trim().toLowerCase();
    let shown = 0;
    for (const state of states) {
      const cover = state.entry.cover;
      const visible = (!filter || (filter === "missing" ? !cover : cover)) && matchesText(state.entry, text);
      state.row.hidden = !visible;
      if (visible) shown++;
    }
    const missing = states.filter(state => !state.entry.cover).length;
    count.textContent = loaded
      ? `${states.length} brani, ${missing} senza copertina${shown !== states.length ? ` · ${shown} mostrati` : ""}`
      : "Elenco non ancora caricato";
    updateButtons();
    fitColumns();
  }

  const pending = () => states.filter(state => !state.row.hidden && !state.entry.cover);

  function updateButtons() {
    const missing = pending().length;
    addAllButton.disabled = busy || missing === 0;
    addAllButton.textContent = missing ? `Aggiungi copertine mancanti (${missing})` : "Aggiungi copertine mancanti";
    refreshButton.disabled = busy || loading;
    editButton.disabled = busy || loading || !loaded;
  }

  async function loadLibrary() {
    if (busy || loading) return;
    loading = true;
    updateButtons();
    errors.textContent = "";
    status.textContent = "Lettura della cartella dei download...";
    try {
      const data = await post("/api/library/list", {});
      const entries = [...data.entries].sort((left, right) => collator.compare(left.file, right.file));
      states = entries.map(buildRow);
      body.replaceChildren(...states.map(state => state.row));
      loaded = true;
      status.textContent = states.length
        ? "Usa «Aggiungi copertina» su un brano oppure «Aggiungi copertine mancanti» per tutti quelli mostrati; " +
          "con «Cerca traccia» scegli a mano la traccia se non viene riconosciuta o la copertina è sbagliata."
        : "La cartella dei download non contiene brani MP3 o AAC.";
    } catch (error) {
      status.textContent = "Lettura della cartella non riuscita.";
      errors.textContent = error.message;
    } finally {
      loading = false;
      applyFilter();
    }
  }

  async function addCover(state) {
    let result;
    try {
      result = await post("/api/library/cover", {file: state.entry.file});
    } catch (error) {
      if (error.code === "ricerca_disattivata") throw error;
      result = {status: "errore", message: error.message, match: null};
    }
    state.outcome = result;
    if (result.status === "aggiunta" || result.status === "già presente") {
      state.entry.cover = true;
      renderCover(state);
    }
    renderAction(state);
    return result;
  }

  async function addSingle(state) {
    if (busy) return;
    setBusy(true);
    errors.textContent = "";
    status.textContent = `Ricerca della copertina per ${state.entry.title || state.entry.file}...`;
    try {
      const result = await addCover(state);
      status.textContent = `${state.entry.title || state.entry.file}: ${result.message}`;
    } catch (error) {
      status.textContent = "Ricerca non riuscita.";
      errors.textContent = error.message;
    } finally {
      setBusy(false);
      applyFilter();
    }
  }

  // Titolo dei metadati senza il nome dell'anime davanti (opzione "Nome anime - Nome brano").
  function songTitle(entry) {
    const title = entry.title || "";
    return entry.album && title.startsWith(`${entry.album} - `) ? title.slice(entry.album.length + 3) : title;
  }

  function openSearch(state) {
    if (busy) return;
    const entry = state.entry;
    const title = songTitle(entry) || entry.file.replace(/\.[^.]+$/, "").split(" - ").pop();
    openTrackSearch({
      description: `File: ${entry.file} — ${entry.title || "senza titolo"} — ${entry.artist || "—"}` +
        `${entry.album ? ` (${entry.album})` : ""}`,
      title, anime: entry.album || "", artist: "", artistHint: entry.artist,
      reference: {title, artist: entry.artist}, currentId: state.outcome?.match?.annSongId,
      unusable: result => result.details?.linked_ids && Object.keys(result.details.linked_ids).length
        ? "" : "Traccia senza collegamenti ai siti dell'anime: non ha una copertina",
      choose: result => chooseTrack(state, result)
    });
  }

  async function chooseTrack(state, result) {
    if (busy) return;
    setBusy(true);
    errors.textContent = "";
    const name = state.entry.title || state.entry.file;
    status.textContent = `Copertina di «${result.anime}» per ${name}...`;
    try {
      const outcome = await post("/api/library/cover", {file: state.entry.file, annSongId: result.id});
      state.outcome = outcome;
      if (outcome.status === "aggiunta") {
        state.entry.cover = true;
        renderCover(state);
      }
      renderAction(state);
      status.textContent = `${name}: ${outcome.message}`;
    } catch (error) {
      status.textContent = "Operazione non riuscita.";
      errors.textContent = error.message;
    } finally {
      setBusy(false);
      applyFilter();
    }
  }

  // --- Scelta e ordine delle colonne ----------------------------------------------------------
  const header = $("#library-header");
  // Il testo delle intestazioni è in uno span per misurarne la larghezza.
  function headerCell(label) {
    const th = document.createElement("th");
    const span = document.createElement("span");
    span.textContent = label;
    th.appendChild(span);
    return th;
  }
  const headerCells = new Map(columns.map(column => [column.key, headerCell(column.label)]));
  const actionHeader = headerCell("Azione");
  const columnsButton = $("#library-columns-button");
  const columnsDialog = $("#library-columns-dialog");
  const columnOptions = $("#library-column-options");
  const columnError = $("#library-column-error");
  const columnControls = new Map();

  function applyColumns() {
    arrangeCells(header, headerCells, actionHeader);
    for (const state of states) arrangeCells(state.row, state.cells, state.actionCell);
    for (const column of columns) columnOptions.appendChild(columnControls.get(column.key).row);
    columns.forEach((column, index) => {
      const controls = columnControls.get(column.key);
      controls.up.disabled = index === 0;
      controls.down.disabled = index === columns.length - 1;
    });
    columnsButton.textContent = `Colonne (${visibleColumns.size}/${columns.length})`;
    fitColumns();
  }

  // Larghezza massima del testo nelle colonne (come fit_column_widths nella GUI desktop): le colonne corte
  // hanno la larghezza che serve, le altre si dividono in parti uguali lo spazio rimasto della tabella,
  // senza scendere sotto 240px (oltre si scorre di lato).
  const table = $("#library-table");
  const minClip = 240;
  function fitColumns() {
    const available = table.parentElement.clientWidth - 4;
    if (available <= 0) return;   // scheda nascosta: si ricalcola quando diventa visibile
    const style = getComputedStyle(actionHeader);
    const padding = parseFloat(style.paddingLeft) + parseFloat(style.paddingRight) + 1;
    const rows = states.filter(state => !state.row.hidden);
    const textWidth = (key, cell) => key === "cover" ? 72 : cell.firstChild.scrollWidth;
    const naturals = columns.filter(column => visibleColumns.has(column.key)).map(column =>
      Math.max(headerCells.get(column.key).firstChild.offsetWidth,
               ...rows.map(state => textWidth(column.key, state.cells.get(column.key)))) + padding);
    // La colonna Azione ha sempre la larghezza dei suoi pulsanti su una riga.
    const action = Math.max(actionHeader.firstChild.offsetWidth, ...rows.map(state => {
      const items = [...state.actionCell.firstChild.children];
      return items.reduce((sum, item) => sum + item.offsetWidth, 0) + 8 * Math.max(items.length - 1, 0);
    })) + padding;
    let remaining = available - action;
    const pending = naturals.sort((left, right) => left - right);
    while (pending.length && pending[0] <= remaining / pending.length) remaining -= pending.shift();
    // Se tutte le colonne entrano per intero il testo non va troncato.
    const share = pending.length ? `${Math.max(minClip, Math.floor(remaining / pending.length - padding))}px` : "none";
    table.style.setProperty("--library-clip", share);
  }
  new ResizeObserver(fitColumns).observe(table.parentElement);

  function saveColumns(key, value) {
    columnError.textContent = "";
    saveSetting(key, value).catch(error => {
      columnError.textContent = `Impossibile salvare le colonne: ${error.message}`;
    });
  }

  function moveColumn(key, direction) {
    const index = columns.findIndex(column => column.key === key);
    const target = index + direction;
    if (target < 0 || target >= columns.length) return;
    [columns[index], columns[target]] = [columns[target], columns[index]];
    saveColumns("libraryColumnOrder", columns.map(column => column.key));
    applyColumns();
    const controls = columnControls.get(key);
    const button = direction < 0 ? controls.up : controls.down;
    (button.disabled ? (direction < 0 ? controls.down : controls.up) : button).focus();
  }

  for (const column of columns) {
    const row = document.createElement("div");
    row.className = "column-option";
    const label = document.createElement("label");
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.checked = visibleColumns.has(column.key);
    checkbox.addEventListener("change", () => {
      if (checkbox.checked) visibleColumns.add(column.key); else visibleColumns.delete(column.key);
      applyColumns();
      saveColumns("libraryColumns", columns.map(item => item.key).filter(key => visibleColumns.has(key)));
    });
    label.append(checkbox, document.createTextNode(column.label));
    const up = actionButton("↑", () => moveColumn(column.key, -1));
    const down = actionButton("↓", () => moveColumn(column.key, 1));
    up.setAttribute("aria-label", `Sposta ${column.label} verso l'alto`);
    down.setAttribute("aria-label", `Sposta ${column.label} verso il basso`);
    row.append(label, up, down);
    columnControls.set(column.key, {row, up, down});
  }
  applyColumns();
  columnsButton.addEventListener("click", () => columnsDialog.showModal());
  $("#library-close-columns").addEventListener("click", () => columnsDialog.close());

  // --- Modifica manuale dei metadati ----------------------------------------------------------
  editButton.addEventListener("click", () => {
    editing = !editing;
    editButton.setAttribute("aria-pressed", String(editing));
    editButton.textContent = editing ? "Disabilita modifica metadati" : "Abilita modifica metadati";
    states.forEach(renderAction);
    status.textContent = editing
      ? "Modifica attiva: premi «Modifica» su un brano per cambiarne i metadati."
      : "Modifica dei metadati disattivata.";
  });

  function openTagsEditor(state) {
    if (busy || !editing) return;
    editState = state;
    $("#tags-file").textContent = `File: ${state.entry.file}`;
    for (const field of fields) $(`#tag-${field}`).value = state.entry[field] || "";
    tagsError.textContent = "";
    tagsSave.disabled = false;
    tagsDialog.showModal();
    $("#tag-title").focus();
  }

  $("#tags-cancel").addEventListener("click", () => tagsDialog.close());

  tagsForm.addEventListener("submit", async event => {
    event.preventDefault();
    const state = editState;
    if (!state || busy) return;
    // Si inviano solo i campi cambiati.
    const tags = {};
    for (const field of fields) {
      const value = $(`#tag-${field}`).value.trim();
      if (value !== (state.entry[field] || "")) tags[field] = value;
    }
    if (!Object.keys(tags).length) { tagsDialog.close(); return; }
    tagsSave.disabled = true;
    tagsError.textContent = "";
    setBusy(true);
    try {
      const data = await post("/api/library/tags", {file: state.entry.file, tags});
      // La riga viene ricostruita con i metadati riletti dal file; l'esito della copertina resta.
      const updated = buildRow(data.entry);
      updated.outcome = state.outcome;
      state.row.replaceWith(updated.row);
      states[states.indexOf(state)] = updated;
      tagsDialog.close();
      status.textContent = `Metadati di ${data.entry.file} salvati.`;
    } catch (error) {
      tagsError.textContent = error.message;
    } finally {
      tagsSave.disabled = false;
      setBusy(false);
      states.forEach(renderAction);
      applyFilter();
    }
  });

  const pause = ms => new Promise(resolve => setTimeout(resolve, ms));

  addAllButton.addEventListener("click", async () => {
    if (busy) return;
    const selected = pending();
    if (!selected.length) return;
    setBusy(true);
    stopRequested = false;
    stopButton.disabled = false;
    stopButton.hidden = false;
    errors.textContent = "";
    const counts = {"aggiunta": 0, "già presente": 0, "copertina non trovata": 0, "traccia non trovata": 0, "errore": 0};
    const failures = [];
    let done = 0;
    for (const [index, state] of selected.entries()) {
      if (index) await pause(1000);   // AnisongDB rifiuta le richieste troppo ravvicinate
      if (stopRequested) break;
      status.textContent = `Copertine ${index + 1}/${selected.length}: ${state.entry.title || state.entry.file}`;
      try {
        const result = await addCover(state);
        counts[result.status in counts ? result.status : "errore"]++;
        if (result.status === "errore") failures.push(`${state.entry.file}: ${result.message}`);
      } catch (error) {
        // AnisongDB ha disattivato la ricerca (partite classificate di AMQ): inutile continuare.
        errors.textContent = error.message;
        break;
      }
      done++;
    }
    stopButton.hidden = true;
    status.textContent = `${done < selected.length ? "Operazione interrotta" : "Operazione terminata"}: ` +
      `${counts["aggiunta"]} copertine aggiunte, ${counts["traccia non trovata"]} brani non riconosciuti su AnisongDB, ` +
      `${counts["copertina non trovata"]} senza copertina disponibile, ${counts["errore"]} non riusciti ` +
      `(su ${done}${done < selected.length ? ` elaborati, ${selected.length - done} non elaborati` : ""}). ` +
      "Passa il mouse sull'esito di un brano per i dettagli.";
    if (failures.length) errors.textContent = failures.join("\n");
    setBusy(false);
    applyFilter();
  });

  stopButton.addEventListener("click", () => {
    stopRequested = true;
    stopButton.disabled = true;
    status.textContent = "Interruzione della ricerca delle copertine dopo il brano in corso...";
  });

  form.addEventListener("submit", event => { event.preventDefault(); loadLibrary(); });
  filterSelect.addEventListener("change", applyFilter);
  queryInput.addEventListener("input", applyFilter);

  busyListeners.push(value => {
    filterSelect.disabled = value;
    for (const state of states) for (const button of state.buttons) button.disabled = value;
    updateButtons();
  });

  // L'elenco viene letto la prima volta che la scheda diventa visibile (anche con la tastiera o al caricamento).
  const loadWhenVisible = () => { if (!panel.hidden && !loaded) loadLibrary(); };
  new MutationObserver(loadWhenVisible).observe(panel, {attributes: true, attributeFilter: ["hidden"]});
  loadWhenVisible();
})();
