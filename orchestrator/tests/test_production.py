"""Offline tests of the production runner (T-PRD-001): order, resuming, stopping and settings. The stage handlers are replaced
here; tests/test_production_e2e.py runs the real ones on generated media."""
import dataclasses
import io
import json
import subprocess
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from creator_state.project import Project
from creator_state.schema import STAGE_IDS
from production import ConfigError, NeedsInput, ProductionConfig, StageFailed, changes, cli, config, material, report, run, runner, stages
from production.context import Context, Services, StageResult
from production.material import speech_span


class RunnerCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.project = Project.create(self.root / "Projects", "Synthetic")
        self.calls = []
        self.behaviour = {}
        p = mock.patch.dict(stages.HANDLERS, {s: self.handler(s) for s in STAGE_IDS})
        p.start()
        self.addCleanup(p.stop)

    def handler(self, stage):
        def h(ctx):
            self.calls.append(stage)
            fn = self.behaviour.get(stage)
            if fn:
                return fn(ctx)
            return StageResult((ctx.write_json(f"analysis/{stage}.json", {"stage": stage}),), f"did {stage}")
        return h

    def status(self, stage):
        return self.project.load_state()["stages"][stage]["status"]


class RunTests(RunnerCase):
    def test_runs_every_stage_once_in_order(self):
        res = run(self.project)
        self.assertEqual((res.status, res.completed, self.calls), ("completed", list(STAGE_IDS), list(STAGE_IDS)))
        again = run(self.project)
        self.assertEqual((again.status, again.completed, len(self.calls)), ("completed", [], len(STAGE_IDS)))

    def test_until_then_continue(self):
        self.assertEqual(run(self.project, until="research").status, "stopped")
        self.assertEqual(self.calls, list(STAGE_IDS[:3]))
        for stage in ("research", "understand"):                 # already done: asked again, nothing more happens
            res = run(self.project, until=stage)
            self.assertEqual((res.status, res.stage, res.completed, len(self.calls)), ("stopped", stage, [], 3))
        self.assertEqual(run(self.project).completed, list(STAGE_IDS[3:]))
        with self.assertRaises(ValueError):
            run(self.project, until="nope")

    def test_missing_input_stops_with_the_next_step_and_is_settled_later(self):
        def ask(ctx):
            raise NeedsInput("SPEAKER_UNKNOWN", "nobody said who speaks", "say it")
        self.behaviour["understand"] = ask
        res = run(self.project)
        self.assertEqual((res.status, res.stage, res.code, res.how), ("needs_input", "understand", "SPEAKER_UNKNOWN", "say it"))
        self.assertEqual((self.status("understand"), self.status("research")), ("failed", "pending"))
        self.assertIn("SPEAKER_UNKNOWN", self.project.load_state()["errors"][0]["message"])
        del self.behaviour["understand"]
        self.assertEqual(run(self.project).status, "completed")
        self.assertTrue(all(e["resolved"] for e in self.project.load_state()["errors"]))
        self.assertEqual(self.calls.count("ingest"), 1)

    def test_a_failed_check_stops_and_nothing_after_it_runs(self):
        def bad(ctx):
            raise StageFailed("QC_FAIL", "the final video did not pass", ["blocker black"])
        self.behaviour["long_form_delivery"] = bad
        res = run(self.project)
        self.assertEqual((res.status, res.code, res.details), ("failed", "QC_FAIL", ["blocker black"]))
        self.assertNotIn("short_form", self.calls)

    def test_an_unexpected_error_is_recorded_with_its_traceback(self):
        self.behaviour["research"] = lambda ctx: 1 / 0
        res = run(self.project)
        self.assertEqual((res.status, res.code), ("failed", "UNEXPECTED_ERROR"))
        self.assertIn("ZeroDivisionError", res.message)
        self.assertIn("Traceback", self.project.log.jsonl.read_text(encoding="utf-8"))
        self.assertEqual(self.status("research"), "failed")

    def test_outputs_that_do_not_exist_never_complete_a_stage(self):
        self.behaviour["research"] = lambda ctx: StageResult(("research/none.json",), "claims to be done")
        res = run(self.project)
        self.assertEqual((res.status, res.stage), ("failed", "research"))
        self.assertEqual(self.status("research"), "failed")

    def test_skipping_needs_a_reason_and_is_not_completed(self):
        self.behaviour["research"] = lambda ctx: StageResult(summary="no topic", skipped=True)
        run(self.project)
        self.assertEqual(self.status("research"), "skipped")
        self.assertEqual(self.project.load_state()["stages"]["research"]["skip_reason"], "no topic")

    def test_crash_inside_a_stage_is_resumed(self):
        class Crash(BaseException):
            pass

        def crash(ctx):
            ctx.project.begin_operation(ctx.stage, "render", "long render")
            raise Crash
        self.behaviour["review_iteration"] = crash
        with self.assertRaises(Crash):
            run(self.project)
        self.assertEqual(self.status("review_iteration"), "in_progress")
        del self.behaviour["review_iteration"]
        res = run(self.project)
        self.assertEqual((res.status, res.completed[0]), ("completed", "review_iteration"))
        op = self.project.load_state()["stages"]["review_iteration"]["operations"]["render"]
        self.assertEqual(op["status"], "failed")

    def test_an_open_destructive_operation_is_never_repeated(self):
        def crash(ctx):
            ctx.project.begin_operation(ctx.stage, "replace", "replace something", destructive=True)
            raise KeyboardInterrupt
        self.behaviour["resolve_assembly"] = crash
        with self.assertRaises(KeyboardInterrupt):
            run(self.project)
        n = len(self.calls)
        res = run(self.project)
        self.assertEqual((res.status, res.code), ("needs_input", "UNCERTAIN_DESTRUCTIVE_OPERATION"))
        self.assertEqual(len(self.calls), n)

    def test_a_changed_output_stops_the_run(self):
        run(self.project, until="creative_plan")
        (self.project.dir / "analysis/understand.json").write_text('{"other": 1}', encoding="utf-8")
        res = run(self.project)
        self.assertEqual((res.status, res.stage, res.code), ("needs_input", "understand", "OUTPUT_CHANGED"))
        self.assertNotIn("asset_acquisition", self.calls)

    def test_two_runs_at_once_are_refused(self):
        def second(ctx):
            self.assertEqual(run(self.project).code, "ALREADY_RUNNING")
            return StageResult((ctx.write_json("analysis/i.json", {}),), "ok")
        self.behaviour["ingest"] = second
        self.assertEqual(run(self.project).status, "completed")
        self.assertFalse((self.project.dir / runner.RUN_LOCK).exists())

    def test_a_lock_file_that_cannot_be_opened_is_a_message_not_a_crash(self):
        with mock.patch("production.lock.os.open", side_effect=PermissionError(13, "Permission denied")), mock.patch("production.lock.time.sleep"):
            res = run(self.project)
        self.assertEqual((res.status, res.code), ("needs_input", "PROJECT_NOT_WRITABLE"))

    def test_a_killed_run_leaves_no_lock_that_a_person_must_delete(self):
        code = ("import sys, time; from pathlib import Path; sys.path.insert(0, sys.argv[1])\n"
                "from production.lock import RunLock\n"
                "with RunLock(Path(sys.argv[2])):\n    print('held', flush=True); time.sleep(60)")
        lock = self.project.dir / runner.RUN_LOCK
        other = subprocess.Popen([sys.executable, "-B", "-c", code, str(Path(__file__).resolve().parents[1]), str(lock)], stdout=subprocess.PIPE)
        try:
            self.assertEqual(other.stdout.readline().strip(), b"held")
            self.assertEqual(run(self.project).code, "ALREADY_RUNNING")
            self.assertIn(f"pid={other.pid} ", lock.read_text())            # others can read who holds it
        finally:
            other.kill()
            other.wait()
            other.stdout.close()
        self.assertTrue(lock.exists())
        self.assertEqual(run(self.project).status, "completed")
        self.assertFalse(lock.exists())
        self.assertIn("production.after_crash", self.project.log.jsonl.read_text(encoding="utf-8"))

    def test_broken_state_and_settings_stop_before_any_stage(self):
        (self.project.dir / config.FILE_NAME).write_text('{"backand": "local"}', encoding="utf-8")
        self.assertEqual(run(self.project).code, "CONFIG_INVALID")
        self.project.state_path.write_text("{", encoding="utf-8")
        res = run(self.project)
        self.assertNotEqual(res.status, "completed")
        self.assertEqual(self.calls, [])


