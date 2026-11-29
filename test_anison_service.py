import base64
import unittest
from unittest.mock import patch
from urllib.parse import quote

import anison_service


def hidden(text, element_id):
    """Testo offuscato come lo pubblica anison.online: o('<base64 di testo URL-encoded>', id)."""
    encoded = base64.b64encode(quote(text).encode()).decode()
    return (f"<script></script><span id=\"\"></span><script> window.addEventListener('DOMContentLoaded', "
            f"function () {{ o('{encoded}', '{element_id}'); }}); </script><span id=\"{element_id}\">　</span>")


# Lista "per brano" (ricerca brani, classifica): artista, anime e tipo seguono il titolo.
SONG_LIST = f"""
<a href="/en/artist/LiSA">EN</a>
<div><a href="/en/anime/1076#song2188"><div>{hidden("Gurenge", "x1")}</div><div></div><div></div></a>
<a href="/en/artist/LiSA"> LiSA </a><div>135 BPM</div>
<a href="/en/season?season_id=18" style="color:#0d9488;border-color: #0d9488"><div>2019</div><div>Spring</div></a>
<a href="/en/anime/1076"> Demon Slayer: Kimetsu no Yaiba </a>
<div><div style="color: #4338ca;border-color: #4338ca">Opening</div></div></div>
<div><a href="/en/anime/257#song467"><div><span>YUSHA</span><span></span></div><div></div></a>
<a href="/en/artist/YOASOBI"> YOASOBI </a>
<a href="/en/anime/257"> Frieren &amp; Co </a>
<div style="color: #a21caf;border-color: #a21caf">Ending</div></div>
<a href="/en/song?page=2&amp;search_text=x">2</a><a href="/en/song?page=3&amp;search_text=x">3</a>
"""

# Lista "per anime" (stagione, home, ricerca anime): il tipo precede il titolo, l'artista è nel link.
ANIME_LIST = """
<a draggable="false" href="/en/anime/5870"> A Certain Dark Item </a>
<a href="/en/anime/5870"><img src="x.webp"></a>
<div style="color: #4338ca;border-color: #4338ca">Opening</div>
<a href="/en/anime/5870#song18526"><div><span>Ghost Sequence</span></div><div> East Of Eden </div></a>
<div style="color: #a21caf;border-color: #a21caf">Ending</div>
<a href="/en/anime/5870#song18527"><div><span>Meltdowner</span></div><div> Kishida Kyoudan </div></a>
<a href="/en/anime/5870"> ... 1 more song. </a>
<a draggable="false" href="/en/anime/5917"> A Returner&#039;s Magic </a>
<div style="color: #4338ca;border-color: #4338ca">Opening</div>
<a href="/en/anime/5917#song18483"><div><span>Sorrow</span></div><div> FLOW </div></a>
<a href="/en/anime/5870#song18526"><div><span>Ghost Sequence</span></div><div> East Of Eden </div></a>
"""

# Pagina di un anime: link relativi "#songN", tipo prima e artista dopo il titolo.
ANIME_PAGE = """
<a href="/en/anime/5813">EN</a>
<div style="color: #1d4ed8;border-color: #1d4ed8">Theme</div>
<a href="#song18161"><span></span><span>ReCoda (The Final Movie Ver.)</span></a>
<a href="/en/artist/TRUE"> TRUE </a>
<nav><a href="/en/anime/5813"> Sound! Euphonium: The Final Movie Part 2 </a></nav>
"""

# Pagina di un artista: nelle schede manca l'artista, che è quello della pagina.
ARTIST_PAGE = """
<a href="/en/artist/LiSA">EN</a>
<a draggable="false" href="/en/anime/5330"> Demon Slayer Movie </a>
<div style="color: #1d4ed8;border-color: #1d4ed8">Theme</div>
<a href="/en/anime/5330#song15830"><div><span>Shine in the Cruel Night</span></div></a>
<a draggable="false" href="/en/anime/4935"> Solo Leveling Season 2 </a>
<div style="color: #4338ca;border-color: #4338ca">Opening</div>
<a href="/en/anime/4935#song1"><div><span>ReawakeR</span></div></a>
<nav><a href="/en/artist/LiSA"> LiSA </a></nav>
"""


