import json
import os
import re
import shutil
import string
import subprocess
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen


API_URL = "https://anisongdb.com/api/search_request"
# Server dei file di AMQ: eudist (Europa) è il più veloce dall'Italia; naedist e nawdist
# (Nord America est/ovest) sono usati solo se il precedente non risponde o restituisce un errore.
MEDIA_BASES = (
    "https://eudist.animemusicquiz.com/",
    "https://naedist.animemusicquiz.com/",
    "https://nawdist.animemusicquiz.com/",
)
MEDIA_BASE = MEDIA_BASES[0]
HEADERS = {"User-Agent": "AnimeMusicDownloader/1.0", "X-Client-Id": "AnimeMusicDownloader"}
SEARCH_FIELDS = {
    "Anime": "anime_search_filter",
    "Titolo": "song_name_search_filter",
    "Artista": "artist_search_filter",
    "Compositore": "composer_search_filter",
}
DEFAULT_TEMPLATE = "{Artist} - {Song Name}"
OUTPUT_FORMATS = ("mp3", "aac")
TEMPLATE_COLUMNS = (
    "Row Number", "ANN ID", "ANN Song ID", "AMQ Song ID", "Season", "Anno",
    "Anime Type", "Anime", "Broadcast", "Song Type", "Performance", "Song Name",
    "Artist", "Composer", "Arranger", "Difficulty", "Length", "Sorgente",
)
TEMPLATE_ALIASES = {
    "anime": "Anime", "titolo": "Song Name", "artista": "Artist",
    "anno": "Anno", "season": "Season", "tipo": "Song Type",
    "Titolo": "Song Name", "Artista": "Artist", "Tipo": "Song Type",
}
TEMPLATE_FIELDS = TEMPLATE_COLUMNS + tuple(TEMPLATE_ALIASES)
HISTORY_LIMIT = 2000
STATUS_DOWNLOADED, STATUS_SKIPPED, STATUS_FAILED = "scaricato", "saltato", "non riuscito"


class SearchDisabled(RuntimeError):
    """AnisongDB ha disattivato la ricerca per titolo, artista e compositore (partite classificate di AMQ)."""


class AlreadyDownloaded(Exception):
    """La traccia è già presente: il download viene saltato, non è un errore."""

    def __init__(self, path, message):
        super().__init__(message)
        self.path = Path(path)


def anime_year(song):
    vintage = song.get("animeVintage")
    if not isinstance(vintage, str):
        return ""
    match = re.search(r"\b\d{4}\b", vintage)
    return match.group() if match else ""


def search_songs(query, category):
    query = query.strip()
    if not query:
        raise ValueError("Inserisci un termine di ricerca.")
    if category not in SEARCH_FIELDS and category != "Tutti":
        raise ValueError("Categoria di ricerca non valida.")
    fields = SEARCH_FIELDS.values() if category == "Tutti" else [SEARCH_FIELDS[category]]
    body = {"and_logic": False}
    body.update({field: {"search": query, "partial_match": True, "match_case": False} for field in fields})
    return post_api(API_URL, body)


FILTER_VALUES = {
    "song_types": ("opening", "ending", "insert"),
    "broadcasts": ("normal", "dub", "rebroadcast"),
    "song_categories": ("standard", "other", "character", "chanting", "instrumental"),
    "anime_types": ("tv", "movie", "ova", "ona", "special", "other"),
}
MATCH_MODES = {
    "partial": (True, False), "exact": (False, False),
    "partial_case": (True, True), "exact_case": (False, True),
}


