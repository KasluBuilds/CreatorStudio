"""Tests for asset_sources (T-AST-005). Synthetic API answers, no network (sockets are blocked), tiny made-up media.

Run from orchestrator/:  python -B -I -m unittest discover -s tests -p test_asset_sources.py
Pictures are drawn with the real ffmpeg when it is installed; everything else runs without it.
"""
import contextlib
import hashlib
import io
import json
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import zlib
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import asset_sources
from asset_sources import AssetSourceError, HttpsTransport, WikimediaCommonsProvider, manifest_to_sources, resolve_needs
from asset_sources import __main__ as cli
from asset_sources import commons, fontmetrics, graphics
from asset_sources.probe import probe
from asset_sources.resolver import _parse_need, match, name_problem, private_words, search_words
from assets import (AssetLibrary, AssetRecord, AssetRequest, Category, Evidence, MediaType, RightsBasis, State,
                    TransportRequest, TransportResponse, UseContext, Watermark)
from assets.acquisition import classify
from edit_plan import Rate, SourceEntry

TODAY = "2026-12-24"
HAS_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
BY4 = {"LicenseShortName": "CC BY 4.0", "LicenseUrl": "https://creativecommons.org/licenses/by/4.0", "License": "cc-by-4.0"}


def setUpModule():
    def refuse(*a, **k):
        raise AssertionError("a test tried to use the network")
    for name in ("connect", "connect_ex"):
        p = mock.patch.object(socket.socket, name, refuse)
        p.start()
        unittest.addModuleCleanup(p.stop)
    p = mock.patch.object(socket, "getaddrinfo", refuse)
    p.start()
    unittest.addModuleCleanup(p.stop)


def png(w=4, h=4, rows=None, bpp=3):
    """A real PNG in the same plain layout that graphics.py asks ffmpeg for."""
    rows = rows or [bytes([30, 60, 90, 255][:bpp]) * w] * h
    chunk = lambda k, b: struct.pack(">L", len(b)) + k + b + struct.pack(">L", zlib.crc32(k + b))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">LLBBBBB", w, h, 8, 6 if bpp == 4 else 2, 0, 0, 0)) \
        + chunk(b"IDAT", zlib.compress(b"".join(b"\0" + r for r in rows))) + chunk(b"IEND", b"")


def page(pageid=11, index=1, title="File:Oyster mushroom.png", mime="image/png", meta=None, body=png(), **info):
    meta = {**BY4, "Artist": '<a href="//x.test/u">Ana <b>K&amp;M</b></a>'} if meta is None else meta
    base = {"url": f"https://upload.wikimedia.org/wikipedia/commons/a/ab/{pageid}.png", "mime": mime, "size": len(body),
            "descriptionurl": f"https://commons.wikimedia.org/wiki/File:{pageid}.png", "width": 2000, "height": 1500,
            "sha1": hashlib.sha1(body).hexdigest(), "extmetadata": {k: {"value": v} for k, v in meta.items()}}
    return {"pageid": pageid, "ns": 6, "title": title, "index": index, "imageinfo": [{**base, **info}]}


def answer(*pages):
    return json.dumps({"batchcomplete": True, "query": {"pages": list(pages)}}).encode()


def parse(*pages, media=MediaType.IMAGE):
    return commons.parse_search_response(answer(*pages), media, Category.IMAGE)


class FakeTransport:
    def __init__(self, api=b"{}", files=None):
        self.api, self.files, self.urls = api, files or {}, []

    def fetch(self, request):
        self.urls.append(request.url)
        if request.url.startswith("https://commons.wikimedia.org/w/api.php?"):
            return TransportResponse(200, "application/json", len(self.api), request.url, [self.api])
        if request.url.startswith("https://creativecommons.org/"):
            return TransportResponse(200, "text/html", None, request.url, [b"<html>synthetic licence</html>"])
        body = self.files.get(request.url)
        return TransportResponse(404) if body is None else TransportResponse(200, "image/png", len(body), request.url, [body])


