"""Lettura delle liste di brani di anison.online e abbinamento con le tracce di AnisongDB.

anison.online non ha un'API: le pagine HTML vengono analizzate. Alcuni testi sono offuscati con
o('<base64 di testo URL-encoded>', '<id dello span>') e vengono decodificati come fa il sito.
"""

import base64
import re
import threading
import time
import unicodedata
from difflib import SequenceMatcher
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit
from urllib.request import Request, urlopen

from song_service import HEADERS, search_songs


BASE_URL = "https://anison.online"
HOSTS = ("anison.online", "www.anison.online")
# Pagine che contengono elenchi di brani; la lingua è sempre l'inglese (titoli in romaji, come su AMQ).
PATH_PATTERN = re.compile(r"/(?:(?:en|ja|zh|ko)(?:/|$))?(song|search|season|anime/\d+|artist/[^/]+)?/?")
QUERY_KEYS = ("search_text", "season_id", "view", "year", "type", "tags", "bpm", "category_id", "page")
MAX_PAGE_SIZE = 5 * 1024 * 1024
# robots.txt di anison.online chiede almeno 1 secondo tra una richiesta e l'altra.
CRAWL_DELAY = 1.0
SEASONS_TTL = 3600
MATCH_THRESHOLD = 0.7
MAX_CANDIDATES = 8
VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
TYPE_STYLE = re.compile(r"color:\s*#\w+;\s*border-color:")
OBFUSCATED = re.compile(r"""\bo\(\s*'([A-Za-z0-9+/=]*)'\s*,\s*'([\w-]+)'\s*\)""")

_fetch_lock = threading.Lock()
_last_fetch = 0.0
_seasons_cache = (0.0, None)


def page_url(value):
    """URL di anison.online ricostruito dai soli componenti ammessi (evita richieste verso altri siti)."""
    if not isinstance(value, str) or not value.strip() or len(value) > 2000:
        raise ValueError("Inserisci un link di anison.online.")
    value = value.strip()
    if "://" not in value and not value.startswith("/"):
        value = "https://" + value
    parts = urlsplit(value)
    if parts.scheme or parts.netloc:
        if (parts.scheme not in ("http", "https") or (parts.hostname or "").lower() not in HOSTS
                or parts.username or parts.password or parts.port not in (None, 80, 443)):
            raise ValueError("Il link deve essere una pagina di anison.online.")
    match = PATH_PATTERN.fullmatch(parts.path or "/")
    if not match:
        raise ValueError("Pagina di anison.online non supportata: usa la home, una ricerca, "
                         "una stagione, un anime o un artista.")
    section = match.group(1) or ""
    if section.startswith("artist/"):
        section = "artist/" + quote(unquote(section[len("artist/"):]), safe="")
    query = [(key, val) for key, val in parse_qsl(parts.query) if key in QUERY_KEYS and len(val) <= 200]
    return f"{BASE_URL}/en/{section}" + (f"?{urlencode(query)}" if query else "")


def fetch_page(url):
    global _last_fetch
    request = Request(url, headers={"User-Agent": HEADERS["User-Agent"], "Accept-Language": "en"})
    with _fetch_lock:
        wait = _last_fetch + CRAWL_DELAY - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        try:
            with urlopen(request, timeout=30) as response:
                final = urlsplit(response.geturl())
                if (final.hostname or "").lower() not in HOSTS:
                    raise RuntimeError("anison.online ha reindirizzato verso un altro sito.")
                data = response.read(MAX_PAGE_SIZE + 1)
        except HTTPError as exc:
            if exc.code == 404:
                raise ValueError("Pagina non trovata su anison.online.") from exc
            raise RuntimeError(f"Errore HTTP {exc.code} da anison.online.") from exc
        except (URLError, TimeoutError, OSError) as exc:
            raise RuntimeError(f"Impossibile contattare anison.online: {exc}") from exc
        finally:
            _last_fetch = time.monotonic()
    if len(data) > MAX_PAGE_SIZE:
        raise RuntimeError("La pagina di anison.online è troppo grande.")
    return data.decode("utf-8", errors="replace")


def decode_obfuscated(html):
    texts = {}
    for encoded, element_id in OBFUSCATED.findall(html):
        try:
            texts[element_id] = unquote(base64.b64decode(encoded).decode("utf-8"), errors="replace")
        except (ValueError, UnicodeDecodeError):
            continue
    return texts


