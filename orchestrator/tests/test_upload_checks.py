"""upload_checks: generated good and damaged media with the real ffmpeg, and limits with a described file."""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from creator_state import media  # noqa: E402
from upload_checks import ConformError, check_delivery, check_folder, make_constant  # noqa: E402
from upload_checks.__main__ import main  # noqa: E402
from upload_checks.conform import choose_rate  # noqa: E402
from upload_checks.delivery import moov_first  # noqa: E402
from upload_checks.incoming import Played  # noqa: E402

TOOLS = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
LATER = lambda: 4e9                   # a clock far after the files were written


def ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True, capture_output=True)


def film(path, *, size="854x480", rate="25", seconds=2, tone="sine=440", vf="null", extra=()):
    ff("-f", "lavfi", "-i", f"testsrc2=s={size}:r={rate}:d={seconds}", "-f", "lavfi", "-i", f"{tone}:d={seconds}" if "=" in tone else f"{tone}=d={seconds}",
       "-vf", vf, "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", *extra, path)
    return path


def codes(r):
    return {p.code for p in r.problems}


class Described(media.Prober):
    """ffprobe replaced by a description, for sizes and rates nobody wants to encode in a test."""

    def __init__(self, video=None, audio=None, **fmt):
        super().__init__(path="described")
        base = {"codec_type": "video", "codec_name": "h264", "width": 1080, "height": 1920, "pix_fmt": "yuv420p",
                "r_frame_rate": "30/1", "avg_frame_rate": "30/1", "bit_rate": "8000000"}
        sound = {"codec_type": "audio", "codec_name": "aac", "sample_rate": "48000", "channels": 2}
        self.data = {"streams": ([base | (video or {})] if video is not False else []) + ([sound | (audio or {})] if audio is not False else []),
                     "format": {"format_name": "mov,mp4,m4a", "duration": "30"} | fmt}

    def probe(self, _path):
        return {"status": "ok", "data": self.data}


