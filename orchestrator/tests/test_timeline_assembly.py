"""Offline tests for timeline assembly (T-ASM-001). FakeResolve and empty placeholder files only: no Resolve, no media."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edit_plan import (SCHEMA_VERSION, Caption, EditPlan, ExportTarget, Marker, PlanMeta, Rate, Rationale, Segment,
                       SourceEntry, TimelineSettings, Track, Transform, TranscriptRange, Transition)
from resolve_executor import AdapterError, Executor, FailureClass
from resolve_executor.fake import FakeResolve, FakeTimeline, fake_probe
from resolve_executor.journal import JOURNAL_FILE, Journal
from timeline_assembly import StateError, assemble, prepare, render_timeline, resolve_uncertain
from timeline_assembly.__main__ import main
from timeline_assembly.state import REPORT_FILE, STATE_FILE

H = "a" * 64
RAT = Rationale("test item", "brief-1")
PROJECT = "Synthetic Project"
BASE = 90000                                     # 01:00:00:00 at 25 fps
WORDS = "these are the exact words"
TRANSCRIPT = {"S1": [{"start_frame": 0, "end_frame": 400, "text": WORDS}]}
MUTATIONS = ("create_project", "create_timeline", "add_track", "import_media", "append", "set_item_property",
             "create_title_clip", "add_marker", "add_render_job", "start_render")


class Crash(BaseException):
    """The process dies: nothing may catch this."""


class Resolve(FakeResolve):
    """FakeResolve that can lose the connection right after a mutation, so its effect cannot be read back."""

    lose_after = None            # (method, how many calls succeed first)
    blind = False

    def _fault(self, method):
        if self.blind:
            raise AdapterError(FailureClass.BRIDGE_TIMEOUT, "simulated: connection lost")
        return super()._fault(method)

    def _after(self, action, method):
        super()._after(action, method)
        if self.lose_after and self.lose_after[0] == method:
            if self.lose_after[1] == 0:
                self.lose_after, self.blind = None, True
                raise AdapterError(FailureClass.BRIDGE_TIMEOUT, "simulated: connection lost")
            self.lose_after = (method, self.lose_after[1] - 1)


def seg(sid, rin, a, b, **kw):
    d = dict(segment_id=sid, purpose="dialogue", track_id="v1", record_in=rin, rationale=RAT, source_id="S1",
             source_in=a, source_out=b, range_convention="exclusive_out", media="video_audio", audio_track_id="a1",
             speaker="creator")
    d.update(kw)
    return Segment(**d)


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = os.path.realpath(tmp.name)
        self.media, self.out, self.state = (os.path.join(root, d) for d in ("media", "out", "state"))
        os.makedirs(self.media)
        os.makedirs(self.out)
        self.a, self.b = os.path.join(self.media, "a.mp4"), os.path.join(self.media, "b.mp4")
        for p in (self.a, self.b):
            Path(p).touch()
        self.adapter = self.resolve()

    def resolve(self):
        r = Resolve(media_files={self.a: {"frames": 1000, "fps": "25"}, self.b: {"frames": 500, "fps": "50"}})
        r.projects = {PROJECT: r._new_project()}
        r.current = PROJECT
        return r

    def plan(self, **over):
        """Two talking segments, a 50 fps insert with a transform, a title, a long caption (split), two markers."""
        d = dict(version=SCHEMA_VERSION, meta=PlanMeta("synthetic", "plan-1", "tester", "brief-1", H),
                 timeline=TimelineSettings("Cut", Rate(25), 1920, 1080),
                 sources=(SourceEntry("S1", self.a, Rate(25), 1000, H, "creator_recording"),
                          SourceEntry("S2", self.b, Rate(50), 500, H, "creator_recording")),
                 tracks=(Track("v1", "video", 1), Track("v2", "video", 2), Track("v3", "video", 3),
                         Track("a1", "audio", 1), Track("a2", "audio", 2)),
                 segments=(seg("s1", 0, 0, 100), seg("s2", 100, 200, 400, transform=Transform(1200, 40, -20)),
                           seg("s3", 20, 100, 200, source_id="S2", purpose="b_roll", track_id="v2", media="video",
                               audio_track_id=None, speaker="none"),
                           Segment("t1", "title", "v2", 100, RAT, title_text="Chapter one", title_duration_frames=50)),
                 markers=(Marker("m1", 0, RAT, "start"), Marker("m2", 100, RAT, "second", "note", "Red", 5)),
                 captions=(Caption("c1", WORDS, "v3", 0, 260, RAT, TranscriptRange("S1", 0, 400)),),
                 exports=(ExportTarget("e1", self.out, "final"),))
        d.update(over)
        return EditPlan(**d)

    def kwargs(self, **over):
        return {"project_name": PROJECT, "state_dir": self.state, "media_roots": (self.media,),
                "output_roots": (self.out,), "transcript": TRANSCRIPT, "sleep": lambda _s: None, **over}

    def build(self, plan=None, adapter=None, **over):
        return assemble(plan or self.plan(), adapter or self.adapter, **self.kwargs(**over))

    def render(self, plan=None, **over):
        return render_timeline(plan or self.plan(), self.adapter, **self.kwargs(prober=fake_probe, **over))

    def sent(self, adapter=None):
        return Counter(c for c in (adapter or self.adapter).calls if c in MUTATIONS)

    def tl(self):
        return self.adapter.projects[PROJECT]["timelines"]["Cut"]

    def assertStatus(self, result, status, *codes):
        self.assertEqual(result.status, status, result.to_dict())
        self.assertEqual(result.ok, status in ("assembled", "rendered"))
        for code in codes:
            self.assertIn(code, [p["code"] for p in result.problems])
        json.dumps(result.to_dict())          # serialisable as it is

    def report(self):
        return json.loads(Path(self.state, REPORT_FILE).read_text("utf-8"))

    def titles(self):
        return [n for n in self.adapter.projects[PROJECT]["timelines"] if n.startswith("Title ")]

    def assertUntouched(self):
        self.assertEqual(self.sent(), Counter())


class BuildTests(Case):
    def test_complete_timeline_equals_the_plan(self):
        r = self.build()
        self.assertStatus(r, "assembled")
        self.assertTrue(r.readback_done)
        self.assertEqual(r.differences, ())
        t = self.tl()
        spans = {k: [(i["start"] - BASE, i["end"] - BASE) for i in sorted(v, key=lambda i: i["start"])]
                 for k, v in t.items.items()}
        self.assertEqual(spans, {"video1": [(0, 100), (100, 300)], "audio1": [(0, 100), (100, 300)],
                                 "video2": [(20, 70), (100, 150)], "video3": [(0, 125), (125, 250), (250, 260)]})
        self.assertEqual(t.tracks, {"video": 3, "audio": 2, "subtitle": 0})
        self.assertEqual(sorted(t.markers), [0, 100])
        props = next(i for i in t.items["video1"] if i["start"] == BASE + 100)["props"]
        self.assertEqual([props[k] for k in ("ZoomX", "ZoomY", "Pan", "Tilt")], [1.2, 1.2, 40.0, -20.0])
        groups = list(dict.fromkeys(o["group"] for o in r.operations))
        self.assertEqual(groups, ["timeline", "tracks", "media", "segments", "transforms", "titles", "markers"])
        self.assertEqual(r.operations[-1]["kind"], "save_project")
        self.assertEqual(json.loads(Path(self.state, REPORT_FILE).read_text("utf-8"))["status"], "assembled")
        self.assertEqual(len(os.listdir(os.path.join(self.state, "checkpoints"))), len(groups))

    def test_documented_limits_are_reported(self):
        r = self.build()
        notices = {n["code"]: n for n in r.notices}
        self.assertIn("s1, s2", notices["AV_NOT_LINKED"]["message"])
        self.assertEqual(notices["CAP_TITLE_SPLIT"]["item"], "/captions/0")
        self.assertIn("size and position of titles", " ".join(r.to_dict()["readback_cannot_see"]))

    def test_second_call_sends_nothing(self):
        self.build()
        before = self.sent()
        r = self.build()
        self.assertStatus(r, "assembled")
        self.assertEqual({o["outcome"] for o in r.operations}, {"ALREADY_DONE"})
        self.assertEqual(self.sent(), before)

    def test_a_revised_plan_beside_the_first_one(self):
        self.build()
        revised = self.plan(timeline=TimelineSettings("Cut 2", Rate(25), 1920, 1080))
        self.assertStatus(self.build(revised, state_dir=self.state + "-2"), "assembled")
        self.assertStatus(self.build(), "assembled")

    def test_ntsc_timeline(self):
        plan = self.plan(timeline=TimelineSettings("Cut", Rate(30000, 1001), 1280, 720, "00:00:00:00"),
                         segments=(seg("s1", 0, 0, 100),), markers=(), captions=(), exports=())
        self.assertStatus(self.build(plan), "assembled")
        self.assertEqual(self.tl().items["video1"][0]["end"], 119)       # floor(100 * 29.97 / 25)

    def test_create_project_is_explicit(self):
        self.adapter = self.resolve()
        self.adapter.projects = {"Other": self.adapter._new_project()}
        self.adapter.current = "Other"
        self.assertStatus(self.build(), "refused", "PROJECT_NOT_OPEN")
        self.assertUntouched()
        self.assertStatus(self.build(create_project=True), "assembled")
        self.assertEqual(self.adapter.projects["Other"]["timelines"], {})
        self.assertStatus(self.build(), "assembled")                      # resume without the option

    def test_create_project_never_reuses_a_name(self):
        r = self.build(create_project=True)
        self.assertStatus(r, "failed", "OPERATION_REFUSED")
        self.assertUntouched()


class GateTests(Case):
    def test_invalid_plan(self):
        self.assertStatus(self.build(self.plan(segments=(seg("s1", 0, 0, 5000),))), "refused", "RANGE_OUT_OF_SOURCE")
        self.assertStatus(self.build({"version": "x"}), "refused", "PLAN_INVALID")
        gain = self.plan(segments=(seg("s1", 0, 0, 400, audio_gain_db=3),), markers=())
        self.assertStatus(self.build(gain), "refused", "CAP_UNSUPPORTED")
        dissolve = self.plan(transitions=(Transition("x1", "dissolve", "s1", "s2", 10, RAT),))
        self.assertStatus(self.build(dissolve), "refused", "CAP_UNSUPPORTED")
        self.assertStatus(self.build(transcript={"S1": []}), "refused", "CAPTION_NOT_QUOTED")
        r = self.build(transcript=None)                                   # a quote nobody can check is not placed
        self.assertStatus(r, "refused", "CAPTION_UNVERIFIED_NO_TRANSCRIPT")
        self.assertIn("--transcript", r.problems[0]["message"])
        self.assertEqual(self.adapter.calls, [])
        self.assertFalse(os.path.exists(self.state))

    def test_media_is_checked_before_the_first_change(self):
        os.remove(self.b)
        self.assertStatus(self.build(), "refused", "REQUEST_REFUSED")
        self.assertStatus(self.build(media_roots=(self.out,)), "refused", "REQUEST_REFUSED")
        self.assertStatus(self.build(media_roots=()), "refused", "REQUEST_REFUSED")
        self.assertEqual(self.adapter.calls, [])

    def test_existing_timeline_is_never_touched(self):
        self.adapter.projects[PROJECT]["timelines"]["Cut"] = FakeTimeline("Cut")
        self.assertStatus(self.build(), "refused", "TIMELINE_EXISTS")
        self.assertUntouched()
        self.assertFalse(os.path.exists(os.path.join(self.state, STATE_FILE)))

    def test_state_directory_belongs_to_one_plan_and_project(self):
        self.build()
        before = self.sent()
        changed = self.plan(markers=(Marker("m1", 0, RAT, "other name"),))
        self.assertStatus(self.build(changed), "refused", "STATE_PLAN_CHANGED")
        self.assertStatus(self.build(project_name="Other"), "refused", "STATE_PROJECT_CHANGED")
        self.assertStatus(self.render(changed), "refused", "STATE_PLAN_CHANGED")
        self.assertEqual(self.sent(), before)

    def test_damaged_state_is_refused(self):
        self.build()
        before, journal, binding = self.sent(), Path(self.state, JOURNAL_FILE), Path(self.state, STATE_FILE)
        good = journal.read_bytes()
        for tail in (b'{"event": "beg', b"\xff\xfe\n", b"not json\n", b"null\n"):
            journal.write_bytes(good + tail)
            r = self.build()
            self.assertStatus(r, "refused")
            self.assertEqual(r.problems[0]["code"], "JOURNAL_CORRUPT")
            self.assertEqual(self.report()["status"], "refused")          # not the "assembled" of the call before
        journal.write_bytes(good[:-1])                 # complete record, no line end: the next one would be glued on
        self.assertStatus(self.build(), "refused", "JOURNAL_CORRUPT")
        journal.write_bytes(good)
        text = binding.read_text("utf-8")
        for bad in ("{", "[]", "{}"):
            binding.write_text(bad, "utf-8")
            self.assertStatus(self.build(), "refused", "STATE_UNREADABLE")
        binding.unlink()
        self.assertStatus(self.build(), "refused", "STATE_UNBOUND")
        binding.write_text(text, "utf-8")
        self.assertStatus(self.build(), "assembled")
        self.assertEqual(self.sent(), before)

    def test_state_directory_inside_a_media_root(self):
        inner = os.path.join(self.media, "state")
        self.assertStatus(self.build(state_dir=inner), "refused", "STATE_IN_MEDIA_ROOT")
        self.assertFalse(os.path.exists(inner))
        self.assertEqual(self.adapter.calls, [])

    def test_media_at_another_rate_stops_before_the_first_cut(self):
        self.adapter.media_files[self.b]["fps"] = "25"
        r = self.build()
        self.assertStatus(r, "differs", "MEDIA_DIFFERS")
        self.assertEqual([(d.code, d.item) for d in r.differences], [("MEDIA_RATE", "sources/S2")])
        self.assertEqual(self.sent()["append"], 0)


class FaultTests(Case):
    def test_crash_between_any_two_operations(self):
        clean = self.resolve()
        full = self.build(adapter=clean, state_dir=self.state + "-clean")
        self.assertStatus(full, "assembled")
        original = Executor.execute
        for n in range(len(full.operations)):
            self.adapter, count = self.resolve(), [0]
            state = f"{self.state}-{n}"

            def execute(ex, op):
                if op.MUTATING:
                    if count[0] == n:
                        raise Crash()
                    count[0] += 1
                return original(ex, op)

            with self.subTest(after=n):
                with mock.patch.object(Executor, "execute", execute), self.assertRaises(Crash):
                    self.build(state_dir=state)
                r = self.build(state_dir=state)
                self.assertStatus(r, "assembled")
                self.assertEqual(sum(o["outcome"] == "ALREADY_DONE" for o in r.operations), n)
                self.assertEqual(self.sent(), self.sent(clean))

    def test_crash_inside_a_mutation_blocks(self):
        with mock.patch.object(self.adapter, "_after", side_effect=[None] * 4 + [Crash()]), self.assertRaises(Crash):
            self.build()                               # timeline, 2 video tracks, 1 audio track, then the import
        before = self.sent()
        r = self.build()
        self.assertStatus(r, "blocked_uncertain", "OPERATION_UNCERTAIN")
        self.assertEqual([u["kind"] for u in r.uncertain], ["import_media"])
        self.assertEqual(self.sent(), before)

    def test_uncertain_mutation_blocks_until_a_person_answers(self):
        self.adapter.lose_after = ("append", 1)
        r = self.build()
        self.assertStatus(r, "blocked_uncertain", "OPERATION_UNCERTAIN")
        self.assertEqual(r.operations[-1]["outcome"], "UNCERTAIN")
        entry = r.uncertain[0]
        self.assertEqual((entry["kind"], entry["key"]), ("append_segment", f"plan-1:{r.plan_hash[:8]}:seg:s3"))
        self.assertIn("resolve_uncertain(", entry["record_with"])
        self.assertTrue(entry["inspect"])
        self.adapter.blind = False
        before = self.sent()
        self.assertStatus(self.build(), "blocked_uncertain")
        self.assertStatus(self.render(), "blocked_uncertain")
        self.assertEqual(self.sent(), before)
        resolve_uncertain(self.state, entry["key"], applied=True, note="the clip is on V2")
        self.assertStatus(self.build(), "assembled")
        clean = self.resolve()
        self.build(adapter=clean, state_dir=self.state + "-clean")
        self.assertEqual(self.sent(), self.sent(clean))

    def test_a_wrong_answer_is_caught_before_anything_is_sent(self):
        for applied, really in ((False, True), (True, False)):
            with self.subTest(applied=applied):
                self.adapter = self.resolve()
                state = f"{self.state}-{applied}"
                self.adapter.lose_after = ("append", 1)
                key = self.build(state_dir=state).uncertain[0]["key"]
                self.adapter.blind = False
                if not really:
                    self.tl().items["video2"].clear()
                before = self.sent()
                resolve_uncertain(state, key, applied=applied, note="wrong on purpose")
                r = self.build(state_dir=state)
                self.assertStatus(r, "differs", "RESUME_STATE_DIFFERS")
                self.assertIn("ITEM_MISSING" if applied else "ITEM_UNEXPECTED", [d.code for d in r.differences])
                self.assertEqual(self.sent(), before)

    def test_resolve_uncertain_checks_its_input(self):
        with self.assertRaises(StateError):
            resolve_uncertain(self.state, "k", applied=True, note="x")
        key = self.build().operations[0]["key"]
        with self.assertRaises(ValueError):
            resolve_uncertain(self.state, key, applied="no", note="x")
        with self.assertRaises(ValueError):
            resolve_uncertain(self.state, key, applied=True, note="x")                 # not uncertain

    def test_lost_transport_then_resume(self):
        for method, action in (("append", "unavailable"), ("add_marker", "raise_before"), ("append", "raise_after")):
            with self.subTest(method=method, action=action):
                self.adapter, state = self.resolve(), f"{self.state}-{method}-{action}"
                self.adapter.faults = {method: [action] * (2 if action == "raise_before" else 1)}
                r = self.build(state_dir=state)
                if action != "raise_after":            # there the executor proves by readback that it was applied
                    self.assertStatus(r, "failed", "OPERATION_FAILED")
                    r = self.build(state_dir=state)
                self.assertStatus(r, "assembled")

    def test_unreachable_from_the_start(self):
        self.adapter.blind = True
        self.assertStatus(self.build(), "refused", "PREFLIGHT_READ_FAILED")

    def test_refused_operation(self):
        self.adapter.faults = {"append": ["false"]}
        r = self.build()
        self.assertStatus(r, "failed", "OPERATION_FAILED")
        self.assertEqual(r.problems[0]["item"], "segments/s1")
        self.assertEqual(self.sent()["append"], 1)                        # it stopped there
        self.assertStatus(self.build(), "assembled")

    def test_item_at_the_wrong_frame_is_not_built_upon(self):
        original = self.adapter.append

        def shifted(name, infos):
            return original(name, [{**i, "record": i["record"] + 1} for i in infos])

        with mock.patch.object(self.adapter, "append", shifted):
            self.assertStatus(self.build(), "failed", "OPERATION_FAILED")
        before = self.sent()
        r = self.build()
        self.assertStatus(r, "differs", "RESUME_STATE_DIFFERS")
        self.assertEqual([(d.code, d.actual["track"], d.actual["start"]) for d in r.differences],
                         [("ITEM_UNEXPECTED", "video1", BASE + 1), ("ITEM_UNEXPECTED", "audio1", BASE + 1)])
        self.assertEqual(self.sent(), before)
        for items in self.tl().items.values():
            items.clear()                                                 # the person deletes the wrong clips
        self.assertStatus(self.build(), "assembled")

    def test_project_switched_during_the_run(self):
        self.adapter.projects["Other"] = self.adapter._new_project()
        original = self.adapter.add_marker

        def switch(*a):
            applied = original(*a)
            if len(self.tl().markers) == 2:            # after the last marker, before the save that follows it
                self.adapter.current = "Other"
            return applied

        with mock.patch.object(self.adapter, "add_marker", switch):
            r = self.build()
        self.assertFalse(r.ok)
        self.assertEqual(self.adapter.projects["Other"]["timelines"], {})
        self.assertEqual(self.adapter.projects["Other"]["saved"], 0)

    def test_leftover_checkpoint_file(self):
        original = Executor.checkpoint

        def torn(ex, *a, **kw):
            with mock.patch.object(ex.journal, "append", side_effect=Crash()):
                original(ex, *a, **kw)

        with mock.patch.object(Executor, "checkpoint", torn), self.assertRaises(Crash):
            self.build()
        self.assertStatus(self.build(), "assembled")

    def test_starting_over_names_the_leftover_titles(self):
        self.build()
        timelines, left = self.adapter.projects[PROJECT]["timelines"], self.titles()
        self.assertEqual(len(left), 4)
        del timelines["Cut"]
        r = self.build()
        self.assertStatus(r, "differs", "RESUME_STATE_DIFFERS")
        self.assertTrue(all(t in r.problems[0]["message"] for t in left))
        before = self.sent()
        r = self.build(state_dir=self.state + "-2")
        self.assertStatus(r, "refused", "TITLE_TIMELINE_LEFTOVER")
        self.assertTrue(all(t in r.problems[0]["message"] for t in left))
        self.assertEqual(self.sent(), before)
        self.assertEqual(self.titles(), left)                             # named, never deleted
        for t in left:
            del timelines[t]
        self.assertStatus(self.build(state_dir=self.state + "-2"), "assembled")

    def test_title_created_but_not_placed(self):
        self.adapter.faults = {"append": [None] * 3 + ["false"]}          # three segments, then the first title
        r = self.build()
        self.assertStatus(r, "failed", "OPERATION_FAILED", "TITLE_TIMELINE_LEFTOVER")
        left = self.titles()
        self.assertEqual(len(left), 1)
        self.assertIn(left[0], r.problems[1]["message"])
        before = self.sent()
        r = self.build()
        self.assertStatus(r, "refused", "TITLE_TIMELINE_LEFTOVER")
        self.assertIn(left[0], r.problems[0]["message"])
        self.assertEqual(self.sent(), before)
        del self.adapter.projects[PROJECT]["timelines"][left[0]]
        self.assertStatus(self.build(), "assembled")

    def test_result_that_cannot_be_recorded_is_uncertain_at_once(self):
        original = Journal.append

        def full_disk(journal, event, **fields):
            if event == "finish" and fields["kind"] == "append_segment":
                raise OSError("disk full")
            return original(journal, event, **fields)

        with mock.patch.object(Journal, "append", full_disk):
            r = self.build()
        self.assertStatus(r, "blocked_uncertain", "OPERATION_UNCERTAIN")
        self.assertEqual([u["kind"] for u in r.uncertain], ["append_segment"])

    def test_disk_error_is_a_coded_failure(self):
        with mock.patch("timeline_assembly.state.Journal.append", side_effect=OSError("disk full")):
            self.assertStatus(self.build(), "failed", "STATE_WRITE_FAILED")
        self.assertUntouched()                                            # no journal entry, no mutation


class ReadbackTests(Case):
    """Change the finished timeline behind the assembler's back; each change must be named with its plan item."""

    def check(self, change, *expected):
        self.adapter, state = self.resolve(), tempfile.mkdtemp(dir=self.out)
        self.assertStatus(self.build(state_dir=state), "assembled")
        change(self.tl())
        r = self.build(state_dir=state)
        self.assertStatus(r, "differs", "RESUME_STATE_DIFFERS")
        self.assertEqual(sorted((d.code, d.item) for d in r.differences), sorted(expected))
        self.assertStatus(self.render(state_dir=state), "differs", "TIMELINE_DIFFERS")
        self.assertEqual(self.sent()["add_render_job"], 0)
        last = json.loads(Path(state, REPORT_FILE).read_text("utf-8"))
        self.assertEqual((last["call"], last["status"]), ("render_timeline", "differs"))

    def item(self, t, track, at):
        return next(i for i in t.items[track] if i["start"] == BASE + at)

    def test_every_kind_of_difference(self):
        s2 = "segments/s2"
        media = lambda: {os.path.basename(m.path): m.id for m in self.adapter.projects[PROJECT]["media"] if m.path}
        self.check(lambda t: t.items["video1"].remove(self.item(t, "video1", 100)), ("ITEM_MISSING", s2))
        self.check(lambda t: self.item(t, "audio1", 0).update(start=BASE + 1), ("ITEM_MISSING", "segments/s1"),
                   ("ITEM_UNEXPECTED", None))
        self.check(lambda t: self.item(t, "video1", 0).update(end=BASE + 99), ("ITEM_END", "segments/s1"))
        self.check(lambda t: self.item(t, "audio1", 0).update(media_id=media()["b.mp4"]), ("ITEM_MEDIA", "segments/s1"))
        self.check(lambda t: self.item(t, "video1", 0).update(media_id=None), ("ITEM_MEDIA", "segments/s1"))
        self.check(lambda t: self.item(t, "video2", 100).update(media_id=media()["a.mp4"]), ("ITEM_MEDIA", "segments/t1"))
        self.check(lambda t: self.item(t, "video1", 100).update(source_start=201), ("ITEM_SOURCE_START", s2))
        self.check(lambda t: self.item(t, "audio1", 100).update(source_start=201), ("ITEM_SOURCE_START", s2))
        for key, value in (("Opacity", 0.0), ("RotationAngle", 90.0), ("CropLeft", 10.0)):
            self.check(lambda t: self.item(t, "video1", 0)["props"].update({key: value}), ("ITEM_TRANSFORM", "segments/s1"))
        self.check(lambda t: self.item(t, "video1", 100)["props"].update(ZoomX=1.0), ("ITEM_TRANSFORM", s2))
        self.check(lambda t: self.item(t, "video1", 0)["props"].update(Pan=3.0), ("ITEM_TRANSFORM", "segments/s1"))
        self.check(lambda t: t.markers.pop(100), ("MARKER_MISSING", "markers/m2"))
        self.check(lambda t: t.markers[100].update(color="Blue"), ("MARKER", "markers/m2"))
        self.check(lambda t: t.markers.update({7: dict(t.markers[0])}), ("MARKER_UNEXPECTED", None))
        self.check(lambda t: t.tracks.update(video=4), ("TRACK_COUNT", "tracks/video"))
        self.check(lambda t: t.tracks.update(subtitle=1), ("TRACK_COUNT", "tracks/subtitle"))
        self.check(lambda t: setattr(t, "rate", "24"), ("TIMELINE_RATE", "timeline"), ("TIMELINE_START_TIMECODE", "timeline"))
        self.check(lambda t: setattr(t, "width", 1280), ("TIMELINE_WIDTH", "timeline"))

    def test_title_text(self):
        def retitle(_t):
            name = next(n for n in self.adapter.projects[PROJECT]["timelines"] if "ttl-t1" in n)
            self.adapter.projects[PROJECT]["timelines"][name].text = "Another"
        self.check(retitle, ("TITLE_TEXT", "segments/t1"))

    def test_timeline_deleted(self):
        self.check(lambda _t: self.adapter.projects[PROJECT]["timelines"].pop("Cut"), ("TIMELINE_MISSING", "timeline"))

    def test_a_silent_change_during_the_build_is_found_by_the_final_readback(self):
        original = self.adapter.add_marker

        def nudge(*a):
            self.item(self.tl(), "video1", 0)["props"]["Tilt"] = 5.0
            return original(*a)

        with mock.patch.object(self.adapter, "add_marker", nudge):
            r = self.build()
        self.assertStatus(r, "differs", "TIMELINE_DIFFERS")
        self.assertEqual([(d.code, d.item) for d in r.differences], [("ITEM_TRANSFORM", "segments/s1")])

    def test_sound_from_the_wrong_place(self):
        plan = self.plan(segments=(seg("s1", 0, 0, 260, media="audio", track_id="a1", audio_track_id=None),), markers=())
        original = self.adapter.append

        def elsewhere(name, infos):
            return original(name, [{**i, "start": i["start"] + 200, "end": i["end"] + 200} if i["media_type"] == 2 else i
                                   for i in infos])

        with mock.patch.object(self.adapter, "append", elsewhere):
            r = self.build(plan)
        self.assertStatus(r, "differs", "TIMELINE_DIFFERS")
        self.assertEqual([(d.code, d.item, d.actual) for d in r.differences], [("ITEM_SOURCE_START", "segments/s1", 200)])

    def test_unreadable_audio_start_is_named(self):
        self.build()
        self.item(self.tl(), "audio1", 0)["source_start"] = None
        r = self.build()
        self.assertStatus(r, "assembled")
        self.assertEqual([n["item"] for n in r.notices if n["code"] == "AUDIO_START_UNREADABLE"], ["segments/s1"])

    def test_unreadable_timeline_is_not_success(self):
        self.build()
        with mock.patch.object(self.adapter, "title_text", side_effect=AdapterError(FailureClass.BRIDGE_TIMEOUT, "x")):
            self.assertStatus(self.build(), "failed", "READBACK_FAILED")


