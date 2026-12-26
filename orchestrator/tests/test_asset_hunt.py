"""T-AST-006. No network: both catalogues and the file servers are played from memory. Reading files back needs ffprobe."""
import io
import json
import shutil
import struct
import sys
import tempfile
import unittest
import wave
import zlib
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from asset_hunt import catalogue, originals  # noqa: E402
from asset_hunt.hunt import HuntError, _is_reference, hunt  # noqa: E402
from asset_hunt.providers import ArchiveProvider, CommonsCategoryProvider  # noqa: E402
from assets.acquisition import TransportResponse  # noqa: E402
from assets.evaluation import AssetRequest  # noqa: E402
from assets.library import AssetLibrary  # noqa: E402
from assets.providers import ProviderError  # noqa: E402

BY4 = "http://creativecommons.org/licenses/by/4.0/"
CC0 = "http://creativecommons.org/publicdomain/zero/1.0/"
NODE = "https://ia801234.us.archive.org/3/items/"


def wav():
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(8000)
        w.writeframes(struct.pack("<800h", *[1000 if i % 20 < 10 else -1000 for i in range(800)]))
    return out.getvalue()


def png():
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))  # noqa: E731
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(b"".join(b"\0" + b"\xff\0\0" * 4 for _ in range(4)))) + chunk(b"IEND", b"")


class Net:
    """The Archive (items), Commons (categories) and their files."""

    def __init__(self, items=(), categories=None, down=()):
        self.items, self.categories, self.down, self.asked, self.hosts = {i["metadata"]["identifier"]: i for i in items}, categories or {}, down, [], {"archive.org", "commons.wikimedia.org", "upload.wikimedia.org", "creativecommons.org"}
        self.files = {}

    def fetch(self, request):
        self.asked.append(request.url)
        u = urlsplit(request.url)
        if u.hostname in self.down:
            return TransportResponse(503)
        if u.path == "/advancedsearch.php":
            return self._send({"response": {"docs": [{"identifier": i} for i in self.items]}})
        if u.path.startswith("/metadata/"):
            return self._send(self.items.get(u.path.rsplit("/", 1)[1], {}))
        if u.hostname == "commons.wikimedia.org":
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            if q.get("list") == "allcategories":
                return self._send({"query": {"allcategories": [{"category": c, "files": len(p)} for c, p in self.categories.items() if c.startswith(q["acprefix"])]}})
            return self._send({"query": {"pages": self.categories[q["gcmtitle"].removeprefix("Category:")]}})
        if u.hostname == "creativecommons.org":
            return self._send(b"<html>licence text</html>", "text/html")
        kind = "audio/wav" if u.path.endswith(".wav") else "image/png"
        body = self.files.get(request.url, wav() if kind == "audio/wav" else png())
        return self._send(body, kind)

    @staticmethod
    def _send(body, kind="application/json"):
        body = body if isinstance(body, bytes) else json.dumps(body).encode()
        return TransportResponse(200, kind, len(body), "", iter([body]))


def item(ident, title="Whoosh sound", creator="Maker", licence=CC0, name="a.wav", **over):
    return {"d1": "ia801234.us.archive.org", "dir": f"/3/items/{ident}", "metadata": {"identifier": ident, "title": title, "creator": creator, "licenseurl": licence},
            "files": [{"name": "a_thumb.wav", "size": "5", "source": "original"}, {"name": name, "size": "1644", "source": "original"}], **over}


def page(n, title="File:Red penguin.png", licence="CC BY 4.0", url="https://creativecommons.org/licenses/by/4.0/", artist="Painter", mime="image/png"):
    meta = {"LicenseShortName": licence, "LicenseUrl": url, "Artist": artist}
    return {"pageid": n, "title": title, "imageinfo": [{"mime": mime, "size": 100, "url": f"https://upload.wikimedia.org/wikipedia/commons/a/{n}.png", "descriptionurl": f"https://commons.wikimedia.org/wiki/File:{n}.png",
                                                        "extmetadata": {k: {"value": v} for k, v in meta.items() if v}}]}


def reference(kind="sfx", words=("whoosh",), known_as=None):
    return {"id": "ref-0123456789ab", "url": "https://tube.example.org/w/1", "title": "Ten tips", "creator": "Someone", "identified_assets": [
        {"id": "asset-1", "kind": kind, "what": "a thing", "at_s": 3.0, "words": list(words), "known_as": known_as, "known_basis": "credits" if known_as else None, "reusable_from_reference": False}]}


