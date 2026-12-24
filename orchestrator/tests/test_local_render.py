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


class ScheduleTests(unittest.TestCase):
    """Frame, sample and text arithmetic. No ffmpeg."""

    def test_intervals_blends_and_source_frames(self):
        p = plan((source(),), (seg("a", 0, 10, 30), seg("b", 20, 100, 120), seg("c", 5, 0, 3, track_id="v2")),
                 transitions=(Transition("t", "dissolve", "a", "b", 7, RAT),))
        got = [(i.start, i.end, [(x.kind, x.track_index) for x in i.layers]) for i in layout.intervals(p, 45)]
        self.assertEqual(got, [(0, 5, [("clip", 1)]), (5, 8, [("clip", 1), ("clip", 2)]), (8, 16, [("clip", 1)]),
                               (16, 23, [("dissolve", 1)]), (23, 40, [("clip", 1)]), (40, 45, [])])
        a, b = layout.intervals(p, 45)[3].layers[0].pictures
        self.assertEqual([a.source_frame(t) for t in (16, 22)], [26, 32])       # past the range: handles
        self.assertEqual([b.source_frame(t) for t in (16, 20, 22)], [96, 100, 102])
        p = replace(p, transitions=(Transition("t", "dip_to_black", "a", "b", 7, RAT),))
        dips = [(i.start, i.end, i.layers[0].kind) for i in layout.intervals(p, 40) if i.layers[0].kind != "clip"]
        self.assertEqual(dips, [(16, 20, "dip_out"), (20, 23, "dip_in")])
        one = replace(p, transitions=(Transition("t", "dip_to_black", "a", "b", 1, RAT),))
        self.assertEqual([(i.start, i.end) for i in layout.intervals(one, 40) if i.layers[0].kind != "clip"], [(19, 20)])

    def test_rates_convert_by_floor(self):
        for src, tl in ((Fraction(50), Fraction(25)), (Fraction(24000, 1001), Fraction(30)), (Fraction(30000, 1001), Fraction(25))):
            pic = layout.Picture("a", "S1", 7, 3, src, src / tl, False, Transform())
            self.assertEqual([pic.source_frame(t) for t in range(0, 200)],
                             [7 + math.floor((t - 3) * src / tl) for t in range(0, 200)])

    def test_audio_positions_never_drift(self):
        rate = Rate(30000, 1001)
        segs = [seg(f"s{i}", 3 * i, 3 * i, 3 * i + 3, media="video_audio", audio_track_id="a1") for i in range(60)]
        segs[30] = replace(segs[30], source_in=0, source_out=3)
        clips = layout.audio_clips(plan((source(rate=rate),), segs, rate=rate))
        for x, y in zip(clips, clips[1:]):
            self.assertEqual(x.first_sample + x.samples, y.first_sample)
        self.assertEqual(clips[-1].first_sample + clips[-1].samples, round(180 * 48000 * Fraction(1001, 30000)))
        # only the two real jumps (and the ends) are de-clicked; continuous sound is left alone
        self.assertEqual([i for i, c in enumerate(clips) if c.fade_in], [0, 30, 31])
        self.assertEqual([i for i, c in enumerate(clips) if c.fade_out], [29, 30, 59])

    def test_ass_text_is_inert_and_frame_exact(self):
        self.assertEqual(text.escape("a\\N{b}\r\nc\td"), "a\\\u2060N\\{b\\}\\Nc d")
        for frame in (1, 7, 1000, 647352):
            h, m, s = text._clock(frame).split(":")
            t = Fraction(h) * 3600 + Fraction(m) * 60 + Fraction(s)
            self.assertTrue(Fraction(frame - 1, 10) < t < Fraction(frame, 10))
        doc, tight = text.build_ass([layout.TextItem("Dialogue: 0,0,0\n[Events]", 0, 5, "caption")], 1920, 1080)
        self.assertEqual(doc.count("\nDialogue:"), 1)
        self.assertEqual(doc.count("\n[Events]"), 1)
        self.assertEqual(tight, [])
        self.assertEqual(len(text.build_ass([layout.TextItem("riječ " * 150, 0, 5, "caption")], 1920, 1080)[1]), 1)
        size, ok = text.fit("najneočekivanijima", 86, 1080, 1920, 0.5)
        self.assertTrue(ok and 43 <= size < 86)

    def test_profiles_and_time_scale(self):
        review = model.PROFILES["review"]
        self.assertEqual(model.output_size(1920, 1080, review), (960, 540))
        self.assertEqual(model.output_size(1080, 1920, review), (540, 960))
        self.assertEqual(model.output_size(640, 360, review), (640, 360))
        w, h = model.output_size(1918, 802, review)
        self.assertEqual((w % 2, h % 2), (0, 0))
        for r in (Fraction(25), Fraction(30000, 1001), Fraction(24000, 1001), Fraction(60)):
            self.assertEqual((graph.timescale(r) / r).denominator, 1)