class PageUrlTests(unittest.TestCase):
    def test_normalizes_supported_pages_to_english(self):
        cases = {
            "https://anison.online/en/": "https://anison.online/en/",
            "anison.online/anime/5813#song18161": "https://anison.online/en/anime/5813",
            "https://www.anison.online/ja/season?season_id=118&view=ranking&utm=x":
                "https://anison.online/en/season?season_id=118&view=ranking",
            "/en/song?search_text=love&page=2": "https://anison.online/en/song?search_text=love&page=2",
            "https://anison.online/en/artist/%E9%BA%BB%E5%80%89": "https://anison.online/en/artist/%E9%BA%BB%E5%80%89",
        }
        for value, expected in cases.items():
            self.assertEqual(anison_service.page_url(value), expected, value)

    def test_rejects_other_sites_and_pages(self):
        for value in ("https://evil.example/en/", "https://anison.online.evil.example/", "ftp://anison.online/",
                      "https://user@anison.online/", "https://anison.online:8080/", "https://anison.online/en/fmenu/about",
                      "https://anison.online/en/anime/abc", "", None, "x" * 3000):
            with self.assertRaises(ValueError, msg=value):
                anison_service.page_url(value)


class ParseTests(unittest.TestCase):
    def parse(self, html, path):
        return anison_service.parse_songs(html, anison_service.page_url(path))

    def test_song_list_with_obfuscated_title(self):
        songs = self.parse(SONG_LIST, "/en/song?search_text=x")
        self.assertEqual(songs, [
            {"id": 2188, "animeId": 1076, "title": "Gurenge", "artist": "LiSA", "anime": "Demon Slayer: Kimetsu no Yaiba",
             "type": "Opening", "url": "https://anison.online/en/anime/1076#song2188"},
            {"id": 467, "animeId": 257, "title": "YUSHA", "artist": "YOASOBI", "anime": "Frieren & Co",
             "type": "Ending", "url": "https://anison.online/en/anime/257#song467"},
        ])

    def test_anime_list_types_precede_titles_and_duplicates_are_merged(self):
        songs = self.parse(ANIME_LIST, "/en/season?season_id=118")
        self.assertEqual([(s["id"], s["type"], s["title"], s["artist"], s["anime"]) for s in songs], [
            (18526, "Opening", "Ghost Sequence", "East Of Eden", "A Certain Dark Item"),
            (18527, "Ending", "Meltdowner", "Kishida Kyoudan", "A Certain Dark Item"),
            (18483, "Opening", "Sorrow", "FLOW", "A Returner's Magic"),
        ])

    def test_anime_page_uses_page_id_and_breadcrumb_name(self):
        [song] = self.parse(ANIME_PAGE, "/en/anime/5813")
        self.assertEqual((song["id"], song["animeId"], song["type"], song["title"], song["artist"], song["anime"]),
                         (18161, 5813, "Theme", "ReCoda (The Final Movie Ver.)", "TRUE",
                          "Sound! Euphonium: The Final Movie Part 2"))

    def test_artist_page_uses_page_artist(self):
        songs = self.parse(ARTIST_PAGE, "/en/artist/LiSA")
        self.assertEqual([(s["type"], s["title"], s["artist"], s["anime"]) for s in songs], [
            ("Theme", "Shine in the Cruel Night", "LiSA", "Demon Slayer Movie"),
            ("Opening", "ReawakeR", "LiSA", "Solo Leveling Season 2"),
        ])

    def test_next_page(self):
        url = anison_service.page_url("/en/song?search_text=x")
        self.assertEqual(anison_service.next_page(SONG_LIST, url), "https://anison.online/en/song?page=2&search_text=x")
        self.assertIsNone(anison_service.next_page(SONG_LIST, url + "&page=3"))

    def test_list_source_builds_search_urls(self):
        with patch.object(anison_service, "fetch_page", return_value=SONG_LIST) as fetch:
            data = anison_service.list_source("song", " gurenge ")
            fetch.assert_called_once_with("https://anison.online/en/song?search_text=gurenge")
            anison_service.list_source("anime", "frieren")
            fetch.assert_called_with("https://anison.online/en/search?search_text=frieren")
            anison_service.list_source("home")
            fetch.assert_called_with("https://anison.online/en/")
        self.assertEqual(len(data["songs"]), 2)
        self.assertEqual(data["next"], "https://anison.online/en/song?page=2&search_text=x")
        for source, query in (("song", ""), ("song", None), ("other", "x"), ("url", "https://example.com/")):
            with self.assertRaises(ValueError):
                anison_service.list_source(source, query)

    def test_seasons(self):
        html = """<div id="swiper-season"><div> 2026 </div>
            <a href="/en/season?season_id=115" style="x"> Winter </a><a href="/en/season?season_id=119"> Movie </a>
            <a href="/en/season?year=2026&view=ranking"> Annual Ranking </a>
            <div>2025</div><a href="/en/season?season_id=109"> Winter </a></div>"""
        with patch.object(anison_service, "fetch_page", return_value=html), \
                patch.object(anison_service, "_seasons_cache", (0.0, None)):
            self.assertEqual(anison_service.seasons(), [
                {"year": "2026", "seasons": [{"id": 115, "name": "Winter"}, {"id": 119, "name": "Movie"}]},
                {"year": "2025", "seasons": [{"id": 109, "name": "Winter"}]},
            ])


