"""Editor Agent core (T-EDT-003). Synthetic Croatian and English transcripts, briefs from the real CreativeDirector.
Offline: no media is opened and no external program runs.

Run from orchestrator/:  python -B -I -m unittest discover -s tests -p test_editor.py
"""
import copy
import json
import random
import sys
import unittest
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from creative_director import Annotation, CallbackAnnotation, CreativeDirector, Material
from creative_director import Segment as Line
from edit_plan import EditPlan, frames, plan_from_brief, validate_plan
from editor import EditorConfig, build_edit
from editor.text import chunk_words, classify_repeat, inner_restart, match_keywords

CD = CreativeDirector()
FPS = 25
H = "a" * 64


def note(a, b, kind, conf=0.8, sid="v1", why="judged by a person"):
    return Annotation(sid, a, b, kind, why, conf, "human:t")


class Case:
    """A transcript as (start_s, end_s, text) lines, its brief, and the matching editor inputs."""

    def __init__(self, lines, notes=(), *, verification="reviewed", speaker="creator", speakers=("creator",), fps=FPS,
                 length_s=None, callbacks=(), sid="v1"):
        self.sid, self.fps, self.lines = sid, fps, lines
        segs = [Line.make(sid, a, b, t, verification, speaker) for a, b, t in lines]
        self.brief = CD.plan(Material.build(segs, creator_speakers=speakers, annotations=list(notes),
                                            callback_annotations=list(callbacks)), mode="long_form")
        n = int((length_s or lines[-1][1] + 5) * fps)
        self.inventory = {"sources": [{"source_id": sid, "path": "C:\\Synth\\Media\\a.mp4", "frame_rate": {"num": fps, "den": 1},
                                       "duration_frames": n, "content_hash": H, "origin": "creator_recording"}]}
        self.transcript = {sid: [{"start_frame": round(a * fps), "end_frame": round(b * fps), "text": t,
                                  "speaker": speaker} for a, b, t in lines]}

    def quiet(self, *extra_loud):
        """Audio that is quiet in every gap between lines, except in the given (start_s, end_s) parts."""
        out = []
        for (_, a, _), (b, _, _) in zip(self.lines, self.lines[1:]):
            for x, y in extra_loud:
                if x < b and a < y:
                    if x > a:
                        out.append((a, x))
                    a = y
            if b - a >= 0.3:
                out.append((a, b))
        return {self.sid: [{"start_s": a, "end_s": b, "kind": "quiet"} for a, b in out]}

    def build(self, audio="quiet", brief=None, **kw):
        return build_edit(brief if brief is not None else self.brief, self.inventory, self.transcript,
                          audio=self.quiet() if audio == "quiet" else audio, **kw)


def asset(aid="fan1", kind="b_roll", keywords=("ventilator",), rights="attested", **kw):
    d = {"asset_id": aid, "kind": kind, "path": f"C:\\Synth\\Assets\\{aid}.mp4", "frame_rate": {"num": FPS, "den": 1},
         "duration_frames": 250, "content_hash": "b" * 64, "rights": rights, "keywords": list(keywords)}
    d.update(kw)
    return d


def ranges(res, purpose="dialogue"):
    return [(s.source_in, s.source_out) for s in res.plan.segments if s.purpose == purpose]


def picked(items, kind, action=None):
    return [d for d in items if d.kind == kind and action in (None, d.action)]


HR = [(1, 5, "Danas testiram ventilator u komori."), (6.3, 11, "Vlaga stalno pada, a čini se da je senzor ispravan."),
      (11.4, 16, "Zato mjerim svaki sat i zapisujem rezultate."), (16.3, 21, "Ventilator puše suhi zrak ravno na gljive."),
      (21.2, 25, "Sutra dodajem ovlaživač.")]
WHOLE = [note(1, 5, "central_statement"), note(21.2, 25, "opinion")]     # one section over all lines


class Base(unittest.TestCase):
    def ok(self, res, backend="local", transcript=None):
        self.assertIsNotNone(res.plan, res.report.to_dict())
        self.assertEqual([i.to_dict() for i in res.report.errors], [])
        again = validate_plan(res.plan, transcript=transcript, backend=backend)
        self.assertTrue(again.ok, again.to_dict())
        self.assertEqual(EditPlan.from_dict(json.loads(json.dumps(res.plan.to_dict()))), res.plan)
        json.dumps(res.to_dict(), allow_nan=False)
        return res

    def assertWordsWhole(self, case, res):
        """No cut falls inside a transcript entry, and the body keeps the source order."""
        for a, b in ranges(res):
            for r in case.transcript[case.sid]:
                self.assertFalse(r["start_frame"] < a < r["end_frame"] or r["start_frame"] < b < r["end_frame"],
                                 (a, b, r["text"]))

    def refused(self, res, code):
        self.assertIsNone(res.plan)
        self.assertEqual(res.report.codes("error"), [code], res.report.to_dict())