def clean(text):
    return re.sub(r"\s+", " ", text).strip()


class _PageParser(HTMLParser):
    """Trasforma la pagina in una sequenza di eventi: brani, link ad anime e artisti, etichette di tipo."""

    def __init__(self, texts):
        super().__init__(convert_charrefs=True)
        self.texts = texts
        self.events = []
        self.anime_names = {}
        self.artist_names = {}
        self.stack = []
        self.ignore_depth = None   # dentro <script>/<style> o uno span offuscato già sostituito
        self.link = None
        self.type_label = None

    def handle_starttag(self, tag, attrs):
        if tag in VOID_TAGS:
            return
        attrs = dict(attrs)
        self.stack.append(tag)
        depth = len(self.stack)
        if self.ignore_depth is not None:
            return
        if tag in ("script", "style"):
            self.ignore_depth = depth
            return
        if tag == "span" and attrs.get("id") in self.texts:
            self.text(self.texts[attrs["id"]])
            self.ignore_depth = depth
            return
        if tag == "a" and self.link is None:
            self.start_link(attrs.get("href") or "", depth)
        elif tag == "div" and self.link is not None and self.link["kind"] == "song" and depth == self.link["depth"] + 1:
            self.link["parts"].append([])
        elif tag == "div" and self.link is None and TYPE_STYLE.search(attrs.get("style") or ""):
            self.type_label = {"depth": depth, "text": []}

    def start_link(self, href, depth):
        path, _, fragment = href.partition("#")
        song = re.fullmatch(r"song(\d+)", fragment)
        anime = re.fullmatch(r"/en/anime/(\d+)", path)
        if song and (anime or not path):
            self.link = {"kind": "song", "song_id": int(song.group(1)),
                         "anime_id": int(anime.group(1)) if anime else None, "parts": [[]]}
        elif anime and not fragment:
            self.link = {"kind": "anime", "anime_id": int(anime.group(1)), "parts": [[]]}
        elif re.fullmatch(r"/en/artist/[^/?]+", path):
            self.link = {"kind": "artist", "path": path, "parts": [[]]}
        else:
            return
        self.link["depth"] = depth

    def handle_endtag(self, tag):
        if tag in VOID_TAGS or tag not in self.stack:
            return
        while self.stack:
            depth = len(self.stack)
            if self.ignore_depth == depth:
                self.ignore_depth = None
            if self.link is not None and self.link["depth"] == depth:
                self.finish_link()
            if self.type_label is not None and self.type_label["depth"] == depth:
                label = clean("".join(self.type_label["text"]))
                if label and len(label) <= 40:
                    self.events.append({"kind": "type", "text": label})
                self.type_label = None
            if self.stack.pop() == tag:
                break

    def finish_link(self):
        link, self.link = self.link, None
        parts = [clean("".join(part)) for part in link["parts"]]
        if link["kind"] == "song":
            texts = [part for part in parts if part]
            # Il titolo è il primo blocco di testo; in alcune liste il secondo è l'artista.
            title = texts[0] if texts else ""
            artist = texts[1] if len(texts) > 1 else ""
            self.events.append({"kind": "song", "song_id": link["song_id"], "anime_id": link["anime_id"],
                                "title": title, "artist": artist})
        elif link["kind"] == "anime":
            name = parts[0]
            if name and not name.startswith("..."):
                self.anime_names.setdefault(link["anime_id"], []).append(name)
                self.events.append({"kind": "anime", "anime_id": link["anime_id"]})
        else:
            name = " ".join(part for part in parts if part)
            if name:
                self.artist_names.setdefault(link["path"], []).append(name)
                self.events.append({"kind": "artist", "text": name, "path": link["path"]})

    def handle_data(self, data):
        if self.ignore_depth is None:
            self.text(data)

    def text(self, data):
        if self.link is not None:
            self.link["parts"][-1].append(data)
        if self.type_label is not None:
            self.type_label["text"].append(data)


