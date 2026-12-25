"""Offline tests for trends (T-TRD-001). Every answer is made up; a real socket fails the test.

Run from orchestrator/:  python -B -I -m unittest discover -s tests -p test_trends.py
"""
import contextlib
import datetime as dt
import io
import json
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, unquote, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import research_providers
from research_providers import Response
from trends import FALLING, RISING, STEADY, TOO_LITTLE, UNAVAILABLE, FetchError, Point, Signal, build_brief, change, daily_top, fit, look, open_client, to_markdown
from trends.__main__ import main

TODAY = dt.date(2026, 12, 25)
NEWEST = TODAY - dt.timedelta(1)


def days(recent, before, newest=NEWEST, out_of=None):
    return [Point(str(newest - dt.timedelta(i)), recent if i < 7 else before, out_of) for i in range(35)]


def ok(data):
    return Response(200, {}, data if isinstance(data, bytes) else json.dumps(data).encode())


def views(recent, before, newest=NEWEST):
    return ok({"items": [{"timestamp": p.day.replace("-", "") + "00", "views": p.count} for p in days(recent, before, newest)]})


def news(recent, before):
    return ok({"timeline": [{"series": "Article Count", "data": [{"date": p.day.replace("-", "") + "T000000Z", "value": p.count, "norm": 100000} for p in days(recent, before)]}]})


def stories(per_day):
    at = int(dt.datetime(2026, 12, 24, 12, tzinfo=dt.timezone.utc).timestamp())
    hits = [{"created_at_i": at - 86400 * i} for i in range(35) for _ in range(per_day)]
    return ok({"hits": hits, "nbHits": len(hits)})


def article(title, **page):
    return ok({"query": {"pages": [{"title": title, **page}], "search": [{"title": title}, {"title": "Another one"}]}})


class Fake:
    """Answers by a part of the address; an answer is a Response, an exception, or a list used up in order."""

    def __init__(self, answers):
        self.answers, self.calls = answers, []

    def get(self, url, headers, *, timeout_s, max_bytes):
        self.calls.append((url, dict(headers)))
        a = next(v for k, v in self.answers.items() if k in url)
        a = a.pop(0) if isinstance(a, list) else a
        if isinstance(a, BaseException):
            raise a
        return a


GOOD = {"en.wikipedia.org/w/": article("Pleurotus"), "hr.wikipedia.org/w/": article("Bukovača (gljiva)"), "per-article/en": views(200, 100), "per-article/hr": views(3, 1),
        "gdeltproject": news(40, 41), "algolia": stories(2)}


class Case(unittest.TestCase):
    def setUp(self):
        for target in (mock.patch.object(socket, "socket", side_effect=AssertionError("network used in test")), mock.patch("time.sleep")):
            target.start()
            self.addCleanup(target.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def look(self, answers=None, topic="oyster mushroom", cache_dir=None, budget=15, **kw):
        self.fake = Fake({**GOOD, **(answers or {})})
        now = [0.0]
        self.now = now
        self.client = open_client(self.fake, cache_dir=cache_dir, max_requests=budget, clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s))
        return {s.source: s for s in look(topic, client=self.client, today=TODAY, **kw)}