class PauseTests(Base):
    def test_dead_air_is_tightened_when_transcript_and_audio_agree(self):
        c = Case(HR, WHOLE)
        res = self.ok(c.build())
        self.assertWordsWhole(c, res)
        cut = picked(res.decisions, "pause", "tightened")
        self.assertEqual(len(cut), 1)                                  # only the 1.3 s gap is over the threshold
        self.assertGreaterEqual(cut[0].source_in, 125 + 4)             # room stays after the last word ...
        self.assertLessEqual(cut[0].source_out, 157 - 4)               # ... and before the next one
        a, b = ranges(res)[:2]
        self.assertEqual((a[1], b[0]), (cut[0].source_in, cut[0].source_out))
        base = plan_from_brief(c.brief, c.inventory, c.transcript, backend="local")
        self.assertLess(res.report.total_duration_frames, base.report.total_duration_frames + 10)
        self.assertEqual(res.stats["speech_removed_s"], 0)
        self.assertAlmostEqual(res.stats["silence_tightened_s"], (cut[0].source_out - cut[0].source_in) / FPS, places=3)

    def test_audio_disagreement_keeps_the_pause(self):
        c = Case(HR, WHOLE)
        res = self.ok(c.build(audio=c.quiet((5.3, 6.1))))              # something audible fills the gap
        self.assertEqual(picked(res.decisions, "pause", "tightened"), [])
        self.assertTrue(any("not in the transcript" in d.reason for d in picked(res.decisions, "pause", "kept")))
        self.assertEqual(picked(self.ok(c.build(audio={"v1": []})).decisions, "pause", "tightened"), [])

    def test_transcript_alone_is_treated_conservatively(self):
        c = Case(HR, WHOLE)
        res = self.ok(c.build(audio=None))
        self.assertEqual(picked(res.decisions, "pause", "tightened"), [])
        self.assertTrue(any("without audio" in d.reason for d in picked(res.decisions, "pause", "kept")))
        lower = EditorConfig(transcript_only_threshold_s=1.2, transcript_only_kept_s=0.8)
        self.assertEqual(len(picked(self.ok(c.build(audio=None, config=lower)).decisions, "pause", "tightened")), 1)
        never = EditorConfig(transcript_only_threshold_s=None)
        self.assertEqual(picked(self.ok(c.build(audio=None, config=never)).decisions, "pause", "tightened"), [])

    LONG = [HR[0], (9, 13, HR[1][2]), (13.4, 17, HR[2][2])]            # 4 s gap: the director writes its generic note

    def test_generic_preserve_note_yields_to_measured_dead_air(self):
        c = Case(self.LONG, [note(1, 5, "opinion"), note(13.4, 17, "opinion")])
        self.assertTrue(any("pause p1" in p for s in c.brief.arcs[0].sections for p in s.preserve))
        res = self.ok(c.build())
        d = picked(res.decisions, "pause", "tightened")[0]
        self.assertAlmostEqual(4 - (d.source_out - d.source_in) / FPS, 0.8, delta=0.05)
        self.assertTrue(any("unless audio shows" in e for e in d.evidence) and any("measured quiet" in e for e in d.evidence))
        self.assertEqual(res.stats["time_removed_s"], res.stats["silence_tightened_s"])
        self.assertAlmostEqual(res.stats["time_removed_s"], 3.2, delta=0.05)

    def test_named_pause_stays_without_full_evidence(self):
        notes = [note(1, 5, "opinion"), note(13.4, 17, "opinion")]
        c = Case(self.LONG, notes)
        loud = c.quiet((6, 7))
        for name, audio in (("no audio data", None), ("measured, never quiet", {"v1": []}), ("sound in the pause", loud)):
            with self.subTest(name):
                self.assertEqual(ranges(self.ok(c.build(audio=audio))), ranges(self.ok(c.build(audio=None))))
                self.assertEqual(len(ranges(c.build(audio=audio))), 1)
        for kind in ("humor_or_reaction", "reveal", "demonstration"):
            with self.subTest(kind):
                self.assertEqual(len(ranges(self.ok(Case(self.LONG, notes + [note(9, 13, kind, 0.3)]).build()))), 1)
        generic = next(p for s in c.brief.arcs[0].sections for p in s.preserve)
        for wish in ("pause p1: the beat before the reveal", generic + ", she looks at the fan", "p1 is a reaction"):
            for wishes in ([wish], [generic, wish], [wish, generic]):
                with self.subTest(wishes):
                    b = c.brief.to_dict()
                    b["arcs"][0]["sections"][0]["preserve"] = wishes
                    self.assertEqual(len(ranges(self.ok(c.build(brief=b)))), 1)

    def test_pauses_next_to_protected_moments_are_kept(self):
        for kind in ("humor_or_reaction", "reveal", "demonstration", "other"):
            for span in (HR[0], HR[1]):                                # the moment before and the moment after the pause
                with self.subTest(kind=kind, span=span[0]):
                    c = Case(HR, [note(span[0], span[1], kind), note(21.2, 25, "opinion")])
                    b = copy.deepcopy(c.brief.to_dict())
                    res = self.ok(c.build(brief=b))
                    self.assertEqual(picked(res.decisions, "pause", "tightened"), [])

    def test_unlocatable_preserve_note_protects_the_whole_section(self):
        c = Case(HR, WHOLE)
        b = c.brief.to_dict()
        b["arcs"][0]["sections"][0]["preserve"] = ["keep the long look at the chamber"]
        self.assertEqual(picked(self.ok(c.build(brief=b)).decisions, "pause", "tightened"), [])

    def test_every_noticeable_pause_has_a_reason(self):
        c = Case(HR, WHOLE)
        for audio in ("quiet", None):
            res = c.build(audio=audio)
            gaps = [g for g in zip(HR, HR[1:]) if g[1][0] - g[0][1] >= 0.5]
            self.assertEqual(len(picked(res.decisions, "pause")), len(gaps))
            self.assertTrue(all(d.reason and d.evidence for d in picked(res.decisions, "pause")))

    def test_quiet_inside_an_entry_is_only_suggested(self):
        c = Case([(0, 8, "Danas testiram komoru."), (8.3, 12, "Vlaga pada.")], [note(0, 8, "opinion"), note(8.3, 12, "opinion")])
        res = self.ok(c.build(audio={"v1": [{"start_s": 3, "end_s": 6, "kind": "quiet"}]}))
        self.assertEqual(len(ranges(res)), 1)
        self.assertEqual(len(picked(res.suggestions, "pause")), 1)