def advanced_search(payload):
    if not isinstance(payload, dict):
        raise ValueError("Ricerca avanzata non valida.")
    fields = payload.get("fields")
    filters = payload.get("filters")
    if not isinstance(fields, dict) or not isinstance(filters, dict):
        raise ValueError("Campi o filtri di ricerca non validi.")
    body = {"and_logic": payload.get("and_logic", False),
            "ignore_duplicate": payload.get("ignore_duplicate", False)}
    if not all(isinstance(value, bool) for value in body.values()):
        raise ValueError("Opzioni di ricerca non valide.")
    max_others = payload.get("max_other_artist", 99)
    group = payload.get("group_granularity", 0)
    if type(max_others) is not int or not 0 <= max_others <= 99 or type(group) is not int or not 0 <= group <= 99:
        raise ValueError("Il numero di artisti e membri deve essere compreso tra 0 e 99.")
    arrangement = payload.get("arrangement", True)
    include_no_links = payload.get("include_no_links", True)
    if not isinstance(arrangement, bool) or not isinstance(include_no_links, bool):
        raise ValueError("Opzioni di ricerca non valide.")
    for label, target in SEARCH_FIELDS.items():
        field = fields.get(label, {})
        if not isinstance(field, dict) or not isinstance(field.get("text", ""), str):
            raise ValueError("Campo di ricerca non valido.")
        text = field.get("text", "").strip()
        mode = field.get("mode", "partial")
        if not isinstance(mode, str) or mode not in MATCH_MODES or len(text) > 500:
            raise ValueError("Modalità o testo di ricerca non valido.")
        if text:
            partial, case = MATCH_MODES[mode]
            config = {"search": text, "partial_match": partial, "match_case": case}
            if label in ("Artista", "Compositore"):
                config.update(group_granularity=group, max_other_artist=max_others)
            if label == "Compositore":
                config["arrangement"] = arrangement
            body[target] = config
    if not any(target in body for target in SEARCH_FIELDS.values()):
        raise ValueError("Inserisci almeno un termine di ricerca.")
    selected = {}
    for name, allowed in FILTER_VALUES.items():
        values = filters.get(name)
        if not isinstance(values, list) or not values or any(not isinstance(v, str) or v not in allowed for v in values):
            raise ValueError(f"Seleziona almeno un valore valido per {name}.")
        selected[name] = values
    season = filters.get("season", "").strip() if isinstance(filters.get("season", ""), str) else None
    if season is None:
        raise ValueError("Intervallo Season non valido.")
    if season:
        match = re.fullmatch(r"(winter|spring|summer|fall)\s+(\d{4})(?:\s*[-–—]\s*(winter|spring|summer|fall)\s+(\d{4}))?", season, re.I)
        if not match:
            raise ValueError("Season non valida. Usa ad esempio Spring 2020 - Fall 2024.")
        a, ay, b, by = match.groups()
        b, by = b or a, by or ay
        order = ["winter", "spring", "summer", "fall"]
        if (int(ay), order.index(a.lower())) > (int(by), order.index(b.lower())):
            raise ValueError("L'intervallo Season deve essere crescente.")
        selected["season"] = {"start": f"{a.title()} {ay}", "end": f"{b.title()} {by}"}
    difficulty = filters.get("difficulty", "")
    if not isinstance(difficulty, str):
        raise ValueError("Difficoltà non valida.")
    difficulty = difficulty.strip()
    if difficulty:
        match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(?:-\s*(\d+(?:\.\d+)?))?", difficulty)
        if not match:
            raise ValueError("Difficoltà non valida. Usa un numero o intervallo tra 0 e 100.")
        start = float(match.group(1))
        end = float(match.group(2) or match.group(1))
        if not 0 <= start <= end <= 100:
            raise ValueError("La difficoltà deve essere un intervallo crescente tra 0 e 100.")
        selected["difficulty"] = {"start": start, "end": end}
    body["filters"] = selected
    songs = post_api(API_URL, body)
    return songs if include_no_links else [song for song in songs if song.get("audio") or song.get("HQ") or song.get("MQ")]


def post_api(url, body):
    request = Request(
        url, data=json.dumps(body).encode("utf-8"),
        headers={**HEADERS, "Content-Type": "application/json"}, method="POST",
    )
    try:
        with urlopen(request, timeout=30) as response:
            data = json.load(response)
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        if "ranked time" in detail:
            raise SearchDisabled("AnisongDB disattiva la ricerca per titolo, artista e compositore durante le partite "
                               "classificate (ranked) di AMQ: riprova più tardi oppure cerca per anime.") from exc
        if exc.code in (502, 503, 504, 429):
            raise RuntimeError(f"AnisongDB è temporaneamente non disponibile o sta limitando le richieste "
                               f"(HTTP {exc.code}): riprova tra poco.") from exc
        raise RuntimeError(f"Errore API HTTP {exc.code}: {detail[:500]}") from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise RuntimeError(f"Impossibile contattare AnisongDB: {exc}") from exc
    except (ValueError, UnicodeError) as exc:
        raise RuntimeError("Risposta non valida da AnisongDB.") from exc
    if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
        raise RuntimeError("AnisongDB ha restituito un elenco non valido.")
    return data


