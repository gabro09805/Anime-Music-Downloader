"""Libreria: i brani già presenti nella cartella dei download, con i loro metadati e la copertina.

I metadati vengono letti dal tag ID3v2 all'inizio del file (MP3 e AAC/ADTS, come li scrive download_song).
Ai brani senza copertina la si può aggiungere: la traccia viene riconosciuta su AnisongDB (prima dalla
cronologia dei download, poi dai metadati) e l'immagine arriva dagli stessi siti usati durante il download.
"""

import os
import re
import tempfile
from datetime import datetime
from pathlib import Path

from anison_service import MATCH_THRESHOLD, match_song, similarity
from song_service import (ID3_FRAMES, STATUS_DOWNLOADED, STATUS_SKIPPED, fetch_cover, get_song, id3_tag,
                          image_type)


LIBRARY_EXTENSIONS = (".mp3", ".aac")
# Un tag più grande di così non è un tag ragionevole (le copertine sono al massimo 8 MB).
MAX_TAG_SIZE = 32 * 1024 * 1024
TAG_FIELDS = ("title", "artist", "album", "composer", "date", "genre", "comment")
TAG_LABELS = {"title": "Titolo", "artist": "Artista", "album": "Anime (album)", "composer": "Compositore",
              "date": "Anno", "genre": "Genere", "comment": "Commento"}
# Lunghezza massima di un metadato modificato a mano.
MAX_TAG_TEXT = 1000
# Frame di testo letti, per ID3v2.3/2.4 e per il vecchio ID3v2.2 (identificativi di tre lettere).
READ_FRAMES = {**{frame: key for key, frame in ID3_FRAMES.items()}, "TDRC": "date",
               "TT2": "title", "TP1": "artist", "TAL": "album", "TCM": "composer", "TYE": "date",
               "TCO": "genre", "COM": "comment"}
TEXT_ENCODINGS = {0: "latin-1", 1: "utf-16", 2: "utf-16-be", 3: "utf-8"}
SONG_TYPES = ("opening", "ending", "insert")
# Esiti dell'aggiunta della copertina.
COVER_ADDED, COVER_PRESENT, COVER_NOT_FOUND, SONG_NOT_FOUND = (
    "aggiunta", "già presente", "copertina non trovata", "traccia non trovata")


def _synchsafe(data):
    return sum(byte << shift for byte, shift in zip(data, (21, 14, 7, 0)))


def _synchsafe_bytes(size):
    return bytes((size >> shift) & 0x7F for shift in (21, 14, 7, 0))


def _unsync(data):
    return data.replace(b"\xff\x00", b"\xff")


def _split_terminated(data, encoding):
    """Divide al primo terminatore della codifica: (testo, resto)."""
    if encoding in (1, 2):
        for index in range(0, len(data) - 1, 2):
            if data[index:index + 2] == b"\x00\x00":
                return data[:index], data[index + 2:]
        return data, b""
    text, _, rest = data.partition(b"\x00")
    return text, rest


def _decode(data, encoding):
    try:
        text = data.decode(TEXT_ENCODINGS.get(encoding, "latin-1"), errors="replace")
    except UnicodeError:
        return ""
    # In ID3v2.4 più valori sono separati da un carattere nullo.
    return " / ".join(part.strip() for part in text.split("\x00") if part.strip())


