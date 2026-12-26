"""Offline tests for topic_sources (T-TSR-001). Feeds are made up; no test touches the network."""
import contextlib
import datetime as dt
import io
import json
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from research_providers import Response
from source_reading import Answer, Web
from topic_sources import FeedError, RegistryError, Store, collect, health, load_sources, parse_feed, schedule
from topic_sources.__main__ import main
from topic_sources.feeds import clean_url, plain, traffic, utc

NOW = dt.datetime(2026, 12, 25, 12, 0, tzinfo=dt.timezone.utc)
XML = {"content-type": "application/rss+xml; charset=utf-8"}
ITEM_FIELDS = {"schema", "id", "source", "kind", "title", "summary", "url", "publisher", "author", "language", "region", "category", "published", "collected_at",
               "signals", "references", "provenance"}


def source(sid="a", **more):
    return {"id": sid, "name": sid.upper(), "adapter": "feed", "address": f"https://{sid}.example.org/feed", "gives": "", "access": "public", "kind": "article",
            "language": "en", "region": "", "category": "science", "reliability": "publisher", "update_every": "", "min_interval_s": 600, "limits": "",
            "on_failure": "", "enabled": True, "why": "", "tested": None, **more}


def entry(title="Oyster mushrooms", link="https://news.example.org/1", date="Fri, 25 Dec 2026 10:00:00 +0100", more=""):
    return f"<item><title>{title}</title><link>{link}</link><pubDate>{date}</pubDate>{more}</item>"


def rss(*items, head=""):
    return f"""<?xml version="1.0" encoding="UTF-8"?><rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:media="http://search.yahoo.com/mrss/"
      xmlns:ht="https://trends.google.com/trending/rss"><channel><title>F</title><link>https://news.example.org/</link>{head}{''.join(items)}</channel></rss>""".encode()


def parse(body, src=None, **kw):
    return parse_feed(body, src or source(), feed_url="https://a.example.org/feed", now=NOW, **kw)


class FakeNet:
    """url -> bytes (a feed), Answer, or an exception; anything else is 404, so robots.txt allows."""

    def __init__(self, pages):
        self.pages, self.calls = pages, []

    def get(self, url, headers, *, timeout_s, max_bytes):
        self.calls.append(url)
        a = self.pages.get(url, Answer(404))
        if isinstance(a, Exception):
            raise a
        return a if isinstance(a, Answer) else Answer(200, XML, a)


