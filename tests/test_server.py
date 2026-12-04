"""Pure-function + builder unit tests. No subprocess/ffmpeg needed.
Run: .venv/bin/python -m unittest discover -s tests -v
(Use the venv python — server.py resolves yt-dlp/ffmpeg at import time.)"""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fetchforge import config, events, ytdlp, encode, capabilities, cookies
from yt_dlp.utils import sanitize_filename


class TestStaleCookieDetection(unittest.TestCase):
    """Issue #9: yt-dlp's rotated-cookie warning must flip cookies off for the run."""

    def setUp(self):
        cookies._cookies_disabled = False

    def tearDown(self):
        cookies._cookies_disabled = False

    def test_flags_and_drops_cookies_on_rotation_warning(self):
        with tempfile.TemporaryDirectory() as d:
            ck = Path(d) / "cookies.txt"
            ck.write_text("x")
            with mock.patch.object(config, "COOKIES_PATH", ck):
                self.assertEqual(cookies.cookie_args(), ["--cookies", str(ck)])
                line = ("WARNING: [youtube] The provided YouTube account cookies are "
                        "no longer valid. They have likely been rotated in the browser.")
                msg = cookies._maybe_flag_stale_cookies(line)
                self.assertIsNotNone(msg)
                self.assertTrue(cookies._cookies_disabled)
                self.assertEqual(cookies.cookie_args(), [])            # dropped for the run
                self.assertIsNone(cookies._maybe_flag_stale_cookies(line))  # one-shot

    def test_benign_line_does_not_flag(self):
        with tempfile.TemporaryDirectory() as d:
            ck = Path(d) / "cookies.txt"
            ck.write_text("x")
            with mock.patch.object(config, "COOKIES_PATH", ck):
                self.assertIsNone(cookies._maybe_flag_stale_cookies("[download]  50% of 10MiB"))
                self.assertFalse(cookies._cookies_disabled)

    def test_no_flag_when_no_cookies_loaded(self):
        with tempfile.TemporaryDirectory() as d:
            ck = Path(d) / "cookies.txt"   # never created
            with mock.patch.object(config, "COOKIES_PATH", ck):
                self.assertIsNone(cookies._maybe_flag_stale_cookies("cookies are no longer valid"))
                self.assertFalse(cookies._cookies_disabled)

    def test_sse_cookie_warning_shape(self):
        s = events.sse_cookie_warning("hi")
        self.assertTrue(s.startswith("data: ") and s.endswith("\n\n"))
        self.assertEqual(json.loads(s[6:].strip()), {"type": "cookie_warning", "msg": "hi"})


class TestVideoFormatSelector(unittest.TestCase):
    """Issue #13: playlists (mixed 720p/1080p) take highest available; a single
    video / batch item honors the pick but never hard-fails."""

    def test_playlist_takes_highest(self):
        self.assertEqual(ytdlp._video_format_selector("298", "140", prefer_picked=False),
                         "bv*+ba/b")

    def test_single_honors_pick_with_fallback(self):
        self.assertEqual(ytdlp._video_format_selector("298", "140", prefer_picked=True),
                         "298+140/bv*+ba/b")

    def test_falls_back_to_highest_when_pick_missing(self):
        self.assertEqual(ytdlp._video_format_selector("", "", prefer_picked=True),
                         "bv*+ba/b")


class TestAudioFormatSelector(unittest.TestCase):
    """The audio twin of the above. A bare itag hard-failed every video that
    lacked it -- a `140-drc` pick read from a playlist's first entry failed a
    110-item audio queue in four seconds each, because the `-drc` variants are
    absent on most videos."""

    def test_pick_is_honoured_with_a_fallback(self):
        self.assertEqual(ytdlp._audio_format_selector("140-drc"), "140-drc/ba/b")

    def test_no_pick_falls_back_to_best_audio(self):
        self.assertEqual(ytdlp._audio_format_selector(""), "ba/b")

    def test_selector_is_never_a_bare_itag(self):
        """The regression itself: whatever we emit must carry a fallback, or a
        video missing the itag dies on 'Requested format is not available'."""
        for pick in ("140", "140-drc", "251", ""):
            self.assertIn("/", ytdlp._audio_format_selector(pick))