class RepeatTests(Base):
    def take(self, first, second, gap=0.8, notes=(), extra=(), **kw):
        lines = [(1, 5, "Danas testiram novu komoru."), (5.8, 8, first), (8 + gap, 13 + gap, second),
                 (13.4 + gap, 17 + gap, "To je sve za danas.")] + list(extra)
        c = Case(lines, [note(1, 5, "opinion"), note(13.4 + gap, 17 + gap, "opinion"), *notes])
        res = self.ok(c.build(**kw))
        self.assertWordsWhole(c, res)
        return c, res

    def kept_text(self, c, res):
        return [r["text"] for a, b in ranges(res) for r in c.transcript["v1"] if a <= r["start_frame"] < b]

    def test_unfinished_start_is_cut_and_the_full_version_stays(self):
        for first, second in (("Ventilator stalno puše", "Ventilator stalno puše suhi zrak na gljive."),
                              ("I want to sho-", "I want to show you the fan."),
                              ("Čini se da je,", "Čini se da je senzor ipak ispravan.")):
            with self.subTest(first=first):
                c, res = self.take(first, second)
                self.assertEqual(self.kept_text(c, res), [c.lines[0][2], second, c.lines[3][2]])
                d = picked(res.decisions, "repeat", "cut")[0]
                self.assertTrue(d.reason and d.evidence)
                self.assertEqual(res.stats["speech_removed_s"], 2.2)
                # the pause before the removed take is still there: 0.8 s between the kept lines
                (_, out), (back, _) = ranges(res)[:2]
                self.assertAlmostEqual((out - 125 + 220 - back) / FPS, 0.8, delta=0.05)

    def test_long_exact_retake_is_cut_once(self):
        line = "Ventilator stalno puše suhi zrak ravno na gljive."
        c, res = self.take(line, line)
        self.assertEqual(self.kept_text(c, res).count(line), 1)

    def test_chain_of_restarts_leaves_no_sliver(self):
        lines = [(1, 5, "Danas testiram komoru."), (5.8, 7, "I want to show"), (7.8, 9.4, "I want to show you the"),
                 (10.2, 14, "I want to show you the fan."), (14.4, 18, "To je sve.")]
        c = Case(lines, [note(1, 5, "opinion"), note(14.4, 18, "opinion")])
        res = self.ok(c.build())
        self.assertEqual(self.kept_text(c, res), [lines[0][2], lines[3][2], lines[4][2]])
        self.assertEqual(len(ranges(res)), 2)

    def test_not_cut(self):
        full = "Ventilator stalno puše suhi zrak ravno na gljive."
        cases = {
            "short emphasis": (dict(first="Radi, stvarno radi!", second="Radi, stvarno radi!"), True),
            "short exact line": (dict(first="Ovo je važno.", second="Ovo je važno."), True),
            "finished sentence that is extended": (dict(first="It really works.", second="It really works because of the fan."), True),
            "suspense": (dict(first="A onda je sve...", second="A onda je sve puklo."), True),
            "different words": (dict(first="Senzor je potpuno ispravan danas.", second="Ventilator puše suhi zrak."), False),
            "similar words": (dict(first="Ventilator stalno puše topli zrak na gljive.", second=full), True),
            "too far apart": (dict(first="Ventilator stalno puše", second=full, gap=2.4), True),
            "no gap to cut in": (dict(first="Ventilator stalno puše", second=full, gap=0.0), True),
            "refrain": (dict(first=full, second=full, extra=[(20, 24, full)]), True),
            "part of a moment": (dict(first="Ventilator stalno puše", second=full, notes=[note(5.8, 8, "central_statement", 0.3)]), True),
            "next to a joke": (dict(first="Ventilator stalno puše", second=full, notes=[note(8.8, 13.8, "humor_or_reaction", 0.3)]), True),
            "switched off": (dict(first="Ventilator stalno puše", second=full, config=EditorConfig(cut_restarts=False)), True),
        }
        for name, (kw, suggested) in cases.items():
            with self.subTest(name):
                c, res = self.take(**kw)
                self.assertEqual(picked(res.decisions, "repeat", "cut"), [])
                self.assertEqual(self.kept_text(c, res)[:4], [t for _, _, t in c.lines[:4]])
                self.assertEqual(bool(picked(res.suggestions, "repeat")), suggested)

    def test_sound_between_takes_blocks_the_cut(self):
        lines = [(1, 5, "Danas testiram."), (5.8, 8, "Ventilator stalno puše"), (9.2, 13, "Ventilator stalno puše suhi zrak."),
                 (13.4, 17, "To je sve.")]
        c = Case(lines, [note(1, 5, "opinion"), note(13.4, 17, "opinion")])
        self.assertEqual(len(picked(c.build().decisions, "repeat", "cut")), 1)
        res = self.ok(c.build(audio=c.quiet((8.1, 8.8))))              # a laugh or a remark nobody transcribed
        self.assertEqual(picked(res.decisions, "repeat", "cut"), [])

    def test_invented_repeat_does_not_remove_the_real_words(self):
        line = "Ventilator stalno puše suhi zrak ravno na gljive."
        lines = [(1, 5, "Danas testiram."), (5.8, 10, line), (10.8, 14, line), (14.4, 17, "To je sve.")]
        c = Case(lines, [note(1, 5, "opinion"), note(14.4, 17, "opinion")])
        self.assertEqual(len(picked(c.build().decisions, "repeat", "cut")), 1)
        res = self.ok(c.build(audio={"v1": [{"start_s": 5, "end_s": 5.8, "kind": "quiet"}, {"start_s": 10, "end_s": 14.4, "kind": "quiet"}]}))
        self.assertEqual(picked(res.decisions, "repeat", "cut"), [])

    def test_callback_survives(self):
        line = "Ventilator nikad nije kriv za sve probleme."
        lines = [(0, 4, line), (4.8, 9, line), (9.3, 14, "Danas mjerim vlagu."), (50, 54, "Ipak je bio kriv.")]
        c = Case(lines, callbacks=[CallbackAnnotation(("v1", 0, 4), ("v1", 50, 54), "the claim returns as a joke", 0.8, "human:t")])
        res = self.ok(c.build())
        self.assertEqual(picked(res.decisions, "repeat", "cut"), [])

    def test_fillers_and_inner_restarts_are_reported_only(self):
        c, res = self.take("Um, ovaj, danas mjerim vlagu.", "I want to I want to show the fan.")
        self.assertEqual(len(ranges(res)), 1)
        self.assertEqual(len(picked(res.suggestions, "filler")), 1)
        self.assertEqual(len(picked(res.suggestions, "repeat")), 1)

    def test_text_rules(self):
        self.assertIsNone(classify_repeat("", "x"))
        self.assertEqual(classify_repeat("I want to", "I want to go")[0], "restart")
        self.assertEqual(inner_restart("I want to I want to show"), "i want to")
        self.assertIsNone(inner_restart("jako jako dobro"))
        self.assertEqual(match_keywords(["ventilator"], "Dva ventilatora pušu")[:2], (0, 1))
        self.assertEqual(match_keywords(["plant"], "The plane is late")[:2], (0, 0))


class ColdOpenTests(Base):
    LINES = [(0, 6, "Danas testiram domaću komoru za gljive."), (6.5, 12, "Senzor vlage stalno pada."),
             (40, 45, "Tjedan dana sam krivio senzor."), (46.3, 50, "Ventilator je sušio zrak cijelo vrijeme."),
             (51, 53, "Baš sam pametan."), (54, 60, "Sljedeći tjedan radim nova vrata.")]

    def case(self, kind="humor_or_reaction", conf=0.8):
        return Case(self.LINES, [note(46.3, 50, kind, conf), note(0, 6, "opinion", 0.3), note(54, 60, "opinion", 0.3)])

    def test_arc_cold_open_shows_the_whole_moment_untouched(self):
        c = self.case()
        self.assertEqual(next(a.name for a in c.brief.arcs if a.arc_id == c.brief.recommended_arc_id), "cold_open")
        res = self.ok(c.build())
        a, b = ranges(res)[0]
        self.assertLessEqual(a, 40 * FPS)                              # setup line ...
        self.assertGreaterEqual(b, 53 * FPS)                           # ... and the reaction after it
        self.assertEqual(picked(res.decisions, "cold_open")[0].action, "placed")
        self.assertEqual(sum(x <= 46.3 * FPS < y for x, y in ranges(res)), 2)       # and again at its own place
        self.assertGreater(res.stats["speech_repeated_in_cold_open_s"], 0)

    def test_chronological_brief_gets_no_cold_open_unless_asked(self):
        c = self.case("central_statement", 0.5)
        self.assertEqual(c.brief.recommended_arc_id, "arc1")
        self.assertTrue(c.brief.hooks)
        res = self.ok(c.build())
        self.assertEqual(picked(res.decisions, "cold_open"), [])
        self.assertLess(ranges(res)[0][0], 10)
        forced = self.ok(c.build(config=EditorConfig(force_cold_open=True)))
        self.assertTrue(ranges(forced)[0][0] <= 46.3 * FPS < ranges(forced)[0][1])

    def test_forced_without_a_hook_is_explained(self):
        c = Case(HR, WHOLE)
        self.assertFalse(c.brief.hooks)
        res = self.ok(c.build(config=EditorConfig(force_cold_open=True)))
        self.assertEqual(picked(res.decisions, "cold_open")[0].action, "skipped")