class CommonsTests(unittest.TestCase):
    def test_request_has_only_plain_words(self):
        r = AssetRequest(project="secret-project", description="about Ana", keywords=[
            "Pleurotus ostreatus", "ana@example.test C:\\Users\\ana", "insource:/x/ -bad 0912345678"])
        url = commons.build_search_url(r, MediaType.IMAGE, 500)
        self.assertTrue(url.startswith("https://commons.wikimedia.org/w/api.php?"))
        self.assertEqual(commons.search_terms(r), "Pleurotus ostreatus bad")
        for leak in ("secret", "Ana", "ana", "Users", "0912"):
            self.assertNotIn(leak, url)
        self.assertIn("gsrlimit=25", url)
        self.assertIn("filetype%3Abitmap", url)
        with self.assertRaises(asset_sources.commons.ProviderError):
            commons.build_search_url(AssetRequest(keywords=["@@@"]), MediaType.IMAGE, 5)

    def test_good_entry_keeps_every_supplied_fact(self):
        (c,), details, problems = parse(page())
        self.assertEqual(problems, [])
        self.assertEqual((c.creator, c.claimed_license_name, c.title), ("Ana K&M", "CC-BY-4.0", "Oyster mushroom.png"))
        self.assertEqual(c.license_text_url, "https://creativecommons.org/licenses/by/4.0/")
        self.assertEqual(c.source_url, "https://commons.wikimedia.org/wiki/File:11.png")
        for part in ("Oyster mushroom", "Ana K&M", "CC BY 4.0", c.license_text_url, c.source_url):
            self.assertIn(part, c.claimed_attribution_text)
        d = details["11"]
        self.assertEqual((d["sha1"], d["mime"], d["size"], d["licence_url"]),
                         (hashlib.sha1(png()).hexdigest(), "image/png", len(png()), BY4["LicenseUrl"]))
        self.assertEqual(c.expected_sha256, "")
        self.assertEqual(classify(c, UseContext(), TODAY).outcome, "acquire")

    def test_unclear_or_non_free_licences_are_never_usable(self):
        cases = {
            "missing": {}, "no url": {"LicenseShortName": "CC BY 4.0"}, "no name": {"LicenseUrl": BY4["LicenseUrl"]},
            "conflict": {**BY4, "LicenseUrl": "https://creativecommons.org/licenses/by-sa/4.0"},
            "conflicting version": {**BY4, "LicenseUrl": "https://creativecommons.org/licenses/by/3.0"},
            "conflicting code": {**BY4, "License": "cc-by-sa-4.0"},
            "ported": {**BY4, "LicenseUrl": "https://creativecommons.org/licenses/by/4.0/de/"},
            "foreign host": {**BY4, "LicenseUrl": "https://creativecommons.org.evil.test/licenses/by/4.0"},
            "non-free": {**BY4, "NonFree": "true"}, "personality": {**BY4, "Restrictions": "personality"},
            "public domain": {"LicenseShortName": "Public domain", "License": "pd"},
            "gfdl": {"LicenseShortName": "GFDL", "LicenseUrl": "https://www.gnu.org/copyleft/fdl.html"},
            "nc": {"LicenseShortName": "CC BY-NC 4.0", "LicenseUrl": "https://creativecommons.org/licenses/by-nc/4.0"},
            "sa": {"LicenseShortName": "CC BY-SA 4.0", "LicenseUrl": "https://creativecommons.org/licenses/by-sa/4.0"},
        }
        for name, meta in cases.items():
            with self.subTest(name):
                (c,), details, _ = parse(page(meta={**meta, "Artist": "Ana"}))
                self.assertIn(classify(c, UseContext(), TODAY).outcome, ("quarantine", "reject"))
                if name not in ("nc", "sa"):
                    self.assertEqual(c.claimed_license_name, "")
                    self.assertTrue(details["11"]["licence_problem"])
        for author in ("Unknown author", "voir ci-dessous / see below", "Own work", "", "Photo by unknown", "no author",
                       "Not provided", "n.a.", "N/A", "Eigenes Werk", "vlastito djelo"):
            (c,), _, _ = parse(page(meta={**BY4, "Artist": author}))
            self.assertIn("ATTRIBUTION_TEXT_MISSING", classify(c, UseContext(), TODAY).reasons, author)

        self.assertEqual(parse(page(meta={**BY4, "Artist": "Na Li"}))[0][0].creator, "Na Li")

    def test_usage_terms_must_state_the_same_licence(self):
        for terms, name in (("Creative Commons Attribution 4.0", "CC-BY-4.0"), ("CC BY 4.0", "CC-BY-4.0"),
                            ("Creative Commons Attribution 4.0 International", "CC-BY-4.0"), ("Attribution-NonCommercial 4.0", ""),
                            ("Creative Commons Attribution-Share Alike 4.0", ""), ("Creative Commons Attribution 3.0", ""),
                            ("All rights reserved", "")):
            (c,), _, _ = parse(page(meta={**BY4, "Artist": "Ana", "UsageTerms": terms}))
            self.assertEqual(c.claimed_license_name, name, terms)
        self.assertEqual(commons._from_usage_terms("Creative Commons Zero, Public Domain Dedication"), "CC0-1.0")

    def test_cc0_and_deed_url(self):
        (c,), _, _ = parse(page(meta={"LicenseShortName": "CC0", "License": "cc0", "Artist": "Ana",
                                      "LicenseUrl": "http://creativecommons.org/publicdomain/zero/1.0/deed.en"}))
        self.assertEqual(c.claimed_license_name, "CC0-1.0")
        self.assertEqual(classify(c, UseContext(), TODAY).outcome, "acquire")

    def test_html_text(self):
        self.assertEqual(commons.html_text("<p>A&nbsp;<script>alert(1)</script><style>x</style>\u200eb\x07<br>c &lt;i&gt;</p>"), "A b c <i>")
        self.assertEqual(commons.html_text(5), "")
        self.assertIsInstance(commons.html_text("<![x <a <!-- "), str)

    def test_hostile_and_broken_answers(self):
        bad = [page(1, url="https://evil.test/a.png"), page(2, url="http://upload.wikimedia.org/a.png"),
               page(3, mime="image/svg+xml"), page(4, descriptionurl="javascript:alert(1)"), {"pageid": 5}, "x",
               {"pageid": 6, "title": "File:x", "imageinfo": "no"}, page(7, index=0)]
        cands, _, problems = parse(*bad)
        self.assertEqual([c.external_id for c in cands], ["7"])
        self.assertEqual(len(problems), 6)
        for body in (b"\xff", b"[]", b'{"error":{"code":"maxlag"}}', b'{"query":{"pages":{}}}'):
            with self.subTest(body), self.assertRaises(commons.ProviderError):
                commons.parse_search_response(body, MediaType.IMAGE, Category.IMAGE)
        self.assertEqual(commons.parse_search_response(b'{"batchcomplete":true}', MediaType.IMAGE, Category.IMAGE), ([], {}, []))