class SpeechSpanTests(unittest.TestCase):
    def test_quiet_at_the_edges_is_taken_off_and_words_are_not(self):
        for line, quiet, want, *others in (((0.0, 7.0), [(5.3, 7.4)], (0.0, 5.45)),            # pause counted to the line's end
                                  ((2.0, 6.0), [(1.0, 3.0)], (2.85, 6.0)),            # and to its start
                                  ((2.0, 6.0), [(3.0, 4.0)], (2.0, 6.0)),             # a pause inside stays
                                  ((0.0, 7.08), [(5.3, 7.0)], (0.0, 5.45), (7.08, 9.0)),     # the sliver after it is the next line's
                                  ((7.08, 9.0), [(5.3, 7.0)], (6.85, 9.0)),           # which starts early enough to have it
                                  ((2.0, 6.0), [(6.2, 8.0)], (2.0, 6.35)),            # the last word was cut short
                                  ((2.0, 6.0), [(1.0, 3.95), (4.1, 9.0)], (3.8, 4.25)),
                                  ((2.0, 6.0), [(1.9, 5.95)], (2.0, 6.0)),            # nearly nothing left: not believed
                                  ((2.0, 6.0), [(0.0, 1.0), (7.0, 9.0)], (2.0, 6.0)),
                                  ((2.0, 6.0), [(0.0, 9.0)], (2.0, 6.0))):
            got = speech_span(*line, quiet, others)
            self.assertEqual(tuple(round(x, 6) for x in got), want, (line, quiet))


    def test_a_line_keeps_its_own_words_next_to_a_pause(self):
        far = [(12.0, 15.0)]
        # "Ne," at 1.0-1.4, a pause, the rest: no other line covers the first word, so it stays, from its real start
        self.assertEqual(speech_span(1.25, 6.0, [(0.0, 1.0), (1.4, 2.4)], far)[0], 0.85)
        self.assertEqual(speech_span(7.0, 11.1, [(9.9, 10.85), (11.25, 13.0)], far)[1], 11.4)
        # the same sliver inside the neighbouring line is that line's word
        self.assertAlmostEqual(speech_span(1.25, 6.0, [(1.4, 2.4)], [(0.2, 1.4)])[0], 2.25)
        # a guest's line that ends before the sliver does not own it
        self.assertEqual(speech_span(9.9, 14.0, [(10.0, 11.0)], [(5.0, 9.55)])[0], 9.9)
        # a word with its own time is never given up
        self.assertEqual(speech_span(1.25, 6.0, [(1.4, 2.4)], [(0.2, 1.4)], [(1.25, 1.4), (2.4, 6.0)])[0], 1.25)


class NameTests(unittest.TestCase):
    def test_a_name_that_two_recordings_have_is_a_question(self):
        pool = [{"id": f"m{n}", "name": "clip.mp4", "relative_to_source": f"{d}/clip.mp4"} for n, d in enumerate(("camera", "phone"))]
        with self.assertRaises(NeedsInput) as cm:
            material.pick(pool, "clip.mp4", "transcripts")
        self.assertIn("phone/clip.mp4", cm.exception.message)
        self.assertEqual([material.pick(pool, k, "x")["id"] for k in ("phone/clip.mp4", "m0")], ["m1", "m0"])
        self.assertEqual(material.pick(pool[:1], "clip.mp4", "x")["id"], "m0")
        self.assertEqual(material.pick(pool, "phone\\clip.mp4", "x")["id"], "m1")
        self.assertIsNone(material.pick(pool, "other.mp4", "x"))
        self.assertIsNone(material.pick(pool, 7, "x"))