class FullCoverageTests(Base):
    FULL = EditorConfig(coverage="full")
    LINES = [(0, 5, "Prvo slažem policu."), (5.4, 9, "Danas testiram komoru."), (100, 105, "Ovo nitko nije označio."),
             (105.4, 110, "Ni ovo nije označeno."), (200, 205, "Senzor vlage pada."), (205.4, 210, "To je sve.")]

    def case(self, speakers=None, notes=((5.4, 9), (200, 205))):
        c = Case(self.LINES, [note(a, b, "opinion", 0.3) for a, b in notes])
        for i, r in enumerate(c.transcript["v1"]):
            r["speaker"] = speakers[i] if speakers else "creator"
        return c

    def said(self, c, res):
        return [r["text"] for a, b in ranges(res) for r in c.transcript["v1"] if a <= r["start_frame"] < b]

    def test_keeps_everything_the_creator_says_in_order(self):
        c = self.case()
        self.assertGreater(self.ok(c.build()).stats["speech_left_out_s"], 0)
        res = self.ok(c.build(config=self.FULL))
        self.assertWordsWhole(c, res)
        self.assertEqual(self.said(c, res), [t for _, _, t in self.LINES])
        self.assertEqual((res.stats["speech_left_out_s"], res.stats["speech_removed_s"]), (0, 0))
        self.assertLess(res.stats["total_duration_s"], 35)             # two 90 s silences are gone
        self.assertEqual([m.name for m in res.plan.markers][0], "Lead-in")
        self.assertEqual(len(res.plan.markers), 3)                     # lead-in and the brief's two sections
        quiet_unknown = self.ok(c.build(audio={"v1": []}, config=self.FULL))
        self.assertGreater(quiet_unknown.stats["total_duration_s"], 200)       # measured sound: nothing is dead air

    def test_others_are_left_out_with_a_record(self):
        c = self.case(["creator", "creator", "other", None, "creator", "creator"])
        res = self.ok(c.build(config=self.FULL))
        self.assertEqual(self.said(c, res), [self.LINES[i][2] for i in (0, 1, 4, 5)])
        d = picked(res.decisions, "range", "skipped")
        self.assertEqual([len(x.evidence) for x in d], [2])
        self.assertIn("EDITOR_SPEECH_NOT_ATTRIBUTED", res.report.codes("warning"))
        for a, b in ranges(res):                                       # not even a frame of the other voice
            self.assertFalse(a < 110 * FPS and 100 * FPS < b)

    def test_unlabelled_lines_count_only_inside_a_creator_moment(self):
        c = self.case([None] * 6)
        self.assertEqual(self.said(c, self.ok(c.build(config=self.FULL))), [self.LINES[1][2], self.LINES[4][2]])
        c = self.case(["other"] * 6)
        self.refused(c.build(config=self.FULL), "EDITOR_SPEAKER_NOT_CREATOR")

    def test_neighbour_rounding_does_not_lend_attribution(self):
        c = self.case([None] * 6)
        c.transcript["v1"][1]["end_frame"] = 226
        c.transcript["v1"][2].update(start_frame=225, end_frame=300)   # one frame of overlap, as rounding outwards gives
        res = self.ok(c.build(config=self.FULL))
        left_out = " ".join(e for d in picked(res.decisions, "range", "skipped") for e in d.evidence)
        self.assertIn("transcript entry 2:", left_out)
        self.assertNotIn("transcript entry 1:", left_out)

    def test_overlapping_voice_is_reported_and_footage_not_doubled(self):
        c = self.case(["creator", "other", "creator", "creator", "creator", "creator"], notes=((0, 5), (200, 205)))
        rows = c.transcript["v1"]
        rows[1].update(start_frame=50, end_frame=80)
        rows[2].update(start_frame=110, end_frame=200)
        res = self.ok(c.build(audio=None, config=self.FULL))
        self.assertIn("EDITOR_OTHER_VOICE_AUDIBLE", res.report.codes("warning"))
        r = ranges(res)
        self.assertTrue(all(a[1] <= b[0] for a, b in zip(r, r[1:])), r)

    def test_restarts_and_jokes_follow_the_same_rules(self):
        lines = [(0, 4, "Danas testiram komoru."), (5, 7, "Ventilator stalno puše"), (7.8, 12, "Ventilator stalno puše suhi zrak."),
                 (13.3, 16, "Baš sam pametan."), (17.3, 20, "To je sve.")]
        c = Case(lines, [note(13.3, 16, "humor_or_reaction", 0.3)])
        for r in c.transcript["v1"]:
            r["speaker"] = "creator"
        res = self.ok(c.build(config=self.FULL))
        self.assertEqual(self.said(c, res), [lines[i][2] for i in (0, 2, 3, 4)])
        self.assertEqual(len(ranges(res)), 2)                          # both pauses around the joke are untouched

    def test_no_cold_open_and_sources_in_inventory_order(self):
        c = ColdOpenTests().case()
        for r in c.transcript["v1"]:
            r["speaker"] = "creator"
        extra = copy.deepcopy(c.inventory["sources"][0])
        extra.update(source_id="a0", content_hash="c" * 64, path="C:\\Synth\\Media\\b.mp4")
        c.inventory["sources"].append(extra)
        c.transcript["a0"] = [{"start_frame": 10, "end_frame": 90, "text": "Dodatna snimka.", "speaker": "creator"}]
        res = self.ok(c.build(config=EditorConfig(coverage="full", force_cold_open=True)))
        self.assertEqual(picked(res.decisions, "cold_open")[0].action, "skipped")
        order = [s.source_id for s in res.plan.segments if s.purpose == "dialogue"]
        self.assertEqual(order, sorted(order, reverse=True))
        self.assertIn("a0", order)
        starts = [s.source_in for s in res.plan.segments if s.source_id == "v1"]
        self.assertEqual(starts, sorted(starts))

    def test_bad_value(self):
        with self.assertRaises(ValueError):
            EditorConfig(coverage="all")