class Folder(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.dir = self.root / "footage"
        self.dir.mkdir()


@unittest.skipUnless(TOOLS, "ffmpeg is not installed")
class Incoming(Folder):
    def one(self, name="a.mp4", **kw):
        rep = check_folder(self.dir, now=LATER, **kw)
        return next(f for f in rep.files if f.name == name), rep

    def test_good_recording(self):
        film(self.dir / "a.mp4")
        before = {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in self.dir.iterdir()}
        r, rep = self.one()
        self.assertEqual((r.verdict, rep.verdict, r.problems), ("ok", "ok", []))
        self.assertEqual((r.facts["width"], r.facts["frame_rate"], r.facts["channels"]), (854, 25.0, 1))
        self.assertEqual(before, {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in self.dir.iterdir()})

    def test_empty_truncated_and_text(self):
        (self.dir / "a.mp4").write_bytes(b"")
        whole = film(self.root / "w.mp4").read_bytes()
        (self.dir / "cut.mp4").write_bytes(whole[:len(whole) // 2])          # the index is at the end: gone
        (self.dir / "text.mp4").write_text("not a film")
        rep = check_folder(self.dir, now=LATER)
        got = {f.name: codes(f) for f in rep.files}
        self.assertEqual(got, {"a.mp4": {"EMPTY"}, "cut.mp4": {"DAMAGED"}, "text.mp4": {"DAMAGED"}})
        self.assertEqual({p.code for p in rep.problems}, {"NO_MAIN_RECORDING"})
        self.assertNotIn(str(self.dir), json.dumps(rep.to_dict()))

    def test_damage_inside_needs_the_full_check(self):
        """The header is intact, the pictures are not: --quick must say that it did not look."""
        data = bytearray(film(self.root / "w.mp4", extra=("-movflags", "+faststart")).read_bytes())
        at = data.index(b"mdat") + 2000
        data[at:at + 30000] = b"\x55" * 30000
        (self.dir / "a.mp4").write_bytes(data)
        self.assertIn("DAMAGED", codes(self.one()[0]))
        quick, rep = self.one(decode=False)
        self.assertNotIn("DAMAGED", codes(quick))
        self.assertFalse(rep.decoded)

    def test_changing_frame_rate_and_the_copy(self):
        src = film(self.dir / "a.mp4", seconds=4, rate="30", vf="setpts='if(lt(N,60),N/30,2+(N-60)/24)/TB'", extra=("-fps_mode", "vfr"))
        r, rep = self.one()
        self.assertEqual((codes(r), rep.verdict), ({"FRAME_RATE_NOT_CONSTANT"}, "refused"))       # and not DAMAGED
        before = (src.stat().st_mtime_ns, src.read_bytes())
        for bad in (self.dir, self.dir / "sub", self.root):
            with self.assertRaises(ConformError) as e:
                make_constant(src, bad)
            self.assertEqual(e.exception.code, "SAME_FOLDER")
        c = make_constant(src, self.root / "fixed")
        self.assertLess(abs(c.duration_s - c.original_duration_s), 0.15)
        self.assertEqual(check_folder(self.root / "fixed", now=LATER).verdict, "ok")
        self.assertEqual(before, (src.stat().st_mtime_ns, src.read_bytes()))
        self.assertEqual([p.name for p in (self.root / "fixed").iterdir()], ["a.constant.mp4"])
        with self.assertRaises(ConformError) as e:
            make_constant(src, self.root / "fixed")
        self.assertEqual(e.exception.code, "EXISTS")

    def test_copy_keeps_sound_and_picture_together(self):
        """A flash and a beep at the same moment late in a recording with a changing rate."""
        src = self.dir / "a.mp4"
        ff("-f", "lavfi", "-i", "color=black:s=320x180:r=30:d=8", "-f", "lavfi", "-i", "sine=1000:d=8", "-vf",
           "setpts='if(lt(N,90),N/30,3+(N-90)/27)/TB',drawbox=c=white:t=fill:enable='between(t,6,6.5)'", "-af", "volume=0:enable='not(between(t,6,6.5))'",
           "-fps_mode", "vfr", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", src)
        c = make_constant(src, self.root / "fixed")
        log = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(c.file), "-vf", "blackdetect=d=0.2", "-af", "silencedetect=n=-40dB:d=0.2", "-f", "null", "-"],
                             capture_output=True, text=True).stderr
        dark = float(log.split("black_end:")[1].split()[0])
        quiet = float(log.split("silence_end:")[1].split()[0])
        self.assertAlmostEqual(dark, 6.0, delta=0.08)
        self.assertAlmostEqual(quiet, dark, delta=0.08)

    def test_hdr_copy(self):
        """Only that the conversion runs and marks its result; how the colours look needs a person."""
        src = film(self.dir / "a.mp4", seconds=1, vf="format=yuv420p10le,setparams=color_primaries=bt2020:color_trc=arib-std-b67:colorspace=bt2020nc:range=tv",
                   extra=("-pix_fmt", "yuv420p10le", "-color_primaries", "bt2020", "-color_trc", "arib-std-b67", "-colorspace", "bt2020nc"))
        self.assertEqual(codes(self.one()[0]), {"HDR_PICTURE"})
        make_constant(src, self.root / "sdr", sdr=True)
        make_constant(src, self.root / "hdr")
        sdr, hdr = (check_folder(self.root / x, now=LATER).files[0] for x in ("sdr", "hdr"))
        self.assertEqual((codes(sdr), sdr.facts["pixel_format"]), (set(), "yuv420p"))
        self.assertEqual((codes(hdr), hdr.facts["pixel_format"]), ({"HDR_PICTURE"}, "yuv420p10le"))
        with self.assertRaises(ConformError) as e:
            make_constant(self.root / "sdr" / "a.constant.mp4", self.root / "again", sdr=True)
        self.assertEqual(e.exception.code, "NOT_HDR")

    def test_uneven_picture_times_are_not_damage(self):
        for name, vf in (("skips.mp4", "setpts='(N+floor(N/47))/30/TB'"), ("jitter.mp4", "setpts='(N/30+0.001*mod(N*7,5))/TB'")):
            ff("-f", "lavfi", "-i", "testsrc2=s=854x480:r=30:d=6", "-f", "lavfi", "-i", "sine=440:d=6", "-vf", vf, "-fps_mode", "passthrough",
               "-enc_time_base:v", "1/90000", "-video_track_timescale", "90000", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", self.dir / name)
            with self.subTest(name):
                self.assertNotIn("DAMAGED", codes(self.one(name)[0]))

    def test_no_copy_and_no_delivery_of_a_damaged_file(self):
        """ffmpeg goes on after damage and reports success, so its messages count."""
        data = bytearray(film(self.root / "w.mp4", seconds=4, extra=("-movflags", "+faststart")).read_bytes())
        (self.dir / "cut.mp4").write_bytes(data[:len(data) // 2])
        at = data.index(b"mdat") + len(data) // 3
        data[at:at + len(data) // 4] = b"\x55" * (len(data) // 4)
        (self.dir / "[error] a.mp4").write_bytes(data)
        for f in self.dir.iterdir():
            with self.subTest(f.name):
                with self.assertRaises(ConformError) as e:
                    make_constant(f, self.root / "fixed")
                self.assertEqual(e.exception.code, "DAMAGED")
                r = check_delivery(f, "youtube", {"title": "a"})
                self.assertIn("DAMAGED", codes(r))
                self.assertNotIn(str(self.dir), str(e.exception) + json.dumps(r.to_dict(), ensure_ascii=False).replace("\\\\", "\\"))
        self.assertEqual(list((self.root / "fixed").iterdir()), [])

    def test_a_name_is_not_a_message_and_every_sound_is_copied(self):
        src = self.dir / "[error] two.mkv"
        ff("-f", "lavfi", "-i", "testsrc2=s=854x480:r=25:d=2", "-f", "lavfi", "-i", "anullsrc=d=2", "-f", "lavfi", "-i", "sine=440:d=2", "-map", "0", "-map", "1", "-map", "2",
           "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-t", "2", src)
        self.assertEqual(codes(self.one(src.name)[0]), {"SEVERAL_SOUNDS", "SOUND_SILENT"})
        make_constant(src, self.root / "fixed")
        self.assertEqual(check_folder(self.root / "fixed", now=LATER).files[0].facts["audio_streams"], 2)

    def test_a_further_sound_nobody_can_read_does_not_prevent_the_copy(self):
        """As newer phones do it: ordinary sound first, spatial sound in a format of its own second."""
        src = self.dir / "phone.mov"
        ff("-f", "lavfi", "-i", "testsrc2=s=854x480:r=25:d=2", "-f", "lavfi", "-i", "sine=440:d=2", "-map", "0", "-map", "1", "-map", "1",
           "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", src)
        data = bytearray(src.read_bytes())
        at = data.index(b"mp4a", data.rindex(b"stsd"))
        data[at:at + 4] = b"apac"
        for box in (b"esds", b"wave"):
            if 0 < (k := data.find(box, at)) < at + 200:
                data[k:k + 4] = b"free"
        src.write_bytes(data)
        self.assertEqual(codes(self.one("phone.mov")[0]), {"SEVERAL_SOUNDS"})
        c = make_constant(src, self.root / "fixed")
        self.assertEqual(len(c.left_out), 1)
        self.assertEqual(check_folder(self.root / "fixed", now=LATER).files[0].facts["audio_streams"], 1)

    def test_failed_copy_leaves_nothing_and_deletes_nothing_else(self):
        src = film(self.dir / "a.mp4")
        (self.root / "fixed").mkdir()
        (self.root / "fixed" / "a.constant.part.mp4").write_text("mine")

        def broken(argv, **kw):
            Path(argv[-1]).write_bytes(b"half")
            return subprocess.CompletedProcess(argv, 1, "", "no space")
        with self.assertRaises(ConformError):
            make_constant(src, self.root / "fixed", runner=broken)
        self.assertEqual([p.read_text() for p in (self.root / "fixed").iterdir()], ["mine"])

    def test_sound_problems(self):
        film(self.dir / "a.mp4", tone="anullsrc", extra=("-t", "2"))
        ff("-f", "lavfi", "-i", "testsrc2=s=854x480:d=2", "-c:v", "libx264", "-pix_fmt", "yuv420p", self.dir / "mute.mp4")
        ff("-f", "lavfi", "-i", "sine=440:d=2", "-ar", "12345", self.dir / "odd.wav")
        rep = check_folder(self.dir, now=LATER)
        got = {f.name: codes(f) for f in rep.files}
        self.assertEqual(got["a.mp4"], {"SOUND_SILENT"})
        self.assertIn("NO_SOUND", got["mute.mp4"])
        self.assertEqual(got["odd.wav"], {"SAMPLE_RATE_UNUSUAL"})
        self.assertEqual(rep.problems, [])

    def test_copies_other_kinds_and_leftovers(self):
        film(self.dir / "a.mp4")
        shutil.copy(self.dir / "a.mp4", self.dir / "b.mp4")
        (self.dir / "x.xyz").write_text("?")
        (self.dir / "y.mp4.part").write_text("?")
        rep = check_folder(self.dir, now=LATER)
        self.assertEqual([codes(f) for f in rep.files], [set(), {"SAME_CONTENT"}])
        self.assertEqual({x["name"] for x in rep.left_out}, {"x.xyz", "y.mp4.part"})

    def test_command(self):
        film(self.dir / "a.mp4")
        out = io.StringIO()
        self.assertEqual(main(["incoming", str(self.dir), "--json"], out), 0)
        self.assertEqual(json.loads(out.getvalue())["files"][0]["problems"][0]["code"], "JUST_CHANGED")
        self.assertEqual(main(["incoming", str(self.root / "nothing")], io.StringIO()), 2)
        out = io.StringIO()
        self.assertEqual(main(["make-constant", str(self.dir / "a.mp4"), "--out", str(self.root / "o"), "--rate", "30000/1001"], out), 0)
        self.assertIn("29.970", out.getvalue())

    def test_index_position(self):
        self.assertFalse(moov_first(film(self.dir / "a.mp4")))
        self.assertTrue(moov_first(film(self.dir / "b.mp4", extra=("-movflags", "+faststart"))))


class WithoutTools(Folder):
    def test_unavailable_is_never_ok(self):
        (self.dir / "a.mp4").write_bytes(b"x" * 100)
        r = check_folder(self.dir, prober=media.Prober(reason="missing"), now=LATER)
        self.assertEqual((r.files[0].verdict, codes(r.files[0])), ("unknown", {"NOT_CHECKED"}))
        self.assertNotEqual(r.verdict, "ok")
        self.assertEqual(check_delivery(self.dir / "a.mp4", "youtube", {"title": "T"}, prober=media.Prober(reason="missing")).verdict, "unknown")

    def test_descriptions_of_unusual_recordings(self):
        (self.dir / "a.mp4").write_bytes(b"x" * 100)
        for want, prober in (("HDR_PICTURE", Described({"color_transfer": "arib-std-b67"})), ("INTERLACED", Described({"field_order": "tt"})),
                             ("SMALL_PICTURE", Described({"width": 320, "height": 240})), ("VERY_LONG", Described(duration="20000")),
                             ("NO_LENGTH", Described(duration=None)), ("SOUND_AND_PICTURE_DIFFER", Described({"duration": "30"}, {"duration": "25"})),
                             ("FRAME_RATE_NOT_CONSTANT", Described({"avg_frame_rate": "2997/101"})), ("NO_PICTURE", Described(False))):
            with self.subTest(want):
                self.assertIn(want, codes(check_folder(self.dir, prober=prober, decode=False, now=LATER).files[0]))

    def test_still_copying(self):
        f = self.dir / "a.mp4"
        f.write_bytes(b"x" * 100)

        class Growing(Described):
            def probe(self, path):
                with open(path, "ab") as h:
                    h.write(b"more")
                return super().probe(path)
        self.assertIn("STILL_CHANGING", codes(check_folder(self.dir, prober=Growing(), decode=False, now=LATER).files[0]))

    def test_a_slow_drive_is_not_damage(self):
        (self.dir / "a.mp4").write_bytes(b"x" * 100)

        class Slow(Described):
            def probe(self, _path):
                return {"status": "failed", "error": "ffprobe timed out after 120 s"}
        self.assertEqual(codes(check_folder(self.dir, prober=Slow(), now=LATER).files[0]), {"NOT_CHECKED"})

    def test_nearest_rate(self):
        for average, want in ((29.98, "30000/1001"), (30.02, "30"), (59.9, "60000/1001"), (25.1, "25"), (13.7, "30"), (None, "30")):
            self.assertEqual(choose_rate(average), Fraction(want))


class Delivery(Folder):
    ABOUT = {"title": "Bukovače", "text": "Kako rastu #gljive"}

    def check(self, place, about=ABOUT, **kw):
        f = self.dir / "a.mp4"
        f.write_bytes(b"\0\0\0\x10ftypisom\0\0\0\0" + b"\0\0\0\x08moov" + b"\0\0\0\x08mdat")
        return check_delivery(f, place, about, prober=Described(**kw), played=Played(peak_db=-3.0))

    def test_fits_everywhere(self):
        for place in ("youtube", "shorts", "tiktok", "reels"):
            self.assertEqual((place, self.check(place).problems), (place, []))

    def test_limits(self):
        for place, want, kw in (("shorts", "TOO_LONG", {"duration": "181"}), ("reels", "TOO_SHORT", {"duration": "2"}), ("tiktok", "FRAME_RATE", {"video": {"r_frame_rate": "120/1", "avg_frame_rate": "120/1"}}),
                                ("reels", "BIT_RATE", {"video": {"bit_rate": "30000000"}}), ("shorts", "NOT_UPRIGHT", {"video": {"width": 1920, "height": 1080}}),
                                ("reels", "SOUND_CODEC", {"audio": {"codec_name": "mp3"}}), ("reels", "SAMPLE_RATE", {"audio": {"sample_rate": "96000"}}),
                                ("reels", "PICTURE_SIZE", {"video": {"width": 2160, "height": 3840}}), ("reels", "CHANNELS", {"audio": {"channels": 6}}),
                                ("reels", "PIXEL_FORMAT", {"video": {"pix_fmt": "yuv444p"}}), ("tiktok", "PICTURE_SIZE", {"video": {"width": 200, "height": 320}}),
                                ("tiktok", "PICTURE_SIZE", {"video": {"width": 2320, "height": 4120}})):
            r = self.check(place, **kw)
            self.assertIn(want, codes(r))
            self.assertEqual(r.verdict, "refused", want)
        self.assertEqual({p.level for p in self.check("youtube", video={"codec_name": "hevc"}).problems}, {"look"})     # a recommendation only
        self.assertIn("LONG_FOR_THIS_PLACE", codes(self.check("shorts", duration="61")))

    def test_texts(self):
        self.assertIn("TITLE_TOO_LONG", codes(self.check("youtube", {"title": "x" * 101})))
        self.assertIn("NO_TITLE", codes(self.check("youtube", {})))
        self.assertIn("TEXT_CHARACTER", codes(self.check("youtube", {"title": "a <b>"})))
        self.assertIn("TAGS_TOO_LONG", codes(self.check("youtube", {"title": "a", "tags": ["y" * 60] * 9})))
        self.assertIn("TOO_MANY_HASHTAGS", codes(self.check("reels", {"text": "#a " * 31})))
        self.assertIn("TEXT_TOO_LONG", codes(self.check("tiktok", {"text": "\U0001F344" * 1101})))        # two units each
        self.assertNotIn("TEXT_TOO_LONG", codes(self.check("reels", {"text": "\U0001F344" * 1101})))
        self.assertIn("CREDITS_MISSING", codes(self.check("youtube", {"title": "a", "text": "b", "credits": ["Photo: X, CC BY 4.0"]})))
        self.assertIn("CREDITS_MISSING", codes(self.check("youtube", {"title": "a", "text": "Photo: X, C 4.0 B by", "credits": "Photo: X, CC BY 4.0"})))
        self.assertEqual(codes(self.check("youtube", {"title": "a", "text": "Photo: X, CC BY 4.0", "credits": "Photo: X, CC BY 4.0"})), set())
        self.assertIn("TOO_MANY_HASHTAGS", codes(self.check("reels", {"text": "#a" * 31})))
        self.assertIn("TOO_MANY_NAMES", codes(self.check("reels", {"text": "@ana " * 21})))
        self.assertNotIn("TOO_MANY_NAMES", codes(self.check("reels", {"text": "ana@example.com " * 21})))
        for wrong in ({"title": 5}, {"title": "a", "text": ["x"]}, {"title": "a", "tags": [3]}, {"title": "a", "tags": "one"}):
            with self.assertRaises(ValueError):
                self.check("youtube", wrong)
        self.assertIn("TEXTS_NOT_CHECKED", codes(self.check("youtube", None)))

    def test_missing_file(self):
        self.assertEqual(check_delivery(self.dir / "no.mp4", "youtube").verdict, "refused")


if __name__ == "__main__":
    unittest.main()