class TransportTests(unittest.TestCase):
    def test_generic_client_known_hosts_and_budget(self):
        sent = []

        class Response(io.BytesIO):
            status, headers = 200, {"Content-Type": "image/png", "Content-Length": "3"}

        opener = SimpleNamespace(open=lambda req, timeout: sent.append(req) or Response(b"abc"))
        t = HttpsTransport(max_requests=1, opener=opener)
        r = t.fetch(TransportRequest("https://commons.wikimedia.org/x", 5, 10))
        self.assertEqual((b"".join(r.chunks), r.content_length), (b"abc", 3))
        self.assertEqual(sent[0].headers, {"User-agent": "asset-search-client/1.0"})
        with self.assertRaises(RuntimeError):
            t.fetch(TransportRequest("https://commons.wikimedia.org/x", 5, 10))
        for url in ("https://evil.test/", "http://commons.wikimedia.org/", "https://a:b@commons.wikimedia.org/"):
            with self.assertRaises(Exception):
                HttpsTransport(opener=opener).fetch(TransportRequest(url, 5, 10))
        self.assertEqual(len(sent), 1)

    def test_redirect_is_reported_not_followed(self):
        def redirect(req, timeout):
            raise urllib.error.HTTPError(req.full_url, 302, "Found", {}, io.BytesIO())
        t = HttpsTransport(opener=SimpleNamespace(open=redirect))
        self.assertEqual(t.fetch(TransportRequest("https://upload.wikimedia.org/x", 5, 10)).status, 302)
        self.assertEqual(t.log, [("upload.wikimedia.org", 302)])