class ReviewTests(Base):
    """Findings of the independent review of pull request 267."""
    FULL = EditorConfig(coverage="full")

    def test_unstated_speaker_is_left_out_not_relabelled(self):
        c = Case(HR, WHOLE)
        c.transcript["v1"][2]["speaker"] = None
        res = self.ok(c.build(config=EditorConfig(captions=True)))
        rows = c.transcript["v1"]
        self.assertFalse(any(a < rows[2]["end_frame"] and rows[2]["start_frame"] < b for a, b in ranges(res)))
        self.assertNotIn("mjerim", " ".join(x.text for x in res.plan.captions))
        self.assertEqual(picked(res.decisions, "range", "skipped")[0].evidence, ("transcript entry 2: speaker not stated",))
        w = next(i.message for i in res.report.warnings if i.code == "EDITOR_SPEECH_NOT_ATTRIBUTED")
        self.assertTrue(w.endswith("speaks them: 2"), w)

    def test_cold_open_does_not_borrow_an_unattributed_line(self):
        c = ColdOpenTests().case()
        c.transcript["v1"][4]["speaker"] = None                        # the reaction after the joke
        res = self.ok(c.build())
        self.assertEqual(picked(res.decisions, "cold_open")[0].action, "skipped")

    def second(self, c, **kw):
        s = copy.deepcopy(c.inventory["sources"][0])
        s.update({"source_id": "v2", "path": "C:\\Synth\\Media\\b.mp4", "content_hash": "c" * 64, **kw})
        c.inventory["sources"].append(s)

    def test_full_coverage_reports_recordings_it_cannot_use(self):
        c = Case(HR, WHOLE)
        self.second(c)
        res = self.ok(c.build(config=self.FULL))
        self.assertIn("EDITOR_NO_TRANSCRIPT", res.report.codes("warning"))
        self.assertEqual([d.source_id for d in picked(res.decisions, "range", "skipped")], ["v2"])
        c.inventory["sources"].pop()
        c.transcript["lost"] = [{"start_frame": 0, "end_frame": 9, "text": "Bok.", "speaker": "creator"}]
        res = self.ok(c.build(config=self.FULL))
        w = next(i.message for i in res.report.warnings if i.code == "EDITOR_SOURCE_LEFT_OUT")
        self.assertIn("1 transcript entries of 'lost'", w)

    def test_full_coverage_places_the_same_recording_once(self):
        for kw in ({"content_hash": H}, {"path": "C:\\Synth\\Media\\a.mp4"}, {"path": "c:/synth/media/A.mp4"}):
            with self.subTest(kw):
                c = Case(HR, WHOLE)
                once = self.ok(c.build(config=self.FULL)).report.total_duration_frames
                self.second(c, **kw)
                c.transcript["v2"] = copy.deepcopy(c.transcript["v1"])
                res = self.ok(c.build(config=self.FULL))
                self.assertEqual(res.report.total_duration_frames, once)
                self.assertEqual([d.source_id for d in picked(res.decisions, "range", "skipped")], ["v2"])

    def test_other_segmentation_is_refused(self):
        lines = [(0, 5, "Danas testiram komoru."), (5.4, 9, "Vlaga pada.")]
        c = Case(lines, [note(5.4, 9, "opinion")])
        c.transcript["v1"] = [{"start_frame": 0, "end_frame": 225, "text": "Danas testiram komoru. Vlaga pada.",
                               "speaker": "creator"}]
        for cfg in (EditorConfig(), self.FULL):
            self.refused(c.build(audio=None, config=cfg), "EDITOR_TRANSCRIPT_MISMATCH")

    def test_zero_length_last_word_does_not_raise(self):
        c = Case(HR, WHOLE, length_s=25)
        r = c.transcript["v1"][-1]
        end = r["end_frame"]
        r["words"] = [{"start_frame": r["start_frame"], "end_frame": end, "text": "Sutra"},
                      {"start_frame": end, "end_frame": end, "text": "dodajem"}, {"start_frame": end, "end_frame": end, "text": "ovlaživač."}]
        res = self.ok(c.build(assets=[asset(keywords=["ovlaživač"])]))
        self.assertEqual(ranges(res, "b_roll"), [])

    def test_duplicate_source_id_is_refused(self):
        c = Case(HR, WHOLE)
        self.second(c, source_id="v1")
        self.refused(c.build(), "EDITOR_INVENTORY_INVALID")

    def test_signs_and_units_are_words(self):
        for a, b in (("Vani je danas bilo oko 5 stupnjeva.", "Vani je danas bilo oko -5 stupnjeva."),
                     ("Vlaga je danas pala za 5 %.", "Vlaga je danas pala za 5 \u20ac.")):
            self.assertEqual(classify_repeat(a, b)[0], "similar")
        self.assertEqual(classify_repeat("Imamo 3-5 dana za to.", "Imamo 3-5 dana za to.")[0], "exact")