class HardeningTests(RunnerCase):
    def test_a_full_disk_is_a_question_before_rendering(self):
        from types import SimpleNamespace as N
        plan = N(timeline=N(width=1920, height=1080, frame_rate=N(num=25, den=1)), qc_expectations=[N(kind="total_duration_frames", expected={"frames": 25 * 600})])
        ctx = Context(self.project, ProductionConfig(), Services(), "long_form_delivery")
        for free, asks in ((2.0e9, True), (2.3e9, False)):              # ten minutes in 1080p: about 1.2 GB and 1 GB in reserve
            with self.subTest(free=free), mock.patch.object(stages.shutil, "disk_usage", return_value=N(free=free)):
                if asks:
                    with self.assertRaises(NeedsInput) as cm:
                        stages._room(ctx, plan)
                    self.assertEqual(cm.exception.code, "DISK_SPACE")
                    self.assertIn("Do not delete files inside the project", cm.exception.how)
                else:
                    stages._room(ctx, plan)
                stages._room(ctx, plan, 0.3)

    def test_the_time_of_the_latest_attempt_of_a_stage(self):
        def e(kind, ts, stage="research"):
            return {"kind": f"stage.{kind}", "ts": f"2026-12-24T10:{ts}Z", "stage": stage}
        rows = [e("started", "00:00"), e("completed", "10:00"), e("completed", "11:00", "understand"), e("started", "20:00"), e("resumed", "30:00"), e("completed", "32:30"),
                {"kind": "stage.started"}, {"kind": "x", "ts": None}]
        self.assertEqual(report._durations(rows), {"research": 150.0})
        self.assertEqual(report._durations([*rows, e("skipped", "40:00")]), {})
        self.assertEqual([report._took(x) for x in (None, 12.2, 150.0)], ["", ", 12 s", ", 2 min"])


class PeopleTests(RunnerCase):
    """Framing of the shorts from faces: optional, and never a reason to stop."""
    INV = {"sources": [{"source_id": "s1", "path": "a.mp4", "has_video": True, "width": 1920, "height": 1080}]}
    ROW = {"start_s": 1.0, "end_s": 3.0, "x": 0.8, "width": 0.2, "estimated": True}

    def ask(self, *, model="model.onnx", detector=None, faces=None):
        r = lambda a, b: mock.Mock(source_id="s1", start_s=a, end_s=b)
        brief = mock.Mock(short_concepts=[mock.Mock(ranges=[r(1.0, 3.0)]), mock.Mock(ranges=[r(5.0, 6.0)])])
        ctx = Context(self.project, ProductionConfig(people_model=model), Services(face_detector=detector), "short_form")
        moved = {"start_s": 0.0, "end_s": 1.0, "x": 0.3, "width": 0.1, "estimated": True}
        with mock.patch("subject_detection.subject_hints", side_effect=faces) as seen, mock.patch("short_form.motion.subject_hints", return_value=[moved]) as motion:
            hints = stages._subject_hints(ctx, brief, self.INV)
        self.assertTrue(all(x["x"] in (0.8, 0.3) for x in hints["s1"]))
        return [x["x"] for x in hints["s1"]], seen.call_count, motion.call_count, ctx.notes, ctx.read_json(stages.FRAMING)["ranges_answered_by"]

    def test_faces_first_and_movement_where_there_is_none(self):
        got = self.ask(detector=lambda f: "d", faces=lambda path, a, b, **kw: [self.ROW] if a == 1.0 else [])
        self.assertEqual(got, ([0.8, 0.3], 2, 1, [], {"faces": 1, "movement": 1, "none": 0}))

    def test_no_model_set_means_movement_and_no_remark(self):
        self.assertEqual(self.ask(model=None), ([0.3, 0.3], 0, 2, [], {"faces": 0, "movement": 2, "none": 0}))

    def test_a_missing_model_file_is_said_and_does_not_stop(self):
        xs, seen, _, notes, _ = self.ask(model=str(self.root / "nowhere.onnx"))
        self.assertEqual((xs, seen, len(notes)), ([0.3, 0.3], 0, 1))
        self.assertIn("nowhere.onnx cannot be read", notes[0])

    def test_a_detector_that_cannot_be_made_does_not_stop(self):
        def broken(f):
            raise RuntimeError("the session failed")
        xs, seen, _, notes, _ = self.ask(detector=broken)
        self.assertEqual((xs, seen, len(notes)), ([0.3, 0.3], 0, 1))
        self.assertIn("RuntimeError: the session failed", notes[0])

    def test_a_detector_that_breaks_is_said_once_and_not_asked_again(self):
        xs, seen, _, notes, _ = self.ask(detector=lambda f: "d", faces=RuntimeError("bad model"))
        self.assertEqual((xs, seen, len(notes)), ([0.3, 0.3], 1, 1))
        self.assertIn("bad model", notes[0])