def get_song(song_id):
    if type(song_id) is not int or song_id <= 0:
        raise ValueError("Identificativo della traccia non valido.")
    songs = post_api("https://anisongdb.com/api/ann_song_ids_request", {"ann_song_ids": [song_id]})
    for song in songs:
        if song.get("annSongId") == song_id:
            return song
    raise ValueError("Traccia non trovata su AnisongDB.")


def media_urls(value):
    """URL candidati per un file: prima il server europeo, poi gli altri come riserva."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("File multimediale non disponibile.")
    value = value.strip()
    parsed = urlparse(value)
    if parsed.scheme or parsed.netloc:
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("URL multimediale non valido: è richiesto HTTPS.")
        return [value]
    if value in (".", "..") or "/" in value or "\\" in value or ".." in value:
        raise ValueError("Nome del file multimediale non valido.")
    return [base + quote(value, safe="") for base in MEDIA_BASES]


def media_url(value):
    return media_urls(value)[0]


def safe_filename(value):
    # I caratteri non ammessi da Windows vengono tolti (non sostituiti); gli spazi rimasti doppi si uniscono.
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", value)
    name = re.sub(r" {2,}", " ", name).strip(" .")
    name = name[:180].encode("utf-8")[:200].decode("utf-8", errors="ignore").rstrip(" .") or "traccia"
    if re.match(r"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", name, re.I):
        name = "_" + name
    return name


def validate_options(output_format, template):
    if not isinstance(output_format, str) or output_format not in OUTPUT_FORMATS:
        raise ValueError("Formato di output non valido.")
    if not isinstance(template, str) or not template.strip() or len(template) > 200:
        raise ValueError("Il modello deve contenere da 1 a 200 caratteri.")
    if re.search(r"\.(mp3|aac|m4a|ogg|opus|wav|flac)$", template.strip(), re.IGNORECASE):
        raise ValueError("Non inserire l'estensione nel modello: viene aggiunta automaticamente.")
    try:
        parts = list(string.Formatter().parse(template))
    except ValueError as exc:
        raise ValueError("Modello non valido: controlla le parentesi graffe.") from exc
    for _, field, spec, conversion in parts:
        if field is not None and (field not in TEMPLATE_FIELDS or spec or conversion):
            raise ValueError("Segnaposto non valido. Usa: " + ", ".join("{" + name + "}" for name in TEMPLATE_FIELDS))


def anime_name(song, language="EN"):
    if language == "JP":
        return song.get("animeJPName") or song.get("animeENName")
    return song.get("animeENName") or song.get("animeJPName")


# Contenuto del tag del titolo: solo il nome del brano oppure "Anime - Brano".
TITLE_TAGS = ("song", "anime-song")


def validate_title_tag(title_tag):
    if not isinstance(title_tag, str) or title_tag not in TITLE_TAGS:
        raise ValueError("Contenuto del titolo nei metadati non valido.")


def song_metadata(song, language="EN", title_tag="song"):
    """Tag da scrivere nel file (chiavi nel formato di FFmpeg); i valori vuoti vengono omessi."""
    def text(value):
        return str(value).strip() if value is not None else ""

    validate_title_tag(title_tag)
    title = text(song.get("songName"))
    if title_tag == "anime-song":
        title = " - ".join(part for part in (text(anime_name(song, language)), title) if part)

    arranger = text(song.get("songArranger"))
    comment = " - ".join(part for part in (
        text(song.get("songType")), text(song.get("animeVintage")),
        f"Arrangiamento: {arranger}" if arranger else "",
    ) if part)
    tags = {
        "title": title,
        "artist": text(song.get("songArtist")),
        "album": text(anime_name(song, language)),
        "composer": text(song.get("songComposer")),
        "date": anime_year(song),
        "genre": "Anime",
        "comment": comment,
    }
    # I caratteri di controllo non sono ammessi nei tag e romperebbero gli argomenti di FFmpeg.
    return {key: re.sub(r"[\x00-\x1f]", " ", value) for key, value in tags.items() if value}


ID3_FRAMES = {"title": "TIT2", "artist": "TPE1", "album": "TALB", "composer": "TCOM",
              "date": "TYER", "genre": "TCON", "comment": "COMM"}

# Copertina: l'immagine dell'anime presa dai siti collegati nella colonna "Anime Lists" di AnisongDB.
# AniList è la fonte principale e accetta anche l'ID di MyAnimeList (MAL non ha un'API pubblica senza
# registrazione); Kitsu è la riserva. AniDB e ANN richiedono una registrazione e non vengono usati.
ANILIST_API = "https://graphql.anilist.co"
ANILIST_QUERY = "query($id:Int,$mal:Int){Media(id:$id,idMal:$mal,type:ANIME){coverImage{extraLarge large}}}"
KITSU_API = "https://kitsu.app/api/edge/anime/"
COVER_HOSTS = ("anilist.co", "kitsu.app", "kitsu.io")
COVER_MAX_BYTES = 8 * 1024 * 1024
COVER_CACHE_SIZE = 32
_cover_cache = {}
_cover_lock = threading.Lock()
# AniList limita le richieste al minuto (oggi 30, con limiti anche sulle raffiche) e risponde HTTP 429
# con Retry-After: scaricando una lunga coda le copertine sparivano. Le chiamate vengono distanziate
# e, se arriva comunque un 429, si aspetta il tempo indicato e si riprova.
ANILIST_INTERVAL = 2.1
RATE_LIMIT_ATTEMPTS = 3
RATE_LIMIT_MAX_WAIT = 65
_rate_lock = threading.Lock()
_rate_next = {}


def _reserve_slot(host, interval=0.0, pause=0.0):
    """Prenota il prossimo turno per l'host e restituisce quanti secondi aspettare."""
    with _rate_lock:
        now = time.monotonic()
        start = max(now + pause, _rate_next.get(host, 0.0))
        _rate_next[host] = start + interval
        return start - now


