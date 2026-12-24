"""Short-form derivation tests (T-SFE-001). Synthetic transcripts through the real CreativeDirector; no real footage.

Run from orchestrator/:  python -B -I -m unittest discover -s tests -p test_short_form.py
"""
import copy
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from fractions import Fraction as F
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from creative_director import Annotation, CallbackAnnotation, CreativeDirector, Material, Segment
from edit_plan import EditPlan, validate_plan
from short_form import DEFAULT_PLATFORMS, REELS, SHORTS, TIKTOK, Limit, ShortsConfig, derive_shorts
from short_form import captions as C
from short_form import framing as FR
from short_form import motion
from short_form.selection import Entry, promotional_allowance, sentence_state
from resolve_executor.timebase import parse_rate

FPS = 25
VERTICAL = (1080, 1920)

# Two self-contained stories (question -> reveal -> reaction) with unrelated talk between them.
STORY = [
    (0, 4, "Welcome back to the workshop."),
    (10, 14, "Why does the humidity drop every single night?"),
    (15, 20, "The fan was blowing dry air straight into the chamber."),
    (20.5, 24, "I blamed the sensor for a whole week!"),
    (40, 44, "Now we clean the workbench."),
    (60, 64, "Can a wooden hinge survive one hundred openings?"),
    (65, 70, "This hinge broke after exactly twelve openings."),
    (70.5, 74, "Glue alone never holds end grain."),
    (90, 95, "Thanks for watching until the end."),
]


def seg(row, sid="v1", speaker="creator", v="reviewed"):
    a, b, text = row
    return Segment.make(sid, a, b, text, v, speaker)


def note(row, kind, conf=0.8, sid="v1"):
    return Annotation(sid, row[0], row[1], kind, "judged on synthetic text", conf, "human:t")


def call(setup, payoff, sid="v1"):
    return CallbackAnnotation((sid, *setup[:2]), (sid, *payoff[:2]), "the question is answered", 0.7, "human:t")


def make_material(rows=STORY, pairs=((1, 2), (5, 6)), extra=(), speakers=None, v="reviewed", project="demo"):
    segs = [seg(r, speaker=(speakers or {}).get(i, "creator"), v=v) for i, r in enumerate(rows)]
    ann = [note(rows[b], "reveal") for _, b in pairs] + list(extra)
    return Material.build(segs, creator_speakers=["creator"], annotations=ann, project_id=project,
                          callback_annotations=[call(rows[a], rows[b]) for a, b in pairs])


def make_brief(rows=STORY, **kw):
    return CreativeDirector().plan(make_material(rows, **kw))


def make_transcript(rows=STORY, sid="v1"):
    return {sid: [{"start_frame": int(a * FPS), "end_frame": int(b * FPS), "text": t} for a, b, t in rows]}


def make_inventory(sid="v1", size=(1920, 1080), seconds=300, **kw):
    s = {"source_id": sid, "path": f"C:\\Synth\\{sid}.mp4", "frame_rate": {"num": FPS, "den": 1},
         "duration_frames": seconds * FPS, "content_hash": "a" * 64, "origin": "creator_recording",
         "has_video": True, "has_audio": True}
    if size:
        s["width"], s["height"] = size
    return {"sources": [{**s, **kw}]}


def run(rows=STORY, *, brief=None, inventory=None, transcript=None, cfg=ShortsConfig(), hints=None, backend="local",
        quiet=None, material=None, **kw):
    return derive_shorts(brief if brief is not None else make_brief(rows, **kw), inventory or make_inventory(),
                         transcript if transcript is not None else make_transcript(rows), config=cfg, subject_hints=hints,
                         backend=backend, quiet=quiet, material=material)


def codes(result):
    return {r.concept_id: r.codes() for r in result.rejected}


def edited(change, **kw):
    """The director's brief as a dict with one change (what another planner or a human edit could deliver)."""
    b = json.loads(json.dumps(make_brief(**kw).to_dict()))
    change(b)
    return b


class EndToEnd(unittest.TestCase):
    def test_two_independent_vertical_plans(self):
        for backend in ("local", "resolve"):
            r = run(backend=backend)
            self.assertEqual((len(r.shorts), r.problems, r.rejected), (2, (), ()))
            for s in r.shorts:
                self.assertEqual((s.plan.timeline.width, s.plan.timeline.height), VERTICAL)
                self.assertTrue(validate_plan(s.plan, transcript=make_transcript(), backend=backend).ok)
                self.assertEqual([v.platform for v in s.platforms], ["tiktok", "reels", "shorts"])
                self.assertIsNotNone(s.checks["hook"]["moment_id"])
                self.assertIsNotNone(s.checks["payoff"]["moment_id"])
                self.assertEqual(s.checks["sentence_complete"]["state"], "complete")
                self.assertTrue(s.checks["backends"]["resolve"]["ok"], s.checks["backends"])
                self.assertIn("FRAMING_UNCHECKED", s.flags())

    def test_result_is_json_and_plans_reload(self):
        r = run()
        data = json.loads(json.dumps(r.to_dict()))
        self.assertEqual(EditPlan.from_dict(data["shorts"][0]["plan"]), r.shorts[0].plan)

    def test_brief_object_and_dict_give_the_same_result(self):
        b = make_brief()
        self.assertEqual(run(brief=b).to_dict(), run(brief=json.loads(json.dumps(b.to_dict()))).to_dict())

    def test_handles_stop_at_neighbouring_speech(self):
        # speech ends 2 frames before the hook and starts 3 frames after the reaction; the wished handles are 2 and 6
        rows = [(0, 9.96, "Something else first."), STORY[1], STORY[2], STORY[3], (24.12, 30, "Another topic starts.")]
        s = run(rows, pairs=((1, 2),)).shorts[0].plan.segments[0]
        self.assertEqual((s.source_in, s.source_out), (249, 603))
        s = run(pairs=((1, 2),)).shorts[0].plan.segments[0]
        self.assertEqual((s.source_in, s.source_out), (250 - 2, 600 + 6))

    def test_unreviewed_transcript_is_flagged(self):
        s = run(v="unverified").shorts[0]
        self.assertFalse(s.checks["transcript"]["reviewed"])
        self.assertIn("TRANSCRIPT_NOT_REVIEWED", s.flags())

    def test_exports_need_the_allowlist(self):
        cfg = ShortsConfig(export_directory="C:\\SynthOut")
        self.assertEqual(set(sum(codes(run(cfg=cfg)).values(), [])), {"PLAN_INVALID"})
        r = run(cfg=replace(cfg, export_allowlist=("C:\\SynthOut",)))
        self.assertEqual([e.file_name for e in r.shorts[0].plan.exports],
                         [v.file_name for v in r.shorts[0].platforms])

    def test_title_only_when_configured_and_labelled(self):
        self.assertFalse([s for s in run().shorts[0].plan.segments if s.purpose == "title"])
        s = run(cfg=ShortsConfig(hook_title=True)).shorts[0]
        title = [x for x in s.plan.segments if x.purpose == "title"][0]
        self.assertEqual((title.speaker, title.title_position), ("none", "upper_third"))
        self.assertIn("not the creator's words", title.rationale.text)
        self.assertIn("TITLE_IS_A_LABEL", s.flags())