class ChangeTests(unittest.TestCase):
    def state(self, points):
        return change(points, NEWEST)["state"]

    def test_directions(self):
        for recent, before, want, by in ((200, 100, RISING, 1.0), (50, 100, FALLING, -0.5), (110, 100, STEADY, 0.1), (100, 100, STEADY, 0.0), (0, 100, FALLING, -1.0)):
            with self.subTest(recent=recent):
                got = change(days(recent, before), NEWEST)
                self.assertEqual((got["state"], got["change"], got["reason"]), (want, by, ""))
        self.assertEqual((got["recent_from"], got["recent_to"], got["before_from"], got["before_to"], got["before_total"]),
                         ("2026-12-18", "2026-12-24", "2026-11-20", "2026-12-17", 2800))

    def test_too_few_numbers_never_become_a_direction(self):
        for name, points in {"nothing": [], "small": days(3, 1), "chance": days(3, 2), "old": days(200, 100, NEWEST - dt.timedelta(6)),
                             "gaps": [p for i, p in enumerate(days(200, 100)) if i not in (1, 2)], "short": days(200, 100)[:20], "zeros": days(0, 0)}.items():
            with self.subTest(name):
                got = change(points, NEWEST)
                self.assertEqual(got["state"], TOO_LITTLE)
                self.assertTrue(got["reason"])

    def test_one_missing_day_is_not_a_fall(self):
        got = change([p for i, p in enumerate(days(100, 100)) if i != 3], NEWEST)
        self.assertEqual((got["state"], got["change"]), (STEADY, 0.0))

    def test_a_few_unusual_days_are_not_a_direction(self):
        """Seen on 2026-12-25: an article with about ten views a day was "falling" by 71 % because of days weeks ago."""
        for spike in (3, 20):
            points = [Point(p.day, 900 if i == spike else p.count) for i, p in enumerate(days(10, 10))]
            got = change(points, NEWEST)
            self.assertEqual((got["state"], bool(got["change"]), "unusual days" in got["reason"]), (STEADY, True, True))

    def test_from_nothing(self):
        got = change(days(20, 0), NEWEST)
        self.assertEqual((got["state"], got["change"], got["reason"]), (RISING, None, "nothing was counted before"))

    def test_one_day_out_of_nothing_is_no_direction(self):
        self.assertEqual(self.state([Point(p.day, 80 if i == 2 else 0) for i, p in enumerate(days(0, 0))]), STEADY)

    def test_more_watching_is_not_more_attention(self):
        points = [Point(p.day, p.count, 2000 if i < 7 else 1000) for i, p in enumerate(days(200, 100))]
        self.assertEqual(self.state(points), STEADY)

    def test_a_day_without_watching_is_a_day_without_a_number(self):
        """Review of pull request 302, B1: an outage was reported as -85.7 % and as +250 %."""
        def out(gone, total=0, count=0):
            return [Point(p.day, count, total) if i in gone else p for i, p in enumerate(days(100, 100, out_of=10000))]
        for name, points in {"recent": out(range(1, 7)), "newest": out(range(6)), "before": out(range(15, 35)), "all": out(range(35)), "no totals": out(range(1, 7), None, 100)}.items():
            with self.subTest(name):
                got = change(points, NEWEST)
                self.assertEqual((got["state"], got.get("change"), bool(got["reason"])), (TOO_LITTLE, None, True))
        for total in (0, None):                                  # one such day does not turn shares into plain counts
            points = [Point(p.day, p.count * 2, 20000) if i < 7 and p.out_of else p for i, p in enumerate(out([3], total, 100))]
            got = change(points, NEWEST)
            self.assertEqual((got["state"], got["change"], got["recent_total"]), (STEADY, 0.0, 1200))