class OverlayTests(Base):
    def test_picture_goes_over_matching_words_without_its_sound(self):
        c = Case(HR, WHOLE)
        res = self.ok(c.build(assets=[asset(keywords=["gljive"])]))
        s = next(s for s in res.plan.segments if s.purpose == "b_roll")
        self.assertEqual((s.media, s.track_id), ("video", "broll"))
        self.assertEqual({t.track_id: t.index for t in res.plan.tracks}["broll"], 2)
        d = picked(res.decisions, "asset", "placed")[0]
        self.assertEqual(d.source_in, round(16.3 * FPS))
        n = d.record_out - d.record_in
        self.assertTrue(2 * FPS <= n <= 6 * FPS)

    def test_uncleared_or_malformed_assets_are_refused_with_a_reason(self):
        c = Case(HR, WHOLE)
        bad = [asset("a1", rights=None), asset("a2", rights="unknown"), asset("a3", rights="generated_local"),
               asset("a4", content_hash="x"), asset("a5", origin="generated_speech"), asset(None), "nonsense",
               asset("a6", frame_rate={"num": 0}), asset("a7", keywords=[3]), asset("a8", kind="video"),
               asset("a9", path="C:\\Synth\\Media\\a.mp4"), asset("b1", path="fan.mp4"), asset("b2", frame_rate={"num": 5000})]
        res = self.ok(c.build(assets=bad))
        self.assertEqual(len(res.plan.sources), 1)
        self.assertEqual(len(picked(res.decisions, "asset", "skipped")), len(bad))

    def test_pictures_never_cover_protected_moments(self):
        for kind in ("humor_or_reaction", "reveal", "demonstration"):
            c = Case(HR, [note(16.3, 21, kind, 0.3), note(1, 5, "opinion"), note(21.2, 25, "opinion")])
            res = self.ok(c.build(assets=[asset("g1", keywords=["gljive"]), asset("s1", keywords=["rezultate"])]))
            why = [d.reason for d in picked(res.decisions, "asset", "skipped")]
            self.assertTrue(any("g1" in w and "protected" in w for w in why), why)
            joke = next(d for d in res.decisions if d.kind == "range")
            moment = [16.3 * FPS - joke.source_in, 21 * FPS - joke.source_in]
            for d in picked(res.decisions, "asset", "placed"):
                self.assertLessEqual(d.record_out, moment[0])

    def test_on_camera_note_protects_an_ordinary_moment(self):
        for why, placed in (("the fan is shown on camera", 0), ("states an opinion", 1)):
            c = Case(HR, [note(16.3, 21, "opinion", why=why), note(1, 5, "opinion"), note(21.2, 25, "opinion")])
            res = self.ok(c.build(assets=[asset(keywords=["gljive"])]))
            self.assertEqual(len(picked(res.decisions, "asset", "placed")), placed)

    def test_spacing_and_minimum_length(self):
        c = Case(HR, WHOLE)
        two = [asset("a1", keywords=["rezultate"]), asset("a2", keywords=["gljive"])]
        self.assertEqual(len(ranges(self.ok(c.build(assets=two)), "b_roll")), 1)
        close = EditorConfig(broll_spacing_s=0)
        self.assertEqual(len(ranges(self.ok(c.build(assets=two, config=close)), "b_roll")), 2)
        self.assertEqual(ranges(self.ok(c.build(assets=[asset(keywords=["gljive"], duration_frames=20)])), "b_roll"), [])

    def test_needs_are_stable_and_filled_by_id(self):
        lines = [(i * 6, i * 6 + 5.5, f"Danas objašnjavam korak broj {i} gdje komora treba vlagu.") for i in range(12)]
        c = Case(lines, [note(0, 5.5, "opinion"), note(30, 35.5, "explanation"), note(66, 71.5, "opinion")])
        res = self.ok(c.build())
        self.assertGreaterEqual(len(res.asset_needs), 2)
        self.assertIn("diagram", {n.kind for n in res.asset_needs})
        self.assertTrue(all(n.keywords and n.duration_frames >= 2 * FPS and n.brief_item_id for n in res.asset_needs))
        need = res.asset_needs[0]
        filled = self.ok(c.build(assets=[asset("pic", need.kind, keywords=[], need_id=need.need_id, is_still=True,
                                               origin="graphic", rights="generated_local")]))
        s = next(s for s in filled.plan.segments if s.purpose == "b_roll")
        self.assertEqual(s.record_in, need.record_in)
        self.assertNotIn(need.need_id, {n.need_id for n in filled.asset_needs})
        self.assertTrue({n.need_id for n in filled.asset_needs} <= {n.need_id for n in res.asset_needs})

    def test_working_labels_are_not_shown_but_real_titles_are(self):
        lines = [(0, 10, "Danas testiram komoru."), (100, 110, "Vlaga pada."), (110.5, 114, "To je sve.")]
        c = Case(lines, [note(0, 10, "opinion"), note(100, 110, "opinion"), note(110.5, 114, "opinion")])
        self.assertEqual(ranges(self.ok(c.build()), "title"), [])
        b = c.brief.to_dict()
        secs = b["arcs"][0]["sections"]
        secs[0]["title"], secs[1]["title"] = "Postavljanje", "Mjerenje vlage"
        res = self.ok(c.build(brief=b, backend="resolve", config=EditorConfig(title_spacing_s=5)), "resolve")
        titles = [s for s in res.plan.segments if s.purpose == "title"]
        self.assertEqual([t.title_text for t in titles], ["Postavljanje", "Mjerenje vlage"])
        self.assertTrue(all(t.title_duration_frames <= 5 * FPS and t.title_position == "upper_third" for t in titles))
        self.assertEqual([m.name for m in res.plan.markers], ["Postavljanje", "Mjerenje vlage"])

    def test_music_only_locally_and_low(self):
        c = Case(HR, WHOLE)
        song = asset("song", "music", origin="music", duration_frames=100000)
        res = self.ok(c.build(assets=[song]))
        m = next(s for s in res.plan.segments if s.purpose == "music")
        self.assertEqual(m.audio_gain_db, -26)
        self.assertEqual(m.source_out, res.report.total_duration_frames)
        res = self.ok(c.build(assets=[song], backend="resolve"), "resolve")
        self.assertEqual(ranges(res, "music"), [])
        self.assertTrue(any("volume" in d.reason for d in picked(res.decisions, "asset", "skipped")))

    def test_resolve_leaves_stills_out(self):
        c = Case(HR, WHOLE)
        still = asset("pic", "diagram", ["gljive"], origin="graphic", is_still=True)
        self.assertEqual(ranges(self.ok(c.build(assets=[still], backend="resolve"), "resolve"), "b_roll"), [])
        self.assertEqual(len(ranges(self.ok(c.build(assets=[still])), "b_roll")), 1)


