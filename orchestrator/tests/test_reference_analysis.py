"""T-REF-001. No network: servers are played by a small class. The picture tests need ffmpeg and numpy."""
import contextlib
import importlib.util
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from assets.acquisition import TransportResponse  # noqa: E402
from reference_analysis import __main__ as cli, measure as m, record as rec, sources as src  # noqa: E402
from source_reading.web import Page, ReadError  # noqa: E402

URL = "https://tube.example.org/videos/watch/0b2f9a8e-0000-4000-8000-000000000001"
API = "https://tube.example.org/api/v1/videos/0b2f9a8e-0000-4000-8000-000000000001"


def video(**over):
    f = {"size": 1000, "resolution": {"id": 360}, "hasVideo": True, "hasAudio": True, "fileDownloadUrl": "https://tube.example.org/download/x-360.mp4", "fileUrl": "https://store.example.net/x-360.mp4"}
    big = {**f, "size": 9000, "resolution": {"id": 1080}, "fileDownloadUrl": "https://tube.example.org/download/x-1080.mp4"}
    return {"url": URL, "name": "A  title", "views": 1200, "likes": 7, "duration": 90, "publishedAt": "2025-04-29T11:00:00Z", "licence": {"id": 1, "label": "Attribution"},
            "channel": {"displayName": "Someone", "url": "https://tube.example.org/c/someone"}, "downloadEnabled": True, "files": [big, f], "streamingPlaylists": [], **over}


class FakeWeb:
    def __init__(self, pages, closed=()):
        self.pages, self.closed, self.asked = pages, closed, []

    def page(self, url, *, types=None):
        self.asked.append(url)
        if url not in self.pages:
            raise ReadError("NOT_FOUND", "status 404")
        body = self.pages[url]
        return Page(url, url, "application/json", "utf-8", body if isinstance(body, bytes) else json.dumps(body).encode())

    def _ask_robots(self, url):
        self.asked.append("robots:" + url)
        if any(c in url for c in self.closed):
            raise ReadError("ROBOTS_REFUSED", "closed")


class FakeTransport:
    def __init__(self, answers):
        self.answers, self.asked = answers, []

    def fetch(self, request):
        self.asked.append(request.url)
        status, body = self.answers.get(request.url, (404, b""))
        return TransportResponse(status, "video/mp4", len(body), request.url, iter([body]))


MEASURED = {"file": {"duration_s": 120.0, "width": 640, "height": 360, "fps": 25.0, "sound": True},
            "pace": {"cuts": 20, "cuts_per_minute": 10.0, "cuts_per_minute_first_30_s": 20.0, "cuts_per_minute_by_quarter": [20.0, 8.0, 6.0, 6.0], "shot_median_s": 5.0, "shot_p10_s": 1.0,
                     "shot_p90_s": 12.0, "longest_shot": {"start_s": 60.0, "length_s": 20.0}, "soft_changes": 4, "punch_in": 3, "punch_out": 2},
            "cut_list": [{"at_s": float(i), "kind": "cut", "score": 0.5} for i in range(1, 21)], "zooms": [], "still_share": 0.2,
            "look": {"brightness": 0.4}, "loudness": {"integrated_lufs": -14.0, "range_lu": 4.0, "true_peak_dbfs": -1.0},
            "sound": {"loud_dbfs": -14.0, "quietest_5_percent_below_loud_db": 18.0, "pauses_per_minute": 1.0, "pause_median_s": 0.4, "quiet_share": 0.01, "sudden_rises_per_minute": 20.0,
                      "cuts_with_sudden_rise": 0.6, "expected_by_chance": 0.1}}


def reference(**over):
    r = src._peertube(video(**over))
    return rec.add_measurements(r, MEASURED, {"sha256": "0" * 64, "bytes": 1000, "height": 360, "from": "https://tube.example.org/download/x-360.mp4"})


