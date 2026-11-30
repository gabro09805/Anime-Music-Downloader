import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import anime_music_downloader as gui
import library_service as library
import song_service

JPEG = b"\xff\xd8\xff\xe0" + b"jpeg" * 10
PNG = b"\x89PNG\r\n\x1a\n" + b"png" * 10
AUDIO = b"\xff\xfb\x90\x00" + b"\x01" * 200
TAGS = {"title": "Guren no Yumiya", "artist": "Linked Horizon", "album": "Shingeki no Kyojin",
        "composer": "Revo", "date": "2013", "genre": "Anime", "comment": "Opening 1 - Spring 2013"}
SONG = {"annSongId": 7, "songName": "Guren no Yumiya", "songArtist": "Linked Horizon",
        "animeENName": "Attack on Titan", "linked_ids": {"anilist": 16498}}


def frame24(frame_id, data, flags=b"\x00\x00"):
    return frame_id.encode() + library._synchsafe_bytes(len(data)) + flags + data


def tag24(*frames):
    body = b"".join(frames)
    return b"ID3\x04\x00\x00" + library._synchsafe_bytes(len(body)) + body


class TagTests(unittest.TestCase):
    def test_reads_tag_written_by_download(self):
        info = library.read_tags(song_service.id3_tag(TAGS, (JPEG, "image/jpeg")))
        self.assertEqual(info["tags"], TAGS)
        self.assertEqual(info["cover"], (JPEG, "image/jpeg"))
        self.assertIsNone(library.read_tags(song_service.id3_tag(TAGS))["cover"])
        self.assertEqual(library.read_tags(b"")["tags"], {})

    def test_reads_id3v24_and_id3v22(self):
        tag = tag24(frame24("TIT2", "\x03Tîtolo\x00".encode()), frame24("TDRC", b"\x032020"),
                    frame24("TPE1", b"\x03A\x00B"),
                    frame24("COMM", b"\x03engnote\x00altro"), frame24("COMM", b"\x03eng\x00Ending 2"),
                    frame24("APIC", b"\x00image/png\x00\x04\x00" + PNG),
                    frame24("APIC", b"\x00image/jpeg\x00\x03desc\x00" + JPEG)) + b"\x00" * 20
        info = library.read_tags(tag)
        self.assertEqual(info["tags"], {"title": "Tîtolo", "date": "2020", "artist": "A / B", "comment": "Ending 2"})
        self.assertEqual(info["cover"], (JPEG, "image/jpeg"))   # la copertina anteriore ha la precedenza
        body = b"TT2" + (6).to_bytes(3, "big") + b"\x00Title" + b"PIC" + (len(PNG) + 6).to_bytes(3, "big") \
            + b"\x00PNG\x03\x00" + PNG
        info = library.read_tags(b"ID3\x02\x00\x00" + library._synchsafe_bytes(len(body)) + body)
        self.assertEqual((info["tags"], info["cover"]), ({"title": "Title"}, (PNG, "image/png")))

    def test_write_cover_keeps_frames_and_audio(self):
        cover = (JPEG, "image/jpeg")
        cases = {
            "v23": song_service.id3_tag(TAGS),
            "v24": tag24(frame24("TIT2", b"\x03Song"), frame24("TXXX", b"\x03key\x00value")),
            "none": b"",
        }
        with tempfile.TemporaryDirectory() as tmp:
            for name, tag in cases.items():
                with self.subTest(tag=name):
                    path = Path(tmp) / f"{name}.mp3"
                    path.write_bytes(tag + AUDIO)
                    library.write_cover(path, cover)
                    data = path.read_bytes()
                    self.assertTrue(data.endswith(AUDIO))
                    new_tag = library.read_tag_bytes(path)
                    self.assertEqual(len(new_tag) + len(AUDIO), len(data))
                    info = library.read_tags(new_tag)
                    self.assertEqual(info["cover"], cover)
                    self.assertEqual(info["tags"], library.read_tags(tag)["tags"])
                    if name == "v24":
                        self.assertIn(b"TXXX", new_tag)
            self.assertEqual(sorted(item.name for item in Path(tmp).iterdir()), ["none.mp3", "v23.mp3", "v24.mp3"])


class LibraryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.history = song_service.DownloadHistory(self.dir / ".cronologia.json")
        song_service._cover_cache.clear()

    def write(self, name, tags=TAGS, cover=None):
        path = self.dir / name
        path.write_bytes(song_service.id3_tag(tags, cover) + AUDIO)
        return path

    def test_list_library_and_cover(self):
        self.write("b.mp3", cover=(PNG, "image/png"))
        self.write("A.aac")
        self.write(".a.mp3.part")
        self.write("video.mp4")
        (self.dir / "sub.mp3").mkdir()
        (self.dir / "plain.mp3").write_bytes(AUDIO)
        entries = library.list_library(self.dir)
        self.assertEqual([entry["file"] for entry in entries], ["A.aac", "b.mp3", "plain.mp3"])
        self.assertEqual([entry["cover"] for entry in entries], [False, True, False])
        self.assertEqual(entries[0]["title"], "Guren no Yumiya")
        self.assertEqual(entries[2]["title"], "")
        self.assertEqual(library.file_cover(self.dir, "b.mp3"), (PNG, "image/png"))
        self.assertIsNone(library.file_cover(self.dir, "A.aac"))
        with self.assertRaises(ValueError):
            library.list_library(self.dir / "missing")

    def test_library_path_rejects_other_files(self):
        self.write("ok.mp3")
        (self.dir / "sub").mkdir()
        self.write("sub/inner.mp3")
        for name in ("../ok.mp3", "sub/inner.mp3", "sub\\inner.mp3", ".a.mp3.part", "video.mp4", "", None, 3,
                     "missing.mp3", "x" * 300 + ".mp3"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                library.library_path(self.dir, name)
        self.assertEqual(library.library_path(self.dir, "ok.mp3"), (self.dir / "ok.mp3").resolve())

    def test_search_terms(self):
        tags = {**TAGS, "title": "Shingeki no Kyojin - Guren no Yumiya"}
        self.assertEqual(library.search_terms("x.mp3", tags),
                         ("Guren no Yumiya", "Linked Horizon", "Shingeki no Kyojin", "opening"))
        self.assertEqual(library.search_terms("Artist - Song - Part 2.mp3", {}), ("Part 2", "Artist - Song", "", ""))
        self.assertEqual(library.search_terms("Song.mp3", {"comment": "Insert Song"}), ("Song", "", "", "insert"))

    def test_add_cover_from_history(self):
        path = self.write("Linked Horizon - Guren no Yumiya.mp3")
        self.history.add(SONG, song_service.STATUS_DOWNLOADED, path)
        with patch.object(library, "get_song", return_value=SONG) as get_song, \
             patch.object(library, "match_song") as match, \
             patch.object(library, "fetch_cover", return_value=(JPEG, "image/jpeg")) as fetch:
            result = library.add_cover(self.dir, path.name, self.history)
        self.assertEqual(result["status"], library.COVER_ADDED)
        self.assertEqual(result["match"]["via"], "cronologia")
        get_song.assert_called_once_with(7)
        match.assert_not_called()
        fetch.assert_called_once_with(SONG)
        self.assertEqual(library.file_cover(self.dir, path.name), (JPEG, "image/jpeg"))
        self.assertEqual(library.read_tags(library.read_tag_bytes(path))["tags"], TAGS)
        # Con la copertina già presente non si cerca più nulla.
        with patch.object(library, "get_song") as get_song:
            self.assertEqual(library.add_cover(self.dir, path.name, self.history)["status"], library.COVER_PRESENT)
        get_song.assert_not_called()

    def test_add_cover_from_metadata(self):
        path = self.write("song.mp3")
        # Nella cronologia lo stesso nome appartiene a un altro brano: si usano i metadati.
        self.history.add({**SONG, "songName": "Completely different"}, song_service.STATUS_DOWNLOADED, path)
        other = {**SONG, "annSongId": 8, "linked_ids": {}}
        with patch.object(library, "get_song") as get_song, \
             patch.object(library, "match_song", return_value=[(0.95, other), (0.9, SONG), (0.2, SONG)]) as match, \
             patch.object(library, "fetch_cover", return_value=(PNG, "image/png")):
            result = library.add_cover(self.dir, "song.mp3", self.history)
        get_song.assert_not_called()
        match.assert_called_once_with("Guren no Yumiya", "Linked Horizon", "Shingeki no Kyojin", "opening")
        self.assertEqual((result["status"], result["match"]["annSongId"], result["match"]["via"]),
                         (library.COVER_ADDED, 7, "metadati"))

    def test_add_cover_not_found(self):
        self.write("song.mp3")
        with patch.object(library, "match_song", return_value=[(0.5, SONG)]), \
             patch.object(library, "fetch_cover") as fetch:
            self.assertEqual(library.add_cover(self.dir, "song.mp3")["status"], library.SONG_NOT_FOUND)
        fetch.assert_not_called()
        before = (self.dir / "song.mp3").read_bytes()
        with patch.object(library, "match_song", return_value=[(0.9, SONG)]), \
             patch.object(library, "fetch_cover", return_value=None):
            result = library.add_cover(self.dir, "song.mp3")
        self.assertEqual(result["status"], library.COVER_NOT_FOUND)
        self.assertEqual((self.dir / "song.mp3").read_bytes(), before)
        with self.assertRaises(ValueError):
            library.add_cover(self.dir, "../song.mp3")

    def test_write_tags_keeps_cover_and_audio(self):
        path = self.write("song.mp3", cover=(JPEG, "image/jpeg"))
        entry = library.write_tags(self.dir, "song.mp3", {"title": "Nuovo  titolo\n", "comment": "", "date": "2014"})
        self.assertEqual((entry["file"], entry["title"], entry["date"], entry["comment"], entry["cover"]),
                         ("song.mp3", "Nuovo titolo", "2014", "", True))
        info = library.read_tags(library.read_tag_bytes(path))
        self.assertEqual(info["tags"], {**{key: value for key, value in TAGS.items() if key != "comment"},
                                        "title": "Nuovo titolo", "date": "2014"})
        self.assertEqual(info["cover"], (JPEG, "image/jpeg"))
        self.assertTrue(path.read_bytes().endswith(AUDIO))

    def test_write_tags_id3v24_and_without_tag(self):
        other = frame24("COMM", b"\x03eng" + b"iTunNORM\x00" + b"x")
        old = frame24("COMM", b"\x03eng\x00" + "Vecchio".encode())
        priv = frame24("PRIV", b"owner\x00data")
        path = self.dir / "v4.mp3"
        path.write_bytes(tag24(frame24("TIT2", b"\x03Old"), frame24("TDRC", b"\x032013"), other, old, priv) + AUDIO)
        library.write_tags(self.dir, "v4.mp3", {"title": "Ünïcode", "date": "2020", "comment": "Nuovo"})
        tag = library.read_tag_bytes(path)
        version, frames = library.parse_frames(tag)
        self.assertEqual(version, 4)
        self.assertEqual([frame[0] for frame in frames], ["COMM", "PRIV", "TIT2", "TDRC", "COMM"])
        self.assertEqual(library.read_tags(tag)["tags"], {"title": "Ünïcode", "date": "2020", "comment": "Nuovo"})
        self.assertTrue(path.read_bytes().endswith(AUDIO))
        # Un file senza tag riceve un tag ID3v2.3.
        bare = self.dir / "bare.mp3"
        bare.write_bytes(AUDIO)
        self.assertEqual(library.write_tags(self.dir, "bare.mp3", {"artist": "Artista"})["artist"], "Artista")
        self.assertEqual(bare.read_bytes()[:4], b"ID3\x03")
        self.assertTrue(bare.read_bytes().endswith(AUDIO))

    def test_write_tags_rejects_invalid_input(self):
        self.write("song.mp3")
        for tags in ({}, [], {"lyrics": "x"}, {"title": 5}, {"title": "x" * (library.MAX_TAG_TEXT + 1)}):
            with self.subTest(tags=tags), self.assertRaises(ValueError):
                library.write_tags(self.dir, "song.mp3", tags)
        with self.assertRaises(ValueError):
            library.write_tags(self.dir, "../song.mp3", {"title": "x"})

    def test_set_cover_replaces_wrong_cover(self):
        path = self.write("song.mp3")
        library.write_cover(path, (PNG, "image/png"))
        with patch.object(library, "get_song", return_value=SONG) as get_song, \
             patch.object(library, "fetch_cover", return_value=(JPEG, "image/jpeg")):
            result = library.set_cover(self.dir, "song.mp3", 7)
        get_song.assert_called_once_with(7)
        self.assertEqual((result["status"], result["message"], result["match"]["via"]),
                         (library.COVER_ADDED, "Copertina sostituita.", "manuale"))
        self.assertEqual(library.file_cover(self.dir, "song.mp3"), (JPEG, "image/jpeg"))
        self.assertEqual(library.read_tags(library.read_tag_bytes(path))["tags"], TAGS)
        # Una traccia senza collegamenti ai siti dell'anime non ha copertina: il file resta com'è.
        before = path.read_bytes()
        with patch.object(library, "get_song", return_value={**SONG, "linked_ids": {}}), \
             patch.object(library, "fetch_cover") as fetch:
            self.assertEqual(library.set_cover(self.dir, "song.mp3", 7)["status"], library.COVER_NOT_FOUND)
        fetch.assert_not_called()
        self.assertEqual(path.read_bytes(), before)
        for song_id in ("7", 0, True, None):
            with self.subTest(song_id=song_id), self.assertRaises(ValueError):
                library.set_cover(self.dir, "song.mp3", song_id)
        with self.assertRaises(ValueError):
            library.set_cover(self.dir, "../song.mp3", 7)


class GuiHelperTests(unittest.TestCase):
    def test_library_visible_and_values(self):
        entry = {"file": "a.mp3", "title": "Song", "artist": "Artist", "album": "Anime", "cover": False}
        self.assertTrue(gui.library_visible(entry, "", ""))
        self.assertTrue(gui.library_visible(entry, "missing", " anim "))
        self.assertFalse(gui.library_visible(entry, "present", ""))
        self.assertFalse(gui.library_visible(entry, "", "other"))
        values = gui.library_values(entry, {"status": "aggiunta"})
        self.assertEqual(len(values), len(gui.LIBRARY_COLUMNS))
        self.assertEqual((values[0], values[1], values[-1]), ("Nessuna", "Song", "Copertina aggiunta"))

    def test_tag_editing_helpers(self):
        self.assertEqual([key for key, _ in gui.library_tag_fields()],
                         ["title", "artist", "album", "date", "comment", "composer", "genre"])
        self.assertEqual(gui.changed_tags({"title": "A", "artist": "B"}, {"title": " A ", "artist": "", "genre": "x "}),
                         {"artist": "", "genre": "x"})

    def test_library_search_terms_and_detail(self):
        self.assertEqual(gui.library_search_terms({"file": "x.mp3", "title": "Anime - Song", "artist": "Artist",
                                                   "album": "Anime"}), ("Song", "Artist", "Anime"))
        self.assertEqual(gui.library_search_terms({"file": "Artist - Song.mp3"}), ("Song", "", ""))
        detail = gui.outcome_detail({"message": "Copertina sostituita.",
                                     "match": {"title": "A", "artist": "B", "anime": "C", "via": "manuale"}})
        self.assertTrue(detail.endswith("(C), scelta a mano."))


if __name__ == "__main__":
    unittest.main()