class FeedTests(unittest.TestCase):
    def refused(self, code, body, **kw):
        with self.assertRaises(FeedError) as cm:
            parse(body, **kw)
        self.assertEqual(cm.exception.code, code)

    def test_rss(self):
        got = parse(rss(entry("Oyster &amp;amp; <![CDATA[<b>straw</b>]]>", "/1?utm_source=x&amp;id=7#top",
                              more="<media:title>wrong</media:title><guid isPermaLink='false'>g1</guid><dc:creator>Ana</dc:creator>"
                                   "<description>&lt;p&gt;One&lt;/p&gt;&lt;script&gt;bad()&lt;/script&gt;&lt;p&gt;two&lt;/p&gt;</description>")))
        x = got.items[0]
        self.assertEqual(set(x), ITEM_FIELDS)
        self.assertEqual((x["title"], x["summary"], x["author"], x["url"]), ("Oyster & straw", "One two", "Ana", "https://news.example.org/1?id=7"))
        self.assertEqual((x["published"], x["collected_at"], x["publisher"]), ("2026-12-25T09:00:00Z", "2026-12-25T12:00:00Z", "A"))
        self.assertEqual((x["provenance"]["address"], x["provenance"]["guid"]), ("/1?utm_source=x&id=7#top", "g1"))
        self.assertRegex(x["id"], r"^i-[0-9a-f]{16}$")

    def test_atom(self):
        body = b"""<feed xmlns="http://www.w3.org/2005/Atom" xml:base="https://blog.example.org/x/"><title>F</title>
          <entry><title type="html">Lion&#39;s &lt;i&gt;mane&lt;/i&gt;</title><id>tag:1</id><link rel="self" href="https://blog.example.org/api"/><link href="post"/>
            <author><name>Iva</name></author><published>2026-12-24T23:30:00-05:00</published><summary type="html">&lt;b&gt;Hi&lt;/b&gt;</summary></entry>
          <entry><title>a &lt;b&gt; c</title><id>tag:2</id><updated>2026-12-24T10:00:00Z</updated></entry></feed>"""
        got = parse(body)
        a, b = got.items
        self.assertEqual((a["title"], a["url"], a["author"], a["published"], a["summary"]), ("Lion's mane", "https://blog.example.org/x/post", "Iva", "2026-12-25T04:30:00Z", "Hi"))
        self.assertEqual((b["title"], b["url"], b["published"]), ("a <b> c", "", None))        # changed on a day is not published on it
        self.assertEqual(got.problems["without a date"], 1)

    def test_rdf(self):
        body = b"""<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" xmlns="http://purl.org/rss/1.0/" xmlns:dc="http://purl.org/dc/elements/1.1/">
          <channel rdf:about="https://r.example.org/"><title>F</title><link>https://r.example.org/</link></channel>
          <item rdf:about="https://r.example.org/9"><title>Spores</title><link>https://r.example.org/9</link><dc:date>2026-12-20</dc:date></item></rdf:RDF>"""
        x = parse(body).items[0]
        self.assertEqual((x["title"], x["url"], x["published"]), ("Spores", "https://r.example.org/9", "2026-12-20"))

    def test_google_trends(self):
        trend = lambda words, n: (f"<item><title>{words}</title><ht:approx_traffic>{n}</ht:approx_traffic><link>https://trends.google.com/trending/rss?geo=HR</link>"
                                  "<pubDate>Fri, 25 Dec 2026 03:00:00 -0800</pubDate><ht:news_item><ht:news_item_title>Snow falls</ht:news_item_title>"
                                  "<ht:news_item_url>https://n.example.org/s</ht:news_item_url><ht:news_item_source>N</ht:news_item_source></ht:news_item></item>")
        src = source(adapter="google_trends", kind="search_trend", region="HR", address="https://trends.google.com/trending/rss?geo=HR")
        got = parse(rss(trend("snijeg", "200+"), trend("bura", "lots")), src)
        a, b = got.items
        self.assertNotEqual(a["id"], b["id"])
        self.assertEqual((a["url"], a["references"], a["summary"]), ("", ["https://n.example.org/s"], "Snow falls (N)"))
        self.assertEqual({k: a["signals"][0][k] for k in ("name", "value", "at_least", "unit", "day")},
                         {"name": "search_traffic", "value": 200, "at_least": True, "unit": "searches", "day": None})
        self.assertEqual((b["signals"], got.problems["without a readable number of searches"]), ([], 1))
        self.assertEqual([traffic(x) for x in ("2K+", "1.5M", "10,000+", "1.000+", "", "many")], [2000, 1_500_000, 10_000, 1000, None, None])

    def test_dates_are_never_guessed(self):
        for text, want in (("Fri, 25 Dec 2026 10:00:00 GMT", "2026-12-25T10:00:00Z"), ("25 Dec 2026 10:00:00 CET", "2026-12-25T09:00:00Z"),
                           ("Fri, 25 Dec 2026 10:00:00 -0000", "2026-12-25T10:00:00Z"), ("2026-12-25T10:00:00.5+01:00", "2026-12-25T09:00:00Z"), ("2026-12-25", "2026-12-25")):
            with self.subTest(text=text):
                self.assertEqual(utc(text, NOW), (want, ""))
        for text, wrong in (("", "without a date"), ("yesterday", "with an unreadable date"), ("Thu, 31 Feb 2026 10:00:00 GMT", "with an unreadable date"),
                            ("2026-12-25T10:00:00", "with a date without a time zone"), ("Fri, 25 Dec 2026 10:00:00 XYZ", "with a date without a time zone"),
                            ("2027-01-25T10:00:00Z", "with a date in the future"), ("Thu, 01 Jan 1970 00:00:00 GMT", "with an impossible date"),
                            ("0001-01-01T00:00:00+05:00", "with an unreadable date")):
            with self.subTest(text=text):
                self.assertEqual(utc(text, NOW), (None, wrong))

    def test_addresses(self):
        base = "https://x.example.org/a/"
        for raw, want in (("b?utm_medium=rss&CMP=1&q=%C5%A1&fbclid=2", "https://x.example.org/a/b?q=%C5%A1"), ("//y.example.org/z", "https://y.example.org/z"),
                          ("http://y.example.org/", ""), ("javascript:alert(1)", ""), ("https://127.0.0.1/", ""), ("https://y.example.org/?api_key=abc", ""), ("", "")):
            with self.subTest(raw=raw):
                self.assertEqual(clean_url(raw, base), want)

    def test_each_thing_once_and_titles_are_needed(self):
        got = parse(rss(entry(), entry("Again", "https://news.example.org/1?utm_source=b"), entry("G", "https://news.example.org/2", more="<guid>k</guid>"),
                        entry("G", "https://news.example.org/3", more="<guid>k</guid>"), entry("  "), entry("<![CDATA[<img src='x'>]]>")))
        self.assertEqual([x["title"] for x in got.items], ["Oyster mushrooms", "G"])
        self.assertEqual((got.problems["left out, twice in the feed"], got.problems["left out, without a title"]), (2, 2))

    def test_an_email_is_not_kept_as_author(self):
        a, b = parse(rss(entry(more="<author>x@example.org (Ana Anić)</author>"), entry(link="https://news.example.org/2", more="<author>x@example.org</author>"))).items
        self.assertEqual((a["author"], b["author"]), ("Ana Anić", ""))

    def test_what_is_no_feed_is_refused_with_a_reason(self):
        self.refused("HTML_NOT_FEED", b"\n<!DOCTYPE html><html><body>Consent</body></html>")
        self.refused("XML_DOCTYPE", b'<?xml version="1.0"?><!DOCTYPE rss [<!ENTITY a "b">]><rss><channel/></rss>')
        self.refused("MALFORMED", rss(entry())[:-20])
        self.refused("MALFORMED", b"\xff\xfe<\x00r\x00")
        self.refused("EMPTY_ANSWER", b"  ")
        self.refused("NOT_A_FEED", b"<opml><body/></opml>")

    def test_a_doctype_quoted_in_an_entry_is_taken_out_and_a_real_one_is_not_hidden(self):
        got = parse(rss(entry(more="<description><![CDATA[<!DOCTYPE html PUBLIC 'x'><html><p>Text</p></html>]]></description>")))
        self.assertEqual(got.items[0]["summary"], "Text")
        self.refused("XML_DOCTYPE", b'<!DOCTYPE rss [<!ENTITY a "<![CDATA[x]]>">]><rss><channel/></rss>')
        self.refused("XML_DOCTYPE", b"<!--<![CDATA[--><!DOCTYPE rss [<!ENTITY a 'b'>]><!--]]>--><rss><channel/></rss>")
        self.refused("XML_DOCTYPE", rss(entry(more="<description><![CDATA[<!<!doctype a>doctype b>]]></description>")))

    def test_hostile_text_costs_no_time(self):
        n = 200_000
        cdata = rss(entry()).replace(b"</channel>", b"<![CDATA[" * (n // 9) + b"</channel>")
        many = lambda text: rss(*(entry(f"T{i}", f"https://news.example.org/{i}", more=f"<description><![CDATA[{text}]]></description>") for i in range(20)))
        bodies = {"comments": b"<!---->" * (n // 7), "open comments": b"<!--" * (n // 4), "cdata": cdata, "declarations": b"<!" + b" " * n, "xml": b"<?xml " + b" " * n,
                  "spaces": rss(entry(more=f"<description>x{' ' * n}y</description>")), "title": rss(entry("a " * (n // 2))), "date": rss(entry(date="1 " * (n // 2))),
                  "address": rss(entry(link="https://news.example.org/" + "a" * n)), "footers": many("The post " * 1100), "tags": many("&lt;" * 2500),
                  "html comments": many("<!--" * 2500), "brackets": many("<a " * 3300), "footer ends": many(" appeared first on " * 550)}
        for name, body in bodies.items():
            with self.subTest(name=name):
                start = time.perf_counter()
                with contextlib.suppress(FeedError):
                    parse(body)
                self.assertLess(time.perf_counter() - start, 2.0)

    def test_text_that_was_escaped_twice(self):
        self.assertEqual(plain("&lt;p&gt;One &amp;lt;b&amp;gt;two&amp;lt;/b&amp;gt;&lt;/p&gt;&lt;script&gt;a()&lt;/script&gt; 3 &lt; 4", 100), "One two 3 < 4")

    def test_an_absurd_number_costs_only_itself(self):
        src = source(adapter="google_trends", kind="search_trend")
        got = parse(rss(*(entry(t, more=f"<ht:approx_traffic>{n}</ht:approx_traffic>") for t, n in (("a", "9" * 5000), ("b", "200+")))), src)
        self.assertEqual([[s["value"] for s in x["signals"]] for x in got.items], [[], [200]])

    def test_different_stories_that_share_an_address_or_a_guid(self):
        got = parse(rss(entry("v1", "https://news.example.org/log#v1"), entry("v2", "https://news.example.org/log#v2"), entry("V2", "https://news.example.org/log#rss"),
                        entry("x", "", more="<guid>same</guid>"), entry("y", "", more="<guid>same</guid>"), entry("y", "", more="<guid>same</guid>")))
        self.assertEqual([x["title"] for x in got.items], ["v1", "v2", "x", "y"])
        with tempfile.TemporaryDirectory() as folder:
            for again in (4, 0):
                self.assertEqual(Store(folder).add(got.items, NOW), again)
            self.assertEqual(len({x["id"] for x in Store(folder).items()}), 4)

    def test_an_address_that_is_not_kept_joins_no_other_story(self):
        page = "http://radio.example.org/episodes"
        got = parse(rss(entry("One", page, more="<guid>1</guid>"), entry("Two", page, more="<guid>2</guid>"), entry("Two", page))).items
        self.assertEqual([(x["title"], x["url"]) for x in got], [("One", ""), ("Two", "")])
        with tempfile.TemporaryDirectory() as folder:
            store = Store(folder)
            self.assertEqual((store.add(got, NOW), store.add(got, NOW), store.add(parse(rss(entry("Two", page)), source("b")).items, NOW)), (2, 0, 1))

    def test_an_older_encoding_is_read_when_it_is_named(self):
        body = rss(entry("Šumske gljive")).decode().replace("UTF-8", "windows-1250").encode("windows-1250")
        self.assertEqual(parse(body).items[0]["title"], "Šumske gljive")

    def test_markup_is_removed_but_not_signs(self):
        self.assertEqual(plain("<p>5 < 6 &amp; x<br>y</p>", 100), "5 < 6 & x y")
        self.assertEqual(plain("<p>Build it.</p><p>The post <a>Build</a> appeared first on <a>Make</a>.</p>", 100), "Build it.")


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir, self.now = Path(tmp.name), NOW

    def run_with(self, pages, *sources, store=None, views=None, **kw):
        self.net, t = FakeNet(pages), [0.0]
        web = Web(self.net, clock=lambda: t[0], sleep=lambda s: t.__setitem__(0, t[0] + s), pdf=False, wall=lambda: self.now.timestamp(), **kw)
        return collect(store or Store(self.dir), sources, web=web, views=views, now=lambda: self.now)

    def later(self, seconds=700):
        self.now += dt.timedelta(seconds=seconds)


class StoreTests(Case):
    def items(self, *titles, src=None):
        return parse(rss(*(entry(t, f"https://news.example.org/{t}") for t in titles)), src).items

    def test_a_second_sight_is_an_observation_not_a_second_item(self):
        s = Store(self.dir)
        self.assertEqual(s.add(self.items("a", "b"), NOW), 2)
        self.assertEqual(s.add(self.items("b", "c"), NOW + dt.timedelta(hours=1)), 1)
        got = {x["title"]: x for x in Store(self.dir).items()}
        self.assertEqual(sorted(got), ["a", "b", "c"])
        self.assertEqual((got["b"]["first_seen"], got["b"]["last_seen"]), ("2026-12-25T12:00:00Z", "2026-12-25T13:00:00Z"))
        self.assertEqual([o["at"] for o in s.observations(got["b"]["id"])], ["2026-12-25T12:00:00Z", "2026-12-25T13:00:00Z"])
        self.assertEqual(len(s.items(since="2026-12-25T12:30:00Z")), 2)
        self.assertEqual({x["last_seen"] for x in s.items(until="2026-12-25T12:30:00Z")}, {"2026-12-25T12:00:00Z"})
        self.assertEqual(len(s.items(until="2026-12-25")), 3)
        self.assertEqual(s.observations("i-none"), [])

    def test_the_same_address_in_another_feed_is_the_same_item(self):
        s = Store(self.dir)
        s.add(self.items("a"), NOW)
        self.assertEqual(s.add(self.items("a", src=source("b")), NOW), 0)
        self.assertEqual([x["source"] for x in s.items()], ["a"])

    def test_a_changed_title_keeps_the_item(self):
        s = Store(self.dir)
        s.add(parse(rss(entry("Old"))).items, NOW)
        s.add(parse(rss(entry("New"))).items, NOW)
        self.assertEqual([x["title"] for x in s.items()], ["New"])

    def test_old_numbers_do_not_look_current(self):
        s = Store(self.dir)
        for hours, signals in ((0, [{"name": "search_traffic", "value": 5000}]), (72, [])):
            s.add([{**x, "signals": signals} for x in self.items("a")], NOW + dt.timedelta(hours=hours))
        x, = s.items()
        self.assertEqual((x["collected_at"], x["signals"]), ("2026-12-28T12:00:00Z", []))
        self.assertEqual([len(o["signals"]) for o in s.observations(x["id"])], [1, 0])

    def test_a_line_cut_off_by_a_crash_is_skipped_and_nothing_is_glued_to_it(self):
        Store(self.dir).add(self.items("a", "b"), NOW)
        path = self.dir / "items.jsonl"
        path.write_bytes(path.read_bytes()[:-40])
        s = Store(self.dir)
        self.assertEqual(([x["title"] for x in s.items()], s.broken_lines), (["a"], 1))
        self.assertEqual(s.add(self.items("b", "c"), NOW), 2)
        for again in (s, Store(self.dir)):
            self.assertEqual((sorted(x["title"] for x in again.items()), again.broken_lines), (["a", "b", "c"], 1))

    def test_foreign_lines_do_not_break_it(self):
        s = Store(self.dir)
        s.add(self.items("a"), NOW)
        with open(self.dir / "items.jsonl", "ab") as fh:
            fh.write(b'[]\n{"at":"x"}\n\xff\n{"at":"2026-12-25T12:00:00Z","id":"i-unknown","signals":[]}\n')
        s = Store(self.dir)
        self.assertEqual((len(s.items()), s.broken_lines), (1, 4))

    def test_two_writers_at_once(self):
        names = [f"t{i}" for i in range(12)]
        new = []

        def work():
            s = Store(self.dir)
            new.append(sum(s.add(self.items(n, *names), NOW) for n in names))
        threads = [threading.Thread(target=work) for _ in range(4)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        s = Store(self.dir)
        self.assertEqual((len(s.items()), s.broken_lines, sum(new)), (12, 0, 12))


class CollectTests(Case):
    def test_one_failing_source_does_not_stop_the_others(self):
        many = {"https://down.example.org/feed": TimeoutError(), "https://busy.example.org/feed": Answer(429, {"retry-after": "7200"}),
                "https://gone.example.org/feed": Answer(503), "https://page.example.org/feed": Answer(200, {"content-type": "text/html"}, b"<!doctype html><html></html>"),
                "https://bad.example.org/feed": b"<rss><channel>", "https://empty.example.org/feed": rss(), "https://doctype.example.org/feed": b"<!DOCTYPE rss><rss/>",
                "https://pic.example.org/feed": Answer(200, {"content-type": "image/png"}, b"x"), "https://ok.example.org/feed": rss(entry()),
                "https://no.example.org/robots.txt": Answer(200, {}, b"User-agent: *\nDisallow: /")}
        run = self.run_with(many, *(source(x) for x in ("down", "busy", "gone", "page", "bad", "empty", "doctype", "pic", "no", "ok")))
        self.assertEqual({k: v["state"] for k, v in run["sources"].items()}, {
            "down": "unavailable", "busy": "rate_limited", "gone": "unavailable", "page": "unavailable", "bad": "unavailable", "empty": "degraded",
            "doctype": "unavailable", "pic": "unavailable", "no": "forbidden", "ok": "operational"})
        self.assertTrue(all(x["reason"] for x in run["sources"].values()))
        self.assertIn("web page instead of a feed", run["sources"]["page"]["reason"])
        self.assertNotIn("https://no.example.org/feed", self.net.calls)
        self.assertEqual(self.net.calls.count("https://busy.example.org/feed"), 1)
        self.assertTrue(run["finished_at"])

    def test_a_fault_in_an_adapter_is_the_state_of_one_source(self):
        run = self.run_with({"https://ok.example.org/feed": rss(entry())}, source("odd", adapter="wikipedia_views", address="xx"), source("ok"))
        self.assertEqual([run["sources"][x]["state"] for x in ("odd", "ok")], ["unavailable", "operational"])

    def test_the_wish_of_a_busy_site_holds_for_the_next_run(self):
        self.run_with({"https://a.example.org/feed": Answer(429, {"retry-after": "7200"})}, source())
        self.later(3600)
        run = self.run_with({"https://a.example.org/feed": rss(entry())}, source())
        self.assertEqual((self.net.calls, run["sources"]["a"]["state"]), ([], "rate_limited"))
        self.later(3700)
        self.assertEqual(self.run_with({"https://a.example.org/feed": rss(entry())}, source())["sources"]["a"]["state"], "operational")

    def test_a_busy_site_that_names_no_pause_is_left_alone_for_an_hour(self):
        self.run_with({"https://a.example.org/feed": Answer(429)}, source())
        self.later(3500)
        self.run_with({}, source())
        self.assertEqual(self.net.calls, [])
        self.later(200)
        self.run_with({}, source())
        self.assertIn("https://a.example.org/feed", self.net.calls)

    def test_a_pause_asked_for_with_robots_txt_holds(self):
        for status, state in ((429, "rate_limited"), (503, "unavailable")):
            with self.subTest(status=status):
                sid = f"s{status}"
                run = self.run_with({f"https://{sid}.example.org/robots.txt": Answer(status, {"retry-after": "86400"})}, source(sid))
                self.assertEqual(run["sources"][sid]["state"], state)
                self.later(80_000)
                self.run_with({}, source(sid))
                self.assertEqual(self.net.calls, [])
                self.later(7000)
                self.run_with({}, source(sid))
                self.assertEqual(len(self.net.calls), 2)

    def test_a_pause_wikimedia_asks_for_holds(self):
        calls = []

        class Busy:
            def get(self, url, headers, *, timeout_s, max_bytes):
                calls.append(url)
                return Response(429, {"retry-after": "86400"}, b"")
        both = [source(f"w{e}", adapter="wikipedia_views", address=e, kind="article_views") for e in ("hr", "en")]
        run = self.run_with({}, *both, views=Busy())
        self.assertEqual(([x["state"] for x in run["sources"].values()], len(calls)), (["rate_limited"] * 2, 1))
        self.later(80_000)
        self.run_with({}, *both, views=Busy())
        self.assertEqual(len(calls), 1)
        self.later(7000)
        self.run_with({}, *both, views=Busy())
        self.assertEqual(len(calls), 2)

    def test_a_hostile_feed_does_not_keep_the_next_source_from_being_asked(self):
        start = time.perf_counter()
        for i, body in enumerate((b"<!---->" * 60_000, b"<rss><channel>" + b"<![CDATA[" * 40_000, rss(entry(more=f"<description>x{' ' * 400_000}y</description>")))):
            run = self.run_with({f"https://bad{i}.example.org/feed": body, f"https://ok{i}.example.org/feed": rss(entry(link=f"https://news.example.org/ok{i}"))},
                                source(f"bad{i}"), source(f"ok{i}"))
            self.assertEqual(run["sources"][f"ok{i}"]["state"], "operational")
        self.assertLess(time.perf_counter() - start, 5.0)

    def test_a_small_budget_reaches_all_sources_in_turn(self):
        pages = {f"https://{x}.example.org/feed": rss(entry(link=f"https://news.example.org/{x}")) for x in "abc"}
        asked = []
        for _ in range(4):
            run = self.run_with(pages, *map(source, "abc"), max_requests=3)
            asked.append([k for k, v in run["sources"].items() if v["asked"]])
            self.later()
        self.assertEqual(asked, [["a"], ["b"], ["c"], ["a"]])

    def test_not_due_yet_keeps_the_previous_result(self):
        pages = {"https://a.example.org/feed": rss(entry())}
        self.run_with(pages, source())
        self.later(60)
        x = self.run_with(pages, source())["sources"]["a"]
        self.assertEqual((self.net.calls, x["state"], x["items"], x["new_items"], x["asked"]), ([], "operational", 1, 0, False))
        self.assertIn("not due before 2026-12-25T12:10:00Z", x["reason"])
        self.later()
        self.assertEqual(self.run_with(pages, source())["sources"]["a"]["new_items"], 0)
        self.assertEqual(len(Store(self.dir).items()), 1)
        self.assertEqual(len(Store(self.dir).runs()), 3)

    def test_search_trends_of_other_countries_keep_their_country(self):
        trends = {s["id"]: s for s in load_sources() if s["adapter"] == "google_trends"}
        self.assertEqual({i: s["region"] for i, s in trends.items()}, {f"google-trends-{r.lower()}": r for r in ("HR", "US", "GB", "BA", "RS")})
        for s in trends.values():
            self.assertTrue(s["address"].endswith("geo=" + s["region"]))

    def test_a_source_that_may_not_be_asked_is_never_asked(self):
        closed = [x for x in load_sources() if x["adapter"] == "none"]
        self.assertEqual({x["id"] for x in closed}, {"reddit", "youtube-channel-feeds", "youtube-data-api", "tiktok-creative-center"})
        run = self.run_with({}, *closed)
        self.assertEqual(self.net.calls, [])
        self.assertEqual({k: v["state"] for k, v in run["sources"].items()}, {"reddit": "forbidden", "youtube-channel-feeds": "forbidden", "youtube-data-api": "not_configured",
                                                                                 "tiktok-creative-center": "not_configured"})

    def test_the_budget_ends_a_run_and_is_not_the_fault_of_a_source(self):
        pages = {f"https://{x}.example.org/feed": rss(entry(link=f"https://news.example.org/{x}")) for x in "abc"}
        run = self.run_with(pages, *map(source, "abc"), max_requests=3)
        self.assertEqual([run["sources"][x]["state"] for x in "abc"], ["operational", "not_tested", "not_tested"])
        self.assertIn("are used up", run["sources"]["b"]["reason"])

    def test_most_viewed_articles(self):
        class Api:
            def get(self, url, headers, *, timeout_s, max_bytes):
                return Response(200, {}, json.dumps({"items": [{"articles": [{"article": "Bukovača_(gljiva)", "views": 321}, {"article": "Glavna_stranica", "views": 9}]}]}).encode())
        src = source("w", adapter="wikipedia_views", address="hr", kind="article_views")
        run = self.run_with({}, src, views=Api())
        x, = Store(self.dir).items()
        self.assertEqual((run["sources"]["w"]["state"], x["title"], x["published"]), ("operational", "Bukovača (gljiva)", None))
        self.assertEqual(x["url"], "https://hr.wikipedia.org/wiki/Bukova%C4%8Da_%28gljiva%29")
        self.assertEqual((x["signals"][0]["value"], x["signals"][0]["day"], set(x)), (321, "2026-12-24", ITEM_FIELDS | {"first_seen", "last_seen"}))

    def test_health_follows_what_happened(self):
        def state():
            return health(Store(self.dir), [source()])["a"]
        good, bad = {"https://a.example.org/feed": rss(entry())}, {"https://a.example.org/feed": Answer(500)}
        self.assertEqual((state()["state"], state()["last_success"]), ("not_tested", None))
        self.run_with(good, source())
        self.assertEqual((state()["state"], state()["last_success"]), ("operational", "2026-12-25T12:00:00Z"))
        self.later()
        self.run_with(bad, source())
        self.assertEqual((state()["state"], state()["last_success"]), ("unavailable", "2026-12-25T12:00:00Z"))
        for want in ["degraded"] * 4 + ["operational"]:
            self.later()
            self.run_with(good, source())
            self.assertEqual(state()["state"], want)
        self.later()
        self.run_with({"https://a.example.org/feed": rss(entry(date="soon"))}, source())
        self.assertEqual((state()["state"], state()["reason"]), ("degraded", "1 items; 1 with an unreadable date"))

    def test_a_run_that_was_cut_off_is_told_as_such(self):
        s = Store(self.dir)
        s.log("start", "r-1", NOW)
        s.claim("a", 600, "r-1", NOW)
        self.assertEqual(Store(self.dir).runs(), [{"run_id": "r-1", "started_at": "2026-12-25T12:00:00Z", "finished_at": None, "sources": {}}])
        self.assertIsNotNone(Store(self.dir).claim("a", 600, "r-2", NOW))


class RegistryAndCliTests(Case):
    def cli(self, *args, **kw):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(list(args), **kw)
        return code, out.getvalue(), err.getvalue()

    def own(self, **change):
        path = self.dir / "own.json"
        path.write_text(json.dumps([{**source("mine"), **change}]), encoding="utf-8")
        return str(path)

    def test_own_feeds(self):
        self.assertEqual(load_sources(self.own())[-1]["id"], "mine")
        for change in ({"address": "http://x.example.org/feed"}, {"address": "https://127.0.0.1/"}, {"id": "reddit"}, {"id": "../x"}, {"adapter": "none"}, {"min_interval_s": 1},
                       {"kind": "x"}, {"extra": 1}, {"language": None}, {"access": "forbidden by robots.txt"}):
            with self.subTest(change=change), self.assertRaises(RegistryError):
                load_sources(self.own(**change))

    def test_commands_and_exit_codes(self):
        store, feeds = str(self.dir / "s"), self.own()
        net = lambda body: Web(FakeNet({"https://mine.example.org/feed": body}), sleep=lambda s: None, pdf=False)
        collect_ = ("collect", "--store", store, "--feeds", feeds, "--only", "mine")
        self.assertEqual(self.cli(*collect_, web=net(b"<x"))[0], 3)
        self.assertEqual(self.cli(*collect_, web=net(rss(entry())))[0], 0)                     # not due: nothing was asked, nothing failed
        code, out, _ = self.cli("health", "--store", store, "--feeds", feeds, "--json")
        self.assertEqual((code, json.loads(out)["mine"]["state"], json.loads(out)["reddit"]["state"]), (0, "unavailable", "forbidden"))
        self.assertEqual(self.cli("collect", "--store", store, "--only", "nobody")[0], 2)
        self.assertEqual(self.cli("health", "--store", str(self.dir / "none"))[0], 2)
        self.assertIn("google-trends-hr", self.cli("sources")[1])

    def test_a_log_file_takes_what_would_be_printed(self):
        log = self.dir / "s" / "last.txt"
        code, out, err = self.cli("collect", "--store", str(self.dir / "s"), "--feeds", self.own(), "--only", "mine", "--log", str(log),
                                  web=Web(FakeNet({}), sleep=lambda s: None, pdf=False))
        self.assertEqual((code, out, err), (3, "", ""))
        self.assertRegex(log.read_text(encoding="utf-8"), r"^started 20[\s\S]*mine[\s\S]*\nfinished 20\S+Z, exit code 3\n$")
        with mock.patch("topic_sources.__main__.collect", side_effect=RuntimeError("broken")):
            self.assertEqual(self.cli("collect", "--store", str(self.dir / "s"), "--log", str(log))[0], 2)
        self.assertIn("RuntimeError: broken", log.read_text(encoding="utf-8"))
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            self.cli("collect", "--store", str(self.dir / "s"), "--log", str(self.dir / "s" / "runs.jsonl"))
        self.assertIn("last run that brought something never", self.cli("health", "--store", str(self.dir / "s"), "--feeds", self.own())[1])


class FakeWindows:
    """The Task Scheduler: one place for one name."""

    def __init__(self, xml=None, result=schedule.NEVER_RUN, last=None, state="Ready", takes=True):
        self.xml, self.result, self.last, self.state, self.takes, self.calls = xml, result, last, state, takes, []

    def __call__(self, command):
        self.calls.append(command[0] + " " + command[1])
        done = lambda code=0, out="": types.SimpleNamespace(returncode=code, stdout=out, stderr="" if not code else "refused")
        if command[0] == "powershell":
            return done(out=json.dumps(self.xml and {"xml": self.xml, "state": self.state, "last": self.last, "next": "2026-12-27T11:00:00Z", "result": self.result}))
        if not self.takes:
            return done(1)
        self.xml = Path(command[command.index("/XML") + 1]).read_text(encoding="utf-16") if command[1] == "/Create" else None
        return done()


class ScheduleTests(Case):
    def setUp(self):
        super().setUp()
        self.home = self.dir / "studio & co" / "orchestrator"
        self.home.mkdir(parents=True)
        (self.home.parent / ".git").mkdir()
        self.python = self.dir / "python.exe"
        (self.dir / "pythonw.exe").write_bytes(b"")
        p = mock.patch.object(schedule.sys, "executable", str(self.python))
        p.start()
        self.addCleanup(p.stop)
        self.store = self.dir / "my store"

    def on(self, windows, **kw):
        return schedule.turn_on(self.store, run=windows, today=dt.date(2026, 12, 26), folder=self.home, **kw)

    def test_on_twice_is_one_entry(self):
        w = FakeWindows()
        self.assertEqual(self.on(w)["store"], str(self.store.resolve()))
        found = self.on(w, times=("07:30",))
        self.assertEqual((found["program"], found["folder"]), (str(self.dir / "pythonw.exe"), str(self.home)))
        self.assertEqual((w.xml.count("<CalendarTrigger>"), "T07:30:00" in w.xml, "IgnoreNew" in w.xml, "<StartWhenAvailable>true" in w.xml), (1, True, True, True))
        self.assertIn("--log", found["arguments"])
        self.assertEqual((schedule.turn_off(w), schedule.turn_off(w)), (True, False))
        self.assertTrue(self.store.is_dir(), "the store stays")

    def test_what_is_refused(self):
        foreign = FakeWindows()
        self.on(foreign)
        foreign.xml = foreign.xml.replace("topic_sources collect", "something else")
        before = foreign.xml
        for act in (lambda: self.on(foreign), lambda: schedule.turn_off(foreign)):
            with self.assertRaises(RegistryError):
                act()
        self.assertEqual((foreign.xml, schedule.status(foreign)["active"]), (before, False))
        for times in ((), ("25:00",), ("12:00", "12:00"), ("noon",)):
            with self.subTest(times), self.assertRaises(RegistryError):
                self.on(FakeWindows(), times=times)
        with self.assertRaises(RegistryError):
            self.on(FakeWindows(takes=False))
        self.store = self.dir / "100%OS%"
        with self.assertRaisesRegex(RegistryError, "with %"):
            self.on(FakeWindows())
        (self.home.parent / ".git").rmdir()
        (self.home.parent / ".git").write_text("gitdir: elsewhere", encoding="utf-8")
        with self.assertRaisesRegex(RegistryError, "worktree"):
            self.on(FakeWindows())
        with self.assertRaisesRegex(RegistryError, "could not be asked"):
            schedule.read(lambda command: types.SimpleNamespace(returncode=1, stdout="", stderr="no access"))

    def test_status_tells_what_really_happened(self):
        status = lambda w: schedule.status(w, self.now)

        def log(text):
            (self.store / schedule.LOG).write_text(text.replace("NOW", self.now.strftime("%Y-%m-%dT%H:%M:%SZ")), encoding="utf-8")
        w = FakeWindows()
        self.assertEqual(status(w)["active"], False)
        self.on(w)
        self.assertEqual((status(w)["problems"], status(w)["last_start"], status(w)["last_success"]), ([], None, None))         # not started yet
        w.result, w.last = 1, "2026-12-25T11:00:00Z"
        self.assertRegex(" ".join(status(w)["problems"]), "did not finish its run.*yet")
        w.state = "Running"
        self.assertEqual(status(w)["problems"], [])
        w.state, w.result, w.last = "Ready", 0, (self.now - dt.timedelta(seconds=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.run_with({"https://mine.example.org/feed": rss(entry())}, source("mine"), store=Store(self.store))
        for text, whole in (("started 2026-12-24T11:00:00Z\nfinished 2026-12-24T11:01:00Z, exit code 0\n", False), ("started NOW\nmine operational\n", False),
                            ("started NOW\nTraceback\n", False), ("started NOW\nmine operational\nfinished NOW, exit code 0\n", True),
                            ("started 2026-12-24T11:00:00Z\nmine operational\nfinished NOW, exit code 0\n", True)):      # a second start was refused meanwhile
            log(text)                                                       # code that could not be loaded leaves the log of the run before
            self.assertEqual("did not finish its run" not in " ".join(status(w)["problems"]), whole, text)
        self.assertEqual((status(w)["problems"], status(w)["last_success"]), ([], status(w)["last_finished"]))
        w.result = 267014                                                  # stopped by Windows, and a run by hand finished later
        self.assertRegex(" ".join(status(w)["problems"]), "did not finish its run .result 267014")
        w.result, first = 0, status(w)["last_success"]
        self.later(40 * 3600)
        w.last = (self.now - dt.timedelta(seconds=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.run_with({}, source("mine"), store=Store(self.store))
        s = status(w)
        self.assertEqual((s["failed_sources"], s["last_success"]), (["mine"], first))
        self.assertRegex(" ".join(s["problems"]), "no source answered.*more than 36 hours")
        self.later(600)
        self.run_with({}, source("mine"), store=Store(self.store))          # nothing is due: the failure is still the newest answer
        s = status(w)
        self.assertEqual((s["failed_sources"], s["last_finished"] > w.last), (["mine"], True))
        self.assertRegex(" ".join(s["problems"]), "no source answered.*more than 36 hours")
        self.later(48 * 3600)
        store = Store(self.store)
        for record in ("start", "end"):
            store.log(record, "r-x", self.now)                             # its pause is long: later runs do not ask it
        self.assertEqual(status(w)["failed_sources"], [])                   # and a source that no new run names is gone from the list
        store.log("start", "r-y", self.now)
        store.log("result", "r-y", self.now, source="mine", state="unavailable", reason="not due", items=0, new_items=0, asked=False)
        store.log("end", "r-y", self.now)
        self.assertEqual(status(w)["failed_sources"], ["mine"])
        w.last, w.result = None, schedule.NEVER_RUN                         # turned on again, with an old store
        self.assertRegex(" ".join(status(w)["problems"]), "more than 36 hours.*never started it")
        w.state = "Disabled"
        self.assertRegex(" ".join(status(w)["problems"]), "switched off")
        with (self.store / "runs.jsonl").open("a", encoding="utf-8") as fh:
            fh.write('{"record":"result","run_id":"r-1","at":"2026-12-25T11:00:00Z"}\n')
        self.assertEqual(status(w)["unreadable_lines"], 1)
        self.store.rename(self.store.with_name("moved"))
        self.assertRegex(" ".join(status(w)["problems"]), "the store is gone")
        (self.dir / "pythonw.exe").unlink()
        self.assertRegex(" ".join(status(w)["problems"]), "program of the scheduled task is gone")


if __name__ == "__main__":
    unittest.main()