class Searching(unittest.TestCase):
    def one(self, it, kind="sfx"):
        net = Net([it])
        return ArchiveProvider(net, kind, net.hosts).search(AssetRequest(keywords=["whoosh"]))[0], net

    def test_archive_gives_the_original_file_and_a_complete_credit(self):
        c, net = self.one(item("w1"))
        self.assertEqual((c.claimed_license_name, c.download_url), ("CC0-1.0", NODE + "w1/a.wav"))
        self.assertIn("ia801234.us.archive.org", net.hosts)
        for part in ("Whoosh sound", "Maker", "https://archive.org/details/w1", "creativecommons.org/publicdomain/zero/1.0/"):
            self.assertIn(part, c.claimed_attribution_text)

    def test_statements_that_nobody_could_have_made_give_no_licence(self):
        for it, why in ((item("a", creator=""), "no maker"), (item("a", creator="unknown"), "no maker"), (item("youtube-abc"), "copy from YouTube"),
                        (item("a", licence="http://creativecommons.org/licenses/by-nc/9/"), ""), (item("a", licence=""), ""), (item("a", licence="free!"), "")):
            c = self.one(it)[0]
            self.assertEqual(c.claimed_license_name, "", it)
            self.assertIn(why, c.notes)

    def test_contradictory_rights_give_no_licence(self):
        for extra in ({"rights": "All rights reserved"}, {"licenseurl": [CC0, "http://creativecommons.org/licenses/by-nc/4.0/"]}, {"licenseurl": [CC0, BY4]},
                      {"possible-copyright-status": "In copyright"}, {"possible-copyright-status": "IN_COPYRIGHT"}, {"description": ["Nice.", "For non-commercial use"]}, {"source": "https://youtu.be/abc"}, {"rights": "CC BY-SA 4.0"},
                      {"license": "https://creativecommons.org/licenses/by-sa/4.0/"}, {"rights": "http://rightsstatements.org/vocab/InC/1.0/"}, {"rights": "No reuse without permission"}):
            it = item("a")
            it["metadata"].update(extra)
            c = self.one(it)[0]
            self.assertEqual(c.claimed_license_name, "", extra)
            self.assertTrue(c.notes, extra)
        for extra in ({"possible-copyright-status": "NOT_IN_COPYRIGHT"}, {"licenseurl": [CC0, CC0]}, {"rights": "No rights reserved"}):
            it = item("a")
            it["metadata"].update(extra)
            self.assertEqual(self.one(it)[0].claimed_license_name, "CC0-1.0", extra)

    def test_a_server_that_is_not_the_archives_is_never_used(self):
        for over in ({"d1": "evil.example.org"}, {"d1": "archive.org.evil.com"}, {"dir": "/../x"}, {"files": "x"}, {"files": [{"name": "a.wav", "size": "99999999999", "source": "original"}]}):
            c, net = self.one(item("w1", **over))
            self.assertEqual(c.download_url, "")
            self.assertNotIn("evil.example.org", net.hosts)

    def test_commons_categories(self):
        pages = [page(1), page(2, licence="CC BY 4.0", url="https://creativecommons.org/licenses/by-nc/4.0/"), page(3, artist=""), page(4, mime="application/pdf"), {"title": 5}]
        got = CommonsCategoryProvider(Net(categories={"Penguins in art": pages, "Penguins": []}), "image").search(AssetRequest(keywords=["penguins"]))
        self.assertEqual([(c.external_id, c.claimed_license_name) for c in got], [("1", "CC-BY-4.0"), ("2", ""), ("3", "")])

    def test_a_source_that_is_down_is_a_problem_not_a_crash(self):
        with self.assertRaises(ProviderError):
            CommonsCategoryProvider(Net(down=("commons.wikimedia.org",)), "gif").search(AssetRequest(keywords=["x"]))


