"""Recordings of many kinds through the whole pipeline (T-PRD-004): real ffmpeg, generated media, every real package. The speech is a tone
that sounds exactly where the imported transcript has words. No real footage, no network, no Resolve."""
import io
import json
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from creator_state.project import Project
from production import cli

FFMPEG = shutil.which("ffmpeg") and shutil.which("ffprobe")
ORCHESTRATOR = Path(__file__).resolve().parents[1]
LINES = ((0.5, 3.0, "Danas gradimo malu kutiju za gljive."), (3.4, 6.2, "Zašto drvo? Zato što diše i dugo traje."),
         (8.6, 11.4, "Sada pogledajte kako dno sjeda na mjesto."))


def stamp(t):
    ms = round(t * 1000)
    return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"


def srt(path, lines):
    path.write_text("\n".join(f"{n}\n{stamp(a)} --> {stamp(b)}\n{t}\n" for n, (a, b, t) in enumerate(lines, 1)), encoding="utf-8")
    return path


def clip(path, lines=LINES, *, seconds=12, size="640x360", rate="25", sound=48000, channels=2, picture="testsrc2", extra=(), rotate=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    speech = "+".join(f"between(t,{a},{b})" for a, b, _ in lines) or "0"
    tone = ["-f", "lavfi", "-i", f"sine=f=220:r={sound}:d={seconds}"] if sound else []
    level = ["-af", f"volume='0.5*({speech})':eval=frame", "-c:a", "aac", "-ac", str(channels), "-ar", str(sound)] if sound else ["-an"]
    out = path if rotate is None else path.with_name("upright-" + path.name)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"{picture}=s={size}:r={rate}:d={seconds}", *tone, *level,
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-g", "25", *extra, str(out)], check=True, timeout=120)
    if rotate is not None:                      # a phone held upright: the picture is stored lying, with a note how to turn it
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-display_rotation", str(rotate), "-i", str(out), "-c", "copy", str(path)], check=True, timeout=60)
        out.unlink()
    return path


def probe(path):
    raw = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_streams", "-of", "json", str(path)],
                         check=True, capture_output=True, timeout=120).stdout
    return {s["codec_type"]: s for s in json.loads(raw)["streams"]}


