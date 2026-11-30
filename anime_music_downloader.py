import json
import os
import queue
import re
import shutil
import subprocess
import threading
import time
import tkinter as tk
import webbrowser
from collections import namedtuple
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter import font as tkfont
from urllib.parse import urlencode

from anison_service import MATCH_THRESHOLD, list_source, match_song, normalize, seasons, strip_brackets
from library_service import (COVER_ADDED, COVER_PRESENT, MAX_TAG_TEXT, TAG_LABELS, add_cover, file_cover,
                             list_library, set_cover, write_tags)
from song_service import (DEFAULT_TEMPLATE, FILTER_VALUES, OUTPUT_FORMATS, SEARCH_FIELDS,
                          STATUS_SKIPPED, TEMPLATE_COLUMNS, DownloadHistory, SearchDisabled, advanced_search,
                          anime_name, anime_year, download_with_history, media_url, search_songs,
                          validate_options)

APP_DIR = Path.home() / ".anime-music-downloader"
HISTORY_FILE = APP_DIR / "cronologia.json"
SETTINGS_FILE = APP_DIR / "impostazioni.json"
MAX_MANUAL_RESULTS = 300
LANGUAGES = {"Inglese (EN)": "EN", "Giapponese (JP)": "JP"}
TITLE_TAG_LABELS = {"Solo nome brano": "song", "Nome anime - Nome brano": "anime-song"}


# --- Dati delle tracce ---------------------------------------------------------------------------

def natural_key(value):
    return [(1, int(part)) if part.isdigit() else (0, part.casefold())
            for part in re.split(r"(\d+)", value)]


def has_source(song):
    return bool(song.get("audio") or song.get("HQ") or song.get("MQ"))


def source_label(song):
    return "Audio" if song.get("audio") else "Video" if song.get("HQ") or song.get("MQ") else ""


def broadcast(song):
    dub, rebroadcast = song.get("isDub"), song.get("isRebroadcast")
    return "Dub/Rebroadcast" if dub and rebroadcast else "Dub" if dub else "Rebroadcast" if rebroadcast else "Normal"


def display(value):
    return "—" if value is None or value == "" else str(value)


Column = namedtuple("Column", "key label width visible value")
# Stesse colonne della tabella web (e dei segnaposto del nome file); value(song, indice, lingua).
COLUMNS = (
    Column("row", "Row Number", 90, False, lambda s, i, l: i + 1),
    Column("annId", "ANN ID", 80, False, lambda s, i, l: s.get("annId")),
    Column("annSongId", "ANN Song ID", 95, False, lambda s, i, l: s.get("annSongId")),
    Column("amqSongId", "AMQ Song ID", 95, False, lambda s, i, l: s.get("amqSongId")),
    Column("season", "Season", 110, True, lambda s, i, l: s.get("animeVintage")),
    Column("year", "Anno", 65, True, lambda s, i, l: anime_year(s)),
    Column("animeType", "Anime Type", 90, False, lambda s, i, l: s.get("animeType")),
    Column("anime", "Anime", 220, True, lambda s, i, l: anime_name(s, l)),
    Column("broadcast", "Broadcast", 110, False, lambda s, i, l: broadcast(s)),
    Column("type", "Song Type", 100, True, lambda s, i, l: s.get("songType")),
    Column("performance", "Performance", 100, False, lambda s, i, l: s.get("songCategory")),
    Column("title", "Song Name", 240, True, lambda s, i, l: s.get("songName")),
    Column("artist", "Artist", 200, True, lambda s, i, l: s.get("songArtist")),
    Column("composer", "Composer", 160, False, lambda s, i, l: s.get("songComposer")),
    Column("arranger", "Arranger", 160, False, lambda s, i, l: s.get("songArranger")),
    Column("difficulty", "Difficulty", 80, False, lambda s, i, l: s.get("songDifficulty")),
    Column("length", "Length", 70, False, lambda s, i, l: s.get("songLength")),
    Column("source", "Sorgente", 100, True, lambda s, i, l: source_label(s) or "Non disponibile"),
)
COLUMN_KEYS = tuple(column.key for column in COLUMNS)


def column_values(song, index, language):
    return [display(column.value(song, index, language)) for column in COLUMNS]


def safe_media_url(value):
    try:
        return media_url(value)
    except ValueError:
        return ""


def playable_url(song):
    return safe_media_url(song.get("audio") or song.get("MQ") or song.get("HQ"))


def list_links(song):
    ids = song.get("linked_ids") if isinstance(song.get("linked_ids"), dict) else {}
    sites = (("ANN", song.get("annId"), "https://www.animenewsnetwork.com/encyclopedia/anime.php?id="),
             ("MAL", ids.get("myanimelist"), "https://myanimelist.net/anime/"),
             ("AniDB", ids.get("anidb"), "https://anidb.net/anime/"),
             ("AniList", ids.get("anilist"), "https://anilist.co/anime/"),
             ("Kitsu", ids.get("kitsu"), "https://kitsu.app/anime/"))
    return [(label, base + str(value)) for label, value, base in sites if type(value) is int and value > 0]


def media_links(song):
    links = [(label, safe_media_url(song.get(field))) for label, field in (("720p", "HQ"), ("480p", "MQ"), ("Audio", "audio"))]
    return [(label, url) for label, url in links if url]


def credit_text(person):
    if not isinstance(person, dict):
        return ""
    names = person.get("names")
    names = " / ".join(name for name in names if isinstance(name, str)) if isinstance(names, list) else ""
    parts = [names]
    for key, label in (("groups", "Gruppi"), ("members", "Membri")):
        items = person.get(key)
        text = ", ".join(filter(None, map(credit_text, items))) if isinstance(items, list) else ""
        parts.append(f"{label}: {text}" if text else "")
    return " — ".join(part for part in parts if part)


# --- Ricerca avanzata ----------------------------------------------------------------------------

MATCH_LABELS = {"Partial Match": "partial", "Exact Match": "exact", "Partial + Case": "partial_case",
                "Exact + Case": "exact_case"}
FILTER_DEFS = (
    ("song_types", "Song Type", (("opening", "OP"), ("ending", "ED"), ("insert", "INS"))),
    ("broadcasts", "Broadcast", (("normal", "Normal"), ("dub", "Dubs"), ("rebroadcast", "Rebroadcasts"))),
    ("song_categories", "Performance", (("standard", "Standard"), ("character", "Character"),
                                        ("chanting", "Chanting"), ("instrumental", "Instrumental"))),
    ("anime_types", "Anime Type", (("tv", "TV"), ("movie", "Movie"), ("ova", "OVA"), ("ona", "ONA"),
                                   ("special", "Special"), ("other", "Other"))),
)
ALL_FILTERS = {**{name: list(values) for name, values in FILTER_VALUES.items()}, "season": "", "difficulty": ""}


def manual_payload(title, anime, artist, and_logic):
    """Ricerca su AnisongDB per scegliere a mano la traccia di un brano di anison.online."""
    texts = {"Titolo": title.strip(), "Anime": anime.strip(), "Artista": artist.strip()}
    if not any(texts.values()):
        raise ValueError("Compila almeno un campo.")
    return {"fields": {name: {"text": text, "mode": "partial"} for name, text in texts.items()},
            "filters": ALL_FILTERS, "and_logic": and_logic, "arrangement": True, "include_no_links": True,
            "ignore_duplicate": False, "max_other_artist": 99, "group_granularity": 0}


# --- anison.online -------------------------------------------------------------------------------

ANISON_SOURCES = (("ranking", "Classifica brani"), ("season", "Stagione (lista anime)"), ("song", "Cerca brano"),
                  ("anime", "Cerca anime"), ("home", "Novità (pagina principale)"), ("url", "Link di anison.online"))
QUERY_MODES = {"song": "Titolo del brano", "anime": "Titolo dell'anime", "url": "Link"}
PERIOD_SOURCES = ("ranking", "season")
ARTIST_CATEGORIES = (("", "Tutte"), ("2", "Cantanti donne"), ("1", "Cantanti uomini"), ("4", "Gruppi femminili"),
                     ("3", "Gruppi maschili"), ("9", "Gruppi misti"), ("5", "Collaborazioni"),
                     ("7", "Personaggi anime"), ("6", "Gruppi di personaggi anime/giochi"),
                     ("8", "Compositori/creatori"))
SEASON_NAMES = {"Winter": "Inverno", "Spring": "Primavera", "Summer": "Estate", "Autumn": "Autunno",
                "All Seasons": "Tutte le stagioni", "Movie": "Film"}
MATCH_STATUSES = {
    "attesa": "Da cercare", "trovata": "Trovata", "verificare": "Da verificare",
    "nessuna": "Nessuna corrispondenza", "scelta": "Scelta", "manuale": "Scelta manuale",
    "esclusa": "Esclusa", "disattivata": "Ricerca disattivata",
    "errore": "Ricerca non riuscita",
}
STATUS_COLORS = {"trovata": "#1a7f37", "scelta": "#1a7f37", "manuale": "#1a7f37",
                 "verificare": "#9a6700", "nessuna": "#cf222e", "esclusa": "#cf222e", "errore": "#cf222e",
                 "disattivata": "#6e7781"}


def period_options(years, ranking):
    """Voci del selettore del periodo come (etichetta, valore); la classifica ha anche gli anni interi."""
    options = [(f"Anno {year['year']}", f"year:{year['year']}") for year in years] if ranking else []
    for year in years:
        for season in year["seasons"]:
            options.append((f"{SEASON_NAMES.get(season['name'], season['name'])} {year['year']}",
                            f"season:{season['id']}"))
    return options


def default_period(years):
    """L'ultima stagione dell'anno più recente, cioè quella in corso sul sito."""
    if not years:
        return ""
    latest = [season for season in years[0]["seasons"] if season["name"] not in ("All Seasons", "Movie")]
    season = latest[-1] if latest else years[0]["seasons"][0]
    return f"season:{season['id']}"


def period_query(source, period, category=""):
    kind, _, value = period.partition(":")
    if not value:
        raise ValueError("Scegli una classifica." if source == "ranking" else "Scegli una stagione.")
    params = {"year" if kind == "year" else "season_id": value}
    if source == "ranking":
        params["view"] = "ranking"
        if category:
            params["category_id"] = category
    return f"/en/season?{urlencode(params)}"


def candidate_id(candidate):
    return candidate["song"].get("annSongId")


def chosen(state):
    if not state["candidates"] or state["choice"] is None:
        return None
    return state["candidates"][state["choice"]]


def already_matched(state):
    """Brano con una traccia già scelta o escluso: «Trova su AnisongDB» non lo cerca di nuovo."""
    return chosen(state) is not None or state["status"] == "esclusa"


def apply_candidates(state, candidates, threshold, saved=None):
    """Applica i candidati trovati, rispettando un'eventuale scelta fatta in precedenza sulla lista aperta."""
    state["candidates"] = list(candidates)
    if saved and saved.get("none"):
        state["choice"], state["status"] = None, "esclusa"
    elif saved:
        target = candidate_id(saved["candidate"])
        index = next((i for i, item in enumerate(state["candidates"]) if candidate_id(item) == target), None)
        if index is None:
            state["candidates"].insert(0, saved["candidate"])
            index = 0
        state["choice"], state["status"] = index, saved.get("status", "scelta")
    else:
        best = next((i for i, item in enumerate(state["candidates"]) if has_source(item["song"])), None)
        automatic = best is not None and (state["candidates"][best]["score"] or 0) >= threshold
        state["choice"] = best if automatic else None
        state["status"] = "trovata" if automatic else "verificare" if state["candidates"] else "nessuna"


def candidate_label(candidate):
    song = candidate["song"]
    anime = ", ".join(filter(None, (anime_name(song) or "", song.get("songType") or "")))
    score = candidate["score"]
    text = (f"{song.get('songName') or 'Senza titolo'} — {song.get('songArtist') or 'Artista sconosciuto'}"
            f"{f' ({anime})' if anime else ''} · "
            f"{f'{round(score * 100)}%' if isinstance(score, (int, float)) else 'ricerca manuale'}")
    return text if has_source(song) else f"{text} · non scaricabile"


def match_text(state):
    text = MATCH_STATUSES[state["status"]]
    candidate = chosen(state)
    if candidate:
        return f"{text} · {candidate_label(candidate)}"
    if state["status"] == "errore" and state.get("detail"):
        return f"{text}: {state['detail']}"
    if state["candidates"]:
        return f"{text} · {len(state['candidates'])} candidati (doppio clic per scegliere)"
    return text


def relevance(anison_song, song):
    """I risultati della ricerca manuale più simili al brano di anison.online vengono mostrati per primi."""
    title = normalize(anison_song.get("title"))
    base = normalize(strip_brackets(anison_song.get("title")))
    name = normalize(song.get("songName"))
    score = 3 if name and name in (title, base) else 2 if name and base and (name in base or base in name) else 0
    artist = normalize(anison_song.get("artist"))[:6]
    if artist and artist in normalize(song.get("songArtist")):
        score += 1
    return score + (0.5 if has_source(song) else 0)


