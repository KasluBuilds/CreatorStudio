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
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from creator_state.project import Project
from production import cli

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


def make_footage(folder: Path) -> Path:
    folder.mkdir(parents=True)
    speech = "+".join(f"between(t,{a},{b})" for a, b, _ in LINES)
    video = folder / "synthetic talk.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s=320x180:r=25:d={LENGTH}",
                    "-f", "lavfi", "-i", f"sine=f=220:r=48000:d={LENGTH}", "-af", f"volume='0.5*({speech})':eval=frame",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-g", "25", "-c:a", "aac", "-ac", "2",
                    str(video)], check=True, timeout=120)
    return video


def probe(path: Path) -> dict:
    raw = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_streams", "-of", "json", str(path)],
                         check=True, capture_output=True, timeout=120).stdout
    return {s["codec_type"]: s for s in json.loads(raw)["streams"]}


def digest(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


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
        for n, kind in ((0, "central_statement"), (3, "demonstration"), (5, "reveal")):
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

    def check_state(self, project):
        st = project.load_state()["stages"]
        self.assertEqual({k: v["status"] for k, v in st.items() if v["status"] != "completed"},
                         {"research": "skipped", "resolve_assembly": "skipped"})
        self.assertIn("no Resolve timeline", st["resolve_assembly"]["skip_reason"])
        self.assertTrue(all(e["resolved"] for e in project.load_state()["errors"]))
        report = (project.dir / "REPORT.md").read_text(encoding="utf-8")
        self.assertIn("no DaVinci Resolve timeline exists", report)
        self.assertIn("not reviewed by a person", report)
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

    def check_shorts(self, project):
        idx = json.loads((project.dir / "short_form/shorts.json").read_text(encoding="utf-8"))
        self.assertEqual(idx["failed"], [])
        self.assertTrue(idx["delivered"], idx["derivation"]["rejected"])
        for m in idx["delivered"]:
            v = probe(project.dir / m["file"])["video"]
            self.assertEqual((v["width"], v["height"]), (1080, 1920))


if __name__ == "__main__":
    unittest.main()