def parse_frames(tag):
    """Frame di un tag ID3v2 completo (intestazione inclusa) come (versione, [(id, flag, contenuto)])."""
    if len(tag) < 10 or tag[:3] != b"ID3" or tag[3] not in (2, 3, 4):
        return None, []
    version, flags = tag[3], tag[5]
    body = tag[10:10 + _synchsafe(tag[6:10])]
    if flags & 0x80 and version < 4:
        body = _unsync(body)
    if flags & 0x40 and version >= 3:
        # Intestazione estesa: in ID3v2.3 la dimensione la esclude, in ID3v2.4 la include.
        size = int.from_bytes(body[:4], "big") + 4 if version == 3 else _synchsafe(body[:4])
        body = body[size:]
    frames = []
    id_size, header_size = (3, 6) if version == 2 else (4, 10)
    position = 0
    while position + header_size <= len(body):
        frame_id = body[position:position + id_size]
        if not re.fullmatch(rb"[A-Z0-9]+", frame_id):
            break   # inizio del riempimento (byte nulli) o dati non validi
        if version == 2:
            size, frame_flags = int.from_bytes(body[position + 3:position + 6], "big"), b""
        else:
            raw = body[position + 4:position + 8]
            size = _synchsafe(raw) if version == 4 else int.from_bytes(raw, "big")
            frame_flags = body[position + 8:position + 10]
        data = body[position + header_size:position + header_size + size]
        position += header_size + size
        frames.append((frame_id.decode("ascii"), frame_flags, data))
    return version, frames


def frame_content(version, flags, data):
    """Contenuto leggibile del frame, oppure None se compresso o cifrato."""
    if version == 3 and flags and flags[1] & 0xC0:
        return None
    if version == 4 and flags:
        if flags[1] & 0x0C:
            return None
        if flags[1] & 0x01:
            data = data[4:]   # indicatore della lunghezza dei dati
        if flags[1] & 0x02:
            data = _unsync(data)
    return data


def read_picture(frame_id, data):
    """(immagine, tipo MIME, tipo di immagine) da un frame APIC o PIC."""
    if not data:
        return None
    encoding, rest = data[0], data[1:]
    if frame_id == "PIC":
        rest = rest[3:]
    else:
        _, rest = _split_terminated(rest, 0)
    if not rest:
        return None
    picture_type, rest = rest[0], rest[1:]
    _, image = _split_terminated(rest, encoding)
    mime = image_type(image)
    return (image, mime, picture_type) if mime else None


def read_tags(tag):
    """Metadati e copertina di un tag ID3v2: {"tags": {...}, "cover": (byte, MIME) o None, "version": n}."""
    version, frames = parse_frames(tag)
    tags, comments, pictures = {}, [], []
    for frame_id, flags, data in frames:
        data = frame_content(version, flags, data)
        if not data:
            continue
        if frame_id in ("APIC", "PIC"):
            picture = read_picture(frame_id, data)
            if picture:
                pictures.append(picture)
            continue
        key = READ_FRAMES.get(frame_id)
        if not key:
            continue
        if key == "comment":
            description, text = _split_terminated(data[4:], data[0])
            comments.append((_decode(description, data[0]), _decode(text, data[0])))
        elif key not in tags:
            value = _decode(data[1:], data[0])
            if value:
                tags[key] = value
    # Il commento scritto dal programma ha la descrizione vuota; altrimenti si usa il primo.
    comment = next((text for description, text in comments if not description and text), None)
    if comment or comments:
        tags["comment"] = comment or comments[0][1]
    tags = {key: value for key, value in tags.items() if value}
    # La copertina anteriore (tipo 3) ha la precedenza sulle altre immagini.
    pictures.sort(key=lambda picture: picture[2] != 3)
    cover = pictures[0][:2] if pictures else None
    return {"version": version, "tags": tags, "cover": cover}


def read_tag_bytes(path):
    """Il tag ID3v2 all'inizio del file (b"" se assente), senza leggere l'audio."""
    with open(path, "rb") as file:
        header = file.read(10)
        if len(header) < 10 or header[:3] != b"ID3" or any(byte >= 0x80 for byte in header[6:10]):
            return b""
        size = _synchsafe(header[6:10])
        if size > MAX_TAG_SIZE:
            raise ValueError("Tag ID3 troppo grande.")
        return header + file.read(size)


def library_path(directory, name):
    """Percorso di un brano della cartella: solo nomi semplici, niente sottocartelle o file nascosti."""
    if (not isinstance(name, str) or not name or len(name) > 255 or name != Path(name).name
            or name.startswith(".") or "/" in name or "\\" in name or "\x00" in name
            or Path(name).suffix.lower() not in LIBRARY_EXTENSIONS):
        raise ValueError("Nome del file non valido.")
    directory = Path(directory).resolve()
    path = (directory / name).resolve()
    if path.parent != directory or not path.is_file():
        raise ValueError("Il file non è più presente nella cartella.")
    return path


