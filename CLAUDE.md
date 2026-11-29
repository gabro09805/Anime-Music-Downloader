# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

Pure Python standard library: no dependencies, build step, linter or `requirements.txt`. Tests use `unittest`.

```powershell
python -m unittest                                   # all tests
python -m unittest test_web_app                      # one module
python -m unittest test_web_app.WebTests.test_static_files_and_unknown_route   # one test
python anime_music_downloader.py                     # desktop Tkinter GUI (needs FFmpeg on PATH for video sources)
docker compose up -d --build                         # web app at http://localhost:8080, files saved to ./downloads
```

To run the web server locally without Docker, set `DOWNLOAD_DIR` to an existing folder (the default `/downloads` usually won't exist on Windows), then run `python web_app.py`. `PORT` defaults to 8080.

## Architecture

Two front ends share one backend module:

- **`song_service.py`**: all domain logic. It calls the AnisongDB API (`/api/search_request`, `/api/ann_song_ids_request`), validates simple and advanced search payloads, renders filename templates, and downloads media from the AMQ file servers in `MEDIA_BASES` order (`eudist`, then `naedist`, `nawdist` as fallback on error; `nawdist` is very slow from Italy). Downloads are copied directly when no conversion is needed. Otherwise FFmpeg extracts or converts the audio from a temp file. Tags are written as our own ID3v2.3 tag (`id3_tag`) at the start of the file, MP3 and AAC/ADTS alike. With `cover=True` (default) `fetch_cover` adds an APIC front cover from the song's `linked_ids` ("Anime Lists"): AniList GraphQL by AniList id, then by MAL id, then Kitsu. Image hosts are whitelisted in `COVER_HOSTS`, results are cached per anime, and a cover failure never fails the download. Raised exceptions follow a contract: `ValueError` means bad user input, `RuntimeError`/`OSError` means an upstream or I/O failure. `web_app.py` maps these to HTTP 400 and 502.
- **`anison_service.py`**: the anison.online tab's backend. anison.online has no API, so it scrapes HTML pages (`page_url` rebuilds every URL from whitelisted paths/query keys on `anison.online` only, always `/en/`; `fetch_page` waits 1 s between requests per `robots.txt`). Some texts are obfuscated as `o('<base64 of URL-encoded text>', '<span id>')` and are decoded before parsing. `parse_songs` turns a page into song/anime/artist/type events and handles three layouts: per-song lists (song search, ranking: artist, anime and type follow the title), per-anime cards (season, home, anime search, artist page: type precedes the title) and anime pages (relative `#songN` links). `match_song` searches AnisongDB by title, then artist, then anime, then the `(CV.…)` voice actor, and ranks candidates by similarity (artists are compared name by name, also against composer/arranger). Titles on anison.online are often English translations, so `title_free_match` promotes the single candidate with the same anime and type that shares the most artist names; `MATCH_THRESHOLD` decides automatic selection in the UI. Downloads still go through `/api/download` with an `annSongId`.
- **`web_app.py`**: a `ThreadingHTTPServer` with no framework. It serves the static files in `web/` from a fixed whitelist and exposes `POST /api/search`, `/api/download`, `/api/options/validate`, `/api/history`, `/api/history/clear`, `/api/settings`, `/api/anison/list`, `/api/anison/seasons` and `/api/anison/match`. Security checks are deliberate, and tests cover them. The `Host` header must be localhost, a private IPv4 address or a name listed in the `ALLOWED_HOSTS` env var (comma-separated, used for reverse-proxy domains such as Nginx Proxy Manager). POSTs need an `Origin` (`http` or `https`) with the same hostname as `Host`, JSON content type and a body of 16 KB or less. The ports must also match, unless the proxy forwarded `Host` without a port. Keep these checks when adding endpoints. Optional login: when both `APP_USERNAME` and `APP_PASSWORD` are set (compose env), every route except `PUBLIC_PATHS` (`/login`, `/login.js`, `/style.css`, `/api/login`, `/api/logout`) needs the `amd_sessione` cookie, a stateless `expiry.HMAC` token signed with a key in `CONFIG_DIR/.chiave-sessione` (user and password are part of the signed message). `GET /` without it redirects to `/login`, other routes get 401 `accesso_richiesto`, which `post()` in `app.js` turns into a redirect. Failed logins are serialized and delayed by 1 s. The desktop GUI has no login.
- **`web/anison.js`**: the tab bar and the anison.online tab, loaded after `app.js` and reusing its globals (`post`, `options`, `openOptions`, `setBusy`/`busyListeners`, `loadHistory`, `showInfo`, `mediaUrl`).
- **`web/app.js`**: a vanilla JS SPA (no bundler). Output options and column visibility/order are stored server-side by `WebSettings` in `CONFIG_DIR/impostazioni-web.json` (`CONFIG_DIR` is `/config` in Docker, else falls back to `DOWNLOAD_DIR`). `GET /` embeds them into `index.html` by replacing the `#saved-settings` JSON script (with `<` escaped), so the page reads them synchronously; `POST /api/settings` saves one key at a time (`clean_setting` validates it). Anison manual choices are not persisted: they live in memory for the open list (kept across single-song re-matches and "load more", cleared by any non-append list load or page reload). Old `localStorage` values are migrated on first load. Only the active tab and anison source stay in `localStorage`. Downloads go one at a time, one `/api/download` request per selected row. The server fetches the song again by `annSongId` and never trusts song data sent by the client.
- **`anime_music_downloader.py`**: the Tkinter GUI, with the same features as the web UI (AnisongDB tab with advanced search, column chooser, info window; anison.online tab with matching and manual choice). It calls `song_service`/`anison_service` directly on worker threads; workers hand callbacks to the UI thread through `self.ui()` and never touch Tk. Settings live in `~/.anime-music-downloader/impostazioni.json` (`Settings`); manual anison choices are in memory only (`ChoiceStore`, cleared like the web one). Its pure helpers (`COLUMNS`, `apply_candidates`, `period_options`, …) mirror `web/app.js`/`web/anison.js`: keep both in sync.

Only `song_service.py`, `anison_service.py`, `web_app.py` and `web/` go into the Docker image (see `Dockerfile`).

### Filename templates

`TEMPLATE_COLUMNS` in `song_service.py` uses the web table's column names (`{Anime}`, `{Song Name}`, `{Row Number}`, …). `TEMPLATE_ALIASES` keeps the older lowercase and Italian placeholders working. When you add a column, update `filename_for_song`, the column definitions in `web/app.js` and the README together. `{Anime}` follows the EN/JP language option and falls back to the other language. The extension is always added automatically. Templates that end in an audio extension are rejected.

## Conventions

- The UI, error messages and README are in **Italian**. Keep new user-facing strings in Italian.
- No duplicates: `download_song` raises `AlreadyDownloaded` (not an error) when the target filename exists, and `download_with_history` also skips a song already downloaded under another name (same `amqSongId`, file still on disk). Both front ends go through `download_with_history`, which records every outcome (`scaricato`/`saltato`/`non riuscito`) in a `DownloadHistory` JSON file. `reserve_output` still opens with `"xb"` and adds ` (n)` only as a race-condition fallback.
- Tests mock `post_api`/`urlopen`/`get_song`/`search_songs`/`fetch_page`. They never touch the real network.