class Rejections(unittest.TestCase):
    def one(self, code, result):
        self.assertEqual(result.shorts, ())
        self.assertIn(code, sum(codes(result).values(), []))

    def test_context_dependency(self):
        rows = [(10, 14, "And why does it drop every night?"), *STORY[2:4]]
        self.one("CONTEXT_DEPENDENCY", run(rows, pairs=((0, 1),)))

    def test_context_found_in_the_transcript_even_if_the_brief_missed_it(self):
        rows = [(10, 14, "They drop every night, right?"), *STORY[2:4]]
        b = make_brief(rows, pairs=((0, 1),)).to_dict()
        b["short_concepts"][0]["standalone"].update(context_assessment="none_detected", issues=[])
        self.one("CONTEXT_DEPENDENCY", run(rows, brief=b))

    def test_unknown_context_is_a_flag_not_a_pass(self):
        r = run(brief=edited(lambda b: [c["standalone"].update(context_assessment="unknown") for c in b["short_concepts"]]))
        self.assertIn("CONTEXT_UNKNOWN", r.shorts[0].flags())
        self.assertLess(r.shorts[0].checks["score"]["total"], run().shorts[0].checks["score"]["total"])

    def test_no_payoff(self):
        self.one("NO_PAYOFF", run(STORY[1:4], pairs=()))         # a question with an answer nobody marked

    def test_no_hook(self):
        rows = [STORY[0], *STORY[2:4]]
        extra = [note(rows[1], "reveal")]
        self.one("NO_HOOK", run(rows, pairs=(), extra=extra))
        r = run(rows, pairs=(), extra=extra, cfg=ShortsConfig(require_hook=False))
        self.assertIn("NO_HOOK", r.shorts[0].flags())

    def test_too_short_and_too_long(self):
        self.one("TOO_SHORT", run(cfg=ShortsConfig(min_duration_s=20)))
        rows = [STORY[1], (30, 90, "A long explanation that takes a full minute."), (120, 126, "The humidity finally holds.")]
        self.one("TOO_LONG", run(rows, pairs=((0, 2),)))

    def test_speech_of_someone_else(self):
        self.one("NOT_CREATOR_SPEECH", run(pairs=((1, 2),), speakers={2: "guest"}))
        # the reaction after the reveal is no moment of its own: only the brief's warning text tells who speaks
        self.one("NOT_CREATOR_SPEECH", run(pairs=((1, 2),), speakers={3: "guest"}))
        self.one("NOT_CREATOR_SPEECH", run(pairs=((1, 2),), speakers={3: None}))

    def test_sentence_cut(self):
        rows = [STORY[1], STORY[2], (20.5, 24, "I blamed the sensor for a"), (24.1, 26, "whole week.")]
        self.one("SENTENCE_CUT", run(rows, pairs=((0, 1),)))
        rows = [(8, 9.9, "Tell me honestly,"), (10, 14, "why does the humidity drop?"), *STORY[2:4]]
        self.one("SENTENCE_CUT", run(rows, pairs=((1, 2),)))

    def test_range_inside_a_transcript_segment(self):
        t = make_transcript()
        t["v1"][1]["start_frame"] -= 20
        self.assertIn("SENTENCE_CUT", sum(codes(run(transcript=t)).values(), []))

    def test_other_transcript_version(self):
        t = make_transcript()
        t["v1"][2]["text"] = "Completely different words were said here."
        self.assertIn("TRANSCRIPT_MISMATCH", sum(codes(run(transcript=t)).values(), []))

    def test_speech_the_brief_does_not_know(self):
        for extra in ({"text": "You are lying."}, {"text": "You are lying.", "speaker": "guest"}):
            t = make_transcript()
            t["v1"].append({"start_frame": 503, "end_frame": 511, **extra})
            r = run(transcript=t)
            self.assertEqual(codes(r), {"sc1": ["TRANSCRIPT_MISMATCH"]})
            self.assertEqual([s.concept_id for s in r.shorts], ["sc2"])

    def test_missing_or_moved_entry(self):
        t = make_transcript()
        del t["v1"][2]
        self.assertEqual(codes(run(transcript=t)), {"sc1": ["TRANSCRIPT_MISMATCH"]})
        t = make_transcript()
        t["v1"][2]["end_frame"] -= 20
        self.assertEqual(codes(run(transcript=t)), {"sc1": ["TRANSCRIPT_MISMATCH"]})

    def test_changed_words_outside_the_moments(self):
        t = make_transcript()
        t["v1"][3]["text"] = "I never said anything like that at all."
        # the brief quotes only its moments: without the material the change cannot be seen, and that is said
        blind = next(s for s in run(transcript=t).shorts if s.concept_id == "sc1")
        self.assertIn("WORDS_NOT_CONFIRMED", blind.flags())
        r = run(transcript=t, material=make_material())
        self.assertEqual(codes(r), {"sc1": ["TRANSCRIPT_MISMATCH"]})
        r = run(material=make_material())
        self.assertEqual((len(r.shorts), r.rejected), (2, ()))
        self.assertNotIn("WORDS_NOT_CONFIRMED", sum((s.flags() for s in r.shorts), []))

    def test_material_of_another_brief(self):
        r = run(material=make_material(STORY[:4], pairs=((1, 2),)))
        self.assertEqual((r.shorts, [p.code for p in r.problems]), ((), ["BRIEF_INVALID"]))

    def test_speaker_on_a_transcript_row(self):
        t = make_transcript()
        for row in t["v1"]:
            row["speaker"] = "creator"
        self.assertEqual(len(run(transcript=t).shorts), 2)
        t["v1"][3]["speaker"] = "guest"
        self.assertEqual(codes(run(transcript=t)), {"sc1": ["NOT_CREATOR_SPEECH"]})

    def test_unclear_start_in_a_punctuated_transcript(self):
        # a capital letter does not make "Croatia ..." the start of what was said
        for before in ((8, 9.7, "Nobody honest would ever say that"), (2, 5, "Nobody honest would ever say that")):
            rows = [before, (10, 14, "Croatia has terrible workshops, does it?"), *STORY[2:4]]
            self.one("SENTENCE_CUT", run(rows, pairs=((1, 2),)))

    def test_missing_size_is_refused(self):
        r = run(inventory=make_inventory(size=None))
        self.assertEqual([p.code for p in r.problems], ["SOURCE_SIZE_MISSING"])
        self.one("SOURCE_UNAVAILABLE", r)

    def test_only_creator_recordings(self):
        for change in ({"origin": "generated_speech"}, {"has_audio": False}, {"is_still": True}):
            self.one("SOURCE_UNAVAILABLE", run(inventory=make_inventory(**change)))


