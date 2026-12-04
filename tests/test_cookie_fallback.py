"""Cookies are a fallback, never the first try (#145).

yt-dlp drops every client that does not support cookies when it is given
--cookies, including `visionos`, the only one serving YouTube's high-bitrate HLS
formats. So each yt-dlp call runs cookie-free first and retries with cookies only
when an ERROR line says YouTube wants a signed-in viewer."""
import asyncio
import inspect
import json
import shutil
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

from fetchforge import config, cookies, jobs, server, ytdlp

# A stand-in yt-dlp. It logs every argv. With cfg["wall"], it refuses any call
# that has no --cookies, the way YouTube refuses an age-gated video.
_FAKE_YTDLP = textwrap.dedent('''
    import json, sys
    from pathlib import Path
    argv = sys.argv[1:]
    here = Path(sys.argv[0])
    Path(str(here) + ".calls").open("a").write(json.dumps(argv) + "\\n")
    cfg = json.loads(Path(str(here) + ".cfg").read_text())
    if cfg.get("error"):
        sys.stderr.write(cfg["error"] + "\\n"); print(cfg["error"], flush=True); sys.exit(1)
    if cfg.get("dl_error") and "--paths" in argv:
        print(cfg["dl_error"], flush=True); sys.exit(1)
    if cfg.get("wall") and "--cookies" not in argv:
        msg = "ERROR: [youtube] abc: Sign in to confirm your age. Use --cookies-from-browser or --cookies"
        sys.stderr.write(msg + "\\n"); print(msg, flush=True); sys.exit(1)
    if "-J" in argv:
        print(json.dumps({"title": "Clip", "duration": 60, "formats": [
            {"format_id": "617", "ext": "mp4", "vcodec": "vp9", "acodec": "none", "height": 1080},
            {"format_id": "251", "ext": "webm", "vcodec": "none", "acodec": "opus", "abr": 128},
        ]}), flush=True)
        sys.exit(0)
    target = Path(argv[argv.index("--paths") + 1]) / "Clip.mkv"
    target.write_bytes(b"x" * 4096)
    print('[Merger] Merging formats into "' + str(target) + '"', flush=True)
    sys.exit(0)
''')


class HitCookieWallTest(unittest.TestCase):
    def test_error_lines_that_want_a_signed_in_viewer(self):
        for line in (
            "ERROR: [youtube] abc: Sign in to confirm your age. This video may be inappropriate for some users.",
            "ERROR: [youtube] abc: Sign in to confirm you’re not a bot. Use --cookies-from-browser or --cookies",
            "ERROR: [youtube] abc: Join this channel to get access to members-only content like this video",
            "ERROR: [youtube] abc: Private video. Sign in if you've been granted access to this video",
        ):
            self.assertTrue(ytdlp._hit_cookie_wall(line), line)

    def test_other_errors_and_non_error_lines_do_not_count(self):
        for line in (
            "ERROR: [youtube] abc: Video unavailable",
            "ERROR: [youtube] abc: HTTP Error 403: Forbidden",
            "WARNING: [youtube] Sign in to see more formats",
            "[download] Destination: How_to_sign_in_to_Gmail.f617.mp4",
            "",
        ):
            self.assertFalse(ytdlp._hit_cookie_wall(line), line)


class _FakeYtdlpCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.fake = self.tmp / "fake_ytdlp.py"
        self.fake.write_text(_FAKE_YTDLP)
        self.cookie_file = self.tmp / "cookies.txt"
        self.cache = self.tmp / "cache"
        self.cache.mkdir()
        (self.tmp / "out").mkdir()
        (self.tmp / "logs").mkdir()
        for p in [
            mock.patch.object(ytdlp, "get_ytdlp_argv", lambda: [sys.executable, str(self.fake)]),
            mock.patch.object(ytdlp, "NODE_ARGS", []),
            mock.patch.object(config, "COOKIES_PATH", self.cookie_file),
            mock.patch.object(config, "CACHE_DIR", self.cache),
            mock.patch.object(config, "LOGS_DIR", self.tmp / "logs"),
            mock.patch.object(cookies, "_cookies_disabled", False),
            mock.patch.object(jobs, "_keep_awake", lambda: None),
            mock.patch.object(jobs, "_allow_sleep", lambda: None),
        ]:
            p.start()
            self.addCleanup(p.stop)

    def _configure(self, cookies_loaded, **cfg):
        if cookies_loaded:
            self.cookie_file.write_text("# Netscape HTTP Cookie File\n")
        Path(str(self.fake) + ".cfg").write_text(json.dumps(cfg))

    def _calls(self):
        path = Path(str(self.fake) + ".calls")
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text().splitlines()]

    def _cookie_flags(self):
        return ["--cookies" in argv for argv in self._calls()]