class CaptionTests(Base):
    CFG = EditorConfig(captions=True, caption_max_chars=24)

    def test_chunks_are_verbatim_and_marked_as_estimated(self):
        c = Case(HR, WHOLE)
        res = self.ok(c.build(config=self.CFG), transcript=c.transcript)
        self.assertEqual(" ".join(x.text for x in res.plan.captions), " ".join(t for _, _, t in HR))
        self.assertIn("čini", " ".join(x.text for x in res.plan.captions))
        self.assertTrue(all(len(x.text) <= 24 and x.duration_frames <= 4 * FPS for x in res.plan.captions))
        self.assertTrue(picked(res.decisions, "caption_timing", "estimated"))
        self.ok(c.build(config=self.CFG, backend="resolve"), "resolve", c.transcript)

    def test_word_times_are_used(self):
        c = Case(HR, WHOLE)
        for r in c.transcript["v1"]:
            ws, a = r["text"].split(), r["start_frame"]
            r["words"] = [{"start_frame": a + 9 * i, "end_frame": a + 9 * i + 9, "text": w} for i, w in enumerate(ws)]
        res = self.ok(c.build(config=self.CFG), transcript=c.transcript)
        self.assertEqual(picked(res.decisions, "caption_timing"), [])
        first, second = res.plan.captions[:2]
        self.assertEqual(second.record_in - first.record_in, 9 * len(first.text.split()))
        c.transcript["v1"][0]["words"].pop()                           # word times that do not fit the text are not used
        res = self.ok(c.build(config=self.CFG))
        self.assertEqual(len(picked(res.decisions, "caption_timing", "estimated")), 1)

    def test_no_word_is_left_over_in_a_flash(self):
        """The 10-minute run of 2026-12-24: 'nož.' alone was on screen for 0.28 s and quality control refused the video."""
        line = "Tako stavimo mjesto kanta berba kanta gljiva micelij nož."
        times = [(i * 10, i * 10 + 10) for i in range(9)]
        chunks = chunk_words(line, times, 42, 100, 25)
        self.assertEqual((len(chunks), " ".join(t for t, _, _ in chunks)), (2, line))
        self.assertGreaterEqual(min(b - a for _, a, b in chunks), 25)
        rnd = random.Random(7)
        for rate in (1.5, 2.5, 3.5, 4.0):                       # words per second, slow to very fast
            for chars in (24, 42):
                t, rows = 0.4, []
                while t < 60:
                    n = rnd.choice((1, 1, 2, 3, 5, 9, 14))
                    d = max(0.2, n / rate)
                    rows.append((round(t, 2), round(t + d, 2), " ".join(rnd.choice(
                        ("da", "kanta", "gljive", "neočekivano", "i", "slama,")) for _ in range(n)) + "."))
                    t += d + rnd.choice((0.0, 0.1, 0.4, 1.5))
                c = Case(rows, [note(*rows[0][:2], "central_statement"), note(*rows[-1][:2], "opinion")])
                cfg = EditorConfig(captions=True, caption_max_chars=chars, coverage="full")
                res = self.ok(c.build(config=cfg), transcript=c.transcript)
                caps = res.plan.captions
                self.assertEqual(" ".join(x.text for x in caps), " ".join(r[2] for r in rows))
                self.assertTrue(all(a.record_in + a.duration_frames <= b.record_in for a, b in zip(caps, caps[1:])))
                # quality control refuses captions under 0.4 s
                flashes = [(x.text, x.duration_frames) for x in caps if x.duration_frames < 0.4 * FPS]
                self.assertEqual(flashes, [], (rate, chars))

    def test_joined_lines_keep_their_records(self):
        """A short line with word times and the next one without: the estimate and both sources must still be named."""
        c = Case([(0, 0.6, "Evo ga."), (0.7, 3.6, "Prvo stavimo mokru slamu u kantu, pa onda micelij.")],
                 [note(0, 0.6, "central_statement"), note(0.7, 3.6, "opinion")])
        row = c.transcript["v1"][0]
        row["words"] = [{"start_frame": 0, "end_frame": 7, "text": "Evo"}, {"start_frame": 7, "end_frame": 15, "text": "ga."}]
        res = self.ok(c.build(config=EditorConfig(captions=True, coverage="full")), transcript=c.transcript)
        caps, second = res.plan.captions, c.transcript["v1"][1]
        self.assertTrue(caps[0].text.startswith("Evo ga. Prvo"), caps[0].text)
        self.assertIn("entry 0 and 1", caps[0].rationale.text)
        self.assertIn("entry 1 of", caps[1].rationale.text)
        self.assertEqual((caps[1].transcript_ref.start_frame, caps[1].transcript_ref.end_frame), (second["start_frame"], second["end_frame"]))
        self.assertIn("caption_timing", [d.kind for d in res.decisions])
        EditorConfig(captions=True, caption_max_s=0.8)              # shorter than the wished minimum: allowed

    def test_very_short_line_becomes_one_caption(self):
        lines = [(0, 4, "Danas testiram."), (4.3, 4.38, "jedan dva tri četiri pet šest sedam osam"), (4.7, 9, "Gotovo.")]
        c = Case(lines, [note(0, 4, "opinion"), note(4.7, 9, "opinion")])
        res = self.ok(c.build(config=EditorConfig(captions=True, caption_max_chars=10)), transcript=c.transcript)
        self.assertIn(lines[1][2], [x.text for x in res.plan.captions])


class RefusalTests(Base):
    def test_unknown_or_other_speaker_is_refused_not_relabelled(self):
        for kw in (dict(speaker=None), dict(speakers=None), dict(speaker="guest")):
            res = Case(HR, WHOLE, **kw).build()
            self.refused(res, "EDITOR_SPEAKER_NOT_CREATOR")
            self.assertIn("Needed", res.report.errors[0].message)
        c = Case(HR, WHOLE)
        c.transcript["v1"][2]["speaker"] = "guest"
        self.refused(c.build(), "EDITOR_SPEAKER_NOT_CREATOR")

    def test_bad_inputs_are_coded(self):
        c = Case(HR, WHOLE)
        self.refused(c.build(backend="premiere"), "EDITOR_BACKEND_UNKNOWN")
        self.refused(c.build(brief={"status": "ok"}), "EDITOR_BRIEF_INVALID")
        self.refused(c.build(brief=7), "EDITOR_BRIEF_INVALID")
        self.refused(c.build(audio={"v1": [{"start_s": 2, "end_s": 1, "kind": "quiet"}]}), "EDITOR_AUDIO_INVALID")
        self.refused(c.build(audio={"v1": [{"start_s": float("nan"), "end_s": 1, "kind": "quiet"}]}), "EDITOR_AUDIO_INVALID")
        self.refused(c.build(assets=5), "EDITOR_ASSETS_INVALID")
        self.refused(build_edit(c.brief, {}, c.transcript), "EDITOR_NO_SOURCES")
        self.refused(build_edit(c.brief, None, c.transcript), "EDITOR_INPUT_INVALID")
        self.refused(build_edit(c.brief, c.inventory, None), "EDITOR_TRANSCRIPT_INVALID")
        for row in ({"start_frame": 1.5, "end_frame": 3, "text": "a"}, {"start_frame": 5, "end_frame": 5, "text": "a"}, 3,
                    {"start_frame": 1, "end_frame": 3}, {"start_frame": 10 ** 6, "end_frame": 10 ** 6 + 1, "text": "a"}):
            t = {"v1": c.transcript["v1"] + [row]}
            self.refused(build_edit(c.brief, c.inventory, t), "EDITOR_TRANSCRIPT_INVALID")
        odd = copy.deepcopy(c.inventory)
        odd["timeline"] = {"width": float("inf")}
        self.refused(build_edit(c.brief, odd, c.transcript), "EDITOR_INVENTORY_INVALID")
        silent = copy.deepcopy(c.inventory)
        silent["sources"][0]["has_video"] = False
        self.refused(build_edit(c.brief, silent, c.transcript), "EDITOR_SOURCE_NOT_AV")
        other = copy.deepcopy(c.inventory)
        other["sources"][0]["source_id"] = "v2"
        self.refused(build_edit(c.brief, other, c.transcript), "EDITOR_UNKNOWN_SOURCE")

    def test_transcript_changed_after_the_brief(self):
        c = Case(HR, WHOLE)
        c.transcript["v1"][0]["text"] = "Nešto sasvim drugo."
        self.refused(c.build(), "EDITOR_TRANSCRIPT_MISMATCH")

    def test_insufficient_brief(self):
        c = Case(HR, WHOLE)
        b = CD.plan(Material.build([Line.make("v1", 0, 1, "", "reviewed", "creator")], creator_speakers=["creator"]))
        self.refused(c.build(brief=b), "EDITOR_BRIEF_UNUSABLE")

    def test_config_rejects_nonsense(self):
        for kw in (dict(title_s=6), dict(kept_pause_s=2), dict(music_gain_db=0), dict(pause_threshold_s=float("inf")),
                   dict(captions=1), dict(broll_min_s=0), dict(max_titles=1.5)):
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                EditorConfig(**kw)