class Sources(unittest.TestCase):
    def test_identity_and_numbers_keep_their_source(self):
        r, f = src.peertube_video(FakeWeb({API: video()}), URL)
        self.assertEqual((r["title"], r["creator"], r["published"], r["licence"]["id"]), ("A title", "Someone", "2025-04-29", "CC-BY"))
        self.assertEqual([(p["metric"], p["value"], p["stated_by"]) for p in r["popularity"]], [("views", 1200, "tube.example.org"), ("likes", 7, "tube.example.org")])
        self.assertIn("this PeerTube server only", r["popularity"][0]["meaning"])
        self.assertEqual((f["height"], rec.check(r)), (360, []))

    def test_no_file_without_a_licence_or_against_the_creators_wish(self):
        for over in ({"licence": {"id": None, "label": "Unknown"}}, {"licence": {"id": 4, "label": "Attribution - Non Commercial"}}, {"licence": {}}, {"licence": {"id": 1, "label": "Attribution - Non Commercial"}}, {"licence": {"id": [1], "label": "Attribution"}}, {"downloadEnabled": False}, {"downloadEnabled": None}, {"files": []}):
            with self.subTest(over):
                r, f = src.peertube_video(FakeWeb({API: video(**over)}), URL)
                self.assertIsNone(f)
                self.assertIn("Not measured", r["limits"][0])
        with self.assertRaises(src.SourceError):
            src.download(FakeWeb({}), src._peertube(video(licence={})), {"urls": ["https://tube.example.org/x"], "size": 1, "height": 1}, Path("nowhere"))

    def test_answers_in_another_form_are_an_error_not_a_crash(self):
        for body in ([], "x", {"url": URL}, video(channel="x", account=3, licence=[1], publishedAt=5, files={"a": 1}, streamingPlaylists=[1, {"files": 3}]), video(url=None),
                     video(files=[{**video()["files"][1], "resolution": 360}, {**video()["files"][1], "fileDownloadUrl": "https://[bad"}])):
            try:
                self.assertIsNone(src.peertube_video(FakeWeb({API: body}), URL)[1])
            except src.SourceError:
                pass

        class Any(FakeWeb):
            def page(self, url, *, types=None):
                return Page(url, url, "application/json", "utf-8", json.dumps({"data": [video(url="https://[x"), 5, video(name="ok\x1b[2J")]}).encode())
        self.assertEqual([r["title"] for r in src.search_peertube(Any({}), "x")], ["ok [2J"])

    def test_missing_numbers_stay_missing(self):
        r = src._peertube(video(views=None, likes=True, duration="90"))
        self.assertEqual((r["popularity"], r["duration_s"]), ([], None))

    def test_a_video_of_another_server_and_a_wrong_address_are_refused(self):
        with self.assertRaises(src.SourceError):
            src.peertube_video(FakeWeb({API: video(url="https://other.example.org/videos/watch/1")}), URL)
        for bad in ("http://tube.example.org/w/0b2f9a8e0000", "https://www.youtube.com/watch?v=abcdefghijk", "https://tube.example.org/w/../../etc"):
            with self.assertRaises(src.SourceError):
                src.peertube_video(FakeWeb({}), bad)

    def test_download_asks_robots_and_uses_only_the_addresses_of_the_server(self):
        web = FakeWeb({API: video()})
        r, f = src.peertube_video(web, URL)
        with tempfile.TemporaryDirectory() as d:
            net = FakeTransport({"https://tube.example.org/download/x-360.mp4": (302, b""), "https://store.example.net/x-360.mp4": (200, b"\0" * 1000)})
            got = src.download(web, r, f, Path(d), transport=net)
            self.assertEqual((got["bytes"], got["from"]), (1000, "https://store.example.net/x-360.mp4"))
            self.assertIn("robots:https://store.example.net/x-360.mp4", web.asked)
            self.assertEqual([p.name for p in Path(d).iterdir()], [r["id"] + ".mp4"])
        with tempfile.TemporaryDirectory() as d:
            net = FakeTransport({})
            with self.assertRaises(src.SourceError):
                src.download(FakeWeb({}, closed=("example",)), r, f, Path(d), transport=net)
            self.assertEqual((net.asked, list(Path(d).iterdir())), ([], []))

    def test_chart_reads_places_and_counts_and_refuses_another_form(self):
        row = '<tr><td>{}</td><td>=</td><td class="text"><div><a href="video/{}.html">Song {}</a></div></td><td>{}</td><td>9</td></tr>'
        page = ("<table>" + row.format(1, "abcdefghijk", "A", "5,755,402") + row.format(2, "ABCDEFGHIJK", "B", "n/a") + "</table>").encode()
        url = "https://kworb.net/youtube/"
        got = src.chart(FakeWeb({url: page}), url)
        self.assertEqual([(r["url"], r["popularity"][1]["value"]) for r in got], [("https://www.youtube.com/watch?v=abcdefghijk", 5755402)])
        self.assertIn("last 24 hours", got[0]["popularity"][1]["meaning"])
        self.assertEqual(rec.check(got[0]), [])
        for bad in (b"<p>new design</p>",):
            with self.assertRaises(src.SourceError):
                src.chart(FakeWeb({url: bad}), url)
        with self.assertRaises(src.SourceError):
            src.chart(FakeWeb({}), "https://example.org/")

    def test_a_watched_video_gives_only_what_a_viewer_concluded(self):
        said = {"title": "How avalanches work", "author_name": "Someone", "author_url": "https://www.youtube.com/@someone"}
        web = FakeWeb({"https://www.youtube.com/oembed?format=json&url=https%3A%2F%2Fwww.youtube.com%2Fwatch%3Fv%3Dabcdefghijk": said})
        for url in ("https://www.youtube.com/watch?v=abcdefghijk", "https://youtu.be/abcdefghijk?si=x", "https://www.youtube.com/watch?t=5&v=abcdefghijk&pp=1", "https://www.youtube.com/shorts/abcdefghijk"):
            r = src.youtube_video(web, url)
            self.assertEqual((r["url"], r["creator"], r["measured"], r["popularity"]), ("https://www.youtube.com/watch?v=abcdefghijk", "Someone", None, []))
        for bad in ("https://www.youtube.com/@someone", "https://evil.example/watch?v=abcdefghijk", "https://www.youtube.com.evil.example/watch?v=abcdefghijk", "https://youtu.be/abc"):
            with self.assertRaises(src.SourceError):
                src.youtube_video(web, bad)
        self.assertEqual(rec.principles_of(r), [])
        rec.observe(r, section="creative", topic="hook", at_s=[2], text="Asks whether you would survive", by="Ana", principle="Open with a question the viewer can lose.")
        with tempfile.TemporaryDirectory() as tmp:
            store = rec.Store(Path(tmp))
            store.save(r)
            self.assertEqual(rec.guide(store.all()[0])["measured_ranges"], {})
            store.save(reference())
            g = rec.guide(store.all()[0], tags=["hook"])
        mine = next(e for p in g["principles"] for e in p["examples"] if e["reference"] == r["id"])
        self.assertEqual(mine["because"], "Seen by Ana at 2 s.")
        self.assertIn("Open with a question the viewer can lose.", [e["text"] for p in g["principles"] for e in p["examples"]])

    def test_youtube_identity(self):
        web = FakeWeb({"https://www.youtube.com/oembed?format=json&url=https%3A%2F%2Fwww.youtube.com%2Fwatch%3Fv%3Dabcdefghijk": {"title": "T", "author_name": "C", "author_url": "https://www.youtube.com/@c"}})
        r = src.youtube_identity(web, src._base("https://www.youtube.com/watch?v=abcdefghijk", "YouTube"))
        self.assertEqual((r["title"], r["creator"]), ("T", "C"))