def parse_songs(html, url):
    """Brani presenti in una pagina di anison.online, senza duplicati e nell'ordine della pagina."""
    path = urlsplit(url).path
    page_anime = re.fullmatch(r"/en/anime/(\d+)", path)
    page_anime = int(page_anime.group(1)) if page_anime else None
    parser = _PageParser(decode_obfuscated(html))
    parser.feed(html)
    parser.close()
    events = parser.events
    # Il primo link alla pagina stessa è il selettore della lingua ("EN"): conta il percorso di navigazione finale.
    page_artist = parser.artist_names.get(path, [""])[-1] if path.startswith("/en/artist/") else ""

    def anime_name(anime_id):
        names = parser.anime_names.get(anime_id) or [""]
        return names[-1] if anime_id == page_anime else names[0]

    song_positions = [index for index, event in enumerate(events) if event["kind"] == "song"]
    songs, seen = [], {}
    for number, position in enumerate(song_positions):
        event = events[position]
        previous = song_positions[number - 1] if number else -1
        following = song_positions[number + 1] if number + 1 < len(song_positions) else len(events)
        after = events[position + 1:following]
        before = events[previous + 1:position]
        # Nelle liste "per brano" artista, anime e tipo seguono il titolo; nelle liste "per anime"
        # il tipo precede il titolo e l'artista è dentro il link del brano (o è l'artista della pagina).
        # Nelle liste "per brano" subito dopo il titolo c'è il link allo stesso anime; nelle liste
        # "per anime" il primo anime che segue è quello della scheda successiva. Nella pagina di un anime
        # (link relativi "#songN") il tipo precede sempre il titolo.
        next_anime = next((item["anime_id"] for item in after if item["kind"] == "anime"), None)
        listed_after = event["anime_id"] is not None and next_anime == event["anime_id"]
        artist = event["artist"] or next((item["text"] for item in after if item["kind"] == "artist"), "") or page_artist
        source = after if listed_after else reversed(before)
        song_type = next((item["text"] for item in source if item["kind"] == "type"), "")
        anime_id = event["anime_id"] or page_anime
        song = {
            "id": event["song_id"], "animeId": anime_id, "title": event["title"], "artist": artist,
            "anime": anime_name(anime_id), "type": song_type,
            "url": f"{BASE_URL}/en/anime/{anime_id}#song{event['song_id']}" if anime_id else "",
        }
        if song["id"] in seen:
            existing = seen[song["id"]]
            for key, value in song.items():
                if not existing[key]:
                    existing[key] = value
            continue
        seen[song["id"]] = song
        songs.append(song)
    return [song for song in songs if song["title"]]


def next_page(html, url):
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query))
    current = int(query.get("page", "1")) if query.get("page", "1").isdigit() else 1
    for href in re.findall(r'href="([^"]*[?&](?:amp;)?page=\d+[^"]*)"', html):
        href = href.replace("&amp;", "&")
        target = urlsplit(href)
        target_page = dict(parse_qsl(target.query)).get("page", "")
        if target.path == parts.path and target_page.isdigit() and int(target_page) == current + 1:
            return page_url(href)
    return None


def list_page(url):
    url = page_url(url)
    html = fetch_page(url)
    return {"url": url, "songs": parse_songs(html, url), "next": next_page(html, url)}


def list_source(source, query=""):
    """Elenco di brani per la scheda anison.online: ricerca, pagina principale o link incollato."""
    if source == "home":
        return list_page(BASE_URL + "/en/")
    if source in ("song", "anime"):
        if not isinstance(query, str) or not query.strip() or len(query) > 200:
            raise ValueError("Inserisci un termine di ricerca (massimo 200 caratteri).")
        section = "song" if source == "song" else "search"
        return list_page(f"{BASE_URL}/en/{section}?{urlencode({'search_text': query.strip()})}")
    if source == "url":
        return list_page(query)
    raise ValueError("Fonte di anison.online non valida.")


def seasons():
    """Stagioni disponibili (anno, nome, season_id) lette dal selettore delle stagioni del sito."""
    global _seasons_cache
    loaded, cached = _seasons_cache
    if cached is not None and time.monotonic() - loaded < SEASONS_TTL:
        return cached
    html = fetch_page(BASE_URL + "/en/search")
    start = html.find('id="swiper-season"')
    if start < 0:
        raise RuntimeError("Elenco delle stagioni non trovato su anison.online.")
    years, current = [], None
    pattern = re.compile(r'<div[^>]*>\s*(\d{4})\s*</div>|href="/en/season\?season_id=(\d+)"[^>]*>\s*([^<]+?)\s*</a>')
    for year, season_id, name in pattern.findall(html, start):
        if year:
            current = {"year": year, "seasons": []}
            years.append(current)
        elif current is not None and all(item["id"] != int(season_id) for item in current["seasons"]):
            current["seasons"].append({"id": int(season_id), "name": clean(name)})
    years = [year for year in years if year["seasons"]]
    if not years:
        raise RuntimeError("Elenco delle stagioni non trovato su anison.online.")
    _seasons_cache = (time.monotonic(), years)
    return years