class RenderTests(Case):
    def test_render_and_check(self):
        self.assertStatus(self.render(), "refused", "NOT_ASSEMBLED")
        self.build()
        r = self.render()
        self.assertStatus(r, "rendered")
        self.assertEqual(r.outputs[0]["path"], os.path.join(self.out, "final.mp4"))
        self.assertTrue(os.path.isfile(r.outputs[0]["path"]))
        again = self.render()
        self.assertStatus(again, "rendered")
        self.assertEqual(again.outputs[0]["outcome"], "ALREADY_DONE")
        self.assertEqual(self.sent()["add_render_job"], 1)
        os.remove(r.outputs[0]["path"])
        self.assertStatus(self.render(), "failed", "OPERATION_FAILED")    # done once, but the file is gone

    def test_bad_file_and_existing_file(self):
        self.build()
        self.adapter.render_behaviour = "wrong_size"
        self.assertStatus(self.render(), "failed", "OPERATION_FAILED")
        self.adapter.render_behaviour = "ok"
        r = self.render()                                                 # the bad file is still there: no overwrite
        self.assertStatus(r, "failed", "OPERATION_REFUSED")
        self.assertIn("refusing to overwrite", r.problems[0]["message"])

    def test_destination_rules(self):
        self.assertStatus(self.render(output_roots=(self.media,)), "refused", "EXPORT_NOT_ALLOWLISTED")
        plan = self.plan(exports=())
        self.assertStatus(self.build(plan), "assembled")
        self.assertStatus(self.render(plan), "refused", "NO_EXPORTS")