class Sentences(unittest.TestCase):
    def state(self, *rows, first=1, last=1):
        return sentence_state([Entry(int(a * FPS), int(b * FPS), t) for a, b, t in rows], first, last, parse_rate(FPS))

    def test_states(self):
        a, z = (0, 1, "First one."), (9, 10, "Last.")
        self.assertEqual(self.state(a, (2, 3, "Whole one."), z), ("complete", "complete"))
        self.assertEqual(self.state(a, (2, 3, "Rekao je \u201edo\u0111i\u201c."), z), ("complete", "complete"))
        self.assertEqual(self.state(a, (2, 3, "It works! [laughs]"), z), ("complete", "complete"))
        self.assertEqual(self.state(a, (2, 3, "Trailing off..."), z), ("complete", "unknown"))
        self.assertEqual(self.state(a, (2, 3, "no full stop"), z), ("complete", "unknown"))        # long pause follows
        self.assertEqual(self.state(a, (2, 3, "cut here"), (3.1, 4, "goes on."), z), ("complete", "cut"))
        self.assertEqual(self.state((0, 1, "no marks"), (2, 3, "at all"), (4, 5, "anywhere")), ("unknown", "unknown"))


class AgainstEachOther(unittest.TestCase):
    def test_same_footage_is_used_once(self):
        def twice(b):
            c = copy.deepcopy(b["short_concepts"][0])
            c.update(concept_id="scX", confidence=0.01)
            b["short_concepts"].append(c)
        r = run(brief=edited(twice))
        self.assertEqual(len(r.shorts), 2)
        self.assertEqual(codes(r), {"scX": ["DUPLICATE"]})

    def test_same_words_in_another_take(self):
        shift = [(a + 100, b + 100, t) for a, b, t in STORY[1:4]]
        rows = STORY[1:4] + shift
        r = run(rows, pairs=((0, 1), (3, 4)))
        self.assertEqual((len(r.shorts), sum(codes(r).values(), [])), (1, ["DUPLICATE"]))

    def test_neighbours_that_round_into_each_other_are_no_duplicates(self):
        rows = STORY[1:4] + [(24.02, 28, "Can a wooden hinge survive one hundred openings?"),
                             (28.5, 33, "This hinge broke after exactly twelve openings.")]
        t = make_transcript(rows)
        t["v1"][2]["end_frame"] = 601                        # rounded up; the next row starts at 600, rounded down
        r = run(rows, transcript=t, pairs=((0, 1), (3, 4)))
        self.assertEqual((len(r.shorts), r.rejected), (2, ()))

    def test_limit_keeps_the_best(self):
        r = run(cfg=ShortsConfig(max_shorts=1))
        self.assertEqual(sum(codes(r).values(), []), ["LOWER_RANKED"])

    def test_promotional_shorts_are_a_minority_and_never_forced(self):
        def promote(ids):
            return edited(lambda b: [c.update(promotes_long_form=True) for c in b["short_concepts"] if c["concept_id"] in ids])
        self.assertFalse(any(s.checks["promotes_long_form"] for s in run().shorts))
        r = run(brief=promote({"sc1"}))
        self.assertEqual((len(r.shorts), codes(r)), (1, {"sc1": ["PROMOTIONAL_LIMIT"]}))
        self.assertEqual(run(brief=promote({"sc1", "sc2"})).shorts, ())
        self.assertEqual([promotional_allowance(n, 0.34) for n in (0, 1, 2, 4)], [0, 0, 1, 2])
        self.assertEqual(promotional_allowance(9, 0.0), 0)

    def test_several_ranges_keep_source_order_and_mark_the_jump(self):
        def join(b):
            c, other = b["short_concepts"]
            c["ranges"] += other["ranges"]
            c["moment_ids"] += other["moment_ids"]
            c["duration_s"] = sum(r["end_s"] - r["start_s"] for r in c["ranges"])
            b["short_concepts"] = [c]
        b = edited(join)
        s = run(brief=b).shorts[0]
        self.assertEqual([x.source_in for x in s.plan.segments], [248, 1498])
        self.assertEqual(s.checks["jumps"][0]["speech_segments_left_out"], 1)
        self.assertIn("JUMP", s.flags())
        self.assertEqual([m.frame for m in s.plan.markers if m.name == "Jump"], [s.plan.segments[1].record_in])
        b["short_concepts"][0]["ranges"].reverse()
        self.assertEqual([p.code for p in run(brief=b).problems], ["BRIEF_INVALID"])

    def test_ranges_of_two_recordings_are_not_joined(self):
        rows2 = [(1, 4, "Second camera talks here."), (5, 9, "It ends well.")]
        segs = [seg(r) for r in STORY] + [seg(r, "v2") for r in rows2]
        b = CreativeDirector().plan(Material.build(
            segs, creator_speakers=["creator"], annotations=[note(STORY[2], "reveal")],
            callback_annotations=[call(STORY[1], STORY[2])])).to_dict()
        b = json.loads(json.dumps(b))
        c = b["short_concepts"][0]
        c["ranges"].append({**c["ranges"][0], "source_id": "v2", "start_s": 1.0, "end_s": 4.0, "segment_ids": ["v2@1.000-4.000"]})
        c["duration_s"] += 3
        self.assertIn("SEVERAL_SOURCES", sum(codes(run(brief=b)).values(), []))


