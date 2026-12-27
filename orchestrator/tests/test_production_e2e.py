"""End-to-end acceptance test (T-PRD-001): real ffmpeg, generated media, every real package, from a folder of footage to a
checked long-form file and vertical shorts. The speech is a tone that sounds exactly where the imported transcript has words, so
timing, dead air and captions can be checked. No real footage, no network, no Resolve."""
import hashlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from creator_state.project import Project
from production import cli, run
from production.context import Services
from resolve_executor.fake import FakeResolve

FFMPEG = shutil.which("ffmpeg") and shutil.which("ffprobe")

# (start, end, words). 20.0-23.4 is dead air, 9.0-9.6 is a natural breath.
LINES = [(0.6, 4.4, "Danas ću pokazati kako uzgojiti bukovače u kanti."),
         (4.8, 9.0, "Zašto baš kanta? Zato što je čista, jeftina i može se koristiti opet."),
         (9.6, 14.2, "Prvo slamu namočimo u vrućoj vodi i dobro je ocijedimo."),
         (14.6, 20.0, "Onda pogledajte ovo: slažemo sloj slame pa sloj micelija."),
         (23.4, 28.2, "Mislim da je ovo najbolji način za početnike."),
         (28.6, 33.4, "Nakon dva tjedna kanta je puna gljiva i to je cijela priča.")]
LENGTH = 34


def stamp(t):
    ms = round(t * 1000)
    return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"


def make_footage(folder: Path, lines=LINES, length=LENGTH) -> Path:
    folder.mkdir(parents=True)
    speech = "+".join(f"between(t,{a},{b})" for a, b, _ in lines)
    video = folder / "synthetic talk.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s=320x180:r=25:d={length}",
                    "-f", "lavfi", "-i", f"sine=f=220:r=48000:d={length}", "-af", f"volume='0.5*({speech})':eval=frame",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-g", "25", "-c:a", "aac", "-ac", "2",
                    str(video)], check=True, timeout=120)
    return video


def probe(path: Path) -> dict:
    raw = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_streams", "-of", "json", str(path)],
                         check=True, capture_output=True, timeout=120).stdout
    return {s["codec_type"]: s for s in json.loads(raw)["streams"]}