class CliTests(Case):
    def cli(self, *args, plan=None, connect=None):
        path, words = os.path.join(self.out, "plan.json"), os.path.join(self.out, "transcript.json")
        Path(path).write_text(json.dumps(plan if plan is not None else self.plan().to_dict()), "utf-8")
        Path(words).write_text(json.dumps(TRANSCRIPT), "utf-8")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = main([path, "--state-dir", self.state, "--transcript", words, "--output-root", self.out,
                             "--project", PROJECT, *args], connect=connect or (lambda: self.fail("connected")))
            except SystemExit as exc:
                return exc.code, None
        return code, json.loads(out.getvalue())

    def test_dry_run_is_the_default(self):
        code, data = self.cli()
        self.assertEqual((code, data["status"]), (0, "dry_run"))
        prep, _ = prepare(self.plan(), project_name=PROJECT, media_roots=(self.media,), output_roots=(self.out,),
                          transcript=TRANSCRIPT)
        self.assertEqual(len(data["operations"]), len(prep.steps))
        inside = self.cli("--state-dir", os.path.join(self.media, "state"))[1]
        self.assertEqual(inside["problems"][0]["code"], "STATE_IN_MEDIA_ROOT")
        self.assertFalse(os.path.exists(self.state))

    def test_bad_input(self):
        self.assertEqual(self.cli(plan={"version": "nope"})[1]["problems"][0]["code"], "SCHEMA_UNKNOWN_VERSION")
        code, data = self.cli("--transcript", os.path.join(self.out, "missing.json"))
        self.assertEqual((code, data["problems"][0]["code"]), (1, "INPUT_UNREADABLE"))

    def test_live_needs_yes_and_a_media_root(self):
        self.assertEqual(self.cli("--live")[0], 2)
        self.assertEqual(self.cli("--live", "--yes")[0], 2)

    def test_live_path_with_the_fake(self):
        code, data = self.cli("--live", "--yes", "--media-root", self.media, connect=lambda: self.adapter)
        self.assertEqual((code, data["status"]), (0, "assembled"))

        def down():
            raise AdapterError(FailureClass.BRIDGE_UNAVAILABLE, "no bridge")
        code, data = self.cli("--live", "--yes", "--media-root", self.media, connect=down)
        self.assertEqual((code, data["problems"][0]["code"]), (1, "RESOLVE_UNREACHABLE"))


if __name__ == "__main__":
    unittest.main()