class LayoutTests(unittest.TestCase):
    def test_font_covers_croatian(self):
        for bold in (False, True):
            f = fontmetrics.find_font(bold)
            self.assertEqual(f.missing("čćžšđ ČĆŽŠĐ €–"), "")
            self.assertGreater(f.width("MM", 100), f.width("ii", 100))

    def test_fit_shrinks_wraps_and_refuses(self):
        big = graphics.fit("Kratko", 900, largest=100, smallest=40, max_lines=2)
        text = " ".join(["Vrlo dugačak naslov koji ne stane u jedan red"] * 2)
        small = graphics.fit(text, 900, largest=100, smallest=30, max_lines=4)
        self.assertEqual((big.em, big.lines), (100, ("Kratko",)))
        self.assertLess(small.em, 100)
        self.assertLessEqual(small.width, 900)
        self.assertEqual(" ".join(small.lines), text)
        with self.assertRaises(AssetSourceError) as e:
            graphics.fit("Najneprekidnoneraskidivije" * 4, 900, largest=100, smallest=40, max_lines=5)
        self.assertEqual(e.exception.code, "TEXT_DOES_NOT_FIT")

    def test_every_used_colour_pair_is_readable(self):
        g = graphics
        for a, b in ((g.TEXT, g.INK), (g.MUTED, g.INK), (g.TEXT, g.PANEL), (g.INK, g.ACCENT)):
            self.assertGreaterEqual(g.contrast(a, b), 4.5)
        with self.assertRaises(AssetSourceError):
            g.Canvas((1920, 1080)).text(g.fit("x", 99, largest=20, smallest=20, max_lines=1), 0, 0, g.RULE, g.INK)

    def test_text_cannot_inject_commands(self):
        c = graphics.Canvas((1920, 1080))
        c.text(graphics.fit("a{\\p1}b\\N", 900, largest=40, smallest=40, max_lines=1), 200, 200, graphics.TEXT, graphics.INK)
        self.assertTrue(c.events[0].endswith("}a\\{\\\u2060p1\\}b\\\u2060N"))

    def test_bad_text_and_data(self):
        out = Path("never-written.png")
        cases = [("TEXT_EMPTY", lambda: graphics.title_card(" \u200b ", out)), ("TEXT_TOO_LONG", lambda: graphics.title_card("a " * 100, out)),
                 ("TEXT_NOT_RENDERABLE", lambda: graphics.label("\U0001F344", out)), ("SIZE_NOT_SUPPORTED", lambda: graphics.label("a", out, size=(1, 1))),
                 ("CHART_VALUE_INVALID", lambda: graphics.diagram({"type": "bars", "items": [{"label": "a", "value": -1}, {"label": "b", "value": 2}]}, out)),
                 ("CHART_VALUE_INVALID", lambda: graphics.diagram({"type": "bars", "items": [{"label": "a", "value": "oko 5"}, {"label": "b", "value": 2}]}, out)),
                 ("CHART_VALUE_INVALID", lambda: graphics.diagram({"type": "bars", "items": [{"label": "a", "value": float("nan")}, {"label": "b", "value": 2}]}, out)),
                 ("DIAGRAM_DATA_INVALID", lambda: graphics.diagram({"type": "pie"}, out)), ("DIAGRAM_DATA_INVALID", lambda: graphics.diagram([], out)),
                 ("DIAGRAM_DATA_INVALID", lambda: graphics.diagram({"type": "steps", "items": ["one"]}, out)),
                 ("OUTPUT_NOT_PNG", lambda: graphics.title_card("a", "x.txt"))]
        for code, call in cases:
            with self.subTest(code), self.assertRaises(AssetSourceError) as e:
                call()
            self.assertEqual(e.exception.code, code)

    def test_descriptions_are_read_not_guessed(self):
        self.assertEqual(graphics.parse_diagram("Uzgoj: deblo -> čepovi → vosak"),
                         {"type": "steps", "title": "Uzgoj", "items": ["deblo", "čepovi", "vosak"]})
        bars = graphics.parse_diagram("Prinos: slama = 2,4 kg; karton = 0.7 kg")
        self.assertEqual((bars["unit"], bars["items"][0]), ("kg", {"label": "slama", "value": "2,4"}))
        both = graphics.parse_diagram("Izbor: Slama: jeftina; brza | Piljevina: prinos")
        self.assertEqual((both["title"], both["left"], both["right"]["items"]),
                         ("Izbor", {"title": "Slama", "items": ["jeftina", "brza"]}, ["prinos"]))
        for text in ("Show the -> icon", "supporting picture for an explanation; topic words: straw, yield", "a = 1 kg; b = 2 g", "a|b|c", ""):
            self.assertIsNone(graphics.parse_diagram(text))

    def test_thousands_are_never_read_as_decimals(self):
        for value in ("1.200", "1,200", "12.500", "1234,567"):
            with self.subTest(value), self.assertRaises(AssetSourceError) as e:
                graphics._number(value)
            self.assertEqual(e.exception.code, "CHART_VALUE_AMBIGUOUS")
        self.assertEqual([graphics._number(v)[1] for v in ("0,125", "1.2", "1200", 1.234, "2,50")], [0.125, 1.2, 1200, 1.234, 2.5])

    def test_finished_picture_is_checked(self):
        c = graphics.Canvas((1920, 1080))
        c.placed = [(300, 300, 400, 340, graphics.INK)]
        ink, white = bytes.fromhex(graphics.INK), b"\xff" * 3
        def picture(*marks):
            rows = [bytearray(ink * 1920) for _ in range(1080)]
            for x0, x1, y in marks:
                rows[y][x0 * 3:x1 * 3] = white * (x1 - x0)
            return png(1920, 1080, [bytes(r) for r in rows])
        graphics.check_png(picture((310, 390, 320)), c)
        for marks in ((), ((310, 404, 320),), ((310, 390, 320), (5, 9, 500))):
            with self.subTest(marks), self.assertRaises(AssetSourceError):
                graphics.check_png(picture(*marks), c)
        for data in (b"", picture()[:200], png(8, 8)):
            with self.assertRaises(AssetSourceError):
                graphics.check_png(data, c)

    def test_renderer_failures_are_coded(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "a.png"
            def missing(*a, **k): raise FileNotFoundError
            def slow(*a, **k): raise subprocess.TimeoutExpired("ffmpeg", 1)
            broken = lambda *a, **k: SimpleNamespace(returncode=1, stderr=b"no such filter")
            for runner, code in ((missing, "FFMPEG_UNAVAILABLE"), (slow, "RENDER_FAILED"), (broken, "RENDER_FAILED")):
                with self.assertRaises(AssetSourceError) as e:
                    graphics.title_card("Naslov", out, runner=runner)
                self.assertEqual(e.exception.code, code)
            self.assertEqual(list(Path(tmp).iterdir()), [])


@unittest.skipUnless(HAS_FFMPEG, "ffmpeg is not installed")
class RealPictureTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name)

    def test_templates_in_both_formats(self):
        """Each call already checks margins, presence and width of every line on the real file (check_png)."""
        long = "Potrebna je temeljita sterilizacija supstrata u autoklavu"
        specs = [{"type": "steps", "title": "Koraci", "items": ["Čišćenje", "Đubrenje", long, "Žetva", "Sušenje", "Šalica"]},
                 {"type": "comparison", "title": "Što odabrati?", "left": {"title": "Slama", "items": [long] * 3},
                  "right": {"title": "Piljevina", "items": ["Čvršća"]}},
                 {"type": "bars", "title": "Prinos", "unit": "kg", "items": [{"label": "Šuma", "value": "2,4"},
                                                                         {"label": "Ništa", "value": 0}]}]
        for n, size in enumerate(graphics.SIZES):
            made = [graphics.title_card("Šuma, žir i ćevapčići: đački vodič", self.dir / f"t{n}.png", subtitle="Čišćenje", size=size),
                    *(graphics.diagram(s, self.dir / f"d{n}{i}.png", size=size) for i, s in enumerate(specs))]
            for g in made:
                w, h, bpp, _ = graphics.read_png(Path(g.path).read_bytes())
                self.assertEqual(((w, h), bpp, g.sha256), (size, 3, hashlib.sha256(Path(g.path).read_bytes()).hexdigest()))
                self.assertEqual(g.provenance["rights"], "generated_local")

    def test_an_arrow_points_where_it_should(self):
        for way, (dx, dy) in graphics.ARROWS.items():
            for size in graphics.SIZES:
                g = graphics.arrow(self.dir / f"{way}{size[0]}.png", direction=way, size=size)
                w, h, bpp, rows = graphics.read_png(Path(g.path).read_bytes())
                self.assertEqual((w, h, bpp, g.has_alpha), (*size, 4, True))
                step = 6
                seen = [(x, y) for y in range(0, h, step) for x in range(0, w, step) if rows[y][x * 4 + 3] > 200]
                along = [(x * dx + y * dy, x * -dy + y * dx) for x, y in seen]
                low, high = min(a for a, _ in along), max(a for a, _ in along)
                spread = lambda part: max(part) - min(part)                                             # noqa: E731
                tail = spread([b for a, b in along if a < low + 0.1 * (high - low)])
                head = spread([b for a, b in along if a > low + 0.72 * (high - low)])
                self.assertGreater(head, tail, way)
        with self.assertRaises(AssetSourceError):
            graphics.arrow(self.dir / "x.png", direction="sideways")

    def test_label_has_alpha_and_croatian_marks_are_drawn(self):
        def ink_above_capitals(text):
            g = graphics.label(text, self.dir / f"{len(list(self.dir.iterdir()))}.png")
            w, h, bpp, rows = graphics.read_png(Path(g.path).read_bytes())
            self.assertEqual((bpp, rows[0][3], g.has_alpha), (4, 0, True))
            light = [y for y in range(h) if any(v > 200 for v in rows[y][150 * 4:900 * 4:4])]
            return len(light)
        self.assertGreater(ink_above_capitals("ČĆŽŠ"), ink_above_capitals("CCZS") + 6)

    def test_same_input_gives_same_file_and_nothing_is_overwritten(self):
        a = graphics.title_card("Isto", self.dir / "a.png")
        self.assertEqual(a.sha256, graphics.title_card("Isto", self.dir / "b.png").sha256)
        with self.assertRaises(AssetSourceError) as e:
            graphics.title_card("Drugo", self.dir / "a.png")
        self.assertEqual(e.exception.code, "OUTPUT_EXISTS")
        mine = self.dir / "x.provenance.json"
        mine.write_text("mine", encoding="utf-8")
        with self.assertRaises(AssetSourceError):
            graphics.title_card("Drugo", self.dir / "x.png")
        with self.assertRaises(AssetSourceError):
            graphics.write_provenance(graphics.GeneratedGraphic(str(self.dir / "x.png"), "", 1, 1, False, {}))
        self.assertEqual((mine.read_text(encoding="utf-8"), (self.dir / "x.png").exists()), ("mine", False))

    def test_probe_real_media(self):
        def make(name, *args):
            subprocess.run(["ffmpeg", "-v", "error", *args, str(self.dir / name)], check=True, timeout=60)
            return probe(self.dir / name)
        v = make("v.mp4", "-f", "lavfi", "-i", "testsrc=s=160x90:r=30000/1001:d=1", "-pix_fmt", "yuv420p")
        self.assertEqual((v.has_video, v.has_audio, v.width, str(v.rate), v.frames), (True, False, 160, "30000/1001", 30))
        a = make("a.wav", "-f", "lavfi", "-i", "sine=d=2")
        self.assertEqual((a.has_video, a.has_audio, a.duration_s), (False, True, 2))
        (self.dir / "bad.mp4").write_bytes(b"nothing")
        with self.assertRaises(AssetSourceError):
            probe(self.dir / "bad.mp4")

    def test_command_line_card_and_needs(self):
        needs = self.dir / "needs.json"
        needs.write_text(json.dumps([need("n1", "title_card", title="Žarulja")]), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["card", "Đurđica", "--out", str(self.dir / "c.png")]), 0)
            self.assertEqual(cli.main(["needs", str(needs), "--workdir", str(self.dir / "w")]), 0)
        self.assertTrue((self.dir / "c.provenance.json").is_file())
        (source,) = manifest_to_sources(json.loads((self.dir / "w" / "asset_manifest.json").read_text(encoding="utf-8")))
        self.assertEqual(source["rights"], "generated_local")


