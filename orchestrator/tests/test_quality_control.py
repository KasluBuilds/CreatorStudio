"""Tests for quality_control (T-QC-001). Synthetic media only, made with ffmpeg in a temp directory; no Resolve."""
import hashlib
import json
import math
import shutil
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edit_plan import (SCHEMA_VERSION, Caption, EditPlan, ExportTarget, PlanMeta, QCExpectation, Rate, Rationale,
                       Segment, SourceEntry, TimelineSettings, Track, Transform, TranscriptRange, Transition, validate_plan)
from quality_control import qc as qc_module
from quality_control import (CHECKS, HUMAN_REVIEW, RULES, QCThresholds, extract_frames, media, render_markdown,
                             revision_loop, run_qc)
from quality_control import content_checks
from quality_control.content_checks import compare_cells, compare_levels
from quality_control.correctors import CORRECTORS, Correction, propose, spoken_content
from quality_control.plan_map import PlanMap
from quality_control.report import SEVERITIES

HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
R = Rationale("test item", "b1")
FAKE = "C:\\Synth\\a.mp4"
TEXT = "hello there my friend"


def source(sid="S1", path=FAKE, digest="a" * 64, frames=150, origin="creator_recording", **kw):
    return SourceEntry(sid, path, Rate(25), frames, digest, origin, **kw)


def seg(sid, at, first, end, src="S1", **kw):
    d = dict(segment_id=sid, purpose="dialogue", track_id="v1", record_in=at, rationale=R, source_id=src,
             source_in=first, source_out=end, range_convention="exclusive_out", media="video_audio",
             audio_track_id="a1", speaker="creator")
    return Segment(**{**d, **kw})


def music(sid, at, first, end, src="M1", **kw):
    return seg(sid, at, first, end, src, **{**dict(purpose="music", track_id="a2", media="audio", audio_track_id=None,
                                                   speaker="none"), **kw})


def cap(cid, at, frames, text=TEXT, track="v2", ref=(0, 50)):
    return Caption(cid, text, track, at, frames, R, TranscriptRange("S1", *ref))


def plan_of(*segments, sources=(source(),), size=(160, 90), **kw):
    tracks = (Track("v1", "video", 1), Track("a1", "audio", 1), Track("v2", "video", 2), Track("a2", "audio", 2),
              Track("v3", "video", 3))
    return EditPlan(version=SCHEMA_VERSION, meta=PlanMeta("proj", "plan-1", "tester"),
                    timeline=TimelineSettings("Cut", Rate(25), *size), sources=tuple(sources), tracks=tracks,
                    segments=segments or (seg("s1", 0, 0, 50), seg("s2", 50, 60, 110)), **kw)


# the comparison with the originals needs real files (RealMediaTests); offline tests are about everything else
OFFLINE_CHECKS = tuple(c for c in CHECKS if c.check_id not in ("picture_content", "sound_content"))
TRANSCRIPT = {"S1": [{"start_frame": 0, "end_frame": 50, "text": TEXT},
                     {"start_frame": 60, "end_frame": 110, "text": "and this is the second one"}]}


def fake_tools(frames=100, width=160, height=90, extra_log="", **video):
    """A runner that answers like ffprobe and ffmpeg for a healthy file."""
    seconds = frames / 25
    streams = [{"codec_type": "video", "codec_name": "h264", "pix_fmt": "yuv420p", "width": width, "height": height,
                "sample_aspect_ratio": "1:1", "r_frame_rate": "25/1", "avg_frame_rate": "25/1", "start_time": "0",
                "duration": str(seconds), **video},
               {"codec_type": "audio", "codec_name": "aac", "sample_rate": "48000", "channels": 1, "start_time": "0",
                "duration": str(seconds)}]
    doc = {"streams": streams, "format": {"format_name": "mov,mp4,m4a", "tags": {"major_brand": "isom"}}}
    levels = "".join(f"frame:{i} pts:0 pts_time:{i / 10}\nlavfi.astats.1.Peak_level=-10\n"
                     "lavfi.astats.Overall.Peak_level=-10\nlavfi.astats.Overall.RMS_level=-16\n"
                     for i in range(int(seconds * 10)))
    log = (f"{extra_log}\n[info] frame={frames:5d} fps=0\n[x] [info] Summary:\n  Integrated loudness:\n    I: -16.0 LUFS\n"
           "  Loudness range:\n    LRA:  2.0 LU\n  True peak:\n    Peak:  -9.0 dBFS\n")
    calls = []

    def runner(args, **kw):
        calls.append((args, kw))
        probing = "-show_streams" in args
        return SimpleNamespace(returncode=0, stdout=json.dumps(doc) if probing else levels, stderr="" if probing else log)
    runner.calls = calls
    return runner


