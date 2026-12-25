"""subject_detection with a made-up detector on generated clips. The real model is used only where CREATOR_FACE_MODEL names its file."""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from subject_detection import Detection, FaceDetector, Unavailable, follow, hints_from, look, subject_hints  # noqa: E402
from subject_detection.__main__ import main  # noqa: E402
from subject_detection.detector import SIDE, strongest  # noqa: E402
from subject_detection.look import fitted  # noqa: E402

TOOLS = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def face(x, w=0.1, y=0.4, score=0.9):
    return Detection(x, y, w, w * 1.6, score)


def white_box(picture, width, height):
    """Stands in for the model: the bright part of the picture is the "face"."""
    xs, ys = [], []
    for y in range(0, height, 8):
        row = picture[y * SIDE * 3:(y * SIDE + width) * 3:3]
        hit = [x for x in range(0, width, 4) if row[x] > 200]
        if hit:
            xs += [hit[0], hit[-1]]
            ys.append(y)
    if not xs:
        return []
    return [Detection((min(xs) + max(xs)) / 2 / width, (min(ys) + max(ys)) / 2 / height, (max(xs) - min(xs)) / width, (max(ys) - min(ys)) / height, 0.9)]


class Tracks(unittest.TestCase):
    def run_of(self, *per_picture):
        return follow([(n * 0.25, faces) for n, faces in enumerate(per_picture)], 0.25)

    def test_two_people_keep_their_numbers_while_they_move(self):
        got = self.run_of(*[[face(0.7 - n * 0.01), face(0.2 + n * 0.01)] for n in range(20)])
        self.assertEqual([(k.number, len(k.seen)) for k in got], [(1, 20), (2, 20)])
        self.assertLess(got[0].seen[0][1].x, 0.5)                       # numbered from the left

    def test_turned_away_for_a_moment_and_gone_for_long(self):
        short = self.run_of(*[[face(0.5)]] * 5, *[[]] * 4, *[[face(0.52)]] * 5)
        self.assertEqual([len(k.seen) for k in short], [10])
        long = self.run_of(*[[face(0.5)]] * 5, *[[]] * 10, *[[face(0.5)]] * 5)
        self.assertEqual([k.number for k in long], [1, 2])              # it may be somebody else

    def test_a_jump_is_another_person_and_a_flicker_is_nobody(self):
        self.assertEqual(len(self.run_of(*[[face(0.2)]] * 5, *[[face(0.8)]] * 5)), 2)
        self.assertEqual(self.run_of([face(0.5)], [face(0.5)], [], []), [])
        self.assertEqual(self.run_of(), [])

    def test_result_holds_places_and_no_features(self):
        d = self.run_of(*[[face(0.5)]] * 4)[0].to_dict()
        self.assertEqual(set(d), {"person", "start_s", "end_s", "seen", "places"})
        self.assertEqual(d["places"][0], [0.0, 0.5, 0.4, 0.1, 0.16])

    def test_overlapping_boxes_are_one_face(self):
        self.assertEqual(strongest([face(0.5, score=0.8), face(0.51, score=0.95), face(0.8)]), [face(0.51, score=0.95), face(0.8)])


class Hints(unittest.TestCase):
    def rows(self, seconds, *per_picture):
        return hints_from(follow([(10 + n * 0.25, f) for n, f in enumerate(per_picture)], 0.25), 10, 10 + seconds)

    def test_one_person_who_changes_place(self):
        got = self.rows(6, *[[face(0.2)]] * 12, *[[face(0.8)]] * 12)
        self.assertEqual([(r["start_s"], r["end_s"], r["x"], r["width"], r["estimated"]) for r in got], [(10, 13, 0.2, 0.24, True), (13, 16, 0.8, 0.24, True)])

    def test_a_face_that_is_almost_out_of_the_picture_gives_no_row(self):
        self.assertEqual(self.rows(2, *[[face(-0.03, w=0.02)]] * 8), [])

    def test_everybody_in_front_and_nobody_behind(self):
        both = self.rows(2, *[[face(0.2), face(0.8)]] * 8)
        self.assertEqual([(r["x"], r["width"]) for r in both], [(0.5, 0.84)])
        behind = self.rows(2, *[[face(0.3), face(0.9, w=0.03)]] * 8)
        self.assertEqual([r["x"] for r in behind], [0.3])

    def test_too_little_is_no_answer(self):
        self.assertEqual(self.rows(12, *[[face(0.5)]] * 12, *[[]] * 36), [])
        self.assertEqual(self.rows(3), [])

    def test_a_gap_is_bridged_only_at_the_same_place(self):
        same = self.rows(9, *[[face(0.3)]] * 12, *[[]] * 12, *[[face(0.3)]] * 12)
        self.assertEqual([(r["start_s"], r["end_s"]) for r in same], [(10, 19)])
        other = self.rows(9, *[[face(0.3)]] * 12, *[[]] * 12, *[[face(0.7)]] * 12)
        self.assertEqual([(r["start_s"], r["end_s"]) for r in other], [(10, 13), (16, 19)])

    def test_borders_stay_inside_the_picture_and_fit_short_form(self):
        from fractions import Fraction
        from short_form.framing import Hint, Piece, frame_piece
        r = self.rows(2, *[[face(0.02)]] * 8)[0]
        self.assertGreaterEqual(r["x"] - r["width"] / 2, -1e-3)
        for people, layout in (([face(0.3)], "fill"), ([face(0.15), face(0.85)], "fit")):
            r = self.rows(2, *[people] * 8)[0]
            x, w = Fraction(repr(r["x"])), Fraction(repr(r["width"]))
            got = frame_piece(Piece(0, 50, (Hint(0, 50, x, x - w / 2, x + w / 2, True),)), (1920, 1080), (1080, 1920), max_travel=Fraction(1, 5))
            self.assertEqual(got.layout, layout)