class FakeRunner:
    """Answers like ffmpeg/ffprobe for a one-second plan at 25 fps, so the control flow is tested without them."""

    def __init__(self, out_dir, **source_stream):
        self.calls, self.out_dir = [], out_dir
        self.stream = dict(index=0, codec_type="video", width=W, height=H, pix_fmt="yuv420p", avg_frame_rate="25/1",
                           r_frame_rate="25/1", nb_frames="190", start_time="0.0") | source_stream
        self.final = dict(codec_type="video", codec_name="h264", pix_fmt="yuv420p", width=W, height=H,
                          r_frame_rate="25/1", avg_frame_rate="25/1", start_time="0.0", nb_read_packets="25")
        self.frames, self.fmt = 25, "mov,mp4"

    def __call__(self, argv, timeout, cwd):
        self.calls.append(argv)
        assert all(isinstance(a, str) for a in argv) and timeout > 0
        if "-of" in argv:
            if ".partial.mp4" in argv[-1]:
                audio = dict(codec_type="audio", codec_name="aac", sample_rate="48000", channels=2)
                return 0, json.dumps({"streams": [self.final, audio]}), ""
            return 0, json.dumps({"format": {"format_name": self.fmt, "start_time": "0.0"}, "streams": [self.stream]}), ""
        Path(cwd, argv[-1]).write_bytes(b"x")
        return 0, f"frame={self.frames}\nprogress=end\n", ""


class ControlTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ren-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.inp, self.out = self.tmp / "in", self.tmp / "out"
        self.inp.mkdir()
        self.out.mkdir()
        (self.inp / "a.mp4").write_bytes(b"media")
        self.src = source(path=self.inp / "a.mp4", digest=hashlib.sha256(b"media").hexdigest())
        self.plan = plan((self.src,), (seg("a", 0, 0, 25),))

    def go(self, runner=None, p=None, path=None, **kw):
        kw.setdefault("allowed_output_roots", [str(self.out)])
        self.runner = runner or FakeRunner(self.out)
        return render_plan(p or self.plan, path or self.out / "x.mp4", runner=self.runner, **kw)

    def refused(self, code, *a, started=False, **kw):
        before = sorted(self.out.iterdir())
        r = self.go(*a, **kw)
        self.assertFalse(r.ok)
        self.assertIn(code, codes(r), r.to_dict())
        self.assertEqual(bool(self.runner.calls), started)
        self.assertEqual(sorted(self.out.iterdir()), before)
        return r

    @unittest.skipUnless(os.name == "nt", "plans name Windows paths")
    def test_success_and_late_failures(self):
        r = self.go()
        self.assertTrue(r.ok, r.to_dict())
        self.assertEqual((r.frames, r.command_count, r.duration_s), (25, len(self.runner.calls), 1.0))
        self.assertEqual([x.name for x in self.out.iterdir()], ["x.mp4"])
        self.assertTrue(all("shell" not in c for c in self.runner.calls))
        other = self.out / "y.mp4"
        for code, change in (("FRAME_COUNT_MISMATCH", dict(frames=24)),
                             ("OUTPUT_CHECK_FAILED", dict(final=FakeRunner(None).final | {"nb_read_packets": "24"})),
                             ("OUTPUT_CHECK_FAILED", dict(final=FakeRunner(None).final | {"avg_frame_rate": "24/1"})),
                             ("SOURCE_FORMAT_REFUSED", dict(fmt="hls"))):
            f = FakeRunner(self.out)
            vars(f).update(change)
            self.refused(code, f, path=other, started=True)
        self.refused("SOURCE_RATE_MISMATCH", FakeRunner(self.out, avg_frame_rate="30000/1001"), path=other, started=True,
                     p=replace(self.plan, sources=(replace(self.src, frame_rate=Rate(30)),)))
        self.refused("SOURCE_TOO_SHORT", FakeRunner(self.out, nb_frames="24"), path=other, started=True)

        def appears(argv, timeout, cwd):     # someone else writes the target while we render
            if ".partial.mp4" in argv[-1]:
                other.write_bytes(b"theirs")
            return fake(argv, timeout, cwd)
        fake, appears.calls = FakeRunner(self.out), []
        r = render_plan(self.plan, other, allowed_output_roots=[self.out], runner=appears)
        self.assertEqual(codes(r), ["OUTPUT_EXISTS"])
        self.assertEqual(other.read_bytes(), b"theirs")

        def touch(argv, timeout, cwd):
            if "concat" in argv:
                (self.inp / "a.mp4").write_bytes(b"changed")
            return fake(argv, timeout, cwd)
        r = render_plan(self.plan, self.out / "z.mp4", allowed_output_roots=[self.out], runner=touch)
        self.assertEqual(codes(r), ["SOURCE_CHANGED"])
        self.assertEqual(sorted(x.name for x in self.out.iterdir()), ["x.mp4", "y.mp4"])

    @unittest.skipUnless(os.name == "nt", "plans name Windows paths")
    def test_refusals_before_anything_runs(self):
        self.refused("RANGE_OUT_OF_SOURCE", p=replace(self.plan, segments=(seg("a", 0, 0, 999),)))
        self.refused("INVALID_ARGUMENT", profile="huge")
        self.refused("INVALID_ARGUMENT", p={"version": 1})
        self.refused("INVALID_ARGUMENT", loudness=-14)
        self.refused("INVALID_ARGUMENT", allowed_output_roots=str(self.out))
        self.refused("OUTPUT_NOT_ALLOWED", allowed_output_roots=[])
        self.refused("OUTPUT_NOT_ALLOWED", allowed_output_roots=[self.out / "deeper"])
        self.refused("OUTPUT_NOT_ALLOWED", path=self.out / ".." / "x.mp4")
        self.refused("OUTPUT_BESIDE_SOURCE", path=self.inp / "x.mp4", allowed_output_roots=[self.tmp])
        self.refused("OUTPUT_DIR_MISSING", path=self.out / "no" / "x.mp4")
        for name in ("x.mov", "x.mp4:s.mp4", "con.mp4"):
            self.refused("OUTPUT_PATH_INVALID", path=str(self.out) + "\\" + name)
        self.refused("OUTPUT_PATH_INVALID", path="x.mp4")
        (self.out / "x.mp4").write_bytes(b"old")
        self.refused("OUTPUT_EXISTS")
        self.refused("SOURCE_CHANGED", overwrite=True, p=replace(self.plan, sources=(replace(self.src, content_hash="b" * 64),)))
        self.refused("SOURCE_MISSING", overwrite=True,
                     p=replace(self.plan, sources=(replace(self.src, path=str(self.inp / "gone.mp4")),)))
        self.refused("PLAN_TOO_LONG", overwrite=True, p=replace(self.plan, segments=(seg("a", 10 ** 7, 0, 25),)))
        self.assertEqual((self.out / "x.mp4").read_bytes(), b"old")
        projects = self.tmp / "CreatorStudio" / "Projects"
        projects.mkdir(parents=True)
        self.refused("OUTPUT_UNDER_PROJECTS", path=projects / "x.mp4", allowed_output_roots=[projects])

    @unittest.skipUnless(os.name == "nt", "uses a Windows junction")
    def test_a_junction_does_not_lead_out_of_the_allowed_root(self):
        link = self.out / "link"
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(self.inp)], capture_output=True, check=True)
        self.addCleanup(os.rmdir, link)
        self.refused("OUTPUT_NOT_ALLOWED", path=link / "x.mp4")

    def test_missing_tools_and_scrubbing(self):
        with mock.patch.object(media.shutil, "which", return_value=None), \
                mock.patch.dict(os.environ, {"CREATOR_FFMPEG": "", "CREATOR_FFPROBE": ""}):
            with self.assertRaises(model.RenderError) as cm:
                media.Tools(None)
        self.assertEqual(cm.exception.problem.code, "FFMPEG_MISSING")
        t = media.Tools(lambda *a: (1, "", "Error opening 'D:/Some One/in/a.mp4': bad\nD:\\Else where\\b.mp4: bad"))
        t.private["D:\\Some One\\in\\a.mp4"] = "<source S1>"
        with self.assertRaises(model.RenderError) as cm:
            t.run("ffmpeg", [], what="x", timeout=1)
        detail = cm.exception.problem.detail
        self.assertIn("<source S1>", detail)
        self.assertNotIn("Some One", detail)
        self.assertNotIn("Else where", detail)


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
        cls.addClassCleanup(shutil.rmtree, cls.tmp, True)       # runs even when making the media fails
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

    def test_damaged_original_is_reported(self):
        """ffmpeg fills the holes of a damaged file and exits with 0; the result must not look clean."""
        dv = dict(media="video_audio", purpose="dialogue", track_id="v1", audio_track_id="a1", speaker="creator")
        path = self.inp / "damaged.mp4"
        shutil.copyfile(self.inp / "a2997.mp4", path)
        rate = Rate(30000, 1001)
        p = lambda src: plan([src], [seg("a", 0, 0, 100, src.source_id, **dv)], rate=rate)
        self.assertNotIn("SOURCE_DECODE_ERRORS", [x.code for x in self.render(p(self.src["S2997"])).problems])
        rows = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "packet=pos,size", "-of",
                               "csv=p=0", str(path)], check=True, capture_output=True, text=True).stdout.split()
        data = bytearray(path.read_bytes())
        for row in rows[40:80]:
            size, pos = map(int, row.strip(",").split(",")[:2])
            data[pos:pos + size] = b"\xff" * size
        path.write_bytes(data)
        r = self.render(p(self.add("DAMAGED", "damaged.mp4", rate, 190)))
        found = [x for x in r.problems if x.code == "SOURCE_DECODE_ERRORS"]
        self.assertTrue(found, r.to_dict())
        self.assertEqual(found[0].severity, "warning")
        self.assertTrue(found[0].detail)
        self.assertNotIn(str(self.tmp), found[0].detail)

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

    def test_sound_of_any_sample_rate_comes_from_the_right_place(self):
        """A click every 0.7 s; the cut starts anywhere in the file, and the clicks must be where the original has them."""
        for n, (hz, codec, ext) in enumerate(((44100, "aac", "mp4"), (44100, "pcm_s16le", "mov"), (32000, "aac", "mkv"),
                                              (96000, "pcm_s24le", "mov"), (48000, "aac", "mp4"))):
            name = f"click{n}.{ext}"
            ff("-f", "lavfi", "-i", f"color=gray:s={W}x{H}:r=25:d=40", "-f", "lavfi", "-i",
               f"aevalsrc='0.8*sin(2*PI*3000*t)*lt(mod(t,0.7),0.004)':s={hz}:d=40", "-c:v", "libx264", "-preset", "ultrafast",
               "-pix_fmt", "yuv420p", "-c:a", codec, self.inp / name)
            src = self.add(f"C{n}", name, Rate(25), 1000)
            for first in (0, 61, 310, 905):
                r = self.render(plan((src,), (seg("a", 0, first, first + 50, src.source_id, media="video_audio",
                                                  audio_track_id="a1"),)))
                s = self.sound(r)
                want = [k * 0.7 - first / 25 for k in range(60) if 0.02 < k * 0.7 - first / 25 < 1.95]
                self.assertTrue(want)
                for t in want:
                    lo = max(0, int((t - 0.1) * 48000))
                    part = [abs(x) for x in s[lo:int((t + 0.1) * 48000)]]
                    at = next((i for i, x in enumerate(part) if x > 0.2), None)
                    self.assertIsNotNone(at, (hz, codec, first, t))
                    self.assertAlmostEqual((lo + at) / 48000, t, delta=0.003, msg=(hz, codec, first))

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

    def test_containers_with_offsets_and_a_damaged_source(self):
        a = self.src["S25"].path
        ff("-i", a, "-c:v", "libx264", "-bf", "3", "-g", "50", "-crf", "8", "-c:a", "aac", self.inp / "b.ts")
        ff("-itsoffset", "0.52", "-i", a, "-i", a, "-map", "0:v", "-map", "1:a", "-c", "copy", self.inp / "late.mkv")
        for sid, name, tones in (("TS", "b.ts", (800, 400)), ("LATE", "late.mkv", (1000, 600))):
            s = self.add(sid, name, Rate(25), 190)
            kw = dict(src=sid, media="video_audio", audio_track_id="a1")
            r = self.render(plan((s,), (seg("a", 0, 63, 83, **kw), seg("b", 20, 0, 20, **kw))))
            self.assertEqual(self.numbers(r), [*range(63, 83), *range(20)])
            sound = self.sound(r)
            self.assertAlmostEqual(self.power(sound, 0.3 if sid == "TS" else 0.1, tones[0]), 0.4, delta=0.06)
            self.assertAlmostEqual(self.power(sound, 1.5, tones[1]), 0.4, delta=0.06)
        # Frames missing in the middle are refused, also where slower sources repeat frames anyway.
        holes = self.inp / "holes.mkv"
        ff("-i", a, "-vf", "select='not(between(n,30,31))'", "-fps_mode", "passthrough", "-an", "-c:v", "libx264", holes)
        s = self.add("HOLES", "holes.mkv", Rate(25), 188, has_audio=False)
        for rate in (Rate(25), Rate(60), Rate(10)):
            with mock.patch.object(media, "_check_frames"):
                r = render_plan(plan((s,), (seg("a", 0, 20, 45, "HOLES"),), rate=rate), self.out / "h.mp4",
                                allowed_output_roots=[self.out])
            self.assertEqual(codes(r), ["FRAME_COUNT_MISMATCH"], rate)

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
        own = self.tmp / "own temp"         # other renders on this machine use the shared one at the same time
        own.mkdir()
        p = mock.patch.object(tempfile, "tempdir", str(own))
        p.start()
        self.addCleanup(p.stop)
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
        self.assertEqual(list(own.iterdir()), [])
        first = self.render(ok)
        r = render_plan(ok, first.path, allowed_output_roots=[self.out])
        self.assertEqual(codes(r), ["OUTPUT_EXISTS"])
        again = render_plan(ok, first.path, allowed_output_roots=[self.out], overwrite=True, verify_sources=False)
        self.assertTrue(again.ok)
        self.assertEqual((codes(again), again.sources_checked), (["SOURCES_NOT_CHECKED"], False))
        self.assertEqual(hashlib.sha256(Path(again.path).read_bytes()).hexdigest(), again.sha256)


if __name__ == "__main__":
    unittest.main()