class LookTests(Case):
    def test_every_number_says_what_it_is(self):
        got = self.look()
        self.assertEqual({k: s.state for k, s in got.items()}, {"wikipedia-en": RISING, "wikipedia-hr": TOO_LITTLE, "news": STEADY, "hackernews": STEADY})
        s = got["wikipedia-en"]
        self.assertEqual((s.subject, s.recent_total, s.unit, s.counted_by, len(s.series), s.from_cache), ("Pleurotus", 1400, "views per day", "Wikimedia Foundation", 35, False))
        self.assertTrue(all(x.counted and x.counted_by and x.unit and x.fetched_on for x in got.values()))
        self.assertIn("not of viewers", got["news"].counted)
        json.dumps([x.to_dict() for x in got.values()])

    def test_what_is_sent(self):
        self.look(topic="uzgoj bukovača", articles={"hr": "Bukovača (gljiva)", "en": "AC/DC"}, words="oyster mushroom")
        urls = [u for u, _ in self.fake.calls]
        self.assertEqual({urlsplit(u).hostname for u in urls}, {"en.wikipedia.org", "hr.wikipedia.org", "wikimedia.org", "api.gdeltproject.org", "hn.algolia.com"})
        self.assertIn("/hr.wikipedia.org/all-access/user/Bukova%C4%8Da_%28gljiva%29/daily/20261114/20261224", next(u for u in urls if "per-article/hr" in u))
        self.assertEqual(parse_qs(urlsplit(next(u for u in urls if "gdelt" in u)).query)["query"], ["oyster mushroom"])
        self.assertIn("created_at_i<1798156800", unquote(next(u for u in urls if "algolia" in u)))         # 2026-12-25 00:00 UTC: whole days only
        self.assertEqual(set(self.fake.calls[0][1]), {"User-Agent", "Accept", "Accept-Encoding"})

    def test_private_words_stay_here(self):
        got = self.look(topic="ana@example.org")
        self.assertEqual(({s.state for s in got.values()}, self.fake.calls), ({UNAVAILABLE}, []))

    def test_an_article_is_never_guessed(self):
        got = self.look({"en.wikipedia.org/w/": article("Oyster mushroom", missing=True), "hr.wikipedia.org/w/": article("Bukovača", pageprops={"disambiguation": ""})})
        self.assertRegex(got["wikipedia-en"].reason, 'no article has this name; the search offers "Another one"')
        self.assertIn("several things", got["wikipedia-hr"].reason)
        self.assertNotIn('"Bukovača"', got["wikipedia-hr"].reason)
        self.assertFalse(any("per-article" in u for u, _ in self.fake.calls))

    def test_one_source_that_fails_does_not_cost_the_others(self):
        broken = {"network": OSError("x"), "none": Response(404), "html": ok(b"<html>"), "list": ok([]), "shape": ok({"items": [3], "timeline": [3], "hits": 3}),
                  "count": ok({"items": [{"timestamp": "2026122400", "views": -1}], "timeline": [{"data": [{"date": "20261224T0", "value": True}]}], "hits": [{"created_at_i": "x"}], "nbHits": 1}),
                  "day": ok({"items": [{"timestamp": "2026139900", "views": 1}], "timeline": [{"data": [{"date": None, "value": 1}]}], "hits": [], "nbHits": None}),
                  "far": ok({"items": [{"timestamp": {}, "views": 1}], "timeline": [{"data": [{"date": {}, "value": 1}]}], "hits": [{"created_at_i": 10 ** 14}], "nbHits": 1}),
                  "twice": ok({"items": [{"timestamp": "2026122400", "views": 1}] * 2, "timeline": [{"data": [{"date": "20261224T0", "value": 1}] * 2}], "hits": [], "nbHits": 7})}
        for name, answer in broken.items():
            for key, source in (("per-article/en", "wikipedia-en"), ("gdeltproject", "news"), ("algolia", "hackernews")):
                with self.subTest(name=name, source=source):
                    got = self.look({key: answer})
                    self.assertEqual((got[source].state, got[source].series, got[source].change), (UNAVAILABLE, (), None))
                    self.assertTrue(got[source].reason)
                    self.assertEqual(sum(s.state == UNAVAILABLE for s in got.values()), 1)

    def test_gdelt_in_plain_text_and_at_its_pace(self):
        got = self.look({"gdeltproject": ok(b"Please limit requests to one every 5 seconds.")})
        self.assertIn("RATE_LIMITED", got["news"].reason)
        self.assertEqual(self.look({"gdeltproject": ok({})})["news"].state, TOO_LITTLE)            # it found nothing
        got = self.look({"gdeltproject": [Response(429), news(40, 40)]})
        self.assertEqual(got["news"].state, STEADY)
        self.assertGreaterEqual(self.now[0], 5.0)

    def test_what_is_named_is_what_was_searched(self):
        """Review of pull request 302, B2: "AI video" was measured as "video"."""
        got = self.look(topic="AI Video")
        self.assertRegex(got["news"].reason, "WORDS_LEFT_OUT.* take ai, ")
        self.assertEqual((got["news"].state, got["hackernews"].state, got["hackernews"].subject), (UNAVAILABLE, STEADY, "ai video"))
        self.assertFalse(any("gdelt" in u for u, _ in self.fake.calls))
        for words, left_out in (("how to grow mushrooms", "how, to"), ("C++ tutorial", r"c\+\+"), ("one two three four five six seven eight nine ten eleven twelve thirteen", "thirteen")):
            got = self.look(words=words)
            for source in ("news", "hackernews"):
                self.assertEqual(got[source].state, UNAVAILABLE)
                self.assertRegex(got[source].reason, f"take {left_out}, and")
        self.assertFalse(any("gdelt" in u or "algolia" in u for u, _ in self.fake.calls))
        got = self.look(words="Oyster-Mushroom, straw 2.50!")
        self.assertEqual([got[x].subject for x in ("news", "hackernews")], ["oyster-mushroom straw 2.50"] * 2)
        self.assertEqual([parse_qs(urlsplit(u).query)["query"] for u, _ in self.fake.calls if "gdelt" in u or "algolia" in u], [['"oyster-mushroom" straw "2.50"'], ["oyster-mushroom straw 2.50"]])

    def test_more_stories_than_an_answer_holds_are_not_counted(self):
        self.assertIn("TOO_MANY", self.look({"algolia": ok({"hits": [{"created_at_i": 1}], "nbHits": 5000})})["hackernews"].reason)

    def test_cache_and_budget(self):
        first = self.look(cache_dir=self.dir)
        again = self.look(cache_dir=self.dir)
        self.assertEqual((self.fake.calls, self.client.cache_hits), ([], 6))
        self.assertTrue(all(s.from_cache for s in again.values()))
        self.assertEqual({k: (s.state, s.series) for k, s in again.items()}, {k: (s.state, s.series) for k, s in first.items()})
        self.assertIn("REQUEST_BUDGET", self.look(budget=4)["news"].reason)

    def test_the_shared_client_keeps_its_own_closed_list(self):
        self.look()
        with self.assertRaisesRegex(research_providers.FetchError, "HOST_NOT_ALLOWED"):
            research_providers.Client(self.fake).fetch("https://wikimedia.org/x", bytes, accept="x")
        with self.assertRaisesRegex(FetchError, "HOST_NOT_ALLOWED"):
            open_client(self.fake).fetch("https://api.crossref.org/x", bytes, accept="x")

    def test_bad_input(self):
        for kw in ({"topic": " "}, {"articles": {"de": "Pilz"}}):
            with self.assertRaises(ValueError):
                self.look(**kw)


