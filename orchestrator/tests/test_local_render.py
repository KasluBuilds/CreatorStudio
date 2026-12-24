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
        for sid, name, rate, n in (("S25", "a25.mp4", "25", 190), ("S2997", "a2997.mp4", "30000/1001", 190),
                                   ("S50", "a50.mkv", "50", 190)):
            lum = "if(lt(X,W/2),30+15*mod(N,14),30+15*floor(N/14))"
            ff("-f", "lavfi", "-i", f"nullsrc=s={W}x{H}:r={rate},geq=lum='{lum}':cb=128:cr=128,trim=end_frame={n}",
               "-f", "lavfi", "-i", tone, "-c:v", "libx264", "-crf", "8", "-g", "30", "-pix_fmt", "yuv420p", "-c:a",
               "aac", "-shortest", cls.inp / name)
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
        a.frombytes(ff("-i", r.path, "-map", "0:a", "-ac", "1", "-f", "f32le", "-"))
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