def _retry_after(error):
    try:
        value = float(error.headers.get("Retry-After", "")) if error.headers else None
    except (TypeError, ValueError):
        value = None
    return 5.0 if value is None or value < 0 else value


def _get_json(url, body=None):
    # Kitsu usa JSON:API e rifiuta (HTTP 406) le richieste che accettano solo application/json.
    host = urlparse(url).hostname or ""
    interval = ANILIST_INTERVAL if url == ANILIST_API else 0.0
    for attempt in range(RATE_LIMIT_ATTEMPTS):
        wait = _reserve_slot(host, interval)
        if wait > 0:
            time.sleep(wait)
        request = Request(url, data=json.dumps(body).encode("utf-8") if body is not None else None,
                          headers={"User-Agent": HEADERS["User-Agent"],
                                   "Accept": "application/vnd.api+json, application/json",
                                   **({"Content-Type": "application/json"} if body is not None else {})},
                          method="POST" if body is not None else "GET")
        try:
            with urlopen(request, timeout=15) as response:
                return json.load(response)
        except HTTPError as error:
            pause = _retry_after(error) if error.code == 429 else None
            if pause is None or pause > RATE_LIMIT_MAX_WAIT or attempt == RATE_LIMIT_ATTEMPTS - 1:
                raise
            # Anche le altre richieste verso lo stesso host aspettano la fine del blocco.
            _reserve_slot(host, interval, pause)


def _dig(data, *keys):
    for key in keys:
        data = data.get(key) if isinstance(data, dict) else None
    return data


def cover_url(source, anime_id):
    """URL dell'immagine dell'anime secondo il sito indicato, oppure None."""
    if source in ("anilist", "myanimelist"):
        variables = {"id": anime_id} if source == "anilist" else {"mal": anime_id}
        cover = _dig(_get_json(ANILIST_API, {"query": ANILIST_QUERY, "variables": variables}),
                     "data", "Media", "coverImage")
        return _dig(cover, "extraLarge") or _dig(cover, "large")
    if source == "kitsu":
        poster = _dig(_get_json(KITSU_API + str(anime_id)), "data", "attributes", "posterImage")
        return _dig(poster, "large") or _dig(poster, "original")
    return None


def image_type(data):
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    return None


def download_image(url):
    parsed = urlparse(url) if isinstance(url, str) else None
    host = (parsed.hostname or "").lower() if parsed else ""
    if (not parsed or parsed.scheme != "https" or parsed.username or parsed.password
            or not any(host == allowed or host.endswith("." + allowed) for allowed in COVER_HOSTS)):
        raise ValueError("URL della copertina non valido.")
    with urlopen(Request(url, headers={"User-Agent": HEADERS["User-Agent"]}), timeout=15) as response:
        data = response.read(COVER_MAX_BYTES + 1)
    mime = image_type(data)
    if len(data) > COVER_MAX_BYTES or not mime:
        raise ValueError("Copertina troppo grande o in un formato non supportato.")
    return data, mime