class Platforms(unittest.TestCase):
    def test_every_value_has_a_source_and_a_date(self):
        for p in DEFAULT_PLATFORMS:
            for limit in (p.size, p.min_duration_s, p.max_duration_s, p.frame_rate_range, p.safe_insets):
                self.assertRegex(limit.checked, r"^\d{4}-\d\d-\d\d$")
                self.assertEqual(limit.confirmed, limit.source.startswith("https://"), (p.key, limit))

    def test_limits_are_data(self):
        tight = replace(REELS, max_duration_s=Limit(10.0, False, "test"))
        slow = replace(SHORTS, frame_rate_range=Limit((30, 60), False, "test"))
        s = run(cfg=ShortsConfig(platforms=(TIKTOK, tight, slow))).shorts[0]
        self.assertEqual([v.platform for v in s.platforms], ["tiktok"])
        self.assertEqual({k: v[0]["code"] for k, v in s.checks["platforms_excluded"].items()},
                         {"reels": "TOO_LONG", "shorts": "FRAME_RATE"})
        r = run(cfg=ShortsConfig(platforms=(tight,)))
        self.assertEqual(set(sum(codes(r).values(), [])), {"NO_PLATFORM"})

    def test_caution_for_long_youtube_shorts(self):
        rows = [STORY[1], (15, 70, "A long but complete explanation."), (71, 75, "The humidity finally holds.")]
        s = run(rows, pairs=((0, 2),)).shorts[0]
        self.assertEqual({v.platform: bool(v.cautions) for v in s.platforms}, {"tiktok": False, "reels": False, "shorts": True})

    def test_safe_area_is_measured_against_the_profile(self):
        free = Limit(replace(TIKTOK.safe_insets.value, top=0, right=0, bottom=0, left=0), False, "test")
        low = Limit(replace(free.value, bottom=1000), False, "test")
        s = run(cfg=ShortsConfig(platforms=(replace(TIKTOK, safe_insets=free), replace(REELS, safe_insets=low)))).shorts[0]
        self.assertEqual([v.safe_area_ok for v in s.platforms], [True, False])
        self.assertEqual(list(s.checks["safe_area"]["reels"][0]["overlap_px"]), ["bottom"])
        self.assertIn("SAFE_AREA", s.flags())

    def test_default_captions_stay_inside_all_platforms(self):
        for s in run().shorts:
            self.assertTrue(all(v.safe_area_ok for v in s.platforms), s.checks["safe_area"])
            self.assertNotIn("SAFE_AREA", s.flags())

    def test_captions_stay_inside_at_ordinary_speaking_rates(self):
        lines = ["Why does the humidity in this chamber always drop so quickly every single night?",
                 "The little fan was blowing very dry air from the workshop straight into it, all night long.",
                 "I had blamed the poor sensor for a whole week before I looked at it!"]
        for rate in (2.0, 2.5, 3.0, 3.5):
            rows, at = [], 10.0
            for text in lines:
                n = len(text.split())
                rows.append((at, round(at + n / rate, 2), text))
                at = rows[-1][1] + 0.5
            for timed in (False, True):
                t = make_transcript(rows)
                for row in t["v1"] if timed else ():
                    words = row["text"].split()
                    step = (row["end_frame"] - row["start_frame"]) / len(words)
                    row["words"] = [{"start_frame": row["start_frame"] + int(i * step),
                                     "end_frame": row["start_frame"] + int((i + 1) * step), "text": w} for i, w in enumerate(words)]
                r = run(rows, transcript=t, pairs=((0, 1),))
                self.assertEqual(len(r.shorts), 1, r.rejected)
                s = r.shorts[0]
                self.assertEqual(s.checks["captions"]["timing"], "word times" if timed else "estimated from text length")
                self.assertTrue(all(v.safe_area_ok for v in s.platforms), (rate, timed, s.checks["safe_area"]))
                self.assertLessEqual(s.checks["captions"]["longest_chars"], 15)
                self.assertGreaterEqual(s.checks["captions"]["shortest_s"], 0.24, (rate, timed))
                self.assertEqual(" ".join(c.text for c in s.plan.captions), " ".join(lines))

    def test_bad_config(self):
        for bad in ({"max_promotional_share": 0.5}, {"platforms": ()}, {"platforms": (TIKTOK, TIKTOK)}, {"width": 1920, "height": 1080}):
            with self.assertRaises(ValueError):
                ShortsConfig(**bad)