def digest(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


class RenderingFake(FakeResolve):
    """The in-memory Resolve, except that a finished render job is a real file made by local_render from the project's plan.
    It proves the hand-over between the packages; it proves nothing about the real Resolve."""
    def __init__(self, plan_file, **kw):
        super().__init__(**kw)
        self.plan_file = plan_file

    def _write_output(self, j):
        from edit_plan import EditPlan
        from local_render import render_plan
        res = render_plan(EditPlan.from_dict(json.loads(self.plan_file.read_text(encoding="utf-8"))),
                          str(Path(j["TargetDir"]) / j["OutputFilename"]), profile="final", allowed_output_roots=[j["TargetDir"]])
        assert res.ok, res.problems


@unittest.skipUnless(FFMPEG, "needs ffmpeg and ffprobe")
class EndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.root = Path(cls.tmp.name)
        cls.video = make_footage(cls.root / "footage")
        cls.srt = cls.root / "talk.srt"
        cls.srt.write_text("\n".join(f"{n}\n{stamp(a)} --> {stamp(b)}\n{t}\n" for n, (a, b, t) in enumerate(LINES, 1)),
                           encoding="utf-8")
        cls.before = digest(cls.video)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def cli(self, *argv):
        out = io.StringIO()
        code = cli.main(["--root", str(self.root), *argv], out=out)
        return code, out.getvalue()

    def test_from_footage_to_checked_deliverables(self):
        # 1. no speech engine and no transcript: the run says exactly what is missing
        code, text = self.cli("start", str(self.video.parent), "--project", "demo", "--title", "Demo", "--set", "language=hr")
        self.assertEqual(code, 2, text)
        self.assertIn("NO_TRANSCRIPT", text)
        # 2. a transcript, but nobody has said who speaks: the words are not used as the creator's
        self.assertEqual(self.cli("set", "demo", "captions=true", "transcripts=" + json.dumps({self.video.name: str(self.srt)}))[0], 0)
        code, text = self.cli("run", "demo")
        self.assertEqual((code, "SPEAKER_UNKNOWN" in text), (2, True), text)
        # 3. a person says it; nothing in these words tells the planner what matters, so it asks and prepares the file to fill in
        self.assertEqual(self.cli("attribute", "demo", "--all", "--by", "human:tester")[0], 0)
        code, text = self.cli("run", "demo")
        self.assertEqual((code, "STORY_NOT_PLANNABLE" in text), (2, True), text)
        project = Project(self.root / "Projects" / "demo")
        rows = json.loads((project.dir / "analysis/moments-to-mark.json").read_text(encoding="utf-8"))
        self.assertEqual([r["text"] for r in rows], [t for _, _, t in LINES])
        self.assertEqual({r["annotator"].split(":")[0] for r in rows if r["kind"]}, {"model"})       # suggested, by nobody confirmed
        for r in rows:
            r["kind"] = None
        for n, kind in ((0, "central_statement"), (1, "question"), (2, "demonstration"), (5, "reveal")):
            rows[n].update(kind=kind, annotator="human:tester", rationale="marked for the test")
        marked = self.root / "moments.json"
        marked.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(self.cli("set", "demo", f"annotations={marked}")[0], 0)
        # 4. the rest runs without another question
        code, text = self.cli("run", "demo")
        self.assertEqual(code, 0, text + "\n".join(project.log.tail(25)))
        self.check_state(project)
        self.check_long_form(project)
        self.check_shorts(project)
        self.check_records(project)
        self.check_failed_quality_control(project)
        self.assertEqual(digest(self.video), self.before, "the original must never change")
        self.assertEqual(sorted(p.name for p in self.video.parent.iterdir()), [self.video.name])
        # 5. running again repeats nothing
        final = project.dir / "final_exports/long_form.mp4"
        stamp_before = final.stat().st_mtime_ns
        code, text = self.cli("run", "demo")
        self.assertEqual((code, final.stat().st_mtime_ns), (0, stamp_before), text)
        # 6. a damaged result is noticed instead of trusted
        with open(final, "ab") as f:
            f.write(b"x")
        code, text = self.cli("run", "demo")
        self.assertEqual((code, "OUTPUT_CHANGED" in text), (2, True), text)

    def test_without_marked_moments_nothing_the_creator_said_is_dropped(self):
        words = self.question_srt()
        code, text = self.cli("start", str(self.video.parent), "--project", "plain", "--title", "Plain", "--set",
                              "transcripts=" + json.dumps({self.video.name: str(words)}))
        self.assertEqual(code, 2, text)
        self.assertEqual(self.cli("attribute", "plain", "--all", "--by", "human:tester")[0], 0)
        code, text = self.cli("run", "plain", "--until", "plan_validation")
        self.assertEqual(code, 0, text)
        plan = json.loads((self.root / "Projects/plain/edit_plans/plan-v1.json").read_text(encoding="utf-8"))
        kept = [(x["source_in"] / 25, x["source_out"] / 25) for x in plan["segments"] if x["purpose"] == "dialogue"]
        for a, b, line in LINES:
            self.assertEqual(sum(lo <= a + 0.05 and hi >= b - 0.05 for lo, hi in kept), 1, (line, kept))
        self.assertLess(sum(hi - lo for lo, hi in kept), LENGTH - 2)

    def test_references_inform_and_only_an_approved_library_file_is_used(self):
        import test_reference_analysis as R
        from assets.library import AssetLibrary
        from assets.models import AssetRecord, Category, Evidence, MediaType, RightsBasis, Watermark
        from reference_analysis.record import Store
        # long enough that the edit asks for a picture (after 30 s without a visual change)
        more = ["Drugi dan provjerimo vlagu prstom.", "Ako je suho, poprskamo stijenke vodom?", "Svjetlost treba biti blaga, nikad izravno sunce.",
                "Berba počinje kada se rubovi klobuka izravnaju.", "Vrećice s ostatkom idu u kompost.", "Hvala na gledanju i sretan uzgoj svima."]
        lines = [*LINES, *((a + LENGTH, b + LENGTH, t) for (a, b, _), t in zip(LINES, more))]
        longer = make_footage(self.root / "longer", lines, 2 * LENGTH)
        words = self.root / "longer.srt"
        words.write_text("\n".join(f"{n}\n{stamp(a)} --> {stamp(b)}\n{t}\n" for n, (a, b, t) in enumerate(lines, 1)).replace("koristiti opet.", "koristiti opet?"), encoding="utf-8")
        self.assertEqual(self.cli("start", str(longer.parent), "--project", "notes", "--title", "Notes", "--no-run", "--set",
                                  "shorts=false", "transcripts=" + json.dumps({longer.name: str(words)}))[0], 0)
        self.cli("run", "notes")
        self.assertEqual(self.cli("attribute", "notes", "--all", "--by", "human:tester")[0], 0)
        code, text = self.cli("run", "notes", "--until", "creative_plan")
        self.assertEqual(code, 0, text)
        folder = self.root / "Projects/notes"
        draft, notes = folder / "edit_plans/draft-plan.json", folder / "analysis/reference_notes.md"
        before = json.loads(draft.read_text(encoding="utf-8"))
        self.assertFalse(notes.exists())
        # 1. the notes stand beside the draft and leave it as it was
        store = Store(self.root / "references")
        ref = R.reference()
        store.save(ref)
        self.assertEqual(self.cli("set", "notes", f"references={store.folder}")[0], 0)
        code, text = self.cli("run", "notes", "--until", "creative_plan")
        self.assertEqual(code, 0, text)
        self.assertEqual(json.loads(draft.read_text(encoding="utf-8"))["segments"], before["segments"])
        said = notes.read_text(encoding="utf-8")
        for part in (ref["id"], ref["url"], "In 1 measured video(s) it is 10 to 10", "Nothing here was applied"):
            self.assertIn(part, said)
        # 2. two pictures with the words the edit looks for: the one nobody approved is not used
        need = next(n for n in json.loads((folder / "edit_plans/asset_needs.json").read_text(encoding="utf-8")) if n["kind"] == "b_roll")
        library = AssetLibrary(self.root / "library")
        for name, colour, tags in (("approved", "red", need["keywords"]), ("waiting", "blue", need["keywords"]), ("said", "green", ["rubovi klobuka"]), ("unsaid", "white", ["morski pas", "kanta"])):
            picture = self.root / f"{name}.png"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color={colour}:s=640x360", "-frames:v", "1", str(picture)], check=True, timeout=60)
            library.add(AssetRecord(name, "A picture", Category.IMAGE, MediaType.IMAGE, tags=list(tags), source="site", creator="Bo", rights_basis=RightsBasis.CREATIVE_COMMONS,
                                    license_name="CC-BY-4.0", watermark_status=Watermark.CLEAR, attribution_text=f"{name} by Bo, CC BY 4.0",
                                    evidence=[Evidence("license_page", "text", strength="document")]), picture)
        for name in ("approved", "said", "unsaid"):
            library.attest(name, "Ana Kovač", "human_review", "checked")
        self.assertEqual(self.cli("set", "notes", f"asset_library={library.root}")[0], 0)
        code, text = self.cli("run", "notes")
        self.assertEqual(code, 0, text)
        plan = json.loads((folder / "edit_plans/plan-final.json").read_text(encoding="utf-8"))
        used = {Path(s["path"]).name for s in plan["sources"]}
        self.assertTrue({"approved.png", "said.png"} <= used, used)                     # "said": no need of the editor names it, but the talk does
        self.assertFalse({"waiting.png", "unsaid.png"} & used, used)
        self.assertIn("1 of 1 asset needs met; 1 more file(s) of the library offered", text)
        done = (folder / "REPORT.md").read_text(encoding="utf-8")
        self.assertIn("NOT USED: library file waiting", done)                            # the creator is told, also in the report
        self.assertIn("reopen-stage notes asset_acquisition", done)
        self.assertNotIn("library file unsaid", done)
        self.assertEqual(AssetLibrary(self.root / "library").get("waiting").state.value, "quarantined")
        self.assertTrue([s for s in plan["segments"] if s["purpose"] == "b_roll"])
        self.assertIn("approved by Bo", json.loads((folder / "final_exports/delivery.json").read_text(encoding="utf-8"))["credits_for_the_description"])
        self.assertIn("reference_notes.md", (folder / "REPORT.md").read_text(encoding="utf-8"))
        # 3. the advice of the warning works: a person approves the (made-up) file, the stage is opened again, the file is used
        from asset_hunt import catalogue
        self.assertEqual(catalogue.approve(self.root, "waiting", "Ana Kovač", "checked", watermark_checked=True), "approved")
        done = subprocess.run([sys.executable, "-B", "-m", "creator_state", "reopen-stage", str(folder), "asset_acquisition", "file approved"],
                              cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        code, text = self.cli("run", "notes", "--until", "plan_validation")
        self.assertEqual(code, 0, text)
        self.assertNotIn("NOT USED", text)
        got = {a["asset_id"] for a in json.loads((folder / "assets/asset_manifest.json").read_text(encoding="utf-8"))["assets"]}
        self.assertIn("waiting", got)

    def test_suggestions_nobody_confirmed_never_drop_speech(self):
        """The prepared file, used as it is: a program's suggestions may help to order the story, but not to leave words out."""
        words = self.question_srt()
        code, text = self.cli("start", str(self.video.parent), "--project", "trust", "--title", "Trust", "--no-run", "--set", "shorts=false",
                              "transcripts=" + json.dumps({self.video.name: str(words)}))
        self.assertEqual(code, 0, text)
        self.assertEqual(self.cli("attribute", "trust", "--all", "--by", "human:tester")[0], 0)
        project = Project(self.root / "Projects/trust")
        self.assertEqual(self.cli("run", "trust", "--until", "creative_plan")[0], 0)
        moments = project.dir / "analysis/moments-to-mark.json"
        self.assertTrue(any(r["kind"] for r in json.loads(moments.read_text(encoding="utf-8"))))
        self.assertEqual(self.cli("set", "trust", f"annotations={moments}")[0], 0)
        code, text = self.cli("run", "trust", "--until", "plan_validation")
        self.assertEqual(code, 0, text)
        plan = json.loads((project.dir / "edit_plans/plan-v1.json").read_text(encoding="utf-8"))
        kept = [(x["source_in"] / 25, x["source_out"] / 25) for x in plan["segments"] if x["purpose"] == "dialogue"]
        for a, b, t in LINES:
            self.assertEqual(sum(lo <= a + 0.05 and hi >= b - 0.05 for lo, hi in kept), 1, (t, kept))
        # what a person writes into the file is never overwritten
        rows = json.loads(moments.read_text(encoding="utf-8"))
        rows[0].update(kind="central_statement", annotator="human:tester", rationale="mine")
        moments.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(self.cli("run", "trust", "--until", "creative_plan")[0], 0)
        self.assertEqual(json.loads(moments.read_text(encoding="utf-8")), rows)

    def test_marks_that_mark_nothing_never_drop_speech(self):
        self.assertEqual(self.cli("start", str(self.video.parent), "--project", "marks", "--title", "Marks", "--set",
                                  "transcripts=" + json.dumps({self.video.name: str(self.question_srt())}))[0], 2)
        self.assertEqual(self.cli("attribute", "marks", "--all", "--by", "human:tester")[0], 0)
        row = {"source_id": "nobody.mp4", "start_s": 1, "end_s": 2, "kind": "reveal", "rationale": "x", "annotator": "human:tester",
               "confidence": 0.9}
        marks = self.root / "empty.json"
        for content, code in (([row], 2), ([{**row, "kind": None}], 0), ([], 0)):
            marks.write_text(json.dumps(content), encoding="utf-8")
            self.assertEqual(self.cli("set", "marks", f"annotations={marks}")[0], 0)
            got, text = self.cli("run", "marks", "--until", "plan_validation")
            self.assertEqual(got, code, text)
            if code:
                self.assertIn("nobody.mp4", text)
                continue
            plan = json.loads((self.root / "Projects/marks/edit_plans/plan-v1.json").read_text(encoding="utf-8"))
            kept = [(x["source_in"] / 25, x["source_out"] / 25) for x in plan["segments"] if x["purpose"] == "dialogue"]
            for a, b, line in LINES:
                self.assertTrue(any(lo <= a + 0.05 and hi >= b - 0.05 for lo, hi in kept), (content, line, kept))

    def test_unused_recordings_are_named_in_the_report(self):
        folder = self.root / "mixed"
        folder.mkdir()
        shutil.copy(self.video, folder / "talk.mp4")
        (folder / "broken.mp4").write_bytes(b"not a video")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=2", "-pix_fmt", "yuv420p",
                        str(folder / "mute.mp4")], check=True, timeout=60)
        self.assertEqual(self.cli("start", str(folder), "--project", "mixed", "--title", "Mixed", "--set", "shorts=false",
                                  "transcripts=" + json.dumps({"talk.mp4": str(self.question_srt())}))[0], 2)
        self.assertEqual(self.cli("attribute", "mixed", "--all", "--by", "human:tester")[0], 0)
        code, text = self.cli("run", "mixed")
        self.assertEqual(code, 0, text)
        report = (self.root / "Projects/mixed/REPORT.md").read_text(encoding="utf-8")
        self.assertRegex(report, r"broken\.mp4: not used in this edit, because it could not be read")
        self.assertRegex(report, r"mute\.mp4: not used in this edit, because it has no sound")
        # names that do not exist are refused instead of ignored
        self.assertEqual(self.cli("set", "mixed", "transcripts=" + json.dumps({"tlak.mp4": str(self.srt)}))[0], 0)
        code, text = self.cli("run", "mixed")
        self.assertEqual((code, "TRANSCRIPT_FOR_UNKNOWN_FILE" in text), (2, True), text)

    def test_resolve_backend_hands_over_to_the_assembler_and_back(self):
        exports = self.root / "exports"
        exports.mkdir()
        code, text = self.cli("start", str(self.video.parent), "--project", "res", "--title", "Res", "--set", "backend=resolve",
                              "resolve_project=Synthetic", f"resolve_output_dir={exports}", "shorts=false",
                              "transcripts=" + json.dumps({self.video.name: str(self.question_srt())}))
        self.assertEqual((code, "SPEAKER_UNKNOWN" in text), (2, True), text)
        self.assertEqual(self.cli("attribute", "res", "--all", "--by", "human:tester")[0], 0)
        project = Project(self.root / "Projects" / "res")
        fake = RenderingFake(project.dir / "edit_plans/plan-v1.json",
                             media_files={str(self.video): {"frames": LENGTH * 25, "fps": "25", "width": 320, "height": 180}})
        fake.projects = {"Synthetic": fake._new_project()}
        fake.current = "Synthetic"
        res = run(project, services=Services(resolve_adapter=lambda: fake))
        self.assertEqual(res.status, "completed", (res, "\n".join(project.log.tail(15))))
        (name,) = fake.projects["Synthetic"]["timelines"]
        self.assertRegex(name, r"^res long form r1-[0-9a-f]{8}$")
        (export,) = exports.iterdir()
        self.assertRegex(export.name, r"^res-r1-[0-9a-f]{8}\.mp4$")
        self.assertEqual(digest(export), digest(project.dir / "final_exports/long_form.mp4"))
        self.assertEqual(json.loads((project.dir / "qc/final_qc.json").read_text(encoding="utf-8"))["verdict"], "pass")
        self.assertEqual(project.load_state()["stages"]["resolve_assembly"]["status"], "completed")
        self.assertEqual(digest(self.video), self.before)
        # a changed plan in a project that exists by now: "create" means create when missing
        from production import config as C
        C.save(project.dir, C.ProductionConfig.from_dict({**C.load(project.dir).to_dict(), "captions": True,
                                                          "resolve_create_project": True}))
        res = run(project, services=Services(resolve_adapter=lambda: fake))
        self.assertEqual(res.status, "completed", (res, "\n".join(project.log.tail(15))))
        self.assertEqual(sum(n.startswith("res long form r1-") for n in fake.projects["Synthetic"]["timelines"]), 2)
        # another project and another folder: built anew there, the first project stays as it is
        other = self.root / "exports2"
        other.mkdir()
        C.save(project.dir, C.ProductionConfig.from_dict({**C.load(project.dir).to_dict(), "resolve_project": "Second",
                                                          "resolve_output_dir": str(other)}))
        res = run(project, services=Services(resolve_adapter=lambda: fake))
        self.assertEqual(res.status, "completed", (res, "\n".join(project.log.tail(15))))
        self.assertEqual(sum(n.startswith("res long form r1-") for n in fake.projects["Second"]["timelines"]), 1)
        self.assertEqual(sum(n.startswith("res long form r1-") for n in fake.projects["Synthetic"]["timelines"]), 2)
        self.assertEqual(len(list(other.iterdir())), 1)

    def test_an_unreachable_resolve_is_a_question_not_a_crash(self):
        from unittest import mock
        from resolve_executor.live import LiveResolveAdapter
        from resolve_executor.errors import AdapterError, FailureClass
        from production import stages
        from production.context import Context
        from production.config import ProductionConfig
        from production.errors import NeedsInput
        ctx = Context(Project.create(self.root / "Projects", "No Resolve"), ProductionConfig(), Services(), "resolve_assembly")
        with mock.patch.object(LiveResolveAdapter, "connect", side_effect=AdapterError(FailureClass.BRIDGE_UNAVAILABLE, "closed")):
            with self.assertRaises(NeedsInput) as e:
                stages._resolve_args(ctx, None, 1)
        self.assertEqual(e.exception.code, "RESOLVE_NOT_REACHABLE")

    def test_a_finished_recognition_is_not_run_again(self):
        from media_analysis.transcription import FixtureProvider, TranscriptSegment
        self.assertEqual(self.cli("start", str(self.video.parent), "--project", "asr", "--title", "Asr", "--no-run")[0], 0)
        project = Project(self.root / "Projects" / "asr")
        calls = []

        class Engine(FixtureProvider):
            def transcribe(self, request):
                calls.append(request.media.media_id)
                return [TranscriptSegment(request.media.media_id, a, b, t) for a, b, t in LINES]
        services = Services(transcriber=Engine(()))
        for _ in range(2):      # both runs stop at the question who speaks; the second one starts a second later
            res = run(project, services=services)
            self.assertEqual(res.code, "SPEAKER_UNKNOWN", res)
            time.sleep(1.1)
        self.assertEqual(len(calls), 1)
        # what makes the words doubtful is said at every use, also when the engine is gone
        saved = next((project.dir / "analysis").rglob("recognition_warnings.json"))
        key = next(iter(json.loads(saved.read_text(encoding="utf-8"))))
        saved.write_text(json.dumps({key: [{"code": "SPEECH_WITHOUT_TEXT", "at_s": 7.0}]}), encoding="utf-8")
        self.assertEqual(self.cli("attribute", "asr", "--all", "--by", "human:tester")[0], 0)
        self.assertEqual(self.cli("run", "asr", "--until", "understand")[0], 0)
        notes = "\n".join(json.loads((project.dir / "analysis/content_map.json").read_text(encoding="utf-8"))["notes"])
        self.assertIn("is a stand-in", notes)
        self.assertIn("SPEECH_WITHOUT_TEXT", notes)

    def small(self, slug, files, *steps, transcripts=None):
        """A project of short clips, taken to the plan. `files`: place -> (lines, seconds of picture). Returns (exit code, text, kept lines)."""
        folder, given = self.root / slug, {}
        for place, (lines, picture) in files.items():
            path = folder / place
            path.parent.mkdir(parents=True, exist_ok=True)
            on = "+".join(f"between(t,{a},{b})" for a, b, _ in lines)
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s=320x180:r=25:d={picture}", "-f", "lavfi", "-i", "sine=f=220:r=48000:d=12",
                            "-af", f"volume='0.5*({on})':eval=frame", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)], check=True, timeout=60)
            srt = self.root / f"{slug}-{len(given)}.srt"
            srt.write_text("\n".join(f"{n}\n{stamp(a)} --> {stamp(b)}\n{t}\n" for n, (a, b, t) in enumerate(lines, 1)), encoding="utf-8")
            given[place] = str(srt)
        given = given if transcripts is None else transcripts(given)
        self.assertEqual(self.cli("start", str(folder), "--project", slug, "--title", slug, "--no-run", "--set", "transcripts=" + json.dumps(given))[0], 0)
        for step in steps:
            code, text = self.cli(step[0], slug, *step[1:], "--by", "human:tester")
            self.assertEqual(code, 0, text)
        code, text = self.cli("run", slug, "--until", "plan_validation")
        base = self.root / "Projects" / slug
        if code:
            return code, text, None
        plan = json.loads((base / "edit_plans/plan-v1.json").read_text(encoding="utf-8"))
        content = json.loads((base / "analysis/content_map.json").read_text(encoding="utf-8"))
        kept = [s["text"] for s in content["segments"] if any(x["source_id"] == s["source_id"] and x["source_in"] / 25 <= s["start_s"] + 0.1 and x["source_out"] / 25 >= s["end_s"] - 0.1
                                                              for x in plan["segments"] if x["purpose"] == "dialogue")]
        return code, "\n".join(content["notes"]), kept

    def test_no_line_is_lost_without_being_named(self):
        """Seen in review: speech after the last picture and a last line that runs over the end vanished; somebody else's line stayed."""
        a, b, c = (0.6, 3.4, "Kako rastu bukovače?"), (4.0, 6.6, "Prvo namočimo slamu u vrućoj vodi."), (9.2, 11.6, "Na kraju kanta bude puna gljiva.")
        everything = ("attribute", "--all")
        code, notes, kept = self.small("dark", {"talk.mp4": ([a, b, c], 8)}, everything)
        self.assertEqual((code, kept), (0, [a[2], b[2]]), notes)
        self.assertIn(f'"{c[2]}": the picture ends before', notes)
        self.assertEqual(notes.count(c[2]), 1, notes)
        code, notes, kept = self.small("short", {"talk.mp4": ([a, b, c], 11.4)}, everything)
        self.assertEqual((code, kept), (0, [a[2], b[2], c[2]]), notes)
        self.assertRegex(notes, r'the last 0\.\d+ s of "Na kraju')
        code, notes, kept = self.small("over", {"talk.mp4": ([a, b, (9.2, 12.3, c[2])], 12)}, everything)
        self.assertEqual((code, kept), (0, [a[2], b[2], c[2]]), notes)
        self.assertNotIn("not used", notes)
        code, notes, kept = self.small("guest", {"talk.mp4": ([a, b, c], 12)}, everything, ("attribute", "--all", "--other", "--from", "5", "--to", "7"))
        self.assertEqual((code, kept), (0, [a[2], c[2]]), notes)
        self.assertIn(f'"{b[2]}": the statements name two different speakers', notes)
        code, notes, kept = self.small("other", {"talk.mp4": ([a, b, c], 12)}, everything, ("attribute", "--all", "--other", "--from", "3.8", "--to", "7"))
        self.assertEqual((code, kept), (0, [a[2], c[2]]), notes)
        self.assertIn(f'"{b[2]}": somebody else speaks here', notes)

    def test_a_replaced_speaker_statement_is_named(self):
        """Seen in review: --all after --other made somebody else's words the creator's and said nothing."""
        self.small("order", {"talk.mp4": ([(0.6, 3.4, "Kako rastu bukovače?")], 12)})
        state = lambda *extra: self.cli("attribute", "order", "--all", *extra, "--by", "human:tester")[1]
        self.assertNotIn("replaces", state("--other", "--from", "4", "--to", "7"))
        self.assertIn("talk.mp4 4.0-7.0 s: was somebody else, is now the creator", state())
        self.assertNotIn("replaces", state())
        text = state("--other", "--from", "3", "--to", "5")
        self.assertEqual(text.count("replaces"), 2, text)       # 3-4 and 4-5 come from different statements
        text = state()
        self.assertIn("talk.mp4 3.0-4.0 s: was somebody else, is now the creator", text)

    def test_a_removed_first_take_is_not_called_missing(self):
        from production import config, report
        from production.context import Context
        twice = "Prvo namočimo slamu u vrućoj vodi i dobro je ocijedimo."
        code, notes, kept = self.small("again", {"talk.mp4": ([(0.6, 3.4, twice), (3.8, 6.8, twice), (8.0, 11.0, "Kako onda rastu bukovače?")], 12)}, ("attribute", "--all"))
        self.assertEqual((code, len(kept)), (0, 2), notes)
        project = Project(self.root / "Projects" / "again")
        text = "\n".join(report._edit_lines(Context(project, config.load(project.dir), Services(), "completion"), project.load_state()))
        self.assertIn("first take removed", text)
        self.assertNotIn("not in the video", text)

    def test_two_recordings_with_the_same_name(self):
        one = [(0.6, 3.4, "Kako rastu bukovače?"), (4.0, 6.6, "Prvo namočimo slamu.")]
        two = [(1.0, 4.0, "Ovo je druga kamera."), (6.0, 9.0, "Ovdje govorim nešto drugo.")]
        files = {"camera/clip.mp4": (one, 12), "phone/clip.mp4": (two, 12)}
        code, text, _ = self.small("twins", files, ("attribute", "--all"), transcripts=lambda g: {"clip.mp4": g["camera/clip.mp4"]})
        self.assertEqual((code, "FILE_NAME_AMBIGUOUS" in text), (2, True), text)
        given = {"camera/clip.mp4": str(self.root / "twins-0.srt"), "phone/clip.mp4": str(self.root / "twins-1.srt")}
        self.assertEqual(self.cli("set", "twins", "transcripts=" + json.dumps(given))[0], 0)
        code, text = self.cli("run", "twins", "--until", "understand")
        self.assertEqual(code, 0, text)
        rows = json.loads((self.root / "Projects/twins/analysis/content_map.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(s["text"] for s in rows["segments"]), sorted(t for _, _, t in one + two))

    def question_srt(self):
        words = self.root / "question.srt"
        words.write_text(self.srt.read_text(encoding="utf-8").replace("koristiti opet.", "koristiti opet?"), encoding="utf-8")
        return words

    def check_state(self, project):
        st = project.load_state()["stages"]
        self.assertEqual({k: v["status"] for k, v in st.items() if v["status"] != "completed"},
                         {"research": "skipped", "resolve_assembly": "skipped"})
        self.assertIn("no Resolve timeline", st["resolve_assembly"]["skip_reason"])
        self.assertTrue(all(e["resolved"] for e in project.load_state()["errors"]))
        report = (project.dir / "REPORT.md").read_text(encoding="utf-8")
        self.assertIn("no DaVinci Resolve timeline exists", report)
        self.assertIn("not reviewed by a person", report)
        self.assertRegex(report, r"dead air reduced to .* \(synthetic talk\.mp4 0:2\d\.\d-0:2\d\.\d\)")
        self.assertIn("- [ ] The story is coherent", report)
        self.assertRegex(report, r"\*\*review_iteration\*\* \(completed, \d+ (s|min)\)")
        self.assertFalse(json.loads((project.dir / "final_exports/delivery.json").read_text(encoding="utf-8"))["resolve_timeline"])

    def check_long_form(self, project):
        plan = json.loads((project.dir / "edit_plans/plan-final.json").read_text(encoding="utf-8"))
        qc = json.loads((project.dir / "qc/final_qc.json").read_text(encoding="utf-8"))
        self.assertEqual(qc["verdict"], "pass", qc["issues"])
        total = next(q["expected"]["frames"] for q in plan["qc_expectations"] if q["kind"] == "total_duration_frames")
        s = probe(project.dir / "final_exports/long_form.mp4")
        self.assertEqual((int(s["video"]["nb_read_frames"]), s["video"]["width"], s["video"]["height"]), (total, 320, 180))
        self.assertEqual(s["video"]["avg_frame_rate"], "25/1")
        self.assertAlmostEqual(float(s["audio"]["duration"]), total / 25, delta=0.06)
        kept = [(x["source_in"] / 25, x["source_out"] / 25) for x in plan["segments"] if x["purpose"] == "dialogue"]
        for a, b, text in LINES:        # every sentence is there, whole and once
            self.assertEqual(sum(lo <= a + 0.05 and hi >= b - 0.05 for lo, hi in kept), 1, (text, kept))
        self.assertLess(total / 25, LENGTH - 2, "the dead air was not tightened")
        said = " ".join(t for _, _, t in LINES)
        self.assertTrue(plan["captions"])
        for c in plan["captions"]:
            self.assertIn(c["text"], said)

    def check_records(self, project):
        report = (project.dir / "REPORT.md").read_text(encoding="utf-8")
        for part in ("## Story", "## Cost", "no amount is known"):
            self.assertIn(part, report)
        costs = json.loads((project.dir / "costs/summary.json").read_text(encoding="utf-8"))
        self.assertEqual((costs["total"]["estimated"], costs["total"]["charged"], costs["problems"]), ({}, {}, []))
        self.assertIn("review_iteration", costs["by_stage"])
        fits = json.loads((project.dir / "final_exports/platform_checks.json").read_text(encoding="utf-8"))
        self.assertEqual([(x["platform"], x["fits"]) for x in fits], [("youtube", True)], fits)
        for x in json.loads((project.dir / "short_form/platform_checks.json").read_text(encoding="utf-8")):
            self.assertTrue(x["fits"], x)

    def check_failed_quality_control(self, project):
        """A defective render is refused with its reasons, nothing old stays in the delivery folders, and the next run recovers."""
        from unittest import mock
        from production import stages
        real = stages._render_local

        def broken(only):
            def render(ctx, plan, rel, profile):
                out = real(ctx, plan, rel, profile)
                if only in rel:
                    tmp = out.with_name("black.mp4")
                    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(out), "-vf", "drawbox=c=black:t=fill", "-af", "volume=0",
                                    "-c:v", "libx264", "-preset", "ultrafast", str(tmp)], check=True, timeout=120)
                    tmp.replace(out)
                return out
            return mock.patch.object(stages, "_render_local", render)
        final = project.dir / "final_exports/long_form.mp4"
        project.reopen_stage("long_form_delivery", "test")
        with broken("final-candidate"):
            code, text = self.cli("run", "demo")
        self.assertEqual((code, "QC_FAIL" in text, "blocker" in text), (1, True, True), text)
        self.assertFalse(final.exists())
        self.assertFalse((project.dir / "short_form/shorts.json").exists())
        with broken("review_renders/short-"):
            code, text = self.cli("run", "demo")
        self.assertEqual((code, "NO_SHORT_PASSED" in text), (1, True), text)
        self.assertEqual(list((project.dir / "short_form").rglob("*.mp4")), [], "a refused short is not a delivery")
        self.assertTrue(final.exists())
        code, text = self.cli("run", "demo")
        self.assertEqual(code, 0, text)
        self.check_shorts(project)
        self.check_long_form(project)

    def check_shorts(self, project):
        idx = json.loads((project.dir / "short_form/shorts.json").read_text(encoding="utf-8"))
        self.assertEqual(idx["failed"], [])
        self.assertTrue(idx["delivered"], idx["derivation"]["rejected"])
        for m in idx["delivered"]:
            v = probe(project.dir / m["file"])["video"]
            self.assertEqual((v["width"], v["height"]), (1080, 1920))