class GetFormatsCookieFallbackTest(_FakeYtdlpCase):
    async def test_public_video_with_cookies_loaded_is_fetched_cookie_free(self):
        self._configure(cookies_loaded=True)
        out = await ytdlp._get_formats("https://www.youtube.com/watch?v=abc")
        self.assertEqual([f["id"] for f in out["video_formats"]], ["617"])
        self.assertEqual(self._cookie_flags(), [False])

    async def test_cookie_wall_retries_once_with_cookies(self):
        self._configure(cookies_loaded=True, wall=True)
        out = await ytdlp._get_formats("https://www.youtube.com/watch?v=abc")
        self.assertNotIn("error", out)
        self.assertEqual([f["id"] for f in out["video_formats"]], ["617"])
        self.assertEqual(self._cookie_flags(), [False, True])
        # The URL still sits after the -- sentinel on the cookie attempt.
        retry = self._calls()[1]
        self.assertEqual(retry[-2:], ["--", "https://www.youtube.com/watch?v=abc"])

    async def test_cookie_wall_without_cookies_loaded_fails_after_one_call(self):
        self._configure(cookies_loaded=False, wall=True)
        out = await ytdlp._get_formats("https://www.youtube.com/watch?v=abc")
        self.assertIn("Sign in to confirm your age", out["error"])
        self.assertEqual(self._cookie_flags(), [False])

    async def test_other_failure_is_not_retried_with_cookies(self):
        self._configure(cookies_loaded=True, error="ERROR: [youtube] abc: Video unavailable")
        out = await ytdlp._get_formats("https://www.youtube.com/watch?v=abc")
        self.assertEqual(out["error"], "[youtube] abc: Video unavailable")
        self.assertEqual(self._cookie_flags(), [False])

    async def test_video_info_probe_also_goes_cookie_free_first(self):
        self._configure(cookies_loaded=True)
        resp = await server.video_info("https://www.youtube.com/watch?v=abc")
        self.assertNotIsInstance(resp, server.JSONResponse)
        # flat-playlist probe + format probe, both without cookies.
        self.assertEqual(self._cookie_flags(), [False, False])


class DownloadCookieFallbackTest(_FakeYtdlpCase):
    async def _run(self):
        kw = {}
        for name, prm in inspect.signature(server.download).parameters.items():
            kw[name] = getattr(prm.default, "default", prm.default)
        kw.update(url="https://www.youtube.com/watch?v=abc", video_format="617",
                  audio_format="251", convert="false", output_dir=str(self.tmp / "out"))
        resp = await server.download(**kw)
        events = []
        async for chunk in resp.body_iterator:
            chunk = chunk.decode() if isinstance(chunk, bytes) else chunk
            if chunk.startswith("data: "):
                events.append(json.loads(chunk[6:]))
        return events

    def _download_cookie_flags(self):
        return ["--cookies" in argv for argv in self._calls() if "--paths" in argv]

    async def test_public_download_with_cookies_loaded_runs_cookie_free(self):
        self._configure(cookies_loaded=True)
        events = await self._run()
        self.assertEqual(events[-1]["type"], "done", events)
        self.assertEqual(self._download_cookie_flags(), [False])

    async def test_download_behind_a_cookie_wall_retries_with_cookies(self):
        self._configure(cookies_loaded=True, wall=True)
        events = await self._run()
        self.assertEqual(events[-1]["type"], "done",
                         [e.get("msg") for e in events if e["type"] in ("error", "log")])
        self.assertEqual(self._download_cookie_flags(), [False, True])
        logs = [e["msg"] for e in events if e["type"] == "log"]
        self.assertTrue(any("retrying with cookies" in m for m in logs), logs)

    async def test_download_failure_that_is_not_a_wall_is_not_retried(self):
        self._configure(cookies_loaded=True, dl_error="ERROR: [youtube] abc: HTTP Error 403: Forbidden")
        events = await self._run()
        self.assertIn("error", [e["type"] for e in events])
        self.assertEqual(self._download_cookie_flags(), [False])


if __name__ == "__main__":
    unittest.main()