class Framing(unittest.TestCase):
    def test_exact_numbers_for_16_9(self):
        size = (1920, 1080)
        # fitted height 607.5; 1920 / 607.5 = 3.16049..., rounded up
        self.assertEqual(FR.cover_zoom(size, VERTICAL), 3161)
        w, h = FR.scaled(size, VERTICAL, 3161)
        self.assertEqual((w, h), (F(341388, 100), F(3161, 1000) * F(1215, 2)))
        self.assertGreaterEqual(h, 1920)
        self.assertEqual(FR.pan_to(F(1, 2), size, VERTICAL, 3161), 0)
        self.assertEqual(FR.pan_to(F(2, 5), size, VERTICAL, 3161), 341)          # 0.1 * 3413.88
        self.assertEqual(FR.pan_to(F(0), size, VERTICAL, 3161), 1166)            # floor((3413.88 - 1080) / 2)
        self.assertEqual(FR.pan_to(F(1), size, VERTICAL, 3161), -1166)

    def test_no_empty_edge_for_any_shape(self):
        for size in ((1920, 1080), (3840, 2160), (1440, 1080), (1080, 1080), (1080, 1920), (1080, 2400), (2560, 1080), (1279, 717)):
            z = FR.cover_zoom(size, VERTICAL)
            w, h = FR.scaled(size, VERTICAL, z)
            self.assertTrue(w >= 1080 and h >= 1920, size)
            for x in (F(0), F(1, 3), F(1)):
                pan = FR.pan_to(x, size, VERTICAL, z)
                self.assertLessEqual(540 - w / 2 + pan, 0, size)
                self.assertGreaterEqual(540 + w / 2 + pan, 1080, size)

    def frame(self, size, *hints, end=100, unhinted=0):
        piece = FR.Piece(0, end, tuple(FR.Hint(a, b, F(x), max(F(0), F(x) - F(w) / 2), min(F(1), F(x) + F(w) / 2))
                                       for a, b, x, w in hints), unhinted)
        return FR.frame_piece(piece, size, VERTICAL, max_travel=F(1, 10))

    def test_vertical_source_needs_no_crop(self):
        f = self.frame((1080, 1920))
        self.assertEqual((f.transform, f.basis, f.visible, f.flags), (None, "no_crop_needed", (0.0, 1.0), ()))
        f = self.frame((2160, 3840), (0, 100, "0.1", "0.1"))
        self.assertEqual((f.transform, f.layout), (None, "fill"))

    def test_taller_source_is_cut_top_and_bottom(self):
        f = self.frame((1080, 2400))
        self.assertEqual((f.transform.zoom_permille, f.transform.pan_px, f.layout), (1250, 0, "fill"))
        self.assertIn("CROPPED_TOP_BOTTOM", dict(f.flags))

    def test_subject_at_the_edge_stays_visible(self):
        f = self.frame((1920, 1080), (0, 100, "0.95", "0.1"))
        self.assertEqual((f.layout, f.transform.pan_px, f.visible[1]), ("fill", -1166, 0.9997))

    def test_wide_subject_falls_back_to_fit(self):
        f = self.frame((1920, 1080), (0, 100, "0.5", "0.5"))
        self.assertEqual((f.layout, f.transform), ("fit", None))
        self.assertIn("SUBJECT_DOES_NOT_FIT", dict(f.flags))

    def test_partly_known_position(self):
        f = self.frame((1920, 1080), (0, 60, "0.5", "0.1"), unhinted=40)
        self.assertEqual(f.basis, "subject_hint_partial")
        self.assertIn("40 of 100", dict(f.flags)["FRAMING_PARTLY_UNCHECKED"])

    def test_moving_subject_is_split_only_in_a_pause(self):
        # sc1 is 10-24 s with pauses 14-15 and 20-20.5 s; the subject jumps at 17 s, in the middle of a sentence
        hints = {"v1": [{"start_s": 0, "end_s": 17, "x": 0.4, "width": 0.05}, {"start_s": 17, "end_s": 80, "x": 0.6, "width": 0.05}]}
        s = next(x for x in run(hints=hints).shorts if x.plan.segments[0].source_in == 248)
        got = [(x.source_in, x.source_out, x.transform.pan_px) for x in s.plan.segments]
        self.assertEqual(got, [(248, 362, 341), (362, 506, 0), (506, 606, -341)])
        self.assertIn("SUBJECT_MOVES", s.flags())
        self.assertEqual([x.record_in for x in s.plan.segments], [0, 114, 258])

    def test_move_during_a_pause_gives_two_clean_framings(self):
        hints = {"v1": [{"start_s": 0, "end_s": 14.5, "x": 0.4, "width": 0.05}, {"start_s": 14.5, "end_s": 20, "x": 0.7, "width": 0.05}]}
        s = next(x for x in run(hints=hints).shorts if x.plan.segments[0].source_in == 248)
        self.assertEqual([(x.source_in, x.source_out, x.transform.pan_px) for x in s.plan.segments],
                         [(248, 362, 341), (362, 606, -683)])
        self.assertIn("106 of 244", next(f["message"] for f in s.checks["flags"] if f["code"] == "FRAMING_PARTLY_UNCHECKED"))

    def test_bad_hints_are_reported_and_not_used(self):
        r = run(hints={"v1": [{"start_s": 0, "end_s": 50, "x": 1.5}, {"start_s": 5}, None]})
        self.assertEqual([p.code for p in r.problems], ["HINT_INVALID"] * 3)
        self.assertEqual(r.shorts[0].checks["framing"][0]["basis"], "center_unchecked")