class RecordTests(RunnerCase):
    """What the pipeline writes down about costs, feedback and the file of moments."""

    def ctx(self, **kw):
        return Context(self.project, ProductionConfig(**kw), Services(), "creative_plan")

    def test_the_cost_line_never_hides_what_is_unknown(self):
        ctx = self.ctx()
        total = {"estimated": {"EUR": 0.004}, "charged": {}, "unknown": [{"what": "openai m", "why": "no price", "entries": 1}], "charge_not_reported": 1}
        ctx.write_json("costs/summary.json", {"total": total})
        text = "\n".join(report._cost_lines(ctx))
        self.assertIn("estimated at least less than 0.01 EUR", text)
        self.assertIn("Not in the estimate: openai m", text)
        ctx.write_json("costs/summary.json", {"total": total | {"estimated": {"EUR": 12.5}, "unknown": []}})
        self.assertIn("- estimated 12.50 EUR (", "\n".join(report._cost_lines(ctx)))

    def test_feedback_for_the_shorts_is_not_called_unused_by_the_long_video(self):
        from creator_preferences.learn import ASPECTS, Preference
        value = lambda key, v: mock.Mock(spec=Preference, aspect=key, value=v, usable=True, why="said so", because=("f1",))
        found = [value("captions", True), value("short_captions", False)]
        self.assertEqual({ASPECTS[p.aspect].target for p in found}, {"editor", "shorts"})
        ctx = self.ctx(preferences=str(self.root))
        with mock.patch("creator_preferences.preferences", return_value=found), mock.patch("creator_preferences.Store"):
            for target in ("editor", "shorts"):
                stages._preferred(ctx, {target: {}})
                self.assertEqual(ctx.read_json(f"edit_plans/preferences-{target}.json")["left_alone"], [])

    def test_the_file_of_moments_is_only_replaced_when_nobody_changed_it(self):
        rows = [{"kind": "reveal", "annotator": "model:story_signals", "confidence": 0.4, "text": "a"}, {"kind": None, "annotator": "human:<name>", "confidence": 0.9, "text": "b"}]
        ctx, path = self.ctx(), self.project.dir / stages.MOMENTS
        signals = mock.Mock(to_dict=dict)
        with mock.patch.object(material, "segments", return_value=[]), mock.patch.object(material, "quiet_gaps", return_value={}), \
                mock.patch("story_signals.analyse", return_value=signals), mock.patch("story_signals.to_markdown", return_value=""), mock.patch("story_signals.suggest_marks", return_value=rows):
            stages._signals(ctx)
            stages._signals(ctx)                                    # its own file: written again without a remark
            self.assertEqual(ctx.notes, [])
            written = json.loads(path.read_text(encoding="utf-8"))
            for change in (lambda r: r[0].update(kind=None), lambda r: r[1].update(kind="question", rationale="mine")):     # a suggestion deleted; a mark with the name left out
                mine = json.loads(json.dumps(written))
                change(mine)
                path.write_text(json.dumps(mine), encoding="utf-8")
                stages._signals(ctx)
                self.assertEqual(json.loads(path.read_text(encoding="utf-8")), mine)
        self.assertEqual(len(ctx.notes), 2)

    def test_a_new_setting_does_not_reopen_a_finished_stage(self):
        self.assertEqual(run(self.project).status, "completed")
        used = json.loads((self.project.dir / changes.USED).read_text(encoding="utf-8"))
        for name in ("research_forms", "research_also", "research_search"):
            del used["research"][name]                              # done by a version that did not know them
        (self.project.dir / changes.USED).write_text(json.dumps(used), encoding="utf-8")
        self.assertIsNone(changes.reopen_changed(self.project, ProductionConfig()))
        self.assertIn("research_also", changes.reopen_changed(self.project, ProductionConfig(research_also=("news",))))


class SpeakerTests(unittest.TestCase):
    def test_a_line_that_is_partly_somebody_elses_is_nobodys(self):
        from speaker_attribution import AttributionStore, Identity
        for a, b, want in ((5.0, 7.0, None), (4.5, 6.6, None), (4.0, 6.6, "other"), (6.6, 9.0, "creator"), (6.5, 9.0, "creator"), (3.0, 7.0, "other")):
            with self.subTest(other=(a, b)), tempfile.TemporaryDirectory() as d:
                store = AttributionStore(d)
                store.human_confirm_span("m", 0.0, 12.0, Identity.CREATOR, "human:t", "test")
                store.human_correct_span("m", a, b, Identity.OTHER_IDENTIFIED, "human:t", "test", person_id="other-1")
                got, why = material.speaker_of(store, "m", 4.0, 6.6)
                self.assertEqual((got, bool(why)), (want, want is None))
                self.assertEqual(material.speaker_of(store, "other-file", 4.0, 6.6)[0], None)


class ChangeTests(RunnerCase):
    def test_every_setting_belongs_to_one_stage(self):
        named = [n for names in changes.READS.values() for n in names]
        self.assertEqual(sorted(named), sorted(ProductionConfig().to_dict()))

    def test_a_changed_setting_reopens_the_stage_that_reads_it(self):
        run(self.project)
        config.save(self.project.dir, ProductionConfig(captions=True))
        self.calls.clear()
        self.assertEqual(run(self.project).status, "completed")
        self.assertEqual(self.calls, list(STAGE_IDS[STAGE_IDS.index("plan_validation"):]))
        marks = self.root / "marks.json"
        marks.write_text("[]")
        config.save(self.project.dir, ProductionConfig(captions=True, annotations=str(marks)))
        run(self.project)
        self.calls.clear()
        marks.write_text("[1]")             # same setting, other content
        run(self.project)
        self.assertEqual(self.calls[0], "creative_plan")

    def test_a_list_of_files_may_be_set_and_cleared_after_the_stage(self):
        """Seen in review: every run crashed until the setting was put back."""
        run(self.project)
        engine = self.root / "a.engine.json"
        engine.write_text("{}")
        for files in ((str(engine),), ()):
            config.save(self.project.dir, ProductionConfig(speech_engines=files))
            self.calls.clear()
            self.assertEqual((run(self.project).status, self.calls[0]), ("completed", "understand"))

    def test_a_file_that_is_gone_changes_nothing(self):
        srt = self.root / "a.srt"
        srt.write_text("x")
        config.save(self.project.dir, ProductionConfig(transcripts={"a.mp4": str(srt)}))
        run(self.project)
        self.calls.clear()
        srt.unlink()
        self.assertEqual((run(self.project).status, self.calls), ("completed", []))

    def test_no_change_is_lost_by_a_crash_or_a_file_saved_meanwhile(self):
        marks = self.root / "marks.json"
        marks.write_text("[]")
        config.save(self.project.dir, ProductionConfig(annotations=str(marks)))

        def save_meanwhile(ctx):
            marks.write_text("[1]")
            return StageResult((ctx.write_json("analysis/creative_plan.json", {}),), "used the old marks")
        self.behaviour["creative_plan"] = save_meanwhile
        run(self.project)
        self.calls.clear()
        run(self.project)
        self.assertEqual(self.calls[0], "creative_plan")
        with mock.patch.object(runner, "_record_success", side_effect=KeyboardInterrupt):
            self.project.reopen_stage("plan_validation", "test")
            with self.assertRaises(KeyboardInterrupt):
                run(self.project)
        self.assertIn("plan_validation", json.loads((self.project.dir / changes.USED).read_text()))

    def test_damaged_record_of_used_settings_is_a_question(self):
        (self.project.dir / changes.USED).write_text("{")
        self.assertEqual(run(self.project).code, "USED_SETTINGS_DAMAGED")

    def test_an_old_deliverable_does_not_stay_in_place_after_a_failed_run(self):
        def deliver(ctx):
            ctx.write_json("final_exports/delivery.json", {})
            ctx.path("final_exports/long_form.mp4").write_bytes(b"old")
            return StageResult(("final_exports/long_form.mp4", "final_exports/delivery.json"), "delivered")
        self.behaviour["long_form_delivery"] = deliver
        self.assertEqual(run(self.project).status, "completed")
        self.project.reopen_stage("plan_validation", "another cut")

        def bad(ctx):
            raise StageFailed("QC_FAIL", "did not pass")
        self.behaviour["long_form_delivery"] = bad
        self.assertEqual(run(self.project).code, "QC_FAIL")
        self.assertEqual(list((self.project.dir / "final_exports").iterdir()), [])
        (old,) = (self.project.dir / "superseded").glob("*/final_exports/long_form.mp4")
        self.assertEqual(old.read_bytes(), b"old")


