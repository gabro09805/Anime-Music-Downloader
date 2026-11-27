import json
import logging
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path
from urllib.parse import urlsplit

from anison_service import MATCH_THRESHOLD, list_source, match_song, seasons
from song_service import (DEFAULT_TEMPLATE, STATUS_FAILED, DownloadHistory, SearchDisabled, advanced_search,
                          anime_year, download_with_history, get_song, search_songs, validate_options)


ROOT = Path(__file__).resolve().parent
DOWNLOAD_DIR = Path(os.environ.get("DOWNLOAD_DIR", "/downloads"))
HISTORY = DownloadHistory(os.environ.get("HISTORY_FILE") or DOWNLOAD_DIR / ".cronologia-download.json")
# Opzioni dell'interfaccia web, condivise da tutti i browser (nel container: la cartella /config).
CONFIG_DIR = Path(os.environ.get("CONFIG_DIR") or DOWNLOAD_DIR)
API_PATHS = ("/api/search", "/api/download", "/api/options/validate", "/api/history", "/api/history/clear",
             "/api/settings", "/api/anison/list", "/api/anison/seasons", "/api/anison/match")
HISTORY_FIELDS = ("time", "status", "annSongId", "title", "artist", "anime", "file", "message")
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/anison.js": ("anison.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}
MAX_REQUEST_SIZE = 16384
MAX_SAVED_CHOICES = 500
# Segnaposto di index.html sostituito con le impostazioni salvate, lette dalla pagina all'avvio.
SETTINGS_MARKER = b'<script id="saved-settings" type="application/json">{}</script>'
PRIVATE_NETWORKS = tuple(IPv4Network(network) for network in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
# Nomi host aggiuntivi (es. il dominio pubblicato tramite reverse proxy), separati da virgole.
ALLOWED_HOSTS = frozenset(
    name.strip().lower().rstrip(".") for name in os.environ.get("ALLOWED_HOSTS", "").split(",") if name.strip()
)


def song_summary(song):
    """Traccia di AnisongDB nel formato usato dalle tabelle dell'interfaccia web."""
    return {"id": song.get("annSongId"), "anime": song.get("animeENName") or song.get("animeJPName") or "",
            "season": song.get("animeVintage") if isinstance(song.get("animeVintage"), str) else "",
            "year": anime_year(song),
            "type": song.get("songType") or "", "title": song.get("songName") or "",
            "artist": song.get("songArtist") or "",
            "source": "Audio" if song.get("audio") else "Video" if song.get("HQ") or song.get("MQ") else "",
            "details": song}


def clean_setting(body):
    """Controlla una modifica delle impostazioni web e restituisce (chiave, valore da salvare)."""
    key, value = body.get("key"), body.get("value")
    if key == "options":
        if not isinstance(value, dict):
            raise ValueError("Opzioni non valide.")
        validate_options(value.get("format"), value.get("template"))
        if value.get("language") not in ("EN", "JP"):
            raise ValueError("Lingua del nome anime non valida.")
        return key, {name: value[name] for name in ("format", "template", "language")}
    if key in ("columns", "columnOrder"):
        if (not isinstance(value, list) or len(value) > 50 or len(set(map(str, value))) != len(value)
                or any(not isinstance(item, str) or not 0 < len(item) <= 40 for item in value)):
            raise ValueError("Elenco delle colonne non valido.")
        return key, value
    if key == "anisonChoice":
        song_id = body.get("id")
        candidate = value.get("candidate") if isinstance(value, dict) else None
        if (type(song_id) is not int
                or not (value == {"none": True} or (isinstance(candidate, dict) and len(value) == 1
                                                     and type(candidate.get("id")) is int))):
            raise ValueError("Scelta del brano non valida.")
        return key, (song_id, value)
    raise ValueError("Impostazione sconosciuta.")


class WebSettings:
    """Impostazioni dell'interfaccia web in un file JSON sul server, uguali per tutti i browser."""

    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.Lock()

    def _load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (ValueError, UnicodeError):
            # Un file danneggiato viene conservato a parte invece di essere sovrascritto.
            self.path.replace(self.path.with_name(self.path.name + ".danneggiato"))
            return {}
        return data if isinstance(data, dict) else {}

    def values(self):
        with self.lock:
            return self._load()

    def update(self, key, value):
        with self.lock:
            data = self._load()
            if key == "anisonChoice":
                # Una scelta alla volta (le richieste sono limitate a 16 KB); restano le ultime 500.
                song_id, choice = value
                choices = [item for item in data.get("anisonChoices", [])
                           if isinstance(item, list) and len(item) == 2 and item[0] != song_id]
                data["anisonChoices"] = (choices + [[song_id, choice]])[-MAX_SAVED_CHOICES:]
            else:
                data[key] = value
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_name(self.path.name + ".tmp")
            temp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(temp, self.path)


SETTINGS = WebSettings(CONFIG_DIR / "impostazioni-web.json")


def same_origin(origin, host):
    """L'Origin deve indicare lo stesso host della richiesta, in HTTP o HTTPS (dietro reverse proxy)."""
    if origin.scheme not in ("http", "https") or origin.path or origin.query or origin.fragment:
        return False
    if origin.username or origin.password or not origin.hostname or origin.hostname != host.hostname:
        return False
    # Un proxy può inoltrare l'Host senza porta (es. HTTPS esposto su una porta non standard).
    return host.port is None or origin.port == host.port


class Handler(BaseHTTPRequestHandler):
    def valid_host(self):
        try:
            host = urlsplit("//" + self.headers.get("Host", ""))
            hostname = host.hostname
            allowed_host = hostname in ("localhost", "127.0.0.1", "::1") or hostname in ALLOWED_HOSTS
            if not allowed_host and hostname:
                address = IPv4Address(hostname)
                allowed_host = any(address in network for network in PRIVATE_NETWORKS)
            return (allowed_host
                    and not host.username and not host.password and (host.port is None or host.port > 0)
                    and not host.path and not host.query and not host.fragment)
        except ValueError:
            return False

    def send_data(self, status, data, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, status, value):
        self.send_data(status, json.dumps(value, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def do_GET(self):
        if not self.valid_host():
            self.send_json(403, {"error": "Host non autorizzato."})
            return
        resource = STATIC_FILES.get(urlsplit(self.path).path)
        if resource is None:
            self.send_json(404, {"error": "Pagina non trovata."})
            return
        filename, content_type = resource
        try:
            data = (ROOT / "web" / filename).read_bytes()
        except OSError:
            logging.exception("Impossibile leggere la risorsa %s", filename)
            self.send_json(500, {"error": "Impossibile caricare la pagina."})
            return
        if filename == "index.html":
            try:
                settings = SETTINGS.values()
            except OSError:
                logging.exception("Impossibile leggere le impostazioni salvate")
                settings = {}
            # "<" è codificato perché il JSON finisce dentro un tag <script>.
            payload = json.dumps(settings, ensure_ascii=False).replace("<", r"\u003c").encode("utf-8")
            data = data.replace(SETTINGS_MARKER, SETTINGS_MARKER.replace(b"{}", payload))
        self.send_data(200, data, content_type)

    def do_POST(self):
        if self.path not in API_PATHS:
            self.send_json(404, {"error": "Operazione non trovata."})
            return
        try:
            origin = urlsplit(self.headers.get("Origin", ""))
            host = urlsplit("//" + self.headers.get("Host", ""))
            allowed = self.valid_host() and same_origin(origin, host)
        except ValueError:
            allowed = False
        if not allowed:
            self.send_json(403, {"error": "Origine della richiesta non autorizzata."})
            return
        if self.headers.get_content_type() != "application/json":
            self.send_json(415, {"error": "La richiesta deve essere in formato JSON."})
            return
        try:
            length = int(self.headers.get("Content-Length", ""))
            if not 0 < length <= MAX_REQUEST_SIZE:
                raise ValueError("Dimensione della richiesta non valida.")
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError("Richiesta non valida.")
            if self.path == "/api/search":
                if body.get("advanced") is not None:
                    songs = advanced_search(body["advanced"])
                else:
                    query = body.get("query")
                    category = body.get("category")
                    if not isinstance(query, str) or not isinstance(category, str):
                        raise ValueError("Inserisci un termine e una categoria di ricerca validi.")
                    songs = search_songs(query, category)
                self.send_json(200, {"songs": [song_summary(song) for song in songs]})
            elif self.path == "/api/anison/list":
                self.send_json(200, list_source(body.get("source"), body.get("query", "")))
            elif self.path == "/api/anison/seasons":
                self.send_json(200, {"years": seasons()})
            elif self.path == "/api/anison/match":
                matches = match_song(*(body.get(key, "") for key in ("title", "artist", "anime", "type")))
                self.send_json(200, {"candidates": [{**song_summary(song), "score": score}
                                                    for score, song in matches],
                                     "threshold": MATCH_THRESHOLD})
            elif self.path == "/api/history":
                self.send_json(200, {"entries": [{field: entry.get(field) for field in HISTORY_FIELDS}
                                                 for entry in HISTORY.entries()]})
            elif self.path == "/api/history/clear":
                HISTORY.clear()
                self.send_json(200, {"ok": True})
            elif self.path == "/api/settings":
                SETTINGS.update(*clean_setting(body))
                self.send_json(200, {"ok": True})
            elif self.path == "/api/options/validate":
                validate_options(body.get("format"), body.get("template"))
                self.send_json(200, {"ok": True})
            else:
                self.download(body)
        except (ValueError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            self.send_json(400, {"error": str(exc)})
        except SearchDisabled as exc:
            # Situazione temporanea e prevista: l'interfaccia la riconosce dal codice e la mostra a parte.
            self.send_json(503, {"error": str(exc), "code": "ricerca_disattivata"})
        except (RuntimeError, OSError) as exc:
            logging.exception("Operazione non riuscita")
            self.send_json(502, {"error": str(exc)})


    def download(self, body):
        try:
            output_format = body.get("format", "mp3")
            template = body.get("template", DEFAULT_TEMPLATE)
            validate_options(output_format, template)
            language = body.get("language", "EN")
            row_number = body.get("row_number")
            if not isinstance(language, str) or language not in ("EN", "JP"):
                raise ValueError("Lingua del nome anime non valida.")
            if row_number is not None and (type(row_number) is not int or row_number <= 0):
                raise ValueError("Numero di riga non valido.")
            song = get_song(body.get("id"))
        except (ValueError, RuntimeError, OSError) as exc:
            # Anche le richieste fallite prima di trovare la traccia compaiono nella cronologia.
            song_id = body.get("id")
            HISTORY.add({"annSongId": song_id if type(song_id) is int else None}, STATUS_FAILED, message=str(exc))
            raise
        entry = download_with_history(HISTORY, song, DOWNLOAD_DIR, output_format, template, language, row_number)
        self.send_json(200, {"status": entry["status"], "filename": entry["file"], "message": entry["message"]})


def main():
    if not DOWNLOAD_DIR.is_dir():
        raise SystemExit(f"La cartella dei download non esiste: {DOWNLOAD_DIR}")
    port = int(os.environ.get("PORT", "8080"))
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    print(f"Server in ascolto sulla porta {port}; download in {DOWNLOAD_DIR}, impostazioni in {CONFIG_DIR}",
          flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