def find_candidates(song):
    args = (song.get("title") or "", song.get("artist") or "", song.get("anime") or "", song.get("type") or "")
    try:
        matches = match_song(*args)
    except SearchDisabled:
        raise   # con la ricerca disattivata un nuovo tentativo immediato non serve
    except (RuntimeError, OSError):
        # AnisongDB a volte rifiuta le richieste troppo ravvicinate: un secondo tentativo dopo una pausa.
        time.sleep(2.5)
        matches = match_song(*args)
    return [{"score": score, "song": item} for score, item in matches]


# --- File di impostazioni ------------------------------------------------------------------------

# --- Libreria (brani nella cartella di destinazione) --------------------------------------------------

LIBRARY_FILTERS = (("", "Tutti i brani"), ("missing", "Senza copertina"), ("present", "Con copertina"))
LIBRARY_COLUMNS = (("cover", "Copertina", 80), ("title", "Titolo", 220), ("artist", "Artista", 180),
                   ("album", "Anime (album)", 200), ("date", "Anno", 60), ("comment", "Commento", 220),
                   ("composer", "Compositore", 160), ("genre", "Genere", 70), ("file", "File", 280),
                   ("outcome", "Esito", 170))
# Colonne della Libreria che si possono nascondere e riordinare: "Esito" resta sempre visibile e in fondo
# (come la colonna Azione di web/library.js).
LIBRARY_COLUMN_KEYS = tuple(key for key, _, _ in LIBRARY_COLUMNS if key != "outcome")
LIBRARY_OUTCOMES = {"aggiunta": "Copertina aggiunta", "già presente": "Già presente",
                    "copertina non trovata": "Copertina non trovata", "traccia non trovata": "Traccia non trovata",
                    "errore": "Non riuscito"}
OUTCOME_COLORS = {"aggiunta": "#1a7f37", "già presente": "#1a7f37", "copertina non trovata": "#9a6700",
                  "traccia non trovata": "#cf222e", "errore": "#cf222e"}
PREVIEW_SIZE = 240


def fit_column_widths(naturals, available, limits):
    """Larghezze delle colonne della Libreria (come fitColumns in web/library.js).

    naturals: larghezza che serve a ogni colonna per il testo intero; limits: larghezza minima di una colonna
    troncata. Le colonne corte hanno la larghezza che serve; le altre si dividono in parti uguali lo spazio
    rimasto, senza scendere sotto il proprio limite (oltre si scorre di lato).
    """
    remaining, pending, widths = available, sorted(naturals, key=naturals.get), {}
    while pending and naturals[pending[0]] <= remaining / len(pending):
        key = pending.pop(0)
        widths[key] = naturals[key]
        remaining -= naturals[key]
    share = remaining / len(pending) if pending else 0
    for key in pending:
        widths[key] = min(naturals[key], max(int(share), limits[key]))
    return widths


def library_visible(entry, filter_key, text):
    """Come applyFilter in web/library.js: filtro sulla copertina e testo in titolo, artista, anime o file."""
    if filter_key == "missing" and entry.get("cover") or filter_key == "present" and not entry.get("cover"):
        return False
    text = text.strip().lower()
    return not text or any(text in str(entry.get(field) or "").lower() for field in ("title", "artist", "album", "file"))


def library_values(entry, outcome=None):
    values = ["Sì" if entry.get("cover") else "Nessuna"]
    values += [display(entry.get(key)) for key, _, _ in LIBRARY_COLUMNS[1:-1]]
    return (*values, LIBRARY_OUTCOMES.get(outcome["status"], outcome["status"]) if outcome else "")


OUTCOME_VIA = {"cronologia": "riconosciuta dalla cronologia dei download", "metadati": "riconosciuta dai metadati",
               "manuale": "scelta a mano"}


def outcome_detail(outcome):
    match = outcome.get("match")
    if not match:
        return outcome.get("message", "")
    via = OUTCOME_VIA.get(match.get("via"), OUTCOME_VIA["metadati"])
    return (f"{outcome.get('message', '')} Traccia: {match.get('title')} — {match.get('artist')} "
            f"({match.get('anime')}), {via}.")


def library_tag_fields():
    """Campi modificabili a mano, nell'ordine delle colonne della Libreria: (chiave, etichetta)."""
    return [(key, label) for key, label, _ in LIBRARY_COLUMNS if key in TAG_LABELS]


def changed_tags(entry, values):
    """Come il salvataggio in web/library.js: solo i campi cambiati, senza spazi all'inizio e alla fine."""
    return {key: value.strip() for key, value in values.items() if value.strip() != (entry.get(key) or "")}


def library_search_terms(entry):
    """Come openSearch in web/library.js: titolo, artista e anime da cercare a mano per un brano della Libreria."""
    title, artist, anime = entry.get("title") or "", entry.get("artist") or "", entry.get("album") or ""
    # Con l'opzione "Nome anime - Nome brano" il titolo comincia con l'anime.
    if anime and title.startswith(anime + " - "):
        title = title[len(anime) + 3:]
    if not title:
        title = Path(entry.get("file") or "").stem.split(" - ")[-1]
    return title, artist, anime