class Captions(unittest.TestCase):
    HR = "Za\u0161to \u010dvrsti \u0161per-plo\u010dasti sanduk, na\u017ealost, puca svake no\u0107i? \u0110uro ne zna."

    def test_split_keeps_every_character(self):
        for limit in (1, 8, 16, 40):
            chunks = C.split_text(self.HR, limit)
            self.assertEqual(" ".join(chunks), self.HR)
            self.assertTrue(all(len(c) <= limit or " " not in c for c in chunks), chunks)

    def test_chunks_fill_the_time(self):
        got = C.time_chunks(self.HR, 100, 200, max_chars=16, min_frames=10)
        self.assertEqual((got[0][0], got[-1][1]), (100, 200))
        self.assertTrue(all(a[1] == b[0] for a, b in zip(got, got[1:])))
        self.assertTrue(all(b - a >= 10 for a, b, _ in got))
        # the limit is hard, time gives way; only with fewer frames than chunks do the chunks grow
        got = C.time_chunks("one two three four five six", 0, 8, max_chars=8, min_frames=10)
        self.assertTrue(all(len(c) <= 8 and b > a for a, b, c in got), got)
        self.assertEqual(C.time_chunks("one two three four five six", 0, 1, max_chars=4, min_frames=10),
                         [(0, 1, "one two three four five six")])

    def test_words_with_the_same_time_still_get_a_frame_each(self):
        got = C.time_chunks("aaaa bbbb cccc", 10, 20, max_chars=4, min_frames=1, word_starts=[19, 19, 19])
        self.assertEqual(got, [(17, 18, "aaaa"), (18, 19, "bbbb"), (19, 20, "cccc")])

    def test_word_times_are_used(self):
        t = make_transcript()
        row = t["v1"][1]                                     # frames 250-350, "Why does the humidity drop every single night?"
        words = row["text"].split()
        times = [250, 255, 260, 300, 310, 320, 330, 340]
        row["words"] = [{"start_frame": a, "end_frame": a + 3, "text": w} for a, w in zip(times, words)]
        s = next(x for x in run(transcript=t).shorts if x.plan.segments[0].source_in == 248)
        first = [c for c in s.plan.captions if c.transcript_ref.start_frame == 250]
        starts = dict(zip(times, words))
        for c in first:
            self.assertEqual(starts[c.record_in + 248], c.text.split()[0])
        row["words"][3]["text"] = "other"
        s2 = next(x for x in run(transcript=t).shorts if x.plan.segments[0].source_in == 248)
        self.assertEqual(s2.checks["captions"]["timing"], "estimated from text length")

    def test_captions_are_verbatim_and_can_be_off(self):
        s = run().shorts[0]
        said = " ".join(e["text"] for e in make_transcript()["v1"][1:4])
        by_first = min(run().shorts, key=lambda x: x.plan.segments[0].source_in)
        self.assertEqual(" ".join(c.text for c in by_first.plan.captions), said)
        self.assertTrue(s.plan.captions)
        self.assertEqual(run(cfg=ShortsConfig(captions=False)).shorts[0].plan.captions, ())


class Pauses(unittest.TestCase):
    # 4 s of silence between the hook (10-14 s) and the reveal (18-23 s), 0.5 s before the reaction
    ROWS = [STORY[0], STORY[1], (18, 23, STORY[2][2]), (23.5, 27, STORY[3][2])]
    PAIRS = ((1, 2),)

    def short(self, quiet, rows=None, **kw):
        r = run(rows or self.ROWS, pairs=self.PAIRS, quiet=quiet, **kw)
        self.assertEqual(len(r.shorts), 1, (r.rejected, r.problems))
        s = r.shorts[0]
        self.follow(s, rows or self.ROWS)
        return s

    def follow(self, s, rows):
        """Every caption is on screen exactly while its own transcript segment is heard, and no speech is lost."""
        segs = [x for x in s.plan.segments if x.purpose == "dialogue"]
        heard = {}
        for x in segs:
            for i in range(x.source_out - x.source_in):
                heard[x.record_in + i] = x.source_in + i
        for c in s.plan.captions:
            for f in (c.record_in, c.record_in + c.duration_frames - 1):
                self.assertTrue(c.transcript_ref.start_frame <= heard[f] < c.transcript_ref.end_frame, c)
        for a, b, _ in rows[1:]:
            self.assertLessEqual(set(range(int(a * FPS), int(b * FPS))), set(heard.values()))
        self.assertEqual(s.checks["duration"]["frames"], len(heard))

    def ranges(self, s):
        return [(x.source_in, x.source_out) for x in s.plan.segments]

    def test_long_silence_is_cut_down(self):
        s = self.short({"v1": [(13.9, 18.1)]})
        self.assertEqual(self.ranges(s), [(248, 354), (445, 681)])                  # 4 + 5 frames stay = 0.36 s
        self.assertEqual(s.checks["pauses_shortened"][0]["removed_s"], 3.64)
        self.assertIn("PAUSE_SHORTENED", s.flags())
        self.assertEqual(s.checks["payoff"]["at_s"], (106 + 5) / 25)
        self.assertTrue(s.checks["backends"]["resolve"]["ok"])

    def test_nothing_changes_without_measured_quiet(self):
        plain = self.short(None)
        self.assertEqual(self.ranges(plain), [(248, 681)])
        self.assertNotIn("PAUSE_SHORTENED", plain.flags())
        for quiet in ({}, {"v1": []}, {"v1": [(14.0, 14.3)]}, {"v1": [(19, 22)]}, {"other": [(14, 18)]}):
            self.assertEqual(self.short(quiet).plan, plain.plan, quiet)             # nothing, too little, during speech

    def test_only_measured_quiet_is_removed(self):
        s = self.short({"v1": [(16, 17)]})
        self.assertEqual(self.ranges(s), [(248, 400), (425, 681)])
        s = self.short({"v1": [(14.02, 15.01), (15.5, 17.99)]})                     # a sound at 15.0-15.5 s stays
        self.assertEqual(self.ranges(s), [(248, 388), (445, 681)])

    def test_short_pause_stays(self):
        rows = [self.ROWS[0], self.ROWS[1], (14.7, 20, STORY[2][2]), (20.5, 24, STORY[3][2])]
        self.assertEqual(len(self.short({"v1": [(0, 30)]}, rows).plan.segments), 1)

    def test_beat_the_brief_wants_to_keep(self):
        rows = [self.ROWS[0], (10, 14, STORY[1][2]), (15, 20, STORY[2][2]), (22, 26, STORY[3][2])]
        b = make_brief(rows, pairs=self.PAIRS)
        self.assertTrue(any("keep the beat after it" in n for n in b.short_concepts[0].preserve))
        s = self.short({"v1": [(0, 30)]}, rows)
        self.assertEqual(self.ranges(s), [(248, 354), (370, 656)])                  # 14-15 s cut, 20-22 s kept

    def test_with_a_moving_subject(self):
        hints = {"v1": [{"start_s": 0, "end_s": 16, "x": 0.4, "width": 0.05}, {"start_s": 16, "end_s": 30, "x": 0.6, "width": 0.05}]}
        s = self.short({"v1": [(14, 15.5)]}, hints=hints)
        self.assertEqual([(x.source_in, x.source_out, x.transform.pan_px) for x in s.plan.segments],
                         [(248, 354, 341), (387, 681, -341)])

    def test_pause_length_counts_for_the_limits(self):
        cfg = ShortsConfig(max_duration_s=15)
        self.assertIn("TOO_LONG", sum(codes(run(self.ROWS, pairs=self.PAIRS, cfg=cfg)).values(), []))
        self.assertEqual(len(run(self.ROWS, pairs=self.PAIRS, cfg=cfg, quiet={"v1": [(14, 18)]}).shorts), 1)

    def test_bad_quiet_is_reported_and_keeps_the_pauses(self):
        for bad in ([(14, 18)], {"v1": [(18, 14)]}, {"v1": [(14, None)]}, {"v1": 5}, {"v1": [(14, float("nan"))]}):
            r = run(self.ROWS, pairs=self.PAIRS, quiet=bad)
            self.assertEqual(([p.code for p in r.problems], len(r.shorts[0].plan.segments)), (["QUIET_INVALID"], 1), bad)


