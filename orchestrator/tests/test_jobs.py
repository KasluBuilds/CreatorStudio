"""Offline tests for jobs (T-OPS-001). Every project is made through the real creator_state API in a temporary folder."""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from creator_state import schema, util
from creator_state.project import Project
from jobs import STATUSES, build_snapshot, read_job, write_snapshot
from jobs.__main__ import main
from jobs.files import Reader, run_lock
from jobs.snapshot import watch
from jobs.text import clean
from production.errors import NeedsInput

T0 = 1798192800      # 2026-12-25T10:00:00Z


def write(p: Path, text: str) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def dead_pid() -> int:
    p = subprocess.Popen([sys.executable, "-I", "-c", ""])
    p.wait()
    return p.pid


def picture(root: Path) -> dict:
    """Every file with its time and content, and every folder. The time of a folder changes when the state lock is taken for a moment."""
    return {str(p.relative_to(root)): (p.stat().st_mtime_ns, p.read_bytes()) if p.is_file() else None for p in [root, *root.rglob("*")]}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "studio"
        (self.root / "Projects").mkdir(parents=True)
        self.clock = T0
        for p in (mock.patch.object(util, "utcnow", lambda: datetime.fromtimestamp(self.clock, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")),
                  mock.patch.object(os, "fsync", lambda fd: None)):         # quicker; nothing here tests a power cut
            p.start()
            self.addCleanup(p.stop)

    def project(self, title="Film", until=None, source=None) -> Project:
        """A project whose stages before `until` are completed; every stage took 60 s."""
        p = Project.create(self.root / "Projects", title)
        for s in schema.STAGE_IDS[:schema.STAGE_IDS.index(until)] if until else ():
            self.finish(p, s)
        return p

    def finish(self, p: Project, stage: str, output: str | None = None) -> None:
        output = output or f"analysis/{stage}.txt"
        p.start_stage(stage)
        self.clock += 60
        write(p.dir / output, stage)
        p.complete_stage(stage, [output], f"{stage} done")

    def lock(self, p: Project, pid: int) -> Path:
        return write(p.dir / ".production.lock", f"pid={pid} at={util.utcnow()}\n")

    def job(self, p: Project, **kw) -> dict:
        return read_job(p.dir, now=datetime.fromtimestamp(self.clock, timezone.utc), **kw)


class StatusTests(Base):
    def test_completed(self):
        p = self.project()
        for s in schema.STAGE_IDS[:-3]:
            self.finish(p, s)
        self.finish(p, "long_form_delivery", "final_exports/long_form.mp4")
        p.skip_stage("short_form", "shorts are switched off")
        self.finish(p, "completion", "REPORT.md")
        j = self.job(p)
        self.assertEqual((j["status"], j["progress"], j["next"], j["current_stage"]), ("completed", {"done": 11, "total": 11, "unit": "stages"}, [], None))
        self.assertEqual([s["duration_s"] for s in j["stages"]], [60] * 9 + [None, 60])
        self.assertEqual([o["path"] for o in j["outputs"][:2]], ["final_exports/long_form.mp4", "REPORT.md"])
        self.assertTrue(all(o["exists"] and not o["changed"] for o in j["outputs"]))

    def test_completed_with_a_missing_result_is_not_called_completed(self):
        p = self.project(until="completion")
        self.finish(p, "completion", "REPORT.md")
        (p.dir / "analysis/research.txt").unlink()
        j = self.job(p)
        self.assertEqual((j["status"], j["questions"][0]["code"], j["questions"][0]["stage"]), ("waiting", "OUTPUT_MISSING", "research"))
        self.assertEqual(j["next"][0], "python -m creator_state resume film")
        self.assertFalse(next(o for o in j["outputs"] if o["path"] == "analysis/research.txt")["exists"])
        write(p.dir / "analysis/research.txt", "something longer")
        self.assertEqual(self.job(p)["questions"][0]["code"], "OUTPUT_CHANGED")

    def test_waiting_shows_the_question_and_the_exact_next_command(self):
        p = self.project(until="understand")
        exc = NeedsInput("SPEAKER_UNKNOWN", 'nobody has said who says "hello there"', "python -B -m production attribute film --all --by human:<name>")
        p.start_stage("understand")
        self.clock += 5
        p.fail_stage("understand", f"needs input: {exc}. Next: {exc.how}")          # exactly what production.runner records
        j = self.job(p)
        self.assertEqual((j["status"], j["failed"]), ("waiting", []))
        self.assertEqual({k: j["questions"][0][k] for k in ("stage", "code", "message", "next")},
                         {"stage": "understand", "code": exc.code, "message": exc.message, "next": exc.how})
        self.assertEqual(j["next"], [exc.how, "python -B -m production run film"])
        self.assertNotIn("hello there", json.dumps(j["log"]))

    def test_the_runner_still_writes_questions_the_way_they_are_read(self):
        from production import runner
        p = self.project()
        with mock.patch.dict(runner.stages.HANDLERS, {"ingest": mock.Mock(side_effect=NeedsInput("NOT_INGESTED", "no footage. Next: none", "do this"))}):
            self.assertEqual(runner.run(p).status, "needs_input")
        q = self.job(p)["questions"]
        self.assertEqual([(x["code"], x["message"], x["next"]) for x in q], [("NOT_INGESTED", "no footage. Next: none", "do this")])

    def test_failed_with_retries(self):
        p = self.project(until="understand")
        for i in (1, 2):
            p.start_stage("understand")
            self.clock += 10 * i
            p.fail_stage("understand", f"BROKEN: number {i}")
            self.clock += 100
        j = self.job(p)
        self.assertEqual((j["status"], [f["message"] for f in j["failed"]], j["questions"], j["retries"]), ("failed", ["BROKEN: number 2"], [], 1))
        s = j["stages"][1]
        self.assertEqual((s["attempts"], s["failures"], s["retries"], s["duration_s"], s["total_s"]), (2, 2, 1, 20, 30))

    def test_running_needs_a_living_process(self):
        p = self.project(until="understand")
        p.start_stage("understand")
        p.begin_operation("understand", "speech", "recognise speech")
        self.clock += 30
        self.lock(p, os.getpid())
        j = self.job(p)
        self.assertEqual((j["status"], j["current_stage"], j["operation"]["what"], j["next"]), ("running", "understand", "recognise speech", []))
        self.assertEqual(j["stages"][1]["duration_s"], 30)

    def test_a_crash_with_a_leftover_lock_is_interrupted(self):
        p = self.project(until="understand")
        p.start_stage("understand")
        p.begin_operation("understand", "speech", "recognise speech")
        self.lock(p, dead_pid())
        j = self.job(p)
        self.assertEqual((j["status"], j["stages"][1]["duration_s"], j["operation"]["what"]), ("interrupted", None, "recognise speech"))
        self.assertIn("gone", j["reason"])
        self.assertEqual(j["next"], ["python -B -m production run film"])

    def test_a_process_number_that_was_given_to_a_newer_program_does_not_count(self):
        p = self.project()
        lock = self.lock(p, os.getpid())
        os.utime(lock, (time.time() - 30 * 86400,) * 2)       # the lock is older than this test process
        found = run_lock(lock, Reader())
        self.assertEqual((found["alive"], "newer program" in found["why"]), (False, True) if os.name == "nt" or Path("/proc/stat").exists() else (True, False))

    def test_a_lock_that_names_nobody(self):
        p = self.project()
        lock = write(p.dir / ".production.lock", "")
        self.assertTrue(run_lock(lock, Reader())["alive"])           # just created, its content is on the way
        os.utime(lock, (time.time() - 60,) * 2)
        self.assertIsNone(run_lock(lock, Reader()))                  # emptied by a run that ended properly
        self.assertEqual(self.job(p)["status"], "not_started")
        write(lock, "something else")
        self.assertFalse(run_lock(lock, Reader())["alive"])

    def test_a_leftover_lock_changes_nothing_else(self):
        p = self.project()
        p.start_stage("ingest")
        p.fail_stage("ingest", "BROKEN: it is")
        without = self.job(p)
        self.lock(p, dead_pid())
        self.assertEqual(self.job(p), without)

    def test_a_real_run_is_seen_and_not_disturbed(self):
        from production import runner
        p, seen = self.project(), []

        def stage(ctx):
            seen.append(self.job(p))
            raise NeedsInput("NOT_INGESTED", "no footage", "do this")
        with mock.patch.dict(runner.stages.HANDLERS, {"ingest": stage}):
            runner.run(p)
        self.assertEqual((seen[0]["status"], seen[0]["current_stage"]), ("running", "ingest"))
        self.assertFalse((p.dir / ".production.lock").exists())
        self.assertEqual(self.job(p)["status"], "waiting")

    def test_a_stage_started_by_hand_is_not_running(self):
        p = self.project()
        p.start_stage("ingest")
        self.assertEqual(self.job(p)["status"], "interrupted")
        p.fail_stage("ingest", "interrupted by the operator")        # Ctrl+C in production.runner
        self.assertEqual((self.job(p)["status"], self.job(p)["reason"]), ("interrupted", "stopped by hand"))

    def test_not_started_and_stopped_between_stages(self):
        self.assertEqual(self.job(self.project("New"))["status"], "not_started")
        j = self.job(self.project("Half", until="research"))
        self.assertEqual((j["status"], j["questions"][0]["code"], j["next"]), ("waiting", "READY_TO_CONTINUE", ["python -B -m production run half"]))

    def test_an_unconfirmed_destructive_step_needs_a_person(self):
        p = self.project()
        p.start_stage("ingest")
        p.begin_operation("ingest", "wipe", "replace the timeline", destructive=True)
        j = self.job(p)
        self.assertEqual((j["status"], len(j["approvals"])), ("waiting", 1))
        self.assertIn("resolve-op film ingest wipe --applied yes|no", j["next"][0])

    def test_reopened_stage_does_not_keep_its_old_times(self):
        p = self.project(until="research")
        p.reopen_stage("understand", "again")
        s = self.job(p)["stages"][1]
        self.assertEqual((s["status"], s["started_at"], s["duration_s"], s["finished_at"], s["total_s"]), ("pending", None, None, None, 60))


class DamageTests(Base):
    def test_a_damaged_project_does_not_hide_the_others(self):
        good = self.project("Good")
        cases = {"cut": '{"schema_version": 1, "tit', "list": "[]", "future": '{"schema_version": 99}', "empty": "", "holes": '{"schema_version": 1}', "bytes": None, "deep": "[" * 100_000}
        for name, text in cases.items():
            p = self.project(name)
            p.state_path.write_bytes(b"\xff\xfe\x00" if text is None else text.encode())
        odd = self.project("odd")
        s = json.loads(odd.state_path.read_text(encoding="utf-8"))
        s["stages"]["ingest"]["operations"] = {"x": {"status": "started"}}        # passes validate_state
        write(odd.state_path, json.dumps(s))
        gone = self.project("gone")
        gone.state_path.unlink()
        snap = build_snapshot(self.root)
        self.assertEqual({j["slug"]: j["status"] for j in snap["jobs"]}, {**dict.fromkeys([*cases, "odd", "gone"], "damaged"), "good": "not_started"})
        j = next(j for j in snap["jobs"] if j["slug"] == "cut")
        self.assertEqual((j["next"], bool(j["reason"]), bool(j["checkpoint"])), (["python -m creator_state recover cut"], True, True))
        self.assertEqual(good.load_state()["slug"], "good")

    def test_no_projects(self):
        self.assertEqual(build_snapshot(self.root)["jobs"], [])
        (self.root / "Projects" / "notes").mkdir()
        self.assertIn("notes", build_snapshot(self.root)["notes"][0])
        self.assertIn("no folder Projects", build_snapshot(self.root / "none")["notes"][0])


class ContentTests(Base):
    def test_nothing_is_written_and_no_outside_path_or_speech_gets_out(self):
        media = write(self.root.parent / "My Footage" / "clip one.mp4", "x")
        p = Project.create(self.root / "Projects", "Film", source_media=[media])
        p.start_stage("ingest")
        p.log.event("production.warning", f'not used, {media} 1.0-2.0 s, "my private words": somebody else', "WARN", stage="ingest")
        p.log.event("production.exception", f'Traceback File "{p.dir / "x.py"}" in {media.parent}{os.sep}other.txt', "ERROR", stage="ingest")
        p.fail_stage("ingest", f"OSError: cannot open {media}")
        media.unlink()
        self.lock(self.project("Second"), dead_pid())
        write(p.dir / "costs/ledger.jsonl", '{"id": "a"}\n{"id"')
        before = picture(self.root)
        out = self.root.parent / "out" / "jobs.json"
        out.parent.mkdir()
        snap = build_snapshot(self.root)
        write_snapshot(out, snap, self.root)
        self.assertEqual(picture(self.root), before)
        text = out.read_text(encoding="utf-8")
        self.assertNotIn("private words", text)
        for secret in (str(self.root.parent), self.root.parent.as_posix(), str(self.root.parent).replace("\\", "\\\\"), "My Footage" + ("\\" if os.name == "nt" else "/")):
            self.assertNotIn(secret, text)
        j = next(j for j in snap["jobs"] if j["slug"] == "film")
        self.assertTrue(any("SOURCE_MEDIA_MISSING" in w and "clip one.mp4" in w for w in j["warnings"]))
        self.assertTrue(any("not used" in w for w in j["warnings"]))

    def test_names_of_users_and_curly_quotes(self):
        from jobs.text import clean
        p = Path("C:/x/Projects/film") if os.name == "nt" else Path("/x/Projects/film")
        for text in (r"no access to C:\Users\ana", "no access to C:/Users/ana, try again", "no access to /home/ana"):
            self.assertNotIn("ana", clean(text, p).replace("again", ""), text)
        self.assertIn("clip.mp4", clean("/home/ana/clip.mp4 is damaged", p))
        self.assertNotIn("ana", clean("/home/ana/clip.mp4 is damaged", p))
        for text in ("cut „moje riječi“ here", "cut “my words” here", "cut «mes mots» here"):
            self.assertEqual(clean(text, p), 'cut "(left out)" here')
        for text in ('Rekao je „moje riječi" jutros', 'Rekao je «moje riječi', 'Rekao je “moje riječi i još'):
            self.assertNotIn("riječi", clean(text, p), text)
        self.assertEqual(clean('a 5" screen', p), 'a 5" screen')
        self.assertIn("doesn't", clean("it doesn't fit, isn't it", p))

    def test_only_a_snapshot_is_replaced(self):
        out = self.root / "out.json"
        for text in ("CreatorStudio jobs: my own notes", '{"notes": ["CreatorStudio jobs"]}', '{"title": "CreatorStudio jobs"}', ""):
            write(out, text)
            with self.subTest(text), self.assertRaises(ValueError):
                write_snapshot(out, build_snapshot(self.root), self.root)
            self.assertEqual(out.read_text(encoding="utf-8"), text)
        out.unlink()
        for _ in range(2):                      # new, then in place of an older one
            write_snapshot(out, build_snapshot(self.root), self.root)
        with mock.patch("jobs.snapshot.open", side_effect=PermissionError, create=True), mock.patch("jobs.snapshot.time.sleep"), self.assertRaises(PermissionError):
            write_snapshot(out, build_snapshot(self.root), self.root)          # nobody can say what is in it

    def test_a_user_name_with_a_space(self):
        p = Path("D:/made/Projects/x")
        for start in ("C:\\Users\\", "C:\\\\Users\\\\", "C:/Users/", "/Users/", "/home/"):
            sep = "\\" if "\\" in start else "/"
            with self.subTest(start):
                self.assertEqual(clean(f"missing: {start}Ana Horvat{sep}Videos{sep}Family{sep}clip.mp4", p), "missing: …/clip.mp4")
                self.assertEqual(clean(f"no access to {start}Ana Horvat", p), "no access to …")
                self.assertEqual(clean(f"no access to {start}ana again", p), "no access to … again")
        self.assertEqual(clean("C:\\Users\\ana\\a.mp4 and D:\\Film Two\\b.mp4", p), "…/a.mp4 and …/b.mp4")
        for between in (", ", " ", ",", "; ", ";"):              # a list of paths, as the question about unknown recordings writes it
            for second in ("C:\\Users\\ana\\Videos\\b.mp4", "D:/Users/Ana Horvat/b.mp4"):
                with self.subTest(between + second):
                    self.assertEqual(clean(f"C:\\Users\\ana\\a.mp4{between}{second}", p), f"…/a.mp4{between}…/b.mp4")
        for name in ("C:\\Users\\Ana Özil", "\\\\nas\\Users\\ana", "/mnt/c/Users/ana"):
            self.assertEqual(clean(f"no access to {name}", p), "no access to …")

    def test_paths_in_text(self):
        project = Path("C:/studio/Projects/film") if os.name == "nt" else Path("/studio/Projects/film")
        for text, want in ((r"open D:\My Films\a b\c.mov now", "open …/c.mov now"), (r"\\server\share\x\y.mov", "…/y.mov"), ("see /home/ana/My Films/x y.mov now", "see …/x y.mov now"),
                           (f"in {project / 'qc' / 'a.json'}", "in " + str(Path("qc/a.json"))), ("https://example.com/a/b/c and 3/4 and/or", "https://example.com/a/b/c and 3/4 and/or"),
                           ("write production.json", "write production.json"), ("D:\\\\Films\\\\x.mov", "…/x.mov")):
            self.assertEqual(clean(text, project), want)
        self.assertEqual(clean("tok" + "en=abcdef123456", project), "tok" + "en=[REDACTED]")

    def test_quality_and_its_age(self):
        p = self.project(until="review_iteration")
        p.start_stage("review_iteration")
        qc = {"verdict": "fail", "issues": [{"severity": "error", "evidence": "spoken words"}, {"severity": "warning"}], "human_review": ["watch it"]}
        file = write(p.dir / "qc/review_qc.json", json.dumps(qc))
        os.utime(file, (self.clock + 1,) * 2)
        p.fail_stage("review_iteration", "QC_FAIL: the review copy did not pass quality control")
        q = self.job(p)["quality"]
        self.assertEqual(q, [{"what": "review copy", "verdict": "fail", "issues": {"error": 1, "warning": 1}, "for_a_person": 1, "file": "qc/review_qc.json", "current": True}])
        os.utime(file, (self.clock - 500,) * 2)
        self.assertFalse(self.job(p)["quality"][0]["current"])
        write(file, "{")
        self.assertEqual(self.job(p)["quality"][0]["verdict"], "unreadable")

    def test_warnings_only_from_the_newest_attempt(self):
        p = self.project()
        for text in ("old", "new"):
            p.start_stage("ingest")
            p.log.event("production.warning", text, "WARN", stage="ingest")
        self.assertEqual(self.job(p)["warnings"], ["new"])

    def test_costs_without_and_with_the_package(self):
        p = self.project()
        self.assertIsNone(self.job(p)["costs"])
        write(p.dir / "costs/ledger.jsonl", '{"id": "a"}\n{"id": "b"}\n{"id"')
        with mock.patch.dict(sys.modules, {"costs": None}):
            c = self.job(p)["costs"]
        self.assertEqual((c["entries"], c["damaged_lines"], c["summary"]), (2, 1, None))
        self.assertIn("not installed", c["reason"])
        total = {"calls": 2, "retries": 1, "estimated": {"EUR": 1.5}, "charged": {}, "unknown": []}
        fake = types.SimpleNamespace(Ledger=lambda f: types.SimpleNamespace(read=lambda: ([1, 2], ["line 3"])), summarize=lambda rows, prices: {"total": total})
        with mock.patch.dict(sys.modules, {"costs": fake}):
            c = self.job(p, prices=object())["costs"]
        self.assertEqual((c["entries"], c["damaged_lines"], c["summary"]["estimated"], c["reason"]), (2, 1, {"EUR": 1.5}, ""))

    def test_the_real_costs_package_fits(self):
        try:
            from costs import Recorder
        except ImportError:
            self.skipTest("the package costs is not on this branch")
        p = self.project()
        with Recorder(p.dir, "film").measure("research", kind="api_call", provider="acme", model="fast") as m:
            m.set(input_tokens=5)
        c = self.job(p)["costs"]
        self.assertEqual((c["entries"], c["summary"]["calls"], c["summary"]["estimated"], c["summary"]["tokens"]["input_tokens"]["known"]), (1, 1, {}, 5))
        self.assertTrue(c["summary"]["unknown"])


class FileTests(Base):
    def test_a_reader_does_not_block_the_run_lock(self):
        from jobs.files import _open
        p = self.project()
        lock = self.lock(p, os.getpid())
        with _open(lock):
            lock.unlink()               # on Windows this fails when the file is opened in the ordinary way
        self.assertFalse(lock.exists())

    def test_readers_never_make_a_write_fail(self):
        """The defect of pull request 306: on Windows a write of the state failed when a viewer had the file open."""
        p, stop, errors, reads = self.project(), threading.Event(), [], [0] * 3

        def look(i):
            while not stop.is_set():
                try:
                    json.loads(Reader().read_state(p.dir))
                    reads[i] += 1
                except Exception as exc:  # noqa: BLE001 - collected and shown
                    errors.append(repr(exc))
        viewers = [threading.Thread(target=look, args=(i,)) for i in range(3)]
        for v in viewers:
            v.start()
        try:
            for i in range(60):
                p.add_note(f"note {i}")                 # raises when the state cannot be replaced
        finally:
            stop.set()
            for v in viewers:
                v.join()
        self.assertEqual(errors, [])
        self.assertGreater(min(reads), 0)
        self.assertFalse((p.dir / Project.LOCK_FILE).exists())
        self.assertIn("note 59", (p.dir / "project_state.json").read_text(encoding="utf-8"))

    @unittest.skipUnless(os.name == "nt", "only Windows refuses to replace an open file")
    def test_the_lock_of_a_viewer_that_dies_does_not_stay(self):
        p = self.project()
        lock = p.dir / Project.LOCK_FILE
        code = "import os, sys; sys.path.insert(0, sys.argv[1]); from pathlib import Path; from jobs.files import _hold; assert _hold(Path(sys.argv[2])) is not None; os._exit(9)"
        got = subprocess.run([sys.executable, "-B", "-c", code, str(Path(__file__).resolve().parents[1]), str(lock)], capture_output=True)
        self.assertEqual((got.returncode, lock.exists()), (9, False), got.stderr)

    @unittest.skipUnless(os.name == "nt", "only Windows refuses to replace an open file")
    def test_a_writer_that_holds_the_state(self):
        p, r = self.project(), Reader()
        with mock.patch("jobs.files.STATE_LOCK_WAIT_S", 0.05):
            with util.FileLock(p.dir / Project.LOCK_FILE), mock.patch("jobs.files._open", side_effect=AssertionError("opened while it is written")):
                self.assertIn("being written", self.job(p, reader=r)["reason"])
            self.assertEqual(self.job(p, reader=r)["status"], "not_started")
            p.start_stage("ingest")
            with util.FileLock(p.dir / Project.LOCK_FILE), mock.patch.object(r, "read_state", wraps=r.read_state) as asked:
                self.assertEqual(self.job(p, reader=r)["status"], "not_started")        # what was true a moment ago
                asked.assert_called_once()
            left = write(p.dir / Project.LOCK_FILE, "pid=1")            # a crash long ago: nobody is writing
            os.utime(left, (time.time() - 500,) * 2)
            self.assertEqual(self.job(p, reader=r)["status"], "interrupted")            # also for a viewer that watched before
            self.assertEqual(self.job(p)["status"], "interrupted")
            self.assertTrue(left.exists())

    def test_results_of_the_running_stage_are_not_opened(self):
        p = self.project(until="review_iteration")
        p.start_stage("review_iteration")
        write(p.dir / "qc/review_qc.json", '{"verdict": "pass", "issues": [], "human_review": []}')
        self.assertEqual(len(self.job(p)["quality"]), 1)
        self.lock(p, os.getpid())
        self.assertEqual((self.job(p)["status"], self.job(p)["quality"]), ("running", []))

    def test_unchanged_files_are_not_opened_again(self):
        p, r = self.project(), Reader()
        self.job(p, reader=r)
        with mock.patch("jobs.files._open", side_effect=AssertionError("opened again")):
            self.assertEqual(self.job(p, reader=r)["status"], "not_started")
        p.start_stage("ingest")
        self.assertEqual(self.job(p, reader=r)["status"], "interrupted")

    def test_a_foreign_file_is_never_replaced(self):
        mine = write(self.root.parent / "notes.json", '{"mine": true}')
        with self.assertRaises(ValueError):
            write_snapshot(mine, build_snapshot(self.root), self.root)
        self.assertEqual(mine.read_text(encoding="utf-8"), '{"mine": true}')
        out = self.root.parent / "jobs.json"
        for _ in range(2):
            write_snapshot(out, build_snapshot(self.root), self.root)

    def test_snapshot_must_not_lie_among_projects(self):
        with self.assertRaises(ValueError):
            write_snapshot(self.root / "Projects" / "film" / "x.json", {}, self.root)

    def test_watch_writes_again_and_survives_a_bad_round(self):
        p, out, said = self.project(), self.root.parent / "jobs.json", []
        with mock.patch("jobs.snapshot.time.sleep", side_effect=lambda s: p.start_stage("ingest")):
            watch(out, self.root, 5, rounds=2, say=said.append)
        s = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual((s["jobs"][0]["status"], s["written_every_seconds"], said), ("interrupted", 5, []))
        watch(self.root.parent / "no" / "folder.json", self.root, 5, rounds=1, say=said.append)
        self.assertEqual(len(said), 1)

    def test_fifty_projects_are_quick(self):
        import shutil
        first = self.project("p0", until="completion")
        for i in range(1, 50):
            shutil.copytree(first.dir, first.dir.with_name(f"p{i}"))
        began = time.perf_counter()
        snap = build_snapshot(self.root)
        self.assertLess(time.perf_counter() - began, 10)
        self.assertEqual(len(snap["jobs"]), 50)


class CliTests(Base):
    def cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = main(["--root", str(self.root), *map(str, args)])
        return code, out.getvalue()

    def test_commands(self):
        self.assertEqual(self.cli("list"), (0, "there are no jobs\n"))
        self.project("Film", until="research")
        write(self.project("Broken").state_path, "{")
        code, text = self.cli("list")
        self.assertEqual(code, 0)
        self.assertIn("2 of 11 stages", text)
        self.assertIn("damaged", text)
        for slug in ("film", "broken"):
            self.assertEqual(self.cli("show", slug)[0], 0)
        self.assertEqual(json.loads(self.cli("show", "film", "--json")[1])["slug"], "film")
        self.assertEqual(self.cli("show", "../Projects/film")[0], 2)
        out = self.root.parent / "jobs.json"
        self.assertEqual(self.cli("snapshot", "--out", out), (0, "2 job(s) written\n"))
        s = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual((s["counts"]["damaged"], set(s["counts"])), (1, set(STATUSES)))
        self.assertEqual(self.cli("snapshot", "--out", out, "--watch", "0")[0], 2)
        self.assertEqual(self.cli("snapshot", "--out", self.root / "Projects/x.json")[0], 2)


if __name__ == "__main__":
    unittest.main()