def need(need_id="n1", kind="b_roll", keywords=("oyster mushroom",), description="", **kw):
    return {"need_id": need_id, "kind": kind, "description": description, "keywords": list(keywords), "record_in": 0,
            "duration_frames": 50, "brief_item_id": None, **kw}


def fake_tools(video=None):
    """Stands in for ffmpeg (writes a flat picture) and ffprobe (answers by file extension)."""
    def run(args, cwd=None, **kw):
        if args[0] == "ffmpeg":
            Path(cwd, "card.png").write_bytes(png())
            return SimpleNamespace(returncode=0, stderr=b"")
        name = str(args[-1])
        stream = {"codec_type": "audio", "duration": "3.5"} if name.endswith(".wav") else {
            "codec_type": "video", "width": 1920, "height": 1080, "avg_frame_rate": "25/1", "r_frame_rate": "25/1",
            "nb_read_packets": "75", "duration": "3.0", **(video or {})}
        return SimpleNamespace(returncode=0, stdout=json.dumps({"streams": [stream], "format": {"duration": "3.5"}}))
    return run


class ResolverTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name).resolve()
        self.work = self.dir / "work"
        p = mock.patch.object(graphics, "check_png")            # the fake ffmpeg draws no text
        p.start()
        self.addCleanup(p.stop)

    def run_needs(self, *needs, **kw):
        kw.setdefault("runner", fake_tools())
        res = resolve_needs(list(needs), workdir=self.work, today=TODAY, **kw)
        json.dumps(res.to_dict())
        self.assertEqual(len(res.outcomes), len(needs))
        self.assertEqual({o.need_id for o in res.outcomes if o.status == "satisfied"}, {a["need_id"] for a in res.manifest["assets"]})
        return res

    def codes(self, outcome):
        return [r["code"] for r in outcome.reasons]

    def folder(self, name="gljive.mp4", content=b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 16, **sidecar):
        d = self.dir / "mine"
        d.mkdir(exist_ok=True)
        (d / name).write_bytes(content)
        rights = {"schema_version": 1, "title": "Oyster mushroom close-up", "category": "broll", "rights_basis": "user_owned",
                  "commercial_use_allowed": True, "modification_allowed": True, "owner_declaration": "I filmed this", **sidecar}
        (d / (name + ".rights.json")).write_text(json.dumps(rights), encoding="utf-8")
        return d

    def signed(self, outcome, **kw):
        path = self.dir / "attestations.json"
        entry = {**outcome.attestation_template, "verifier": "Ana Kovač", "note": "looked at the file and its page",
                 "watermark_checked": True, **kw}
        path.write_text(json.dumps([entry]), encoding="utf-8")
        return str(path)

    # -- drawing --
    def test_drawn_kinds_are_satisfied_and_reused(self):
        needs = [need("t", "title_card", title="Žarulja"), need("l", "label", description="Džem"),
                 need("d", "diagram", description="Uzgoj: a1 -> b2"), need("e", "diagram", data={"type": "steps", "items": ["a", "b"]})]
        res = self.run_needs(*needs)
        self.assertEqual([o.status for o in res.outcomes], ["satisfied"] * 4)
        first = manifest_to_sources(json.loads(json.dumps(res.manifest)))
        for s in first:
            self.assertEqual((s["origin"], s["rights"], s["is_still"], s["has_audio"]), ("graphic", "generated_local", True, False))
            self.assertLessEqual(len(s["source_id"]), 32)
        self.assertEqual(res.manifest["assets"][0]["provenance"]["parameters"]["title"], "Žarulja")
        files = sorted(p.name for p in (self.work / "generated").iterdir())
        self.assertEqual(manifest_to_sources(self.run_needs(*needs).manifest), first)
        self.assertEqual(sorted(p.name for p in (self.work / "generated").iterdir()), files)
        Path(first[0]["path"]).write_bytes(b"changed")
        self.assertIn("GENERATED_FILE_CHANGED", self.codes(self.run_needs(needs[0]).outcomes[0]))

    def test_a_planted_picture_is_never_taken_as_drawn(self):
        res = self.run_needs(need("t", "title_card", title="Naslov"))
        path = Path(res.manifest["assets"][0]["path"])
        foreign = png(5, 5)
        path.write_bytes(foreign)
        path.with_suffix(".provenance.json").write_text(json.dumps({"sha256": hashlib.sha256(foreign).hexdigest()}), encoding="utf-8")
        o = self.run_needs(need("t", "title_card", title="Naslov")).outcomes[0]
        self.assertEqual((o.status, self.codes(o)), ("unmet", ["GENERATED_FILE_CHANGED"]))
        path.unlink()
        o = self.run_needs(need("t", "title_card", title="Naslov")).outcomes[0]       # a false record alone is no better
        self.assertEqual(self.codes(o), ["GENERATED_FILE_CHANGED"])
        planted = self.work / "generated" / (res.outcomes[0].asset_id + ".png")
        path.with_suffix(".provenance.json").unlink()
        planted.write_bytes(foreign)
        (a,) = self.run_needs(need("t", "title_card", title="Naslov")).manifest["assets"]
        self.assertEqual((a["content_hash"], a["provenance"]["parameters"]["title"]), (hashlib.sha256(png()).hexdigest(), "Naslov"))

    def test_vague_diagram_is_unmet_not_invented(self):
        o = self.run_needs(need("d", "diagram", description="supporting picture for an explanation; topic words: yield")).outcomes[0]
        self.assertEqual((o.status, self.codes(o)[0]), ("unmet", "DIAGRAM_NEEDS_DATA"))

    # -- the creator's own files --
    def test_own_file_needs_a_declaration_then_becomes_usable(self):
        lib = str(self.folder())
        before = {p.name: p.read_bytes() for p in Path(lib).iterdir()}
        o = self.run_needs(need(), library=lib).outcomes[0]
        self.assertEqual((o.status, o.attestation_template["method"]), ("quarantined", "user_declaration"))
        res = self.run_needs(need(), library=lib, attestations=self.signed(o))
        self.assertEqual((res.outcomes[0].status, res.problems), ("satisfied", ()))
        (s,) = manifest_to_sources(res.manifest)
        self.assertEqual((s["rights"], s["origin"], s["duration_frames"], s["frame_rate"], s["is_still"], s["need_id"]),
                         ("creator_owned", "other_recording", 75, {"num": 25, "den": 1}, False, "n1"))
        SourceEntry(**{k: v for k, v in s.items() if k not in ("need_id", "kind", "keywords", "frame_rate")}, frame_rate=Rate(25))
        self.assertEqual(before, {p.name: p.read_bytes() for p in Path(lib).iterdir()})
        two = self.run_needs(need("a"), need("b"), library=lib)
        self.assertEqual([x.status for x in two.outcomes], ["satisfied", "unmet"])
        self.assertIn("ALREADY_USED", self.codes(two.outcomes[1]))

    def test_unusable_media_is_refused_with_the_reason(self):
        lib = str(self.folder())
        signed = self.signed(self.run_needs(need(), library=lib).outcomes[0])
        for extra, video, code in (({"duration_frames": 90}, {}, "TOO_SHORT"), ({}, {"avg_frame_rate": "20/1"}, "VARIABLE_FRAME_RATE")):
            o = self.run_needs(need(**extra), library=lib, attestations=signed, runner=fake_tools(video)).outcomes[0]
            self.assertIn(code, self.codes(o))
            self.assertNotEqual(o.status, "satisfied")

    def test_attestations_that_do_not_count(self):
        o = self.run_needs(need(), library=str(self.folder())).outcomes[0]
        for change in ({"verifier": "Claude"}, {"verifier": " "}, {"note": "\ud800"}, {"method": "human_review"}, {"note": ""}, {"fingerprint": "0" * 64}, {"watermark_checked": False},
                       {"method": "automated"}, {"asset_id": "other"}, {"extra": 1}):
            res = self.run_needs(need(), attestations=self.signed(o, **change))
            self.assertEqual((res.outcomes[0].status, len(res.problems)), ("quarantined", 1), change)
            self.assertIs(AssetLibrary(self.work / "library").get(o.asset_id).watermark_status, Watermark.UNCHECKED)

    def test_the_attesting_name_must_look_like_a_person(self):
        for name in ("claude_1", "Gemini", "Copilot", "codex", "openai", "LLM", "coordinator", "worker", "rev-269", "x", "Ana",
                     "Claude Code", "ClaudeCode Session2", "Review Worker", "Ai Tanaka", "12 34"):
            self.assertTrue(name_problem(name), name)
        self.assertIn("'Ai'", name_problem("Ai Tanaka"))
        for name in ("Ana Kovač", "Đuro O'Brien", "Dev Patel", "Na Li"):
            self.assertEqual(name_problem(name), "", name)

    def test_files_without_rights_or_relation(self):
        d = self.folder()
        (d / "gljive.mp4.rights.json").unlink()
        (d / "gljive.mp4").rename(d / "oyster mushroom.mp4")
        o = self.run_needs(need(), library=d).outcomes[0]
        self.assertEqual((o.status, o.candidates[0]["status"]), ("unmet", "held"))
        self.assertIn("UNKNOWN_RIGHTS", o.candidates[0]["reasons"])
        n = _parse_need(need(keywords=["straw", "bale", "field"]), 0)
        self.assertLess(match(n, "straw hat", []), 0.5)
        self.assertGreaterEqual(match(_parse_need(need(keywords=["Šljive"]), 0), "sljive na stolu", []), 1)

    def test_approved_library_folder(self):
        lib = AssetLibrary(self.dir / "lib")
        src = self.dir / "music.wav"
        src.write_bytes(b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 24)
        lib.add(AssetRecord("calm", "Calm tune", Category.MUSIC, MediaType.AUDIO, tags=["calm"], source="site", creator="Bo",
                            rights_basis=RightsBasis.CREATIVE_COMMONS, license_name="CC-BY-4.0", watermark_status=Watermark.CLEAR,
                            attribution_text="Calm tune by Bo, CC BY 4.0", evidence=[Evidence("license_page", "text", strength="document")]), src)
        lib.attest("calm", "Ana Kovač", "human_review", "checked")
        res = self.run_needs(need(kind="music", keywords=["calm"]), library=str(self.dir / "lib"))
        (s,) = manifest_to_sources(res.manifest)
        self.assertEqual((s["origin"], s["rights"], s["has_video"], s["duration_frames"]), ("music", "attested", False, 87))
        self.assertEqual(res.manifest["attribution_text"], "Media credits:\n- Calm tune by Bo, CC BY 4.0")
        src.write_bytes(src.read_bytes() + b"x")
        self.assertNotEqual(self.run_needs(need(kind="music", keywords=["calm"]), library=str(self.dir / "lib")).outcomes[0].status, "satisfied")

    # -- outside --
    def outside(self, *pages, files=None):
        body = png()
        t = FakeTransport(answer(*pages), files if files is not None else
                          {p["imageinfo"][0]["url"]: body for p in pages})
        return t, WikimediaCommonsProvider(t)

    def test_nothing_is_downloaded_without_permission(self):
        t, p = self.outside(page())
        for flag in (False, "yes", 1):
            o = self.run_needs(need(), providers=[p], allow_external=flag).outcomes[0]
            self.assertEqual((o.status, self.codes(o)), ("unmet", ["EXTERNAL_NOT_ALLOWED"]))
            self.assertEqual(o.candidates[0]["status"], "can_be_acquired")
        self.assertTrue(all("api.php" in u for u in t.urls))

    def test_download_stays_quarantined_until_a_person_attests(self):
        t, p = self.outside(page(meta={}), page(12, 2))
        o = self.run_needs(need(), providers=[p], allow_external=True).outcomes[0]
        self.assertEqual((o.status, self.codes(o), o.attestation_template["method"]), ("quarantined", ["NEEDS_ATTESTATION"], "human_review"))
        rec = AssetLibrary(self.work / "library").get(o.asset_id)
        self.assertEqual((rec.state, rec.attestations), (State.QUARANTINED, []))
        self.assertEqual([c["status"] for c in o.candidates], ["quarantined", "held"])
        asked = len(t.urls)
        self.assertEqual(self.run_needs(need(), providers=[p], allow_external=True).outcomes[0].status, "quarantined")
        self.assertEqual(len(t.urls), asked, "a known quarantined asset must not be searched again")
        res = self.run_needs(need(), attestations=self.signed(o))
        (s,) = manifest_to_sources(res.manifest)
        self.assertEqual((s["rights"], s["origin"], s["is_still"]), ("attested", "stock_footage", True))
        self.assertIn("Ana K&M, CC BY 4.0", res.manifest["attribution_text"])
        AssetLibrary(self.work / "library").reject(o.asset_id, "not nice")
        self.assertEqual(self.run_needs(need()).outcomes[0].status, "unmet")

    def test_changed_file_and_failed_download(self):
        _, p = self.outside(page(sha1="0" * 40))
        o = self.run_needs(need(), providers=[p], allow_external=True).outcomes[0]
        self.assertEqual((o.status, self.codes(o)), ("unmet", ["ASSET_REJECTED"]))
        _, p = self.outside(page(13), files={})
        o = self.run_needs(need("n2"), providers=[p], allow_external=True).outcomes[0]
        self.assertEqual((o.status, self.codes(o)), ("unmet", ["ACQUISITION_FAILED"]))

    def test_private_words_and_descriptions_stay_here(self):
        n = _parse_need(need(description="Ana's kitchen", keywords=["Ana Kovač", "jam", "plum", "jar", "lid"]), 0)
        self.assertEqual(search_words(n, private_words(["ana kovac"])), ["jam", "plum", "jar"])
        t, p = self.outside()
        o = self.run_needs(need(description="Ana's kitchen", keywords=[]), providers=[p]).outcomes[0]
        self.assertEqual((self.codes(o), t.urls), (["NO_SEARCH_WORDS"], []))
        private = ["Bo", "J.K.", "Ana Kovač", "mycelium club", "Ivana"]
        words = ["Bo mushrooms", "Bo2024", "BoFarm", "J K", "JK", "ana_kovac", "AnaKovac", "Ana2024", "A\u200bna", "Kovačeva farma",
                 "KOVAČ", "kova-č", "mycelium_club mushroom", "myceliumclub", "Ivanin vrt"]
        for word in words:
            t, p = self.outside()
            o = self.run_needs(need(keywords=[word]), providers=[p], private_terms=private).outcomes[0]
            self.assertEqual((self.codes(o), t.urls), (["NO_SEARCH_WORDS"], []), word)
        t, p = self.outside()
        self.run_needs(need(keywords=["bowl", "Bo mushrooms", "oak_log"]), providers=[p], private_terms=private)
        self.assertIn("gsrsearch=bowl+oak+log+filetype", t.urls[0])
        for bad in ("Ana", ["--"], [7], None):
            with self.assertRaises(AssetSourceError) as e:
                self.run_needs(need(), private_terms=bad)
            self.assertEqual(e.exception.code, "PRIVATE_TERMS_INVALID")

    def test_a_broken_provider_or_need_affects_only_itself(self):
        class Bad:
            name = "bad"
            def search(self, request, max_results=10):
                raise OSError("token=abcdefgh boom")
        res = self.run_needs(need("x"), need("t", "title_card", title="Naslov"), need("x"), need("y", "hologram"),
                             need("z", duration_frames=True), 7, providers=[Bad()], allow_external=True)
        self.assertEqual([o.status for o in res.outcomes], ["unmet", "satisfied"] + ["unmet"] * 4)
        self.assertEqual(res.problems[0]["code"], "PROVIDER_FAILED")
        self.assertNotIn("abcdefgh", json.dumps(res.to_dict()))
        self.assertTrue(all(o.reasons for o in res.outcomes))

    def test_unstorable_or_strange_data_affects_only_its_need(self):
        bars = lambda v: {"type": "bars", "items": [{"label": "a", "value": v}, {"label": "b", "value": 1}]}
        bad = [need("a", "label", description="\ud800"), need("b", "label", title="x\ud800"), need("c", keywords=["\ud800"]),
               need("d", "diagram", data={1: "x", "type": "steps"}), need("e", "diagram", data=bars(10**5000)),
               need("\ud800"), need("f", "\ud800"), need("g", "diagram", data={"type": "steps", "items": ["\ud800", "b"]})]
        res = self.run_needs(*bad, need("t", "title_card", title="Naslov"))
        self.assertEqual([o.status for o in res.outcomes], ["unmet"] * len(bad) + ["satisfied"])
        json.dumps(res.to_dict(), ensure_ascii=False).encode("utf-8")

    def test_picture_size_warnings(self):
        for size, wanted in (((1080, 1920), ["DOES_NOT_FILL_FRAME"]), ((640, 360), ["LOW_RESOLUTION"]), ((3840, 2160), [])):
            lib = str(self.folder())
            tools = fake_tools({"width": size[0], "height": size[1]})
            o = self.run_needs(need(), library=lib, runner=tools).outcomes[0]
            signed = self.signed(o) if o.attestation_template else None
            res = self.run_needs(need(), library=lib, runner=tools, attestations=signed)
            self.assertEqual(res.manifest["assets"][0]["warnings"], wanted)

    def test_wrong_paths_and_damaged_state_are_loud(self):
        def code(**kw):
            with self.assertRaises(AssetSourceError) as e:
                self.run_needs(need(), **kw)
            return e.exception.code
        self.assertEqual(code(library=str(self.dir / "nowhere")), "LIBRARY_NOT_FOUND")
        self.assertEqual(code(attestations=str(self.dir / "nowhere.json")), "ATTESTATIONS_UNREADABLE")
        self.assertEqual(code(frame_rate="0/1"), "FRAME_RATE_INVALID")
        (self.work).mkdir(exist_ok=True)
        (self.work / "need_links.json").write_text("{", encoding="utf-8")
        self.assertEqual(code(), "WORKDIR_STATE_DAMAGED")

    def test_manifest_is_checked_again(self):
        good = self.run_needs(need("t", "title_card", title="Naslov")).manifest
        for key, value in (("rights", "sure"), ("content_hash", "x"), ("duration_frames", 0), ("duration_frames", True),
                           ("origin", "creator_recording"), ("frame_rate", {"num": 25}), ("path", "")):
            bad = json.loads(json.dumps(good))
            bad["assets"][0][key] = value
            with self.subTest(key), self.assertRaises(AssetSourceError):
                manifest_to_sources(bad)
        for bad in ({}, None, {**good, "assets": good["assets"] * 2}):
            with self.assertRaises(AssetSourceError):
                manifest_to_sources(bad)

    def test_command_line_errors(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(cli.main(["needs", str(self.dir / "none.json"), "--workdir", str(self.work)]), 2)
        self.assertIn("NEEDS_UNREADABLE", err.getvalue())


if __name__ == "__main__":
    unittest.main()