class BadInput(unittest.TestCase):
    def test_never_raises(self):
        b, inv, t = make_brief(), make_inventory(), make_transcript()
        cases = [({}, inv, t, "BRIEF_INVALID"), (None, inv, t, "BRIEF_INVALID"), (b, None, t, "INVENTORY_INVALID"),
                 (b, {"sources": [None]}, t, "SOURCE_INVALID"), (b, inv, None, "TRANSCRIPT_INVALID"),
                 (b, inv, {"v1": [{"start_frame": 5, "end_frame": 1, "text": "x"}]}, "TRANSCRIPT_INVALID"),
                 (b, inv, {"v1": None}, "TRANSCRIPT_INVALID"),
                 (b, make_inventory(frame_rate={"num": 0}), t, "SOURCE_INVALID"),
                 (b, make_inventory(size=(1920, -1)), t, "SOURCE_INVALID")]
        for brief, i, tr, code in cases:
            r = derive_shorts(brief, i, tr)
            self.assertEqual((r.shorts, r.problems[0].code), ((), code))
            json.dumps(r.to_dict())
        self.assertEqual(run(backend="other").problems[0].code, "BACKEND_UNKNOWN")

    def test_bad_hash_or_path_never_gives_a_plan(self):
        r = run(inventory=make_inventory(content_hash="nope"))
        self.assertEqual((r.shorts, set(sum(codes(r).values(), []))), ((), {"PLAN_INVALID"}))

    def test_brief_without_material(self):
        b = CreativeDirector().plan(Material.build([], creator_speakers=["creator"]))
        self.assertEqual(run(brief=b).problems[0].code, "BRIEF_UNUSABLE")