@unittest.skipUnless(FFMPEG, "needs ffmpeg and ffprobe")
class Matrix(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.footage = self.root / "footage"

    def cli(self, *argv):
        out = io.StringIO()
        return cli.main(["--root", str(self.root), *argv], out=out), out.getvalue()

    def prepare(self, texts, **settings):
        """Catalogue the footage, give the transcripts and say who speaks."""
        files = {name: str(srt(self.root / (name.replace("/", "_") + ".srt"), lines)) for name, lines in texts.items()}
        sets = [f"{k}={json.dumps(v)}" for k, v in ({"transcripts": files, "language": "hr", "captions": True} | settings).items()]
        code, text = self.cli("start", str(self.footage), "--project", "m", "--title", "Matrix", "--no-run", "--set", *sets)
        self.assertEqual(code, 0, text)
        code, text = self.cli("attribute", "m", "--all", "--by", "human:tester")
        self.assertEqual(code, 0, text)
        self.project = Project(self.root / "Projects" / "m")

    def run_marked(self, *until):
        code, text = self.cli("run", "m", *until)
        if "STORY_NOT_PLANNABLE" in text:
            rows = json.loads((self.project.dir / "analysis/moments-to-mark.json").read_text(encoding="utf-8"))
            for n, r in enumerate(rows):
                r.update(kind="central_statement" if n == 0 else "reveal" if n == len(rows) - 1 else "explanation", annotator="human:tester", rationale="marked for the test")
            (self.root / "marks.json").write_text(json.dumps(rows), encoding="utf-8")
            self.assertEqual(self.cli("set", "m", f"annotations={self.root / 'marks.json'}")[0], 0)
            code, text = self.cli("run", "m", *until)
        self.assertEqual(code, 0, text + "\n".join(self.project.log.tail(15)))

    def finish(self, texts, **settings):
        before = {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in self.footage.rglob("*") if p.is_file()}
        self.prepare(texts, **settings)
        self.run_marked()
        self.assertEqual(before, {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in self.footage.rglob("*") if p.is_file()})
        return self.check(texts)

    def check(self, texts):
        """The file is what the plan says, and every sentence of the creator is in it whole and once, or named in the report."""
        read = lambda rel: json.loads((self.project.dir / rel).read_text(encoding="utf-8"))
        plan, made = read("edit_plans/plan-final.json"), probe(self.project.dir / "final_exports/long_form.mp4")
        self.assertEqual(read("qc/final_qc.json")["verdict"], "pass")
        total = next(q["expected"]["frames"] for q in plan["qc_expectations"] if q["kind"] == "total_duration_frames")
        rate = Fraction(plan["timeline"]["frame_rate"]["num"], plan["timeline"]["frame_rate"]["den"])
        v = made["video"]
        self.assertEqual((int(v["nb_read_frames"]), v["width"], v["height"], Fraction(v["avg_frame_rate"])),
                         (total, plan["timeline"]["width"], plan["timeline"]["height"], rate))
        self.assertAlmostEqual(float(made["audio"]["duration"]), float(total / rate), delta=0.08)
        report = (self.project.dir / "REPORT.md").read_text(encoding="utf-8")
        ids = {x["name"].replace("\\", "/"): x["id"] for x in read("analysis/content_map.json")["sources"]}
        fps = {x["source_id"]: x["frame_rate"]["num"] / x["frame_rate"]["den"] for x in plan["sources"]}
        for name, lines in texts.items():
            sid = ids[name]
            kept = [(x["source_in"] / fps[sid], x["source_out"] / fps[sid]) for x in plan["segments"] if x["purpose"] == "dialogue" and x["source_id"] == sid]
            for a, b, t in lines:
                n = sum(lo <= a + 0.08 and hi >= b - 0.08 for lo, hi in kept)
                self.assertTrue(n == 1 or n == 0 and t in report, f"{name}: {t!r} is in the video {n} times and the report is silent: {kept}")
        return plan, made, report

    # ------------------------------------------------------------------------------------------------------ pictures and rates
    def test_ntsc_rate_mono_low_sample_rate(self):
        clip(self.footage / "a.mp4", rate="30000/1001", sound=22050, channels=1, size="640x480")
        plan, made, _ = self.finish({"a.mp4": LINES})
        self.assertEqual((made["video"]["avg_frame_rate"], made["video"]["width"], made["video"]["height"]), ("30000/1001", 640, 480))

    def test_phone_held_upright_at_sixty_pictures(self):
        clip(self.footage / "a.mp4", rate="60", size="640x360", sound=44100, rotate=90)
        plan, made, _ = self.finish({"a.mp4": LINES}, shorts=True)
        self.assertEqual((made["video"]["width"], made["video"]["height"], made["video"]["avg_frame_rate"]), (360, 640, "60/1"))
        # This clip has no line that can open a short: the ideas are turned down and the film is delivered all the same.
        self.assertEqual(self.project.load_state()["stages"]["short_form"]["status"], "completed")
        self.assertFalse(list((self.project.dir / "short_form").rglob("*.mp4")))

    def test_two_cameras_of_different_kind(self):
        clip(self.footage / "camera/a.mp4", rate="25", size="640x360")
        other = ((0.4, 3.1, "Ovdje se vidi kutija izbliza."), (3.6, 6.4, "Rubovi su glatki, a dno ima rupe."))
        clip(self.footage / "phone/b.mp4", other, seconds=8, rate="30", size="480x480", sound=44100, channels=1)
        plan, _, _ = self.finish({"camera/a.mp4": LINES, "phone/b.mp4": other})
        self.assertEqual(len(plan["sources"]), 2)
        self.assertEqual(len({x["source_id"] for x in plan["segments"] if x["purpose"] == "dialogue"}), 2)

    # -------------------------------------------------------------------------------------------------------------- speech
    def test_one_long_pause_and_silence_at_both_ends(self):
        lines = ((4.0, 6.5, "Prvo priprema."), (15.0, 18.0, "Nakon duge stanke ide nastavak priče."))
        clip(self.footage / "a.mp4", lines, seconds=24)
        plan, made, report = self.finish({"a.mp4": lines})
        self.assertLess(float(made["video"]["duration"]), 17)                       # the quiet ends are gone
        self.assertIn("a pause of 8 s stays: timing around m2 (reveal)", report)    # a marked reveal keeps the time before it, and the creator is told

    def test_single_words_and_one_very_long_sentence(self):
        long = "Ovo je jako duga rečenica " + "koja se nastavlja i nastavlja " * 6 + "sve do kraja."
        lines = ((0.5, 1.0, "Evo."), (1.6, 2.1, "Dobro."), (2.8, 13.8, long), (14.4, 14.9, "Gotovo."))
        clip(self.footage / "a.mp4", lines, seconds=16)
        plan, _, _ = self.finish({"a.mp4": lines})
        said = " ".join(t for _, _, t in lines)
        for c in plan["captions"]:
            self.assertIn(c["text"], said)
            self.assertLessEqual(max(map(len, c["text"].split("\n"))), 60)

    def test_fast_speech_without_pauses(self):
        lines = tuple((0.4 + n * 1.1, 0.4 + (n + 1) * 1.1, f"Korak {w} ide odmah dalje.")
                      for n, w in enumerate(("prvi", "drugi", "treći", "četvrti", "peti", "šesti", "sedmi", "osmi")))
        clip(self.footage / "a.mp4", lines, seconds=10)
        self.finish({"a.mp4": lines})

    def test_two_people_and_a_moment_where_both_speak(self):
        lines = ((0.5, 3.0, "Danas gradimo malu kutiju za gljive."), (2.6, 4.6, "A zašto baš drvo?"), (5.0, 8.0, "Zato što drvo diše i dugo traje."))
        clip(self.footage / "a.mp4", lines, seconds=10)
        self.prepare({"a.mp4": lines})
        code, text = self.cli("attribute", "m", "--all", "--other", "--from", "2.6", "--to", "4.6", "--by", "human:tester")
        self.assertEqual(code, 0, text)
        code, text = self.cli("run", "m")
        self.assertEqual(code, 0, text + "\n".join(self.project.log.tail(15)))
        _, _, report = self.check({"a.mp4": (lines[0], lines[2])})
        self.assertIn("A zašto baš drvo?", report)          # somebody else's words: named, never shown as the creator's
        plan = json.loads((self.project.dir / "edit_plans/plan-final.json").read_text(encoding="utf-8"))
        self.assertNotIn("zašto baš", " ".join(c["text"] for c in plan["captions"]))

    # ------------------------------------------------------------------------------------------------------------- defects
    def test_damaged_and_mute_neighbours_do_not_stop_the_good_recording(self):
        good = clip(self.footage / "a.mp4")
        clip(self.footage / "mute.mp4", seconds=3, sound=0)
        (self.footage / "broken.mp4").write_bytes(good.read_bytes()[:20000])
        (self.footage / "empty.mp4").write_bytes(b"")
        _, _, report = self.finish({"a.mp4": LINES})
        for name in ("mute.mp4", "broken.mp4", "empty.mp4"):
            self.assertIn(name, report)

    def test_changing_frame_rate_is_a_question(self):
        clip(self.footage / "a.mp4", rate="30", extra=("-vf", "setpts='if(lt(N,180),N/30,6+(N-180)/24)/TB'", "-fps_mode", "vfr", "-t", "12"))
        code, text = self.cli("start", str(self.footage), "--project", "m")
        self.assertEqual((code, "FOOTAGE_REFUSED" in text, "make-constant" in text), (2, True, True), text)
        self.assertFalse((self.root / "Projects" / "m").exists())           # nothing was catalogued
        code, text = self.cli("start", str(self.footage), "--project", "m", "--anyway")
        self.assertEqual((code, "VARIABLE_FRAME_RATE" in text), (2, True), text)

    def test_a_main_recording_that_breaks_off_is_refused_before_anything_is_made(self):
        good = clip(self.footage / "a.mp4", extra=("-movflags", "+faststart"))
        data = good.read_bytes()
        good.write_bytes(data[:len(data) // 2])                              # the header is whole, the pictures are not
        before = good.read_bytes()
        code, text = self.cli("start", str(self.footage), "--project", "m", "--no-run")
        self.assertEqual((code, "DAMAGED" in text or "refused: a.mp4" in text), (2, True), text)
        self.assertFalse((self.root / "Projects" / "m").exists())
        self.assertEqual(good.read_bytes(), before)
        code, text = self.cli("start", str(self.footage), "--project", "m", "--no-run", "--anyway")
        self.assertEqual(code, 0, text)
        kept = json.loads((self.root / "Projects/m/analysis/footage_check.json").read_text(encoding="utf-8"))
        self.assertEqual(kept["files"][0]["verdict"], "refused")

    def test_a_folder_in_incoming_is_found_by_its_name(self):
        clip(self.root / "Incoming" / "film" / "a.mp4")
        code, text = self.cli("start", "film", "--project", "m", "--no-run", "--quick", "--set", 'dialogue_sources=["b.mp4"]')
        self.assertEqual((code, "dialogue_sources names files that are not in the footage folder: b.mp4" in text), (1, True), text)
        code, text = self.cli("start", "film", "--project", "m", "--no-run", "--quick")
        self.assertEqual(code, 0, text)
        self.assertIn("only the headers were read", "\n".join(Project(self.root / "Projects/m").log.tail(20)))
        self.assertEqual(self.cli("start", "nowhere")[0], 1)

    # -------------------------------------------------------------------------------------------------------------- a crash
    def test_a_killed_run_goes_on_and_delivers_once(self):
        clip(self.footage / "a.mp4")
        self.prepare({"a.mp4": LINES})
        self.run_marked("--until", "plan_validation")
        run = [sys.executable, "-B", "-m", "production", "--root", str(self.root), "run", "m"]
        p = subprocess.Popen(run, cwd=ORCHESTRATOR, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 90
        while p.poll() is None and self.project.load_state()["stages"]["review_iteration"]["status"] != "in_progress":
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.05)
        self.assertIsNone(p.poll(), "the run ended by itself: nothing was killed")
        p.kill()
        p.wait()
        self.assertNotEqual(self.project.load_state()["stages"]["long_form_delivery"]["status"], "completed")
        code, text = self.cli("run", "m")
        self.assertEqual(code, 0, text)
        self.check({"a.mp4": LINES})
        self.assertEqual([f.name for f in (self.project.dir / "final_exports").glob("*.mp4")], ["long_form.mp4"])
        self.assertFalse((self.project.dir / "superseded").exists())
        self.assertEqual(self.project.load_state()["stages"]["ingest"]["status"], "completed")


if __name__ == "__main__":
    unittest.main()