# --- Abbinamento con AnisongDB -------------------------------------------------------------------

def normalize(text):
    text = unicodedata.normalize("NFKC", text or "").lower()
    text = re.sub(r"[\W_]+", "", text)
    # Le traslitterazioni delle vocali lunghe variano (Kyoudan/Kyodan, Yuusha/Yusha).
    return re.sub(r"ou|oo", "o", re.sub(r"uu", "u", text))


def strip_brackets(text):
    return clean(re.sub(r"\([^)]*\)|\[[^\]]*\]|（[^）]*）|【[^】]*】", " ", text or ""))


def similarity(left, right):
    best = 0.0
    for a in {normalize(left), normalize(strip_brackets(left))}:
        for b in {normalize(right), normalize(strip_brackets(right))}:
            if not a or not b:
                continue
            ratio = SequenceMatcher(None, a, b).ratio()
            shorter, longer = sorted((len(a), len(b)))
            if shorter >= 4 and (a in b or b in a):
                # Un testo contenuto nell'altro è simile, tanto più quanto le lunghezze sono vicine.
                ratio = max(ratio, 0.75 + 0.2 * shorter / longer)
            best = max(best, ratio)
    return best


def main_artist(artist):
    """Primo nome dell'artista, senza membri tra parentesi, collaborazioni o featuring."""
    first = re.split(r"\s*(?:[,、\[(（]|\bfeat\.?|\bx\b|&)\s*", artist or "", maxsplit=1, flags=re.I)[0]
    return clean(first) or clean(artist or "")


def artist_names(artist):
    """Singoli nomi di un campo artista: interpreti, featuring, membri e doppiatori (CV)."""
    parts = re.split(r"\s*(?:[,、/\[\]()（）]|\bfeat\.?|\bft\.|\bx\b|&)\s*", artist or "", flags=re.I)
    names = []
    for part in parts:
        part = clean(re.sub(r"^(?:CV|VO)\s*[.:：]?\s*", "", part, flags=re.I))
        if part and part not in names:
            names.append(part)
    return names


def voice_actors(artist):
    """Doppiatori indicati come "(CV.Nome)": su AnisongDB sono spesso loro gli artisti del brano."""
    return [clean(name) for name in re.findall(r"\b(?:CV|VO)\s*[.:：]\s*([^)\]）,、]+)", artist or "", flags=re.I)]


SAME_NAME = 0.85


def artist_match(artist, song):
    """Somiglianza dell'artista (0-1) e quanti nomi dell'artista compaiono tra interpreti, compositore e arrangiatore.

    Su anison.online il produttore precede spesso il cantante ("Aqu3ra feat. Personaggio (CV.Doppiatore)"),
    mentre AnisongDB lo indica come compositore: si confronta quindi ogni nome singolarmente.
    """
    if not artist:
        return 0.0, 0
    performer = song.get("songArtist") or ""
    best = similarity(artist, performer)
    fields = [(name, 1.0) for name in artist_names(performer)]
    for key in ("songComposer", "songArranger"):
        fields += [(name, 0.9) for name in artist_names(song.get(key) if isinstance(song.get(key), str) else "")]
    found = 0
    for own in artist_names(artist):
        score = max((weight * similarity(own, name) for name, weight in fields), default=0.0)
        best = max(best, score)
        found += score >= SAME_NAME * 0.9  # un compositore identico (0.9) conta come nome trovato
    return best, found


def anime_similarity(anime, song):
    if not anime:
        return 0.0
    names = [song.get("animeENName"), song.get("animeJPName"), *(song.get("animeAltName") or [])]
    return max((similarity(anime, name) for name in names if isinstance(name, str)), default=0.0)


TYPE_PREFIXES = {"opening": "opening", "ending": "ending", "insert": "insert"}


