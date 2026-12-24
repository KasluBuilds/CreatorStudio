"""Tests for the local renderer (T-REN-001). Synthetic media only, made in a temp directory; real ffmpeg tests skip
when ffmpeg is missing."""
import array
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edit_plan import (SCHEMA_VERSION, Caption, EditPlan, PlanMeta, Rate, Rationale, Segment, SourceEntry,
                       TimelineSettings, Track, TranscriptRange, Transform, Transition)
from local_render import LoudnessTarget, graph, layout, media, model, output, render, render_plan, text

HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
RAT = Rationale("test item")
W, H = 160, 90
V1, V2, A1, A2 = Track("v1", "video", 1), Track("v2", "video", 2), Track("a1", "audio", 1), Track("a2", "audio", 2)


def source(sid="S1", path="C:\\Synth\\in\\a.mp4", rate=Rate(25), dur=190, digest="a" * 64, **kw):
    return SourceEntry(sid, str(path), rate, dur, digest, kw.pop("origin", "creator_recording"), **kw)


def seg(sid, at, a, b, src="S1", **kw):
    d = dict(segment_id=sid, purpose="b_roll", track_id="v1", record_in=at, rationale=RAT, source_id=src, source_in=a,
             source_out=b, range_convention="exclusive_out", media="video")
    d.update(kw)
    return Segment(**d)


def plan(sources, segments, *, rate=Rate(25), size=(W, H), tracks=(V1, V2, A1, A2), **kw):
    return EditPlan(SCHEMA_VERSION, PlanMeta("proj", "plan-1", "tester"), TimelineSettings("Cut", rate, *size),
                    tuple(sources), tuple(tracks), tuple(segments), **kw)


def title(sid, at, n, words, **kw):
    return Segment(sid, "title", kw.pop("track_id", "v2"), at, RAT, title_text=words, title_duration_frames=n, **kw)


def codes(result):
    return [p.code for p in result.problems]


def sh(*args):
    cp = subprocess.run([str(a) for a in args], stdin=subprocess.DEVNULL, capture_output=True, timeout=120)
    if cp.returncode:
        raise AssertionError(cp.stderr.decode("utf-8", "replace")[-1500:])
    return cp.stdout


