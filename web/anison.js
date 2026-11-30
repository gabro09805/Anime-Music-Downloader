"use strict";

// Barra delle schede e scheda anison.online. Usa le funzioni condivise di app.js
// (post, options, openOptions, setBusy, busy, loadHistory, showInfo, mediaUrl, actionButton).
(() => {
  const $ = selector => document.querySelector(selector);
  const tabKey = "animeMusicTab";
  const sourceKey = "animeMusicAnisonSource";

  // --- Schede ---------------------------------------------------------------------------------
  const tabs = [...document.querySelectorAll('.tabs [role="tab"]')];
  function selectTab(tab, focus = false) {
    for (const item of tabs) {
      const active = item === tab;
      item.setAttribute("aria-selected", String(active));
      item.tabIndex = active ? 0 : -1;
      document.getElementById(item.getAttribute("aria-controls")).hidden = !active;
    }
    try { localStorage.setItem(tabKey, tab.id); } catch { /* la scheda scelta non viene ricordata */ }
    if (focus) tab.focus();
    if (tab.id === "tab-anison" && periodSources.has(sourceSelect.value)) loadSeasons();
  }
  tabs.forEach((tab, index) => {
    tab.addEventListener("click", () => selectTab(tab));
    tab.addEventListener("keydown", event => {
      const step = event.key === "ArrowRight" ? 1 : event.key === "ArrowLeft" ? -1 : 0;
      if (!step) return;
      event.preventDefault();
      selectTab(tabs[(index + step + tabs.length) % tabs.length], true);
    });
  });

  // --- Ricerca su anison.online ---------------------------------------------------------------
  const form = $("#anison-form");
  const sourceSelect = $("#anison-source");
  const queryLabel = $("#anison-query-label");
  const queryText = $("#anison-query-text");
  const queryInput = $("#anison-query");
  const seasonLabel = $("#anison-season-label");
  const seasonText = $("#anison-season-text");
  const seasonSelect = $("#anison-season");
  const categoryLabel = $("#anison-category-label");
  const categorySelect = $("#anison-category");
  const topInput = $("#anison-top");
  const topButton = $("#anison-select-top");
  const searchButton = $("#anison-search-button");
  const matchButton = $("#anison-match");
  const downloadButton = $("#anison-download");
  const stopButton = $("#anison-stop");
  const selectAll = $("#anison-select-all");
  const body = $("#anison-results");
  const count = $("#anison-count");
  const status = $("#anison-status");
  const errors = $("#anison-errors");
  const moreButton = $("#anison-more");
  const player = $("#audio-player");
  const queryModes = {
    song: ["Cerca", "Titolo del brano..."],
    anime: ["Cerca", "Titolo dell'anime..."],
    url: ["Link", "https://anison.online/en/anime/..."]
  };
  const rows = new WeakMap();
  // Fonti che usano il selettore del periodo (stagioni e, per la classifica, anche gli anni).
  const periodSources = new Set(["ranking", "season"]);
  const seasonNames = {"Winter": "Inverno", "Spring": "Primavera", "Summer": "Estate", "Autumn": "Autunno",
    "All Seasons": "Tutte le stagioni", "Movie": "Film"};
  let nextUrl = null;
  let seasonsState = "idle";
  let seasonYears = [];

  function updateSource() {
    const source = sourceSelect.value;
    queryLabel.hidden = !(source in queryModes);
    seasonLabel.hidden = !periodSources.has(source);
    categoryLabel.hidden = source !== "ranking";
    seasonText.textContent = source === "ranking" ? "Classifica" : "Stagione";
    if (source in queryModes) [queryText.textContent, queryInput.placeholder] = queryModes[source];
    if (periodSources.has(source)) {
      renderPeriods();
      if (!$("#panel-anison").hidden) loadSeasons();
    }
    try { localStorage.setItem(sourceKey, source); } catch { /* fonte non ricordata */ }
  }

  function periodOption(value, text) {
    const option = document.createElement("option");
    option.value = value; option.textContent = text;
    return option;
  }

  function renderPeriods() {
    if (seasonsState !== "loaded") return;
    const ranking = sourceSelect.value === "ranking";
    const previous = seasonSelect.value;
    const groups = [];
    if (ranking) {
      // Classifiche annuali (tutti i brani dell'anno per visualizzazioni) prima di quelle stagionali.
      const group = document.createElement("optgroup");
      group.label = "Classifiche annuali";
      for (const year of seasonYears) group.appendChild(periodOption(`year:${year.year}`, `Anno ${year.year}`));
      groups.push(group);
    }
    for (const year of seasonYears) {
      const group = document.createElement("optgroup");
      group.label = ranking ? `Stagioni ${year.year}` : year.year;
      for (const season of year.seasons) {
        group.appendChild(periodOption(`season:${season.id}`, `${seasonNames[season.name] || season.name} ${year.year}`));
      }
      groups.push(group);
    }
    seasonSelect.replaceChildren(...groups);
    if ([...seasonSelect.options].some(option => option.value === previous)) seasonSelect.value = previous;
    else {
      // Predefinito: l'ultima stagione dell'anno più recente, cioè quella in corso sul sito.
      const latest = (seasonYears[0]?.seasons || []).filter(season => !["All Seasons", "Movie"].includes(season.name));
      const season = latest[latest.length - 1] || seasonYears[0]?.seasons[0];
      if (season) seasonSelect.value = `season:${season.id}`;
    }
  }

  async function loadSeasons() {
    if (seasonsState !== "idle") return;
    seasonsState = "loading";
    try {
      const data = await post("/api/anison/seasons", {});
      seasonYears = data.years;
      seasonsState = "loaded";
      renderPeriods();
    } catch (error) {
      seasonsState = "idle";
      const option = document.createElement("option");
      option.value = ""; option.textContent = "Stagioni non disponibili";
      seasonSelect.replaceChildren(option);
      errors.textContent = `Impossibile caricare le stagioni: ${error.message}`;
    }
  }

  function listRequest() {
    const source = sourceSelect.value;
    if (!periodSources.has(source)) return {source, query: queryInput.value};
    const [kind, value] = seasonSelect.value.split(":");
    if (!value) throw new Error(source === "ranking" ? "Scegli una classifica." : "Scegli una stagione.");
    const params = new URLSearchParams({[kind === "year" ? "year" : "season_id"]: value});
    if (source === "ranking") {
      params.set("view", "ranking");
      if (categorySelect.value) params.set("category_id", categorySelect.value);
    }
    return {source: "url", query: `/en/season?${params}`};
  }

  function externalLink(url) {
    const link = document.createElement("a");
    link.className = "external";
    link.href = url; link.target = "_blank"; link.rel = "noopener noreferrer";
    link.textContent = "↗";
    link.title = "Apri su anison.online";
    link.setAttribute("aria-label", "Apri su anison.online");
    return link;
  }

  function textCell(row, value) {
    const td = document.createElement("td");
    td.textContent = value || "—";
    row.appendChild(td);
    return td;
  }

  // Testo lungo troncato con i puntini, così la colonna resta stretta; il testo intero compare al passaggio del mouse.
  function clippedCell(row, value) {
    const td = document.createElement("td");
    const span = document.createElement("span");
    span.className = "clip";
    span.textContent = value || "—";
    if (value) span.title = value;
    td.appendChild(span);
    row.appendChild(td);
    return td;
  }

  function badge(text, kind) {
    const span = document.createElement("span");
    span.className = `badge badge-${kind}`;
    span.textContent = text;
    return span;
  }

  // --- Abbinamenti: memoria della pagina ---------------------------------------------------------
  // I risultati della ricerca automatica restano in memoria finché la pagina è aperta. Le scelte fatte
  // a mano (menu dei candidati o ricerca manuale) valgono per la lista aperta: restano anche se si
  // cerca di nuovo un singolo brano o si caricano altri brani, e si azzerano quando si carica una
  // nuova lista o si ricarica la pagina.
  const matchCache = new Map();
  const choices = new Map();
  try { localStorage.removeItem("animeMusicAnisonChoices"); } catch { /* vecchie scelte del browser */ }

  function saveChoice(state) {
    const candidate = chosen(state);
    choices.set(state.song.id, candidate ? {candidate, status: state.status} : {none: true});
  }

  const statusBadges = {
    attesa: ["Da cercare", "attesa"], trovata: ["Trovata", "trovata"], verificare: ["Da verificare", "verificare"],
    nessuna: ["Nessuna corrispondenza", "nessuna"], scelta: ["Scelta", "trovata"], manuale: ["Scelta manuale", "trovata"],
    esclusa: ["Esclusa", "nessuna"],
    disattivata: ["Ricerca disattivata", "disattivata"], errore: ["Ricerca non riuscita", "nessuna"]
  };
  const disabledHint = "AnisongDB ha disattivato la ricerca per titolo e artista durante le partite classificate di AMQ " +
    "e per anime non ha trovato il brano: riprova più tardi, oppure usa «Cerca» con il nome dell'anime.";

  // Applica i candidati trovati, rispettando un'eventuale scelta fatta in precedenza sulla lista aperta.
  function applyCandidates(state, candidates, threshold) {
    state.candidates = [...candidates];
    state.threshold = threshold;
    const saved = choices.get(state.song.id);
    if (saved?.none) {
      state.choice = null; state.status = "esclusa";
    } else if (saved) {
      let index = state.candidates.findIndex(candidate => candidate.id === saved.candidate.id);
      if (index < 0) { state.candidates.unshift(saved.candidate); index = 0; }
      state.choice = index; state.status = saved.status;
    } else {
      const best = state.candidates.findIndex(candidate => candidate.source);
      const automatic = best >= 0 && state.candidates[best].score >= threshold;
      state.choice = automatic ? best : null;
      state.status = automatic ? "trovata" : state.candidates.length ? "verificare" : "nessuna";
    }
  }

  function buildRow(song, number) {
    const row = document.createElement("tr");
    const state = {song, number, candidates: null, threshold: 0.7, choice: null, status: "attesa"};
    rows.set(row, state);
    const cached = matchCache.get(song.id);
    if (cached) applyCandidates(state, cached.candidates, cached.threshold);
    else if (choices.has(song.id)) applyCandidates(state, [], 0.7);
    const td = document.createElement("td");
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.disabled = busy;
    checkbox.setAttribute("aria-label", `Seleziona ${song.title}`);
    checkbox.addEventListener("change", updateSelection);
    td.appendChild(checkbox); row.appendChild(td);
    state.checkbox = checkbox;
    textCell(row, String(number));
    state.matchCell = document.createElement("td");
    row.appendChild(state.matchCell);
    const title = clippedCell(row, song.title);
    if (song.url) title.appendChild(externalLink(song.url));
    if (song.animeId) {
      const anime = document.createElement("td");
      const button = actionButton(song.anime || `Anime ${song.animeId}`, () =>
        loadList({source: "url", query: `/en/anime/${song.animeId}`}, false));
      button.className = "link-button clip";
      button.title = `${song.anime ? `${song.anime} — ` : ""}mostra tutti i brani di questo anime`;
      anime.appendChild(button);
      row.appendChild(anime);
    } else clippedCell(row, song.anime);
    clippedCell(row, song.artist);
    textCell(row, song.type);
    state.playCell = textCell(row, "");
    renderMatch(state);
    return row;
  }

  function candidateLabel(candidate) {
    const parts = [candidate.title || "Senza titolo", candidate.artist || "Artista sconosciuto"];
    const anime = [candidate.anime, candidate.type].filter(Boolean).join(", ");
    const score = typeof candidate.score === "number" ? `${Math.round(candidate.score * 100)}%` : "ricerca manuale";
    const text = `${parts.join(" — ")}${anime ? ` (${anime})` : ""} · ${score}`;
    return candidate.source ? text : `${text} · non scaricabile`;
  }

  function chosen(state) {
    return state.candidates && state.choice !== null ? state.candidates[state.choice] || null : null;
  }

  // Brano con una traccia già scelta o escluso: «Trova su AnisongDB» non lo cerca di nuovo.
  const alreadyMatched = state => chosen(state) !== null || state.status === "esclusa";

  function renderMatch(state) {
    const cell = state.matchCell;
    cell.replaceChildren();
    state.select = state.info = null;
    const wrap = document.createElement("div");
    wrap.className = "match-cell";
    const [text, kind] = statusBadges[state.status];
    const label = badge(text, kind);
    if (state.status === "disattivata") label.title = disabledHint;
    else if (state.status === "errore") label.title = state.statusDetail || "";
    wrap.appendChild(label);
    if (state.candidates?.length) {
      const select = document.createElement("select");
      select.setAttribute("aria-label", `Traccia AnisongDB per ${state.song.title}`);
      const none = document.createElement("option");
      none.value = ""; none.textContent = "— Nessuna (non scaricare) —";
      select.appendChild(none);
      state.candidates.forEach((candidate, index) => {
        const option = document.createElement("option");
        option.value = String(index);
        option.textContent = candidateLabel(candidate);
        option.disabled = !candidate.source;
        select.appendChild(option);
      });
      select.value = state.choice === null ? "" : String(state.choice);
      select.title = select.selectedOptions[0]?.textContent || "";
      select.disabled = busy;
      select.addEventListener("change", () => {
        state.choice = select.value === "" ? null : Number(select.value);
        state.status = state.choice === null ? "esclusa" : "scelta";
        saveChoice(state);
        renderMatch(state);
      });
      const info = actionButton("Info", () => { const candidate = chosen(state); if (candidate) showInfo(candidate); });
      info.disabled = busy || state.choice === null;
      state.select = select;
      state.info = info;
      wrap.append(select, info);
    } else {
      const spacer = document.createElement("span");
      spacer.className = "match-spacer";
      wrap.appendChild(spacer);
    }
    state.searchButton = actionButton("Cerca", () => openManualSearch(state));
    state.searchButton.title = "Cerca a mano la traccia su AnisongDB";
    state.searchButton.disabled = busy;
    wrap.appendChild(state.searchButton);
    cell.appendChild(wrap);
    renderPlay(state);
  }

  // --- Ricerca manuale -------------------------------------------------------------------------
  const manualDialog = $("#manual-dialog");
  const manualForm = $("#manual-form");
  const manualTitle = $("#manual-song-title");
  const manualAnime = $("#manual-anime");
  const manualArtist = $("#manual-artist");
  const manualAnd = $("#manual-and");
  const manualSearch = $("#manual-search");
  const manualStatus = $("#manual-status");
  const manualError = $("#manual-error");
  const manualResults = $("#manual-results");
  const allFilters = {
    song_types: ["opening", "ending", "insert"], broadcasts: ["normal", "dub", "rebroadcast"],
    song_categories: ["standard", "other", "character", "chanting", "instrumental"],
    anime_types: ["tv", "movie", "ova", "ona", "special", "other"], season: "", difficulty: ""
  };
  // Ricerca in corso: brano di riferimento, traccia attuale e cosa fare con quella scelta.
  let manualSearchRequest = null;
  const simplify = text => String(text || "").normalize("NFKC").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "");
  const withoutBrackets = text => String(text || "").replace(/\([^)]*\)|\[[^\]]*\]|（[^）]*）/g, " ").replace(/\s+/g, " ").trim();

  // Finestra di ricerca manuale su AnisongDB, usata anche dalla scheda Libreria (library.js).
  // request: {description, title, anime, artist, artistHint, reference: {title, artist}, currentId,
  //           unusable(result) → motivo per cui la traccia non si può usare oppure "", choose(result)}
  function openTrackSearch(request) {
    manualSearchRequest = request;
    $("#manual-song").textContent = request.description;
    manualTitle.value = request.title || "";
    manualAnime.value = request.anime || "";
    manualArtist.value = request.artist || "";
    manualArtist.placeholder = request.artistHint ? `es. ${request.artistHint}` : "";
    manualStatus.textContent = "Modifica i campi e premi Cerca.";
    manualError.textContent = "";
    manualResults.replaceChildren();
    manualDialog.showModal();
    manualTitle.focus();
  }
  window.openTrackSearch = openTrackSearch;

  function openManualSearch(state) {
    const song = state.song;
    openTrackSearch({
      description: `Brano su anison.online: ${song.title || "—"} — ${song.artist || "—"}` +
        `${song.anime ? ` (${song.anime}${song.type ? `, ${song.type}` : ""})` : ""}`,
      title: withoutBrackets(song.title) || song.title || "", anime: song.anime || "", artist: "",
      artistHint: song.artist, reference: song, currentId: chosen(state)?.id,
      unusable: result => result.source ? "" : "Nessun file disponibile per questa traccia",
      choose: result => chooseManual(state, result)
    });
  }

  // I risultati più simili al brano di riferimento vengono mostrati per primi.
  function relevance(result) {
    const reference = manualSearchRequest.reference;
    const title = simplify(reference.title), base = simplify(withoutBrackets(reference.title));
    const name = simplify(result.title);
    let score = name === title || name === base ? 3 : name && base && (name.includes(base) || base.includes(name)) ? 2 : 0;
    const artist = simplify(reference.artist).slice(0, 6);
    if (artist && simplify(result.artist).includes(artist)) score += 1;
    return score + (manualSearchRequest.unusable(result) ? 0 : 0.5);
  }

  manualForm.addEventListener("submit", async event => {
    event.preventDefault();
    const texts = {Titolo: manualTitle.value.trim(), Anime: manualAnime.value.trim(), Artista: manualArtist.value.trim()};
    if (!Object.values(texts).some(Boolean)) { manualError.textContent = "Compila almeno un campo."; return; }
    const fields = Object.fromEntries(Object.entries(texts).map(([name, text]) => [name, {text, mode: "partial"}]));
    manualSearch.disabled = true;
    manualError.textContent = "";
    manualStatus.textContent = "Ricerca su AnisongDB...";
    try {
      const data = await post("/api/search", {advanced: {
        fields, filters: allFilters, and_logic: manualAnd.checked, arrangement: true, include_no_links: true,
        ignore_duplicate: false, max_other_artist: 99, group_granularity: 0
      }});
      const results = data.songs.map(song => ({...song, score: null}))
        .sort((left, right) => relevance(right) - relevance(left));
      renderManualResults(results);
      manualStatus.textContent = results.length
        ? `${results.length} risultati${results.length > 300 ? " (mostrati i primi 300)" : ""}: premi «Usa» sulla traccia giusta.`
        : "Nessun risultato: prova con meno voci o parole più brevi.";
    } catch (error) {
      manualStatus.textContent = "";
      manualError.textContent = error.message;
    } finally {
      manualSearch.disabled = false;
    }
  });

  function renderManualResults(results) {
    const request = manualSearchRequest;
    const current = request.currentId;
    manualResults.replaceChildren(...results.slice(0, 300).map(result => {
      const row = document.createElement("tr");
      if (result.id === current) row.className = "current";
      const action = document.createElement("td");
      const use = actionButton(result.id === current ? "Scelta" : "Usa", () => {
        manualDialog.close();
        request.choose(result);
      });
      const reason = request.unusable(result);
      use.disabled = Boolean(reason) || result.id === current;
      if (reason) use.title = reason;
      action.appendChild(use);
      row.appendChild(action);
      for (const value of [result.title, result.artist, result.anime, result.type, result.season]) textCell(row, value);
      const play = textCell(row, "");
      const url = mediaUrl(result.details.audio || result.details.MQ || result.details.HQ);
      if (url) {
        play.replaceChildren(actionButton("▶", () => {
          player.hidden = false; player.src = url;
          player.play().catch(error => { manualError.textContent = `Riproduzione non riuscita: ${error.message}`; });
        }));
      }
      return row;
    }));
  }

  function chooseManual(state, result) {
    if (state.candidates === null) state.candidates = [];
    let index = state.candidates.findIndex(candidate => candidate.id === result.id);
    if (index < 0) { state.candidates.unshift(result); index = 0; }
    state.choice = index;
    state.status = "manuale";
    saveChoice(state);
    renderMatch(state);
  }

  $("#manual-close").addEventListener("click", () => manualDialog.close());

  function renderPlay(state) {
    state.playCell.replaceChildren();
    const candidate = chosen(state);
    const url = candidate ? mediaUrl(candidate.details.audio || candidate.details.MQ || candidate.details.HQ) : "";
    if (!url) { state.playCell.textContent = "—"; return; }
    state.playCell.appendChild(actionButton("▶", () => {
      player.hidden = false;
      player.src = url;
      player.play().catch(error => { errors.textContent = `Riproduzione non riuscita: ${error.message}`; });
    }));
  }

  const allRows = () => [...body.rows].map(row => rows.get(row));
  const selectedRows = () => allRows().filter(state => state.checkbox.checked);

  function updateSelection() {
    const states = allRows();
    const selected = states.filter(state => state.checkbox.checked).length;
    selectAll.checked = states.length > 0 && selected === states.length;
    selectAll.indeterminate = selected > 0 && selected < states.length;
    matchButton.disabled = downloadButton.disabled = busy || selected === 0;
    topButton.disabled = busy || states.length === 0;
    matchButton.textContent = selected ? `Trova su AnisongDB (${selected})` : "Trova su AnisongDB";
    downloadButton.textContent = selected ? `Scarica selezionati (${selected})` : "Scarica selezionati";
  }

  busyListeners.push(value => {
    for (const element of [searchButton, sourceSelect, selectAll, moreButton, topInput, $("#anison-options-button")]) {
      element.disabled = value;
    }
    for (const state of allRows()) {
      state.checkbox.disabled = value;
      if (state.select) state.select.disabled = value;
      if (state.info) state.info.disabled = value || state.choice === null;
      if (state.searchButton) state.searchButton.disabled = value;
    }
    body.querySelectorAll(".link-button").forEach(button => { button.disabled = value; });
    updateSelection();
  });

  async function loadList(request, append) {
    if (busy) return;
    setBusy(true);
    errors.textContent = "";
    status.textContent = "Caricamento da anison.online...";
    try {
      const data = await post("/api/anison/list", request);
      if (!append) {
        body.replaceChildren();
        choices.clear();   // una nuova lista riparte dagli abbinamenti automatici
      }
      const known = new Set(allRows().map(state => state.song.id));
      for (const song of data.songs) {
        if (known.has(song.id)) continue;
        known.add(song.id);
        body.appendChild(buildRow(song, body.rows.length + 1));
      }
      nextUrl = data.next;
      count.textContent = `${body.rows.length} brani`;
      status.textContent = body.rows.length
        ? "Seleziona i brani e usa «Trova su AnisongDB» per controllare le corrispondenze, oppure scaricali direttamente."
        : "Nessun brano trovato in questa pagina.";
      if (!append) $("#anison-table").closest(".results-wrap").scrollTop = 0;
    } catch (error) {
      status.textContent = "Caricamento non riuscito.";
      errors.textContent = error.message;
    } finally {
      setBusy(false);
      moreButton.hidden = !nextUrl;
    }
  }

  const pause = ms => new Promise(resolve => setTimeout(resolve, ms));

  async function findMatch(state) {
    const request = {title: state.song.title, artist: state.song.artist, anime: state.song.anime, type: state.song.type};
    let data;
    try {
      data = await post("/api/anison/match", request);
    } catch (error) {
      // Con la ricerca disattivata un nuovo tentativo immediato non serve.
      if (error.code === "ricerca_disattivata") throw error;
      // AnisongDB a volte rifiuta le richieste troppo ravvicinate: un secondo tentativo dopo una pausa.
      await pause(2500);
      data = await post("/api/anison/match", request);
    }
    matchCache.set(state.song.id, {candidates: data.candidates, threshold: data.threshold});
    applyCandidates(state, data.candidates, data.threshold);
    renderMatch(state);
  }

  // Impostato da «Ferma ricerca»: la ricerca si interrompe prima del brano successivo.
  let stopRequested = false;

  // Restituisce gli errori e quanti brani sono stati cercati (meno di states.length se interrotta).
  async function matchAll(states, label) {
    const failures = [];
    for (const [index, state] of states.entries()) {
      if (index) await pause(1000);
      if (stopRequested) return {failures, searched: index};
      status.textContent = `${label} ${index + 1}/${states.length}: ${state.song.title}`;
      try {
        await findMatch(state);
      } catch (error) {
        const disabled = error.code === "ricerca_disattivata";
        // La ricerca disattivata è segnalata nella riga, non tra gli errori in fondo alla tabella.
        if (!disabled) failures.push(`${state.song.title}: ${error.message}`);
        if (!state.candidates?.length) {
          state.status = disabled ? "disattivata" : "errore";
          state.statusDetail = error.message;
          renderMatch(state);
        }
      }
    }
    return {failures, searched: states.length};
  }

  form.addEventListener("submit", event => {
    event.preventDefault();
    try {
      loadList(listRequest(), false);
    } catch (error) {
      errors.textContent = error.message;
    }
  });
  moreButton.addEventListener("click", () => { if (nextUrl) loadList({source: "url", query: nextUrl}, true); });
  sourceSelect.addEventListener("change", updateSource);
  selectAll.addEventListener("change", () => {
    allRows().forEach(state => { state.checkbox.checked = selectAll.checked; });
    updateSelection();
  });
  $("#anison-options-button").addEventListener("click", openOptions);
  topButton.addEventListener("click", () => {
    const limit = Number(topInput.value);
    if (!Number.isInteger(limit) || limit < 1) { errors.textContent = "Indica quanti brani selezionare (almeno 1)."; return; }
    errors.textContent = "";
    allRows().forEach((state, index) => { state.checkbox.checked = index < limit; });
    updateSelection();
  });

  matchButton.addEventListener("click", async () => {
    if (busy) return;
    // I brani con una traccia già scelta (o esclusi) non vengono cercati di nuovo.
    const selected = selectedRows().filter(state => !alreadyMatched(state));
    const skipped = selectedRows().length - selected.length;
    const skippedText = skipped ? `, ${skipped} già trovati e non cercati di nuovo` : "";
    errors.textContent = "";
    if (!selected.length) {
      status.textContent = `Tutti i ${skipped} brani selezionati hanno già una traccia scelta o sono esclusi: ` +
        "per cercarne uno di nuovo usa «Cerca» nella riga.";
      return;
    }
    setBusy(true);
    stopRequested = false;
    showStop("Ferma ricerca");
    const {failures, searched} = await matchAll(selected, "Ricerca su AnisongDB");
    stopButton.hidden = true;
    // Dopo un'interruzione il riepilogo conta solo i brani già cercati; gli altri restano da cercare.
    const states = selected.slice(0, searched);
    const found = states.filter(state => chosen(state)).length;
    const excluded = states.filter(state => state.status === "esclusa").length;
    const disabled = states.filter(state => state.status === "disattivata").length;
    const stopped = searched < selected.length;
    status.textContent = `${stopped ? "Ricerca interrotta" : "Ricerca terminata"}: ${found} brani con una traccia scelta, ` +
      `${states.length - found - excluded - disabled - failures.length} da verificare (usa il menu o «Cerca»), ` +
      `${excluded} esclusi, ${failures.length} non riusciti` +
      `${disabled ? `, ${disabled} con ricerca disattivata su AnisongDB (riprova più tardi)` : ""} (su ${states.length}` +
      `${stopped ? ` cercati, ${selected.length - searched} non cercati` : ""}${skippedText}).`;
    errors.textContent = failures.join("\n");
    setBusy(false);
  });

  // Lo stesso pulsante ferma la ricerca o i download: il testo indica cosa è in corso.
  function showStop(label) {
    stopButton.textContent = label;
    stopButton.disabled = stopRequested;
    stopButton.hidden = false;
  }

  stopButton.addEventListener("click", () => {
    stopRequested = true;
    stopButton.disabled = true;
    status.textContent = stopButton.textContent === "Ferma download"
      ? "Interruzione dei download dopo il brano in corso..."
      : "Interruzione della ricerca dopo il brano in corso...";
  });

  downloadButton.addEventListener("click", async () => {
    if (busy) return;
    const states = selectedRows();
    setBusy(true);
    errors.textContent = "";
    stopRequested = false;
    showStop("Ferma ricerca");
    const {failures} = await matchAll(states.filter(state => state.candidates === null), "Ricerca su AnisongDB");
    showStop("Ferma download");
    let completed = 0, skipped = 0, unresolved = 0, excluded = 0, disabled = 0, processed = 0;
    for (const [index, state] of states.entries()) {
      // Interrotto durante la ricerca o i download: i brani restanti non vengono scaricati.
      if (stopRequested) break;
      processed++;
      const candidate = chosen(state);
      if (!candidate) {
        if (state.status === "esclusa") excluded++;
        else if (state.status === "disattivata") disabled++;
        else if (state.candidates !== null) unresolved++;
        continue;
      }
      const label = `Download ${index + 1}/${states.length}: ${candidate.title}`;
      const started = Date.now();
      status.textContent = label;
      const timer = setInterval(() => {
        status.textContent = `${label} (${Math.round((Date.now() - started) / 1000)} s)`;
      }, 1000);
      try {
        const result = await post("/api/download", {id: candidate.id, row_number: state.number, ...options});
        state.checkbox.checked = false;
        if (result.status === "saltato") skipped++; else completed++;
      } catch (error) {
        failures.push(`${state.song.title}: ${error.message}`);
      } finally {
        clearInterval(timer);
      }
      await loadHistory();
    }
    stopButton.hidden = true;
    const stopped = processed < states.length;
    status.textContent = `${stopped ? "Download interrotti" : "Download terminati"}: ${completed} scaricati, ` +
      `${skipped} saltati perché già presenti, ` +
      `${unresolved} da verificare (scegli la traccia con il menu o «Cerca» e riprova), ${excluded} esclusi, ` +
      `${failures.length} non riusciti` +
      `${disabled ? `, ${disabled} non cercati perché AnisongDB ha disattivato la ricerca (riprova più tardi)` : ""} ` +
      `(su ${states.length}${stopped ? `; ${states.length - processed} non elaborati, ancora selezionati` : ""}).`;
    errors.textContent = failures.join("\n");
    setBusy(false);
  });

  // --- Stato iniziale --------------------------------------------------------------------------
  try {
    const source = localStorage.getItem(sourceKey);
    if (source && [...sourceSelect.options].some(option => option.value === source)) sourceSelect.value = source;
  } catch { /* fonte predefinita */ }
  updateSource();
  let savedTab = null;
  try { savedTab = localStorage.getItem(tabKey); } catch { /* scheda predefinita */ }
  selectTab(tabs.find(tab => tab.id === savedTab) || tabs[0]);
})();