def cover_sources(song):
    ids = song.get("linked_ids") if isinstance(song.get("linked_ids"), dict) else {}
    valid = {name: value for name, value in ids.items() if type(value) is int and value > 0}
    return [(name, valid[name]) for name in ("anilist", "myanimelist", "kitsu") if name in valid]


def fetch_cover(song):
    """Copertina dell'anime come (byte, tipo MIME), oppure None: un errore non blocca mai il download."""
    sources = cover_sources(song)
    if not sources:
        return None
    key = sources[0]
    with _cover_lock:
        if key in _cover_cache:
            return _cover_cache[key]
    cover, failed = None, False
    for source, anime_id in sources:
        try:
            url = cover_url(source, anime_id)
            if url:
                cover = download_image(url)
                break
        except (HTTPError, URLError, TimeoutError, OSError, ValueError, UnicodeError):
            failed = True
    if cover is None and failed:
        return None  # Errore forse temporaneo (es. limite di richieste): si riprova alla traccia successiva.
    with _cover_lock:
        # Le tracce dello stesso anime riusano l'immagine; anche l'assenza certa viene ricordata.
        _cover_cache[key] = cover
        while len(_cover_cache) > COVER_CACHE_SIZE:
            _cover_cache.pop(next(iter(_cover_cache)))
    return cover


def id3_tag(tags, cover=None):
    """Tag ID3v2.3 con testo UTF-16, il formato letto da Windows e dalla maggior parte dei lettori."""
    frames = b""
    for key, value in tags.items():
        frame_id = ID3_FRAMES.get(key)
        if not frame_id:
            continue
        encoded = value.encode("utf-16")
        # COMM: codifica, lingua, descrizione vuota (solo BOM + terminatore), testo.
        data = (b"\x01eng" + "".encode("utf-16") + b"\x00\x00" + encoded if frame_id == "COMM"
                else b"\x01" + encoded)
        frames += frame_id.encode("ascii") + len(data).to_bytes(4, "big") + b"\x00\x00" + data
    if cover:
        image, mime = cover
        # APIC: codifica Latin-1, tipo MIME, tipo 3 (copertina anteriore), descrizione vuota, immagine.
        data = b"\x00" + mime.encode("ascii") + b"\x00\x03\x00" + image
        frames += b"APIC" + len(data).to_bytes(4, "big") + b"\x00\x00" + data
    size = len(frames)
    synchsafe = bytes((size >> shift) & 0x7F for shift in (21, 14, 7, 0))
    return b"ID3\x03\x00\x00" + synchsafe + frames


def strip_id3(data):
    """Rimuove un eventuale tag ID3v2 già presente all'inizio del file MP3."""
    if len(data) >= 10 and data[:3] == b"ID3" and all(byte < 0x80 for byte in data[6:10]):
        size = sum(byte << shift for byte, shift in zip(data[6:10], (21, 14, 7, 0))) + 10
        if data[5] & 0x10:
            size += 10
        return data[size:]
    return data


def ffmpeg_metadata_args(tags, extension):
    args = ["-map_metadata", "-1"]
    for key, value in tags.items():
        args += ["-metadata", f"{key}={value}"]
    return args + (["-write_id3v2", "1"] if extension == ".aac" else ["-id3v2_version", "3"])