class OfflineTests(unittest.TestCase):
    """No ffmpeg needed: rules, plan checks, correctors, the loop and the report."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.file = self.dir / "r.mp4"
        self.file.write_bytes(b"x")

    def qc(self, plan, path=None, runner=None, **kw):
        d = dict(verify_sources=False, transcript=TRANSCRIPT, runner=runner or fake_tools(
            validate_plan(plan, backend="local").total_duration_frames, plan.timeline.width, plan.timeline.height))
        with mock.patch.object(qc_module, "CHECKS", OFFLINE_CHECKS):
            return run_qc(plan, path or self.file, **{**d, **kw})

    def only(self, report, code):
        found = [i for i in report.issues if i.code == code]
        self.assertEqual(len(found), 1, report.codes())
        return found[0]

    def test_rules_table_is_complete(self):
        for code, rule in RULES.items():
            self.assertIn(rule.severity, SEVERITIES, code)
            self.assertTrue(rule.corrector is None or rule.corrector in CORRECTORS, code)
        for value in QCThresholds().describe().values():
            self.assertIn("implementer default", value["basis"])
        self.assertEqual(QCThresholds(caption_min_s=2).describe()["caption_min_s"]["basis"], "set by the caller")

    def test_clean_report_passes_and_lists_everything(self):
        runner = fake_tools()
        rep = self.qc(plan_of(), runner=runner)
        self.assertEqual((rep.verdict, rep.codes()), ("pass", []), rep.not_run_required)
        self.assertEqual([c.check_id for c in rep.checks], [c.check_id for c in OFFLINE_CHECKS])
        self.assertEqual(rep.check("originals_unchanged").status, "not_run")
        self.assertEqual(rep.human_review, HUMAN_REVIEW)
        json.dumps(rep.to_dict(), allow_nan=False)
        for args, kw in runner.calls:
            self.assertIs(kw["shell"], False)
            self.assertGreater(kw["timeout"], 0)
            self.assertIsInstance(args, list)
            self.assertEqual(args[args.index("-protocol_whitelist") + 1], "file,pipe")

    def test_missing_tools_are_never_a_pass(self):
        with mock.patch.object(media.shutil, "which", return_value=None):
            rep = run_qc(plan_of(), self.file, verify_sources=False, transcript=TRANSCRIPT)
        self.assertEqual(rep.verdict, "incomplete")
        for cid in ("container_codec", "frame_count", "full_decode", "black_frames", "silence", "loudness"):
            self.assertEqual(rep.check(cid).status, "not_run")
            self.assertIn("not found", rep.check(cid).reason)
        self.assertIn("not found", render_markdown(rep))

        def slow(args, **kw):
            raise subprocess.TimeoutExpired(args, kw["timeout"])
        rep = self.qc(plan_of(), runner=slow)
        self.assertEqual(rep.verdict, "incomplete")
        self.assertIn("did not finish", rep.check("full_decode").reason)

    def test_final_profile_needs_the_originals_check(self):
        rep = self.qc(plan_of(), profile="final")
        self.assertEqual((rep.verdict, rep.check("originals_unchanged").required), ("incomplete", True))

    def test_missing_file_still_checks_the_plan(self):
        rep = run_qc(plan_of(), None, verify_sources=False)
        self.only(rep, "FILE_MISSING")
        self.assertEqual(rep.verdict, "fail")
        self.assertEqual(rep.check("full_decode").status, "not_run")
        self.assertEqual(rep.check("plan_valid").status, "passed")

    def test_unusable_plan_gives_issues_not_a_traceback(self):
        broken = plan_of(seg("s1", 0, 0, 50, src="nope"), seg("s2", -5, None, None))
        rep = self.qc(broken, runner=fake_tools())
        self.assertEqual(rep.verdict, "fail")
        self.assertIn("PLAN_INVALID", rep.codes())
        self.assertIn("not usable", rep.check("black_frames").reason)
        self.assertIn("malformed", self.qc(plan_of(captions=(cap("c1", 0, 50),)), transcript={"S1": [{"text": 3}]})
                      .check("captions_quote_transcript").reason)

    def test_detections_are_read_against_the_plan(self):
        log = ("[x] [info] black_start:0.4 black_end:2.4 black_duration:2\n"
               "[x] [info] lavfi.freezedetect.freeze_start: 0.4\n[x] [info] silence_start: 1\n"
               "[x] [info] silence_end: 2.4 | silence_duration: 1.4")
        gap = plan_of(seg("s1", 0, 0, 25), seg("s2", 50, 60, 110))           # planned hole: frames 25 to 49
        rep = self.qc(gap, runner=fake_tools(100, extra_log=log))
        black = [i.frame_range for i in rep.issues if i.code == "BLACK_UNPLANNED"]
        self.assertEqual(black, [(10, 25), (50, 60)])                       # only where footage is planned
        self.assertEqual([i.segment_ids for i in rep.issues if i.code == "BLACK_UNPLANNED"], [("s1",), ("s2",)])
        self.assertIn({"start": 25, "end": 50, "why": "the plan has no footage here"},
                      rep.check("black_frames").measured["explained"])
        self.assertEqual(rep.check("base_track_gaps").status, "passed")      # a long gap is a choice, and is listed
        self.assertEqual(rep.check("base_track_gaps").measured["planned_gaps"][0]["start"], 25)
        # the freeze that is not black lasts to the end of the file; 25 fps, frames 60 to 99
        self.assertEqual(self.only(rep, "FROZEN_UNPLANNED").frame_range, (60, 100))

    def test_silence_uses_the_transcript_without_the_original(self):
        log = "[x] [info] silence_start: 0\n[x] [info] silence_end: 1.6 | silence_duration: 1.6"
        words = self.only(self.qc(plan_of(), runner=fake_tools(extra_log=log)), "SILENCE_IN_DIALOGUE")
        self.assertEqual((words.frame_range, words.segment_ids, words.severity), ((0, 40), ("s1",), "blocker"))
        pause = {"S1": [{"start_frame": 45, "end_frame": 110, "text": "later"}]}
        rep = self.qc(plan_of(), runner=fake_tools(extra_log=log), transcript=pause)
        self.assertNotIn("SILENCE_IN_DIALOGUE", rep.codes())
        self.assertIn("recorded pause", rep.check("silence").measured["explained"][0]["why"])
        unknown = self.only(self.qc(plan_of(), runner=fake_tools(extra_log=log), transcript=None), "SILENCE_IN_DIALOGUE")
        self.assertLess(unknown.confidence, words.confidence)

    def test_a_defect_across_a_cut_is_not_lost(self):
        log = "[x] [info] silence_start: 1.64\n[x] [info] silence_end: 2.32 | silence_duration: 0.68"
        rep = self.qc(plan_of(), runner=fake_tools(extra_log=log))            # 9 frames before the cut, 8 after it
        self.assertEqual([i.frame_range for i in rep.issues if i.code == "SILENCE_IN_DIALOGUE"], [(41, 50), (50, 58)])

    def test_still_and_dip_to_black_are_planned(self):
        log = "[x] [info] lavfi.freezedetect.freeze_start: 0\n[x] [info] black_start:1.88 black_end:2.08 black_duration:0.2"
        still = source("I1", "C:\\Synth\\i.png", origin="graphic", is_still=True, has_audio=False, asset_id="x",
                       rights="generated_local")
        dip = (Transition("t1", "dip_to_black", "s1", "s2", 10, R),)
        p = plan_of(seg("s1", 0, 0, 50, "I1", purpose="b_roll", media="video", audio_track_id=None, speaker="none"),
                    seg("s2", 50, 0, 100, "I1", purpose="b_roll", media="video", audio_track_id=None, speaker="none"),
                    sources=(still,), transitions=dip)
        rep = self.qc(p, runner=fake_tools(150, extra_log=log))
        self.assertEqual([c for c in rep.codes() if c != "AUDIO_UNEXPECTED"], [])

    def test_file_properties(self):
        for change, code in (({"width": 176}, "ASPECT_WRONG"), ({"sample_aspect_ratio": "4:3"}, "ASPECT_WRONG"),
                             ({"r_frame_rate": "30/1"}, "FRAME_RATE_WRONG"),
                             ({"avg_frame_rate": "24/1"}, "FRAME_RATE_VARIABLE"), ({"codec_name": "vp9"}, "VIDEO_CODEC_WRONG"),
                             ({"pix_fmt": "yuv444p"}, "PIXEL_FORMAT_UNSUPPORTED"), ({"duration": "3.0"}, "AV_LENGTH_DIFFERENCE"),
                             ({"start_time": "0.2"}, "AV_START_OFFSET")):
            with self.subTest(code=code, change=change):
                self.only(self.qc(plan_of(), runner=fake_tools(**change)), code)
        half = fake_tools(width=80, height=44)                              # a scaled review copy with even sizes
        self.assertEqual(self.qc(plan_of(), runner=half).check("frame_size").status, "passed")
        self.only(self.qc(plan_of(), runner=half, profile="final"), "FRAME_SIZE_WRONG")
        mov = plan_of(exports=(ExportTarget("e1", "C:\\Synth\\Out", "final", "mov", "H265"),))
        self.assertLessEqual({"CONTAINER_WRONG", "VIDEO_CODEC_WRONG"}, set(self.qc(mov, profile="final").codes()))

    def test_caption_checks(self):
        p = plan_of(captions=(cap("flash", 0, 8), cap("fast", 20, 25, "a" * 20), cap("long", 60, 10, "x " * 60)))
        rep = self.qc(p)
        by = {(i.code, i.caption_ids) for i in rep.issues}
        self.assertLessEqual({("CAPTION_FLASH", ("flash",)), ("CAPTION_UNREADABLE", ("flash",)),
                              ("CAPTION_FAST", ("fast",)), ("CAPTION_UNREADABLE", ("long",)),
                              ("CAPTION_TOO_MANY_LINES", ("long",)), ("CAPTION_NOT_QUOTED", ("fast",))}, by)
        self.assertNotIn(("CAPTION_NOT_QUOTED", ("flash",)), by)
        rep = self.qc(p, transcript=None)
        self.assertEqual(rep.check("captions_quote_transcript").status, "not_run")
        self.assertTrue(rep.check("captions_quote_transcript").required)

    def test_words_spoken_fast_may_be_shown_as_fast(self):
        def codes(*captions, said=None):
            heard = {"S1": [{"start_frame": 0, "end_frame": 50, "text": said or captions[0].text}]}
            return sorted(i.code for i in self.qc(plan_of(captions=captions), transcript=heard).issues if i.check_id == "caption_timing")
        self.assertEqual(codes(cap("c1", 0, 50, "a" * 56)), ["CAPTION_FAST"])                # 28 letters a second, the whole time it is heard
        self.assertEqual(codes(cap("c1", 0, 50, "a" * 80)), ["CAPTION_UNREADABLE"])          # nobody talks that fast
        self.assertEqual(codes(cap("c1", 0, 25, "a" * 28)), ["CAPTION_UNREADABLE"])          # there was time to show it longer
        line = "abcdefgh ijklmnop qrstuvwx y"                                                 # 28 letters in 2 s, shown twice for 1 s each
        self.assertEqual(codes(cap("c1", 0, 25, line), cap("c2", 25, 25, line)), ["CAPTION_UNREADABLE"] * 2)
        self.assertEqual(codes(cap("c1", 0, 25, line), cap("c2", 25, 25, line + "z"), said=line), ["CAPTION_UNREADABLE"] * 2)

    def test_caption_is_shown_with_its_words(self):
        def codes(*captions, plan=None):
            rep = self.qc(plan_of(*(plan or ()), captions=captions))
            return sorted({i.code for i in rep.issues if i.check_id == "caption_sync"})
        self.assertEqual(codes(cap("c1", 0, 50)), [])                         # heard at frames 0 to 49
        self.assertEqual(codes(cap("c1", 55, 40)), ["CAPTION_OUT_OF_SYNC"])
        self.assertEqual(codes(cap("c1", 40, 50)), ["CAPTION_SYNC_LOOSE"])    # ends 1.6 s after its words
        second = (seg("s2", 0, 60, 110),)
        self.assertEqual(codes(cap("c1", 0, 40), plan=second), ["CAPTION_NOT_HEARD"])
        self.assertEqual(codes(cap("c1", 0, 40, "and this is", ref=(60, 110)), plan=second), [])
        # there is room up to frame 100, but the words end at frame 20
        early = plan_of(seg("s1", 0, 0, 20), seg("s2", 20, 60, 140), captions=(cap("c1", 15, 8, "a" * 80, ref=(0, 20)),))
        self.assertIsNone(self.fix(early, "CAPTION_FLASH"))

    def test_plan_expectations_are_decided_or_handed_over(self):
        kinds = ("sources_unmodified", "captions_match_transcript", "custom")
        p = plan_of(captions=(cap("c1", 0, 50),),
                    qc_expectations=(*(QCExpectation(k[:9], k, "the joke lands") for k in kinds),
                                     QCExpectation("size", "resolution", "", {"width": 160, "height": 90})))
        rep = self.qc(p)
        self.assertEqual([e["status"] for e in rep.expectations], ["not_run", "passed", "needs_person", "passed"])
        self.assertIn("(custom): the joke lands", render_markdown(rep))
        wrong = replace(p, captions=(cap("c1", 0, 50, "ello there"),))         # part of a word is not a quote
        self.assertEqual(self.qc(wrong).expectations[1]["status"], "failed")

    def test_empty_end_of_a_base_track(self):
        tail = plan_of(seg("s1", 0, 0, 50), seg("a", 50, 50, 53, media="audio", track_id="a1", audio_track_id=None))
        issue = self.only(self.qc(tail), "SHORT_GAP")
        self.assertEqual((issue.frame_range, issue.auto_correction_safe), ((50, 53), False))

    def test_text_boxes_wide_and_tall(self):
        for size in ((1920, 1080), (1080, 1920)):
            with self.subTest(size=size):
                self.assertNotIn("TEXT_OUTSIDE_SAFE_AREA", self.qc(plan_of(size=size, captions=(cap("c1", 0, 50),))).codes())
        long = plan_of(size=(1920, 1080), captions=(cap("c1", 0, 50, "word " * 20),))
        self.assertIn("CAPTION_LINE_LONG", self.qc(long, backend="resolve").codes())       # Text+ does not break lines
        self.assertIn("TEXT_OUTSIDE_FRAME", self.qc(long, backend="resolve").codes())
        self.assertNotIn("TEXT_OUTSIDE_FRAME", self.qc(long).codes())
        low = seg("t1", 0, None, None, None, purpose="title", track_id="v3", range_convention=None, audio_track_id=None,
                  speaker="none", title_text="Hi", title_duration_frames=40, title_position="lower_third")
        self.assertIn("TEXT_OUTSIDE_SAFE_AREA", self.qc(plan_of(*plan_of().segments, low, size=(1080, 1920))).codes())
        self.assertNotIn("TEXT_OUTSIDE_SAFE_AREA", self.qc(plan_of(*plan_of().segments, low, size=(1920, 1080))).codes())

    def test_sentence_cuts(self):
        def codes(*segments):
            return sorted(c for c in self.qc(plan_of(*segments)).codes() if c.startswith("SENTENCE"))
        self.assertEqual(codes(seg("s1", 0, 0, 50), seg("s2", 50, 60, 110)), [])
        self.assertEqual(codes(seg("s1", 0, 15, 50)), ["SENTENCE_START_REMOVED"])
        self.assertEqual(codes(seg("s1", 0, 0, 35)), ["SENTENCE_END_REMOVED"])
        self.assertEqual(codes(seg("s1", 0, 0, 20), seg("s2", 20, 35, 50)), ["SENTENCE_INNER_CUT"])
        self.assertEqual(codes(seg("s1", 0, 0, 25), seg("s2", 25, 25, 50)), [])       # split, nothing removed
        self.assertEqual(codes(seg("s1", 0, 4, 47)), [])                              # inside the tolerance
        rep = self.qc(plan_of(seg("s1", 0, 0, 50), seg("s2", 50, 60, 90)))
        self.assertEqual(self.only(rep, "SENTENCE_END_REMOVED").frame_range, (79, 80))
        self.assertEqual(self.qc(plan_of(), transcript=None).check("dialogue_sentences").status, "not_run")

    def test_shots_rights_and_originals(self):
        roll = seg("b1", 2, 0, 60, "B1", purpose="b_roll", track_id="v2", media="video", audio_track_id=None,
                   speaker="none")
        p = plan_of(*plan_of().segments, roll, sources=(source(), source("B1", "C:\\Synth\\b.mp4",
                                                                         origin="stock_footage")))
        rep = self.qc(p)
        self.assertEqual(self.only(rep, "SHOT_FLASH").frame_range, (0, 2))   # V1 peeks out before the b-roll
        self.assertEqual(self.only(rep, "RIGHTS_NOT_CLEARED").segment_ids, ("b1",))
        self.assertNotIn("PLAN_INVALID", rep.codes())
        through = plan_of(seg("s1", 0, 0, 48), seg("s2", 48, 48, 51), seg("s3", 51, 51, 100))
        self.assertNotIn("SHOT_FLASH", self.qc(through).codes())             # the picture just continues
        original = self.dir / "a.mp4"
        original.write_bytes(b"original")
        good = hashlib.sha256(b"original").hexdigest()
        for digest, path, code in ((good, original, None), ("b" * 64, original, "ORIGINAL_CHANGED"),
                                   (good, self.dir / "gone.mp4", "ORIGINAL_MISSING")):
            rep = self.qc(plan_of(sources=(source(path=str(path), digest=digest),)), verify_sources=True)
            self.assertEqual([c for c in rep.codes() if c.startswith("ORIGINAL")], [code] if code else [])
        self.assertEqual(original.read_bytes(), b"original")

    # ------------------------------------------------------------ correctors
    def fix(self, plan, code, backend="local"):
        issue = next(i for i in self.qc(plan, backend=backend).issues if i.code == code)
        c = propose(plan, issue, backend)
        self.assertEqual(issue.auto_correction_safe, c is not None)
        if c:
            self.assertFalse([e.code for e in validate_plan(c.plan, backend=backend).errors
                              if e.code != "EXPORT_NOT_ALLOWLISTED"])
            self.assertEqual(spoken_content(c.plan), spoken_content(plan))
        return c

    def test_extend_caption(self):
        c = self.fix(plan_of(captions=(cap("c1", 0, 8),)), "CAPTION_FLASH")
        self.assertEqual(c.plan.captions[0].duration_frames, math.ceil(len(TEXT) / 17 * 25))
        self.assertIsNone(self.fix(plan_of(captions=(cap("c1", 0, 8), cap("c2", 10, 40))), "CAPTION_FLASH"))
        self.assertIsNone(self.fix(plan_of(captions=(cap("c1", 95, 5),)), "CAPTION_FLASH"))      # the picture ends

    def test_trim_overlap(self):
        c = self.fix(plan_of(captions=(cap("c1", 0, 43), cap("c2", 40, 40))), "CAPTION_OVERLAP")
        self.assertEqual([x.duration_frames for x in c.plan.captions], [40, 40])
        self.assertIsNone(self.fix(plan_of(captions=(cap("c1", 0, 60), cap("c2", 40, 40))), "CAPTION_OVERLAP"))
        # on different tracks the validator sees nothing, the viewer does
        self.assertIsNotNone(self.fix(plan_of(captions=(cap("c1", 0, 43), cap("c2", 40, 40, track="v3"))), "CAPTION_OVERLAP"))

    def test_close_gap(self):
        expect = (QCExpectation("q1", "total_duration_frames", "", {"frames": 103}),)
        p = plan_of(seg("s1", 0, 0, 50), seg("s2", 53, 60, 110), captions=(cap("c1", 60, 40),), qc_expectations=expect)
        for backend in ("local", "resolve"):
            c = self.fix(p, "SHORT_GAP", backend)
            self.assertEqual([s.record_in for s in c.plan.segments], [0, 50])
            self.assertEqual((c.plan.captions[0].record_in, c.plan.qc_expectations[0].expected), (57, {"frames": 100}))
        # speech across the hole: closing it would move the picture against its sound
        split = plan_of(seg("s1", 0, 0, 50, media="video", audio_track_id=None, purpose="b_roll"),
                        seg("s2", 53, 53, 100, media="video", audio_track_id=None, purpose="b_roll"),
                        seg("a", 0, 0, 100, media="audio", track_id="a1", audio_track_id=None))
        self.assertIsNone(self.fix(split, "SHORT_GAP"))

    def test_gain_is_only_for_the_local_backend(self):
        def loud(args, **kw):
            out = fake_tools()(args, **kw)
            out.stdout = out.stdout.replace("Overall.Peak_level=-10", "Overall.Peak_level=1.5")
            return out
        issue = next(i for i in self.qc(plan_of(), runner=loud).issues if i.code == "AUDIO_CLIPPING"
                     and "s2" in i.segment_ids)
        self.assertTrue(issue.auto_correction_safe)
        fixed = propose(plan_of(), issue, "local").plan
        self.assertEqual([s.audio_gain_db for s in fixed.segments], [None, -3])
        self.assertIsNone(propose(plan_of(), issue, "resolve"))
        self.assertFalse(next(i for i in self.qc(plan_of(), runner=loud, backend="resolve").issues
                              if i.code == "AUDIO_CLIPPING").auto_correction_safe)

    def test_dead_channel_and_loudness(self):
        def quiet(args, **kw):
            out = fake_tools()(args, **kw)
            out.stdout = out.stdout.replace("lavfi.astats.1.Peak_level=-10",
                                            "lavfi.astats.1.Peak_level=-10\nlavfi.astats.2.Peak_level=-inf")
            out.stderr = out.stderr.replace("I: -16.0", "I: -31.5").replace("LRA:  2.0", "LRA:  25.0")
            return out
        rep = self.qc(plan_of(), runner=quiet)
        self.assertEqual(sorted(rep.codes()), ["CHANNEL_SILENT", "LOUDNESS_LOW", "LOUDNESS_RANGE_WIDE"])
        self.assertIn("[2] of 2", self.only(rep, "CHANNEL_SILENT").evidence)

    def test_a_corrector_may_not_touch_speech(self):
        p = plan_of(captions=(cap("c1", 0, 8),))
        issue = self.only(self.qc(p), "CAPTION_FLASH")

        def bad(new):
            return {"extend_caption": lambda plan, i: Correction("extend_caption", i.issue_id, "x",
                                                                 ({"item": "x", "field": "y", "before": 1, "after": 2},), new)}
        swapped = replace(p, segments=(seg("s1", 50, 0, 50), seg("s2", 0, 60, 110)))
        reworded = replace(p, captions=(replace(p.captions[0], text="hello"),))
        dropped = replace(p, segments=p.segments[:1])
        invalid = replace(p, segments=(*p.segments, music("m1", -1, 0, 5, "S1")))
        for new in (swapped, reworded, dropped, invalid, p):
            self.assertIsNone(propose(p, issue, "local", bad(new)))

    # ------------------------------------------------------------------ loop
    def loop(self, plan, render=None, **kw):
        def write(p, n):
            path = self.dir / f"round{n}.mp4"
            path.write_bytes(b"x")
            return path
        return revision_loop(plan, render or write, qc=lambda p, path: self.qc(p, path) if path else
                             run_qc(p, None, transcript=TRANSCRIPT, verify_sources=False), **kw)

    def test_loop_corrects_and_passes(self):
        p = plan_of(captions=(cap("c1", 0, 43), cap("c2", 40, 8)))
        res = self.loop(p)
        self.assertEqual((res.stopped_because, res.report.verdict, len(res.rounds)), ("passed", "pass", 2))
        self.assertEqual({c.corrector for c in res.rounds[1].corrections}, {"trim_caption_overlap", "extend_caption"})
        self.assertTrue(res.rounds[1].improved and res.render_is_current)
        json.dumps(res.to_dict(), allow_nan=False)

    def test_loop_stop_reasons(self):
        self.assertEqual(self.loop(plan_of(), max_rounds=1).stopped_because, "passed")
        stuck = self.loop(plan_of(seg("s1", 0, 15, 50)))
        self.assertEqual((stuck.stopped_because, len(stuck.rounds)), ("no_safe_correction", 1))
        self.assertEqual([i.code for i in stuck.unresolved], ["SENTENCE_START_REMOVED"])
        flash = plan_of(captions=(cap("c1", 0, 8),))
        self.assertEqual(self.loop(flash, max_rounds=1).stopped_because, "max_rounds")
        with self.assertRaises(ValueError):
            self.loop(flash, max_rounds=0)

    def test_loop_never_repeats_a_change_that_did_not_help(self):
        p = plan_of(captions=(cap("c1", 0, 8),))
        first = self.qc(p)
        seen = []

        def same_result(plan, path):
            seen.append(plan)
            return first
        def one_path(plan, n):
            self.file.write_bytes(b"x" * n)
            return self.file
        res = revision_loop(p, one_path, qc=same_result, max_rounds=10)
        self.assertEqual((res.stopped_because, len(seen)), ("no_improvement", 2))
        self.assertEqual(res.plan, p)                                       # the change that did not help is dropped
        self.assertFalse(res.render_is_current)                             # round 2 wrote over the same file
        self.assertIs(res.rounds[1].improved, False)

    def test_a_file_spoiled_by_a_failed_round_is_not_current(self):
        def spoils(plan, n):
            self.file.write_bytes(b"good" if n == 1 else b"half")
            if n > 1:
                raise RuntimeError("stopped halfway")
            return self.file
        res = self.loop(plan_of(captions=(cap("c1", 0, 8),)), spoils)
        self.assertEqual((res.stopped_because, res.render_is_current), ("no_improvement", False))
        self.assertTrue(self.loop(plan_of(seg("s1", 0, 15, 50))).render_is_current)

    def test_content_that_cannot_be_compared_is_not_a_pass(self):
        rep = run_qc(plan_of(sources=(source(path=str(self.dir / "gone.mp4")),)), self.file, transcript=TRANSCRIPT,
                     verify_sources=False, runner=fake_tools())
        self.assertEqual(rep.verdict, "incomplete")
        self.assertEqual(rep.check("sound_content").status, "not_run")

    def test_comparisons(self):
        ramp = [i % 200 for i in range(576)]
        self.assertFalse(compare_cells([x * 0.7 + 20 for x in ramp], ramp).clear)     # a grade is not other content
        self.assertTrue(compare_cells(ramp[::-1], ramp).clear)
        self.assertTrue(compare_cells([0] * 576, ramp).clear)
        self.assertTrue(compare_cells([0] * 576, [200] * 576).clear)
        self.assertFalse(compare_cells([0] * 576, [16] * 576).clear)
        beat = [1e6 if i // 7 % 3 else 1e3 for i in range(100)]
        wide = [0.0] * 15 + beat + [0.0] * 15
        same = compare_levels([wide], [beat])
        self.assertEqual((round(same.correlation, 2), same.lag_s), (1.0, 0.0))
        late = compare_levels([[0.0] * 10 + wide[:-10]], [beat])
        self.assertEqual(round(late.lag_s, 2), 0.2)
        self.assertIsNone(compare_levels([wide], [[0.0] * 100]))

    def test_loop_survives_a_failing_renderer(self):
        def refuses_overlaps(plan, n):
            if not validate_plan(plan, backend="local").ok:
                raise RuntimeError("plan refused")
            return self.file
        res = self.loop(plan_of(captions=(cap("c1", 0, 43), cap("c2", 40, 40))), refuses_overlaps)
        self.assertEqual((res.stopped_because, res.rounds[0].render_error), ("passed", "RuntimeError: plan refused"))

        def always_fails(plan, n):
            raise OSError("disk full")
        res = self.loop(plan_of(), always_fails)
        self.assertEqual((res.stopped_because, res.report.verdict), ("no_safe_correction", "fail"))

    def test_fewer_checks_are_no_improvement(self):
        p = plan_of(captions=(cap("c1", 0, 8),))
        full = self.qc(p)
        with mock.patch.object(media.shutil, "which", return_value=None):
            blind = run_qc(replace(p, captions=()), self.file, verify_sources=False, transcript=TRANSCRIPT)
        reports = iter((full, blind))
        res = revision_loop(p, lambda plan, n: self.file, qc=lambda plan, path: next(reports))
        self.assertIs(res.report, full)
        self.assertEqual(res.stopped_because, "no_improvement")

    def test_markdown(self):
        rep = self.qc(plan_of(captions=(cap("c1", 0, 8, "<b>*x*</b> | y"),)), transcript=None)
        text = render_markdown(rep)
        self.assertTrue(text.startswith("# Quality control: FAIL"))
        self.assertLess(text.index("CAPTION_FLASH"), text.index("## Not checked"))
        self.assertIn("(required): no transcript was given", text)
        self.assertIn("## For a person to judge", text)
        self.assertNotIn("<b>", text)


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg and ffprobe are needed")
class RealMediaTests(unittest.TestCase):
    """Real defects in real files. Sources and renders are 160x90, a few seconds."""

    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.dir = Path(tmp.name)
        cls.count = 0
        moving, tone = "testsrc2=s=160x90:r=25:d=6", "sine=f=440:r=48000:d=6,volume=2"
        cls.src = cls.make("src", moving, tone)
        # what a camera may really record: black 1-2 s, a stopped picture 2.4-4.4 s, a pause 4.4-5.4 s
        cls.odd = cls.make("odd", moving + ",drawbox=enable='between(n,25,49)':color=black:t=fill,"
                                           "loop=loop=50:size=1:start=60,trim=end_frame=150",
                           tone + ",volume=0:enable='between(t,4.4,5.4)'")
        cls.hot = cls.make("hot", moving, "sine=f=440:r=48000:d=6,volume=12")

    @classmethod
    def ff(cls, *args):
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-nostdin", "-y", *map(str, args)], check=True,
                       timeout=60, capture_output=True)

    @classmethod
    def make(cls, name, video, audio):
        path = cls.dir / f"{name}.mp4"
        cls.ff("-f", "lavfi", "-i", video, "-f", "lavfi", "-i", audio, "-pix_fmt", "yuv420p", "-c:v", "libx264",
               "-preset", "ultrafast", "-c:a", "aac", "-shortest", path)
        return path

    def test_more_than_a_hundred_chosen_frames(self):
        """ffmpeg refuses a sum of 101 terms, so every video with more than 100 captions could never pass."""
        for chosen in ([], [7], list(range(0, 150)), [*range(0, 150, 3), *range(1000, 4000)]):
            with self.subTest(chosen=len(chosen)):
                graph = f"[0:V:0]select='{content_checks.frame_choice(chosen or [0])}',scale=2:2,format=gray[o]"
                want = sum(n < 150 for n in chosen or [0])
                self.assertEqual(len(media.decode_raw(str(self.src), graph, "rawvideo")), 4 * want)
        self.assertEqual(content_checks.frame_choice([]), "0")

    @staticmethod
    def entry(sid, path, **kw):
        return source(sid, str(path), hashlib.sha256(Path(path).read_bytes()).hexdigest(), **kw)

    def plan(self, *segments, path=None, **kw):
        return plan_of(*segments, sources=(self.entry("S1", path or self.src),), **kw)

    def render(self, plan, n=0, *, vf="null", af="anull", out=()):
        """The smallest renderer that serves: V1 and A1 segments, holes as black and silence, gain; then a defect."""
        type(self).count += 1
        target = self.dir / f"render{self.count}.mp4"
        m = PlanMap(plan, validate_plan(plan, backend="local").total_duration_frames)
        parts, at, args = [], 0, []
        for s in sorted(m.video, key=lambda s: s.start):
            if s.start > at:
                parts.append((f"color=black:s=160x90:r=25:d={(s.start - at) / 25}",
                              f"anullsrc=r=48000:cl=mono:d={(s.start - at) / 25}"))
            a, b = s.segment.source_in / 25, s.segment.source_out / 25
            k = len(args) // 2
            args += ["-i", s.source.path]
            parts.append((f"[{k}:v]trim={a}:{b},setpts=PTS-STARTPTS",
                          f"[{k}:a]atrim={a}:{b},asetpts=PTS-STARTPTS,volume={s.segment.audio_gain_db or 0}dB"))
            at = s.end
        graph = ";".join(f"{v}[v{i}];{a}[a{i}]" for i, (v, a) in enumerate(parts))
        joined = "".join(f"[v{i}][a{i}]" for i in range(len(parts)))
        self.ff(*args, "-filter_complex", f"{graph};{joined}concat=n={len(parts)}:v=1:a=1[v][a];[v]{vf}[vo];[a]{af}[ao]",
                "-map", "[vo]", "-map", "[ao]", "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "ultrafast",
                "-c:a", "aac", "-movflags", "+faststart", *out, target)
        return target

    def qc(self, plan, path, **kw):
        return run_qc(plan, path, **{**dict(transcript=TRANSCRIPT), **kw})

    def one(self, report, code):
        found = [i for i in report.issues if i.code == code]
        self.assertEqual(len(found), 1, [(i.code, i.evidence) for i in report.issues])
        return found[0]

    def test_clean_render(self):
        plan = self.plan()
        for profile in ("review", "final"):
            rep = self.qc(plan, self.render(plan), profile=profile)
            self.assertEqual((rep.verdict, rep.codes()), ("pass", []), [(i.code, i.evidence) for i in rep.issues])
            self.assertEqual(rep.check("frame_count").measured["decoded_frames"], 100)
            self.assertEqual(rep.check("originals_unchanged").status, "passed")
        small = self.qc(plan, self.render(plan, vf="scale=80:46"))
        self.assertEqual(small.check("frame_size").status, "passed")

    def test_black_section_and_single_black_frame(self):
        plan = self.plan()
        rep = self.qc(plan, self.render(plan, vf="drawbox=enable='between(n,60,79)+eq(n,20)':color=black:t=fill"))
        black = sorted(i.frame_range for i in rep.issues if i.code == "BLACK_UNPLANNED")
        self.assertEqual(black, [(20, 21), (60, 80)])
        self.assertEqual(rep.verdict, "fail")
        self.assertNotIn("FROZEN_UNPLANNED", rep.codes())

    def test_frozen_picture(self):
        plan = self.plan()
        found = self.one(self.qc(plan, self.render(plan, vf="loop=loop=39:size=1:start=55,trim=end_frame=100")),
                         "FROZEN_UNPLANNED")
        self.assertEqual(found.segment_ids, ("s2",))
        self.assertAlmostEqual(found.frame_range[0], 55, delta=6)            # the encoder still refines a stopped picture
        self.assertAlmostEqual(found.frame_range[1], 95, delta=2)
        self.assertGreater(found.confidence, 0.9)                            # the original does move there

    def test_lost_speech(self):
        plan = self.plan()
        found = self.one(self.qc(plan, self.render(plan, af="volume=0:enable='between(t,2.4,3.4)'")), "SILENCE_IN_DIALOGUE")
        self.assertEqual(found.segment_ids, ("s2",))
        self.assertAlmostEqual(found.frame_range[0], 60, delta=2)
        self.assertAlmostEqual(found.frame_range[1], 85, delta=2)

    def test_what_the_original_holds_is_not_a_defect(self):
        plan = self.plan(seg("s1", 0, 0, 150), path=self.odd)
        rep = self.qc(plan, self.render(plan), transcript=None)
        self.assertEqual(rep.codes(), [], [(i.code, i.evidence) for i in rep.issues])
        for cid in ("black_frames", "frozen_picture", "silence"):
            self.assertTrue(rep.check(cid).measured["explained"], cid)
        gap = self.plan(seg("s1", 0, 0, 50), seg("s2", 80, 60, 110))         # a planned black, silent second
        rep = self.qc(gap, self.render(gap))
        self.assertEqual(rep.codes(), [], [(i.code, i.evidence) for i in rep.issues])

    def codes(self, plan, path, **kw):
        return {i.code for i in self.qc(plan, path, **kw).issues}

    def test_other_content_than_planned(self):
        plan = self.plan()
        other = self.make("other", "testsrc=s=160x90:r=25:d=6", "anoisesrc=r=48000:d=6:a=0.1")
        wrong = {"another recording": self.plan(path=other),
                 "wrong ranges": self.plan(seg("s1", 0, 30, 80), seg("s2", 50, 95, 145)),
                 "swapped": self.plan(seg("s2", 0, 60, 110), seg("s1", 50, 0, 50))}
        for name, made_from in wrong.items():
            with self.subTest(name=name):
                found = self.codes(plan, self.render(made_from), profile="final" if name == "swapped" else "review")
                self.assertIn("PICTURE_NOT_AS_PLANNED", found)
                self.assertEqual("SOUND_NOT_AS_PLANNED" in found, name == "another recording")      # the rest is one tone
        good = self.render(plan)
        noise = self.dir / "noise.mp4"
        self.ff("-i", good, "-f", "lavfi", "-i", "anoisesrc=r=48000:d=4:a=0.01", "-map", "0:v", "-map", "1:a", "-c:v", "copy",
                "-c:a", "aac", noise)
        self.assertIn("SOUND_NOT_AS_PLANNED", self.codes(plan, noise))
        box = self.render(plan, vf="drawbox=enable='between(n,60,79)':color=black:t=fill,"
                                   "drawbox=enable='between(n,60,79)':x=60:y=75:w=40:h=10:color=white:t=fill")
        found = self.one(self.qc(plan, box), "PICTURE_NOT_AS_PLANNED")
        self.assertEqual(found.frame_range, (60, 80))

    def test_missing_b_roll_and_text_and_a_filled_gap(self):
        base = self.plan().segments
        still = self.dir / "still.png"
        self.ff("-f", "lavfi", "-i", "mandelbrot=s=320x240", "-frames:v", "1", still)
        roll = seg("b1", 60, 0, 30, "I1", purpose="b_roll", track_id="v2", media="video", audio_track_id=None, speaker="none",
                   transform=Transform(1500, 10, -5))
        plan = plan_of(*base, roll, captions=(cap("c1", 0, 50),), sources=(self.entry("S1", self.src), self.entry(
            "I1", still, origin="graphic", is_still=True, has_audio=False, asset_id="x", rights="generated_local")))
        bare = self.render(self.plan())
        rep = self.qc(plan, bare, profile="final")
        self.assertEqual(self.one(rep, "PICTURE_NOT_AS_PLANNED").segment_ids, ("b1",))
        self.assertEqual(self.one(rep, "TEXT_NOT_VISIBLE").caption_ids, ("c1",))
        full = self.dir / "full.mp4"                       # fitted: 120x90; zoomed: 180x135; moved 10 right, 5 down
        self.ff("-i", bare, "-i", still, "-filter_complex", "[1:v]scale=180:135[p];[0:v]drawbox=x=40:y=76:w=80:h=5:"
                "color=white:t=fill:enable='lt(n,50)'[b];[b][p]overlay=x=0:y=-17.5:enable='between(n,60,89)'", "-c:a", "copy",
                full)
        self.assertEqual(self.codes(plan, full, profile="final"), set())
        gap = self.plan(seg("s1", 0, 0, 50), seg("s2", 75, 60, 110))
        filled = self.render(self.plan(seg("s1", 0, 0, 75), seg("s2", 75, 60, 110)))
        self.assertLessEqual({"PICTURE_IN_GAP", "SOUND_IN_GAP"}, self.codes(gap, filled))

    def test_text_is_found_on_any_background(self):
        """White letters with a black outline average to grey, so a mean cannot see them on grey."""
        shades = [f"0x{v:02x}{v:02x}{v:02x}" for v in (0, 36, 73, 109, 146, 182, 219, 255)] + ["0x7a5230"]
        content = tuple(c for c in CHECKS if c.check_id == "picture_content")
        font = "C\\\\:/Windows/Fonts/arialbd.ttf"
        for size in ((960, 540), (540, 960), (1920, 1080), (1080, 1920)):
            w, h = size
            lines = ["spawn drowns, and you get", "green mold"] if w < h else ["spawn drowns, and you get green mold"]
            colours = ";".join(f"color={c}:s={w}x{h}:r=25:d=0.2[c{i}]" for i, c in enumerate(shades))
            bare = self.dir / f"shades{w}.mp4"
            self.ff("-filter_complex", f"{colours};{''.join(f'[c{i}]' for i in range(9))}concat=n=9[v]", "-map", "[v]",
                    "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "ultrafast", bare)
            em, y = 0.05 * min(size), 1 - (0.42 if w < h else 0.12)
            draw = ",".join(f"drawtext=fontfile={font}:text='{t.replace(',', chr(92) + ',')}':fontsize={em}:fontcolor=white:"
                            f"borderw={em * 0.07}:bordercolor=black:x=(w-tw)/2:"
                            f"y={h * y + (n - len(lines) / 2) * em * 1.15}" for n, t in enumerate(lines))
            shown = self.dir / f"shown{w}.mp4"
            self.ff("-i", bare, "-vf", draw, "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30", shown)
            plan = plan_of(seg("s1", 0, 0, 45, purpose="b_roll", media="video", audio_track_id=None, speaker="none"),
                           size=size, sources=(self.entry("S1", bare, has_audio=False),),
                           captions=tuple(cap(f"c{i}", i * 5, 5, "\n".join(lines)) for i in range(9)))
            for path, expected in ((shown, 0), (bare, 9)):
                with mock.patch.object(qc_module, "CHECKS", content):
                    rep = self.qc(plan, path, transcript=None)
                found = [i.caption_ids[0] for i in rep.issues if i.code == "TEXT_NOT_VISIBLE"]
                shares = rep.check("picture_content").measured["text_shares"]
                self.assertEqual(len(found), expected, (size, shares))
                self.assertFalse({i.code for i in rep.issues} & {"PICTURE_NOT_AS_PLANNED", "PICTURE_IN_GAP"}, size)
                self.assertTrue(all(v is not None and (v < 0.005 if expected else v > 0.1) for v in shares.values()), shares)

    def test_thin_lines_and_outlined_text_that_nobody_planned(self):
        gap = self.plan(seg("s1", 0, 0, 50), seg("s2", 75, 60, 110))
        line = self.render(gap, vf="drawbox=enable='between(n,50,74)':x=20:y=40:w=120:h=1:color=white:t=fill")
        self.one(self.qc(gap, line), "PICTURE_IN_GAP")
        grey = self.make("grey", "color=0x808080:s=640x360:r=25:d=6", "sine=f=440:r=48000:d=6,volume=2")
        plan = self.plan(seg("s1", 0, 0, 100), path=grey, size=(640, 360))
        self.assertEqual(self.codes(plan, self.render(plan), transcript=None), set())
        # fine black and white lines on half of the picture; their mean is the background's grey
        page = "geq=lum='if(lt(Y,180),if(mod(floor(Y/3),2),235,16),128)':cb=128:cr=128"
        self.assertIn("PICTURE_NOT_AS_PLANNED", self.codes(plan, self.render(plan, vf=page), transcript=None))

    def test_sound_rhythm_and_delay(self):
        beat = "volume='0.1+0.9*lt(mod(t*t,1.3),0.6)':eval=frame"
        talk = self.make("talk", "testsrc2=s=160x90:r=25:d=6", f"sine=f=440:r=48000:d=6,volume=2,{beat}")
        plan = self.plan(seg("s1", 0, 0, 100), path=talk)
        self.assertEqual(self.codes(plan, self.render(plan), transcript=None), set())
        moved = self.render(self.plan(seg("s1", 0, 40, 140), path=talk))
        self.assertIn("SOUND_NOT_AS_PLANNED", self.codes(plan, moved, transcript=None))
        late = self.render(plan, af="adelay=200,atrim=duration=4")
        self.assertIn("SOUND_SHIFTED", self.codes(plan, late, transcript=None))

    def test_a_faithful_rough_copy_never_fails(self):
        plan = self.plan()
        rough = self.render(plan, vf="scale=80:46,noise=alls=10:allf=t,eq=brightness=0.05:contrast=0.9,"
                                     "fade=out:st=3.6:d=0.4", af="volume=-3dB,afade=out:st=3.6:d=0.4", out=("-crf", "38"))
        rep = self.qc(plan, rough)
        self.assertFalse(rep.by_severity("blocker") + rep.by_severity("major"), rep.codes())

    def test_review_copy_of_a_locked_off_shot(self):
        for name, extra in (("still", ""), ("speck", ",drawbox=x=300+mod(n\\,60):y=100:w=12:h=12:color=red:t=fill")):
            shot = self.make(name, f"smptebars=s=640x360:r=25:d=6,noise=alls=12:allf=t{extra.replace('mod(n', 'mod(t*25')}",
                             "sine=f=440:r=48000:d=6,volume=2")
            plan = self.plan(seg("s1", 0, 0, 100), path=shot, size=(640, 360))
            rep = self.qc(plan, self.render(plan, vf="scale=160:90", out=("-crf", "32")), transcript=None)
            self.assertEqual(rep.codes(), [], name)
            self.assertTrue(rep.check("frozen_picture").measured["explained"], name)

    def test_words_inside_a_recorded_pause_are_not_lost_silently(self):
        tone = "sine=f=440:r=48000:d=6,volume=2,volume=0:enable='between(t,0.5,1.7)+between(t,2.2,3.4)'"
        talk = self.make("words", "testsrc2=s=160x90:r=25:d=6", tone)
        plan = self.plan(seg("s1", 0, 0, 100), path=talk)
        words = {"S1": [{"start_frame": 0, "end_frame": 12, "text": "I would"},
                        {"start_frame": 43, "end_frame": 55, "text": "never sell it"},
                        {"start_frame": 85, "end_frame": 100, "text": "again"}]}
        self.assertNotIn("SILENCE_IN_DIALOGUE", self.codes(plan, self.render(plan), transcript=words))
        rep = self.qc(plan, self.render(plan, af="volume=0:enable='between(t,0.5,3.4)'"), transcript=words)
        self.assertIn("from 1.7", self.one(rep, "SILENCE_IN_DIALOGUE").evidence)

    def test_wrong_size_rate_and_length(self):
        plan = self.plan()
        self.one(self.qc(plan, self.render(plan, vf="scale=160:120")), "ASPECT_WRONG")
        self.one(self.qc(plan, self.render(plan, vf="scale=320:180"), profile="final"), "FRAME_SIZE_WRONG")
        self.one(self.qc(plan, self.render(plan, vf="fps=30")), "FRAME_RATE_WRONG")
        short = self.one(self.qc(plan, self.render(plan, out=("-frames:v", "90"))), "FRAME_COUNT_WRONG")
        self.assertEqual(short.frame_range, (90, 100))

    def test_missing_audio_truncated_and_unreadable(self):
        plan = self.plan()
        good = self.render(plan)
        mute = self.dir / "mute.mp4"
        self.ff("-i", good, "-an", "-c", "copy", mute)
        rep = self.qc(plan, mute)
        self.one(rep, "AUDIO_STREAM_MISSING")
        self.assertEqual(rep.check("silence").status, "not_run")
        cut = self.dir / "cut.mp4"
        cut.write_bytes(good.read_bytes()[: good.stat().st_size * 6 // 10])
        rep = self.qc(plan, cut)
        self.assertEqual(rep.verdict, "fail")
        self.assertLessEqual({"DECODE_ERRORS", "FRAME_COUNT_WRONG"}, set(rep.codes()))
        junk = self.dir / "junk.mp4"
        junk.write_bytes(b"not a video" * 50)
        self.one(self.qc(plan, junk), "FILE_UNREADABLE")

    def test_clipping_is_found_and_the_loop_corrects_it(self):
        plan = self.plan(seg("s1", 0, 0, 50), seg("s2", 50, 60, 110, audio_gain_db=12), path=self.src)
        res = revision_loop(plan, self.render, qc=partial(run_qc, transcript=TRANSCRIPT))
        found = self.one(res.rounds[0].report, "AUDIO_CLIPPING")
        self.assertEqual((found.segment_ids, found.auto_correction_safe), (("s2",), True))
        self.assertEqual((res.stopped_because, len(res.rounds)), ("passed", 2), res.report.codes())
        self.assertLess(res.plan.segments[1].audio_gain_db, 12)
        self.assertIsNone(res.plan.segments[0].audio_gain_db)

    def test_clipped_recording_is_not_blamed_on_the_edit(self):
        plan = self.plan(path=self.hot)
        rep = self.qc(plan, self.render(plan))
        self.assertIn("AUDIO_CLIPPED_ORIGINAL", rep.codes())
        self.assertNotIn("AUDIO_CLIPPING", rep.codes())

    def test_music_level_against_speech(self):
        def plan(gain):
            return plan_of(seg("s1", 0, 0, 100), music("m1", 0, 0, 100, audio_gain_db=gain), sources=(
                self.entry("S1", self.src), self.entry("M1", self.hot, origin="music", asset_id="m", rights="attested")))
        rep = self.qc(plan(None), self.render(plan(None)))
        found = self.one(rep, "MUSIC_LOUDER_THAN_SPEECH")
        fixed = propose(plan(None), found, "local").plan
        self.assertEqual(self.qc(fixed, self.render(fixed)).check("music_against_speech").status, "passed")

    def test_a_removed_pause_is_not_a_cut_sentence(self):
        words = {"S1": [{"start_frame": 60, "end_frame": 135, "text": "hello and a pause"}]}
        plan = self.plan(seg("s1", 0, 60, 111), path=self.odd)               # the recording is silent from frame 110
        rep = self.qc(plan, self.render(plan), transcript=words)
        self.assertEqual(rep.check("dialogue_sentences").measured["removed_pauses"], 1)
        plan = self.plan(seg("s1", 0, 60, 90), path=self.odd)
        self.one(self.qc(plan, self.render(plan), transcript=words), "SENTENCE_END_REMOVED")

    def test_short_gap_is_closed_by_the_loop(self):
        plan = self.plan(seg("s1", 0, 0, 50), seg("s2", 53, 60, 110))
        res = revision_loop(plan, self.render, qc=partial(run_qc, transcript=TRANSCRIPT))
        self.assertEqual(res.rounds[0].report.codes(), ["SHORT_GAP"])
        self.assertEqual((res.stopped_because, res.plan.segments[1].record_in), ("passed", 50))
        self.assertEqual(res.report.check("frame_count").measured["decoded_frames"], 100)

    def test_sample_frames(self):
        plan = self.plan()
        path = self.render(plan, vf="drawbox=enable='between(n,60,63)':color=black:t=fill")
        rep = self.qc(plan, path)
        shots = extract_frames(plan, path, self.dir / "frames", report=rep, width=80)
        self.assertEqual([s["frame"] for s in shots], [25, 62, 75])
        self.assertTrue(all(Path(s["path"]).stat().st_size > 0 for s in shots))
        self.assertIn("BLACK_UNPLANNED", shots[1]["reasons"][0])
        black = media.measure(shots[1]["path"], QCThresholds(), video=True, audio=False, frame_s=0.04)
        self.assertEqual(len(black.black), 1)                                # it is the reported frame
        with self.assertRaises(ValueError):
            extract_frames(plan, path, self.dir)                             # holds the originals


if __name__ == "__main__":
    unittest.main()