class FromSourcesToTheProject(unittest.TestCase):
    """The chain before the footage: collected items, one topic from several reports, a person's choice, a research package, the project's research.
    Made-up feeds and pages; everything between them is the real code. No network."""

    def test_the_whole_chain(self):
        import datetime as dt
        import test_research_package as R
        import test_topic_sources as T
        import topic_radar
        from creative_director.inputs import ResearchContext
        from production import stages
        from research_package import build
        from source_reading import Web
        from topic_sources import Store, collect
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 1. two publishers report the same thing, a third one something else, a fourth is out of order
            told = "Oyster mushroom cultivation at home doubles in Zagreb"
            pages = {"https://a.example.org/feed": T.rss(T.entry(told, R.A)), "https://b.example.org/feed": T.rss(T.entry(told + ", growers say", R.B)),
                     "https://c.example.org/feed": T.rss(T.entry("Telescope finds a quiet galaxy", "https://sky.example.org/1")), "https://d.example.org/feed": b"<html>"}
            now = [0.0]
            net = Web(T.FakeNet(pages), clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s), pdf=False)
            sources, store = [T.source(x) for x in "abcd"], Store(root / "store")
            run = collect(store, sources, web=net, now=lambda: T.NOW)
            self.assertEqual([run["sources"][x]["state"] for x in "abcd"], ["operational"] * 3 + ["unavailable"])
            # 2. one topic from both reports; one day of history gives no growth
            items = store.items()
            report = topic_radar.make_report(items, observations={i["id"]: store.observations(i["id"]) for i in items}, runs=store.runs(), sources=sources,
                                             interests=["oyster mushroom cultivation"], now=T.NOW)
            top = report["topics"][0]
            self.assertEqual((len(report["topics"]), len(top["items"]), top["independent_publishers"]), (2, 2, 1))     # nearly the same title: a copy is no second voice
            self.assertNotIn(top["state"], ("emerging", "established", "evergreen"))
            # 3. a program may not choose, a person may
            ask = (report, top["id"], "at home without equipment", "beginners", [R.SUBSTRATE, R.HEAT])
            with self.assertRaises(ValueError):
                topic_radar.choose(*ask, by="model:x")
            choice = topic_radar.choose(*ask, by="human:tester", now=T.NOW)
            # 4. the package, and a project that starts from it
            folder = root / "package"
            made = build(choice, folder, transport=R.Search(), web=R.web(dict(R.PAGES)), now=R.NOW)
            self.assertTrue(made["claims"] and made["conflicts"])
            cfg = cli._settings(["shorts=false"], cli._from_package(str(folder)))
            self.assertEqual((cfg.audience, cfg.judged_by, Path(cfg.outline)), ("beginners", "human:tester", folder.resolve() / "outline.json"))
            project = Project.create(root / "Projects", "Mushrooms")
            ctx = stages.Context(project, cfg, Services(research_transport=object(), source_web=self.fail), "research")     # nothing is searched again
            result = stages.research(ctx)
            for rel in result.outputs:
                self.assertTrue((project.dir / rel).stat().st_size, rel)
            self.assertIn("human:tester", result.summary)
            self.assertTrue(any("sources differ" in n for n in ctx.notes), ctx.notes)
            facts = ResearchContext.from_packet(ctx.read_json("research/research_packet.json"))
            self.assertTrue(facts)
            urls = {c["url"] for c in ctx.read_json("research/package.json")["claims"]}
            self.assertTrue(urls and urls <= {R.A, R.B, R.W})
            self.assertTrue(all(u in (project.dir / "research/sources.txt").read_text(encoding="utf-8") for u in urls))
            # 5. a page that was changed afterwards is noticed, and a folder without a package is a question
            page = next((folder / "research/pages").glob("*.json"))
            page.write_text(page.read_text(encoding="utf-8").replace("straw", "gold"), encoding="utf-8")
            for bad, code in ((cfg, "RESEARCH_PACKAGE_DAMAGED"), (cli._settings([f"research_package={root.as_posix()}"], cfg), "RESEARCH_PACKAGE_MISSING")):
                with self.subTest(code), self.assertRaises(stages.NeedsInput) as cm:
                    stages.research(stages.Context(project, bad, Services(), "research"))
                self.assertEqual(cm.exception.code, code)
            with self.assertRaises(stages.NeedsInput):
                cli._from_package(str(root))

    @unittest.skipUnless(FFMPEG, "needs ffmpeg and ffprobe")
    def test_a_project_started_from_a_package(self):
        import test_research_package as R
        from research_package import build
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            film, folder, other = root / "film", root / "package", root / "other"
            film.mkdir()
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=4", "-f", "lavfi", "-i", "sine=f=220:r=48000:d=4",
                            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", str(film / "talk.mp4")], check=True, timeout=60)
            srt = root / "talk.srt"
            srt.write_text(f"1\n{stamp(0.2)} --> {stamp(3.8)}\nSlamu namočimo u vrućoj vodi.\n", encoding="utf-8")
            for f, angle in ((folder, "at home"), (other, "in a cellar")):
                build(R.choice(angle=angle), f, transport=R.Search(), web=R.web(dict(R.PAGES)), now=R.NOW)

            def call(*argv):
                out = io.StringIO()
                return cli.main(["--root", str(root), *argv], out=out, services=Services(research_transport=object(), source_web=self.fail)), out.getvalue()
            start = ("start", str(film), "--project", "p", "--no-run", "--set", "transcripts=" + json.dumps({"talk.mp4": str(srt)}), "audience=neighbours")
            # a package that cannot be used is refused before anything is created
            for bad, code in ((root / "nothing", "RESEARCH_PACKAGE_MISSING"), (film, "RESEARCH_PACKAGE_MISSING")):
                self.assertEqual((call(*start, "--research", str(bad))[0], (root / "Projects").exists()), (2, False), code)
            empty = root / "empty"                                      # the search found a page, and it could not be read
            self.assertEqual(build(R.choice(), empty, transport=R.Search(), web=R.web({}), now=R.NOW)["claims"], [])
            for more in (("--research", str(empty)), (f"research_package={empty.as_posix()}", "judged_by=human:tester")):
                code, text = call(*start, *more)
                self.assertEqual((code, "RESEARCH_PACKAGE_EMPTY" in text, (root / "Projects").exists()), (2, True, False), text)
            reading = (folder / "research/reading.json").read_bytes()
            (folder / "research/reading.json").write_bytes(reading[:200])
            code, text = call(*start, "--research", str(folder))
            self.assertEqual((code, "RESEARCH_PACKAGE_DAMAGED" in text, (root / "Projects").exists()), (2, True, False), text)
            (folder / "research/reading.json").write_bytes(reading)
            # files that nothing checks are not taken: they are made again from the pages
            original = json.loads((folder / "research/research_packet.json").read_text(encoding="utf-8"))
            packet = (folder / "research/research_packet.json").read_text(encoding="utf-8")
            self.assertIn("straw and sawdust", packet)
            (folder / "research/research_packet.json").write_text(packet.replace("straw and sawdust", "gold and silver"), encoding="utf-8")
            (folder / "research/report.json").write_text("{", encoding="utf-8")
            (folder / "production_settings.json").write_text('{"research_topic": "gold"}', encoding="utf-8")
            (folder / "talking_points.md").unlink()
            self.assertEqual(call(*start, "--research", str(folder))[0], 0)
            base = root / "Projects/p"
            settings = json.loads((base / "production.json").read_text(encoding="utf-8"))
            self.assertEqual((settings["audience"], settings["research_package"], settings["research_questions"]), ("neighbours", str(folder.resolve()), [R.SUBSTRATE, R.HEAT]))
            # the same project is not started twice, and its settings stay
            code, text = call("start", str(film), "--project", "p", "--no-run", "--research", str(other))
            self.assertEqual((code, json.loads((base / "production.json").read_text(encoding="utf-8"))), (1, settings), text)

            def research():
                code, text = call("run", "p", "--until", "research")
                self.assertEqual(code, 0, text)
                return json.loads((base / "research/package.json").read_text(encoding="utf-8"))["choice"]["angle"]
            self.assertEqual(call("attribute", "p", "--all", "--by", "human:tester")[0], 0)
            self.assertEqual(research(), "at home")
            self.assertEqual(json.loads((base / "research/research_packet.json").read_text(encoding="utf-8")), original)
            self.assertIn("straw and sawdust", (base / "research/report.md").read_text(encoding="utf-8"))
            self.assertTrue((base / "research/talking_points.md").stat().st_size)
            log = lambda: "\n".join(Project(base).log.tail(200))
            taken = log().count("taken over")
            # an outline the creator edits is no other research; another package is
            outline = folder / "outline.json"
            outline.write_text(outline.read_text(encoding="utf-8") + "\n", encoding="utf-8")
            self.assertEqual(call("set", "p", "audience=friends")[0], 0)
            research()
            self.assertEqual(log().count("taken over"), taken)
            self.assertEqual(call("set", "p", f"research_package={other.as_posix()}", 'research_questions=["Something else?"]')[0], 0)
            self.assertEqual(research(), "in a cellar")
            self.assertIn("research_questions differ", log())
            self.assertEqual(call("set", "p", "research_topic=gold")[0], 0)
            research()
            self.assertIn("research_topic differs", log())


if __name__ == "__main__":
    unittest.main()