@unittest.skipUnless(shutil.which("ffprobe"), "needs ffprobe")
class Hunting(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def hunt(self, net, ref=None, **kw):
        return hunt(ref or reference(), "asset-1", self.root, net, today="2026-12-26", **kw)

    def test_from_reference_to_an_indexed_file_that_waits_for_a_person(self):
        r = self.hunt(Net([item("bad", creator=""), item("other", title="Rain"), item("good")]))
        self.assertEqual([(x["title"], x["decision"]) for x in r["looked_at"]], [("Whoosh sound", "refused"), ("Rain", "passed over"), ("Whoosh sound", "taken")])
        got = r["result"]
        self.assertEqual((got["status"], got["source_url"], got["licence"], got["creator"]), ("acquired, waiting for a person", "https://archive.org/details/good", "CC0-1.0", "Maker"))
        self.assertEqual((self.root / "library" / got["path"]).read_bytes(), wav())
        self.assertIn("files/sfx/", got["path"].replace("\\", "/"))
        self.assertEqual(got["file"], "a.wav")
        rec = AssetLibrary(self.root / "library").get(got["asset_id"])
        self.assertTrue(any(e.kind == "license_page" and e.sha256 for e in rec.evidence))
        self.assertEqual(json.loads((self.root / "hunts" / f"{r['id']}.json").read_text(encoding="utf-8")), r)
        self.assertEqual(r["reference"]["url"], "https://tube.example.org/w/1")
        found = catalogue.find(self.root, "whoosh")
        self.assertEqual([(f["state"], f["usable"], f["found_for"]["at_s"]) for f in found], [("waiting for a person", False, 3.0)])
        self.assertEqual(catalogue.find(self.root, "whoosh", usable_only=True), [])

    def test_only_a_named_person_makes_it_usable_and_a_changed_file_stops_it(self):
        got = self.hunt(Net([item("good", licence=BY4)]))["result"]
        with self.assertRaises(HuntError):
            catalogue.approve(self.root, got["asset_id"], "Ana Kovač", "looked", watermark_checked=False)
        with self.assertRaises(ValueError):
            catalogue.approve(self.root, got["asset_id"], " ", "looked", watermark_checked=True)
        with self.assertRaises(HuntError):
            catalogue.approve(self.root, "nothing", "Ana Kovač", "looked", watermark_checked=True)
        self.assertEqual(catalogue.approve(self.root, got["asset_id"], "Ana Kovač", "read the source page", watermark_checked=True), "approved")
        f = catalogue.find(self.root, "whoosh", "sfx", usable_only=True)[0]
        self.assertIn("by Maker, CC-BY-4.0", f["credit"])
        Path(f["path"]).write_bytes(b"changed")
        self.assertEqual(catalogue.find(self.root, "whoosh", usable_only=True), [])

    def test_a_rejected_file_is_never_offered_again(self):
        net = Net([item("good"), item("next"), item("same bytes".replace(" ", "-"))])
        net.files[NODE + "next/a.wav"] = wav()[:-2] + b"\1\1"
        first = self.hunt(net)["result"]["asset_id"]
        with self.assertRaises(HuntError):
            catalogue.reject(self.root, first, "", "x")
        self.assertEqual(catalogue.reject(self.root, first, "viewer", "a name in the corner", watermark=True), "rejected")
        with self.assertRaises(HuntError):
            catalogue.approve(self.root, first, "Ana Kovač", "looked", watermark_checked=True)
        self.assertEqual(AssetLibrary(self.root / "library").get(first).watermark_status.value, "watermarked")
        self.assertEqual([(f["state"], f["usable"]) for f in catalogue.find(self.root, "whoosh")], [("rejected", False)])
        r = self.hunt(net)
        self.assertEqual([x["decision"] for x in r["looked_at"]], ["refused", "taken", "not needed"])
        self.assertIn("a name in the corner", r["looked_at"][0]["why"])
        self.assertNotEqual(r["result"]["asset_id"], first)

    def test_a_second_hunt_keeps_the_file_of_the_first_in_the_index(self):
        first = self.hunt(Net([item("good")]))["result"]["asset_id"]
        catalogue.approve(self.root, first, "Ana Kovač", "read the source page", watermark_checked=True)
        for _ in range(2):
            self.hunt(Net(down=("archive.org", "commons.wikimedia.org")))
        found = {f["asset_id"]: (f["usable"], f["found_for"]["reference"]) for f in catalogue.find(self.root, "whoosh")}
        self.assertEqual(found, {first: (True, "ref-0123456789ab"), "gen-sound-whoosh": (True, "ref-0123456789ab")})
        path = next((self.root / "hunts").glob("*.json"))
        path.write_text("{", encoding="utf-8")
        self.assertIn("could not be read", self.hunt(Net([item("good")]))["problems"][0])
        self.assertEqual(path.with_suffix(".damaged").read_text(encoding="utf-8"), "{")

    def test_a_contradiction_is_never_downloaded(self):
        it = item("good")
        it["metadata"]["rights"] = "All rights reserved"
        net = Net([it])
        r = self.hunt(net)
        self.assertIn("All rights reserved", r["looked_at"][0]["why"])
        self.assertFalse([u for u in net.asked if ".us.archive.org" in u])

    def test_approval_needs_a_person_and_changes_nothing_without_one(self):
        got = self.hunt(Net([item("good")]))["result"]["asset_id"]
        for name, note in (("", "x"), ("Claude", "x"), ("review agent", "x"), ("Ana Kovač", " ")):
            with self.assertRaises(HuntError):
                catalogue.approve(self.root, got, name, note, watermark_checked=True)
        self.assertEqual(AssetLibrary(self.root / "library").get(got).watermark_status.value, "unchecked")

    def test_croatian_words_make_a_file_findable_and_keep_the_approval(self):
        from asset_sources.resolver import resolve_needs
        got = self.hunt(Net([item("good")]))["result"]["asset_id"]
        catalogue.approve(self.root, got, "Ana Kovač", "read the source page", watermark_checked=True)
        need = {"need_id": "n1", "kind": "sfx", "description": "", "keywords": ["fijuk"], "duration_frames": 1}
        ask = lambda n: resolve_needs([need], workdir=self.root / n, library=self.root / "library", today="2026-12-26").outcomes[0].status  # noqa: E731
        self.assertNotEqual(ask("w1"), "satisfied")
        catalogue.add_words(self.root, got, ["fijuk", " brzi  prijelaz "])
        self.assertEqual(ask("w2"), "satisfied")
        self.assertEqual([f["usable"] for f in catalogue.find(self.root, "prijelaz")], [True])
        for bad in ([f"word{i}" for i in range(60)], ["a\x01b"], [" "]):
            with self.assertRaises(HuntError):
                catalogue.add_words(self.root, got, bad)
            self.assertEqual([f["usable"] for f in catalogue.find(self.root, "prijelaz")], [True])      # the library still opens

    def test_an_answer_of_a_strange_shape_is_a_problem_not_a_crash(self):
        for it in ({**item("a"), "metadata": {"identifier": "a", "title": {"x": 1}, "creator": 5, "licenseurl": [[1]]}}, {**item("a"), "files": [5, {"name": 3}]}):
            self.assertIn(self.hunt(Net([it]))["result"]["status"], ("made here",))
        net = Net(categories={"Whoosh": [5, {"pageid": 1, "imageinfo": 7}]})
        net._send = lambda body, kind="application/json": Net._send({"query": {"allcategories": 5, "pages": 5}} if "query" in body else body, kind)
        self.assertEqual(self.hunt(net)["result"]["status"], "made here")

    def test_the_existing_resolver_uses_an_approved_file_and_no_other(self):
        from asset_sources.resolver import resolve_needs
        got = self.hunt(Net([item("good")]))["result"]
        need = {"need_id": "n1", "kind": "sfx", "description": "whoosh sound", "keywords": ["whoosh", "sound"], "duration_frames": 1}
        ask = lambda n: resolve_needs([need], workdir=self.root / n, library=self.root / "library", today="2026-12-26").outcomes[0]  # noqa: E731
        self.assertNotEqual(ask("w1").status, "satisfied")
        catalogue.approve(self.root, got["asset_id"], "Ana Kovač", "read the source page", watermark_checked=True)
        done = ask("w2")
        self.assertEqual((done.status, done.asset_id), ("satisfied", got["asset_id"]), done)

    def test_the_exact_work_is_looked_for_first(self):
        ref = reference("music", ["calm piano"], known_as="music by Ana Example")
        r = self.hunt(Net([item("x", title="Night", creator="Ana Example")]), ref)
        self.assertEqual((r["exact_work"], r["result"]["origin"]), ("found with a usable licence", "exact work"))

    def test_an_exact_work_without_permission_is_replaced(self):
        ref = reference("music", ["calm piano"], known_as="music by Ana Example")
        r = self.hunt(Net([item("x", title="Night", creator="Ana Example", licence=""), item("y", title="Calm piano")]), ref)
        self.assertIn("not found with a usable licence", r["exact_work"])
        self.assertEqual((r["result"]["origin"], r["result"]["source_url"]), ("equivalent", "https://archive.org/details/y"))

    def test_the_reference_itself_is_refused(self):
        ref = reference(words=["ten tips"])
        r = self.hunt(Net([item("copy", title="Ten tips", creator="Someone")]), ref)
        self.assertEqual((r["looked_at"][0]["decision"], r["looked_at"][0]["why"]), ("refused", "this is the reference video itself"))
        self.assertEqual(AssetLibrary(self.root / "library").all(), [])
        near = self.hunt(Net([item("copy", title="Ten tips (HD)", creator="Someone")]), ref)
        self.assertEqual(near["looked_at"][0]["why"], "this is the reference video itself")
        c = ArchiveProvider(Net([item("q")]), "sfx", set()).search(AssetRequest(keywords=["x"]))[0]
        self.assertTrue(_is_reference(c, {**ref, "url": "https://archive.org/details/q/"}))
        ref["identified_assets"][0]["reusable_from_reference"] = True
        with self.assertRaises(HuntError):
            self.hunt(Net([]), ref)

    def test_a_file_that_is_not_what_it_says_is_not_taken(self):
        net = Net([item("good")])
        net.files[NODE + "good/a.wav"] = b"RIFF\0\0\0\0WAVEnothing useful here at all"
        r = self.hunt(net)
        self.assertEqual((r["looked_at"][0]["decision"], r["result"]["status"]), ("failed", "made here"))
        self.assertFalse(any(f["usable"] for f in catalogue.find(self.root, "whoosh") if not f["asset_id"].startswith("gen-")))

    def test_an_arrow_or_a_title_bar_is_drawn_and_kept(self):
        down = dict(down=("archive.org", "commons.wikimedia.org"))
        for words, text, name in ((("arrow", "pointing left"), "", "arrow-left"), (("arrow",), "", "arrow-right"), (("arrow",), "Dva savjeta", "title-")):
            first, again = (self.hunt(Net(**down), reference("graphic", words), text=text)["result"] for _ in range(2))
            self.assertEqual((first["status"], first["sha256"]), ("made here", again["sha256"]))
            self.assertTrue(Path(first["path"]).name.startswith(name), first["path"])
        path = self.root / "generated" / "arrow-right.png"
        path.write_bytes(b"mine")
        r = self.hunt(Net(**down), reference("graphic", ("arrow",)))
        self.assertNotEqual(r["result"]["status"], "made here")
        self.assertTrue(any("OUTPUT_EXISTS" in p for p in r["problems"]))
        self.assertEqual(path.read_bytes(), b"mine")

    def test_without_a_source_a_simple_original_is_made(self):
        r = self.hunt(Net(down=("archive.org", "commons.wikimedia.org")))
        self.assertEqual((len(r["problems"]), r["result"]["status"], r["result"]["path"]), (2, "made here", "generated/sound-whoosh.wav"))
        f = catalogue.find(self.root, "whoosh", usable_only=True)[0]
        self.assertTrue(f["usable"] and Path(f["path"]).is_file())
        Path(f["path"]).write_bytes(b"x")
        self.assertEqual(catalogue.find(self.root, "whoosh")[0]["state"], "missing or changed")

    def test_nothing_is_made_up_when_nothing_fits(self):
        r = self.hunt(Net([]), reference("video", ["evening sky"]))
        self.assertEqual((r["result"]["status"], catalogue.find(self.root)), ("not found", []))

    def test_a_damaged_hunt_record_is_named(self):
        (self.root / "hunts").mkdir()
        (self.root / "hunts" / "x.json").write_text("{", encoding="utf-8")
        self.assertEqual(catalogue.hunts(self.root), ([], ["x.json"]))

    def test_running_again_downloads_nothing_twice(self):
        net = Net([item("good")])
        first = self.hunt(net)
        n = len(net.asked)
        self.assertEqual(self.hunt(net)["result"]["asset_id"], first["result"]["asset_id"])
        self.assertNotIn(NODE + "good/a.wav", net.asked[n:])


class Originals(unittest.TestCase):
    def test_every_sound_is_clean_short_and_always_the_same(self):
        with tempfile.TemporaryDirectory() as d:
            for name in originals.SOUNDS:
                a, b = originals.make_sound(name, Path(d) / "a.wav").read_bytes(), originals.make_sound(name, Path(d) / "b.wav").read_bytes()
                self.assertEqual(a, b)
                with wave.open(str(Path(d) / "a.wav")) as w:
                    x = struct.unpack(f"<{w.getnframes()}h", w.readframes(w.getnframes()))
                    self.assertTrue(0.04 < len(x) / w.getframerate() < 2.1)
                self.assertTrue(20000 < max(map(abs, x)) < 24000, name)
                self.assertLess(max(abs(x[0]), abs(x[-1])), 1500, name)
        self.assertEqual((originals.sound_for(["soft whoosh"]), originals.sound_for(["rain"])), ("whoosh", None))


if __name__ == "__main__":
    unittest.main()