def library_entry(path):
    stat = path.stat()
    entry = {"file": path.name, "size": stat.st_size,
             "modified": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
             **{field: "" for field in TAG_FIELDS}, "cover": False, "error": ""}
    try:
        info = read_tags(read_tag_bytes(path))
    except (OSError, ValueError) as exc:
        entry["error"] = f"Metadati non leggibili: {exc}"
        return entry
    entry.update(info["tags"])
    entry["cover"] = info["cover"] is not None
    return entry


def list_library(directory):
    """Brani MP3/AAC nella cartella (non nelle sottocartelle), dal nome più basso al più alto."""
    directory = Path(directory)
    if not directory.is_dir():
        raise ValueError("La cartella dei download non esiste.")
    entries = []
    for path in sorted(directory.iterdir(), key=lambda item: item.name.lower()):
        if path.name.startswith(".") or path.suffix.lower() not in LIBRARY_EXTENSIONS or not path.is_file():
            continue
        try:
            entries.append(library_entry(path))
        except OSError:
            continue   # file rimosso o non accessibile durante la lettura
    return entries


def file_cover(directory, name):
    """Copertina del brano come (byte, tipo MIME), oppure None."""
    return read_tags(read_tag_bytes(library_path(directory, name)))["cover"]


# --- Riconoscimento della traccia -----------------------------------------------------------------

def search_terms(name, tags):
    """Titolo, artista, anime e tipo da cercare su AnisongDB, ricavati dai metadati o dal nome del file."""
    title, artist, anime = tags.get("title", ""), tags.get("artist", ""), tags.get("album", "")
    # Con l'opzione "Nome anime - Nome brano" il titolo comincia con l'anime.
    if anime and title.startswith(anime + " - "):
        title = title[len(anime) + 3:]
    first = (tags.get("comment") or "").split(" - ")[0].split(" ")[0].lower()
    song_type = first if first in SONG_TYPES else ""
    if not title:
        # Senza metadati si usa il nome del file, che con il modello predefinito è "Artista - Titolo".
        parts = Path(name).stem.rsplit(" - ", 1)
        title = parts[-1]
        artist = artist or (parts[0] if len(parts) > 1 else "")
    return title.strip(), artist.strip(), anime.strip(), song_type


def history_song(history, name, title):
    """Traccia registrata nella cronologia con lo stesso nome di file, se il titolo è compatibile."""
    if history is None:
        return None
    for entry in history.entries():
        song_id = entry.get("annSongId")
        if (entry.get("file") != name or entry.get("status") not in (STATUS_DOWNLOADED, STATUS_SKIPPED)
                or type(song_id) is not int or song_id <= 0):
            continue
        # Il file può essere stato sostituito da un altro brano con lo stesso nome.
        if title and entry.get("title") and similarity(title, entry["title"]) < 0.6:
            return None
        return get_song(song_id)
    return None


def identify_song(name, tags, history=None):
    """(traccia AnisongDB, "cronologia" o "metadati") oppure (None, None) se non riconosciuta."""
    title, artist, anime, song_type = search_terms(name, tags)
    try:
        song = history_song(history, name, title)
    except ValueError:
        song = None   # la traccia non esiste più su AnisongDB: si prova con i metadati
    if song is not None:
        return song, "cronologia"
    if not title:
        return None, None
    matches = match_song(title[:500], artist[:500], anime[:500], song_type)
    for score, song in matches:
        if score < MATCH_THRESHOLD:
            break
        # Serve una traccia con i collegamenti ai siti dell'anime, da cui arriva la copertina.
        if song.get("linked_ids"):
            return song, "metadati"
    return None, None