class PlanTests(Base):
    def test_unreviewed_text_carries_a_warning(self):
        self.assertIn("EDITOR_TRANSCRIPT_UNREVIEWED", self.ok(Case(HR, WHOLE, verification="unverified").build()).report.codes())
        self.assertNotIn("EDITOR_TRANSCRIPT_UNREVIEWED", self.ok(Case(HR, WHOLE).build()).report.codes())

    def test_missing_transcript_places_ranges_whole(self):
        c = Case(HR, WHOLE)
        self.refused(build_edit(c.brief, c.inventory, {}), "EDITOR_SPEAKER_NOT_CREATOR")       # lines nobody attributed
        c = Case(HR, [note(a, b, "opinion", 0.3) for a, b, _ in HR])
        res = self.ok(build_edit(c.brief, c.inventory, {}))
        self.assertEqual(ranges(res), [(25, 625)])
        self.assertIn("EDITOR_NO_TRANSCRIPT", res.report.codes())

    def test_deterministic_and_inputs_untouched(self):
        c = Case(HR, WHOLE)
        args = (c.brief.to_dict(), c.inventory, c.transcript, c.quiet(), [asset(keywords=["gljive"]), asset("b2", keywords=["senzor"])])
        before = copy.deepcopy(args)

        def run(assets):
            return build_edit(args[0], args[1], args[2], audio=args[3], assets=assets, config=EditorConfig(captions=True))
        one, two = run(args[4]), run(args[4])
        self.assertEqual(json.dumps(one.to_dict()), json.dumps(two.to_dict()))
        self.assertEqual(run(args[4][::-1]).plan, one.plan)            # the order of the assets does not matter
        self.assertEqual(build_edit(c.brief, *args[1:3], audio=args[3], assets=args[4],
                                    config=EditorConfig(captions=True)).report.plan_hash, one.report.plan_hash)
        self.assertEqual(args, before)

    def test_qc_and_stats_match_the_plan(self):
        c = Case(HR, WHOLE)
        res = self.ok(c.build())
        q = next(q for q in res.plan.qc_expectations if q.kind == "total_duration_frames")
        self.assertEqual(q.expected["frames"], res.report.total_duration_frames)
        self.assertEqual(res.report.gaps, ())
        self.assertEqual(res.stats["speech_kept_s"], round(sum(round(b * FPS) - round(a * FPS) for a, b, _ in HR) / FPS, 3))

    def test_speech_left_out_by_the_brief_is_reported(self):
        lines = [(0, 5, "Danas testiram."), (50, 60, "Ovo nitko nije označio."), (100, 105, "To je sve.")]
        res = self.ok(Case(lines, [note(0, 5, "opinion"), note(100, 105, "opinion")]).build())
        self.assertEqual(res.stats["speech_left_out_s"], 10)
        self.assertIn("EDITOR_SPEECH_NOT_CHOSEN", res.report.codes("warning"))
        self.assertNotIn("EDITOR_SPEECH_NOT_CHOSEN", self.ok(Case(HR, WHOLE).build()).report.codes())

    def test_mixed_and_fractional_rates(self):
        c = Case(HR, WHOLE)
        src = c.inventory["sources"][0]
        src["frame_rate"], src["duration_frames"] = {"num": 30000, "den": 1001}, 900
        rate = Fraction(30000, 1001)
        c.transcript = {"v1": [{"start_frame": int(Fraction(str(a)) * rate), "end_frame": -int(-Fraction(str(b)) * rate // 1),
                                "text": t, "speaker": "creator"} for a, b, t in HR]}
        c.inventory["timeline"] = {"name": "Cut", "frame_rate": {"num": 25, "den": 1}, "width": 1920, "height": 1080}
        res = self.ok(c.build(config=EditorConfig(captions=True), assets=[asset(keywords=["gljive"])]), transcript=c.transcript)
        self.assertWordsWhole(c, res)
        self.assertNotIn("GAP", res.report.codes())
        self.assertIn("RATE_MIXED", res.report.codes())

    def test_random_material_keeps_the_invariants(self):
        import random
        rnd = random.Random(7)
        words = "ventilator puše suhi zrak na gljive danas mjerim vlagu komora senzor radi opet the fan is on".split()
        kinds = ["humor_or_reaction", "reveal", "demonstration", "opinion", "explanation", "central_statement", "other"]
        cut = 0
        for _ in range(60):
            t, lines = 0.0, []
            for _ in range(rnd.randint(3, 14)):
                start = round(t + rnd.choice([0, 0.1, 0.5, 1.2, 1.4, 2.5]), 2)
                t = round(start + rnd.uniform(0.6, 6), 2)
                text = " ".join(rnd.choice(words) for _ in range(rnd.randint(3, 12)))
                if lines and rnd.random() < 0.4:
                    text = lines[-1][2].rstrip(".") + " " + text
                lines.append((start, t, text + rnd.choice([".", "", ","])))
            c = Case(lines, [note(a, b, rnd.choice(kinds), round(rnd.random(), 2)) for a, b, _ in lines if rnd.random() < 0.4]
                     or [note(*lines[0][:2], "opinion")])
            mode = rnd.choice(["brief", "full"])
            for row in c.transcript["v1"]:
                row["speaker"] = "creator"
            res = self.ok(c.build(audio=rnd.choice(["quiet", None]), assets=[asset(keywords=["gljive"]), asset("x", keywords=["zrak"])],
                                  config=EditorConfig(captions=rnd.random() < 0.5, coverage=mode)))
            self.assertWordsWhole(c, res)
            body = [d for d in res.decisions if d.kind == "range"]
            self.assertTrue(body)
            cut += len(ranges(res)) - len(body)
            covered = [(s.record_in, s.record_in + s.source_out) for s in res.plan.segments if s.purpose == "b_roll"]
            for x, y in covered:
                for m in c.brief.moments:
                    if m.kind.value not in ("humor_or_reaction", "reveal", "demonstration", "other"):
                        continue
                    for s in res.plan.segments:
                        if s.purpose == "dialogue" and s.source_in <= m.ref.start_s * FPS < s.source_out:
                            at = s.record_in + round(m.ref.start_s * FPS) - s.source_in
                            self.assertFalse(x < at + 1 and at < y, "picture over a protected moment")
        self.assertGreater(cut, 20)


if __name__ == "__main__":
    unittest.main()