@unittest.skipUnless(TOOLS, "ffmpeg is not installed")
class Recordings(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.clip = Path(cls.tmp.name) / "a.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=black:s=640x360:r=25:d=6", "-f", "lavfi", "-i", "color=white:s=64x96:r=25:d=6", "-filter_complex",
                        "[0][1]overlay=x='if(lt(t,3),64,480)':y=100", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(cls.clip)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_places_and_times_in_a_real_file(self):
        before = self.clip.read_bytes()
        rows = subject_hints(self.clip, 0, 6, width=640, height=360, detector=white_box)
        self.assertEqual([(r["start_s"], r["end_s"]) for r in rows], [(0, 3), (3, 6)])
        self.assertAlmostEqual(rows[0]["x"], 0.15, delta=0.02)
        self.assertAlmostEqual(rows[1]["x"], 0.8, delta=0.02)
        part = subject_hints(self.clip, 4, 6, width=640, height=360, detector=white_box)
        self.assertEqual([(r["start_s"], r["end_s"]) for r in part], [(4, 6)])
        self.assertEqual(before, self.clip.read_bytes())
        self.assertEqual([p.name for p in self.clip.parent.iterdir()], ["a.mp4"])

    def test_upright_picture_uses_the_displayed_size(self):
        turned = self.clip.with_name("t.mp4")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-display_rotation", "90", "-i", str(self.clip), "-c", "copy", str(turned)], check=True)
        self.addCleanup(turned.unlink)
        seen = look(turned, 0, 2, white_box, width=360, height=640)
        self.assertEqual((seen.status, len(seen.tracks)), ("ok", 1))
        self.assertGreater(seen.tracks[0].seen[0][1].y, 0.75)               # left becomes the bottom

    def test_unreadable_and_empty(self):
        bad = self.clip.with_name("bad.mp4")
        bad.write_bytes(b"no film")
        self.addCleanup(bad.unlink)
        r = look(bad, 0, 2, white_box, width=640, height=360)
        self.assertEqual(r.status, "failed")
        self.assertNotIn(str(bad.parent), r.reason)
        self.assertEqual(look(self.clip, 50, 60, white_box, width=640, height=360).status, "failed")
        self.assertEqual(look(self.clip, 2, 1, white_box, width=640, height=360).status, "failed")
        self.assertEqual(subject_hints(bad, 0, 2, width=640, height=360, detector=white_box), [])

    def test_a_detector_that_fails_leaves_no_process(self):
        def broken(*_):
            raise RuntimeError("no memory")
        with self.assertRaises(RuntimeError):
            look(self.clip, 0, 6, broken, width=640, height=360)
        self.clip.rename(self.clip.with_name("b.mp4"))                      # Windows refuses this while ffmpeg reads the file
        self.clip.with_name("b.mp4").rename(self.clip)

    def test_a_reader_that_never_ends_is_stopped(self):
        from subject_detection import look as _             # noqa: F401 - the package's function hides the module of the same name
        module = sys.modules["subject_detection.look"]
        real = subprocess.Popen
        with unittest.mock.patch.object(module.subprocess, "Popen", lambda argv, **kw: real([sys.executable, "-c", "import time; time.sleep(60)"], **kw)):
            got = look("x.mp4", 0, 0.1, white_box, width=320, height=180, timeout_s=0.5)
        self.assertEqual((got.status, got.pictures), ("failed", 0))



class Model(unittest.TestCase):
    def test_missing_or_other_model_is_unavailable(self):
        with tempfile.TemporaryDirectory() as t:
            other = Path(t) / "m.onnx"
            other.write_bytes(b"another model")
            for f in (other, Path(t) / "none.onnx"):
                with self.assertRaises(Unavailable) as e:
                    FaceDetector(f)
                self.assertNotIn(t, str(e.exception))
            out = io.StringIO()
            self.assertEqual(main(["x.mp4", "--model", str(other)], out), 2)
            self.assertIn("unavailable", out.getvalue())

    def test_fitted(self):
        self.assertEqual((fitted(1920, 1080), fitted(1080, 1920), fitted(100, 100)), ((640, 360), (360, 640), (640, 640)))

    @unittest.skipUnless(os.environ.get("CREATOR_FACE_MODEL") and TOOLS, "set CREATOR_FACE_MODEL to the model file")
    def test_the_real_model_runs_and_sees_no_face_in_a_test_pattern(self):
        with tempfile.TemporaryDirectory() as t:
            clip = Path(t) / "a.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=25:d=2", "-pix_fmt", "yuv420p", str(clip)], check=True)
            out = io.StringIO()
            self.assertEqual(main([str(clip), "--model", os.environ["CREATOR_FACE_MODEL"], "--json"], out), 0)
            self.assertEqual((json.loads(out.getvalue())["people"], json.loads(out.getvalue())["pictures"]), ([], 8))


if __name__ == "__main__":
    unittest.main()