class ConfigTests(unittest.TestCase):
    def test_round_trip(self):
        c = ProductionConfig(captions=True, dialogue_sources=("a.mp4",), transcripts={"a.mp4": "a.srt"}, width=1080, height=1920)
        with tempfile.TemporaryDirectory() as d:
            config.save(Path(d), c)
            self.assertEqual(config.load(Path(d)), c)
            self.assertEqual(config.load(Path(d) / "missing"), ProductionConfig())

    def test_bad_settings_are_refused(self):
        for bad in ({"backend": "premiere"}, {"width": 100}, {"width": 101, "height": 100}, {"captions": "yes"}, {"typo": 1},
                    {"max_qc_rounds": 0}, {"max_qc_rounds": True}, {"dialogue_sources": "a.mp4"}, {"transcripts": ["a"]},
                    {"central_idea": "x"}, {"language": 5}, {"backend": "resolve"}, [], {"judged_by": 3}):
            with self.assertRaises(ConfigError, msg=str(bad)):
                ProductionConfig.from_dict(bad)
        ProductionConfig.from_dict({"central_idea": "x", "judged_by": "human:test"})


class CliTests(RunnerCase):
    def cli(self, *argv):
        out = io.StringIO()
        return cli.main(["--root", str(self.root), *argv], out=out), out.getvalue()

    def test_run_status_set_and_exit_codes(self):
        self.assertEqual(self.cli("run", "synthetic", "--until", "ingest")[0], 0)
        self.assertEqual(self.cli("set", "synthetic", "captions=true", "language=hr")[0], 0)
        self.assertEqual((config.load(self.project.dir).captions, config.load(self.project.dir).language), (True, "hr"))
        self.assertEqual(self.cli("set", "synthetic", "captions=maybe")[0], 1)

        def ask(ctx):
            raise NeedsInput("NO_TRANSCRIPT", "no transcript", "configure an engine")
        self.behaviour["understand"] = ask
        code, text = self.cli("run", "synthetic")
        self.assertEqual(code, 2)
        self.assertIn("next: configure an engine", text)
        self.assertIn("open: needs input", self.cli("status", "synthetic")[1])
        self.assertEqual(self.cli("run", "nothing")[0], 1)

    def test_a_bad_setting_creates_no_project(self):
        (self.root / "footage").mkdir()
        self.assertEqual(self.cli("start", str(self.root / "footage"), "--set", "backend=nope")[0], 1)
        self.assertEqual([p.name for p in (self.root / "Projects").iterdir()], ["synthetic"])

    def test_only_a_person_can_say_who_speaks(self):
        self.assertEqual(self.cli("attribute", "synthetic", "--all", "--by", "model:claude")[0], 1)


class SpeechEngineTests(RunnerCase):
    """Engines are real child processes that only answer what they can do."""

    def engine(self, name, **caps):
        script = self.root / "engine.py"
        script.write_text("import sys; print(sys.argv[1])", encoding="utf-8")
        answer = {"protocol": "creatorstudio-transcription/1", "version": "1", "available": True, "languages": ["hr"], **caps}
        f = self.root / f"{name}.engine.json"
        f.write_text(json.dumps({"protocol": "creatorstudio-transcription/1", "name": name,
                                 "command": [sys.executable, "-I", str(script), json.dumps(answer)]}), encoding="utf-8")
        return str(f)

    def choose(self, *files, **settings):
        ctx = Context(self.project, ProductionConfig(speech_engines=files, language="hr", **settings), Services(), "understand")
        return stages._transcriber(ctx), ctx.notes

    def test_the_first_engine_that_can_run_is_used_and_the_fallback_is_named(self):
        engine, notes = self.choose(self.engine("jarvis", available=False, reason="not built yet"), self.engine("second"))
        self.assertEqual((engine.name, len(notes)), ("second", 1))
        self.assertIn("jarvis", notes[0])
        self.assertIn("not built yet", notes[0])
        self.assertEqual(self.choose(self.engine("jarvis"))[1], [])
        self.assertEqual(self.choose(self.engine("fake", synthetic=True))[0].kind, "synthetic_fixture")   # said wherever its words are used

    def test_no_usable_engine_is_a_question(self):
        for files, settings in (([self.engine("english", languages=["en"])], {}), ([str(self.root / "missing.json")], {}),
                                ([], {"whisper_model": str(self.root / "missing.bin")})):
            with self.subTest(files=files), self.assertRaises(NeedsInput) as cm:
                self.choose(*files, **settings)
            self.assertEqual(cm.exception.code, "NO_SPEECH_ENGINE")
        self.assertIsNone(self.choose()[0])