class Records(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = rec.Store(Path(tmp.name))

    def test_the_example_is_not_the_extreme_one(self):
        made = []
        for k, rate in enumerate((2.0, 7.0, 34.0)):
            r = rec.add_measurements(src._peertube(video(url=URL.replace("0b2f", f"0b{k}f"))), {**MEASURED, "pace": {**MEASURED["pace"], "cuts_per_minute": rate, "shot_median_s": 60 / rate}}, {"sha256": "0" * 64, "bytes": 1, "height": 360, "from": URL})
            made.append({**r, "id": f"ref-{k:012x}"})
        first = next(p for p in rec.guide(made)["principles"] if p["tags"] == ["pacing", "cuts"])["examples"][0]
        self.assertEqual(first["reference"], "ref-000000000001")

    def test_a_record_of_another_shape_is_left_out_and_named(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = rec.Store(Path(tmp))
            good = store.save(reference())
            whole = json.loads(good.read_text(encoding="utf-8"))
            n = 0
            for key in whole:
                for value in (None, 5, "text", ["text"], [None], {"a": 1}):
                    (Path(tmp) / f"ref-{n:012x}.json").write_text(json.dumps({**whole, "id": f"ref-{n:012x}", key: value}), encoding="utf-8")
                    n += 1
                (Path(tmp) / f"ref-{n:012x}.json").write_text(json.dumps({k: v for k, v in whole.items() if k != key}), encoding="utf-8")
                n += 1
            for value in (None, 7, ["x"]):
                changed = json.loads(json.dumps(whole))
                changed["principles"][0]["tags"] = ["pacing", value]
                (Path(tmp) / f"ref-{n:012x}.json").write_text(json.dumps({**changed, "id": f"ref-{n:012x}"}), encoding="utf-8")
                n += 1
            records, bad = store.all()                                              # no exception
            self.assertGreater(len(bad), n // 2)
            self.assertIn(whole["id"], [r["id"] for r in records])
            self.assertTrue(rec.guide(records)["principles"])

    def test_every_conclusion_rests_on_findings_of_the_record(self):
        r = reference()
        rec.observe(r, section="visuals", topic="captions", at_s=[10, 50], text="A bar with three words", by="viewer", principle="Put the key phrase on screen while it is said.")
        ids = {f["id"] for f in r["findings"]} | {o["id"] for o in r["observations"]}
        got = rec.principles_of(r)
        self.assertGreaterEqual(len(got), 8)
        for p in got:
            self.assertTrue(p["rests_on"] and set(p["rests_on"]) <= ids and p["basis"] == "interpreted", p)
            self.assertNotIn(r["title"], p["text"])
            self.assertNotIn(r["creator"], p["text"])

    def test_nothing_is_concluded_without_a_measurement(self):
        r = src._peertube(video())
        self.assertEqual(rec.principles_of(r), [])
        self.assertIn("not measured", rec.unknown(r)[0])

    def test_unseen_things_are_listed_as_unknown(self):
        r = reference()
        self.assertIn("audio: background music", rec.unknown(r))
        rec.observe(r, section="audio", topic="background music", at_s=[1], text="none heard", by="viewer")
        self.assertNotIn("audio: background music", rec.unknown(r))

    def test_checks(self):
        def broken(change):
            r = reference()
            change(r)
            return rec.check(r)
        self.assertEqual(rec.check(reference()), [])
        for change in (lambda r: r["licence"].update(id=None), lambda r: r["popularity"][0].pop("stated_by"), lambda r: r["popularity"][0].update(value="many"),
                       lambda r: r.update(url="http://x"), lambda r: r["topic"].update(why="It is trending now"), lambda r: r.update(measured=None),
                       lambda r: r["findings"][0].update(basis="interpreted"), lambda r: r["identified_assets"].append({"kind": "image", "reusable_from_reference": True})):
            self.assertTrue(broken(change))
        self.assertTrue(rec.check([]) and rec.check({}))

    def test_observations_and_assets_need_time_viewer_and_known_topics(self):
        r = reference()
        for bad in (dict(topic="nonsense"), dict(at_s=[]), dict(at_s=[500]), dict(at_s=[float("nan")]), dict(by=" "), dict(text="")):
            with self.assertRaises(rec.RecordError):
                rec.observe(r, **{**dict(section="visuals", topic="captions", at_s=[1], text="x", by="v"), **bad})
        for bad in (dict(kind="film"), dict(words=[]), dict(at_s=500), dict(by=""), dict(known_as="Song X")):
            with self.assertRaises(rec.RecordError):
                rec.identify_asset(r, **{**dict(kind="music", what="calm piano", at_s=1, words=["piano"], by="v"), **bad})
        rec.identify_asset(r, kind="music", what="calm piano", at_s=1, words=["piano"], by="v", known_as="Song X", known_basis="named in the credits")
        self.assertIs(r["identified_assets"][0]["reusable_from_reference"], False)

    def test_reading_a_reference_again_loses_nothing(self):
        first = reference()
        rec.observe(first, section="visuals", topic="captions", at_s=[1], text="bar", by="viewer")
        rec.identify_asset(first, kind="sfx", what="whoosh", at_s=2, words=["whoosh"], by="viewer")
        first["topic"] = {"topic": "x"}
        self.store.add(first)
        again = src._peertube(video(views=1500, licence={"id": None, "label": "Unknown"}))
        again.update(retrieved="2030-01-01T00:00:00+00:00", limits=["Not measured: the licence changed."])
        for p in again["popularity"]:
            p["retrieved"] = again["retrieved"]
        got = self.store.load(self.store.add(again)["id"])
        self.assertEqual((len(got["observations"]), len(got["identified_assets"]), got["topic"]), (1, 1, {"topic": "x"}))
        self.assertEqual([p["value"] for p in got["popularity"] if p["metric"] == "views"], [1200, 1500])
        self.assertEqual((got["findings"], got["licence"]["id"]), (first["findings"], "CC-BY"))
        self.assertIn("under the licence stated then", got["limits"][-1])

    def test_store_keeps_good_records_and_names_damaged_ones(self):
        r = reference()
        path = self.store.save(r)
        self.assertEqual(self.store.load(r["id"])["principles"], rec.principles_of(r))
        (path.parent / "ref-000000000000.json").write_text("{", encoding="utf-8")
        good, bad = self.store.all()
        self.assertEqual((len(good), len(bad)), (1, 1))
        for wrong in ("../x", "ref-zz"):
            with self.assertRaises(rec.RecordError):
                self.store.load(wrong)
        with self.assertRaises(rec.RecordError):
            self.store.save({**r, "url": "ftp://x"})

    def test_guide_counts_references_and_filters_by_tag(self):
        a, b = reference(), reference(url=URL[:-1] + "2", name="Linux tips")
        g = rec.guide([a, b], tags=["zoom"])
        self.assertEqual([len(set(p["references"])) for p in g["principles"]], [2])
        self.assertTrue(all("zoom" in p["tags"] for p in g["principles"]))
        self.assertEqual(g["measured_ranges"]["cuts_per_minute"], {"from": 10.0, "median": 10.0, "to": 10.0, "references": 2})
        self.assertIn("not that this made them popular", g["caution"])
        self.assertEqual(rec.guide([])["principles"], [])
        self.assertEqual({p["examples"][0]["reference"] for p in rec.guide([a, b], words="linux")["principles"]}, {b["id"]})


@unittest.skipUnless(shutil.which("ffmpeg") and importlib.util.find_spec("numpy"), "needs ffmpeg and numpy")
class Measuring(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        d = Path(cls.tmp.name)
        cls.d = d
        run = lambda *a: subprocess.run(["ffmpeg", "-y", "-v", "error", *a], check=True)  # noqa: E731
        run("-f", "lavfi", "-i", "mandelbrot=s=640x360:r=25:end_scale=0.3", "-frames:v", "1", str(d / "a.png"))
        run("-f", "lavfi", "-i", "testsrc2=s=640x360", "-frames:v", "1", str(d / "b.png"))
        still = lambda f, t: ["-loop", "1", "-r", "25", "-t", str(t), "-i", str(d / f)]   # noqa: E731
        # 0 a | 4 cut to b | 8 b closer | 12 cut to a, growing towards a corner | 20 dissolve of 1 s to b | 27 end
        graph = ("[0]setsar=1[a];[1]setsar=1[b];[2]crop=iw/1.3:ih/1.3,scale=640:360,setsar=1[c];[3]scale=2560:-1,zoompan=z='1+0.025*on/25':d=200:s=640x360:fps=25,setsar=1[z];"
                 "[a][b][c][z]concat=n=4:v=1,settb=1/25[m];[4]setsar=1,settb=1/25[e];[m][e]xfade=duration=1:offset=19[v]")
        run(*still("a.png", 4), *still("b.png", 4), *still("b.png", 4), "-i", str(d / "a.png"), *still("b.png", 8), "-f", "lavfi", "-i",
            "aevalsrc='0.5*sin(880*PI*t)*lt(mod(t,4),3)':d=27", "-filter_complex", graph, "-map", "[v]", "-map", "5", "-pix_fmt", "yuv420p", "-shortest", str(d / "v.mp4"))
        cls.got = m.measure(d / "v.mp4")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_cuts_punch_in_and_dissolve_are_found_where_they_are(self):
        got = [(c["kind"], c["at_s"]) for c in self.got["cut_list"]]
        self.assertEqual([k for k, _ in got], ["cut", "punch-in", "cut", "soft"], got)
        for (_, at), true in zip(got, (4, 8, 12, 19.5)):
            self.assertAlmostEqual(at, true, delta=1.0 if true == 19.5 else 0.1)

    def test_a_slow_zoom_towards_a_corner_is_found_and_nothing_else(self):
        z = self.got["zooms"]
        self.assertEqual([x["kind"] for x in z], ["zoom in"], z)
        self.assertTrue(12 <= z[0]["start_s"] <= 14 and 17 <= z[0]["end_s"] <= 20.5, z)

    def test_sound(self):
        s = self.got["sound"]
        self.assertAlmostEqual(s["pause_median_s"], 1.0, delta=0.1)
        self.assertAlmostEqual(s["quiet_share"], 0.24, delta=0.04)
        self.assertLess(self.got["loudness"]["integrated_lufs"], -5)

    def test_a_file_that_would_grow_without_limit_is_refused(self):
        two = self.d / "two.mp4"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=s=64x36:r=1:d=2", "-vf", "setpts=N*3600/TB", "-fps_mode", "passthrough", str(two)], check=True)
        with self.assertRaisesRegex(m.MeasureError, "minutes"):
            m.measure(two)
        self.assertLessEqual(len(m.frames(two)), m.MAX_S * m.FPS + 1)      # also when the length in the file is a lie
        old, m.TIMEOUT_S = m.TIMEOUT_S, 0.001
        try:
            with self.assertRaisesRegex(m.MeasureError, "needed more"):
                m.scene_changes(self.d / "v.mp4")
        finally:
            m.TIMEOUT_S = old

    def test_a_silent_sound_track_gives_no_advice_about_sound(self):
        quiet = self.d / "quiet.mp4"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(self.d / "v.mp4"), "-t", "6", "-af", "volume=0", str(quiet)], check=True)
        got = m.measure(quiet)
        self.assertEqual((got["sound"], got["loudness"]), (None, None))

    def test_not_a_video(self):
        bad = self.d / "bad.mp4"
        bad.write_bytes(b"hello")
        with self.assertRaises(m.MeasureError):
            m.measure(bad)

    def test_the_file_is_deleted_after_measuring_and_a_failure_leaves_no_record(self):
        body = (self.d / "v.mp4").read_bytes()
        web = FakeWeb({API: video(files=[{**video()["files"][1], "size": len(body)}])})
        store = self.d / "store"
        net = FakeTransport({"https://tube.example.org/download/x-360.mp4": (200, body)})
        old = cli.Web, src.HttpsTransport
        cli.Web, src.HttpsTransport = (lambda **k: web), (lambda *a, **k: net)
        try:
            with contextlib.redirect_stdout(io.TextIOWrapper(io.BytesIO(), encoding="utf-8")):
                self.assertEqual(cli.main(["--store", str(store), "add", URL, "--topic", "test"]), 0)
                self.assertEqual(list((store / "files").iterdir()), [])
                self.assertEqual(len(rec.Store(store).all()[0]), 1)
                net.answers = {"https://tube.example.org/download/x-360.mp4": (200, b"no video" * 10)}
                with contextlib.redirect_stderr(io.StringIO()) as err:
                    self.assertEqual(cli.main(["--store", str(self.d / "other"), "add", URL]), 1)
                self.assertIn("NOT DONE", err.getvalue())
                self.assertEqual(rec.Store(self.d / "other").all(), ([], []))
                self.assertEqual(list((self.d / "other" / "files").iterdir()), [])
        finally:
            cli.Web, src.HttpsTransport = old


if __name__ == "__main__":
    unittest.main()