def filename_for_song(song, template, language="EN", row_number=None):
    if not isinstance(language, str) or language not in ("EN", "JP"):
        raise ValueError("Lingua del nome anime non valida.")
    if row_number is not None and (type(row_number) is not int or row_number <= 0):
        raise ValueError("Numero di riga non valido.")
    anime = anime_name(song, language)
    dub, rebroadcast = song.get("isDub"), song.get("isRebroadcast")
    # Nel nome del file la barra verrebbe tolta ("DubRebroadcast"): qui si usa uno spazio.
    broadcast = "Dub Rebroadcast" if dub and rebroadcast else "Dub" if dub else "Rebroadcast" if rebroadcast else "Normal"
    values = {
        "Row Number": row_number,
        "ANN ID": song.get("annId"),
        "ANN Song ID": song.get("annSongId"),
        "AMQ Song ID": song.get("amqSongId"),
        "Season": song.get("animeVintage") or "Season sconosciuta",
        "Anno": anime_year(song) or "Anno sconosciuto",
        "Anime Type": song.get("animeType"),
        "Anime": anime or "Anime sconosciuto",
        "Broadcast": broadcast,
        "Song Type": song.get("songType") or "Tipo sconosciuto",
        "Performance": song.get("songCategory"),
        "Song Name": song.get("songName") or "Senza titolo",
        "Artist": song.get("songArtist") or "Artista sconosciuto",
        "Composer": song.get("songComposer"),
        "Arranger": song.get("songArranger"),
        "Difficulty": song.get("songDifficulty"),
        "Length": song.get("songLength"),
        "Sorgente": "Audio" if song.get("audio") else "Video" if song.get("HQ") or song.get("MQ") else "Non disponibile",
    }
    values = {key: "Non disponibile" if value is None or value == "" else str(value)
              for key, value in values.items()}
    values.update({alias: values[column] for alias, column in TEMPLATE_ALIASES.items()})
    return safe_filename(template.format_map(values))


def reserve_output(directory, name, extension):
    for index in range(10000):
        suffix = f" ({index})" if index else ""
        path = directory / f"{name}{suffix}{extension}"
        try:
            return path, path.open("xb")
        except FileExistsError:
            continue
    raise OSError("Impossibile trovare un nome libero per il file.")


def copy_media(url, output):
    request = Request(url, headers={"User-Agent": HEADERS["User-Agent"]})
    try:
        with urlopen(request, timeout=60) as response:
            shutil.copyfileobj(response, output, length=128 * 1024)
    except (HTTPError, URLError, TimeoutError, OSError) as exc:
        raise RuntimeError(f"Download non riuscito: {exc}") from exc


def copy_from_mirrors(urls, output):
    """Prova i server nell'ordine indicato; se uno fallisce riparte da zero con il successivo."""
    errors = []
    for url in urls:
        try:
            copy_media(url, output)
            return
        except RuntimeError as exc:
            errors.append(f"{urlparse(url).hostname}: {exc}")
            output.seek(0)
            output.truncate()
    raise RuntimeError("Download non riuscito da tutti i server: " + "; ".join(errors))