class NewInputTests(RunnerCase):
    """Sources that are read, an outline from before filming, and settings from earlier feedback."""
    Q = "Which temperature do oyster mushrooms need for fruiting?"
    SAID = [{"source_id": "s", "start_s": 3.0, "end_s": 6.0, "text": "The temperature for fruiting was 18 degrees.", "speaker": "creator"}]

    def ctx(self, stage, services=None, **settings):
        return Context(self.project, ProductionConfig(**settings), services or Services(), stage)

    def research(self, pages):
        from research_providers import ResearchReport
        from source_reading import Answer, Web
        source = {"url": "https://a.org/1", "title": "A"}
        fields = {x.name: () for x in dataclasses.fields(ResearchReport)}
        report = ResearchReport(**{**fields, "status": "ok", "topic": "oyster mushrooms", "searches_planned": 1, "requests": 1, "cache_hits": 0,
                                   "budget_exhausted": False, "sources": (source, {"url": "https://b.org/1", "title": "B"})})
        net = mock.Mock()
        net.get = lambda url, headers, *, timeout_s, max_bytes: Answer(200, {"content-type": "text/plain"}, pages[url].encode()) if url in pages else Answer(404)
        for s in STAGE_IDS[:STAGE_IDS.index("research")]:
            self.behaviour[s] = None
        self.behaviour["research"] = stages.research
        config.save(self.project.dir, ProductionConfig(research_topic="oyster mushrooms", research_questions=(self.Q,)))
        with mock.patch("research_providers.build_packet", return_value=({"facts": []}, report)):
            res = run(self.project, until="research", services=Services(source_web=lambda: Web(net, sleep=lambda s: None)))
        self.assertEqual(res.status, "stopped", res)
        return self.project.load_state()["stages"]["research"]["summary"], json.loads((self.project.dir / stages.RESEARCH).read_text(encoding="utf-8"))

    def test_sources_are_read_and_their_words_reach_the_story_unverified(self):
        from creative_director.inputs import ResearchContext
        fill = "This page is about growing mushrooms at home in a bucket and was written for a test only, nothing more than that. "
        summary, packet = self.research({"https://a.org/1": fill + "Oyster mushrooms need a fruiting temperature of 15 to 20 °C.",
                                         "https://b.org/1": fill + "The fruiting temperature of oyster mushrooms is 25 to 30 °C."})
        self.assertIn("2 read, 2 quote(s) taken; nobody has checked them", summary)
        self.assertEqual({x["status"] for x in packet["facts"]}, {"unverified"})
        self.assertTrue(ResearchContext.from_packet(packet).usable)
        self.assertIn("sources differ", self.project.log.jsonl.read_text(encoding="utf-8"))

    def test_when_nothing_can_be_read_the_found_sources_remain(self):
        summary, packet = self.research({})
        self.assertIn("2 source(s) found, 0 read, 0 quote(s)", summary)
        self.assertEqual(packet, {"facts": []})

    def test_an_outline_is_compared_and_never_changes_anything(self):
        from outline import build_outline
        o, _ = build_outline("oyster mushrooms", [self.Q, "What does a kilogram cost?"], language="en")
        path = self.root / "outline.json"
        path.write_text(json.dumps(o.to_dict()), encoding="utf-8")
        ctx = self.ctx("creative_plan", outline=str(path))
        with mock.patch("production.stages.M.segments", return_value=self.SAID):
            stages._compare_outline(ctx)
            self.assertEqual([r["state"] for r in ctx.read_json(stages.COVERAGE)][1:3], ["covered", "missing"])
            self.assertIn("planned but not found", self.project.log.jsonl.read_text(encoding="utf-8"))
            path.write_text("{}", encoding="utf-8")
            with self.assertRaises(NeedsInput):
                stages._compare_outline(ctx)

    def test_reference_notes_say_what_is_missing_or_damaged(self):
        import test_reference_analysis as R
        from reference_analysis.record import Store
        with mock.patch.object(stages, "_pace", return_value={"seconds": 60.0, "changes": 3, "per_minute": 3.0}):
            stages._reference_notes(self.ctx("creative_plan"), None)
            self.assertFalse((self.project.dir / stages.NOTES).exists())
            with self.assertRaises(NeedsInput):
                stages._reference_notes(self.ctx("creative_plan", references=str(self.root / "none")), None)
            folder = self.root / "refs"
            folder.mkdir()
            ctx = self.ctx("creative_plan", references=str(folder))
            stages._reference_notes(ctx, None)
            self.assertIn("holds no measured reference video", ctx.notes[0])
            Store(folder).save(R.reference())
            (folder / "ref-0123456789ab.json").write_text("{", encoding="utf-8")
            ctx = self.ctx("creative_plan", references=str(folder))
            stages._reference_notes(ctx, None)
        self.assertIn("1 reference record(s) cannot be read", ctx.notes[0])
        notes = ctx.read_json(stages.NOTES)
        text = R.reference()
        bad = json.loads(json.dumps(text))
        del bad["topic"]
        with mock.patch("reference_analysis.record.Store.all", return_value=([bad, text], [])), mock.patch.object(stages, "_pace", return_value={"seconds": 1.0, "changes": 0, "per_minute": 0.0}):
            ctx = self.ctx("creative_plan", references=str(folder))
            stages._reference_notes(ctx, None)
        self.assertEqual((len(ctx.notes), ctx.read_json(stages.NOTES)["references_read"]), (1, 1))
        self.assertEqual((notes["references_read"], notes["draft_pace"]["changes"]), (1, 3))
        self.assertTrue(all(e["rests_on"] and e["url"] for p in notes["principles"] for e in p["examples"]))

    def test_the_pace_counts_only_changes_that_are_seen(self):
        from types import SimpleNamespace as N
        rate = N(num=25, den=1)
        seg = lambda at, a, b, src="s", track="V1", media="video_audio": N(source_id=src, media=media, record_in=at, source_in=a, source_out=b, range_convention="half_open", track_id=track, transform=None)  # noqa: E731
        plan = lambda *s: N(timeline=N(frame_rate=rate), sources=[N(source_id=x, frame_rate=rate) for x in "sp"], segments=s)  # noqa: E731
        self.assertIsNone(stages._pace(plan())["per_minute"])
        self.assertEqual(stages._pace(plan(seg(0, 0, 750), seg(750, 750, 1500)))["changes"], 0)            # the recording runs on
        self.assertEqual(stages._pace(plan(seg(0, 0, 750), seg(750, 800, 1550))), {"seconds": 60.0, "changes": 1, "per_minute": 1.0})
        self.assertEqual(stages._pace(plan(seg(0, 0, 1500), seg(100, 0, 50, "p", "V2"), seg(0, 0, 900, "p", "A2", "audio")))["changes"], 2)

    def library(self, **files):
        from assets.library import AssetLibrary
        from assets.models import AssetRecord, Category, Evidence, MediaType, RightsBasis, Watermark
        lib = AssetLibrary(self.root / "library")
        for name, tags in files.items():
            src = self.root / f"{name}.png"
            if not src.exists():
                src.write_bytes(name.encode())
            lib.add(AssetRecord(name, "A picture", Category.IMAGE, MediaType.IMAGE, tags=tags, source="site", creator="Bo", rights_basis=RightsBasis.CREATIVE_COMMONS, license_name="CC-BY-4.0",
                                watermark_status=Watermark.CLEAR, attribution_text=f"{name} by Bo", evidence=[Evidence("license_page", "text", strength="document")]), src)
            if name != "waiting":
                lib.attest(name, "Ana Kovač", "human_review", "checked")
        return str(lib.root)

    def test_only_approved_files_whose_words_are_said_are_offered(self):
        folder = self.library(phrase=["zalazak sunca"], oneword=["stablo"], forms=["stablo", "stabla"], short=["i", "na"], two=["stablo", "nebo"], waiting=["zalazak sunca"], often=["zalazak sunca", "stablo", "nebo"])
        said = [{"text": t} for t in ("Zalazak sunca i stablo na brdu.", "Stabla su crna, nebo je crveno.")]
        with mock.patch("production.stages.M.segments", return_value=said):
            offers = stages._library_offers(self.ctx("asset_acquisition", asset_library=folder))
            self.assertEqual([o["need_id"] for o in offers], ["library-often", "library-two", "library-phrase"])
            self.assertEqual(stages._library_offers(self.ctx("asset_acquisition")), [])
            self.assertEqual(stages._library_offers(self.ctx("asset_acquisition", asset_library=str(self.root))), [])

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg")
    def test_files_with_the_same_words_do_not_replace_each_other(self):
        import subprocess
        for n in ("a", "b", "c"):
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color={ {'a': 'red', 'b': 'blue', 'c': 'green'}[n] }:s=64x36", "-frames:v", "1", str(self.root / f"sun-{n}.png")], check=True, timeout=60)
        folder = self.library(**{f"sun-{n}": ["zalazak sunca", "nebo"] for n in "abc"})
        ctx = self.ctx("asset_acquisition", asset_library=folder)
        ctx.op = lambda name, what, fn: fn()
        ctx.write_json(stages.NEEDS, [{"need_id": "n1", "kind": "b_roll", "description": "", "keywords": ["zalazak"], "duration_frames": 1}])
        ctx.write_json(stages.DRAFT, {"timeline": {"width": 1920, "height": 1080, "frame_rate": {"num": 25, "den": 1}}})
        with mock.patch("production.stages.M.segments", return_value=[{"text": "Zalazak sunca i nebo."}]):
            result = stages.asset_acquisition(ctx)
        self.assertEqual({a["asset_id"] for a in ctx.read_json(stages.MANIFEST)["assets"]}, {"sun-a", "sun-b", "sun-c"})
        self.assertIn("1 of 1 asset needs met; 2 more", result.summary)

    def warnings(self, folder, *said):
        ctx = self.ctx("asset_acquisition", asset_library=folder)
        with mock.patch("production.stages.M.segments", return_value=[{"text": t} for t in said]):
            stages._warn_about_waiting_files(ctx)
        return ctx.notes

    def test_a_waiting_file_whose_words_are_said_is_named(self):
        from assets.library import AssetLibrary
        folder = self.library(approved=["zalazak sunca"], waiting=["zalazak sunca", "nebo"])
        index = Path(folder) / "index.json"
        before = index.read_bytes()
        file, how = self.warnings(folder, "Danas snimamo zalazak sunca.", "Nebo je crveno.")
        self.assertIn("NOT USED: library file waiting", file)
        self.assertIn("(zalazak sunca, nebo), but nobody has approved it yet", file)
        self.assertNotIn("approved (", file)
        for part in ("asset_hunt", "approve <asset id>", "<your name>", f"reopen-stage {self.project.dir.name} asset_acquisition", str(self.root)):
            self.assertIn(part, how)
        self.assertEqual(index.read_bytes(), before)                                                    # nothing is approved or changed
        self.assertEqual(self.warnings(folder, "Pričamo o nebu i gljivama."), [])                       # one shared word is not enough
        AssetLibrary(folder).attest("waiting", "Ana Kovač", "human_review", "checked")
        AssetLibrary(folder).update_rights("waiting", creator="Cy")
        self.assertIn("changed after it was approved", self.warnings(folder, "Danas snimamo zalazak sunca.")[0])
        AssetLibrary(folder).reject("waiting", "does not suit")
        self.assertEqual(self.warnings(folder, "Danas snimamo zalazak sunca."), [])                     # somebody already said no

    def test_the_warning_says_when_approval_would_not_help(self):
        from assets.library import AssetLibrary
        cases = {"file missing": lambda lib: (lib.root / lib.get("waiting").file_path).unlink(),
                 "checksum changed": lambda lib: (lib.root / lib.get("waiting").file_path).write_bytes(b"other"),
                 "on hold": lambda lib: lib.quarantine("waiting", "ask the maker"),
                 "same licence": lambda lib: lib.update_rights("waiting", license_name="CC-BY-SA-4.0")}
        for n, (words, change) in enumerate(cases.items()):
            with self.subTest(words):
                self.root = self.root / str(n)
                self.root.mkdir()
                folder = self.library(waiting=["zalazak sunca"])
                change(AssetLibrary(folder))
                notes = self.warnings(folder, "Zalazak sunca.")
                self.assertEqual(len(notes), 1, notes)                                                  # and no advice to approve it
                self.assertIn(words, notes[0])

    def test_warnings_stay_quiet_or_short_without_words_library_or_room(self):
        from assets.library import AssetLibrary
        self.assertEqual(self.warnings(None, "Zalazak sunca."), [])
        self.assertEqual(self.warnings(str(self.root), "Zalazak sunca."), [])
        folder = self.library(waiting=[])                                                               # no words to compare
        self.assertEqual(self.warnings(folder, "Zalazak sunca."), [])
        lib = AssetLibrary(folder)
        for i in range(stages.MAX_OFFERS + 2):
            src = self.root / f"w{i}.png"
            src.write_bytes(str(i).encode())
            rec = lib.get("waiting")
            lib.add(type(rec)(f"w{i}", "Two\nlines ![x](http://a.org/b.png) <img src=c>", rec.category, rec.media_type, tags=["zalazak sunca"], source="site", creator="Bo", rights_basis=rec.rights_basis,
                              license_name="CC-BY-4.0", watermark_status=rec.watermark_status, attribution_text="Bo", evidence=rec.evidence), src)
        notes = self.warnings(folder, "Zalazak sunca.")
        self.assertEqual(len(notes), stages.MAX_OFFERS + 2)
        self.assertIn("2 more library file(s)", notes[-2])
        self.assertFalse(any(c in n.split('("')[1].split('")')[0] for n in notes[:-2] for c in "\n![]()<>/"))
        (Path(folder) / "index.json").write_text("{broken", encoding="utf-8")
        self.assertEqual(self.warnings(folder, "Zalazak sunca."), [])                                   # resolve_needs reports a damaged library

    def test_an_offer_never_asks_an_outside_source(self):
        asked = []

        def resolve(needs, **kw):
            asked.append(([n["need_id"] for n in needs], [r.asset_id for r in kw["library"].all()] if not isinstance(kw["library"], str) else "all", kw.get("providers", ()), kw.get("allow_external", False)))
            ids = {"n1": "phrase", "library-two": "two"}
            return mock.Mock(manifest={"assets": [{"asset_id": ids[n["need_id"]], "attribution": n["need_id"]} for n in needs]}, to_dict=lambda: {"outcomes": [{"need_id": n["need_id"], "status": "satisfied"} for n in needs]})
        ctx = self.ctx("asset_acquisition", Services(asset_providers=("outside",)), asset_library=self.library(phrase=["zalazak sunca"], two=["stablo", "nebo"]), external_assets=True)
        ctx.op = lambda name, what, fn: fn()
        ctx.write_json(stages.NEEDS, [{"need_id": "n1"}])
        ctx.write_json(stages.DRAFT, {"timeline": {"width": 1920, "height": 1080, "frame_rate": {"num": 25, "den": 1}}})
        with mock.patch("production.stages.M.segments", return_value=[{"text": "Zalazak sunca, stablo i nebo."}]), mock.patch("asset_sources.resolve_needs", side_effect=resolve):
            result = stages.asset_acquisition(ctx)
        self.assertEqual(asked, [(["n1"], "all", ("outside",), True), (["library-two"], ["two"], (), False)])        # "phrase" already serves n1
        self.assertIn("1 of 1 asset needs met; 1 more", result.summary)
        self.assertEqual([a["asset_id"] for a in ctx.read_json(stages.MANIFEST)["assets"]], ["phrase", "two"])

    def test_feedback_sets_what_the_project_leaves_open(self):
        from creator_preferences import Store
        folder = self.root / "prefs"
        store = Store(folder)
        for aspect, value in (("captions", True), ("pauses", 0.35), ("short_length", 45)):
            store.add(kind="instruction", project="*", aspect=aspect, value=value, by="human:Ana")
        got = stages._preferred(self.ctx("plan_validation", preferences=str(folder)), {"editor": {"captions": False}})
        self.assertEqual(got, {"editor": {"captions": True, "kept_pause_s": 0.35}})
        got = stages._preferred(self.ctx("plan_validation", preferences=str(folder), captions=False), {"editor": {"captions": False}})
        self.assertEqual(got["editor"], {"captions": False, "kept_pause_s": 0.35})
        self.assertEqual(stages._preferred(self.ctx("short_form", preferences=str(folder)), {"shorts": {}}), {"shorts": {"max_duration_s": 45.0}})
        self.assertEqual(stages._preferred(self.ctx("short_form"), {"shorts": {}}), {"shorts": {}})
        for bad in (str(self.root / "none"), str(folder)):
            store.path.write_text("{broken", encoding="utf-8")
            with self.assertRaises(NeedsInput):
                stages._preferred(self.ctx("plan_validation", preferences=bad), {"editor": {}})

    def test_new_feedback_plans_the_edit_again(self):
        from creator_preferences import Store
        folder = self.root / "prefs"
        Store(folder).add(kind="instruction", project="*", aspect="music", value=False, by="human:Ana")
        config.save(self.project.dir, ProductionConfig(preferences=str(folder)))
        run(self.project)
        self.calls.clear()
        run(self.project)
        self.assertEqual(self.calls, [])
        Store(folder).add(kind="instruction", project="*", aspect="titles", value=False, by="human:Ana")
        run(self.project)
        self.assertEqual(self.calls[0], "plan_validation")


if __name__ == "__main__":
    unittest.main()