class Motion(unittest.TestCase):
    """The estimate of where the subject is, on drawn frames of 64 x 36."""
    @staticmethod
    def film(*places, still=(), camera=()):
        """One second per entry: the columns around `place` (0..1) move, None = nothing moves."""
        def decode(path, start_s, length_s, rows, timeout_s):
            out, n = [], 0
            for sec, where in enumerate(places):
                for _ in range(motion.FPS):
                    n += 1
                    row = bytearray(60 if sec in camera and n % 2 else 120 for _ in range(motion.COLUMNS))
                    for x in (where if isinstance(where, tuple) else (where,)):
                        if x is not None:
                            for c in range(max(0, int(x * 64) - 3), min(64, int(x * 64) + 3)):
                                row[c] = 200 if n % 2 else 40
                    out.append(bytes(row) * rows)
            return b"".join(out)
        return motion.subject_hints("x.mp4", 10.0, 10.0 + len(places), width=1920, height=1080, decode=decode)

    def test_one_moving_person_is_found(self):
        got = self.film(*[0.25] * 8)
        self.assertEqual([(h["start_s"], h["end_s"], h["estimated"]) for h in got], [(10.0, 18.0, True)])
        self.assertAlmostEqual(got[0]["x"], 0.25, delta=0.02)

    def test_holding_still_and_one_odd_second_change_nothing(self):
        self.assertEqual(len(self.film(0.7, 0.7, None, 0.7, 0.7, 0.1, 0.7, 0.7)), 1)

    def test_a_change_of_place_gives_two_positions_without_a_gap(self):
        a, b = self.film(*[0.2] * 5, *[0.8] * 5)
        self.assertEqual((a["start_s"], a["end_s"], b["end_s"]), (10.0, b["start_s"], 20.0))
        self.assertTrue(abs(a["x"] - 0.2) < 0.03 and abs(b["x"] - 0.8) < 0.03 and 14 <= a["end_s"] <= 16)

    def test_no_answer_rather_than_a_guess(self):
        self.assertEqual(self.film(*[None] * 6), [])
        self.assertEqual(self.film(*[(0.1, 0.9)] * 6), [])
        self.assertEqual(self.film(*[0.3] * 6, camera=range(6)), [])
        self.assertEqual(self.film(0.3, None, None, None, None, None, None), [])
        self.assertEqual(motion.subject_hints("missing.mp4", 0, 5, width=1920, height=1080), [])
        self.assertEqual(motion.subject_hints("x.mp4", 5, 5, width=1920, height=1080), [])

    def test_nobody_is_placed_between_two_places(self):
        for n in (1, 2, 3):
            for places in ([0.2] * n + [0.8] * 8, [0.2] * 8 + [0.8] * n):
                for h in self.film(*places):
                    self.assertTrue(min(abs(h["x"] - 0.2), abs(h["x"] - 0.8)) < 0.03, (places, h))

    def scene(self, shake, gesture, drift=0.0):
        """A dim figure at 0.22 and a poster with strong lines at 0.83, seen by a camera that shakes by `shake` columns."""
        def decode(path, start_s, length_s, rows, timeout_s):
            out = []
            for n in range(8 * motion.FPS):
                at = shake * (n % 3 - 1) + drift * n
                fine = [90 + (80 if 0.76 <= x < 0.90 and int(x * 100) % 4 < 2 else 0) + (35 if 0.17 <= x < 0.27 else 0)
                        + (gesture * (n % 2) if 0.20 <= x < 0.25 else 0) for x in ((i / 16 + at) / 64 for i in range(1024))]
                out.append(bytes(int(sum(fine[c * 16:c * 16 + 16]) / 16) for c in range(64)) * rows)
            return b"".join(out)
        return motion.subject_hints("x.mp4", 0, 8, width=1920, height=1080, decode=decode)

    def test_a_moving_camera_gives_no_answer(self):
        """Seen in the review of pull request 280: a poster won against the person."""
        still = self.scene(0, 60)
        self.assertEqual(len(still), 1)
        self.assertAlmostEqual(still[0]["x"], 0.22, delta=0.03)
        for shake, gesture, drift in ((0.25, 0, 0), (0.5, 0, 0), (0.5, 60, 0), (1, 60, 0), (0, 0, 0.1), (0, 60, 0.1), (0, 0, 0.03)):
            with self.subTest(shake=shake, gesture=gesture, drift=drift):
                self.assertEqual([h for h in self.scene(shake, gesture, drift) if abs(h["x"] - 0.22) > 0.05], [])

    def test_an_estimate_is_flagged(self):
        for estimated in (True, False):
            piece = FR.Piece(0, 100, (FR.Hint(0, 100, F(1, 4), F(1, 5), F(3, 10), estimated),))
            f = FR.frame_piece(piece, (1920, 1080), (1080, 1920), max_travel=F(1, 10))
            self.assertEqual("SUBJECT_ESTIMATED" in [c for c, _ in f.flags], estimated)
            self.assertLess(f.visible[0], 0.2)

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is not installed")
    def test_a_real_file_with_noise(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "a.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=gray:s=640x360:r=25:d=6,noise=alls=8:allf=t", "-f", "lavfi", "-i", "testsrc2=s=90x200:r=25:d=6", "-filter_complex",
                            "[0][1]overlay=x='430+20*sin(4*t)':y=120", "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "ultrafast", str(path)], check=True, timeout=60)
            got = motion.subject_hints(str(path), 1, 5, width=640, height=360)
            shelf = Path(d) / "b.mp4"                       # a still picture with many edges behind the person, camera noise included
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "smptebars=s=640x360:r=25:d=6,noise=alls=12:allf=t", "-f", "lavfi", "-i", "testsrc2=s=90x200:r=25:d=6", "-filter_complex",
                            "[0][1]overlay=x='430+20*sin(4*t)':y=120", "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "ultrafast", str(shelf)], check=True, timeout=60)
            behind = motion.subject_hints(str(shelf), 1, 5, width=640, height=360)
        self.assertEqual(len(got), 1)
        self.assertAlmostEqual(got[0]["x"], 475 / 640, delta=0.05)
        self.assertEqual([round(h["x"], 1) for h in behind], [0.7])


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is not installed")
class RealCrop(unittest.TestCase):
    """The arithmetic against real pixels: ffmpeg applies fit, zoom and pan as the edit plan defines them."""
    FRAME = (180, 320)

    def draw(self, size, marker_x, framing):
        """Grey picture with a white column at `marker_x` (px); returns one row of the finished frame."""
        (w, h), (fw, fh) = size, self.FRAME
        t = framing.transform
        z, pan = (t.zoom_permille, t.pan_px) if t else (1000, 0)
        sw, sh = (round(v) for v in FR.scaled(size, self.FRAME, z))
        x, y = round(F(fw - sw, 2) + pan), round(F(fh - sh, 2))
        canvas = (fw + 2 * sw, fh + 2 * sh)                  # room on every side, then cut the frame out
        chain = (f"color=c=gray:s={w}x{h}:d=1:r=1,drawbox=x={marker_x - 4}:y=0:w=8:h={h}:c=white:t=fill,format=gray,"
                 f"scale={sw}:{sh},pad={canvas[0]}:{canvas[1]}:{sw + x}:{sh + y}:black,crop={fw}:{fh}:{sw}:{sh}")
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "f.raw"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", chain, "-frames:v", "1", "-f", "rawvideo",
                            "-pix_fmt", "gray", str(out)], check=True, timeout=60, shell=False, capture_output=True)
            data = out.read_bytes()
        self.assertEqual(len(data), fw * fh)
        return data

    def check(self, size, marker_x):
        x = F(marker_x, size[0])
        hint = FR.Hint(0, 10, x, max(F(0), x - F(1, 50)), min(F(1), x + F(1, 50)))
        f = FR.frame_piece(FR.Piece(0, 10, (hint,)), size, self.FRAME, max_travel=F(1, 10))
        self.assertEqual(f.layout, "fill")
        data = self.draw(size, marker_x, f)
        fw, fh = self.FRAME
        self.assertGreater(min(data), 60, "an empty (black) edge is visible")
        row = data[fw * (fh // 2):fw * (fh // 2 + 1)]
        white = [i for i, v in enumerate(row) if v > 200]
        self.assertTrue(white, "the marker is not visible")
        lo, hi = f.visible
        expected = (float(x) - lo) / (hi - lo) * fw
        self.assertAlmostEqual((white[0] + white[-1] + 1) / 2, expected, delta=2)
        return (white[0] + white[-1] + 1) / 2

    def test_marker_lands_where_the_arithmetic_says(self):
        for marker in (112, 160, 216):
            self.assertAlmostEqual(self.check((320, 180), marker), 90, delta=2)      # inner subject: centred
        self.assertGreater(self.check((320, 180), 308), 130)                         # near the edge: visible, off centre
        self.check((240, 180), 100)
        self.check((180, 320), 60)                                                   # already vertical: untouched


if __name__ == "__main__":
    unittest.main()