def preview_png(image, size=PREVIEW_SIZE):
    """Copertina ridotta in PNG per Tk, che non legge i JPEG: la conversione usa FFmpeg. None se non disponibile."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return None
    try:
        result = subprocess.run(
            [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-i", "pipe:0",
             "-vf", f"scale={size}:{size}:force_original_aspect_ratio=decrease", "-frames:v", "1",
             "-f", "image2pipe", "-vcodec", "png", "pipe:1"],
            input=image, capture_output=True, timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 and result.stdout.startswith(b"\x89PNG") else None


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(temp, path)


def read_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return default


class Settings:
    """Preferenze della GUI desktop (opzioni, colonne, cartella) salvate in un file JSON."""

    def __init__(self, path):
        self.path = Path(path)
        data = read_json(self.path, {})
        self.data = data if isinstance(data, dict) else {}

    def get(self, key, default):
        value = self.data.get(key, default)
        return value if isinstance(value, type(default)) else default

    def update(self, **values):
        self.data.update(values)
        write_json(self.path, self.data)

    def options(self):
        output_format = self.get("format", "mp3")
        template = self.get("template", DEFAULT_TEMPLATE)
        try:
            validate_options(output_format, template)
        except ValueError:
            output_format, template = "mp3", DEFAULT_TEMPLATE
        language = self.get("language", "EN")
        return output_format, template, language if language in ("EN", "JP") else "EN"

    def title_tag(self):
        value = self.get("title_tag", "song")
        return value if value in TITLE_TAG_LABELS.values() else "song"

    def columns(self, order_key="column_order", visible_key="columns", keys=COLUMN_KEYS, default=None):
        """Ordine delle colonne e colonne visibili, ignorando le chiavi sconosciute."""
        saved = [key for key in self.get(order_key, []) if key in keys]
        order = list(dict.fromkeys(saved)) + [key for key in keys if key not in saved]
        visible = [key for key in self.get(visible_key, []) if key in keys]
        if default is None:
            default = {column.key for column in COLUMNS if column.visible}
        return order, set(visible) or set(default)

    def library_columns(self):
        """Come columns() per la tabella della Libreria (tutte visibili se non salvate)."""
        return self.columns("library_column_order", "library_columns", LIBRARY_COLUMN_KEYS, LIBRARY_COLUMN_KEYS)


class ChoiceStore:
    """Tracce AnisongDB scelte a mano per i brani di anison.online, valide solo per la lista aperta.

    Restano se si cerca di nuovo un singolo brano o si caricano altri brani; si azzerano quando si carica
    una nuova lista o si chiude il programma.
    """

    def __init__(self):
        self.items = {}

    def get(self, song_id):
        return self.items.get(song_id)

    def set(self, song_id, candidate, status="scelta"):
        self.items[song_id] = {"candidate": candidate, "status": status} if candidate else {"none": True}

    def clear(self):
        self.items.clear()


# --- Interfaccia ---------------------------------------------------------------------------------

def add_scrollbars(frame, table):
    """Barre verticale e orizzontale: con colonne a larghezza fissa, se non entrano si scorre di lato."""
    vertical = ttk.Scrollbar(frame, orient="vertical", command=table.yview)
    horizontal = ttk.Scrollbar(frame, orient="horizontal", command=table.xview)
    table.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
    table.grid(row=0, column=0, sticky="nsew")
    vertical.grid(row=0, column=1, sticky="ns")
    horizontal.grid(row=1, column=0, sticky="ew")
    frame.rowconfigure(0, weight=1)
    frame.columnconfigure(0, weight=1)


def open_url(url):
    if url:
        webbrowser.open(url)


class Application(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Anime Music Downloader")
        self.geometry("1200x720")
        self.minsize(820, 500)
        self.events = queue.Queue()
        self.history = DownloadHistory(HISTORY_FILE)
        self.settings = Settings(SETTINGS_FILE)
        self.choices = ChoiceStore()
        self.output_format, self.filename_template, self.language = self.settings.options()
        self.title_tag = self.settings.title_tag()
        self.cover = self.settings.get("cover", True)
        self.column_order, self.visible_columns = self.settings.columns()
        self.library_column_order, self.library_visible_columns = self.settings.library_columns()
        self.directory = tk.StringVar(value=self.settings.get("directory", str(Path.home() / "Downloads")))
        self.busy = False
        self.busy_widgets = []
        self.progress = None
        self.history_window = None
        self.history_refresh = None
        self.bold = tkfont.nametofont("TkDefaultFont").copy()
        self.bold.configure(weight="bold")
        # Scheda AnisongDB
        self.songs = []
        self.sort_column = None
        self.sort_ascending = True
        # Impostato da «Ferma download»: la coda si interrompe dopo il brano in corso.
        self.stop_download = threading.Event()
        # Scheda anison.online
        self.anison_rows = []
        self.next_url = None
        self.match_cache = {}
        # Impostato da «Ferma ricerca»: _match_states si interrompe prima del brano successivo.
        self.stop_matching = threading.Event()
        self.seasons_state = "idle"
        self.season_years = []
        self.period_map = {}
        # Scheda Libreria
        self.library_rows = []
        self.library_fit_width = 0
        self.library_loaded = False
        self.library_directory = None
        self.preview_image = None
        self.preview_file = None
        self.stop_library = threading.Event()
        # La modifica dei metadati va attivata ogni volta (non viene salvata nelle impostazioni).
        self.library_editing = tk.BooleanVar(value=False)
        self._build_ui()
        self.after(100, self._process_events)

    # --- Infrastruttura ------------------------------------------------------------------------

    def ui(self, callback, *args):
        """Esegue callback nel thread dell'interfaccia (i thread di lavoro non toccano Tk)."""
        self.events.put((callback, args))

    def _process_events(self):
        try:
            while True:
                callback, args = self.events.get_nowait()
                callback(*args)
        except queue.Empty:
            pass
        if self.progress:
            variable, label, started = self.progress
            elapsed = int(time.monotonic() - started)
            # Le tracce video vanno scaricate per intero e convertite: mostra che il lavoro è ancora in corso.
            variable.set(f"{label} ({elapsed} s)" if elapsed else label)
        self.after(100, self._process_events)

    def start_progress(self, variable, label):
        self.progress = (variable, label, time.monotonic())
        variable.set(label)

    def stop_progress(self):
        self.progress = None

    def register_busy(self, widget, idle_state="normal"):
        self.busy_widgets.append((widget, idle_state))
        return widget

    def set_busy(self, busy):
        self.busy = busy
        for widget, idle_state in self.busy_widgets:
            widget.configure(state="disabled" if busy else idle_state)
        if hasattr(self, "edit_tags_button"):
            # Attivo solo con la modifica dei metadati abilitata.
            self.edit_tags_button.configure(state="normal" if self.library_editing.get() and not busy
                                            else "disabled")
        self.more_button.configure(state="normal" if self.next_url and not busy else "disabled")

    def run_task(self, work, on_done, on_error):
        self.set_busy(True)

        def worker():
            try:
                result = work()
            except Exception as exc:
                self.ui(self._task_finished, on_error, exc)
            else:
                self.ui(self._task_finished, on_done, result)
        threading.Thread(target=worker, daemon=True).start()

    def _task_finished(self, callback, value):
        self.stop_progress()
        self.set_busy(False)
        callback(value)

    def new_dialog(self, title, parent=None):
        """Finestra secondaria nascosta finché show_dialog non la centra sulla finestra di partenza."""
        parent = parent or self
        dialog = tk.Toplevel(parent)
        dialog.withdraw()
        dialog.title(title)
        dialog.transient(parent)
        return dialog

    def show_dialog(self, dialog, parent=None, size=None, modal=False):
        """Mostra la finestra davanti e centrata su parent, senza uscire dallo schermo."""
        parent = parent or self
        dialog.update_idletasks()
        width, height = size or (dialog.winfo_reqwidth(), dialog.winfo_reqheight())
        screen_width, screen_height = dialog.winfo_screenwidth(), dialog.winfo_screenheight() - 60
        width, height = min(width, screen_width), min(height, screen_height)
        x = parent.winfo_rootx() + (parent.winfo_width() - width) // 2
        y = parent.winfo_rooty() + (parent.winfo_height() - height) // 2
        x, y = max(0, min(x, screen_width - width)), max(0, min(y, screen_height - height))
        dialog.geometry(f"{width}x{height}+{x}+{y}" if size else f"+{x}+{y}")
        dialog.deiconify()
        dialog.lift()
        dialog.focus_set()
        if modal:
            # Una finestra aperta da un'altra finestra modale prende il controllo e lo restituisce alla chiusura.
            previous = dialog.grab_current()
            dialog.grab_set()
            if previous is not None and previous is not dialog:
                def restore(event):
                    if event.widget is dialog and previous.winfo_exists():
                        previous.grab_set()
                dialog.bind("<Destroy>", restore, add="+")

    def save_settings(self, **values):
        try:
            self.settings.update(**values)
        except OSError as exc:
            messagebox.showerror("Impostazioni", f"Impossibile salvare le impostazioni: {exc}", parent=self)

    def checked_directory(self):
        directory = Path(self.directory.get()).expanduser()
        if not directory.is_dir():
            messagebox.showerror("Download", "Seleziona una cartella esistente.", parent=self)
            return None
        if str(directory) != self.settings.get("directory", ""):
            self.save_settings(directory=str(directory))
        return directory

    def _build_ui(self):
        frame = ttk.Frame(self, padding=12)
        frame.pack(fill="both", expand=True)
        self.notebook = ttk.Notebook(frame)
        self.notebook.pack(fill="both", expand=True)
        search_tab = ttk.Frame(self.notebook, padding=8)
        anison_tab = ttk.Frame(self.notebook, padding=8)
        library_tab = ttk.Frame(self.notebook, padding=8)
        self.notebook.add(search_tab, text="AnisongDB")
        self.notebook.add(anison_tab, text="anison.online")
        self.notebook.add(library_tab, text="Libreria")
        self._build_search_tab(search_tab)
        self._build_anison_tab(anison_tab)
        self._build_library_tab(library_tab)
        destination = ttk.Frame(frame)
        destination.pack(fill="x", pady=(10, 0))
        ttk.Label(destination, text="Cartella di destinazione:").pack(side="left")
        ttk.Entry(destination, textvariable=self.directory).pack(side="left", fill="x", expand=True, padx=8)
        self.register_busy(ttk.Button(destination, text="Sfoglia...", command=self.choose_directory)).pack(side="left")
        ttk.Label(frame, text="Le tracce possono essere estratti brevi. Scarica i contenuti solo se disponi "
                  "delle autorizzazioni necessarie.", foreground="#6e7781").pack(anchor="w", pady=(6, 0))
        self.notebook.bind("<<NotebookTabChanged>>", self.tab_changed)
        tab = self.settings.get("tab", 0)
        self.notebook.select(tab if tab in (0, 1, 2) else 0)
        self.set_busy(False)
        self.query_entry.focus_set()

    def tab_changed(self, event=None):
        index = self.notebook.index("current")
        if index != self.settings.get("tab", 0):
            try:
                self.settings.update(tab=index)
            except OSError:
                pass   # la scheda scelta non viene ricordata
        if index == 1 and self.anison_source() in PERIOD_SOURCES:
            self.load_seasons()
        # L'elenco della libreria viene letto la prima volta che la scheda viene aperta.
        if index == 2 and not self.library_loaded and not self.busy:
            self.load_library()

    def choose_directory(self):
        selected = filedialog.askdirectory(initialdir=self.directory.get(), parent=self)
        if selected:
            self.directory.set(selected)
            self.save_settings(directory=selected)

    def context_menu(self, table, menu_builder):
        def popup(event):
            item = table.identify_row(event.y)
            if not item:
                return
            if item not in table.selection():
                table.selection_set(item)
            table.focus(item)
            menu = tk.Menu(self, tearoff=False)
            menu_builder(menu, item)
            menu.tk_popup(event.x_root, event.y_root)
        table.bind("<Button-3>", popup)

    # --- Scheda AnisongDB ----------------------------------------------------------------------

    def _build_search_tab(self, parent):
        self.query = tk.StringVar()
        self.category = tk.StringVar(value="Anime")
        self.search_status = tk.StringVar(value="Cerca un anime, un brano o un artista.")
        search = ttk.Frame(parent)
        search.pack(fill="x")
        ttk.Label(search, text="Cerca:").pack(side="left")
        self.query_entry = ttk.Entry(search, textvariable=self.query)
        self.query_entry.pack(side="left", fill="x", expand=True, padx=8)
        self.query_entry.bind("<Return>", lambda event: self.start_search())
        self.register_busy(ttk.Combobox(search, textvariable=self.category, values=["Anime", "Tutti", *list(SEARCH_FIELDS)[1:]],
                                        state="readonly", width=14), "readonly").pack(side="left")
        for text, command in (("Cerca", self.start_search), ("Ricerca avanzata", self.toggle_advanced),
                              ("Opzioni", self.show_options), ("Colonne", self.show_columns),
                              ("Cronologia", self.show_history)):
            button = ttk.Button(search, text=text, command=command)
            button.pack(side="left", padx=(8, 0))
            if text in ("Cerca", "Opzioni"):
                self.register_busy(button)
            if text == "Ricerca avanzata":
                self.advanced_button = button
            if text == "Colonne":
                self.columns_button = button

        self.advanced = ttk.Frame(parent)
        self._build_advanced(self.advanced)

        self.table_frame = ttk.Frame(parent)
        self.table_frame.pack(fill="both", expand=True, pady=8)
        self.table = ttk.Treeview(self.table_frame, columns=COLUMN_KEYS, show="headings", selectmode="extended")
        for column in COLUMNS:
            self.table.heading(column.key, text=column.label, command=lambda name=column.key: self.sort_results(name))
            self.table.column(column.key, width=column.width, minwidth=50, stretch=False)
        self.table.tag_configure("unavailable", foreground="#8c959f")
        add_scrollbars(self.table_frame, self.table)
        self.apply_columns()
        self.table.bind("<Double-1>", lambda event: self.table.identify_row(event.y) and self.show_selected_info())
        self.context_menu(self.table, self._search_menu)

        bottom = ttk.Frame(parent)
        bottom.pack(fill="x")
        ttk.Label(bottom, textvariable=self.search_status, wraplength=850).pack(side="left", fill="x", expand=True)
        self.register_busy(ttk.Button(bottom, text="Scarica selezionati", command=self.start_download)).pack(side="right")
        self.download_stop_button = ttk.Button(bottom, text="Ferma download", command=self.request_stop_download,
                                               state="disabled")
        self.download_stop_button.pack(side="right", padx=(0, 8))
        ttk.Label(parent, text="Doppio clic su una riga per i dettagli; tasto destro per ascoltare o aprire i "
                  "collegamenti. Ctrl/Maiusc + clic per selezionare più tracce.",
                  foreground="#6e7781").pack(anchor="w", pady=(4, 0))

    def _build_advanced(self, parent):
        self.advanced_fields = {}
        fields = ttk.LabelFrame(parent, text="Campi di ricerca", padding=8)
        fields.pack(fill="x")
        for row, name in enumerate(("Anime", "Titolo", "Artista", "Compositore")):
            text, mode = tk.StringVar(), tk.StringVar(value="Partial Match")
            ttk.Label(fields, text=name).grid(row=row, column=0, sticky="w", pady=2)
            entry = ttk.Entry(fields, textvariable=text)
            entry.grid(row=row, column=1, sticky="ew", padx=8, pady=2)
            entry.bind("<Return>", lambda event: self.start_search())
            ttk.Combobox(fields, textvariable=mode, values=list(MATCH_LABELS), state="readonly",
                         width=15).grid(row=row, column=2, pady=2)
            self.advanced_fields[name] = (text, mode)
        fields.columnconfigure(1, weight=1)

        options = ttk.LabelFrame(parent, text="Opzioni di ricerca", padding=8)
        options.pack(fill="x", pady=(6, 0))
        self.and_logic = tk.BooleanVar(value=False)
        self.arrangement = tk.BooleanVar(value=True)
        self.include_no_links = tk.BooleanVar(value=True)
        self.ignore_duplicate = tk.BooleanVar(value=False)
        for column, (variable, text) in enumerate((
                (self.and_logic, "Tutti i campi (AND), altrimenti almeno uno (OR)"),
                (self.arrangement, "Includi arrangiamenti nella ricerca compositore"),
                (self.include_no_links, "Includi brani senza collegamenti"),
                (self.ignore_duplicate, "Ignora duplicati"))):
            ttk.Checkbutton(options, text=text, variable=variable).grid(row=column // 2, column=column % 2,
                                                                        sticky="w", padx=(0, 16))
        numbers = ttk.Frame(options)
        numbers.grid(row=2, column=0, columnspan=2, sticky="w", pady=(4, 0))
        self.max_other = tk.StringVar(value="99")
        self.group_size = tk.StringVar(value="0")
        ttk.Label(numbers, text="Max altri artisti").pack(side="left")
        ttk.Spinbox(numbers, from_=0, to=99, textvariable=self.max_other, width=5).pack(side="left", padx=(4, 16))
        ttk.Label(numbers, text="Min membri gruppo").pack(side="left")
        ttk.Spinbox(numbers, from_=0, to=99, textvariable=self.group_size, width=5).pack(side="left", padx=4)

        filters = ttk.LabelFrame(parent, text="Song Filters", padding=8)
        filters.pack(fill="x", pady=(6, 0))
        self.filter_vars = {}
        for column, (group, title, values) in enumerate(FILTER_DEFS):
            box = ttk.LabelFrame(filters, text=title, padding=4)
            box.grid(row=0, column=column, sticky="nw", padx=(0, 8))
            self.filter_vars[group] = []
            for value, text in values:
                variable = tk.BooleanVar(value=True)
                ttk.Checkbutton(box, text=text, variable=variable).pack(anchor="w")
                self.filter_vars[group].append((value, variable))
        ranges = ttk.Frame(filters)
        ranges.grid(row=0, column=len(FILTER_DEFS), sticky="nw")
        self.season_range = tk.StringVar()
        self.difficulty_range = tk.StringVar()
        ttk.Label(ranges, text="Season (es. Spring 2020 - Fall 2024)").pack(anchor="w")
        ttk.Entry(ranges, textvariable=self.season_range, width=28).pack(anchor="w", pady=(0, 6))
        ttk.Label(ranges, text="Difficulty (es. 0 - 100)").pack(anchor="w")
        ttk.Entry(ranges, textvariable=self.difficulty_range, width=28).pack(anchor="w")

    def toggle_advanced(self):
        if self.advanced.winfo_ismapped():
            self.advanced.pack_forget()
            self.advanced_button.configure(text="Ricerca avanzata")
        else:
            self.advanced.pack(fill="x", pady=(8, 0), before=self.table_frame)
            self.advanced_button.configure(text="Ricerca semplice")

    def advanced_payload(self):
        filters = {group: [value for value, variable in values if variable.get()]
                   for group, values in self.filter_vars.items()}
        if "standard" in filters["song_categories"]:
            filters["song_categories"].append("other")
        filters["season"] = self.season_range.get()
        filters["difficulty"] = self.difficulty_range.get()
        try:
            max_other, group_size = int(self.max_other.get()), int(self.group_size.get())
        except ValueError:
            raise ValueError("Il numero di artisti e membri deve essere un intero tra 0 e 99.") from None
        return {"fields": {name: {"text": text.get(), "mode": MATCH_LABELS[mode.get()]}
                           for name, (text, mode) in self.advanced_fields.items()},
                "filters": filters, "and_logic": self.and_logic.get(), "arrangement": self.arrangement.get(),
                "include_no_links": self.include_no_links.get(), "ignore_duplicate": self.ignore_duplicate.get(),
                "max_other_artist": max_other, "group_granularity": group_size}

    def apply_columns(self):
        shown = [key for key in self.column_order if key in self.visible_columns]
        self.table.configure(displaycolumns=shown)
        self.columns_button.configure(text=f"Colonne ({len(shown)}/{len(COLUMNS)})")

    def show_columns(self):
        def save():
            self.save_settings(columns=[key for key in self.column_order if key in self.visible_columns],
                               column_order=self.column_order)
            self.apply_columns()
        self.columns_dialog(self.column_order, self.visible_columns, {column.key: column.label for column in COLUMNS},
                            save, "Scegli le colonne da mostrare e usa le frecce per riordinarle.")

    def apply_library_columns(self):
        shown = [key for key in self.library_column_order if key in self.library_visible_columns]
        self.library_table.configure(displaycolumns=[*shown, "outcome"])
        self.library_columns_button.configure(text=f"Colonne ({len(shown)}/{len(LIBRARY_COLUMN_KEYS)})")
        self.fit_library_columns()

    def fit_library_columns(self):
        """Allarga le colonne visibili della Libreria per usare tutto lo spazio della tabella (Esito escluso)."""
        table = self.library_table
        self.library_fit_width = table.winfo_width()
        available = self.library_fit_width - 4
        if available <= 1:
            return   # tabella non ancora disegnata: si ricalcola con <Configure>
        body, heading = tkfont.nametofont("TkDefaultFont"), tkfont.nametofont("TkHeadingFont")
        shown = [key for key in self.library_column_order if key in self.library_visible_columns]
        rows = [table.item(item, "values") for item in table.get_children()]
        index = {key: position for position, (key, _, _) in enumerate(LIBRARY_COLUMNS)}
        naturals = {}
        for key in shown:
            texts = {str(values[index[key]]) for values in rows if len(values) > index[key]}
            naturals[key] = max([heading.measure(table.heading(key, "text")), *map(body.measure, texts)]) + 20
        limits = {key: width for key, _, width in LIBRARY_COLUMNS}
        widths = fit_column_widths(naturals, available - limits["outcome"], limits)
        for key, width in widths.items():
            table.column(key, width=max(int(width), 40))

    def show_library_columns(self):
        def save():
            self.save_settings(library_columns=[key for key in self.library_column_order
                                                if key in self.library_visible_columns],
                               library_column_order=self.library_column_order)
            self.apply_library_columns()
        labels = {key: label for key, label, _ in LIBRARY_COLUMNS}
        self.columns_dialog(self.library_column_order, self.library_visible_columns, labels, save,
                            "Scegli le colonne da mostrare e usa le frecce per riordinarle; "
                            "la colonna Esito resta sempre visibile e in fondo.")

    def columns_dialog(self, column_order, visible_columns, labels, save, text):
        """Finestra per scegliere e riordinare le colonne; modifica sul posto column_order e visible_columns."""
        dialog = self.new_dialog("Colonne visibili")
        frame = ttk.Frame(dialog, padding=16)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text=text, wraplength=360).pack(anchor="w")
        rows = ttk.Frame(frame)
        rows.pack(fill="both", pady=8)

        def toggle(key, variable):
            if variable.get():
                visible_columns.add(key)
            elif len(visible_columns) > 1:
                visible_columns.discard(key)
            else:
                variable.set(True)
                messagebox.showwarning("Colonne", "Deve restare visibile almeno una colonna.", parent=dialog)
                return
            save()

        def move(key, step):
            index = column_order.index(key)
            column_order[index], column_order[index + step] = column_order[index + step], column_order[index]
            save()
            render()

        def render():
            for child in rows.winfo_children():
                child.destroy()
            for index, key in enumerate(column_order):
                variable = tk.BooleanVar(value=key in visible_columns)
                ttk.Checkbutton(rows, text=labels[key], variable=variable,
                                command=lambda k=key, v=variable: toggle(k, v)).grid(row=index, column=0, sticky="w")
                up = ttk.Button(rows, text="↑", width=3, command=lambda k=key: move(k, -1))
                down = ttk.Button(rows, text="↓", width=3, command=lambda k=key: move(k, 1))
                up.grid(row=index, column=1, padx=(12, 2))
                down.grid(row=index, column=2)
                if index == 0:
                    up.state(["disabled"])
                if index == len(column_order) - 1:
                    down.state(["disabled"])
            rows.columnconfigure(0, weight=1)
        render()
        ttk.Button(frame, text="Chiudi", command=dialog.destroy).pack(anchor="e")
        self.show_dialog(dialog, modal=True)

    def reset_sort(self):
        self.sort_column = None
        self.sort_ascending = True
        for column in COLUMNS:
            self.table.heading(column.key, text=column.label)

    def sort_results(self, column):
        self.sort_ascending = not self.sort_ascending if self.sort_column == column else True
        self.sort_column = column
        for item in COLUMNS:
            marker = (" ▲" if self.sort_ascending else " ▼") if item.key == column else ""
            self.table.heading(item.key, text=item.label + marker)
        rows = self.table.get_children()
        available = [item for item in rows if self.table.set(item, column) not in ("", "—")]
        missing = [item for item in rows if self.table.set(item, column) in ("", "—")]
        available.sort(key=lambda item: natural_key(self.table.set(item, column)), reverse=not self.sort_ascending)
        for index, item in enumerate(available + missing):
            self.table.move(item, "", index)

    def selected_song(self):
        item = self.table.focus() or next(iter(self.table.selection()), "")
        return self.songs[int(item)] if item else None

    def show_selected_info(self):
        song = self.selected_song()
        if song:
            self.show_info(song)

    def _search_menu(self, menu, item):
        song = self.songs[int(item)]
        menu.add_command(label="Dettagli traccia", command=lambda: self.show_info(song))
        self._media_menu(menu, song)

    def _media_menu(self, menu, song):
        url = playable_url(song)
        menu.add_command(label="Ascolta nel browser", command=lambda: open_url(url),
                         state="normal" if url else "disabled")
        links = list_links(song) + media_links(song)
        if links:
            menu.add_separator()
            for label, link in links:
                menu.add_command(label=f"Apri {label}", command=lambda u=link: open_url(u))

    def start_search(self):
        if self.busy:
            return
        if self.advanced.winfo_ismapped():
            try:
                payload = self.advanced_payload()
            except ValueError as exc:
                messagebox.showwarning("Ricerca", str(exc), parent=self)
                return
            work = lambda: advanced_search(payload)
        else:
            query, category = self.query.get().strip(), self.category.get()
            if not query:
                messagebox.showwarning("Ricerca", "Inserisci un termine di ricerca.", parent=self)
                return
            work = lambda: search_songs(query, category)
        self.search_status.set("Ricerca in corso...")
        self.run_task(work, self.show_results, self.search_failed)

    def search_failed(self, exc):
        self.search_status.set("Ricerca non riuscita.")
        messagebox.showerror("Ricerca", str(exc), parent=self)

    def show_results(self, songs):
        self.songs = songs
        self.table.delete(*self.table.get_children())
        self.reset_sort()
        for index, song in enumerate(songs):
            self.table.insert("", "end", iid=str(index), values=column_values(song, index, self.language),
                              tags=() if has_source(song) else ("unavailable",))
        self.search_status.set(f"{len(songs)} risultati. Seleziona una o più tracce." if songs
                               else "Nessun risultato trovato.")

    def refresh_anime_names(self):
        for index, song in enumerate(self.songs):
            self.table.set(str(index), "anime", display(anime_name(song, self.language)))
        if self.sort_column == "anime":
            self.reset_sort()

    def start_download(self):
        if self.busy:
            return
        items = sorted(self.table.selection(), key=self.table.index)
        selected = [(int(item) + 1, self.songs[int(item)]) for item in items]
        available = [(number, song) for number, song in selected if has_source(song)]
        if not available:
            messagebox.showwarning("Download", "Seleziona almeno una traccia disponibile." if selected
                                   else "Seleziona almeno una traccia.", parent=self)
            return
        directory = self.checked_directory()
        if directory is None:
            return
        unavailable = len(selected) - len(available)
        settings = (self.output_format, self.filename_template, self.language)
        title_tag, cover = self.title_tag, self.cover

        def work():
            errors = []
            completed = skipped = processed = 0
            for index, (number, song) in enumerate(available, 1):
                if self.stop_download.is_set():
                    break
                processed += 1
                title = str(song.get("songName") or "Senza titolo")
                self.ui(self.start_progress, self.search_status, f"Download {index}/{len(available)}: {title}")
                try:
                    entry = download_with_history(self.history, song, directory, *settings, number,
                                                  title_tag=title_tag, cover=cover)
                    if entry["status"] == STATUS_SKIPPED:
                        skipped += 1
                    else:
                        completed += 1
                except Exception as exc:
                    errors.append(f"{title}: {exc}")
                self.ui(self.refresh_history)
            return completed, skipped, processed, errors

        def done(result):
            self.download_stop_button.configure(state="disabled")
            completed, skipped, processed, errors = result
            stopped = processed < len(available)
            summary = (f"{'Download interrotti' if stopped else 'Download terminati'}: {completed} scaricati, "
                       f"{skipped} saltati perché già presenti, {len(errors)} non riusciti (su {len(available)}"
                       f"{f'; {len(available) - processed} non scaricati' if stopped else ''})"
                       f"{f'; {unavailable} tracce senza file ignorate' if unavailable else ''}. "
                       "Dettagli nella cronologia.")
            self.search_status.set(summary)
            if errors:
                messagebox.showerror("Download", summary + "\n\n" + "\n".join(errors), parent=self)
            self.show_history()

        def failed(exc):
            self.download_stop_button.configure(state="disabled")
            self.search_failed(exc)
        self.stop_download.clear()
        self.run_task(work, done, failed)
        self.download_stop_button.configure(state="normal")

    def request_stop_download(self):
        self.stop_download.set()
        self.download_stop_button.configure(state="disabled")
        self.search_status.set("Interruzione dei download dopo il brano in corso...")

    # --- Finestre condivise --------------------------------------------------------------------

    def show_options(self):
        if self.busy:
            return
        dialog = self.new_dialog("Opzioni di output")
        frame = ttk.Frame(dialog, padding=16)
        frame.pack(fill="both", expand=True)
        output_format = tk.StringVar(value=self.output_format)
        template = tk.StringVar(value=self.filename_template)
        language = tk.StringVar(value=next(label for label, code in LANGUAGES.items() if code == self.language))
        ttk.Label(frame, text="Formato audio").pack(anchor="w")
        ttk.Combobox(frame, textvariable=output_format, values=OUTPUT_FORMATS,
                     state="readonly").pack(fill="x", pady=(4, 12))
        ttk.Label(frame, text="Modello nome file (senza estensione)").pack(anchor="w")
        ttk.Entry(frame, textvariable=template, width=60).pack(fill="x", pady=(4, 12))
        ttk.Label(frame, text="Nome anime visualizzato").pack(anchor="w")
        ttk.Combobox(frame, textvariable=language, values=list(LANGUAGES),
                     state="readonly").pack(fill="x", pady=(4, 12))
        title_tag = tk.StringVar(value=next(label for label, code in TITLE_TAG_LABELS.items()
                                            if code == self.title_tag))
        ttk.Label(frame, text="Titolo nei metadati").pack(anchor="w")
        ttk.Combobox(frame, textvariable=title_tag, values=list(TITLE_TAG_LABELS),
                     state="readonly").pack(fill="x", pady=(4, 12))
        cover = tk.BooleanVar(value=self.cover)
        ttk.Checkbutton(frame, text="Copertina dell'anime nei metadati (da AniList o Kitsu)",
                        variable=cover).pack(anchor="w", pady=(0, 12))
        ttk.Label(frame, text="Segnaposto disponibili (stessi nomi delle colonne): "
                  + ", ".join("{" + name + "}" for name in TEMPLATE_COLUMNS) + ".",
                  wraplength=460).pack(anchor="w")
        ttk.Label(frame, text="Esempio: {Anime} - {Song Name} - {Artist}. L'estensione viene aggiunta "
                  "automaticamente. Le opzioni vengono salvate e valgono anche ai successivi avvii.",
                  wraplength=460).pack(anchor="w", pady=8)

        def save():
            try:
                validate_options(output_format.get(), template.get())
            except ValueError as exc:
                messagebox.showerror("Opzioni", str(exc), parent=dialog)
                return
            self.output_format = output_format.get()
            self.filename_template = template.get()
            changed = LANGUAGES[language.get()] != self.language
            self.language = LANGUAGES[language.get()]
            self.title_tag = TITLE_TAG_LABELS[title_tag.get()]
            self.cover = cover.get()
            self.save_settings(format=self.output_format, template=self.filename_template, language=self.language,
                               title_tag=self.title_tag, cover=self.cover)
            if changed:
                self.refresh_anime_names()
            dialog.destroy()

        buttons = ttk.Frame(frame)
        buttons.pack(anchor="e", pady=(8, 0))
        ttk.Button(buttons, text="Annulla", command=dialog.destroy).pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text="Salva", command=save).pack(side="left")
        self.show_dialog(dialog, modal=True)

    def show_info(self, song, parent=None):
        dialog = self.new_dialog(song.get("songName") or "Dettagli traccia", parent)
        frame = ttk.Frame(dialog, padding=12)
        frame.pack(fill="both", expand=True)
        text = tk.Text(frame, wrap="word", relief="flat", padx=8, pady=8, cursor="arrow")
        scrollbar = ttk.Scrollbar(frame, orient="vertical", command=text.yview)
        text.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        text.pack(side="left", fill="both", expand=True)
        text.tag_configure("heading", font=self.bold, spacing1=10, spacing3=4)
        text.tag_configure("label", font=self.bold)
        text.tag_configure("link", foreground="#0969da", underline=True)
        text.tag_bind("link", "<Enter>", lambda event: text.configure(cursor="hand2"))
        text.tag_bind("link", "<Leave>", lambda event: text.configure(cursor="arrow"))
        alt = song.get("animeAltName")
        groups = (
            ("Anime", (("English", song.get("animeENName")), ("Japanese", song.get("animeJPName")),
                       ("Alt Title", ", ".join(map(str, alt)) if isinstance(alt, list) else ""),
                       ("Season", song.get("animeVintage")), ("Type", song.get("animeType")),
                       ("Category", song.get("animeCategory")), ("ANN ID", song.get("annId")))),
            ("Song", (("Song Name", song.get("songName")), ("Song Type", song.get("songType")),
                      ("Artist", song.get("songArtist")), ("Composer", song.get("songComposer")),
                      ("Arranger", song.get("songArranger")), ("Difficulty", song.get("songDifficulty")),
                      ("Broadcast", broadcast(song)), ("Performance", song.get("songCategory")),
                      ("ANN Song ID", song.get("annSongId")), ("AMQ Song ID", song.get("amqSongId")),
                      ("Length (s)", song.get("songLength")), ("Sorgente", source_label(song) or "Non disponibile"))),
        )
        for title, fields in groups:
            text.insert("end", title + "\n", "heading")
            for label, value in fields:
                text.insert("end", f"{label}: ", "label")
                text.insert("end", display(value) + "\n")
        for index, (title, links) in enumerate((("Anime Lists", list_links(song)), ("Links", media_links(song)))):
            text.insert("end", title + "\n", "heading")
            for number, (label, url) in enumerate(links):
                tag = f"link-{index}-{number}"
                text.insert("end", label, ("link", tag))
                text.tag_bind(tag, "<Button-1>", lambda event, u=url: open_url(u))
                text.insert("end", "   ")
            text.insert("end", ("" if links else "—") + "\n")
        for title, key in (("Artists", "artists"), ("Composers", "composers"), ("Arrangers", "arrangers")):
            text.insert("end", title + "\n", "heading")
            people = song.get(key)
            credits = "; ".join(filter(None, map(credit_text, people))) if isinstance(people, list) else ""
            text.insert("end", (credits or "—") + "\n")
        text.configure(state="disabled")
        buttons = ttk.Frame(dialog, padding=(12, 0, 12, 12))
        buttons.pack(fill="x")
        url = playable_url(song)
        play = ttk.Button(buttons, text="Ascolta nel browser", command=lambda: open_url(url))
        play.pack(side="left")
        if not url:
            play.state(["disabled"])
        ttk.Button(buttons, text="Chiudi", command=dialog.destroy).pack(side="right")
        # Aperta da una finestra modale (scelta della traccia) deve essere modale anche lei per ricevere i clic.
        self.show_dialog(dialog, parent, size=(640, 620), modal=parent is not None)

    def refresh_history(self):
        if self.history_refresh is not None and self.history_window is not None and self.history_window.winfo_exists():
            self.history_refresh()

    def show_history(self):
        if self.history_window is not None and self.history_window.winfo_exists():
            self.history_refresh()
            self.history_window.lift()
            return
        dialog = self.history_window = self.new_dialog("Cronologia download")
        frame = ttk.Frame(dialog, padding=12)
        frame.pack(fill="both", expand=True)
        top = ttk.Frame(frame)
        top.pack(fill="x")
        summary = tk.StringVar()
        ttk.Label(top, textvariable=summary).pack(side="left")
        filters = {"Tutti": "", "Scaricati": "scaricato", "Saltati (duplicati)": "saltato",
                   "Non riusciti": "non riuscito"}
        shown = tk.StringVar(value="Tutti")
        filter_box = ttk.Combobox(top, textvariable=shown, values=list(filters), state="readonly", width=20)
        filter_box.pack(side="right")
        ttk.Label(top, text="Mostra").pack(side="right", padx=(0, 6))
        columns = (("time", "Data", 140), ("status", "Esito", 90), ("title", "Titolo", 200),
                   ("artist", "Artista", 160), ("anime", "Anime", 160), ("details", "File / Dettagli", 320))
        table_frame = ttk.Frame(frame)
        table_frame.pack(fill="both", expand=True, pady=8)
        table = ttk.Treeview(table_frame, columns=[column[0] for column in columns], show="headings")
        for name, title, width in columns:
            table.heading(name, text=title)
            table.column(name, width=width, minwidth=60, stretch=False)
        for status, color in (("scaricato", "#1a7f37"), ("saltato", "#9a6700"), ("non riuscito", "#cf222e")):
            table.tag_configure(status, foreground=color)
        add_scrollbars(table_frame, table)
        entries = []

        def render():
            table.delete(*table.get_children())
            wanted = filters[shown.get()]
            for entry in entries:
                status = str(entry.get("status") or "")
                if wanted and status != wanted:
                    continue
                title = entry.get("title") or (f"ANN Song ID {entry['annSongId']}" if entry.get("annSongId") else "")
                details = " — ".join(str(value) for value in (entry.get("file"), entry.get("message")) if value)
                table.insert("", "end", tags=(status,), values=(
                    str(entry.get("time", "")).replace("T", " "), status.capitalize(), title,
                    entry.get("artist", ""), entry.get("anime", ""), details))

        def refresh():
            try:
                entries[:] = self.history.entries()
            except OSError as exc:
                summary.set(f"Impossibile leggere la cronologia: {exc}")
                return
            counts = {}
            for entry in entries:
                counts[entry.get("status")] = counts.get(entry.get("status"), 0) + 1
            summary.set(f"{counts.get('scaricato', 0)} scaricati, {counts.get('saltato', 0)} saltati, "
                        f"{counts.get('non riuscito', 0)} non riusciti" if entries else "Nessun download registrato.")
            render()

        def clear():
            if self.busy:
                messagebox.showwarning("Cronologia", "Attendi la fine dei download in corso.", parent=dialog)
                return
            if messagebox.askyesno("Cronologia", "Svuotare la cronologia? I file scaricati restano nella cartella "
                                   "e i duplicati verranno comunque riconosciuti dal nome del file.", parent=dialog):
                try:
                    self.history.clear()
                except OSError as exc:
                    messagebox.showerror("Cronologia", str(exc), parent=dialog)
                refresh()

        filter_box.bind("<<ComboboxSelected>>", lambda event: render())
        buttons = ttk.Frame(frame)
        buttons.pack(anchor="e")
        ttk.Button(buttons, text="Aggiorna", command=refresh).pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text="Svuota cronologia", command=clear).pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text="Chiudi", command=dialog.destroy).pack(side="left")
        self.history_refresh = refresh
        refresh()
        self.show_dialog(dialog, size=(1000, 480))

    # --- Scheda anison.online ------------------------------------------------------------------

    def _build_anison_tab(self, parent):
        self.source_labels = {label: key for key, label in ANISON_SOURCES}
        self.category_labels = {label: key for key, label in ARTIST_CATEGORIES}
        saved_source = self.settings.get("anison_source", "ranking")
        source_label_text = dict(ANISON_SOURCES).get(saved_source, ANISON_SOURCES[0][1])
        self.source_var = tk.StringVar(value=source_label_text)
        self.anison_query = tk.StringVar()
        self.period_var = tk.StringVar()
        self.category_var = tk.StringVar(value=ARTIST_CATEGORIES[0][1])
        self.anison_status = tk.StringVar(value="Cerca i brani su anison.online: per ognuno viene proposta la "
                                          "traccia più simile di AnisongDB, da cui avviene il download.")
        self.anison_count = tk.StringVar(value="Nessuna ricerca effettuata")
        self.top_count = tk.StringVar(value="10")

        form = ttk.Frame(parent)
        form.pack(fill="x")
        ttk.Label(form, text="Fonte:").grid(row=0, column=0, sticky="w")
        source_box = self.register_busy(ttk.Combobox(form, textvariable=self.source_var, state="readonly", width=26,
                                                     values=[label for _, label in ANISON_SOURCES]), "readonly")
        source_box.grid(row=0, column=1, padx=(4, 12))
        source_box.bind("<<ComboboxSelected>>", lambda event: self.update_source())
        self.query_label = ttk.Label(form)
        self.query_label.grid(row=0, column=2, sticky="w")
        self.anison_entry = ttk.Entry(form, textvariable=self.anison_query)
        self.anison_entry.grid(row=0, column=3, sticky="ew", padx=(4, 12))
        self.anison_entry.bind("<Return>", lambda event: self.start_anison_search())
        self.period_label = ttk.Label(form)
        self.period_label.grid(row=0, column=4, sticky="w")
        self.period_box = ttk.Combobox(form, textvariable=self.period_var, state="readonly", width=24, height=25)
        self.period_box.grid(row=0, column=5, sticky="ew", padx=(4, 12))
        self.category_label = ttk.Label(form, text="Categoria artista:")
        self.category_label.grid(row=0, column=6, sticky="w")
        self.category_box = ttk.Combobox(form, textvariable=self.category_var, state="readonly", width=28,
                                         values=[label for _, label in ARTIST_CATEGORIES])
        self.category_box.grid(row=0, column=7, padx=(4, 12))
        buttons = ttk.Frame(form)
        buttons.grid(row=0, column=8)
        self.register_busy(ttk.Button(buttons, text="Cerca", command=self.start_anison_search)).pack(side="left")
        self.register_busy(ttk.Button(buttons, text="Opzioni", command=self.show_options)).pack(side="left", padx=(8, 0))
        ttk.Button(buttons, text="Cronologia", command=self.show_history).pack(side="left", padx=(8, 0))
        form.columnconfigure(3, weight=1)
        form.columnconfigure(5, weight=1)

        actions = ttk.Frame(parent)
        actions.pack(fill="x", pady=(8, 0))
        ttk.Label(actions, textvariable=self.anison_count).pack(side="left")
        self.register_busy(ttk.Button(actions, text="Scarica selezionati",
                                      command=self.start_anison_download)).pack(side="right")
        self.stop_button = ttk.Button(actions, text="Ferma ricerca", command=self.request_stop_matching,
                                      state="disabled")
        self.stop_button.pack(side="right", padx=(0, 8))
        self.register_busy(ttk.Button(actions, text="Trova su AnisongDB",
                                      command=self.start_matching)).pack(side="right", padx=(0, 8))
        self.register_busy(ttk.Button(actions, text="Scegli traccia...",
                                      command=self.choose_focused)).pack(side="right", padx=(0, 8))
        self.register_busy(ttk.Button(actions, text="Seleziona", command=self.select_top)).pack(side="right", padx=(0, 16))
        self.register_busy(ttk.Spinbox(actions, from_=1, to=999, textvariable=self.top_count,
                                       width=5)).pack(side="right", padx=4)
        ttk.Label(actions, text="Primi").pack(side="right")

        table_frame = ttk.Frame(parent)
        table_frame.pack(fill="both", expand=True, pady=8)
        columns = (("number", "#", 45), ("match", "Traccia AnisongDB", 420), ("title", "Titolo", 220),
                   ("anime", "Anime", 200), ("artist", "Artista", 180), ("type", "Tipo", 90))
        self.anison_table = ttk.Treeview(table_frame, columns=[column[0] for column in columns],
                                         show="headings", selectmode="extended")
        for name, title, width in columns:
            self.anison_table.heading(name, text=title)
            self.anison_table.column(name, width=width, minwidth=40, stretch=False)
        for status, color in STATUS_COLORS.items():
            self.anison_table.tag_configure(status, foreground=color)
        add_scrollbars(table_frame, self.anison_table)
        self.anison_table.bind("<Double-1>", lambda event: self.anison_table.identify_row(event.y)
                               and self.choose_focused())
        self.context_menu(self.anison_table, self._anison_menu)

        bottom = ttk.Frame(parent)
        bottom.pack(fill="x")
        ttk.Label(bottom, textvariable=self.anison_status, wraplength=850).pack(side="left", fill="x", expand=True)
        self.more_button = ttk.Button(bottom, text="Carica altri risultati", command=self.load_more)
        self.more_button.pack(side="right")
        ttk.Label(parent, text="Doppio clic su un brano per scegliere o cercare a mano la traccia AnisongDB; tasto "
                  "destro per ascoltarla, vederne i dettagli o aprire il brano su anison.online.",
                  foreground="#6e7781").pack(anchor="w", pady=(4, 0))
        self.update_source(save=False)

    def anison_source(self):
        return self.source_labels.get(self.source_var.get(), "ranking")

    def update_source(self, save=True):
        source = self.anison_source()
        for widget, shown in ((self.query_label, source in QUERY_MODES), (self.anison_entry, source in QUERY_MODES),
                              (self.period_label, source in PERIOD_SOURCES), (self.period_box, source in PERIOD_SOURCES),
                              (self.category_label, source == "ranking"), (self.category_box, source == "ranking")):
            widget.grid() if shown else widget.grid_remove()
        if source in QUERY_MODES:
            self.query_label.configure(text=QUERY_MODES[source] + ":")
        self.period_label.configure(text="Classifica:" if source == "ranking" else "Stagione:")
        if source in PERIOD_SOURCES:
            self.render_periods()
            if self.notebook.index("current") == 1:
                self.load_seasons()
        if save:
            try:
                self.settings.update(anison_source=source)
            except OSError:
                pass   # fonte non ricordata

    def load_seasons(self):
        if self.seasons_state != "idle":
            return
        self.seasons_state = "loading"
        self.period_box.configure(values=[])
        self.period_var.set("Caricamento...")

        def worker():
            try:
                years = seasons()
            except Exception as exc:
                self.ui(self._seasons_failed, exc)
            else:
                self.ui(self._seasons_loaded, years)
        threading.Thread(target=worker, daemon=True).start()

    def _seasons_loaded(self, years):
        self.season_years = years
        self.seasons_state = "loaded"
        self.render_periods()

    def _seasons_failed(self, exc):
        self.seasons_state = "idle"
        self.period_var.set("Stagioni non disponibili")
        self.anison_status.set(f"Impossibile caricare le stagioni: {exc}")

    def render_periods(self):
        if self.seasons_state != "loaded":
            return
        previous = self.period_map.get(self.period_var.get())
        options = period_options(self.season_years, self.anison_source() == "ranking")
        self.period_map = dict(options)
        self.period_box.configure(values=[label for label, _ in options])
        values = {value: label for label, value in options}
        self.period_var.set(values.get(previous) or values.get(default_period(self.season_years), ""))

    def anison_request(self):
        source = self.anison_source()
        if source not in PERIOD_SOURCES:
            return source, self.anison_query.get()
        period = self.period_map.get(self.period_var.get(), "")
        return "url", period_query(source, period, self.category_labels.get(self.category_var.get(), ""))

    def start_anison_search(self):
        if self.busy:
            return
        try:
            request = self.anison_request()
        except ValueError as exc:
            messagebox.showwarning("anison.online", str(exc), parent=self)
            return
        self.load_list(request, append=False)

    def load_more(self):
        if self.next_url and not self.busy:
            self.load_list(("url", self.next_url), append=True)

    def load_list(self, request, append):
        if self.busy:
            return
        self.anison_status.set("Caricamento da anison.online...")

        def done(data):
            if not append:
                self.anison_table.delete(*self.anison_table.get_children())
                self.anison_rows = []
                self.choices.clear()   # una nuova lista riparte dagli abbinamenti automatici
            known = {state["song"]["id"] for state in self.anison_rows}
            for song in data["songs"]:
                if song["id"] in known:
                    continue
                known.add(song["id"])
                self.add_anison_row(song)
            self.next_url = data.get("next")
            self.set_busy(False)
            self.anison_count.set(f"{len(self.anison_rows)} brani")
            self.anison_status.set("Seleziona i brani e usa «Trova su AnisongDB» per controllare le corrispondenze, "
                                   "oppure scaricali direttamente." if self.anison_rows
                                   else "Nessun brano trovato in questa pagina.")
            if not append and self.anison_rows:
                self.anison_table.see(self.anison_rows[0]["iid"])

        def failed(exc):
            self.anison_status.set("Caricamento non riuscito.")
            messagebox.showerror("anison.online", str(exc), parent=self)
        self.run_task(lambda: list_source(*request), done, failed)

    def add_anison_row(self, song):
        state = {"song": song, "number": len(self.anison_rows) + 1, "candidates": None, "choice": None,
                 "status": "attesa", "iid": str(len(self.anison_rows))}
        if song["id"] in self.match_cache:
            apply_candidates(state, self.match_cache[song["id"]], MATCH_THRESHOLD, self.choices.get(song["id"]))
        elif self.choices.get(song["id"]):
            apply_candidates(state, [], MATCH_THRESHOLD, self.choices.get(song["id"]))
        self.anison_rows.append(state)
        self.anison_table.insert("", "end", iid=state["iid"])
        self.render_anison_row(state)

    def render_anison_row(self, state):
        song = state["song"]
        self.anison_table.item(state["iid"], tags=(state["status"],), values=(
            state["number"], match_text(state), display(song.get("title")), display(song.get("anime")),
            display(song.get("artist")), display(song.get("type"))))

    def selected_states(self):
        selection = set(self.anison_table.selection())
        return [state for state in self.anison_rows if state["iid"] in selection]

    def focused_state(self):
        item = self.anison_table.focus() or next(iter(self.anison_table.selection()), "")
        return self.anison_rows[int(item)] if item else None

    def select_top(self):
        try:
            limit = int(self.top_count.get())
            if limit < 1:
                raise ValueError
        except ValueError:
            messagebox.showwarning("Selezione", "Indica quanti brani selezionare (almeno 1).", parent=self)
            return
        self.anison_table.selection_set([state["iid"] for state in self.anison_rows[:limit]])

    def _anison_menu(self, menu, item):
        state = self.anison_rows[int(item)]
        song, candidate = state["song"], chosen(state)
        busy = "disabled" if self.busy else "normal"
        menu.add_command(label="Scegli traccia AnisongDB...", command=lambda: self.open_choice_dialog(state), state=busy)
        menu.add_command(label="Dettagli traccia scelta", state="normal" if candidate else "disabled",
                         command=lambda: self.show_info(candidate["song"]))
        url = playable_url(candidate["song"]) if candidate else ""
        menu.add_command(label="Ascolta traccia scelta nel browser", command=lambda: open_url(url),
                         state="normal" if url else "disabled")
        menu.add_separator()
        menu.add_command(label="Apri su anison.online", command=lambda: open_url(song.get("url")),
                         state="normal" if song.get("url") else "disabled")
        menu.add_command(label="Mostra tutti i brani di questo anime", state=busy if song.get("animeId") else "disabled",
                         command=lambda: self.load_list(("url", f"/en/anime/{song['animeId']}"), append=False))

    def choose_focused(self):
        state = self.focused_state()
        if state is None:
            messagebox.showwarning("Traccia AnisongDB", "Seleziona un brano.", parent=self)
        elif not self.busy:
            self.open_choice_dialog(state)

    def save_choice(self, state):
        self.choices.set(state["song"]["id"], chosen(state), state["status"])

    def use_candidate(self, state, candidate, status):
        candidates = state["candidates"] or []
        index = next((i for i, item in enumerate(candidates) if candidate_id(item) == candidate_id(candidate)), None)
        if index is None:
            candidates.insert(0, candidate)
            index = 0
        state["candidates"], state["choice"], state["status"] = candidates, index, status
        self.save_choice(state)
        self.render_anison_row(state)

    def exclude_song(self, state):
        state["choice"], state["status"] = None, "esclusa"
        if state["candidates"] is None:
            state["candidates"] = []
        self.save_choice(state)
        self.render_anison_row(state)

    def open_choice_dialog(self, state):
        """Candidati trovati automaticamente e ricerca manuale su AnisongDB per un brano di anison.online."""
        song = state["song"]
        details = f" ({song.get('anime')}{', ' + song['type'] if song.get('type') else ''})" if song.get("anime") else ""

        def use(candidate):
            self.use_candidate(state, candidate, "scelta" if candidate["score"] is not None else "manuale")
        self.track_search_dialog(
            f"Brano su anison.online: {song.get('title') or '—'} — {song.get('artist') or '—'}{details}",
            reference=song, fields=(strip_brackets(song.get("title")) or song.get("title") or "", song.get("anime") or "", ""),
            hint=f" Artista su anison.online: {song['artist']}." if song.get("artist") else "",
            candidates=state["candidates"] or [], current=chosen(state), on_use=use,
            usable=has_source, unusable_message="Nessun file disponibile per questa traccia.",
            extra=("Nessuna (non scaricare)", lambda: self.exclude_song(state)))

    def track_search_dialog(self, heading, reference, fields, hint, candidates, current, on_use, usable,
                            unusable_message, extra=None):
        """Finestra di ricerca manuale su AnisongDB (schede anison.online e Libreria).

        reference ({"title", "artist"}) ordina i risultati per somiglianza; on_use riceve il candidato scelto,
        usable(traccia) dice se si può scegliere; extra è un pulsante facoltativo (testo, funzione)."""
        dialog = self.new_dialog("Scegli la traccia su AnisongDB")
        frame = ttk.Frame(dialog, padding=12)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text=heading, font=self.bold, wraplength=960).pack(anchor="w")
        form = ttk.Frame(frame)
        form.pack(fill="x", pady=8)
        title, anime, artist = (tk.StringVar(value=value) for value in fields)
        and_logic = tk.BooleanVar(value=True)
        for column, (label, variable) in enumerate((("Titolo", title), ("Anime", anime), ("Artista", artist))):
            ttk.Label(form, text=label).grid(row=0, column=column * 2, sticky="w")
            entry = ttk.Entry(form, textvariable=variable)
            entry.grid(row=0, column=column * 2 + 1, sticky="ew", padx=(4, 12))
            entry.bind("<Return>", lambda event: search())
            form.columnconfigure(column * 2 + 1, weight=1)
        search_button = ttk.Button(form, text="Cerca", command=lambda: search())
        search_button.grid(row=0, column=6)
        ttk.Checkbutton(form, text="Devono corrispondere tutti i campi compilati (altrimenti basta uno)",
                        variable=and_logic).grid(row=1, column=0, columnspan=7, sticky="w", pady=(4, 0))
        ttk.Label(frame, text="Usa una o più voci e svuota quelle che non servono; basta una parte del nome. Durante "
                  "le partite classificate di AMQ, AnisongDB permette solo la ricerca per anime." + hint,
                  foreground="#6e7781", wraplength=960).pack(anchor="w")
        status = tk.StringVar(value="Candidati trovati automaticamente: scegli quello giusto oppure cerca a mano."
                              if candidates else "Modifica i campi e premi Cerca.")
        ttk.Label(frame, textvariable=status, wraplength=960).pack(anchor="w", pady=(6, 0))
        table_frame = ttk.Frame(frame)
        table_frame.pack(fill="both", expand=True, pady=8)
        columns = (("score", "Somiglianza", 95), ("title", "Titolo", 220), ("artist", "Artista", 180),
                   ("anime", "Anime", 200), ("type", "Tipo", 90), ("season", "Season", 100), ("source", "Sorgente", 80))
        table = ttk.Treeview(table_frame, columns=[column[0] for column in columns], show="headings",
                             selectmode="browse")
        for name, text, width in columns:
            table.heading(name, text=text)
            table.column(name, width=width, minwidth=40, stretch=False)
        table.tag_configure("current", foreground="#1a7f37")
        table.tag_configure("unavailable", foreground="#8c959f")
        add_scrollbars(table_frame, table)
        shown = []

        def fill(candidates):
            shown[:] = candidates[:MAX_MANUAL_RESULTS]
            table.delete(*table.get_children())
            for index, candidate in enumerate(shown):
                item = candidate["song"]
                tags = ("current",) if current and candidate_id(candidate) == candidate_id(current) else \
                    () if usable(item) else ("unavailable",)
                score = candidate["score"]
                table.insert("", "end", iid=str(index), tags=tags, values=(
                    f"{round(score * 100)}%" if isinstance(score, (int, float)) else "—",
                    display(item.get("songName")), display(item.get("songArtist")),
                    display(anime_name(item, self.language)), display(item.get("songType")),
                    display(item.get("animeVintage")), source_label(item) or "Non disponibile"))
                if "current" in tags:
                    table.selection_set(str(index))
                    table.see(str(index))
        fill(candidates)

        def selected():
            item = next(iter(table.selection()), "")
            if not item:
                messagebox.showwarning("Traccia AnisongDB", "Seleziona una traccia nell'elenco.", parent=dialog)
                return None
            return shown[int(item)]

        def search():
            try:
                payload = manual_payload(title.get(), anime.get(), artist.get(), and_logic.get())
            except ValueError as exc:
                status.set(str(exc))
                return
            search_button.state(["disabled"])
            status.set("Ricerca su AnisongDB...")

            def worker():
                try:
                    songs = advanced_search(payload)
                except Exception as exc:
                    self.ui(finished, None, exc)
                else:
                    self.ui(finished, songs, None)
            threading.Thread(target=worker, daemon=True).start()

        def finished(songs, error):
            if not dialog.winfo_exists():
                return
            search_button.state(["!disabled"])
            if error is not None:
                status.set(f"Ricerca non riuscita: {error}")
                return
            results = sorted(({"score": None, "song": item} for item in songs),
                             key=lambda candidate: relevance(reference, candidate["song"]) + usable(candidate["song"]) / 2,
                             reverse=True)
            fill(results)
            status.set(f"{len(results)} risultati{f' (mostrati i primi {MAX_MANUAL_RESULTS})' if len(results) > MAX_MANUAL_RESULTS else ''}: "
                       "scegli la traccia giusta e premi «Usa questa traccia»." if results
                       else "Nessun risultato: prova con meno voci o parole più brevi.")

        def use():
            candidate = selected()
            if candidate is None:
                return
            if not usable(candidate["song"]):
                messagebox.showwarning("Traccia AnisongDB", unusable_message, parent=dialog)
                return
            dialog.destroy()
            on_use(candidate)

        def other():
            dialog.destroy()
            extra[1]()

        def info():
            candidate = selected()
            if candidate:
                self.show_info(candidate["song"], dialog)

        def play():
            candidate = selected()
            if candidate:
                url = playable_url(candidate["song"])
                if url:
                    open_url(url)
                else:
                    messagebox.showwarning("Ascolta", "Nessun file riproducibile disponibile.", parent=dialog)

        table.bind("<Double-1>", lambda event: table.identify_row(event.y) and use())
        buttons = ttk.Frame(frame)
        buttons.pack(fill="x")
        ttk.Button(buttons, text="Dettagli", command=info).pack(side="left")
        ttk.Button(buttons, text="Ascolta nel browser", command=play).pack(side="left", padx=(8, 0))
        ttk.Button(buttons, text="Chiudi", command=dialog.destroy).pack(side="right")
        ttk.Button(buttons, text="Usa questa traccia", command=use).pack(side="right", padx=(0, 8))
        if extra:
            ttk.Button(buttons, text=extra[0], command=other).pack(side="right", padx=(0, 8))
        self.show_dialog(dialog, size=(1000, 560), modal=True)

    def _match_states(self, states, label):
        """Cerca le tracce AnisongDB dei brani (nel thread di lavoro).

        Restituisce gli errori e quanti brani sono stati cercati (meno di len(states) se interrotta)."""
        failures = []
        for index, state in enumerate(states):
            if index:
                time.sleep(1)
            if self.stop_matching.is_set():
                return failures, index
            song = state["song"]
            self.ui(self.anison_status.set, f"{label} {index + 1}/{len(states)}: {song['title']}")
            try:
                candidates = find_candidates(song)
            except Exception as exc:
                disabled = isinstance(exc, SearchDisabled)
                # La ricerca disattivata è segnalata nella riga, non tra gli errori.
                if not disabled:
                    failures.append(f"{song['title']}: {exc}")
                if not state["candidates"]:
                    state["status"] = "disattivata" if disabled else "errore"
                    state["detail"] = str(exc)
            else:
                self.match_cache[song["id"]] = candidates
                apply_candidates(state, candidates, MATCH_THRESHOLD, self.choices.get(song["id"]))
            self.ui(self.render_anison_row, state)
        return failures, len(states)

    def request_stop_matching(self):
        self.stop_matching.set()
        self.stop_button.configure(state="disabled")
        # Lo stesso pulsante ferma la ricerca o i download: il testo indica cosa è in corso.
        what = "dei download" if str(self.stop_button.cget("text")) == "Ferma download" else "della ricerca"
        self.anison_status.set(f"Interruzione {what} dopo il brano in corso...")

    def start_matching(self):
        if self.busy:
            return
        selected = self.selected_states()
        if not selected:
            messagebox.showwarning("anison.online", "Seleziona almeno un brano.", parent=self)
            return
        # I brani con una traccia già scelta (o esclusi) non vengono cercati di nuovo.
        pending = [state for state in selected if not already_matched(state)]
        skipped = len(selected) - len(pending)
        skipped_text = f", {skipped} già trovati e non cercati di nuovo" if skipped else ""
        if not pending:
            self.anison_status.set(f"Tutti i {skipped} brani selezionati hanno già una traccia scelta o sono esclusi: "
                                   "per cercarne uno di nuovo fai doppio clic sulla riga.")
            return

        def done(result):
            self.stop_button.configure(state="disabled")
            failures, searched = result
            # Dopo un'interruzione il riepilogo conta solo i brani già cercati.
            states = pending[:searched]
            stopped = searched < len(pending)
            found = sum(1 for state in states if chosen(state))
            excluded = sum(1 for state in states if state["status"] == "esclusa")
            disabled = sum(1 for state in states if state["status"] == "disattivata")
            self.anison_status.set(
                f"{'Ricerca interrotta' if stopped else 'Ricerca terminata'}: {found} brani con una traccia scelta, "
                f"{len(states) - found - excluded - disabled - len(failures)} da verificare (doppio clic per scegliere), "
                f"{excluded} esclusi, {len(failures)} non riusciti"
                f"{f', {disabled} con ricerca disattivata su AnisongDB (riprova più tardi)' if disabled else ''} "
                f"(su {len(states)}{f' cercati, {len(pending) - searched} non cercati' if stopped else ''}"
                f"{skipped_text}).")
            if failures:
                messagebox.showerror("Trova su AnisongDB", "\n".join(failures), parent=self)

        def failed(exc):
            self.stop_button.configure(state="disabled")
            self.anison_failed(exc)
        self.stop_matching.clear()
        self.run_task(lambda: self._match_states(pending, "Ricerca su AnisongDB"), done, failed)
        self.stop_button.configure(state="normal", text="Ferma ricerca")

    def anison_failed(self, exc):
        self.anison_status.set("Operazione non riuscita.")
        messagebox.showerror("anison.online", str(exc), parent=self)

    def start_anison_download(self):
        if self.busy:
            return
        states = self.selected_states()
        if not states:
            messagebox.showwarning("Download", "Seleziona almeno un brano.", parent=self)
            return
        directory = self.checked_directory()
        if directory is None:
            return
        settings = (self.output_format, self.filename_template, self.language)
        title_tag, cover = self.title_tag, self.cover

        def work():
            failures, _ = self._match_states([state for state in states if state["candidates"] is None],
                                             "Ricerca su AnisongDB")
            self.ui(self.stop_button.configure, {"text": "Ferma download"})
            counts = {"completed": 0, "skipped": 0, "unresolved": 0, "excluded": 0, "disabled": 0, "processed": 0}
            for index, state in enumerate(states, 1):
                # Interrotto durante la ricerca o i download: i brani restanti non vengono scaricati.
                if self.stop_matching.is_set():
                    break
                counts["processed"] += 1
                candidate = chosen(state)
                if not candidate:
                    if state["status"] == "esclusa":
                        counts["excluded"] += 1
                    elif state["status"] == "disattivata":
                        counts["disabled"] += 1
                    elif state["candidates"] is not None:
                        counts["unresolved"] += 1
                    continue
                song = candidate["song"]
                self.ui(self.start_progress, self.anison_status,
                        f"Download {index}/{len(states)}: {song.get('songName') or 'Senza titolo'}")
                try:
                    entry = download_with_history(self.history, song, directory, *settings, state["number"],
                                                  title_tag=title_tag, cover=cover)
                    self.ui(self.anison_table.selection_remove, state["iid"])
                    counts["skipped" if entry["status"] == STATUS_SKIPPED else "completed"] += 1
                except Exception as exc:
                    failures.append(f"{state['song']['title']}: {exc}")
                self.ui(self.refresh_history)
            return counts, failures

        def done(result):
            self.stop_button.configure(state="disabled", text="Ferma ricerca")
            counts, failures = result
            stopped = counts["processed"] < len(states)
            summary = (f"{'Download interrotti' if stopped else 'Download terminati'}: {counts['completed']} scaricati, "
                       f"{counts['skipped']} saltati perché già "
                       f"presenti, {counts['unresolved']} da verificare (scegli la traccia con doppio clic e riprova), "
                       f"{counts['excluded']} esclusi, {len(failures)} non riusciti"
                       + (f", {counts['disabled']} non cercati perché AnisongDB ha disattivato la ricerca "
                          "(riprova più tardi)" if counts["disabled"] else "")
                       + f" (su {len(states)}"
                       + (f"; {len(states) - counts['processed']} non elaborati" if stopped else "") + ").")
            self.anison_status.set(summary)
            if failures:
                messagebox.showerror("Download", summary + "\n\n" + "\n".join(failures), parent=self)
            self.show_history()

        def failed(exc):
            self.stop_button.configure(state="disabled", text="Ferma ricerca")
            self.anison_failed(exc)
        self.stop_matching.clear()
        self.run_task(work, done, failed)
        self.stop_button.configure(state="normal", text="Ferma ricerca")

    # --- Scheda Libreria -----------------------------------------------------------------------

    def _build_library_tab(self, parent):
        self.library_filter_labels = {label: key for key, label in LIBRARY_FILTERS}
        self.library_filter = tk.StringVar(value=LIBRARY_FILTERS[0][1])
        self.library_query = tk.StringVar()
        self.library_count = tk.StringVar(value="Elenco non ancora caricato")
        self.library_status = tk.StringVar(
            value="Per i brani senza copertina la traccia viene riconosciuta su AnisongDB (dalla cronologia dei "
                  "download o dai metadati) e la copertina dell'anime viene presa da AniList o Kitsu.")
        form = ttk.Frame(parent)
        form.pack(fill="x")
        ttk.Label(form, text="Filtra:").pack(side="left")
        ttk.Entry(form, textvariable=self.library_query).pack(side="left", fill="x", expand=True, padx=8)
        self.library_query.trace_add("write", lambda *args: self.render_library())
        ttk.Label(form, text="Mostra:").pack(side="left")
        filter_box = self.register_busy(ttk.Combobox(form, textvariable=self.library_filter, state="readonly", width=18,
                                                     values=[label for _, label in LIBRARY_FILTERS]), "readonly")
        filter_box.pack(side="left", padx=(4, 0))
        filter_box.bind("<<ComboboxSelected>>", lambda event: self.render_library())
        self.register_busy(ttk.Button(form, text="Aggiorna", command=self.load_library)).pack(side="left", padx=(8, 0))
        self.library_columns_button = ttk.Button(form, text="Colonne", command=self.show_library_columns)
        self.library_columns_button.pack(side="left", padx=(8, 0))
        ttk.Button(form, text="Cronologia", command=self.show_history).pack(side="left", padx=(8, 0))

        actions = ttk.Frame(parent)
        actions.pack(fill="x", pady=(8, 0))
        ttk.Label(actions, textvariable=self.library_count).pack(side="left")
        self.register_busy(ttk.Button(actions, text="Aggiungi copertine mancanti",
                                      command=self.add_missing_covers)).pack(side="right")
        self.library_stop_button = ttk.Button(actions, text="Ferma copertine", command=self.request_stop_library,
                                              state="disabled")
        self.library_stop_button.pack(side="right", padx=(0, 8))
        self.register_busy(ttk.Button(actions, text="Aggiungi copertina ai selezionati",
                                      command=self.add_selected_covers)).pack(side="right", padx=(0, 8))
        self.register_busy(ttk.Button(actions, text="Cerca traccia...",
                                      command=self.search_library_track)).pack(side="right", padx=(0, 8))
        self.edit_tags_button = ttk.Button(actions, text="Modifica metadati...", command=self.edit_library_tags,
                                           state="disabled")
        self.edit_tags_button.pack(side="right", padx=(0, 8))
        self.register_busy(ttk.Checkbutton(actions, text="Abilita modifica metadati", style="Toolbutton",
                                           variable=self.library_editing, command=self.toggle_library_editing)
                           ).pack(side="right", padx=(0, 8))

        content = ttk.Frame(parent)
        content.pack(fill="both", expand=True, pady=8)
        table_frame = ttk.Frame(content)
        table_frame.pack(side="left", fill="both", expand=True)
        self.library_table = ttk.Treeview(table_frame, columns=[column[0] for column in LIBRARY_COLUMNS],
                                          show="headings", selectmode="extended")
        for name, title, width in LIBRARY_COLUMNS:
            self.library_table.heading(name, text=title)
            self.library_table.column(name, width=width, minwidth=40, stretch=False)
        self.library_table.tag_configure("missing", foreground="#9a6700")
        for status, color in OUTCOME_COLORS.items():
            self.library_table.tag_configure(status, foreground=color)
        add_scrollbars(table_frame, self.library_table)
        self.apply_library_columns()
        # Solo quando cambia la larghezza, così ridimensionare le colonne non fa ripartire il calcolo.
        self.library_table.bind("<Configure>", lambda event: event.width != self.library_fit_width
                                and self.fit_library_columns())
        self.library_table.bind("<<TreeviewSelect>>", lambda event: self.show_library_preview())
        self.library_table.bind("<Double-1>", lambda event: self.library_table.identify_row(event.y)
                                and self.add_selected_covers())

        preview = ttk.LabelFrame(content, text="Copertina e metadati", padding=8, width=PREVIEW_SIZE + 40)
        preview.pack(side="left", fill="y", padx=(8, 0))
        preview.pack_propagate(False)
        self.preview_label = ttk.Label(preview, text="Seleziona un brano.", anchor="center", justify="center",
                                       wraplength=PREVIEW_SIZE)
        self.preview_label.pack(fill="x")
        self.preview_text = ttk.Label(preview, text="", justify="left", wraplength=PREVIEW_SIZE)
        self.preview_text.pack(fill="x", pady=(8, 0))

        ttk.Label(parent, textvariable=self.library_status, wraplength=1000).pack(anchor="w")
        ttk.Label(parent, text="Doppio clic su un brano senza copertina per aggiungerla; Ctrl/Maiusc + clic per "
                  "selezionarne più di uno. «Cerca traccia...» sceglie a mano la traccia se non viene riconosciuta "
                  "o la copertina è sbagliata. L'elenco mostra i file MP3 e AAC della cartella di destinazione.",
                  foreground="#6e7781").pack(anchor="w", pady=(4, 0))

    def load_library(self):
        if self.busy:
            return
        directory = self.checked_directory()
        if directory is None:
            return
        self.library_status.set("Lettura della cartella...")

        def done(entries):
            self.library_rows = [{"entry": entry, "outcome": None, "iid": str(index)}
                                 for index, entry in enumerate(entries)]
            self.library_loaded = True
            self.library_directory = directory
            self.render_library()
            self.show_library_preview()
            self.library_status.set("Seleziona i brani senza copertina e usa «Aggiungi copertina ai selezionati», "
                                    "oppure «Aggiungi copertine mancanti» per tutti quelli mostrati."
                                    if entries else "La cartella non contiene brani MP3 o AAC.")

        def failed(exc):
            self.library_status.set("Lettura della cartella non riuscita.")
            messagebox.showerror("Libreria", str(exc), parent=self)
        self.run_task(lambda: list_library(directory), done, failed)

    def visible_library_rows(self):
        filter_key = self.library_filter_labels.get(self.library_filter.get(), "")
        return [state for state in self.library_rows
                if library_visible(state["entry"], filter_key, self.library_query.get())]

    def render_library(self):
        selection = set(self.library_table.selection())
        self.library_table.delete(*self.library_table.get_children())
        visible = self.visible_library_rows()
        for state in visible:
            self.library_table.insert("", "end", iid=state["iid"])
            self.render_library_row(state)
        self.library_table.selection_set([state["iid"] for state in visible if state["iid"] in selection])
        self.fit_library_columns()
        missing = sum(1 for state in self.library_rows if not state["entry"].get("cover"))
        shown = f" · {len(visible)} mostrati" if len(visible) != len(self.library_rows) else ""
        self.library_count.set(f"{len(self.library_rows)} brani, {missing} senza copertina{shown}"
                               if self.library_loaded else "Elenco non ancora caricato")

    def render_library_row(self, state):
        if not self.library_table.exists(state["iid"]):
            return
        outcome = state["outcome"]
        tag = outcome["status"] if outcome else "" if state["entry"].get("cover") else "missing"
        self.library_table.item(state["iid"], values=library_values(state["entry"], outcome), tags=(tag,))
        if state["iid"] == self.library_table.focus():
            self.show_library_preview()

    def focused_library_row(self):
        item = self.library_table.focus() or next(iter(self.library_table.selection()), "")
        return self.library_rows[int(item)] if item else None

    def show_library_preview(self):
        state = self.focused_library_row()
        if state is None:
            self.preview_file = None
            self.preview_image = None
            self.preview_label.configure(image="", text="Seleziona un brano.")
            self.preview_text.configure(text="")
            return
        entry = state["entry"]
        lines = [f"{label}: {display(entry.get(key))}" for key, label, _ in LIBRARY_COLUMNS[1:-1]]
        lines.append(f"Dimensione: {entry.get('size', 0) / 1048576:.1f} MB")
        if entry.get("error"):
            lines.append(entry["error"])
        if state["outcome"]:
            lines.append(f"Esito: {outcome_detail(state['outcome'])}")
        self.preview_text.configure(text="\n".join(lines))
        if self.preview_file == (entry["file"], entry.get("cover")):
            return
        self.preview_file = (entry["file"], entry.get("cover"))
        self.preview_image = None
        if not entry.get("cover"):
            self.preview_label.configure(image="", text="Nessuna copertina")
            return
        self.preview_label.configure(image="", text="Caricamento della copertina...")
        directory, key = self.library_directory, self.preview_file

        def worker():
            try:
                cover = file_cover(directory, entry["file"])
                data = preview_png(cover[0]) if cover else None
            except (OSError, ValueError):
                cover, data = None, None
            self.ui(self._preview_loaded, key, cover, data)
        threading.Thread(target=worker, daemon=True).start()

    def _preview_loaded(self, key, cover, data):
        if key != self.preview_file:
            return   # nel frattempo è stato selezionato un altro brano
        if data is None and cover and cover[1] == "image/png":
            data = cover[0]   # senza FFmpeg Tk mostra comunque i PNG, a dimensione intera
        try:
            image = tk.PhotoImage(data=data) if data else None
        except tk.TclError:
            image = None
        if image is None:
            self.preview_label.configure(image="", text="Copertina presente (anteprima non disponibile: serve FFmpeg)"
                                         if cover else "Copertina non leggibile")
            return
        self.preview_image = image
        self.preview_label.configure(image=image, text="")

    def request_stop_library(self):
        self.stop_library.set()
        self.library_stop_button.configure(state="disabled")
        self.library_status.set("Interruzione della ricerca delle copertine dopo il brano in corso...")

    def toggle_library_editing(self):
        editing = self.library_editing.get()
        self.edit_tags_button.configure(state="normal" if editing and not self.busy else "disabled")
        self.library_status.set("Modifica attiva: seleziona un brano e premi «Modifica metadati...»." if editing
                                else "Modifica dei metadati disattivata.")

    def edit_library_tags(self):
        """Modifica a mano i metadati di testo del brano selezionato (solo con la modifica abilitata)."""
        if self.busy or not self.library_editing.get():
            return
        state = self.focused_library_row()
        if state is None:
            messagebox.showwarning("Libreria", "Seleziona un brano.", parent=self)
            return
        entry = state["entry"]
        dialog = self.new_dialog("Modifica metadati")
        frame = ttk.Frame(dialog, padding=16)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text=f"File: {entry['file']}", font=self.bold, wraplength=520).grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))
        variables = {}
        for row, (key, label) in enumerate(library_tag_fields(), 1):
            variables[key] = tk.StringVar(value=entry.get(key) or "")
            ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", pady=4, padx=(0, 12))
            field = ttk.Entry(frame, textvariable=variables[key], width=60)
            field.grid(row=row, column=1, sticky="ew", pady=4)
            if row == 1:
                field.focus_set()
        frame.columnconfigure(1, weight=1)
        ttk.Label(frame, text="Un campo lasciato vuoto viene tolto dal file. Copertina e audio non vengono modificati.",
                  foreground="#6e7781", wraplength=520).grid(row=len(variables) + 1, column=0, columnspan=2,
                                                            sticky="w", pady=(8, 0))

        def save():
            tags = changed_tags(entry, {key: variable.get() for key, variable in variables.items()})
            if not tags:
                dialog.destroy()
                return
            too_long = [TAG_LABELS[key] for key, value in tags.items() if len(value) > MAX_TAG_TEXT]
            if too_long:
                messagebox.showerror("Metadati", f"Testo troppo lungo per: {', '.join(too_long)} "
                                     f"(al massimo {MAX_TAG_TEXT} caratteri).", parent=dialog)
                return
            dialog.destroy()
            self.save_library_tags(state, tags)

        buttons = ttk.Frame(frame)
        buttons.grid(row=len(variables) + 2, column=0, columnspan=2, sticky="e", pady=(12, 0))
        ttk.Button(buttons, text="Annulla", command=dialog.destroy).pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text="Salva", command=save).pack(side="left")
        dialog.bind("<Return>", lambda event: save())
        dialog.bind("<Escape>", lambda event: dialog.destroy())
        self.show_dialog(dialog, modal=True)

    def save_library_tags(self, state, tags):
        directory, name = self.library_directory, state["entry"]["file"]
        self.library_status.set(f"Salvataggio dei metadati di {name}...")

        def done(entry):
            state["entry"] = entry
            self.preview_file = None
            self.library_status.set(f"Metadati di {name} salvati.")
            self.render_library()
            self.show_library_preview()

        def failed(exc):
            self.library_status.set("Salvataggio dei metadati non riuscito.")
            messagebox.showerror("Libreria", str(exc), parent=self)
        self.run_task(lambda: write_tags(directory, name, tags), done, failed)

    def search_library_track(self):
        """Ricerca manuale della traccia del brano selezionato; la copertina presente viene sostituita."""
        state = self.focused_library_row()
        if state is None:
            messagebox.showwarning("Libreria", "Seleziona un brano.", parent=self)
            return
        if self.busy:
            return
        entry = state["entry"]
        title, artist, anime = library_search_terms(entry)
        match = (state["outcome"] or {}).get("match")
        current = {"score": None, "song": {"annSongId": match["annSongId"]}} if match else None
        self.track_search_dialog(
            f"File: {entry['file']} — {entry.get('title') or 'senza titolo'} — {entry.get('artist') or '—'}"
            f"{f' ({anime})' if anime else ''}",
            reference={"title": title, "artist": artist}, fields=(title, anime, ""),
            hint=f" Artista nei metadati: {artist}." if artist else "", candidates=[], current=current,
            on_use=lambda candidate: self.set_library_cover(state, candidate["song"]),
            usable=lambda song: bool(song.get("linked_ids")),
            unusable_message="La traccia non ha collegamenti ai siti dell'anime, quindi non ha una copertina.")

    def set_library_cover(self, state, song):
        directory, entry = self.library_directory, state["entry"]
        self.library_status.set(f"Copertina di «{anime_name(song, self.language)}» per "
                                f"{entry.get('title') or entry['file']}...")

        def done(result):
            state["outcome"] = result
            if result["status"] == COVER_ADDED:
                entry["cover"] = True
                self.preview_file = None   # la copertina è cambiata: l'anteprima va riletta
            self.library_status.set(f"{entry.get('title') or entry['file']}: {result['message']}")
            self.render_library()
            self.show_library_preview()

        def failed(exc):
            self.library_status.set("Operazione non riuscita.")
            messagebox.showerror("Libreria", str(exc), parent=self)
        self.run_task(lambda: set_cover(directory, entry["file"], song["annSongId"]), done, failed)

    def add_selected_covers(self):
        selection = set(self.library_table.selection())
        states = [state for state in self.library_rows if state["iid"] in selection]
        if not states:
            messagebox.showwarning("Libreria", "Seleziona almeno un brano.", parent=self)
            return
        self.start_adding_covers([state for state in states if not state["entry"].get("cover")], len(states))

    def add_missing_covers(self):
        if not self.library_loaded:
            self.load_library()
            return
        states = [state for state in self.visible_library_rows() if not state["entry"].get("cover")]
        self.start_adding_covers(states, len(states))

    def _add_covers(self, states, directory):
        """Aggiunge le copertine nel thread di lavoro; restituisce conteggi, errori, brani elaborati e
        l'eventuale messaggio di ricerca disattivata su AnisongDB, che interrompe l'operazione."""
        counts = dict.fromkeys(LIBRARY_OUTCOMES, 0)
        failures = []
        for index, state in enumerate(states):
            if index:
                time.sleep(1)   # AnisongDB rifiuta le richieste troppo ravvicinate
            if self.stop_library.is_set():
                return counts, failures, index, None
            entry = state["entry"]
            self.ui(self.library_status.set, f"Copertine {index + 1}/{len(states)}: {entry.get('title') or entry['file']}")
            try:
                result = add_cover(directory, entry["file"], self.history)
            except SearchDisabled as exc:
                return counts, failures, index, str(exc)
            except Exception as exc:
                result = {"status": "errore", "message": str(exc), "match": None}
                failures.append(f"{entry['file']}: {exc}")
            state["outcome"] = result
            if result["status"] in (COVER_ADDED, COVER_PRESENT):
                entry["cover"] = True
            counts[result["status"] if result["status"] in counts else "errore"] += 1
            self.ui(self.render_library_row, state)
        return counts, failures, len(states), None

    def start_adding_covers(self, states, selected):
        if self.busy:
            return
        if not states:
            self.library_status.set(f"Nessun brano senza copertina tra i {selected} indicati." if selected
                                    else "Nessun brano senza copertina tra quelli mostrati.")
            return
        directory = self.library_directory

        def done(result):
            self.library_stop_button.configure(state="disabled")
            counts, failures, processed, disabled = result
            stopped = processed < len(states)
            summary = (f"{'Operazione interrotta' if stopped else 'Operazione terminata'}: "
                       f"{counts['aggiunta']} copertine aggiunte, {counts['traccia non trovata']} brani non "
                       f"riconosciuti su AnisongDB, {counts['copertina non trovata']} senza copertina disponibile, "
                       f"{counts['errore']} non riusciti (su {processed}"
                       f"{f' elaborati, {len(states) - processed} non elaborati' if stopped else ''}). "
                       "Seleziona un brano per vedere l'esito.")
            self.library_status.set(summary)
            self.render_library()
            if disabled or failures:
                messagebox.showerror("Libreria", "\n".join(filter(None, [disabled, *failures])), parent=self)

        def failed(exc):
            self.library_stop_button.configure(state="disabled")
            self.library_status.set("Operazione non riuscita.")
            messagebox.showerror("Libreria", str(exc), parent=self)
        self.stop_library.clear()
        self.run_task(lambda: self._add_covers(states, directory), done, failed)
        self.library_stop_button.configure(state="normal")


if __name__ == "__main__":
    Application().mainloop()