def _tag_from_frames(version, frames):
    """Tag ID3v2.3/2.4 con i frame dati come (id, flag, contenuto).

    Intestazione estesa, piè di pagina e "unsynchronisation" globale non vengono riscritti."""
    body = b"".join(frame_id.encode("ascii") + (_synchsafe_bytes(len(content)) if version == 4
                                                else len(content).to_bytes(4, "big")) + flags + content
                    for frame_id, flags, content in frames)
    return b"ID3" + bytes((version, 0, 0)) + _synchsafe_bytes(len(body)) + body


def _rewrite_tag(path, build):
    """Sostituisce il tag ID3 all'inizio del file con build(tag attuale), conservando l'audio; il file viene
    sostituito solo alla fine (file temporaneo + os.replace)."""
    data = Path(path).read_bytes()
    valid = len(data) >= 10 and data[:3] == b"ID3" and all(byte < 0x80 for byte in data[6:10])
    tag = data[:10 + _synchsafe(data[6:10])] if valid else b""
    audio = data[len(tag):]
    if len(tag) >= 10 and tag[5] & 0x10:
        audio = audio[10:]   # piè di pagina di ID3v2.4
    new_tag = build(tag)
    path = Path(path)
    handle, temp = tempfile.mkstemp(prefix=f".{path.stem[:50]}.", suffix=".part", dir=path.parent)
    try:
        with os.fdopen(handle, "wb") as output:
            output.write(new_tag + audio)
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def write_cover(path, cover):
    """Aggiunge la copertina al tag ID3 del file, conservando gli altri frame."""
    image, mime = cover

    def build(tag):
        version, frames = parse_frames(tag)
        if version not in (3, 4):
            # Nessun tag o un vecchio ID3v2.2: si scrive un tag ID3v2.3 con i metadati letti.
            return id3_tag(read_tags(tag)["tags"] if tag else {}, cover)
        picture = b"\x00" + mime.encode("ascii") + b"\x00\x03\x00" + image
        return _tag_from_frames(version, [frame for frame in frames if frame[0] != "APIC"]
                                + [("APIC", b"\x00\x00", picture)])
    _rewrite_tag(path, build)


def clean_tags(tags):
    """Metadati modificati a mano: {campo: testo} con i soli campi di TAG_FIELDS; testo vuoto = da togliere."""
    if not isinstance(tags, dict) or not tags or not set(tags) <= set(TAG_FIELDS):
        raise ValueError("Metadati non validi.")
    cleaned = {}
    for key, value in tags.items():
        if not isinstance(value, str) or len(value) > MAX_TAG_TEXT:
            raise ValueError(f"Testo non valido per il campo {TAG_LABELS[key]} (al massimo {MAX_TAG_TEXT} caratteri).")
        # Niente a capo né caratteri di controllo: in ID3v2.4 il carattere nullo separa più valori.
        cleaned[key] = " ".join(re.sub(r"[\x00-\x1f\x7f]", " ", value).split())
    return cleaned


def _comment_description(version, flags, data):
    data = frame_content(version, flags, data)
    if not data:
        return None
    return _decode(_split_terminated(data[4:], data[0])[0], data[0])