def download_song(song, directory, output_format="mp3", template=DEFAULT_TEMPLATE, language="EN", row_number=None,
                  title_tag="song", cover=True):
    validate_options(output_format, template)
    validate_title_tag(title_tag)
    if not isinstance(cover, bool):
        raise ValueError("Opzione della copertina non valida.")
    directory = Path(directory)
    if not directory.is_dir():
        raise ValueError("La cartella di destinazione non esiste.")
    audio = song.get("audio")
    video = song.get("HQ") or song.get("MQ")
    if not audio and not video:
        raise ValueError("Nessun file audio o video disponibile per questa traccia.")
    sources = media_urls(audio or video)
    source = sources[0]
    name = filename_for_song(song, template, language, row_number)
    tags = song_metadata(song, language, title_tag)
    original_extension = Path(urlparse(source).path).suffix.lower() if audio else ""
    if audio and original_extension not in {".mp3", ".m4a", ".ogg", ".opus", ".wav", ".flac", ".aac"}:
        raise ValueError("Formato audio non riconosciuto.")
    # Se l'audio di origine è già nel formato richiesto viene copiato così com'è, senza ricodifica.
    extension = f".{output_format}"
    needs_conversion = not audio or extension != original_extension
    ffmpeg = shutil.which("ffmpeg") if needs_conversion else None
    if needs_conversion and not ffmpeg:
        raise RuntimeError("Questa traccia richiede FFmpeg per convertire o estrarre l'audio.")
    existing = directory / f"{name}{extension}"
    if existing.exists():
        raise AlreadyDownloaded(existing, f"Esiste già il file {existing.name}.")
    image = fetch_cover(song) if cover else None
    # Il file viene scritto come ".nome.ext.part" e prende il nome definitivo solo a download concluso,
    # così nella cartella non compare un file finale vuoto o incompleto mentre il lavoro è in corso.
    part_path, output = reserve_output(directory, f".{name}{extension}", ".part")
    path = None
    try:
        if not needs_conversion:
            with output:
                copy_from_mirrors(sources, output)
        else:
            output.close()
            with tempfile.TemporaryDirectory(prefix="anime-music-") as tmp:
                media_path = Path(tmp) / "media"
                with media_path.open("wb") as downloaded:
                    copy_from_mirrors(sources, downloaded)
                codec_args = (["-codec:a", "aac", "-b:a", "192k", "-f", "adts"] if extension == ".aac"
                              else ["-codec:a", "libmp3lame", "-q:a", "2", "-f", "mp3"])
                result = subprocess.run(
                    [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                     "-i", str(media_path), "-vn", *codec_args,
                     *ffmpeg_metadata_args(tags, extension), str(part_path)],
                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if result.returncode:
                    raise RuntimeError(f"FFmpeg non è riuscito a estrarre l'audio: {result.stderr.strip()}")
        if not needs_conversion or image:
            # Il tag ID3 (con l'eventuale copertina) va all'inizio del file, sia MP3 sia AAC (ADTS): il file
            # (pochi MB) viene riscritto. Dopo FFmpeg serve solo per la copertina, che FFmpeg non scrive in ADTS.
            part_path.write_bytes(id3_tag(tags, image) + strip_id3(part_path.read_bytes()))
        # reserve_output crea il nome finale in modo esclusivo; poi il contenuto completo lo sostituisce.
        path, placeholder = reserve_output(directory, name, extension)
        placeholder.close()
        os.replace(part_path, path)
        return path
    except Exception:
        output.close()
        part_path.unlink(missing_ok=True)
        if path is not None:
            path.unlink(missing_ok=True)
        raise


def song_key(song):
    """La stessa canzone può comparire in più anime: amqSongId la identifica, annSongId è il ripiego."""
    for field in ("amqSongId", "annSongId"):
        value = song.get(field)
        if type(value) is int and value > 0:
            return f"{field}:{value}"
    return None


class DownloadHistory:
    """Cronologia dei download salvata in un file JSON, usata anche per evitare i duplicati."""

    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.Lock()

    def _load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []
        except (OSError, ValueError, UnicodeError):
            # Un file danneggiato viene conservato a parte invece di essere sovrascritto.
            self.path.replace(self.path.with_name(self.path.name + ".danneggiato"))
            return []
        return [entry for entry in data if isinstance(entry, dict)] if isinstance(data, list) else []

    def _save(self, entries):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_name(self.path.name + ".tmp")
        temp.write_text(json.dumps(entries[-HISTORY_LIMIT:], ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(temp, self.path)

    def entries(self):
        """Voci dalla più recente alla più vecchia."""
        with self.lock:
            return list(reversed(self._load()))

    def clear(self):
        with self.lock:
            self._save([])

    def add(self, song, status, path=None, message=""):
        anime = song.get("animeENName") or song.get("animeJPName") or ""
        entry = {
            "time": datetime.now().isoformat(timespec="seconds"),
            "status": status,
            "key": song_key(song),
            "annSongId": song.get("annSongId"),
            "title": song.get("songName") or "",
            "artist": song.get("songArtist") or "",
            "anime": anime,
            "file": Path(path).name if path else "",
            "path": str(path) if path else "",
            "message": message,
        }
        with self.lock:
            entries = self._load()
            entries.append(entry)
            self._save(entries)
        return entry

    def downloaded_file(self, song):
        """Percorso di un download precedente della stessa canzone ancora presente su disco."""
        key = song_key(song)
        if key is None:
            return None
        with self.lock:
            entries = self._load()
        for entry in reversed(entries):
            if entry.get("key") == key and entry.get("status") == STATUS_DOWNLOADED and entry.get("path"):
                path = Path(entry["path"])
                if path.is_file():
                    return path
        return None


def download_with_history(history, song, directory, *args, **kwargs):
    """Scarica la traccia saltando i duplicati e registra sempre l'esito nella cronologia."""
    try:
        previous = history.downloaded_file(song)
        if previous is not None:
            raise AlreadyDownloaded(previous, f"Già scaricata come {previous.name}.")
        path = download_song(song, directory, *args, **kwargs)
    except AlreadyDownloaded as exc:
        return history.add(song, STATUS_SKIPPED, exc.path, str(exc))
    except Exception as exc:
        history.add(song, STATUS_FAILED, message=str(exc))
        raise
    return history.add(song, STATUS_DOWNLOADED, path)