def ff(*args):
    return sh("ffmpeg", "-hide_banner", "-nostdin", "-y", "-v", "error", *args)


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg/ffprobe not on PATH")
class RealRenderTests(unittest.TestCase):
    """Every source frame shows its own number as two grey blocks, so a decoded frame proves which one it is."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="ren-test-")).resolve()
        cls.inp, cls.out = cls.tmp / "in č", cls.tmp / "out"
        cls.inp.mkdir()
        cls.out.mkdir()
        # tone: 400 Hz in the first second, 600 in the second, 800 in the third ...
        tone = "aevalsrc='0.4*sin(2*PI*(400+200*floor(t))*t)':s=48000:d=8"
        cls.src = {}
        for sid, name, rate, n in (("S25", "a25.mov", "25", 190), ("S2997", "a2997.mp4", "30000/1001", 190),
                                   ("S50", "a50.mkv", "50", 190)):
            lum = "if(lt(X,W/2),30+15*mod(N,14),30+15*floor(N/14))"
            ff("-f", "lavfi", "-i", f"nullsrc=s={W}x{H}:r={rate},geq=lum='{lum}':cb=128:cr=128,trim=end_frame={n}",
               "-f", "lavfi", "-i", tone, "-c:v", "libx264", "-crf", "8", "-g", "30", "-pix_fmt", "yuv420p", "-c:a",
               "pcm_s16le" if name.endswith(".mov") else "aac", "-shortest", cls.inp / name)
            cls.add(sid, name, Rate(*map(int, rate.split("/"))), n)
        ff("-f", "lavfi", "-i", f"color=white:s={H}x{H}", "-frames:v", "1", cls.inp / "s.png")
        (cls.inp / "s.png").rename(cls.inp / "still 100%03d.png")   # an image name ffmpeg would read as a pattern
        cls.add("STILL", "still 100%03d.png", Rate(25), 100, is_still=True, has_audio=False, origin="graphic",
                asset_id="x1", rights="generated_local")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def add(cls, sid, name, rate, n, **kw):
        path = cls.inp / name
        cls.src[sid] = source(sid, path, rate, n, hashlib.sha256(path.read_bytes()).hexdigest(), **kw)
        return cls.src[sid]

    def render(self, p, **kw):
        path = self.out / f"{self.id().rsplit('.', 1)[1]}_{len(list(self.out.iterdir()))}.mp4"
        r = render_plan(p, path, allowed_output_roots=[self.out], **kw)
        self.assertTrue(r.ok, r.to_dict())
        self.assertEqual(list(self.out.glob(".*")), [])
        json.dumps(r.to_dict())
        return r

    def frames(self, r):
        """Decoded luma planes, one per frame."""
        raw = ff("-i", r.path, "-map", "0:v", "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "yuv420p", "-")
        size = r.width * r.height * 3 // 2
        self.assertEqual(len(raw) % size, 0)
        return [raw[i:i + r.width * r.height] for i in range(0, len(raw), size)]

    def numbers(self, r):
        def at(f, x):
            return round((f[r.width * (r.height // 2) + x] - 30) / 15)
        return [at(f, r.width // 4) + 14 * at(f, 3 * r.width // 4) for f in self.frames(r)]

    def sound(self, r):
        a = array.array("f")
        a.frombytes(ff("-i", r.path, "-map", "0:a", "-af", "pan=mono|c0=c1", "-f", "f32le", "-"))
        return a

    @staticmethod
    def power(samples, start_s, freq, length_s=0.04):
        i = int(start_s * 48000)
        part = samples[i:i + int(length_s * 48000)]
        re_ = sum(v * math.cos(2 * math.pi * freq * k / 48000) for k, v in enumerate(part))
        im = sum(v * math.sin(2 * math.pi * freq * k / 48000) for k, v in enumerate(part))
        return 2 * math.hypot(re_, im) / max(1, len(part))

    def test_source_frames_ranges_and_mixed_rates_are_exact(self):
        for tl in (Rate(25), Rate(30000, 1001), Rate(60)):
            segs, expected, at = [], [], 0
            for i, (sid, a, b, conv) in enumerate((("S25", 10, 41, "exclusive_out"), ("S2997", 31, 70, "inclusive_out"),
                                                   ("S50", 5, 90, "exclusive_out"), ("S25", 189, 189, "inclusive_out"),
                                                   ("S25", 0, 7, "exclusive_out"), ("S50", 100, 189, "inclusive_out"))):
                n = b - a + (conv == "inclusive_out")
                step = Fraction(self.src[sid].frame_rate.num, self.src[sid].frame_rate.den) / Fraction(tl.num, tl.den)
                dur = int(n / step)
                if not dur:
                    continue
                segs.append(seg(f"s{i}", at, a, b, sid, range_convention=conv))
                expected += [a + int(k * step) for k in range(dur)]
                at += dur
            with self.subTest(timeline=tl):
                r = self.render(plan(self.src.values(), segs, rate=tl))
                self.assertEqual(r.frames, len(expected))
                self.assertEqual(self.numbers(r), expected)

    def px(self, r, frame, x, y):
        return frame[y * r.width + x]

    def test_layers_stills_transforms_gaps_and_blends(self):
        S25, still = self.src["S25"], self.src["STILL"]
        # V1: 0-20 source, gap 20-30, 30-50 source. V2: the white still (square, 90 px) from 5 to 15 at half size, moved.
        p = plan((S25, still), (
            seg("a", 0, 0, 20), seg("b", 30, 40, 60),
            seg("c", 5, 0, 10, "STILL", track_id="v2", transform=Transform(500, 40, 20))), rate=Rate(25))
        p = replace(p, segments=tuple(replace(s, source_id="S25") if s.source_id == "S1" else s for s in p.segments))
        r = self.render(p)
        fr = self.frames(r)
        self.assertEqual(len(fr), 50)
        self.assertEqual([i for i, f in enumerate(fr) if self.px(r, f, 120, 20) > 200], list(range(5, 15)))
        f = fr[7]                            # 45x45 white, centre (80+40, 45-20): x 97.5-142.5, y 2.5-47.5
        for (x, y), white in {(101, 25): 1, (139, 25): 1, (94, 25): 0, (146, 25): 0, (120, 5): 1, (120, 44): 1,
                              (120, 51): 0}.items():
            self.assertEqual(self.px(r, f, x, y) > 200, bool(white), (x, y))
        self.assertTrue(all(max(fr[i]) < 20 for i in range(20, 30)), "a gap is black")
        self.assertEqual([self.numbers(r)[i] for i in (0, 4, 15, 19, 30, 49)], [0, 4, 15, 19, 40, 59])
        self.assertLess(max(abs(v) for v in self.sound(r)), 1e-3)

        # A white still between two black gaps of another still: dissolve and dip change levels, never timing.
        for kind in ("dissolve", "dip_to_black"):
            q = plan((S25, still), (seg("a", 0, 0, 20, "STILL"), seg("b", 20, 100, 120, "S25"), seg("c", 40, 0, 5, "STILL")),
                     transitions=(Transition("t", kind, "a", "b", 7, RAT),))
            r = self.render(q)
            fr = self.frames(r)
            self.assertEqual(len(fr), 45)
            mid = [self.px(r, x, 60, 45) for x in fr]       # white still (235) to source 100 (left block 60)
            self.assertTrue(all(v > 230 for v in mid[:16]), mid)
            if kind == "dissolve":
                left = [30 + 15 * ((100 + t - 20) % 14) for t in range(16, 23)]
                want = [round(235 + (left[k] - 235) * (k + 1) / 8) for k in range(7)]
                for got, w in zip(mid[16:23], want):
                    self.assertAlmostEqual(got, w, delta=4)
            else:
                self.assertEqual(sorted(mid[15:20], reverse=True), mid[15:20])
                self.assertLess(mid[16], 232)
                self.assertLess(max(fr[19]), 20)
            self.assertEqual(self.numbers(r)[23:40], list(range(103, 120)))

    def test_sound_is_placed_exactly_mixed_and_never_from_handles(self):
        S = self.src["S25"]
        kw = dict(src="S25", media="video_audio", audio_track_id="a1")
        p = plan((S,), (
            seg("a", 0, 0, 20, **kw), seg("b", 20, 100, 125, **kw),                        # 400 Hz | 1200 Hz
            seg("m", 10, 50, 75, "S25", media="audio", track_id="a2", purpose="sfx", audio_gain_db=-12)),   # 800 Hz
            transitions=(Transition("t", "dissolve", "a", "b", 10, RAT),))
        r = self.render(p)
        s = self.sound(r)
        self.assertAlmostEqual(len(s) / 48000, 45 / 25, delta=0.022)
        self.assertAlmostEqual(self.power(s, 0.3, 400), 0.4, delta=0.03)
        self.assertAlmostEqual(self.power(s, 0.75, 400), 0.4, delta=0.03)       # inside the dissolve, still the old sound
        self.assertLess(self.power(s, 0.72, 1200), 0.02)
        self.assertAlmostEqual(self.power(s, 0.81, 1200), 0.4, delta=0.03)
        self.assertLess(self.power(s, 0.81, 400), 0.02)
        self.assertLess(self.power(s, 0.35, 800), 0.01)
        self.assertAlmostEqual(self.power(s, 0.41, 800), 0.1, delta=0.015)      # -12 dB of 0.4
        self.assertAlmostEqual(self.power(s, 1.35, 800), 0.1, delta=0.015)
        self.assertLess(self.power(s, 1.42, 800), 0.01)

    def test_text_is_drawn_literally_on_its_exact_frames(self):
        words = ["iiiii Nixon Hixon", "čćžšđ ČĆŽŠĐ xxxx", "it's \"50%\": a, b; [c]", r"C:\Nixon\hixon\nixon",
                 r"{\fs200}x{\an7} {bold}", "xxxxxxxxxxx čćžšđ", "xxxxxxxxxxx cczsd", "xxxxx xxxxx\nxxxxx xxxxx",
                 "xxxxxxxxxxxxx", "xxxxxxxxxxxxx"]
        where = {8: "lower_third", 9: "upper_third"}
        dark = seg("a", 0, 0, 200, "STILL", transform=Transform(10))            # one or two pixels in the middle
        still = replace(self.src["STILL"], duration_frames=200)
        r = self.render(plan((still,), (dark, *(title(f"t{i}", 7 + 20 * i, 9, w, title_position=where.get(i, "center"))
                                                for i, w in enumerate(words))), size=(320, 180)))
        fr = self.frames(r)
        self.assertEqual(len(fr), 200)

        def lit(f):                          # rows with bright pixels, looking away from the source in the middle
            return [y for y in range(180) if max(f[y * 320 + 170:y * 320 + 320]) > 150]
        self.assertEqual([i for i, f in enumerate(fr) if lit(f)], [7 + 20 * i + k for i in range(10) for k in range(9)])
        f = [fr[10 + 20 * i] for i in range(10)]
        for i in range(7):
            self.assertLess(lit(f[i])[-1] - lit(f[i])[0], 26, f"{words[i]} must stay one line of normal size")
        self.assertNotEqual(f[5], f[6])      # the Croatian letters are not replaced by plain ones
        self.assertGreater(lit(f[7])[-1] - lit(f[7])[0], 18)
        self.assertGreater(lit(f[8])[0], 120)
        self.assertLess(lit(f[9])[-1], 60)

    def test_portrait_caption_and_profiles(self):
        S = self.src["S25"]
        cap = Caption("c1", "Ovo je naš đak, 100% točno: \"čaša\"", "v2", 2, 6, RAT, TranscriptRange("S25", 0, 25))
        p = plan((S,), (seg("a", 0, 0, 10, "S25", transform=Transform(3160)),), size=(1080, 1920), captions=(cap,),
                 rate=Rate(30000, 1001))
        p = replace(p, segments=(replace(p.segments[0], source_out=9),))
        r, bare = self.render(p), self.render(replace(p, captions=()))
        self.assertEqual((r.width, r.height, r.frames), (540, 960, 10))
        final = self.render(p, profile="final")
        self.assertEqual((final.width, final.height, final.frames), (1080, 1920, 10))
        info = json.loads(sh("ffprobe", "-v", "error", "-show_streams", "-of", "json", final.path))["streams"]
        v = next(x for x in info if x["codec_type"] == "video")
        self.assertEqual([v[k] for k in ("r_frame_rate", "avg_frame_rate", "color_space", "color_primaries", "color_transfer",
                                         "color_range", "pix_fmt")],
                         ["30000/1001", "30000/1001", "bt709", "bt709", "bt709", "tv", "yuv420p"])
        data = Path(final.path).read_bytes()
        self.assertLess(data.find(b"moov"), data.find(b"mdat"))
        with_, without = self.frames(r)[4], self.frames(bare)[4]
        rows = [y for y in range(960) if sum(abs(a - b) > 60 for a, b in zip(with_[y * 540:(y + 1) * 540],
                                                                            without[y * 540:(y + 1) * 540])) > 3]
        self.assertTrue(rows and rows[0] > 450 and rows[-1] < 960 * 0.65, (rows[:1], rows[-1:]))

    def test_long_plan_with_single_frames(self):
        S, S2 = self.src["S25"], self.src["S50"]
        segs, expected, at = [], [], 0
        for i in range(152):
            n, a = 1 + i % 4, (i * 37) % 180
            sid = "S50" if i % 5 == 4 else "S25"
            if sid == "S50":
                a, n = a // 2, 2 * n
            segs.append(seg(f"s{i}", at, a, a + n, sid, media="video_audio", audio_track_id="a1"))
            got = list(range(a, a + n, 2 if sid == "S50" else 1))
            expected += got
            at += len(got)
        r = self.render(plan((S, S2), segs))
        self.assertEqual(self.numbers(r), expected)
        self.assertLess(r.command_count, 50)

    def test_loudness_is_optional_and_reported(self):
        p = plan((self.src["S25"],), (seg("a", 0, 0, 100, "S25", media="video_audio", audio_track_id="a1",
                                          audio_gain_db=-20),))
        self.assertIsNone(self.render(p).loudness)
        r = self.render(p, profile="final", loudness=LoudnessTarget(-16.0))
        self.assertAlmostEqual(r.loudness["result_lufs"], -16, delta=0.6)
        self.assertGreater(r.loudness["gain_db"], 5)
        silent = self.render(plan((self.src["S25"],), (seg("a", 0, 0, 10, "S25"),)), loudness=LoudnessTarget())
        self.assertIn("LOUDNESS_NOT_APPLIED", codes(silent))
        hot = tuple(seg(f"h{i}", 0, 0, 50, "S25", media="audio", track_id=f"a{i}", purpose="sfx", audio_gain_db=12)
                    for i in (1, 2))
        s = self.sound(self.render(plan((self.src["S25"],), hot)))
        self.assertLess(max(abs(v) for v in s), 1.0)

    def test_failures_leave_nothing_behind(self):
        S = self.src["S25"]
        ok = plan((S,), (seg("a", 0, 0, 10, "S25"),))
        before = set(Path(tempfile.gettempdir()).glob("local-render-*"))
        listing = sorted(self.out.iterdir())

        def fail(code, p=ok, name="x.mp4", **kw):
            r = render_plan(p, self.out / name, allowed_output_roots=[self.out], **kw)
            self.assertFalse(r.ok)
            self.assertIn(code, codes(r))
            self.assertIsNone(r.path)
            self.assertNotIn(str(self.tmp), json.dumps(r.to_dict(), ensure_ascii=False).replace("\\\\", "\\"))
            self.assertEqual(sorted(self.out.iterdir()), listing)
            return r

        fail("SOURCE_CHANGED", replace(ok, sources=(replace(S, content_hash="0" * 64),)))
        fail("SOURCE_RATE_MISMATCH", replace(ok, sources=(replace(S, frame_rate=Rate(24)),)))
        fail("SOURCE_TOO_SHORT", plan((replace(S, duration_frames=300),), (seg("a", 0, 180, 200, "S25"),)))
        bad = self.inp / "bad.mp4"
        bad.write_bytes(b"not a video")
        junk = source("S25", bad, digest=hashlib.sha256(b"not a video").hexdigest())
        self.assertTrue(fail("FFMPEG_FAILED", replace(ok, sources=(junk,))).problems[-1].detail)
        fail("SOURCE_STREAM_MISSING", plan((replace(self.src["STILL"], is_still=False, has_audio=True, duration_frames=9),),
                                           (seg("a", 0, 0, 5, "STILL", media="audio", track_id="a1", purpose="sfx"),)))
        fail("ZOOM_TOO_LARGE", replace(ok, segments=(seg("a", 0, 0, 10, "S25", transform=Transform(20000)),),
                                       timeline=replace(ok.timeline, width=1920, height=1080)))

        def stop(exc, when):
            def runner(argv, timeout, cwd):
                if when in argv:
                    raise exc
                return media.default_runner(argv, timeout, cwd)
            return runner

        fail("RENDER_TIMEOUT", runner=stop(subprocess.TimeoutExpired("x", 1), "libx264"))
        with self.assertRaises(KeyboardInterrupt):
            render_plan(ok, self.out / "x.mp4", allowed_output_roots=[self.out], runner=stop(KeyboardInterrupt(), "concat"))
        self.assertEqual(sorted(self.out.iterdir()), listing)
        self.assertEqual(set(Path(tempfile.gettempdir()).glob("local-render-*")), before)
        first = self.render(ok)
        r = render_plan(ok, first.path, allowed_output_roots=[self.out])
        self.assertEqual(codes(r), ["OUTPUT_EXISTS"])
        again = render_plan(ok, first.path, allowed_output_roots=[self.out], overwrite=True, verify_sources=False)
        self.assertTrue(again.ok)
        self.assertEqual((codes(again), again.sources_checked), (["SOURCES_NOT_CHECKED"], False))
        self.assertEqual(hashlib.sha256(Path(again.path).read_bytes()).hexdigest(), again.sha256)


if __name__ == "__main__":
    unittest.main()
