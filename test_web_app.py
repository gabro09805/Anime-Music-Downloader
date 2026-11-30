import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import song_service
import web_app


class WebTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = web_app.ThreadingHTTPServer(("127.0.0.1", 0), web_app.Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.host = f"127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def setUp(self):
        # La cronologia non deve mai finire nella cartella dei download reale.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.history_dir = Path(tmp.name)
        history = patch.object(web_app, "HISTORY", song_service.DownloadHistory(self.history_dir / "history.json"))
        history.start()
        self.addCleanup(history.stop)
        settings = patch.object(web_app, "SETTINGS", web_app.WebSettings(self.history_dir / "config" / "settings.json"))
        settings.start()
        self.addCleanup(settings.stop)

    def request(self, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        data = response.read()
        connection.close()
        return response.status, data

    def post(self, path, data, origin=None):
        return self.request("POST", path, json.dumps(data), {
            "Content-Type": "application/json",
            "Origin": origin or f"http://{self.host}",
        })

    def test_static_files_and_unknown_route(self):
        status, data = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"Anime Music Downloader", data)
        self.assertEqual(self.request("GET", "/app.js")[0], 200)
        self.assertEqual(self.request("GET", "/anison.js")[0], 200)
        self.assertEqual(self.request("GET", "/library.js")[0], 200)
        self.assertEqual(self.request("GET", "/style.css")[0], 200)
        self.assertEqual(self.request("GET", "/web_app.py")[0], 404)

    def test_search_response_and_input_validation(self):
        rows = [
            {"annSongId": 3, "animeENName": "Anime", "animeVintage": "Fall 1999",
             "songName": "<title>", "audio": "file.mp3"},
            {"annSongId": 4, "animeENName": "Anime", "animeVintage": "Fall 2011"},
            {"annSongId": 5, "animeENName": "Anime", "animeVintage": None},
        ]
        with patch.object(web_app, "search_songs", return_value=rows) as search:
            status, data = self.post("/api/search", {"query": "abc", "category": "Anime"})
        self.assertEqual(status, 200)
        songs = json.loads(data)["songs"]
        self.assertEqual(songs[0], {
            "id": 3, "anime": "Anime", "season": "Fall 1999", "year": "1999", "type": "", "title": "<title>", "artist": "", "source": "Audio", "details": rows[0]
        })
        self.assertEqual([song["year"] for song in songs], ["1999", "2011", ""])
        self.assertEqual([song["season"] for song in songs], ["Fall 1999", "Fall 2011", ""])
        search.assert_called_once_with("abc", "Anime")
        self.assertEqual(self.post("/api/search", {"query": 123})[0], 400)

    def test_advanced_search_passes_parameters_and_returns_details(self):
        settings = {"fields": {"Anime": {"text": "Naruto", "mode": "exact"}}}
        row = {"annSongId": 10, "animeJPName": "Naruto", "songComposer": "Composer"}
        with patch.object(web_app, "advanced_search", return_value=[row]) as search:
            status, data = self.post("/api/search", {"advanced": settings})
        self.assertEqual(status, 200)
        search.assert_called_once_with(settings)
        self.assertEqual(json.loads(data)["songs"][0]["details"]["songComposer"], "Composer")

    def test_download_uses_server_lookup_and_configured_directory(self):
        song = {"annSongId": 3, "audio": "file.mp3"}
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(web_app, "DOWNLOAD_DIR", Path(tmp)), \
             patch.object(web_app, "get_song", return_value=song) as get_song, \
             patch.object(song_service, "download_song", return_value=Path(tmp) / "song.mp3") as download:
            status, data = self.post("/api/download", {"id": 3, "audio": "https://evil.example/a.mp3"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data), {"status": "scaricato", "filename": "song.mp3", "message": ""})
        get_song.assert_called_once_with(3)
        download.assert_called_once_with(song, Path(tmp), "mp3", "{Artist} - {Song Name}", "EN", None, "song", True)

    def test_options_validation_and_download(self):
        options = {"format": "aac", "template": "{anime} - {titolo}"}
        self.assertEqual(self.post("/api/options/validate", options)[0], 200)
        self.assertEqual(self.post("/api/options/validate", {"format": "aac", "template": "{nope}"})[0], 400)
        with patch.object(web_app, "get_song", return_value={"annSongId": 3}) as lookup, \
             patch.object(song_service, "download_song", return_value=Path("output.aac")) as download:
            status, data = self.post("/api/download", {"id": 3, **options})
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(data)["filename"], "output.aac")
            download.assert_called_once_with({"annSongId": 3}, web_app.DOWNLOAD_DIR, "aac", options["template"], "EN", None, "song", True)
            lookup.reset_mock()
            status, data = self.post("/api/download", {"id": 3, "format": "wav", "template": "{titolo}"})
            self.assertEqual(status, 400)
            lookup.assert_not_called()

    def test_settings_are_saved_on_server_and_embedded_in_page(self):
        def page_settings():
            page = self.request("GET", "/")[1].decode("utf-8")
            start = page.index('<script id="saved-settings" type="application/json">') + 52
            return page[start:page.index("</script>", start)]

        self.assertEqual(page_settings(), "{}")
        options = {"format": "aac", "template": "{Anime} - {Song Name}", "language": "JP", "extra": 1}
        self.assertEqual(self.post("/api/settings", {"key": "options", "value": options})[0], 200)
        self.assertEqual(self.post("/api/settings", {"key": "columns", "value": ["anime", "title"]})[0], 200)
        self.assertEqual(self.post("/api/settings", {"key": "columnOrder", "value": ["title", "anime"]})[0], 200)
        self.assertEqual(self.post("/api/settings", {"key": "libraryColumns", "value": ["file", "title"]})[0], 200)
        self.assertEqual(self.post("/api/settings", {"key": "libraryColumnOrder", "value": ["file", "cover"]})[0], 200)
        self.assertEqual(self.post("/api/settings", {"key": "columns", "value": ["</script><script>"]})[0], 200)
        embedded = page_settings()
        self.assertNotIn("</script>", embedded)
        self.assertEqual(json.loads(embedded)["columns"], ["</script><script>"])
        self.assertEqual(self.post("/api/settings", {"key": "columns", "value": ["anime", "title"]})[0], 200)
        embedded = page_settings()
        self.assertEqual(json.loads(embedded), {
            "options": {"format": "aac", "template": "{Anime} - {Song Name}", "language": "JP", "titleTag": "song",
                        "cover": True},
            "columns": ["anime", "title"], "columnOrder": ["title", "anime"],
            "libraryColumns": ["file", "title"], "libraryColumnOrder": ["file", "cover"],
        })
        self.assertEqual(json.loads((self.history_dir / "config" / "settings.json").read_text("utf-8")),
                         json.loads(embedded))
        for body in ({"key": "options", "value": {"format": "wav", "template": "{Anime}", "language": "EN"}},
                     {"key": "options", "value": {"format": "mp3", "template": "{nope}", "language": "EN"}},
                     {"key": "options", "value": {"format": "mp3", "template": "{Anime}", "language": "FR"}},
                     {"key": "options", "value": {"format": "mp3", "template": "{Anime}", "language": "EN",
                                                  "titleTag": "anime"}},
                     {"key": "options", "value": {"format": "mp3", "template": "{Anime}", "language": "EN",
                                                  "cover": "si"}},
                     {"key": "columns", "value": ["anime", "anime"]}, {"key": "columnOrder", "value": "anime"},
                     {"key": "libraryColumns", "value": ["file", "file"]},
                     # Le scelte di anison.online restano solo nella pagina e non si salvano più.
                     {"key": "anisonChoice", "id": 3, "value": {"none": True}},
                     {"key": "unknown", "value": 1}):
            self.assertEqual(self.post("/api/settings", body)[0], 400, body)
        self.assertEqual(self.post("/api/settings", {"key": "columns", "value": []}, "http://evil.example")[0], 403)
        # Le scelte salvate dalle versioni precedenti vengono tolte alla prima modifica.
        path = self.history_dir / "config" / "settings.json"
        path.write_text(json.dumps({"anisonChoices": [[1, {"none": True}]]}), encoding="utf-8")
        self.post("/api/settings", {"key": "columns", "value": ["title"]})
        self.assertEqual(json.loads(path.read_text("utf-8")), {"columns": ["title"]})

    def test_download_language_and_row_number(self):
        with patch.object(web_app, "get_song", return_value={"annSongId": 3}) as lookup, \
             patch.object(song_service, "download_song", return_value=Path("output.mp3")) as download:
            status, _ = self.post("/api/download", {
                "id": 3, "format": "mp3", "template": "{Row Number} - {Anime}", "language": "JP", "row_number": 12,
                "titleTag": "anime-song", "cover": False
            })
            self.assertEqual(status, 200)
            download.assert_called_once_with({"annSongId": 3}, web_app.DOWNLOAD_DIR, "mp3", "{Row Number} - {Anime}", "JP", 12,
                                             "anime-song", False)
            lookup.reset_mock()
            self.assertEqual(self.post("/api/download", {"id": 3, "language": "FR"})[0], 400)
            self.assertEqual(self.post("/api/download", {"id": 3, "row_number": True})[0], 400)
            self.assertEqual(self.post("/api/download", {"id": 3, "titleTag": "x"})[0], 400)
            self.assertEqual(self.post("/api/download", {"id": 3, "cover": 1})[0], 400)
            lookup.assert_not_called()

    def test_history_records_downloads_skips_and_failures(self):
        song = {"annSongId": 3, "amqSongId": 30, "songName": "Song", "songArtist": "Artist",
                "animeENName": "Anime", "audio": "file.mp3"}
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(web_app, "DOWNLOAD_DIR", Path(tmp)), \
             patch.object(web_app, "get_song", return_value=song), \
             patch.object(song_service, "copy_media", side_effect=lambda url, out: out.write(b"audio")):
            first = json.loads(self.post("/api/download", {"id": 3})[1])
            second = json.loads(self.post("/api/download", {"id": 3})[1])
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()), ["Artist - Song.mp3"])
        self.assertEqual(first["status"], "scaricato")
        self.assertEqual(second["status"], "saltato")
        self.assertEqual(second["filename"], "Artist - Song.mp3")
        with patch.object(web_app, "get_song", side_effect=RuntimeError("servizio non disponibile")):
            self.assertEqual(self.post("/api/download", {"id": 9})[0], 502)
        status, data = self.post("/api/history", {})
        self.assertEqual(status, 200)
        entries = json.loads(data)["entries"]
        self.assertEqual([e["status"] for e in entries], ["non riuscito", "saltato", "scaricato"])
        self.assertEqual(entries[0]["annSongId"], 9)
        self.assertIn("servizio non disponibile", entries[0]["message"])
        self.assertEqual(entries[2]["title"], "Song")
        self.assertNotIn("path", entries[2])
        self.assertEqual(self.post("/api/history", {}, "http://evil.example")[0], 403)
        self.assertEqual(self.post("/api/history/clear", {})[0], 200)
        self.assertEqual(json.loads(self.post("/api/history", {})[1])["entries"], [])

    def test_denies_cross_origin_and_foreign_host(self):
        self.assertEqual(self.post("/api/download", {"id": 3}, "http://evil.example")[0], 403)
        self.assertEqual(self.request("GET", "/", headers={"Host": "evil.example"})[0], 403)
        self.assertEqual(self.request("POST", "/api/download", "{}", {
            "Host": "evil.example", "Origin": "http://evil.example", "Content-Type": "application/json"
        })[0], 403)
        self.assertEqual(self.request("POST", "/api/download", "{}", {
            "Origin": f"http://{self.host}", "Content-Type": "text/plain"
        })[0], 415)

    def test_private_network_hosts_and_origin_checks(self):
        for address in ("192.168.1.4", "10.0.0.1", "172.16.0.1", "172.31.255.255"):
            host = f"{address}:8080"
            with self.subTest(address=address), patch.object(web_app, "search_songs", return_value=[]):
                self.assertEqual(self.request("GET", "/", headers={"Host": host})[0], 200)
                self.assertEqual(self.request("POST", "/api/search", '{"query":"abc","category":"Anime"}', {
                    "Host": host, "Origin": f"http://{host}", "Content-Type": "application/json"
                })[0], 200)
                self.assertEqual(self.request("POST", "/api/search", "{}", {
                    "Host": host, "Origin": "http://evil.example", "Content-Type": "application/json"
                })[0], 403)
        for host in ("172.15.255.255:8080", "172.32.0.1:8080", "8.8.8.8:8080",
                     "192.168.1.4.evil.example:8080", "192.168.001.4:8080"):
            with self.subTest(host=host):
                self.assertEqual(self.request("GET", "/", headers={"Host": host})[0], 403)

    def test_allowed_hosts_behind_https_reverse_proxy(self):
        def search(host, origin):
            with patch.object(web_app, "search_songs", return_value=[]):
                return self.request("POST", "/api/search", '{"query":"abc","category":"Anime"}', {
                    "Host": host, "Origin": origin, "Content-Type": "application/json"
                })[0]

        self.assertEqual(self.request("GET", "/", headers={"Host": "music.example.com"})[0], 403)
        with patch.object(web_app, "ALLOWED_HOSTS", frozenset({"music.example.com"})):
            self.assertEqual(self.request("GET", "/", headers={"Host": "Music.Example.com"})[0], 200)
            self.assertEqual(search("music.example.com", "https://music.example.com"), 200)
            self.assertEqual(search("music.example.com", "https://music.example.com:8443"), 200)
            self.assertEqual(search("music.example.com:8443", "https://music.example.com:8443"), 200)
            self.assertEqual(search("music.example.com:8443", "https://music.example.com:9443"), 403)
            self.assertEqual(search("music.example.com", "https://evil.example"), 403)
            self.assertEqual(search("music.example.com", "https://music.example.com.evil.example"), 403)
            self.assertEqual(search("music.example.com", "ftp://music.example.com"), 403)
            self.assertEqual(search("music.example.com", "null"), 403)
            self.assertEqual(search("other.example.com", "https://other.example.com"), 403)

    def test_download_and_upstream_errors_are_visible(self):
        with patch.object(web_app, "get_song", side_effect=ValueError("traccia non trovata")):
            status, data = self.post("/api/download", {"id": -1})
        self.assertEqual(status, 400)
        self.assertIn("traccia non trovata", json.loads(data)["error"])
        with patch.object(web_app, "search_songs", side_effect=RuntimeError("servizio non disponibile")):
            status, data = self.post("/api/search", {"query": "abc", "category": "Anime"})
        self.assertEqual(status, 502)
        self.assertIn("servizio non disponibile", json.loads(data)["error"])

    def test_anison_list_seasons_and_errors(self):
        listing = {"url": "https://anison.online/en/", "next": None, "songs": [{"id": 1, "title": "Gurenge"}]}
        with patch.object(web_app, "list_source", return_value=listing) as list_source:
            status, data = self.post("/api/anison/list", {"source": "song", "query": "gurenge"})
        self.assertEqual((status, json.loads(data)), (200, listing))
        list_source.assert_called_once_with("song", "gurenge")
        with patch.object(web_app, "list_source", side_effect=ValueError("link non valido")):
            self.assertEqual(self.post("/api/anison/list", {"source": "url", "query": "x"})[0], 400)
        with patch.object(web_app, "list_source", side_effect=RuntimeError("sito non raggiungibile")):
            self.assertEqual(self.post("/api/anison/list", {"source": "home"})[0], 502)
        years = [{"year": "2026", "seasons": [{"id": 118, "name": "Autumn"}]}]
        with patch.object(web_app, "seasons", return_value=years):
            status, data = self.post("/api/anison/seasons", {})
        self.assertEqual((status, json.loads(data)), (200, {"years": years}))
        # Anche i nuovi endpoint rifiutano le richieste da altre origini.
        self.assertEqual(self.post("/api/anison/list", {"source": "home"}, origin="http://evil.example")[0], 403)

    def test_anison_match_returns_ranked_candidates(self):
        song = {"annSongId": 7, "songName": "Gurenge", "songArtist": "LiSA", "animeENName": "Demon Slayer",
                "songType": "Opening 1", "audio": "a.mp3"}
        with patch.object(web_app, "match_song", return_value=[(0.98, song)]) as match:
            status, data = self.post("/api/anison/match", {"title": "Gurenge", "artist": "LiSA",
                                                           "anime": "Demon Slayer", "type": "Opening"})
        self.assertEqual(status, 200)
        result = json.loads(data)
        self.assertEqual(result["threshold"], web_app.MATCH_THRESHOLD)
        self.assertEqual(result["candidates"], [{**web_app.song_summary(song), "score": 0.98}])
        match.assert_called_once_with("Gurenge", "LiSA", "Demon Slayer", "Opening")
        with patch.object(web_app, "match_song", side_effect=song_service.SearchDisabled("disattivata")):
            status, data = self.post("/api/anison/match", {"title": "Gurenge"})
        self.assertEqual((status, json.loads(data)), (503, {"error": "disattivata", "code": "ricerca_disattivata"}))
        with patch.object(web_app, "match_song", side_effect=ValueError("titolo mancante")):
            self.assertEqual(self.post("/api/anison/match", {"title": ""})[0], 400)

    def raw_request(self, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        data = response.read()
        connection.close()
        return response, data

    def enable_login(self):
        for name, value in (("LOGIN_USER", "utente"), ("LOGIN_PASSWORD", "segreta"), ("FAILED_LOGIN_DELAY", 0),
                            ("SESSION_KEY_FILE", self.history_dir / "config" / ".chiave-sessione"),
                            ("_session_key", [])):
            patcher = patch.object(web_app, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def login(self, password="segreta", remember=False, origin=None):
        return self.raw_request("POST", "/api/login", json.dumps(
            {"username": "utente", "password": password, "remember": remember}), {
            "Content-Type": "application/json", "Origin": origin or f"http://{self.host}"})

    def test_login_disabled_by_default(self):
        self.assertEqual(self.request("GET", "/")[0], 200)
        response, _ = self.raw_request("GET", "/login")
        self.assertEqual((response.status, response.getheader("Location")), (303, "/"))
        self.assertNotIn(b'id="logout-button" type="button">', self.request("GET", "/")[1])

    def test_login_protects_pages_and_api(self):
        self.enable_login()
        response, _ = self.raw_request("GET", "/")
        self.assertEqual((response.status, response.getheader("Location")), (303, "/login"))
        self.assertEqual(self.request("GET", "/app.js")[0], 401)
        self.assertEqual(self.request("GET", "/login")[0], 200)
        self.assertEqual(self.request("GET", "/login.js")[0], 200)
        self.assertEqual(self.request("GET", "/style.css")[0], 200)
        status, data = self.post("/api/history", {})
        self.assertEqual((status, json.loads(data)["code"]), (401, "accesso_richiesto"))
        # Il login resta soggetto ai controlli di origine.
        self.assertEqual(self.login(origin="http://evil.example")[0].status, 403)

        response, data = self.login(password="sbagliata")
        self.assertEqual(response.status, 401)
        self.assertIsNone(response.getheader("Set-Cookie"))

        response, _ = self.login()
        self.assertEqual(response.status, 200)
        cookie = response.getheader("Set-Cookie")
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        self.assertNotIn("Max-Age", cookie)
        self.assertNotIn("Secure", cookie)
        session = {"Cookie": cookie.split(";")[0]}
        status, data = self.request("GET", "/", headers=session)
        self.assertEqual(status, 200)
        self.assertIn(b'id="logout-button" type="button">', data)
        self.assertEqual(self.request("GET", "/app.js", headers=session)[0], 200)
        response, _ = self.raw_request("GET", "/login", headers=session)
        self.assertEqual(response.status, 303)
        status, _ = self.request("POST", "/api/history", "{}", {
            "Content-Type": "application/json", "Origin": f"http://{self.host}", **session})
        self.assertEqual(status, 200)
        self.assertTrue((self.history_dir / "config" / ".chiave-sessione").is_file())

        # Firme alterate, scadute o con credenziali cambiate non valgono.
        token = session["Cookie"].split("=", 1)[1]
        expiry = token.split(".")[0]
        for bad in (token[:-1] + ("0" if token[-1] != "0" else "1"), f"1.{web_app.session_signature(1)}",
                    f"{expiry}.", "rotto", f"{expiry}x.{token.split('.')[1]}"):
            self.assertEqual(self.request("GET", "/app.js", headers={"Cookie": f"amd_sessione={bad}"})[0], 401)
        with patch.object(web_app, "LOGIN_PASSWORD", "nuova"):
            self.assertEqual(self.request("GET", "/app.js", headers=session)[0], 401)

        response, _ = self.raw_request("POST", "/api/logout", "{}", {
            "Content-Type": "application/json", "Origin": f"http://{self.host}", **session})
        self.assertEqual(response.status, 200)
        self.assertIn("Max-Age=0", response.getheader("Set-Cookie"))

    def test_login_remember_and_https_cookie(self):
        self.enable_login()
        with patch.object(web_app, "ALLOWED_HOSTS", frozenset({"musica.example.com"})):
            response, _ = self.raw_request("POST", "/api/login", json.dumps(
                {"username": "utente", "password": "segreta", "remember": True}), {
                "Host": "musica.example.com", "Origin": "https://musica.example.com",
                "Content-Type": "application/json"})
        self.assertEqual(response.status, 200)
        cookie = response.getheader("Set-Cookie")
        self.assertIn(f"Max-Age={web_app.REMEMBER_SECONDS}", cookie)
        self.assertIn("Secure", cookie)

    def test_library_list_cover_and_add(self):
        jpeg = b"\xff\xd8\xff\xe0" + b"x" * 40
        with tempfile.TemporaryDirectory() as tmp, patch.object(web_app, "DOWNLOAD_DIR", Path(tmp)):
            (Path(tmp) / "with.mp3").write_bytes(song_service.id3_tag({"title": "A"}, (jpeg, "image/png")) + b"audio")
            (Path(tmp) / "without.mp3").write_bytes(song_service.id3_tag({"title": "B"}) + b"audio")
            status, data = self.post("/api/library/list", {})
            self.assertEqual(status, 200)
            entries = json.loads(data)["entries"]
            self.assertEqual([(entry["file"], entry["title"], entry["cover"]) for entry in entries],
                             [("with.mp3", "A", True), ("without.mp3", "B", False)])
            response, data = self.raw_request("GET", "/library/cover?file=with.mp3")
            # Il tipo viene dai byte dell'immagine, non da quello dichiarato nel tag.
            self.assertEqual((response.status, response.getheader("Content-Type"), data), (200, "image/jpeg", jpeg))
            for query in ("file=without.mp3", "file=..%2Fwith.mp3", "file=missing.mp3", "", "file=a&file=b"):
                with self.subTest(query=query):
                    self.assertEqual(self.request("GET", f"/library/cover?{query}")[0], 404)
            self.assertEqual(self.request("GET", "/library/cover?file=with.mp3", headers={"Host": "evil.example"})[0],
                             403)
            result = {"status": "aggiunta", "message": "Copertina aggiunta.", "match": None}
            with patch.object(web_app, "add_cover", return_value=result) as add:
                status, data = self.post("/api/library/cover", {"file": "without.mp3"})
            self.assertEqual((status, json.loads(data)), (200, result))
            add.assert_called_once_with(Path(tmp), "without.mp3", web_app.HISTORY)
            # Traccia scelta a mano: la copertina viene sostituita.
            with patch.object(web_app, "set_cover", return_value=result) as manual:
                status, data = self.post("/api/library/cover", {"file": "with.mp3", "annSongId": 7})
            self.assertEqual((status, json.loads(data)), (200, result))
            manual.assert_called_once_with(Path(tmp), "with.mp3", 7)
            for song_id in ("7", 0, True, None):
                with self.subTest(song_id=song_id):
                    self.assertEqual(self.post("/api/library/cover", {"file": "with.mp3", "annSongId": song_id})[0],
                                     400)
            self.assertEqual(self.post("/api/library/cover", {"file": "../x.mp3"})[0], 400)
            self.assertEqual(self.post("/api/library/cover", {"file": "with.mp3"}, origin="http://evil.example")[0],
                             403)
            # Modifica manuale dei metadati.
            status, data = self.post("/api/library/tags", {"file": "without.mp3", "tags": {"title": "Nuovo"}})
            self.assertEqual((status, json.loads(data)["entry"]["title"]), (200, "Nuovo"))
            for body in ({"file": "without.mp3", "tags": {"lyrics": "x"}}, {"file": "without.mp3"},
                         {"file": "../x.mp3", "tags": {"title": "x"}}):
                with self.subTest(body=body):
                    self.assertEqual(self.post("/api/library/tags", body)[0], 400)
            self.assertEqual(self.post("/api/library/tags", {"file": "without.mp3", "tags": {"title": "x"}},
                                       origin="http://evil.example")[0], 403)
            self.enable_login()
            self.assertEqual(self.post("/api/library/tags", {"file": "without.mp3", "tags": {"title": "x"}})[0], 401)
            self.assertEqual(self.request("GET", "/library/cover?file=with.mp3")[0], 401)
            self.assertEqual(self.post("/api/library/list", {})[0], 401)


if __name__ == "__main__":
    unittest.main()