def same_type(song, song_type):
    """True/False se il tipo di anison.online è confrontabile con quello di AnisongDB, altrimenti None."""
    prefix = TYPE_PREFIXES.get((song_type or "").lower())
    if not prefix:
        return None
    return str(song.get("songType") or "").lower().startswith(prefix)


def match_score(song, title, artist, anime, song_type):
    title_score = similarity(title, song.get("songName") or "")
    artist_score = artist_match(artist, song)[0]
    anime_score = anime_similarity(anime, song)
    if anime and artist:
        score = 0.6 * title_score + 0.25 * artist_score + 0.15 * anime_score
    elif artist:
        score = 0.7 * title_score + 0.3 * artist_score
    elif anime:
        score = 0.75 * title_score + 0.25 * anime_score
    else:
        score = title_score
    if same_type(song, song_type):
        score += 0.04
    if song.get("audio") or song.get("HQ") or song.get("MQ"):
        score += 0.01
    return min(score, 1.0)


def title_free_match(candidates, artist, anime, song_type):
    """Promuove il brano riconoscibile senza titolo, che può essere tradotto (Starry Sea / UsaHoshi Furu Umi).

    Vale solo se un'unica traccia dello stesso anime e dello stesso tipo ha più nomi dell'artista in comune
    di tutte le altre. Se il tipo è noto la traccia viene scelta in automatico, altrimenti resta appena
    sotto la soglia e va in cima alla scelta manuale.
    """
    if not artist or not anime:
        return
    found = []
    for song_id, (score, song) in candidates.items():
        if same_type(song, song_type) is False or anime_similarity(anime, song) < SAME_NAME:
            continue
        artist_score, names = artist_match(artist, song)
        if artist_score >= SAME_NAME:
            found.append((names, song_id))
    found.sort(reverse=True)
    if not found or (len(found) > 1 and found[0][0] == found[1][0]):
        return
    song_id = found[0][1]
    score, song = candidates[song_id]
    target = MATCH_THRESHOLD + 0.05 if same_type(song, song_type) else MATCH_THRESHOLD - 0.01
    candidates[song_id] = (max(score, target), song)


def match_song(title, artist="", anime="", song_type=""):
    """Tracce di AnisongDB più simili al brano di anison.online, dalla più probabile."""
    for name, value in (("titolo", title), ("artista", artist), ("anime", anime), ("tipo", song_type)):
        if not isinstance(value, str) or len(value) > 500:
            raise ValueError(f"Campo {name} non valido.")
    title, artist, anime = clean(title), clean(artist), clean(anime)
    if not title:
        raise ValueError("Il brano non ha un titolo da cercare.")
    candidates = {}

    def add(query, category):
        if len(query) < 2:
            return
        for song in search_songs(query, category):
            song_id = song.get("annSongId")
            if type(song_id) is int and song_id > 0 and song_id not in candidates:
                candidates[song_id] = (match_score(song, title, artist, anime, song_type), song)

    def best():
        return max((score for score, _ in candidates.values()), default=0.0)

    errors = []

    def attempt(query, category):
        # Una ricerca che fallisce non ferma le altre: durante le partite classificate di AMQ AnisongDB
        # disattiva la ricerca per titolo e artista, ma quella per anime continua a funzionare.
        try:
            add(query, category)
        except RuntimeError as exc:
            errors.append(exc)

    attempt(strip_brackets(title) or title, "Titolo")
    searched = set()
    if best() < 0.85 and artist:
        searched.add(normalize(main_artist(artist)))
        attempt(main_artist(artist), "Artista")
    if best() < MATCH_THRESHOLD and anime:
        attempt(strip_brackets(anime) or anime, "Anime")
    if best() < MATCH_THRESHOLD:
        # Il cantante vero è spesso il doppiatore tra parentesi ("Personaggio (CV.Doppiatore)").
        actor = next((name for name in voice_actors(artist) if normalize(name) not in searched), "")
        if actor:
            attempt(actor, "Artista")
    if not candidates and errors:
        raise errors[-1]
    if best() < MATCH_THRESHOLD:
        title_free_match(candidates, artist, anime, song_type)
    ranked = sorted(candidates.values(), key=lambda item: item[0], reverse=True)[:MAX_CANDIDATES]
    return [(round(score, 3), song) for score, song in ranked]