class TestCookieFetch(unittest.TestCase):
    """Issue #12: browser cookie scanning — profile enumeration + counting."""

    def test_chromium_profiles_from_local_state(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "Local State").write_text(json.dumps({
                "profile": {"info_cache": {
                    "Default": {"name": "Persónulegt"},
                    "Profile 1": {"name": "Vinna"},
                }}
            }), encoding="utf-8")
            profs = dict(cookies._chromium_profiles(root))
            self.assertEqual(profs["Default"], "Persónulegt")
            self.assertEqual(profs["Profile 1"], "Vinna")

    def test_chromium_profiles_fallback_scans_dirs(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "Default").mkdir()
            (root / "Profile 2").mkdir()
            (root / "Cache").mkdir()          # not a profile dir
            profs = dict(cookies._chromium_profiles(root))
            self.assertIn("Default", profs)
            self.assertIn("Profile 2", profs)
            self.assertNotIn("Cache", profs)

    def test_chromium_profiles_default_when_empty(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(cookies._chromium_profiles(Path(d)), [("Default", "Default")])

    def test_browser_roots_has_expected_browsers(self):
        roots = cookies._browser_roots()
        for b in ("brave", "chrome", "chromium", "edge", "vivaldi", "opera"):
            self.assertIn(b, roots)

    def test_count_youtube_cookies(self):
        class _C:
            def __init__(self, domain): self.domain = domain
        jar = [_C(".youtube.com"), _C(".google.com"), _C(".example.com"), _C("")]
        total, yt = cookies._count_youtube_cookies(jar)
        self.assertEqual(total, 4)
        self.assertEqual(yt, 2)


class TestNewestNewFile(unittest.TestCase):
    """Issue #8: the pipeline fallback must pick only a file produced by THIS
    download, never a sibling video's MKV already sitting in the shared cache."""

    def test_ignores_pre_existing_sibling(self):
        with tempfile.TemporaryDirectory() as d:
            cache = Path(d)
            (cache / "part1.mkv").write_text("x")     # previous video, still in cache
            pre = set(cache.glob("*.mkv"))
            # A failed download produced nothing new -> must NOT grab part1.
            self.assertIsNone(ytdlp._newest_new_file(cache, pre))
            # A successful download drops part2 -> that's the one we want.
            current = cache / "part2.mkv"
            current.write_text("y")
            self.assertEqual(ytdlp._newest_new_file(cache, pre), current)

    def test_returns_newest_of_multiple_new(self):
        with tempfile.TemporaryDirectory() as d:
            cache = Path(d)
            a, b = cache / "a.mkv", cache / "b.mkv"
            a.write_text("a"); b.write_text("b")
            os.utime(a, (1000, 1000)); os.utime(b, (2000, 2000))
            self.assertEqual(ytdlp._newest_new_file(cache, set()), b)

    def test_none_when_nothing_new(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(ytdlp._newest_new_file(Path(d), set()))


class TestUrlValidation(unittest.TestCase):
    def test_accepts_http_https(self):
        self.assertTrue(ytdlp.is_http_url("https://youtube.com/watch?v=x"))
        self.assertTrue(ytdlp.is_http_url("http://localhost/x"))

    def test_rejects_injection_and_other_schemes(self):
        for bad in ("--exec=calc", "file:///etc/passwd", "ftp://x", "", "   ", None):
            self.assertFalse(ytdlp.is_http_url(bad), bad)


class TestOutputStem(unittest.TestCase):
    """_predict_output_stem must match what the post-download path derives from
    yt-dlp's actual --restrict-filenames output (H-8 / #17)."""

    def test_matches_ytdlp_sanitizer(self):
        for title in ["café", "🎮 Game", "Episode 1.", "Foo  —  Bar",
                      "Naïve résumé", "a/b\\c", "plain title 123"]:
            expected = ytdlp.sanitize(sanitize_filename(title, restricted=True))
            self.assertEqual(ytdlp._predict_output_stem(title), expected, title)


class TestEncodeParams(unittest.TestCase):
    def _p(self, **kw):
        base = dict(height=1080, fps=30.0, video_bitrate_kbps=8000, codec="vp9",
                    pix_fmt="yuv420p", color_transfer="")
        base.update(kw)
        return encode.calc_encode_params(**base)

    def test_cq_by_resolution_uhq(self):
        self.assertEqual(self._p(height=2160, nvenc_tune="uhq")["cq"], 22)
        self.assertEqual(self._p(height=1440, nvenc_tune="uhq")["cq"], 24)
        self.assertEqual(self._p(height=1080, nvenc_tune="uhq")["cq"], 26)
        self.assertEqual(self._p(height=720, nvenc_tune="uhq")["cq"], 28)

    def test_hq_cq_boost(self):
        self.assertEqual(self._p(height=1080, nvenc_tune="hq")["cq"], 24)  # 26 - 2

    def test_cq_override_wins(self):
        self.assertEqual(self._p(height=1080, cq_override=19)["cq"], 19)

    def test_4k_maxrate_hard_capped_at_20(self):
        # High source bitrate must not exceed the 4K 20M ceiling (no 60fps bump at 4K).
        p = self._p(height=2160, fps=60.0, video_bitrate_kbps=100000, nvenc_tune="uhq")
        self.assertEqual(p["maxrate"], "20M")

    def test_sub4k_60fps_ceiling_bump(self):
        # 1080p ceiling 7M × 1.40 = 10M at 60fps.
        p = self._p(height=1080, fps=60.0, video_bitrate_kbps=100000, nvenc_tune="uhq")
        self.assertEqual(p["maxrate"], "10M")

    def test_preset_selection(self):
        self.assertEqual(self._p(height=2160, fps=60.0, nvenc_tune="uhq")["preset"], "p3")
        self.assertEqual(self._p(height=1080, fps=60.0, nvenc_tune="uhq")["preset"], "p2")
        self.assertEqual(self._p(height=1080, fps=30.0, nvenc_tune="uhq")["preset"], "p4")
        self.assertEqual(self._p(height=2160, fps=60.0, nvenc_tune="hq")["preset"], "p2")

    def test_hdr_10bit(self):
        p = self._p(color_transfer="smpte2084")
        self.assertEqual(p["pix_fmt"], "yuv420p10le")
        self.assertEqual(p["profile"], "main10")
        self.assertTrue(p["hdr"] and p["ten_bit"])

    def test_output_height_drives_bitrate_math(self):
        p = self._p(height=1080, fps=30.0, video_bitrate_kbps=100000, codec="h264")
        self.assertEqual(p["cq"], 26)
        self.assertEqual(p["maxrate"], "7M")

    def test_target_res_720_to_1080_uses_output_height(self):
        # Upscale (720→1080): floor caps CQ at 24; maxrate stays above 3M floor.
        p = self._p(height=720, target_res=1080, video_bitrate_kbps=100000, codec="h264")
        self.assertEqual(p["cq"], 24)
        self.assertEqual(p["maxrate"], "7M")

    def test_target_res_2160_to_1080_uses_output_not_source(self):
        p = self._p(height=2160, target_res=1080, video_bitrate_kbps=100000, codec="h264")
        self.assertEqual(p["cq"], 26)
        self.assertEqual(p["maxrate"], "7M")

    def test_target_res_omitted_leaves_behavior_unchanged(self):
        p720 = self._p(height=720, video_bitrate_kbps=100000, codec="h264")
        self.assertEqual(p720["cq"], 28)
        self.assertEqual(p720["maxrate"], "4M")
        p2160 = self._p(height=2160, video_bitrate_kbps=100000, codec="h264")
        self.assertEqual(p2160["cq"], 22)
        self.assertEqual(p2160["maxrate"], "20M")

    def test_target_res_zero_same_as_omitted(self):
        p = self._p(height=720, target_res=0, video_bitrate_kbps=100000, codec="h264")
        self.assertEqual(p["cq"], 28)
        self.assertEqual(p["maxrate"], "4M")

    # ── Quality floor for sharpen/upscale (issue #29) ──────────────────────

    def test_upscale_hq_enforces_floor(self):
        """hq 720p→1080p upscale: cq≤24, maxrate≥3M, preset p4."""
        with self.subTest("cq floor"):
            p = self._p(height=720, target_res=1080, video_bitrate_kbps=2000, codec="h264", nvenc_tune="hq")
            self.assertLessEqual(p["cq"], 24)
        with self.subTest("maxrate >= 3M"):
            p = self._p(height=720, target_res=1080, video_bitrate_kbps=2000, codec="h264", nvenc_tune="hq")
            self.assertGreaterEqual(int(p["maxrate"].rstrip("M")), 3)
        with self.subTest("preset p4"):
            p = self._p(height=720, target_res=1080, fps=60.0, video_bitrate_kbps=2000, codec="h264", nvenc_tune="hq")
            self.assertEqual(p["preset"], "p4")

    def test_source_cap_below_3m_raised_to_3m(self):
        """hq source-cap reduces maxrate to 2M → floor raises to 3M."""
        p = self._p(height=720, fps=30.0, video_bitrate_kbps=1000, codec="h264",
                     nvenc_tune="hq", sharpen=True)
        self.assertGreaterEqual(int(p["maxrate"].rstrip("M")), 3)

    def test_hdr_upscale_stays_10bit(self):
        """HDR upscale is still yuv420p10le/main10 — floor does not force 8-bit."""
        p = self._p(height=720, target_res=1080, color_transfer="smpte2084")
        self.assertEqual(p["pix_fmt"], "yuv420p10le")
        self.assertEqual(p["profile"], "main10")

    def test_sharpen_off_downscale_unchanged(self):
        """sharpen=False + downscale = byte-identical to no-floor path."""
        p = self._p(height=1080, target_res=720, sharpen=False)
        p_ref = self._p(height=1080, target_res=720)
        self.assertEqual(p, p_ref)


class TestDecodeFilterArgs(unittest.TestCase):
    """_decode_filter_args filter-chain unit tests (issue #18)."""

    def setUp(self):
        self._lib = capabilities.HAS_LIBPLACEBO
        self._cuda = capabilities.HAS_SCALE_CUDA

    def tearDown(self):
        capabilities.HAS_LIBPLACEBO = self._lib
        capabilities.HAS_SCALE_CUDA = self._cuda

    @staticmethod
    def _vf(args):
        return args[args.index("-vf") + 1]

    # -- passthrough (target_height=0, byte-identical) --

    def test_passthrough_gpu(self):
        capabilities.HAS_LIBPLACEBO = False
        capabilities.HAS_SCALE_CUDA = True
        a = encode._decode_filter_args(Path("in.mkv"), "yuv420p", "h264_cuvid")
        vf = self._vf(a)
        self.assertEqual(vf, "scale_cuda=format=yuv420p")
        self.assertIn("-hwaccel_output_format", a)

    def test_passthrough_cpu(self):
        capabilities.HAS_LIBPLACEBO = False
        capabilities.HAS_SCALE_CUDA = False
        a = encode._decode_filter_args(Path("in.mkv"), "yuv420p", None)
        vf = self._vf(a)
        self.assertEqual(vf, "format=yuv420p")
        self.assertNotIn("-hwaccel_output_format", a)

    def test_passthrough_hdr_10bit_gpu(self):
        capabilities.HAS_LIBPLACEBO = False
        capabilities.HAS_SCALE_CUDA = True
        a = encode._decode_filter_args(Path("in.mkv"), "yuv420p10le", "hevc_cuvid")
        self.assertIn("yuv420p10le", self._vf(a))

    # -- scaling: libplacebo path --

    def test_downscale_libplacebo(self):
        capabilities.HAS_LIBPLACEBO = True
        capabilities.HAS_SCALE_CUDA = False
        a = encode._decode_filter_args(Path("in.mkv"), "yuv420p", None, target_height=720)
        vf = self._vf(a)
        self.assertIn("libplacebo=", vf)
        self.assertIn("w=-2:h=720", vf)
        self.assertIn("upscaler=ewa_lanczos", vf)
        self.assertIn("downscaler=ewa_lanczos", vf)
        self.assertIn("tonemapping=none", vf)

    def test_upscale_libplacebo(self):
        capabilities.HAS_LIBPLACEBO = True
        capabilities.HAS_SCALE_CUDA = False
        a = encode._decode_filter_args(Path("in.mkv"), "yuv420p", "h264_cuvid", target_height=2160)
        vf = self._vf(a)
        self.assertIn("h=2160", vf)

    def test_hdr_10bit_preserved_libplacebo(self):
        capabilities.HAS_LIBPLACEBO = True
        capabilities.HAS_SCALE_CUDA = False
        a = encode._decode_filter_args(Path("in.mkv"), "yuv420p10le", None, target_height=1080)
        vf = self._vf(a)
        self.assertIn("yuv420p10le", vf)
        self.assertIn("tonemapping=none", vf)

    def test_libplacebo_preferred_over_scale_cuda(self):
        capabilities.HAS_LIBPLACEBO = True
        capabilities.HAS_SCALE_CUDA = True
        a = encode._decode_filter_args(Path("in.mkv"), "yuv420p", "h264_cuvid", target_height=1080)
        self.assertIn("libplacebo=", self._vf(a))
        self.assertNotIn("scale_cuda", self._vf(a))

    # -- scaling: scale_cuda path --

    def test_downscale_cuda(self):
        capabilities.HAS_LIBPLACEBO = False
        capabilities.HAS_SCALE_CUDA = True
        a = encode._decode_filter_args(Path("in.mkv"), "yuv420p", "h264_cuvid", target_height=720)
        vf = self._vf(a)
        self.assertEqual(vf, "scale_cuda=format=yuv420p:w=-2:h=720")
        self.assertIn("-hwaccel_output_format", a)

    def test_upscale_cuda(self):
        capabilities.HAS_LIBPLACEBO = False
        capabilities.HAS_SCALE_CUDA = True
        a = encode._decode_filter_args(Path("in.mkv"), "yuv420p10le", None, target_height=2160)
        self.assertIn("h=2160", self._vf(a))
        self.assertIn("yuv420p10le", self._vf(a))

    # -- scaling: CPU fallback --

    def test_downscale_cpu(self):
        capabilities.HAS_LIBPLACEBO = False
        capabilities.HAS_SCALE_CUDA = False
        a = encode._decode_filter_args(Path("in.mkv"), "yuv420p", None, target_height=720)
        vf = self._vf(a)
        self.assertEqual(vf, "scale=w=-2:h=720:flags=lanczos,format=yuv420p")

    def test_upscale_cpu(self):
        capabilities.HAS_LIBPLACEBO = False
        capabilities.HAS_SCALE_CUDA = False
        a = encode._decode_filter_args(Path("in.mkv"), "yuv420p10le", None, target_height=2160)
        vf = self._vf(a)
        self.assertIn("h=2160", vf)
        self.assertIn("yuv420p10le", vf)

    # -- sharpen (CAS) toggle (issue #19) --

    def test_sharpen_off_cpu_passthrough(self):
        capabilities.HAS_LIBPLACEBO = False
        capabilities.HAS_SCALE_CUDA = False
        a = encode._decode_filter_args(Path("in.mkv"), "yuv420p", None, sharpen=False)
        self.assertEqual(self._vf(a), "format=yuv420p")

    def test_sharpen_on_cpu_passthrough(self):
        capabilities.HAS_LIBPLACEBO = False
        capabilities.HAS_SCALE_CUDA = False
        a = encode._decode_filter_args(Path("in.mkv"), "yuv420p", None, sharpen=True)
        vf = self._vf(a)
        self.assertIn("cas=0.72", vf)
        self.assertNotIn("hwdownload", vf)

    def test_sharpen_on_gpu_passthrough(self):
        capabilities.HAS_LIBPLACEBO = False
        capabilities.HAS_SCALE_CUDA = True
        a = encode._decode_filter_args(Path("in.mkv"), "yuv420p", "h264_cuvid", sharpen=True)
        vf = self._vf(a)
        self.assertIn("cas=0.72", vf)
        self.assertIn("hwdownload", vf)

    def test_sharpen_on_cpu_scale(self):
        capabilities.HAS_LIBPLACEBO = False
        capabilities.HAS_SCALE_CUDA = False
        a = encode._decode_filter_args(Path("in.mkv"), "yuv420p", None, target_height=720, sharpen=True)
        vf = self._vf(a)
        self.assertIn("cas=0.72", vf)
        self.assertNotIn("hwdownload", vf)

    def test_sharpen_on_gpu_scale_cuda(self):
        capabilities.HAS_LIBPLACEBO = False
        capabilities.HAS_SCALE_CUDA = True
        a = encode._decode_filter_args(Path("in.mkv"), "yuv420p", "h264_cuvid", target_height=720, sharpen=True)
        vf = self._vf(a)
        self.assertIn("cas=0.72", vf)
        self.assertIn("hwdownload", vf)

    def test_sharpen_on_libplacebo_scale(self):
        capabilities.HAS_LIBPLACEBO = True
        capabilities.HAS_SCALE_CUDA = False
        a = encode._decode_filter_args(Path("in.mkv"), "yuv420p10le", None, target_height=1080, sharpen=True)
        vf = self._vf(a)
        self.assertIn("cas=0.72", vf)
        self.assertNotIn("hwdownload", vf)
        self.assertIn("tonemapping=none", vf)

    def test_sharpen_default_off(self):
        capabilities.HAS_LIBPLACEBO = False
        capabilities.HAS_SCALE_CUDA = True
        a = encode._decode_filter_args(Path("in.mkv"), "yuv420p", "h264_cuvid")
        self.assertNotIn("cas=", self._vf(a))

    # -- CAS_STRENGTH value (issue #39): 0.72 is in-range (0.70-0.75) and must
    # never regress to the old near-invisible 0.5 or the unusable >=0.9 zone. --

    def test_cas_strength_not_old_value(self):
        capabilities.HAS_LIBPLACEBO = False
        capabilities.HAS_SCALE_CUDA = False
        a = encode._decode_filter_args(Path("in.mkv"), "yuv420p", None, sharpen=True)
        old_value = "0." + "5"  # split to avoid tripping the grep -c 'cas=0\.5' sentinel
        self.assertNotIn("cas=" + old_value, self._vf(a))

    def test_cas_strength_in_safe_range(self):
        capabilities.HAS_LIBPLACEBO = False
        capabilities.HAS_SCALE_CUDA = False
        a = encode._decode_filter_args(Path("in.mkv"), "yuv420p", None, sharpen=True)
        vf = self._vf(a)
        strength = float(vf.split("cas=")[1].split(",")[0])
        self.assertGreaterEqual(strength, 0.70)
        self.assertLess(strength, 0.90)


class TestEffectiveTargetHeight(unittest.TestCase):
    """_effective_target_height (issue #35): a target equal to the source
    height is a same-size resample -- zero it so callers route
    _decode_filter_args to the cheaper passthrough+sharpen path."""

    def test_equal_heights_zeroed(self):
        self.assertEqual(encode._effective_target_height(1080, 1080), 0)

    def test_upscale_untouched(self):
        self.assertEqual(encode._effective_target_height(1080, 2160), 2160)

    def test_downscale_untouched(self):
        self.assertEqual(encode._effective_target_height(2160, 1080), 1080)

    def test_no_target_stays_zero(self):
        self.assertEqual(encode._effective_target_height(1080, 0), 0)

    def test_unknown_source_height_leaves_target_alone(self):
        # source_height=0 means "unknown" -- never guess it's a same-size
        # resample when we can't actually compare.
        self.assertEqual(encode._effective_target_height(0, 1080), 1080)

    def test_same_size_1080_routes_to_passthrough_with_sharpen(self):
        """1080p source + target 1080 + sharpen -> vf has cas but no
        libplacebo/scale/full scaler (issue #35's acceptance case), still a
        valid, encodable argv. CPU-only config: no scale_cuda at all either,
        so this is the strictest possible check."""
        capabilities.HAS_LIBPLACEBO = False
        capabilities.HAS_SCALE_CUDA = False
        try:
            effective = encode._effective_target_height(1080, 1080)
            a = encode._decode_filter_args(
                Path("in.mkv"), "yuv420p", "h264_cuvid",
                target_height=effective, sharpen=True,
            )
            vf = a[a.index("-vf") + 1]
            self.assertIn("cas=0.72", vf)
            self.assertNotIn("libplacebo", vf)
            self.assertNotIn("scale_cuda", vf)
            self.assertNotIn("scale=", vf)
            self.assertIn("-i", a)
            self.assertIn("-vf", a)  # argv shape sanity
        finally:
            capabilities.HAS_LIBPLACEBO = False
            capabilities.HAS_SCALE_CUDA = False

    def test_same_size_1080_gpu_passthrough_has_no_wh_scale_dims(self):
        """With scale_cuda available, the same-size passthrough path still
        uses scale_cuda for the mandatory pixel-format conversion, but never
        for a w=/h= same-size resample -- that's the "cheaper" part of #35."""
        capabilities.HAS_LIBPLACEBO = False
        capabilities.HAS_SCALE_CUDA = True
        try:
            effective = encode._effective_target_height(1080, 1080)
            a = encode._decode_filter_args(
                Path("in.mkv"), "yuv420p", "h264_cuvid",
                target_height=effective, sharpen=True,
            )
            vf = a[a.index("-vf") + 1]
            self.assertIn("cas=0.72", vf)
            self.assertNotIn("w=", vf)
            self.assertNotIn("h=1080", vf)
        finally:
            capabilities.HAS_LIBPLACEBO = False
            capabilities.HAS_SCALE_CUDA = False

    def test_same_size_quality_floor_still_applies(self):
        """The sharpen-triggered quality floor (#29) is independent of the
        scaler no-op -- calc_encode_params still tightens cq/maxrate/preset
        when sharpen=True even though target_res == source height."""
        params = encode.calc_encode_params(
            height=1080, fps=30.0, video_bitrate_kbps=8000, codec="h264",
            pix_fmt="yuv420p", color_transfer="", target_res=1080, sharpen=True,
        )
        self.assertLessEqual(params["cq"], 24)
        self.assertGreaterEqual(int(params["maxrate"].rstrip("M")), 3)


class TestFfmpegArgs(unittest.TestCase):
    PARAMS = {"cq": 24, "preset": "p2", "maxrate": "7M", "bufsize": "14M",
              "pix_fmt": "yuv420p", "profile": "main", "bf": 3, "b_ref_mode": "middle"}

    def test_hq_has_bf_and_aq(self):
        a = encode.build_video_ffmpeg_args(Path("in.mkv"), Path("out.mp4"), self.PARAMS, "hq", "vp9")
        self.assertIn("-bf", a)
        self.assertIn("-spatial-aq", a)
        self.assertIn("-temporal-aq", a)
        self.assertEqual(a[a.index("-preset") + 1], "p2")   # hq keeps p2
        self.assertEqual(a[-1], "out.mp4")
        self.assertIn("hevc_nvenc", a)

    def test_uhq_omits_bf_and_aq_and_bumps_p2(self):
        a = encode.build_video_ffmpeg_args(Path("in.mkv"), Path("out.mp4"), self.PARAMS, "uhq", "vp9")
        self.assertNotIn("-bf", a)
        self.assertNotIn("-spatial-aq", a)
        self.assertEqual(a[a.index("-preset") + 1], "p4")   # uhq rejects p2 → p4

    def test_passthrough_target_height_zero_omits_scale_dims(self):
        a = encode.build_video_ffmpeg_args(Path("in.mkv"), Path("out.mp4"), self.PARAMS, "hq", "vp9")
        vf = a[a.index("-vf") + 1]
        self.assertNotIn("h=", vf)
        self.assertNotIn("w=", vf)

    def test_sharpen_off_via_build(self):
        a = encode.build_video_ffmpeg_args(Path("in.mkv"), Path("out.mp4"), self.PARAMS, "hq", "vp9")
        self.assertNotIn("cas=", a[a.index("-vf") + 1])

    def test_sharpen_on_via_build(self):
        a = encode.build_video_ffmpeg_args(Path("in.mkv"), Path("out.mp4"), self.PARAMS, "hq", "vp9", sharpen=True)
        self.assertIn("cas=", a[a.index("-vf") + 1])


class TestSseBuilders(unittest.TestCase):
    """Builders must be byte-identical to the old hand-rolled emits (#9)."""

    def _wire(self, obj):
        return "data: " + json.dumps(obj) + "\n\n"

    def test_msg_events(self):
        self.assertEqual(events.sse_log("hi"), self._wire({"type": "log", "msg": "hi"}))
        self.assertEqual(events.sse_error("e"), self._wire({"type": "error", "msg": "e"}))
        self.assertEqual(events.sse_cancelled(), self._wire({"type": "cancelled", "msg": "Cancelled by user."}))
        self.assertEqual(events.sse_done(), self._wire({"type": "done", "msg": "All done!"}))

    def test_phase_contract(self):
        self.assertEqual(events.sse_phase("Converting", "a.mkv"),
                         self._wire({"type": "phase", "msg": "Converting: a.mkv"}))
        self.assertEqual(events.sse_phase("Resolving..."),
                         self._wire({"type": "phase", "msg": "Resolving..."}))

    def test_structured(self):
        self.assertEqual(events.sse_video_start(2, 5),
                         self._wire({"type": "video_start", "current": 2, "total": 5}))
        self.assertEqual(events.sse_source_size(1234),
                         self._wire({"type": "source_size", "bytes": 1234}))
        self.assertEqual(events.sse_dl_progress(50.0, "1GB", "2MiB/s", "01:00", 1, 3),
                         self._wire({"type": "dl_progress", "pct": 50.0, "size": "1GB",
                                     "speed": "2MiB/s", "eta": "01:00", "idx": 1, "total": 3}))
        self.assertEqual(events.sse_progress(10.0, 5.0, "1x", "30 fps", "5 MB", 999),
                         self._wire({"type": "progress", "pct": 10.0, "overall": 5.0,
                                     "speed": "1x", "eta": "30 fps", "size": "5 MB", "output_bytes": 999}))

    def test_item_outcomes(self):
        self.assertEqual(events.sse_item_done(2, 3),
                         self._wire({"type": "item_done", "idx": 2, "total": 3}))
        self.assertEqual(events.sse_item_failed(2, 3, "x"),
                         self._wire({"type": "item_failed", "idx": 2, "total": 3, "msg": "x"}))

    def test_size_info_bloat(self):
        sb, ob = 1000 * 1024**2, 1200 * 1024**2
        bloat = (ob - sb) / sb * 100
        self.assertEqual(events.sse_size_info(sb, ob),
                         self._wire({"type": "size_info",
                                     "source_mb": round(sb / 1024**2, 1),
                                     "output_mb": round(ob / 1024**2, 1),
                                     "bloat_pct": round(bloat, 1)}))

    def test_encode_params_event(self):
        params = {"cq": 22, "maxrate": "20M", "preset": "p4",
                  "tune": "uhq", "pix_fmt": "yuv420p"}
        self.assertEqual(events.sse_encode_params(params),
                         self._wire({"type": "encode_params", "cq": 22,
                                     "maxrate": "20M", "preset": "p4",
                                     "tune": "uhq", "pix_fmt": "yuv420p"}))


class TestGetFormatsFailure(unittest.TestCase):
    """#67 — a failed format fetch must carry a reason, not two silent empty lists."""

    def _run(self, script):
        # A stand-in yt-dlp: `python -c <script>` ignores the argv appended after it.
        import asyncio, sys
        with mock.patch.object(ytdlp, "get_ytdlp_argv", return_value=[sys.executable, "-c", script]), \
             mock.patch.object(cookies, "cookie_args", return_value=[]), \
             mock.patch.object(ytdlp, "NODE_ARGS", []):
            return asyncio.run(ytdlp._get_formats("https://www.youtube.com/watch?v=00000000000"))

    def test_nonzero_exit_returns_empty_lists_plus_reason(self):
        script = ("import sys; "
                  "sys.stderr.write('WARNING: [youtube] noise\\n'"
                  "'ERROR: [youtube] 00000000000: Video unavailable\\n'); sys.exit(1)")
        with self.assertLogs(config.logger, level="WARNING") as cm:
            out = self._run(script)
        self.assertEqual(out["video_formats"], [])
        self.assertEqual(out["audio_formats"], [])
        self.assertEqual(out["error"], "[youtube] 00000000000: Video unavailable")
        self.assertIn("00000000000", cm.output[0])
        self.assertIn("Video unavailable", cm.output[0])

    def test_empty_stderr_still_gives_a_reason(self):
        out = self._run("import sys; sys.exit(2)")
        self.assertEqual(out["error"], "yt-dlp exited with code 2")

    def test_success_path_has_no_error_key(self):
        payload = json.dumps({"formats": [
            {"format_id": "137", "ext": "mp4", "vcodec": "avc1", "acodec": "none", "height": 1080},
            {"format_id": "140", "ext": "m4a", "vcodec": "none", "acodec": "mp4a", "abr": 128},
        ]})
        out = self._run("print({!r})".format(payload))
        self.assertEqual(list(out), ["video_formats", "audio_formats"])
        self.assertEqual([f["id"] for f in out["video_formats"]], ["137"])
        self.assertEqual([f["id"] for f in out["audio_formats"]], ["140"])

    def test_dubbed_audio_tracks_are_labelled_and_original_sorts_first(self):
        payload = json.dumps({"formats": [
            {"format_id": "251-1", "ext": "webm", "vcodec": "none", "acodec": "opus", "abr": 140,
             "language": "es", "language_preference": -1, "format_note": "Spanish (Spain), medium"},
            {"format_id": "251-0", "ext": "webm", "vcodec": "none", "acodec": "opus", "abr": 126,
             "language": "en-US", "language_preference": 10,
             "format_note": "English (US) original (default), medium"},
            {"format_id": "139-0", "ext": "m4a", "vcodec": "none", "acodec": "mp4a", "abr": 48,
             "language": "en-US", "language_preference": 10,
             "format_note": "English (US) original (default), low"},
        ]})
        out = self._run("print({!r})".format(payload))
        audio = out["audio_formats"]
        self.assertEqual([f["id"] for f in audio], ["251-0", "139-0", "251-1"])
        self.assertTrue(audio[0]["label"].startswith("English (US) original (default) · opus"))
        self.assertTrue(audio[2]["label"].startswith("Spanish (Spain) · opus"))
        self.assertEqual(audio[2]["language"], "es")

    def test_hls_format_without_size_gets_an_estimated_label_only(self):
        """#144: an HLS format has tbr but no filesize. Its label shows a ~size
        from tbr x duration; its "filesize" stays 0 (it becomes expected_size)."""
        payload = json.dumps({"duration": 109594, "formats": [
            {"format_id": "617", "ext": "mp4", "vcodec": "vp09.00.41.08", "acodec": "none",
             "height": 1080, "fps": 60, "tbr": 7546.919},
            {"format_id": "303", "ext": "webm", "vcodec": "vp9", "acodec": "none",
             "height": 1080, "fps": 60, "tbr": 3191.252, "filesize": 43716000000},
        ]})
        out = self._run("print({!r})".format(payload))
        by_id = {f["id"]: f for f in out["video_formats"]}
        self.assertEqual(by_id["617"]["label"], "1080p60 ~7546k (~96.3GB)")
        self.assertEqual(by_id["617"]["filesize"], 0)
        self.assertEqual(by_id["303"]["label"], "1080p60 ~3191k (40.7GB)")
        self.assertEqual(by_id["303"]["filesize"], 43716000000)

    def test_no_estimate_without_duration(self):
        payload = json.dumps({"formats": [
            {"format_id": "617", "ext": "mp4", "vcodec": "vp9", "acodec": "none",
             "height": 1080, "fps": 60, "tbr": 7546.919},
        ]})
        out = self._run("print({!r})".format(payload))
        self.assertEqual(out["video_formats"][0]["label"], "1080p60 ~7546k")

    def test_reason_is_trimmed(self):
        reason = ytdlp._ytdlp_error_reason("ERROR: " + "x" * 5000, 1)
        self.assertEqual(len(reason), ytdlp._YTDLP_REASON_MAX)


if __name__ == "__main__":
    unittest.main()