def write_tags(directory, name, tags):
    """Modifica a mano i metadati di testo del brano, conservando copertina, altri frame e audio.

    tags contiene solo i campi da cambiare (testo vuoto = campo tolto). Restituisce la voce aggiornata
    della Libreria; ValueError se il file o i metadati non sono validi."""
    path = library_path(directory, name)
    tags = clean_tags(tags)

    def build(tag):
        version, frames = parse_frames(tag)
        if version not in (3, 4):
            # Nessun tag o un vecchio ID3v2.2: si scrive un tag ID3v2.3 con tutti i metadati.
            info = read_tags(tag) if tag else {"tags": {}, "cover": None}
            merged = {**info["tags"], **tags}
            return id3_tag({key: value for key, value in merged.items() if value}, info["cover"])
        drop = {frame_id for frame_id, key in READ_FRAMES.items() if key in tags and key != "comment"}
        removed = set()
        if "comment" in tags:
            # Come read_tags: il commento mostrato è quello senza descrizione, altrimenti il primo.
            comments = [index for index, frame in enumerate(frames) if frame[0] == "COMM"]
            unnamed = {index for index in comments if _comment_description(version, *frames[index][1:]) == ""}
            removed = unnamed or set(comments[:1])
        kept = [frame for index, frame in enumerate(frames) if frame[0] not in drop and index not in removed]
        encoding, encode = (b"\x03", lambda text: text.encode("utf-8")) if version == 4 else \
            (b"\x01", lambda text: text.encode("utf-16"))
        for key in TAG_FIELDS:
            value = tags.get(key)
            if not value:
                continue
            if key == "comment":
                # Lingua, descrizione vuota (con il suo terminatore) e testo.
                empty = b"\x00" if version == 4 else "".encode("utf-16") + b"\x00\x00"
                kept.append(("COMM", b"\x00\x00", encoding + b"eng" + empty + encode(value)))
            else:
                frame_id = "TDRC" if key == "date" and version == 4 else ID3_FRAMES[key]
                kept.append((frame_id, b"\x00\x00", encoding + encode(value)))
        return _tag_from_frames(version, kept)
    _rewrite_tag(path, build)
    return library_entry(path)


def song_label(song):
    return {"annSongId": song.get("annSongId"), "title": song.get("songName") or "",
            "artist": song.get("songArtist") or "",
            "anime": song.get("animeENName") or song.get("animeJPName") or ""}


def add_cover(directory, name, history=None):
    """Riconosce il brano su AnisongDB e gli aggiunge la copertina dell'anime.

    Restituisce {"status", "message", "match"}; ValueError se il file non è valido, RuntimeError se
    AnisongDB non risponde.
    """
    path = library_path(directory, name)
    try:
        info = read_tags(read_tag_bytes(path))
    except ValueError as exc:
        raise ValueError(f"Metadati non leggibili: {exc}") from exc
    if info["cover"] is not None:
        return {"status": COVER_PRESENT, "message": "Il brano ha già una copertina.", "match": None}
    song, via = identify_song(path.name, info["tags"], history)
    if song is None:
        return {"status": SONG_NOT_FOUND, "match": None,
                "message": "Traccia non riconosciuta su AnisongDB: controlla titolo, artista e anime nei metadati."}
    match = {**song_label(song), "via": via}
    cover = fetch_cover(song)
    if cover is None:
        return {"status": COVER_NOT_FOUND, "match": match,
                "message": "Nessuna copertina trovata su AniList o Kitsu per questo anime (riprova più tardi)."}
    write_cover(path, cover)
    return {"status": COVER_ADDED, "match": match, "message": "Copertina aggiunta."}


def set_cover(directory, name, song_id):
    """Scrive nel file la copertina dell'anime della traccia AnisongDB scelta a mano, sostituendo quella
    presente (per esempio presa da una traccia riconosciuta male).

    Restituisce {"status", "message", "match"} come add_cover; ValueError se il file o la traccia non sono
    validi, RuntimeError se AnisongDB non risponde.
    """
    path = library_path(directory, name)
    if type(song_id) is not int or song_id <= 0:
        raise ValueError("Traccia AnisongDB non valida.")
    try:
        replaced = read_tags(read_tag_bytes(path))["cover"] is not None
    except ValueError as exc:
        raise ValueError(f"Metadati non leggibili: {exc}") from exc
    song = get_song(song_id)
    match = {**song_label(song), "via": "manuale"}
    if not song.get("linked_ids"):
        return {"status": COVER_NOT_FOUND, "match": match,
                "message": "La traccia scelta non ha collegamenti ai siti dell'anime: scegline un'altra."}
    cover = fetch_cover(song)
    if cover is None:
        return {"status": COVER_NOT_FOUND, "match": match,
                "message": "Nessuna copertina trovata su AniList o Kitsu per questo anime (riprova più tardi)."}
    write_cover(path, cover)
    return {"status": COVER_ADDED, "match": match,
            "message": "Copertina sostituita." if replaced else "Copertina aggiunta."}
