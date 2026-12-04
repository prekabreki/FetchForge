# FetchForge — YouTube Download + H.265 Convert Tool

Local Python/FastAPI web app, packaged as the `fetchforge` pip package. Downloads YouTube videos (single or playlist) via yt-dlp, then either converts to H.265/MP4 using NVENC (NVIDIA GPU) or extracts audio to WAV/MP3. Runs at `http://localhost:8765` (or the next free port up to 8784).

## Stack

- **Backend:** `fetchforge/server.py` — FastAPI app, middleware, routes and server lifecycle, all async. The download/encode plumbing lives in focused modules under `fetchforge/`: `jobs.py` (Job, admission, heartbeat, wake lock), `ytdlp.py` (tool resolution, argv, format selectors, output detection, completeness), `encode.py` (override validation, `calc_encode_params`, filter args, argv builders, `run_encode`), `items.py` (`fetch_item` / `process_item` / pipeline coordinator), `capabilities.py` (startup probes + report), `cookies.py` (Netscape validation + browser extraction), `sections.py` (time-range capture), `events.py` (SSE builders), `history.py` (history.json), `config.py` (paths, logging, power-off).
- **Frontend:** `fetchforge/index.html` — single-file, no build step, vanilla JS + SSE, served from `PKG_DIR`
- **CLI entry point:** `fetchforge/cli.py` (`main()`, wired as the `fetchforge` console script) runs `provision.ensure_ffmpeg()` preflight, then imports and calls `server.run_server()`. `fetchforge/__main__.py` calls the same `cli.main()` for `python -m fetchforge`.
- **Provisioning:** `fetchforge/provision.py` — on Windows, auto-downloads an NVENC-capable ffmpeg build into `%LOCALAPPDATA%\FetchForge\ffmpeg` on first run if none is found; on Linux, guides the user to install ffmpeg via the package manager (no auto-download — driver/distro-coupled); macOS has no NVENC and raises `ProvisionError` with guidance (download + audio-extract still work without ffmpeg's NVENC encoder).
- **Runtime paths:** `PKG_DIR = Path(__file__).parent` (installed package code + `index.html`, read-only) vs. `STATE_DIR = Path.cwd()` (writable: `downloads/`, `logs/`, `cookies.txt`, `history.json`) — runtime state always lands in whatever directory you launch `fetchforge` from, not next to the package.
- **Downloader:** yt-dlp — a regular pip dependency (`yt-dlp[default]`, pulled in by `pyproject.toml`), resolved lazily by `get_ytdlp_argv()`, which returns an **argv prefix**, not a path: bundled `yt-dlp.exe` next to `PKG_DIR` on Windows (optional manual override), else PATH, else the interpreter's `sys.prefix/{Scripts,bin}` console script, else `[sys.executable, "-m", "yt_dlp"]` when the module is importable. That last fallback is what makes `--user` and Windows Store Python installs work — pip drops their console scripts in a redirected dir that is on neither PATH nor `sys.prefix`.
- **Encoder:** ffmpeg + NVENC (`hevc_nvenc`) via subprocess, resolved lazily by `get_ffmpeg()`/`get_ffprobe()` → `_resolve_tool()` — bundled `_internal/*.exe` next to `PKG_DIR` on Windows (optional manual override; the auto-provisioned cache under `%LOCALAPPDATA%` is what's normally used instead), else PATH on Linux/macOS. `HAS_SCALE_CUDA` and `HAS_LIBPLACEBO` are probed once in `lifespan` at startup (never at import; present on the Windows gyan/BtbN build; absent on Fedora/Nobara ffmpeg → CPU-format fallback path). Being lazy (not module-level/eager) means importing `fetchforge.server` no longer requires ffmpeg to be present — only calling `get_ffmpeg()`/`get_ffprobe()` does.
- **Launch:** `pip install fetchforge` then the `fetchforge` command (or `python -m fetchforge`) is the primary flow. From a source clone, `launch.sh` (Linux/macOS) / `launch.bat` (Windows) bootstrap a `.venv` (created if absent, reused if present; `PYTHON` env-var override selects the interpreter used to *create* it), `pip install -e .` into it, then run `python -m fetchforge` from that venv — the server opens the browser itself once listening. The editable install is skipped only while the package is present and `pyproject.toml` is not newer than the `.venv/.fetchforge-installed` stamp the launcher touches after a successful install, so a dependency added to `pyproject.toml` triggers a reinstall on the next launch. On Windows, a `.venv` created from the Microsoft Store build of Python inherits that interpreter's `%LOCALAPPDATA%` filesystem virtualization, which matters because the NVENC-ffmpeg auto-provision cache also lives under `%LOCALAPPDATA%\FetchForge\ffmpeg`.

## File layout

```
FetchForge/                   # repo root
  pyproject.toml               # package metadata, deps, console-script entry point
  fetchforge/                  # the installed package
    __init__.py                 # __version__
    __main__.py                 # python -m fetchforge → cli.main()
    cli.py                      # fetchforge console entry point (ffmpeg preflight + run)
    provision.py                 # NVENC-ffmpeg detection / Windows auto-download
    server.py                    # FastAPI app, middleware, routes, server lifecycle
    config.py                    # PKG_DIR/STATE_DIR paths, runtime dirs, logging, power-off
    events.py                    # SSE event builders (_sse / _ev_* / sse_*)
    jobs.py                      # Job, single-job admission, heartbeat watchdog, wake lock
    ytdlp.py                     # yt-dlp tool resolution, argv, format selectors, completeness
    encode.py                    # override validation, calc_encode_params, ffmpeg argv, run_encode
    items.py                     # fetch_item / process_item / sequential + pipeline runners
    capabilities.py              # startup ffmpeg probes + /capabilities report
    cookies.py                   # Netscape validation, stale-cookie detection, browser extraction
    sections.py                  # time-range (section) capture helpers
    history.py                   # history.json persistence
    index.html                   # entire frontend
    fonts/                       # self-hosted webfonts (no CDN) + their OFL licences
      *.woff2                      # Outfit + JetBrains Mono, latin & latin-ext
      OFL-*.txt                    # SIL OFL 1.1, one per family
      SOURCES.txt                  # provenance, versions, subsetting rationale
    yt-dlp.exe                   # optional manual override binary (gitignored)
    _internal/                   # optional manual ffmpeg/ffprobe override (gitignored)
  launch.bat                   # source-clone entry point (Windows, visible console)
  launch-hidden.vbs             # source-clone entry point (Windows, no console — runs launch.bat hidden)
  launch.sh                    # source-clone entry point (Linux/macOS)
  docs/                        # plan/spec docs (superpowers workflow)
  tests/                       # unittest suite
  cookies.txt                  # optional, uploaded via UI (gitignored — sensitive; lives in STATE_DIR/cwd)
  history.json                 # last 50 downloaded URLs, auto-maintained (gitignored; STATE_DIR/cwd)
  downloads/
    converted/                   # final MP4s land here (gitignored; STATE_DIR/cwd)
  logs/                        # server.log, rotating (gitignored; STATE_DIR/cwd)
```

`yt-dlp.exe` and `_internal/` are optional manual overrides FetchForge looks for next to the installed package (`PKG_DIR`) — the normal pip-install path gets yt-dlp as a dependency and ffmpeg via auto-provisioning/package-manager instead, so most installs never have these.

Cache (raw MKVs from yt-dlp, deleted after encode):
- `E:/Cache/ytdlp` if E: exists, otherwise `C:/cache/ytdlp` on Windows; `$XDG_CACHE_HOME/fetchforge/ytdlp` (or `~/.cache/fetchforge/ytdlp`) on Linux/macOS; override with `FETCHFORGE_CACHE_DIR` (the legacy `BOP_CACHE_DIR` is still honored).

## Endpoints

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/` | Serves `fetchforge/index.html` |
| GET | `/fonts/{name}` | Serves one self-hosted woff2 from `PKG_DIR/fonts`. Exact-match allowlist (`FONT_FILES`, globbed once at import) rather than a `StaticFiles` mount, so nothing else in the package is reachable. Anything shipped here must also be listed in `pyproject.toml`'s `package-data` or it 404s from a pip install |
| GET | `/version` | Returns `APP_VERSION` |
| GET | `/capabilities` | Startup capability report (#47): resolved ffmpeg path, its reported version, the outcome of all three startup probes, and a prebuilt `warning` (`null` when all pass) that the header banner renders. Cached in `lifespan`; probes are never re-run |
| GET | `/heartbeat` | Keep-alive ping from the open tab; resets the idle watchdog. Returns `{ok, timeout}` |
| GET | `/ytdlp-version` | Returns yt-dlp version string |
| POST | `/update-ytdlp` | Updates yt-dlp via the mechanism matching the install: `pip install -U` when yt-dlp lives in this interpreter's env, the bundled exe's own `-U` on Windows, else a "use your package manager" message for a system binary |
| GET | `/check-cookies` | Returns `{exists, valid, cookies, youtube_cookies, reason?}` — parses cookies.txt and reports counts |
| DELETE | `/cookies` | Removes cookies.txt so downloads run cookie-free; returns `{status, existed}` |
| POST | `/upload-cookies` | Saves uploaded file as cookies.txt |
| POST | `/paste-cookies` | Validates pasted Netscape text, saves to cookies.txt, returns `{valid, cookies, youtube_cookies}` |
| POST | `/fetch-cookies` | Best-effort browser cookie import (#12). No body → scans installed Chromium-family browsers + all profiles + Firefox default, picks the source with the most YouTube cookies, saves it, resets the stale flag. Optional `browser`+`profile` form fields extract one specific source. Returns `{selected, candidates}` (per-candidate `error` on failure, never fatal) |
| GET | `/history` | Returns last 50 history entries |
| POST | `/history` | Saves a history entry (deduped by URL) |
| DELETE | `/history` | Clears all history |
| GET | `/video-info?url=` | Fetches title, duration, formats via yt-dlp. For a playlist also returns `entries` (`[{url, title, duration, index}]`) so the UI can offer a per-video checklist (#15). If yt-dlp's format fetch fails, both format lists come back empty with an `error` reason (#67); the UI logs it and clears any stale format picks |
| POST | `/download` | Main SSE stream — download + encode. Optional `section_start`/`section_end` (whole seconds) capture a time range of a single video (#76); batch items carry the same two keys |
| POST | `/convert-local` | SSE stream — encode local files |
| POST | `/probe-file` | ffprobe a local file, returns height + fps |
| POST | `/scan-folder` | Lists video files in a folder's top level (non-recursive: `Path.iterdir()`) |
| POST | `/cancel` | Terminates current ffmpeg + yt-dlp processes |
| POST | `/shutdown-now` | Runs `shutdown /s /t 0` (called by UI after countdown) |
| GET | `/browse-folder` | Opens tkinter folder picker (output dir) |
| GET | `/browse-source-folder` | Opens tkinter folder picker (source scan) |
| GET | `/browse-files` | Opens tkinter multi-file picker |

## How the job queue works (client-side)

The UI maintains a `dlQueue` array. Items are YouTube downloads or local encode jobs. `startDownload()` loops through the queue calling `runOneItem()` for each, then processes a `retryQueue` for items that failed (up to 3 rounds, 15s/30s/45s backoff). The server handles one item at a time via SSE — the queue is entirely a frontend concept.

Each queue item carries: `type` ("dl" or "local"), title, URL or file paths, format selections, `expected_size` in bytes (from YouTube metadata, used for smart skip).

## How the download flow works (per item)

### Step 1 — Items
`/download` always runs a list of items. The client expands playlists itself and sends an `items` JSON array (one object per video). A request with only `url` (old clients) is turned into a one-item list after a single `--flat-playlist -J` probe for its title/duration; if that probe says the URL is a playlist, the request is rejected with an `error` telling the caller to send `items` — the server never expands playlists.

Each item carries `url`, `title`, `duration`, `video_format`, `audio_format`, `expected_size`, `output_dir`, `tune_mode` and `section`. Job-level settings (`mode`, `audio_preset`, `convert`, `delete_cache`, encode overrides) are copied onto every item by `_make_download_item()`, so no path reads a request-level field directly.

### Step 2 — Process
`fetch_item(item, ...)` owns the yt-dlp argv, progress parsing, cache snapshot + `_newest_new_file` output detection, and the download-completeness checks for both modes. `process_item(item, path, ...)` owns video encode, audio extract and download-only, plus the single `delete_cache` deletion site. Two execution modes use those same two coroutines:

**Sequential (default):** a loop over `fetch_item` → `process_item`. Each item emits `item_done`/`item_failed`, and a failed item does not stop the remaining items.

**Pipeline mode** (`pipeline=true`, more than one item): Two concurrent asyncio workers sharing a `Queue(maxsize=1)`:
- `dl_worker` calls `fetch_item` sequentially, puts `(item, Path)` on `file_q`, sleeps 3–8s random between downloads. `fetch_item` uses `--concurrent-fragments 2` (not 4 — higher values trigger YouTube throttling on large streams).
- `enc_worker` calls `process_item`, deletes MKV, loops.
- `maxsize=1` — downloader stays at most 1 video ahead of encoder, prevents MKV pile-up.
- `abort = asyncio.Event()` — set on dl or enc failure. **A dl failure does NOT kill in-progress encodes.** enc_worker only checks for `None` sentinel to stop, never `abort` during encoding. A dl failure stops future downloads but lets the current encode finish and drains any already-queued MKV.
- enc_worker `finally` block drains `file_q` **without deleting** queued MKVs — they were fully downloaded and should be preserved.
- Both workers send SSE strings to `msg_q`; main generator drains `msg_q` and yields to SSE stream.
- Each worker sends `None` sentinel when done; main generator counts 2 Nones before finishing.

### Time-range capture (#76)
A single video (or a batch item) can carry a section `(start_s, end_s|None)`, parsed and validated server-side by `parse_section()` (whole seconds only — it reaches an argv).
yt-dlp fetches only that stretch with `section_ytdlp_args()`: `--download-sections "*S-E"` plus `--downloader-args ffmpeg_o:-copyts`.
That is a **stream copy**, so the clip starts at the keyframe at or before `S`, and `-copyts` keeps YouTube's own timeline in the file.
The encode step then cuts frame-exactly via `section_input_seek()` (`-ss S - file_start_time -t E-S` as *input* options, inserted before `-i` by the builders' `input_opts`).
`--force-keyframes-at-cuts` is deliberately **not** used: it re-encodes on the CPU (41 s for a 30 s 720p clip) and adds a lossy generation before NVENC, while our encode decodes every frame anyway.
Measured on a 4K60 HLS source: output exactly 30.000 s, first/last frames identical to the source at S and E.
Section downloads print `[download] Destination:` and no `[Merger]` line, so both paths capture Destination when a section is set.
The range is part of the `-o` template (`%(title)s_12m30s-18m00s.%(ext)s`, `section_suffix()`), so a clip never collides with, or is skip-matched against, the full video or another range; `_output_stem(stem, suffix)` keeps the suffix even past `sanitize()`'s 200-char cap.
Completeness of a ranged download is `_section_download_is_complete()`: the file's packet timestamps (`_media_time_span()`) must cover the range ±2 s.
Do **not** use ffprobe's format `duration` for that: on a Matroska/WebM file with a nonzero start it is the *end timestamp*, not the length.
The size-based checks (`expected_size` ratios) are skipped for ranged items — the full video's size says nothing about a clip.

### Pre-download skip check
Before downloading each item, `_predict_output_stem(title, suffix)` computes yt-dlp's exact `--restrict-filenames` output (via `yt_dlp.utils.sanitize_filename`, falling back to a regex approximation only when the package isn't importable — e.g. a Windows bundled `yt-dlp.exe`) then our `sanitize()`, and checks if the item's output (`<dest>/<stem>_h265.mp4`, or `<stem>.wav`/`.mp3` in audio mode) already exists and passes `_min_output_bytes()`. If complete, `fetch_item` emits `item_done` and returns None; it never deletes a cache file it did not download. Using yt-dlp's own sanitizer avoids the accent/emoji divergence that could wrongly skip a wanted video.

### `_download_is_complete(path, expected_bytes, expected_duration)` (async)
Decides whether a download that exited non-zero is actually complete. With a known size, file must be ≥85% of `expected_bytes`. With **no** size reported (live streams, premieres, age-restricted — `expected_size=0`), it does NOT trust existence+1MB (a truncated 50MB slice of a 4GB video would pass); instead it ffprobes the container duration and requires it to match the resolve-time `duration` within ±2s. If neither size nor duration is available, the file is treated as incomplete. Each item carries its own resolve-time `duration`.

## SSE event types

All events: `data: {JSON}\n\n`. **Every event is built by an `sse_*` helper** in `fetchforge/events.py` (`sse_log`, `sse_error`, `sse_phase`, `sse_progress`, `sse_done`, `sse_cancelled`, …) over a single `_sse()` that owns the wire format — never hand-roll a `data:` string. `sse_phase(header, filename="")` enforces the `header: filename` split contract.

| Type | Fields | Purpose |
|------|--------|---------|
| `phase` | `msg` | Operation label — split on `: ` in UI to get header + filename |
| `progress` | `pct, overall, speed, eta, size` | `pct` = per-file %, `overall` = job-level % |
| `video_start` | `current, total` | Start of each video — triggers overall bar |
| `dl_progress` | `pct, size, speed, eta, idx, total` | Download progress (pipeline mode) |
| `item_done` | `idx, total` | One item succeeded (or was skipped) |
| `item_failed` | `idx, total, msg` | One item failed; the job continues with the rest |
| `size_info` | `source_mb, output_mb, bloat_pct` | Emitted after each successful encode |
| `encode_params` | `cq, maxrate, preset, tune, pix_fmt` | The resolved encode plan for the current video; the UI builds the parameter pills from it (never from log text) |
| `log` | `msg` | Scrolling log line |
| `error` | `msg` | Shown in red |
| `cancelled` | `msg` | User hit Cancel — distinct from `error`; terminal, no retry |
| `done` | `msg` | Job complete |
| `shutdown` | `msg` | Client starts the visible 60s countdown |
| `cookie_warning` | `msg` | yt-dlp reported the loaded cookies were rotated/invalidated; server has dropped cookies for the rest of the run. UI shows the notice and marks the cookie badge stale |

## Encode parameters

### Tune modes

**`uhq` (Smart Auto ★):** Maximum quality archival. uhq manages B-frames and AQ internally — do NOT pass `-bf`, `-b_ref_mode`, `-spatial-aq`, `-temporal-aq` with uhq on SDK 12+ (causes `InitializeEncoder failed: invalid param (8)`). `_probe_nvenc_tune()` tests uhq at startup; falls back to `hq` automatically on old drivers. ~1.5× encode speed at 4K 60fps.

**`hq` (High Quality ⚡):** Fast mode for NLE editing. Explicit `-spatial-aq 1 -aq-strength 8 -temporal-aq 1` + `-bf 3 -b_ref_mode middle`. Source bitrate ceiling applied — output maxrate capped at source bitrate so files stay ≤ source size. ~4–6× encode speed. `-g <round(fps)>` gives a 1-second keyframe interval so long files scrub smoothly in Resolve (NVENC's default is 250 frames, ~4 s at 60 fps; measured). uhq keeps the default.

`effective_tune = "hq" if tune_mode == "hq" else _nvenc_tune`

### Key flags

**4K maxrate hard-capped at 20M**: 28M causes `InitializeEncoder failed: invalid param (8)`. The 60fps res_ceil multiplier (×1.40) only applies to sub-4K.

**`-rc vbr -cq N -b:v 0 -maxrate XM -bufsize 2XM`**: Proper VBR. Do NOT set non-zero `-b:v` with `-cq` — NVENC rejects it with uhq.

**Preset selection:**
- hq: p2 for all 60fps, p4 for 30fps
- uhq: p3 for 4K 60fps, p2 for sub-4K 60fps, p4 for 30fps (uhq rejects p2 at 4K)

**`-bf 3 -b_ref_mode middle -rc-lookahead 16`**: hq mode only. Lookahead 16 (not 32) for speed. `strict_gop` omitted.

### `calc_encode_params()` logic

1. CQ by resolution — uhq: 4K=22, 1440p=24, 1080p=26, 720p=28. hq: subtract 2 when auto.
2. Codec efficiency factor (VP9→0.80, H.264→0.55, AV1→0.92, HEVC→0.88).
3. `derived_mbps = source_bitrate_kbps × efficiency / 1000`
4. `bloom_cap = max(derived+1, derived×2)` — keyed off derived (expected output), NOT source.
5. `maxrate = min(bloom_cap, res_ceil)`; for 60fps: res_ceil × 1.40
6. hq only: `maxrate = max(min(maxrate, source_bitrate_mbps), res_min)` — source bitrate ceiling.

### Expected output sizes
VP9 4K 60fps source → H.265 NVENC: roughly equivalent efficiency for fast game content. 600MB source → 1GB output at matching quality is expected and correct.

### HDR / 10-bit
Auto-detected from `color_transfer` and `pix_fmt`. Output is `yuv420p10le` + `main10` if source is HDR or 10-bit. HDR metadata is passthrough only.

## Power management (keep-awake)

Ref-counted wake lock: `_keep_awake()` / `_allow_sleep()` (refcount to 0 releases). Cross-platform backend, identical interface: Windows re-asserts `SetThreadExecutionState` every 30s via `_awake_loop()` (`_ES_DISPLAY_REQUIRED` also prevents display sleep); Linux holds a `systemd-inhibit --what=idle:sleep` process for the encode's duration.

## Cancel

`POST /cancel` sets the sticky module-level `_cancel_requested` Event **and** terminates `current_process` (ffmpeg) and `current_dl_process` (yt-dlp). The flag is cleared at the start of every `/download` and `/convert-local` stream. Every download/encode loop (both pipeline workers and both sequential loops) polls `_cancel_requested` at the top of each iteration and inside the subprocess read loops, so a cancel stops the **whole** job — no next item, no retry — and the stream emits a `cancelled` event (not `error`). Client-side, `cancelJob()` also aborts the in-flight SSE fetch via an `AbortController`; an abort or a `cancelled` event is terminal-no-retry in `runOneItem`.

## Encode helper

The three former copies of the ffmpeg encode loop are unified: `build_video_ffmpeg_args(input, output, params, effective_tune, codec)` (pure, unit-testable) builds the `hevc_nvenc` argv, and `run_encode(args, *, duration_secs, idx, total, result)` is an async generator that runs ffmpeg, **drains stdout and stderr concurrently through one queue** (so stderr/log lines flush live during a long codec init, not only when stdout arrives), honours `_cancel_requested`, sets `current_process`, and writes the return code to `result["returncode"]`. Call sites forward its SSE strings (to `msg_q` in pipeline mode, `yield` otherwise).

## Security (localhost CSRF hardening)

The app binds to `127.0.0.1` but any page the user visits can still issue cross-origin requests. Defenses in `fetchforge/server.py`: CORS restricted to the two localhost origins; an `_origin_guard` http middleware rejects cross-origin `POST/PUT/PATCH/DELETE` (Origin header not in the allowlist → 403); `/docs`, `/redoc`, `/openapi.json` are disabled; every yt-dlp invocation validates the URL is `http(s)` and inserts a `--` end-of-options sentinel before the user URL (blocks `--exec=`-style argv injection / RCE); `/shutdown-now` additionally requires a per-launch `X-DLPR-Token` (generated at startup, injected into `index.html` via the `__DLPR_TOKEN__` placeholder, read from the `dlpr-token` meta tag by the UI).

## Shutdown sequence

UI shows a **visible** 60s countdown overlay (with a Cancel Shutdown button) after all queue items complete. If not cancelled, it calls `POST /shutdown-now` (with the `X-DLPR-Token` header) which runs the platform poweroff. The server-side SSE streams only emit the `shutdown` event — they never sleep+poweroff inline. All shutdown logic is client-driven.

## Launch modes & heartbeat auto-quit

All entry points end up at the same `server.run_server()`:
- `pip install fetchforge` → the `fetchforge` console script (`fetchforge/cli.py:main()`) — runs the ffmpeg preflight (`provision.ensure_ffmpeg()`) then calls `server.run_server()`. `python -m fetchforge` (`fetchforge/__main__.py`) does the same via `cli.main()`.
- `launch.bat` — source-clone Windows entry point; opens a visible console window, creates/reuses `.venv`, refusing any interpreter older than 3.12 (#135): an explicit `PYTHON` is checked but never replaced; otherwise `python`, then `py -3` (resolved to its python.exe). A reused `.venv` older than 3.12 stops with its path to delete. `.gitattributes` pins `*.bat`/`*.vbs` to CRLF, since cmd can miss labels in an LF-only batch file. Then `pip install -e .` into it (re-run whenever `pyproject.toml` is newer than the `.venv\.fetchforge-installed` stamp written after a successful install), then runs `python -m fetchforge` from that venv; stop the server with Ctrl+C / close the window.
- `launch-hidden.vbs` — runs `launch.bat` with a hidden window (`WScript.Shell.Run "cmd /c launch.bat", 0, False`). Python still owns a (hidden) console, so ffmpeg/yt-dlp inherit it and never flash their own windows — no `fetchforge/server.py` changes needed.
- `launch.sh` — source-clone Linux/macOS entry point: creates/reuses `.venv`, `pip install -e .` (re-run whenever `pyproject.toml` is newer than the `.venv/.fetchforge-installed` stamp written after a successful install), `python -m fetchforge`.

Because the hidden launcher has no console to close, the server **self-exits when the browser tab goes away**. The page pings `GET /heartbeat` every 5s; `_heartbeat_watchdog()` (started in `lifespan`, runs every 5s) exits via `_uvicorn_server.should_exit = True` once no ping has arrived for `_HEARTBEAT_TIMEOUT` (30s). `_last_heartbeat` is initialized at launch, so the server also quits ~30s after start if no tab ever connects. The grace window (vs firing on tab-close directly) tolerates page refreshes and keeps the server up while any tab is open. `run_server()` builds an explicit `uvicorn.Server` (not `uvicorn.run`) so the watchdog can flip `should_exit`; it also opens the browser itself (1.5s delayed, via `threading.Timer`) so launchers/CLI don't need to. This is unrelated to `/shutdown-now` (which powers off the whole PC).

**Port selection.** `run_server()` walks `_candidate_ports()` (`DEFAULT_PORT` 8765 through 8784) and binds each one itself via `_bind_listen_socket()` *before* uvicorn starts. It then hands uvicorn the bound socket (`Server.run(sockets=[sock])`). A port whose holder answers `GET /version` like a FetchForge is reused: the launch opens a tab on it and exits 0. Any other holder is skipped, so a second launch walks the same order and finds an instance that fell back to a later port. `_set_port()` rewrites `PORT`/`APP_URL` and mutates `ALLOWED_ORIGINS` **in place**, because `CORSMiddleware` keeps a reference to that list object. The frontend uses `API = location.origin`, so it follows the port. If all 20 ports are foreign, startup exits 1 without opening a browser. The Windows socket uses `SO_EXCLUSIVEADDRUSE`, because Windows `SO_REUSEADDR` would allow binding over a live listener.

## yt-dlp setup

- Node.js (yt-dlp JS runtime): `_resolve_node_args()` finds `node` on PATH, falling back to `C:\Program Files\nodejs\node.exe` on Windows; omitted if not found.
- **Cookies are a fallback, never the first try (#145).** yt-dlp drops every client that cannot take cookies when given `--cookies`, including `visionos`, the only one serving YouTube's high-bitrate HLS formats (e.g. 617 at ~2× the bitrate of 303). So every yt-dlp call (`ytdlp._run_probe()` for `/video-info` and `_get_formats`, the attempt loop in `fetch_item`) runs cookie-free first and retries once with cookies only when an `ERROR:` line matches `_COOKIE_WALL_MARKERS` (sign in / age / members-only / private). Premium-only formats are therefore not offered automatically.
- Cookies: optional `cookies.txt` in `STATE_DIR` (the cwd `fetchforge` was launched from), supplied via UI either by file upload or by pasting Netscape-format text into card #01. The paste field captures clipboard via an `onpaste` handler into a JS variable (`_pendingCookies`) and shows a `••• captured N line(s)` placeholder — the raw text is never rendered. Backend `_validate_cookies_text()` parses the Netscape format, counts entries, and reports YouTube-domain cookie counts. `/check-cookies` also returns these stats so card #01 always reflects current validity. A **Clear cookies** button (card #01, `DELETE /cookies`) removes cookies.txt for a cookie-free run. An **Attempt to fetch cookies** button (card #01, `POST /fetch-cookies`, #12) reads cookies straight from installed browsers via `yt_dlp.cookies.extract_cookies_from_browser`: `_browser_roots()`/`_firefox_root()` locate the per-OS data dirs, `_chromium_profiles()` reads each Chromium root's `Local State` → `profile.info_cache` to enumerate profiles with their display names, `_scan_all_browser_cookies()` extracts+counts each (keeping the jar so the winner isn't re-extracted), and the richest YouTube source is saved via `_save_jar()`. Blocking work runs in `asyncio.to_thread`; per-candidate failures (locked keyring/DB, absent browser) are caught. The UI lists ranked sources and lets the user switch to a specific `browser`+`profile`. **Stale-cookie auto-drop:** if yt-dlp reports the loaded cookies were rotated/invalidated mid-run (`_maybe_flag_stale_cookies()` matches "no longer valid" / "have likely been rotated"), the server sets a run-scoped `_cookies_disabled` flag so `cookie_args()` drops `--cookies` for every subsequent video immediately (rescues an in-flight playlist), emits a `cookie_warning` SSE event, and resets the flag when fresh cookies are uploaded/pasted — dead cookies are worse than none for public content.
- Format selection: user picks video + audio format IDs from `/video-info`, passed as `videoId+audioId`
- Always downloads with `--merge-output-format mkv`, then ffmpeg re-encodes to MP4
- `--concurrent-fragments 2` — keep at 2; 4 triggered YouTube throttling on large (7+ GiB) streams
- `--retries 25 --fragment-retries 25`

## UI layout (6 cards)

1. **01 — yt-dlp** — version check + update button
2. **02 — Authentication** — upload cookies.txt
3. **03 — Video URL** — URL input, fetch info, format selection, history panel, add-to-queue. A resolved playlist renders a per-video checklist (`_playlistEntries`, all checked, select all/none/invert — #15); `addToQueue()` expands the checked entries into individual queue items with `video_format=""` so each takes the highest-available stream (#13) via batch/single mode. Single videos get optional **From / To** fields (`#section-start`/`#section-end`, `SS`/`MM:SS`/`H:MM:SS`, hidden for playlists — #76); `readSectionFields()` validates against the fetched duration, and the queue dedupes on URL **plus** range, so two clips of one video are two jobs
4. **04 — Conversion** — presets, advanced CQ/maxrate, pipeline/download-only/shutdown toggles, output dir
5. **05 — Local Conversion** — browse files / browse folder / scan folder, file list, add to queue
6. **06 — Progress** — overall job bar, per-video encode bar, phase label + filename, stats row, DL status row, size/bloat row, log box

## UI presets

- **Smart Auto ★** — CQ auto, `uhq` tune, ~1.5× speed
- **High Quality ⚡** — CQ auto (−2 boost), `hq` tune, 4–6× speed, capped at source bitrate

Advanced panel: manual CQ override + maxrate ceiling override.

## Audio extraction mode

The Conversion card has a Video / Audio mode toggle. In Audio mode the H.265 preset cards are replaced by:

- **WAV** — `pcm_s16le`, preserves source sample rate. Auto-selected when best source audio ≥ 160 kbps.
- **MP3 320** — `libmp3lame -b:a 320k` CBR. Auto-selected when best source audio < 160 kbps.

Auto-selection runs from `autoSelectAudioPreset()` in `fetchforge/index.html`, keyed off the `abr` field of the audio formats returned by `/video-info`.

In audio mode:
- The video format dropdown in the Video URL card is hidden (only audio_format is needed).
- Pipeline mode and download-only / convert toggles are hidden — audio extraction always runs after download and is fast enough that pipelining adds no value.
- yt-dlp downloads only the selected audio format; no merge to MKV. Output filename is detected from `[download] Destination:` instead of `[Merger]`.
- ffmpeg uses `-vn` and either `pcm_s16le` (WAV) or `libmp3lame -b:a 320k` (MP3). Output named `<stem>.wav` / `<stem>.mp3` (no `_h265` suffix).
- The `expected_size` skip-ratio (30%) does not apply — WAV size is unrelated to source bytes. Existence + 1 MB floor is used instead.
- `mode=audio` and `audio_preset=wav|mp3` are passed as form fields on `/download` and `/convert-local`.

## Local dev & testing

- **Python test suite:** `.venv/bin/python -m unittest discover -s tests -v` (stdlib unittest, no extra deps; needs the venv + ffmpeg/ffprobe on PATH). `tests/conftest.py` inserts the repo root onto `sys.path` so `from fetchforge import server` resolves whether or not the package is pip-installed. Covers pure fns (URL/stem/`calc_encode_params`), `build_video_ffmpeg_args`, SSE builder byte-identity, `run_encode` + `_download_is_complete` against real CPU ffmpeg, history concurrency, CLI preflight ordering, provisioning, and the pipeline deadlock-freedom simulation. ffmpeg-dependent tests self-skip if ffmpeg is absent.
- **Frontend test suite (#42):** `npm --prefix tests/frontend test` — jsdom, node's built-in `node:test` runner, headless, no network, no GPU, ~6s. One-time setup: `npm --prefix tests/frontend ci`. The **only** dependency is `jsdom` (dev-only, in `tests/frontend/package.json`); `pyproject.toml` has `packages = ["fetchforge"]` so nothing under `tests/` ever reaches the wheel. Independent of the Python suite — `unittest discover -s tests` ignores `tests/frontend` (no `__init__.py`, no `test*.py`).
  - `tests/frontend/harness.mjs` loads the **real** `fetchforge/index.html` under jsdom with `runScripts:'dangerously'`, so tests drive the app's own functions against the app's own DOM. Per `.memories/local-testing-gotchas.md`: canvas `getContext` is stubbed with a self-returning callable Proxy (`SparkChart` builds two at load), `TextDecoder`/`TextEncoder` are injected, and `fetch` is a stub whose unrouted requests never resolve. **Do not extract-and-`eval` the `<script>`** — `dlQueue`/`_queueProgress`/`currentTuneMode` are script-scope `let`s and an eval'd copy silently diverges from the app's.
  - Rule for writing tests here: reach the app only through real events, real DOM values, or stubbed responses (`fetchStub.json` / `fetchStub.sse` + `nextStream`), and observe results in the DOM or in the decoded request body. Never poke page globals — a harness that does looks green while testing its own state. Select elements by id / class / `data-*`, never by glyph or label text; the icon set changes independently.
  - `npm --prefix tests/frontend run test:mutations` — self-check that the suite is load-bearing. It writes deliberately-broken copies of `index.html` to `tests/frontend/.tmp/` (never touching the real file) and requires the named tests to fail against each. Add a mutation whenever you add a guard worth keeping. If an anchor stops matching, the check fails loudly rather than passing on nothing.
- `python3 -m py_compile fetchforge/*.py` — fast syntax check after edits.
- `.venv/bin/python -c "from fetchforge import server; ..."` — import to unit-test pure funcs/helpers. **Use `.venv/bin/python`, not system python3** — yt-dlp is pip-installed in the venv (so `yt_dlp` is importable, and `_resolve_tool` finds it). Since tool resolution is now lazy, importing `server` no longer eagerly probes ffmpeg — only calling `get_ffmpeg()` (or startup's `HAS_SCALE_CUDA` probe / `run_server()`) does; ffmpeg still needs to be on PATH before exercising those.
- `build_video_ffmpeg_args` / `run_encode` are testable with a **CPU** ffmpeg encode (no NVENC/GPU): make a clip with `ffmpeg -f lavfi -i testsrc=d=5 clip.mkv`, encode with `libx264 ... -progress pipe:1`, pass those args to `run_encode`.
- The pipeline workers are **deadlock-prone**: validate any change to the dl/enc queue coordination with a small async simulation of the primitives (`file_q` maxsize=1, `abort`/`enc_gone`/`_cancel_requested`, sentinels) before shipping.
- Live smoke test: `fetchforge` (or `.venv/bin/python -m fetchforge`), curl `http://127.0.0.1:8765`. **NEVER send a valid `X-DLPR-Token` to `POST /shutdown-now` when testing — it powers off the machine.** Test only the 403 (no/invalid token) path.

Gotchas: this box runs **Linux** (the audit + much of this doc is Windows-flavored; the code was ported). `cookies.txt`, `history.json`, `logs/`, `downloads/` are gitignored and live in `STATE_DIR` (the cwd you launch from) — stage explicit paths (`git add fetchforge/server.py`), never `git add -A`; hitting `/history` etc. during tests pollutes the real `history.json`. `main` has no branch protection (checked 2026-10-10; the old `master` gate is gone), so pushes land directly; `Closes #N` in commits auto-closes issues on merge.

## Key Python gotcha

Obsolete under `requires-python = ">=3.12"`: Python 3.12+ allows backslashes inside f-string expressions.

## Versioning

`fetchforge.__version__` in `fetchforge/__init__.py` (currently `"2.3.1"`), imported into `fetchforge/config.py` as `APP_VERSION` and re-exported by `fetchforge/server.py` and surfaced by `pyproject.toml`'s `dynamic = ["version"]` (`attr = "fetchforge.__version__"`) so the pip package version and the running app agree. Bump on every deploy. Displayed in the header as `v 2.3.1` with a green dot fetched from `GET /version` — confirms both HTML and server are fresh after a restart.

<!-- init-workspace:start -->
## Task tracking & work environment

This repo tracks work with **GitHub Issues + the `gh` CLI**, and keeps durable project
knowledge in **`.memories/`** (grep-friendly markdown). This section is managed by the
`init-workspace` skill -- edit between the sentinels, or re-run the skill to refresh it.
Codebase/architecture docs belong elsewhere in AGENTS.md (run `/init` for those).

### Issues

```bash
gh issue list --state open                       # all open
gh issue list --state open --assignee @me        # your in-progress work
python tools/issue-ready.py                        # ready: open, unclaimed, unblocked, not held
gh issue view <N> --json state,title,body,comments
gh issue edit <N> --add-assignee @me              # claim (assignment is the lock)
gh issue edit <N> --add-label deferred            # park: real backlog, not actionable yet
gh issue close <N> --comment "<reason>"
```

- **Creating issues:** use the `gh-issues-writing` skill. Every issue carries testable
  acceptance criteria and a `How to verify` command that has actually been run, and the
  body goes in via `--body-file`, never inline `--body`. Never pass `--assignee` at
  creation: assignment is the claim, so it hides the issue from the ready view.
- **Not for human follow-ups.** "Ask X", "confirm with Y", "decide Z" go in the reply or
  the handoff, never into an issue.
- **Labels:** `P0`-`P4` priority; `bug`/`task`/`chore`/`epic`/`feature` type; `in-progress`
  and `deferred` status flags. Use only labels the repo has; never invent one.
- **Dependencies:** one marker per line, opening the line, no colon: `Blocked by #12, #15`
  / `Blocks #20`. A mid-sentence mention is deliberately ignored. `issue-ready.py` hides
  anything blocked by an open issue.
- **`deferred`** parks work that is real but *not actionable yet* -- data-gated, or waiting on an
  open design call. Carry the reason and a "revisit when ..." line in the body. A `deferred`
  issue still **blocks** its dependents. If the repo is foreman-onboarded, `needs-human`
  and `needs-replan` hold an issue the same way, and an `in-progress` label counts as a claim.
- Use `gh` for task tracking -- not TodoWrite or markdown TODO lists.

### Memories (`.memories/`)

Durable, grep-friendly project knowledge -- one fact per file, committed and shared.

- Each memory is `.memories/<kebab-key>.md`, opening with YAML frontmatter: `description:`
  (one line, required -- feeds the index) and `type:` (optional, free-form).
- `.memories/README.md` is an **auto-generated index** -- never hand-edit it. Add or change
  a memory, then commit: the pre-commit hook runs `tools/memory-index.py` and stages the
  refreshed index. Run it by hand any time.
- Save a memory **when the fact is learned**, not at wrap-up: one that cost real effort and
  isn't obvious from the code or git history. One fact, one file. Link related memories
  with `[[other-key]]`.
- `.memories/` is for facts about **this repo**. A cross-machine fact (a tool or CLI gotcha,
  an environment quirk, a workflow) goes to the synced `vibe-skills` `global-memory/` store.

### Sessions

Start with `/letsgo`, which orients against live issue state rather than the last
session's notes. End with `/call-it`, which files follow-ups, saves memories, and pushes.
Without those skills, the minimum is:

1. Every unfinished thread ends with an issue number or a one-line reason it has none.
2. Run quality gates if code changed (tests, linters, build).
3. Close finished issues; un-claim what you did not finish.
4. `git pull --rebase` then `git push`; confirm `git status` is clean. Work is not done
   until the push succeeds.
<!-- init-workspace:end -->

<!-- foreman:start (managed by foreman-init — edits inside will be overwritten) -->
## Foreman pipeline

This repo is onboarded to the foreman two-tier pipeline: Opus (CC) plans,
reviews diffs, and merges; DeepSeek executors execute promoted issues in
background sessions. GitHub labels are the bus. Config: `.foreman.local`
(gitignored). Full rules of engagement: `REFERENCE.md` in the petur-skills
plugin's `foreman-init` skill (locate via the plugin, not a saved path).

- **Labels:** `scoped` → (human promotes) → `ready-for-agent` → `in-progress`
  → PR → merged, or `needs-replan` (+ sticky `bounced`) / `needs-human`
  (intent questions only).
- **Skills:** `gh-issues-writing` (scope), `foreman-dispatch` (launch wave +
  open the wave monitor), `foreman-status` (review REAL diffs, merge, bounce,
  escalate, report).
- **Wave monitor:** dispatch opens a read-only local dashboard
  (`foreman_view.py`, ships with the dispatch skill) at `http://127.0.0.1:8377/`
  showing per-executor liveness, log tails, and PR state. It has no merge/kill
  authority and holds no state — reconciliation is still `foreman-status`.
- **Session-open habit:** if a wave was dispatched last session, run
  `foreman-status` before anything else.
- **Rules that never bend:** executors never merge; Opus never merges without
  reading the diff; danger-zone PRs require independent verification; hand-
  fixing an executor PR is scope creep — bounce it instead. The human gates on
  intent (issue promotion) and drift (the status report), never on code.
- **Branches/dirs:** executor branches are `foreman/issue-<N>`, worktrees under
  `.foreman-worktrees/`, per-issue artifacts at repo root as
  `foreman-issue-<N>.{log,pid,meta}` — all local-excluded, never commit them.
<!-- foreman:end -->

This project tracks work as **GitHub Issues** (see the task-tracking section above).
Run `python tools/issue-ready.py` to see ready work, and `gh issue list` for the full set.
Knowledge that should persist across sessions goes in `.memories/` (one fact per file; the
pre-commit hook keeps `.memories/README.md` indexed).

## Project Layout

FetchForge is packaged as the `fetchforge` pip package (`pyproject.toml`) — there is no
root-level `server.py` or `index.html` to edit. Application code and `index.html` live under
`fetchforge/`: backend `fetchforge/server.py` (app/middleware/routes) plus its focused
modules (`jobs.py`, `ytdlp.py`, `encode.py`, `items.py`, `capabilities.py`, `cookies.py`,
`sections.py`, `events.py`, `history.py`, `config.py`), CLI entry point `fetchforge/cli.py` (the
`fetchforge` console script; also runnable as `python -m fetchforge` via
`fetchforge/__main__.py`), and first-run ffmpeg provisioning in `fetchforge/provision.py`.
Runtime state (`downloads/`, `logs/`, `cookies.txt`, `history.json`) is written to whatever
directory `fetchforge` is launched from (`STATE_DIR = Path.cwd()`), not the package
directory (`PKG_DIR`) — don't confuse the two when tracing a file path. Test suite:
`.venv/bin/python -m unittest discover -s tests -v`.

## Quick Reference

```bash
python tools/issue-ready.py        # Ready work (open issues, dependencies satisfied)
gh issue list                      # All open issues
gh issue view <n>                  # View an issue
gh issue create --label bug,P1     # File a new issue
gh issue edit <n> --add-label in-progress   # Claim / mark in progress
gh issue close <n>                 # Complete work
```

## Non-Interactive Shell Commands

**ALWAYS use non-interactive flags** with file operations to avoid hanging on confirmation prompts.

Shell commands like `cp`, `mv`, and `rm` may be aliased to include `-i` (interactive) mode on some systems, causing the agent to hang indefinitely waiting for y/n input.

**Use these forms instead:**
```bash
# Force overwrite without prompting
cp -f source dest           # NOT: cp source dest
mv -f source dest           # NOT: mv source dest
rm -f file                  # NOT: rm file

# For recursive operations
rm -rf directory            # NOT: rm -r directory
cp -rf source dest          # NOT: cp -r source dest
```

**Other commands that may prompt:**
- `scp` - use `-o BatchMode=yes` for non-interactive
- `ssh` - use `-o BatchMode=yes` to fail instead of prompting
- `apt-get` - use `-y` flag
- `brew` - use `HOMEBREW_NO_AUTO_UPDATE=1` env var