class MatchTests(unittest.TestCase):
    def test_similarity_tolerates_romanization_and_symbols(self):
        self.assertGreater(anison_service.similarity("YUSHA", "Yuusha"), 0.95)
        self.assertGreater(anison_service.similarity("AKUMA No Hime Goto", "AKUMA♰No?☆Hime♡goto"), 0.95)
        self.assertGreater(anison_service.similarity("ReawakeR (feat. Felix)", "ReawakeR"), 0.95)
        self.assertLess(anison_service.similarity("Gurenge", "Homura"), 0.5)
        self.assertEqual(anison_service.main_artist("TRUE, Kitauji High School"), "TRUE")
        self.assertEqual(anison_service.main_artist("Utahime [A (CV.B)]"), "Utahime")

    def test_best_candidate_first_and_fallback_searches(self):
        rows = {
            ("Yusha", "Titolo"): [
                {"annSongId": 2, "songName": "Yuusha yo Isoge!!", "songArtist": "Jirou Dan", "animeENName": "Dai"},
            ],
            ("YOASOBI", "Artista"): [
                {"annSongId": 1, "songName": "Yuusha", "songArtist": "YOASOBI", "animeENName": "Frieren",
                 "songType": "Opening 1", "audio": "a.mp3"},
                {"annSongId": 2, "songName": "Yuusha yo Isoge!!", "songArtist": "Jirou Dan", "animeENName": "Dai"},
            ],
        }
        with patch.object(anison_service, "search_songs", side_effect=lambda q, c: rows.get((q, c), [])) as search:
            result = anison_service.match_song("Yusha (TV Size)", "YOASOBI", "Frieren", "Opening")
        self.assertEqual([song["annSongId"] for _, song in result], [1, 2])
        self.assertGreaterEqual(result[0][0], anison_service.MATCH_THRESHOLD)
        self.assertLess(result[1][0], anison_service.MATCH_THRESHOLD)
        self.assertEqual([call.args for call in search.call_args_list], [("Yusha", "Titolo"), ("YOASOBI", "Artista")])

    def test_exact_title_match_skips_fallbacks(self):
        row = {"annSongId": 5, "songName": "Gurenge", "songArtist": "LiSA", "animeENName": "Demon Slayer: Kimetsu no Yaiba"}
        with patch.object(anison_service, "search_songs", return_value=[row]) as search:
            [(score, song)] = anison_service.match_song("Gurenge", "LiSA", "Demon Slayer: Kimetsu no Yaiba", "Opening")
        search.assert_called_once_with("Gurenge", "Titolo")
        self.assertEqual(song, row)
        self.assertGreater(score, 0.95)

    def test_failed_fallback_keeps_candidates_but_first_failure_is_raised(self):
        row = {"annSongId": 5, "songName": "Something else", "songArtist": "X"}

        def search(query, category):
            if category == "Titolo":
                return [row]
            raise RuntimeError("Errore API HTTP 503")
        with patch.object(anison_service, "search_songs", side_effect=search):
            self.assertEqual([song for _, song in anison_service.match_song("Title", "Artist", "Anime")], [row])
        with patch.object(anison_service, "search_songs", side_effect=RuntimeError("giù")):
            with self.assertRaises(RuntimeError):
                anison_service.match_song("Title", "Artist")

    def test_anime_search_when_text_search_is_disabled(self):
        row = {"annSongId": 9, "songName": "Onogami", "songArtist": "MEGATERA ZERO", "animeENName": "Dragon Ball Super: Beerus"}
        other = {"annSongId": 10, "songName": "Ending song", "songArtist": "X", "animeENName": "Dragon Ball Super: Beerus"}

        def search(query, category):
            if category != "Anime":
                raise RuntimeError("ranked")
            return [other, row]
        with patch.object(anison_service, "search_songs", side_effect=search) as mocked:
            result = anison_service.match_song("Onogami", "Mega Terra Zero", "Dragon Ball Super: Beerus", "Opening")
        self.assertEqual([song["annSongId"] for _, song in result], [9, 10])
        self.assertEqual([call.args[1] for call in mocked.call_args_list], ["Titolo", "Artista", "Anime"])

    def test_translated_title_matched_by_anime_artist_and_type(self):
        anime = "Cosmic Princess Kaguya!"
        right = {"annSongId": 1, "songName": "UsaHoshi Furu Umi", "songArtist": "Saori Hayami", "animeENName": anime,
                 "songType": "Insert Song", "songComposer": "Aqu3ra"}
        other = {"annSongId": 2, "songName": "Remember", "songArtist": "Saori Hayami", "animeENName": anime,
                 "songType": "Insert Song", "songComposer": "yuigot"}
        opening = {"annSongId": 3, "songName": "Ex-Otogibanashi", "songArtist": "Saori Hayami", "animeENName": anime,
                   "songType": "Opening 1", "songComposer": "Aqu3ra"}
        rows = {("Cosmic Princess Kaguya!", "Anime"): [other, opening, right]}
        artist = "Aqu3ra feat. Yachiyo Runami (CV.Saori Hayami)"
        with patch.object(anison_service, "search_songs", side_effect=lambda q, c: rows.get((q, c), [])) as search:
            result = anison_service.match_song("Starry Sea", artist, anime, "Insert")
        self.assertEqual(result[0][1]["annSongId"], 1)
        self.assertGreaterEqual(result[0][0], anison_service.MATCH_THRESHOLD)
        self.assertLess(result[1][0], anison_service.MATCH_THRESHOLD)
        self.assertEqual([call.args for call in search.call_args_list],
                         [("Starry Sea", "Titolo"), ("Aqu3ra", "Artista"), (anime, "Anime"), ("Saori Hayami", "Artista")])
        self.assertEqual(anison_service.voice_actors(artist), ["Saori Hayami"])
        self.assertEqual(anison_service.artist_names(artist), ["Aqu3ra", "Yachiyo Runami", "Saori Hayami"])

    def test_translated_title_ambiguous_without_distinct_artist(self):
        anime = "Cosmic Princess Kaguya!"
        rows = [{"annSongId": n, "songName": name, "songArtist": "Saori Hayami", "animeENName": anime,
                 "songType": "Insert Song"} for n, name in ((1, "UsaHoshi Furu Umi"), (2, "Remember"))]
        with patch.object(anison_service, "search_songs", side_effect=lambda q, c: rows if c == "Anime" else []):
            result = anison_service.match_song("Starry Sea", "Saori Hayami", anime, "Insert")
        self.assertTrue(all(score < anison_service.MATCH_THRESHOLD for score, _ in result))

    def test_invalid_input(self):
        for args in (("",), (None,), ("x" * 501,), ("Title", 3)):
            with self.assertRaises(ValueError):
                anison_service.match_song(*args)


if __name__ == "__main__":
    unittest.main()
