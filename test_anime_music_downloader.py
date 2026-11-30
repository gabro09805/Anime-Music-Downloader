import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import song_service as app


class DownloadTests(unittest.TestCase):
    def test_advanced_search_builds_expected_api_filters(self):
        settings = {
            "fields": {"Anime": {"text": "Naruto", "mode": "exact_case"},
                       "Compositore": {"text": "Test", "mode": "partial"}},
            "filters": {name: list(values) for name, values in app.FILTER_VALUES.items()},
            "and_logic": True, "ignore_duplicate": True, "max_other_artist": 2,
            "group_granularity": 1, "arrangement": False, "include_no_links": False,
        }
        settings["filters"]["season"] = "Fall 1999 - Spring 2011"
        settings["filters"]["difficulty"] = "10 - 90"
        rows = [{"songName": "linked", "audio": "a.mp3"}, {"songName": "missing"}]
        with patch.object(app, "post_api", return_value=rows) as post:
            self.assertEqual(app.advanced_search(settings), rows[:1])
        body = post.call_args.args[1]
        self.assertEqual(body["anime_search_filter"], {"search": "Naruto", "partial_match": False, "match_case": True})
        self.assertEqual(body["composer_search_filter"]["max_other_artist"], 2)
        self.assertFalse(body["composer_search_filter"]["arrangement"])
        self.assertTrue(body["and_logic"])
        self.assertEqual(body["filters"]["season"], {"start": "Fall 1999", "end": "Spring 2011"})
        self.assertEqual(body["filters"]["difficulty"], {"start": 10.0, "end": 90.0})

    def test_advanced_search_rejects_bad_filters(self):
        settings = {"fields": {"Anime": {"text": "Naruto", "mode": "partial"}},
                    "filters": {name: list(values) for name, values in app.FILTER_VALUES.items()}}
        for change in ({"song_types": []}, {"season": "Fall 2020 - Winter 2019"},
                       {"difficulty": "101"}, {"anime_types": ["invalid"]}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                app.advanced_search({**settings, "filters": {**settings["filters"], **change}})
        for mode in ("unknown", [], None):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                app.advanced_search({**settings, "fields": {"Anime": {"text": "Naruto", "mode": mode}}})

    def test_advanced_search_modes(self):
        filters = {name: list(values) for name, values in app.FILTER_VALUES.items()}
        for mode, flags in app.MATCH_MODES.items():
            with self.subTest(mode=mode), patch.object(app, "post_api", return_value=[]) as post:
                app.advanced_search({"fields": {"Titolo": {"text": "Test", "mode": mode}}, "filters": filters})
                actual = post.call_args.args[1]["song_name_search_filter"]
                self.assertEqual((actual["partial_match"], actual["match_case"]), flags)

    def test_filename_template(self):
        song = {"animeENName": "Hunter/Name", "songName": "A:B", "songArtist": "Artist",
                "animeVintage": "Fall 1999", "songType": "Opening 1"}
        template = "{anime} - {titolo} - {artista} - {anno} - {season} - {tipo}"
        app.validate_options("aac", template)
        self.assertEqual(app.filename_for_song(song, template),
                         "HunterName - AB - Artist - 1999 - Fall 1999 - Opening 1")
        self.assertEqual(app.filename_for_song({}, app.DEFAULT_TEMPLATE), "Artista sconosciuto - Senza titolo")
        self.assertLessEqual(len(app.safe_filename("音" * 180).encode("utf-8")), 200)

    def test_column_names_and_language(self):
        song = {"animeENName": "Attack on Titan", "animeJPName": "Shingeki no Kyojin",
                "songName": "Song", "songArtist": "Artist", "songType": "Opening 1",
                "songComposer": "Composer", "songArranger": "Arranger", "animeVintage": "Fall 2013",
                "animeType": "TV", "songCategory": "Standard", "isDub": True,
                "isRebroadcast": True, "annId": 42, "annSongId": 43, "amqSongId": 44,
                "songDifficulty": 0, "songLength": 90, "audio": "file.mp3"}
        values = ["7", "42", "43", "44", "Fall 2013", "2013", "TV", "Shingeki no Kyojin",
                  "Dub Rebroadcast", "Opening 1", "Standard", "Song", "Artist", "Composer",
                  "Arranger", "0", "90", "Audio"]
        for field, expected in zip(app.TEMPLATE_COLUMNS, values):
            with self.subTest(field=field):
                app.validate_options("mp3", "{" + field + "}")
                self.assertEqual(app.filename_for_song(song, "{" + field + "}", "JP", 7), expected)
        self.assertEqual(app.filename_for_song(song, "{anime} - {titolo} - {artista}", "JP"),
                         "Shingeki no Kyojin - Song - Artist")
        self.assertEqual(app.filename_for_song({"animeENName": "English"}, "{Anime}", "JP"), "English")
        self.assertEqual(app.filename_for_song({}, "{Row Number}"), "Non disponibile")
        with self.assertRaises(ValueError):
            app.filename_for_song(song, "{Anime}", "IT")
        with self.assertRaises(ValueError):
            app.filename_for_song(song, "{Anime}", "JP", True)

    def test_invalid_options(self):
        for output_format, template in [
            ("wav", "{titolo}"), (None, "{titolo}"), ("mp3", ""), ("mp3", "{invalid}"),
            ("mp3", "{titolo.__class__}"), ("mp3", "{titolo!r}"), ("mp3", "{titolo:10}"),
            ("mp3", "{titolo"), ("mp3", "{titolo}.mp3"), ("mp3", "x" * 201),
        ]:
            with self.subTest(output_format=output_format, template=template), self.assertRaises(ValueError):
                app.validate_options(output_format, template)

    def test_conversion_options_and_copy_same_format(self):
        song = {"audio": "file.mp3", "songArtist": "Artist", "songName": "Song", "animeENName": "Anime"}
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(app, "copy_media", side_effect=lambda url, out: out.write(b"audio")), \
             patch.object(app.shutil, "which", return_value="ffmpeg") as which, \
             patch.object(app.subprocess, "run") as run:
            direct = app.download_song(song, tmp, "mp3", "{anime} - {titolo}")
            self.assertEqual(direct.name, "Anime - Song.mp3")
            run.assert_not_called()
            which.assert_not_called()
            run.return_value.returncode = 0
            result = app.download_song(song, tmp, "aac", "{anime} - {titolo}")
            self.assertEqual(result.name, "Anime - Song.aac")
            args = run.call_args.args[0]
            self.assertIn("aac", args)
            self.assertNotIn("libmp3lame", args)
            app.download_song({"HQ": "video.webm"}, tmp, "aac")
            self.assertIn("aac", run.call_args.args[0])

    def test_anime_year(self):
        for vintage, expected in [
            ("Fall 1999", "1999"), ("Fall 2011", "2011"), ("2004", "2004"),
            ("", ""), (None, ""), ("Unknown", ""), ("Season 12345", ""),
        ]:
            with self.subTest(vintage=vintage):
                self.assertEqual(app.anime_year({"animeVintage": vintage}), expected)
        self.assertEqual(app.anime_year({}), "")

    def test_media_url_and_filename_validation(self):
        self.assertEqual(app.media_url("file name.mp3"), app.MEDIA_BASE + "file%20name.mp3")
        for value in ("../file.mp3", "folder/file.mp3", "http://example.com/a.mp3"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                app.media_url(value)
        self.assertEqual(app.safe_filename("CON"), "_CON")
        self.assertEqual(app.safe_filename('a/b: c'), "ab c")
        self.assertEqual(app.safe_filename("Agents of the Four Seasons: Dance of Spring"),
                         "Agents of the Four Seasons Dance of Spring")
        self.assertEqual(app.safe_filename("A | B?"), "A B")
        self.assertEqual(app.safe_filename(':?'), "traccia")

    def test_download_skips_existing_file(self):
        song = {"audio": "file.mp3", "songArtist": "Artist", "songName": "Song"}
        with tempfile.TemporaryDirectory() as tmp:
            existing = Path(tmp) / "Artist - Song.mp3"
            existing.write_bytes(b"existing")
            with patch.object(app, "copy_media") as copy:
                with self.assertRaises(app.AlreadyDownloaded) as raised:
                    app.download_song(song, tmp)
            copy.assert_not_called()
            self.assertEqual(raised.exception.path, existing)
            self.assertEqual(existing.read_bytes(), b"existing")
            self.assertEqual(list(Path(tmp).iterdir()), [existing])

    def test_final_file_appears_only_when_complete(self):
        song = {"audio": "file.mp3", "songArtist": "Artist", "songName": "Song"}
        with tempfile.TemporaryDirectory() as tmp:
            def copy(url, output):
                # Durante il download esiste solo il file parziale nascosto.
                self.assertEqual([p.name for p in Path(tmp).iterdir()], [".Artist - Song.mp3.part"])
                output.write(b"audio")

            with patch.object(app, "copy_media", side_effect=copy):
                result = app.download_song(song, tmp)
            self.assertEqual([p.name for p in Path(tmp).iterdir()], ["Artist - Song.mp3"])
            self.assertEqual(app.strip_id3(result.read_bytes()), b"audio")

    def test_mp3_gets_id3_tags_replacing_existing_ones(self):
        song = {"audio": "file.mp3", "songArtist": "Artistà", "songName": "Canzone", "animeENName": "Show",
                "animeJPName": "Shō", "songComposer": "Comp", "songArranger": "Arr",
                "songType": "Opening 1", "animeVintage": "Spring 2020"}
        old_tag = app.id3_tag({"title": "Vecchio titolo"})
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(app, "copy_media", side_effect=lambda url, out: out.write(old_tag + b"audio")):
            data = app.download_song(song, tmp, language="JP").read_bytes()
        self.assertTrue(data.startswith(b"ID3\x03"))
        self.assertTrue(data.endswith(b"audio"))
        self.assertEqual(data.count(b"ID3"), 1)
        for frame, text in (("TIT2", "Canzone"), ("TPE1", "Artistà"), ("TALB", "Shō"), ("TCOM", "Comp"),
                            ("TYER", "2020"), ("TCON", "Anime"),
                            ("COMM", "Opening 1 - Spring 2020 - Arrangiamento: Arr")):
            self.assertIn(frame.encode(), data)
            self.assertIn(text.encode("utf-16-le"), data)
        self.assertNotIn("Vecchio".encode("utf-16-le"), data)

    def test_conversion_passes_metadata_to_ffmpeg(self):
        song = {"HQ": "video.webm", "songArtist": "Artist", "songName": "Song\nName"}
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(app.shutil, "which", return_value="ffmpeg"), \
             patch.object(app, "copy_media", side_effect=lambda url, out: out.write(b"video")), \
             patch.object(app.subprocess, "run") as run:
            run.return_value.returncode = 0
            app.download_song(song, tmp)
            args = run.call_args.args[0]
            self.assertIn("title=Song Name", args)
            self.assertIn("artist=Artist", args)
            self.assertIn("-id3v2_version", args)
            app.download_song(song, tmp, "aac")
            self.assertIn("-write_id3v2", run.call_args.args[0])

    def test_fetch_cover_tries_linked_sites_in_order_and_caches(self):
        app._cover_cache.clear()
        song = {"linked_ids": {"anilist": 1, "myanimelist": 2, "kitsu": 3, "anidb": None}}
        self.assertEqual(app.cover_sources(song), [("anilist", 1), ("myanimelist", 2), ("kitsu", 3)])
        calls = []

        def get_json(url, body=None):
            calls.append((url, body and body["variables"]))
            if url == app.ANILIST_API:
                raise app.URLError("rate limit")
            return {"data": {"attributes": {"posterImage": {"large": "https://media.kitsu.app/p/large.jpg"}}}}

        cover = (b"\xff\xd8\xffimg", "image/jpeg")
        with patch.object(app, "_get_json", side_effect=get_json), \
             patch.object(app, "download_image", return_value=cover) as image:
            self.assertEqual(app.fetch_cover(song), cover)
            self.assertEqual(app.fetch_cover(song), cover)
        image.assert_called_once_with("https://media.kitsu.app/p/large.jpg")
        self.assertEqual(calls, [(app.ANILIST_API, {"id": 1}), (app.ANILIST_API, {"mal": 2}),
                                 (app.KITSU_API + "3", None)])
        # Senza collegamenti o con errori su tutti i siti la copertina manca, ma non è un errore.
        self.assertIsNone(app.fetch_cover({"linked_ids": {"anidb": 5}}))
        with patch.object(app, "_get_json", side_effect=OSError("offline")):
            self.assertIsNone(app.fetch_cover({"linked_ids": {"anilist": 9}}))
        self.assertNotIn(("anilist", 9), app._cover_cache)

    def test_get_json_waits_and_retries_on_rate_limit(self):
        app._rate_next.clear()

        def limited(code, retry_after):
            return app.HTTPError(app.ANILIST_API, code, "err", {"Retry-After": retry_after}, None)

        with patch.object(app, "urlopen", side_effect=[limited(429, "7"), io.BytesIO(b'{"ok": 1}')]), \
             patch.object(app.time, "sleep") as sleep:
            self.assertEqual(app._get_json(app.ANILIST_API, {"query": "q"}), {"ok": 1})
        self.assertGreaterEqual(sleep.call_args.args[0], 7)
        # Altri errori, o un'attesa troppo lunga, non vengono ritentati.
        for error in (limited(404, "1"), limited(429, "3600")):
            app._rate_next.clear()
            with patch.object(app, "urlopen", side_effect=[error]) as opened, \
                 patch.object(app.time, "sleep"), self.assertRaises(app.HTTPError):
                app._get_json(app.KITSU_API + "1")
            self.assertEqual(opened.call_count, 1)
        app._rate_next.clear()

    def test_download_image_checks_host_and_format(self):
        for url in ("http://s4.anilist.co/a.jpg", "https://evil.example/a.jpg", "https://anilist.co.evil.com/a.jpg",
                    "https://user:pw@s4.anilist.co/a.jpg", None):
            with self.subTest(url=url), self.assertRaises(ValueError):
                app.download_image(url)
        for data, mime in ((b"\x89PNG\r\n\x1a\nxx", "image/png"), (b"\xff\xd8\xffxx", "image/jpeg"), (b"<html>", None)):
            with self.subTest(mime=mime), patch.object(app, "urlopen", return_value=io.BytesIO(data)):
                if mime:
                    self.assertEqual(app.download_image("https://s4.anilist.co/a"), (data, mime))
                else:
                    with self.assertRaises(ValueError):
                        app.download_image("https://s4.anilist.co/a")

    def test_cover_is_embedded_in_mp3_and_converted_aac(self):
        song = {"audio": "file.mp3", "songArtist": "Artist", "songName": "Song"}
        cover = (b"\xff\xd8\xffimage", "image/jpeg")
        apic = b"\x00image/jpeg\x00\x03\x00" + cover[0]
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(app, "fetch_cover", return_value=cover) as fetch, \
             patch.object(app, "copy_media", side_effect=lambda url, out: out.write(b"audio")), \
             patch.object(app.shutil, "which", return_value="ffmpeg"), \
             patch.object(app.subprocess, "run") as run:
            data = app.download_song(song, tmp).read_bytes()
            self.assertIn(b"APIC" + len(apic).to_bytes(4, "big") + b"\x00\x00" + apic, data)
            self.assertTrue(data.endswith(b"audio"))

            def ffmpeg(args, **_):
                Path(args[-1]).write_bytes(b"adts")  # L'ultimo argomento è il file di uscita.
                return run.return_value
            run.side_effect = ffmpeg
            run.return_value.returncode = 0
            data = app.download_song(song, tmp, "aac").read_bytes()
            self.assertTrue(data.startswith(b"ID3") and data.endswith(b"adts"))
            self.assertIn(apic, data)
            fetch.reset_mock()
            data = app.download_song(song, tmp, "mp3", "{Song Name}", cover=False).read_bytes()
            fetch.assert_not_called()
            self.assertNotIn(b"APIC", data)
            with self.assertRaises(ValueError):
                app.download_song(song, tmp, "mp3", "{Artist}", cover="si")

    def test_title_tag_can_include_anime_name(self):
        song = {"songName": "Song", "animeENName": "Show", "animeJPName": "Shō"}
        self.assertEqual(app.song_metadata(song)["title"], "Song")
        self.assertEqual(app.song_metadata(song, "JP", "anime-song")["title"], "Shō - Song")
        self.assertEqual(app.song_metadata({"songName": "Song"}, "EN", "anime-song")["title"], "Song")
        with self.assertRaises(ValueError):
            app.song_metadata(song, "EN", "altro")

    def test_european_server_first_and_fallback(self):
        self.assertEqual(app.media_url("a.mp3"), "https://eudist.animemusicquiz.com/a.mp3")
        song = {"audio": "a.mp3", "songArtist": "Artist", "songName": "Song"}
        calls = []

        def copy(url, output):
            calls.append(url)
            output.write(b"partial")
            if "eudist" in url:
                raise RuntimeError("timeout")
            output.write(b"!")

        with tempfile.TemporaryDirectory() as tmp, patch.object(app, "copy_media", side_effect=copy):
            result = app.download_song(song, tmp)
            # Il contenuto parziale del primo server viene scartato.
            self.assertEqual(app.strip_id3(result.read_bytes()), b"partial!")
        self.assertEqual(calls, ["https://eudist.animemusicquiz.com/a.mp3", "https://naedist.animemusicquiz.com/a.mp3"])
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(app, "copy_media", side_effect=RuntimeError("giù")):
            with self.assertRaisesRegex(RuntimeError, "tutti i server.*eudist.*naedist.*nawdist"):
                app.download_song(song, tmp)
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_reserve_output_never_overwrites(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "name.mp3").write_bytes(b"existing")
            path, output = app.reserve_output(Path(tmp), "name", ".mp3")
            output.close()
            self.assertEqual(path.name, "name (1).mp3")

    def test_history_skips_same_song_from_other_anime(self):
        first = {"annSongId": 1, "amqSongId": 50, "audio": "a.mp3", "songName": "Song", "animeENName": "One"}
        other_anime = {**first, "annSongId": 2, "animeENName": "Two"}
        with tempfile.TemporaryDirectory() as tmp:
            history = app.DownloadHistory(Path(tmp) / "history" / "history.json")
            downloads = Path(tmp) / "downloads"
            downloads.mkdir()
            with patch.object(app, "copy_media", side_effect=lambda url, out: out.write(b"audio")) as copy:
                done = app.download_with_history(history, first, downloads, "mp3", "{Anime} - {Song Name}")
                skipped = app.download_with_history(history, other_anime, downloads, "mp3", "{Anime} - {Song Name}")
                self.assertEqual(copy.call_count, 1)
                self.assertEqual((done["status"], skipped["status"]), ("scaricato", "saltato"))
                self.assertEqual(skipped["file"], "One - Song.mp3")
                # Se il file è stato cancellato, la canzone può essere scaricata di nuovo.
                (downloads / "One - Song.mp3").unlink()
                again = app.download_with_history(history, other_anime, downloads, "mp3", "{Anime} - {Song Name}")
                self.assertEqual(again["status"], "scaricato")
            with patch.object(app, "copy_media", side_effect=RuntimeError("rete assente")):
                with self.assertRaisesRegex(RuntimeError, "rete assente"):
                    app.download_with_history(history, {"annSongId": 9, "audio": "b.mp3"}, downloads)
            entries = history.entries()
            self.assertEqual([e["status"] for e in entries], ["non riuscito", "scaricato", "saltato", "scaricato"])
            self.assertIn("rete assente", entries[0]["message"])
            history.clear()
            self.assertEqual(history.entries(), [])

    def test_damaged_history_is_kept_aside(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "history.json"
            path.write_text("{non json", encoding="utf-8")
            history = app.DownloadHistory(path)
            self.assertEqual(history.entries(), [])
            self.assertEqual((Path(tmp) / "history.json.danneggiato").read_text(encoding="utf-8"), "{non json")
            history.add({"annSongId": 1}, app.STATUS_FAILED, message="errore")
            self.assertEqual(len(history.entries()), 1)

    def test_failed_download_removes_partial_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            def fail(url, output):
                output.write(b"partial")
                raise RuntimeError("network error")

            with patch.object(app, "copy_media", side_effect=fail):
                with self.assertRaisesRegex(RuntimeError, "network error"):
                    app.download_song({"audio": "file.mp3"}, tmp)
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_video_conversion_and_failure_cleanup(self):
        song = {"HQ": "video.webm", "songArtist": "Artist", "songName": "Song"}
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(app.shutil, "which", return_value="ffmpeg"), \
                 patch.object(app, "copy_media", side_effect=lambda url, out: out.write(b"video")), \
                 patch.object(app.subprocess, "run") as run:
                run.return_value.returncode = 1
                run.return_value.stderr = "conversion failed"
                with self.assertRaisesRegex(RuntimeError, "conversion failed"):
                    app.download_song(song, tmp)
                self.assertEqual(list(Path(tmp).iterdir()), [])
                run.return_value.returncode = 0
                run.side_effect = lambda args, **kwargs: (
                    Path(args[-1]).write_bytes(b"converted") and run.return_value
                )
                result = app.download_song(song, tmp)
                self.assertEqual(result.read_bytes(), b"converted")

    def test_invalid_source_and_missing_ffmpeg(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "Nessun file"):
                app.download_song({}, tmp)
            with patch.object(app.shutil, "which", return_value=None):
                with self.assertRaisesRegex(RuntimeError, "FFmpeg"):
                    app.download_song({"HQ": "video.webm"}, tmp)
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_search_request_and_invalid_response(self):
        response = io.BytesIO(b'[{"songName":"Example"}]')
        with patch.object(app, "urlopen", return_value=response) as urlopen:
            self.assertEqual(app.search_songs(" example ", "Anime"), [{"songName": "Example"}])
            body = urlopen.call_args.args[0].data
            self.assertIn(b'"search": "example"', body)
            self.assertIn(b'"anime_search_filter"', body)
        with patch.object(app, "urlopen", return_value=io.BytesIO(b'{"unexpected":true}')):
            with self.assertRaisesRegex(RuntimeError, "elenco non valido"):
                app.search_songs("example", "Anime")

    def test_all_fields_use_or_logic(self):
        with patch.object(app, "urlopen", return_value=io.BytesIO(b"[]")) as urlopen:
            app.search_songs("Naruto", "Tutti")
            body = json.loads(urlopen.call_args.args[0].data)
            self.assertIs(body["and_logic"], False)
            for field in app.SEARCH_FIELDS.values():
                self.assertEqual(body[field]["search"], "Naruto")

    def test_ranked_time_error_is_explained(self):
        from urllib.error import HTTPError
        body = io.BytesIO(b'{"detail":"Song name/artist/composer text search is disabled during ranked time"}')
        error = HTTPError(app.API_URL, 503, "Service Unavailable", {}, body)
        with patch.object(app, "urlopen", side_effect=error):
            with self.assertRaisesRegex(app.SearchDisabled, "partite classificate"):
                app.search_songs("Gurenge", "Titolo")


class DesktopHelperTests(unittest.TestCase):
    """Funzioni della GUI desktop che non richiedono una finestra Tk."""

    def setUp(self):
        import anime_music_downloader
        self.gui = anime_music_downloader

    def test_columns_match_template_fields(self):
        self.assertEqual([column.label for column in self.gui.COLUMNS], list(app.TEMPLATE_COLUMNS))
        song = {"animeENName": "EN", "animeJPName": "JP", "isDub": True, "HQ": "v.webm"}
        values = dict(zip(self.gui.COLUMN_KEYS, self.gui.column_values(song, 4, "JP")))
        self.assertEqual((values["row"], values["anime"], values["broadcast"], values["source"]),
                         ("5", "JP", "Dub", "Video"))
        self.assertEqual(values["composer"], "—")

    def test_links_and_credits(self):
        song = {"annId": 1, "linked_ids": {"myanimelist": 2, "anilist": None}, "audio": "a.mp3", "HQ": "../x"}
        self.assertEqual([label for label, _ in self.gui.list_links(song)], ["ANN", "MAL"])
        self.assertEqual(self.gui.media_links(song), [("Audio", app.MEDIA_BASE + "a.mp3")])
        person = {"names": ["A", "B"], "members": [{"names": ["C"]}], "groups": "bad"}
        self.assertEqual(self.gui.credit_text(person), "A / B — Membri: C")

    def test_periods(self):
        years = [{"year": "2025", "seasons": [{"id": 9, "name": "All Seasons"}, {"id": 7, "name": "Spring"},
                                              {"id": 8, "name": "Summer"}]}]
        self.assertEqual(self.gui.default_period(years), "season:8")
        self.assertEqual(self.gui.period_options(years, True)[:2], [("Anno 2025", "year:2025"),
                                                                    ("Tutte le stagioni 2025", "season:9")])
        self.assertEqual(self.gui.period_query("ranking", "year:2025", "2"),
                         "/en/season?year=2025&view=ranking&category_id=2")
        self.assertEqual(self.gui.period_query("season", "season:8"), "/en/season?season_id=8")
        with self.assertRaises(ValueError):
            self.gui.period_query("season", "")

    def test_apply_candidates(self):
        good = {"score": 0.9, "song": {"annSongId": 1, "audio": "a.mp3"}}
        weak = {"score": 0.4, "song": {"annSongId": 2, "audio": "b.mp3"}}
        state = {"candidates": None, "choice": None, "status": "attesa"}
        self.gui.apply_candidates(state, [good, weak], 0.7)
        self.assertEqual((state["choice"], state["status"]), (0, "trovata"))
        self.gui.apply_candidates(state, [weak], 0.7)
        self.assertEqual((state["choice"], state["status"]), (None, "verificare"))
        saved = {"candidate": {"score": None, "song": {"annSongId": 3, "audio": "c.mp3"}}, "status": "manuale"}
        self.gui.apply_candidates(state, [good], 0.7, saved)
        self.assertEqual((state["choice"], state["status"], len(state["candidates"])), (0, "manuale", 2))
        self.gui.apply_candidates(state, [good], 0.7, {"none": True})
        self.assertEqual((state["choice"], state["status"]), (None, "esclusa"))
        self.assertTrue(self.gui.already_matched(state))
        self.gui.apply_candidates(state, [weak], 0.7)
        self.assertFalse(self.gui.already_matched(state))
        self.gui.apply_candidates(state, [good], 0.7)
        self.assertTrue(self.gui.already_matched(state))

    def test_fit_column_widths(self):
        fit = self.gui.fit_column_widths
        limits = {"date": 60, "title": 220, "file": 280}
        # Poche colonne: quelle corte restano strette, le lunghe si dividono lo spazio senza troncare.
        self.assertEqual(fit({"date": 50, "title": 400, "file": 500}, 1200, limits),
                         {"date": 50, "title": 400, "file": 500})
        self.assertEqual(fit({"date": 50, "title": 400, "file": 900}, 1050, limits),
                         {"date": 50, "title": 400, "file": 600})
        self.assertEqual(fit({"date": 50, "title": 800, "file": 900}, 1050, limits),
                         {"date": 50, "title": 500, "file": 500})
        # Spazio insufficiente: le colonne lunghe non scendono sotto il loro limite.
        self.assertEqual(fit({"date": 50, "title": 800, "file": 900}, 300, limits),
                         {"date": 50, "title": 220, "file": 280})

    def test_settings_and_choices_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "impostazioni.json"
            path.write_text("{rotto", encoding="utf-8")
            settings = self.gui.Settings(path)
            self.assertEqual(settings.options(), ("mp3", app.DEFAULT_TEMPLATE, "EN"))
            settings.update(format="aac", template="{invalid}", language="JP",
                            column_order=["title", "x", "title"], columns=["title", "x"])
            settings = self.gui.Settings(path)
            self.assertEqual(settings.options(), ("mp3", app.DEFAULT_TEMPLATE, "JP"))
            order, visible = settings.columns()
            self.assertEqual((order[0], len(order), visible), ("title", len(self.gui.COLUMNS), {"title"}))
            # Libreria: tutte visibili se non salvate, "Esito" non si può nascondere né spostare.
            order, visible = settings.library_columns()
            self.assertEqual((order, visible), (list(self.gui.LIBRARY_COLUMN_KEYS), set(self.gui.LIBRARY_COLUMN_KEYS)))
            self.assertNotIn("outcome", order)
            settings.update(library_column_order=["file", "outcome"], library_columns=["file", "outcome"])
            order, visible = self.gui.Settings(path).library_columns()
            self.assertEqual((order[0], len(order), visible), ("file", len(self.gui.LIBRARY_COLUMN_KEYS), {"file"}))

        store = self.gui.ChoiceStore()
        candidate = {"score": None, "song": {"annSongId": 10}}
        store.set(1, candidate, "manuale")
        store.set(4, None, "esclusa")
        self.assertEqual(store.get(1), {"candidate": candidate, "status": "manuale"})
        self.assertEqual(store.get(4), {"none": True})
        store.clear()
        self.assertIsNone(store.get(1))

    def test_manual_payload_is_valid_advanced_search(self):
        with self.assertRaises(ValueError):
            self.gui.manual_payload(" ", "", "", True)
        payload = self.gui.manual_payload("Gurenge", "", "LiSA", True)
        with patch.object(app, "post_api", return_value=[]) as post:
            app.advanced_search(payload)
        body = post.call_args.args[1]
        self.assertEqual(body["song_name_search_filter"]["search"], "Gurenge")
        self.assertNotIn("anime_search_filter", body)


if __name__ == "__main__":
    unittest.main()