class TopTests(Case):
    LIST = ok({"items": [{"articles": [{"article": "Glavna_stranica", "views": 9000}, {"article": "Posebno:Traži", "views": 800}, {"article": "Gljive_u_šumi", "views": 70},
                                       {"article": "Misija:_nemoguće", "views": 60}]}]})

    def test_the_newest_list_there_is(self):
        self.fake = Fake({"/top/": [Response(404), self.LIST]})
        got = daily_top("hr", client=open_client(self.fake), today=TODAY)
        self.assertEqual((got["day"], [x["title"] for x in got["articles"]]), ("2026-12-23", ["Gljive u šumi", "Misija: nemoguće"]))
        for answer in (Response(404), Response(500), ok({})):
            with self.assertRaises(FetchError):
                daily_top("hr", client=open_client(Fake({"/top/": answer})), today=TODAY)


class BriefTests(Case):
    def brief(self, interests=(), answers=None):
        return build_brief("oyster mushroom", list(self.look(answers).values()), interests=interests, today=TODAY)

    def test_measurement_and_suggestion_are_apart(self):
        b = self.brief(["Growing an oyster at home", "motorcycles"])
        self.assertEqual([x["interest"] for x in b["suggestion"]["fits"]], ["Growing an oyster at home"])
        self.assertEqual(b["suggestion"]["fits"][0]["shared_words"], ["oyster"])
        self.assertIn("SUGGESTION", b["suggestion"]["label"])
        self.assertTrue(b["suggestion"]["reasons"])
        self.assertNotIn("fits", json.dumps(b["measured"]))
        text = to_markdown(b)
        self.assertLess(text.index("## Measured"), text.index("## SUGGESTION"))
        for part in ("rising", "+100%", "The creator decides", "Rule:", "oyster"):
            self.assertIn(part, text)

    def test_a_change_without_a_direction_is_explained(self):
        points = [Point(p.day, 900 if i == 20 else p.count) for i, p in enumerate(days(10, 10))]
        s = Signal("news", "oyster", "c", "d", "u", **change(points, NEWEST))
        reason = build_brief("oyster", [s], interests=["oyster"], today=TODAY)["suggestion"]["reasons"][-1]
        self.assertRegex(reason, r"steady \(-\d+%\); a few unusual days")

    def test_no_interests_no_fit(self):
        for interests in ((), [" "], ""):
            s = self.brief(interests)["suggestion"]
            self.assertEqual((s["fits"], s["reasons"]), ([], []))
            self.assertIn("No interests were given", s["text"])
        s = self.brief(["motorcycles"])["suggestion"]
        self.assertEqual((s["fits"], s["reasons"]), ([], []))

    def test_nothing_measured_is_said_plainly(self):
        b = self.brief(["oyster"], {k: OSError() for k in ("wikipedia.org/w/", *GOOD)})
        self.assertIn("could not be measured", b["suggestion"]["text"])
        self.assertIn("not available", to_markdown(b))

    def test_text_from_outside_is_escaped(self):
        s = Signal("news", "# [x](y)", "c", "d", "u")
        self.assertNotIn("[x](y)", to_markdown(build_brief("<b>", [s])))
        self.assertEqual(fit(["x"], ["y"]), [])


class CliTests(Case):
    def run_cli(self, *argv, answers=GOOD):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = main(argv, transport=Fake(answers))
        return code, out.getvalue()

    def test_look_and_top(self):
        path = self.dir / "b.json"
        code, text = self.run_cli("look", "oyster mushroom", "--article", "hr=Bukovača (gljiva)", "--interest", "oyster", "--out", str(path))
        self.assertEqual(code, 0, text)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["schema"], "trends.brief/1")
        self.assertEqual(self.run_cli("look", "oyster mushroom", "--out", str(path))[0], 2)
        code, text = self.run_cli("top", "--interest", "gljive", answers={"/top/": TopTests.LIST})
        self.assertEqual(code, 0)
        self.assertIn("[shares a word with: gljive]", text)

    def test_exit_codes(self):
        self.assertEqual(self.run_cli("look", "x y", answers={"": OSError()})[0], 1)
        self.assertEqual(self.run_cli("top", answers={"": OSError()})[0], 1)
        self.assertEqual(self.run_cli("look", "oyster mushroom", answers={"gdelt": ok({}), "": OSError()})[0], 1)        # it found nothing, the others failed
        self.assertEqual(self.run_cli("look", "x", "--article", "Bukovača")[0], 2)


if __name__ == "__main__":
    unittest.main()
