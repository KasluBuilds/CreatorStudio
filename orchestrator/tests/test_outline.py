"""Offline tests for outline (T-SCR-001)."""
import contextlib
import dataclasses
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from outline import Fact, Outline, OutlineError, Section, build_outline, check, compare_with_transcript, reads_like_a_line, to_markdown
from outline.__main__ import main

Q1, Q2, Q3 = "Which temperature is needed for fruiting?", "Is straw better than coffee grounds?", "What does a kilogram cost?"


def statement(i, quote, questions, careful=False):
    return {"id": f"s-{i}", "url": f"https://site{i}.org/x", "quote": quote, "questions": questions, "careful": careful}


READING = {"questions": [Q1, Q2, Q3], "statements": [
    statement(1, "Oyster mushrooms need a fruiting temperature of 15 to 20 °C.", [0]), statement(2, "The fruiting temperature is 25 to 30 °C.", [0]),
    statement(3, "Straw may give a larger harvest than coffee grounds.", [1], True), statement(4, "Coffee grounds spoil faster than straw.", [1])],
    "differences": [{"first": "s-1", "second": "s-2"}]}


def codes(findings, level=None):
    return [f.code for f in findings if level in (None, f.level)]


class BuildTests(unittest.TestCase):
    def build(self, **kw):
        return build_outline("oyster mushrooms", [Q1, Q2, Q3], reading=READING, language="en", **kw)

    def test_every_question_has_its_section_and_every_fact_its_source(self):
        o, findings = self.build(promise="How to get a first harvest at home")
        self.assertEqual([s.purpose for s in o.sections], ["hook", "explain", "compare", "explain", "own_experience", "payoff", "next_step"])
        self.assertEqual(codes(findings, "error"), [])
        self.assertEqual({f.id: f.standing for f in o.facts}, {"s-1": "disputed", "s-2": "disputed", "s-3": "careful", "s-4": "unchecked"})
        self.assertTrue(all(f.url.startswith("https://") and f.quote for f in o.facts))
        self.assertEqual(o.open_questions, (Q3,))
        self.assertTrue(o.sections[3].creator_input)
        self.assertIn("FACT_NOT_CHECKED", codes(findings))

    def test_only_a_named_person_makes_a_fact_checked(self):
        o, findings = self.build(checked={"s-1": "human:Ana"})
        fact = next(f for f in o.facts if f.id == "s-1")
        self.assertEqual((fact.standing, fact.differs_from), ("checked", ("s-2",)))
        self.assertIn("CHECKED_BUT_DISPUTED", codes(findings))
        for by in ("model:x", "human:", "Ana", "", "human:model:x", "human:?", "human:\u200b"):
            with self.subTest(by=by), self.assertRaisesRegex(OutlineError, "named person"):
                self.build(checked={"s-1": by})
            self.assertIn("CHECKED_BY_NOBODY", codes(check(dataclasses.replace(o, facts=(Fact("s-1", "q", "https://a.org", "checked", by),))), "error"))
        with self.assertRaises(OutlineError):
            self.build(checked={"s-99": "human:Ana"})

    def test_disputed_facts_are_never_dropped_silently(self):
        many = {**READING, "statements": [statement(i, f"Quote number {i} about fruiting temperature.", [0]) for i in range(1, 12)], "differences": [{"first": "s-10", "second": "s-11"}]}
        o, findings = build_outline("x", [Q1], reading=many, language="en")
        self.assertEqual(set(o.sections[1].facts), {"s-1", "s-2", "s-3", "s-4", "s-10", "s-11"})
        self.assertIn("s-5, s-6, s-7, s-8, s-9", next(f.message for f in findings if f.code == "FACTS_LEFT_OUT"))

    def test_every_side_of_a_dispute_is_kept(self):
        rows = [statement(i, f"Quote number {i} about fruiting temperature.", [0 if i < 9 else 1]) for i in range(1, 11)]
        many = {**READING, "statements": rows, "differences": [{"first": a, "second": b} for a, b in (("s-5", "s-7"), ("s-6", "s-8"), ("s-5", "s-9"), ("s-1", "s-10"))]}
        o, _ = build_outline("x", [Q1], reading=many, language="en", checked={"s-1": "human:Ana"})
        self.assertEqual(set(o.sections[1].facts), {f"s-{i}" for i in range(1, 11)})
        self.assertEqual({f.id for f in o.facts}, set(o.sections[1].facts))
        twice = {**many, "differences": [{"first": "s-1", "second": "s-10"}, {"first": "s-1", "second": "s-10"}]}      # an amount and a denial
        self.assertEqual(build_outline("x", [Q1], reading=twice, language="en")[0].sections[1].facts.count("s-10"), 1)

    def test_a_reading_about_the_topic_only(self):
        only = {"questions": [], "statements": [statement(1, "Oyster mushrooms grow on straw.", [0])], "differences": []}
        for questions in ([], ["oyster mushrooms"]):
            o, findings = build_outline("oyster mushrooms", questions, reading=only, language="EN")
            self.assertEqual((o.sections[1].question, o.sections[1].facts, codes(findings, "error")), ("oyster mushrooms", ("s-1",), []))
        self.assertIn("FACTS_LEFT_OUT", codes(build_outline("oyster mushrooms", [Q3], reading=only)[1]))

    def test_a_question_written_a_little_differently_keeps_its_facts(self):
        o, _ = build_outline("x", ["which  temperature is needed for fruiting"], reading=READING, language="en")
        self.assertEqual((set(o.sections[1].facts), o.open_questions), ({"s-1", "s-2"}, ()))

    def test_without_research_it_asks_the_creator(self):
        o, findings = build_outline("bukovače", ["Kako početi?"])
        self.assertEqual((o.facts, o.open_questions, codes(findings, "error")), ((), ("Kako početi?",), []))
        self.assertIn("iskustvo", o.sections[1].creator_input)

    def test_round_trip_and_damaged_files(self):
        o, _ = self.build()
        self.assertEqual(Outline.from_dict(json.loads(json.dumps(o.to_dict()))), o)
        for bad in ({}, [], {"schema": "outline/2"}, {**o.to_dict(), "sections": [{"id": 1}]}, {**o.to_dict(), "more": 1}):
            with self.subTest(bad=str(bad)[:40]), self.assertRaises(OutlineError):
                Outline.from_dict(bad)


class CheckTests(unittest.TestCase):
    def test_it_never_writes_lines_for_the_creator(self):
        for text in ("\"Did you know that mushrooms can grow in your kitchen?\"", "Say: today we grow mushrooms", "Hey everyone, today is a big day", "Bok svima i dobrodošli na kanal",
                     "Welcome back to the channel, friends", "Today I'm going to show you how I grow mushrooms.", "In this video we will see three ways to grow mushrooms!",
                     "Danas ću vam pokazati kako uzgajam bukovače.", "So, let's get started!", "Bok ekipa, danas uzgajamo gljive"):
            self.assertTrue(reads_like_a_line(text), text)
            o = Outline("t", "", (Section("a", "hook", text),))
            self.assertIn("WRITES_DIALOGUE", codes(check(o), "error"))
        for text in (Q1, "The first harvest you had, and what went wrong", "Show the word \"mycelium\" on the bucket", "Reci gledatelju što je micelij", "What will we see after a week?", "What people today think we eat",
                     "Today we measured 20 °C in the cellar", "Show it: How do I start so that I'll see mushrooms in a week", "Danas je bilo 20 °C, a sutra ćemo mjeriti opet"):
            self.assertFalse(reads_like_a_line(text), text)
        for lang in ("en", "hr"):
            o, findings = build_outline("gljive", [Q1], reading=None, language=lang)
            self.assertNotIn("WRITES_DIALOGUE", codes(findings))

    def test_structure(self):
        def found(*purposes, **kw):
            return codes(check(Outline("t", "p", tuple(Section(f"s{i}", p, "Why?", "mine", ("a",)) for i, p in enumerate(purposes)), **kw)))
        self.assertEqual(found("hook", "explain", "payoff"), [])
        self.assertEqual(found("explain", "payoff"), ["NO_HOOK"])
        self.assertEqual(found("hook", "explain"), ["NO_PAYOFF"])
        self.assertIn("PAYOFF_BEFORE_HOOK", found("payoff", "hook"))
        self.assertIn("PURPOSE_UNKNOWN", found("hook", "filler", "payoff"))
        self.assertEqual(found("hook", "payoff", facts=(Fact("f", "q", "https://a.org"),)), ["FACT_UNUSED"])
        self.assertEqual(codes(check(Outline("t", "", ()))), ["EMPTY"])

    def test_references_and_values(self):
        base = Outline("t", "p", (Section("a", "hook", "Why?", "me", ("x",)), Section("b", "payoff", "", "", (), ("nope",), minutes=-1)), (Fact("f", "", "http://a.org"),))
        self.assertLessEqual({"FACT_UNKNOWN", "SECTION_WITHOUT_QUESTION", "MINUTES_INVALID", "FACT_WITHOUT_SOURCE"}, set(codes(check(base), "error")))
        self.assertIn("ID_INVALID", codes(check(dataclasses.replace(base, sections=(base.sections[0], base.sections[0]))), "error"))


class AfterFilmingTests(unittest.TestCase):
    def test_what_was_covered(self):
        o, _ = build_outline("oyster mushrooms", [Q1, Q3], reading=READING, language="en", checked={"s-1": "human:Ana"})
        rows = [{"start_s": 1.0, "text": "Today mushrooms."}, {"start_s": 9.5, "text": "The temperature I needed for fruiting was 18 degrees."}]
        got = {r["question"]: r for r in compare_with_transcript(o, rows)}
        self.assertEqual((got[Q1]["state"], got[Q1]["first_place_s"], got[Q1]["facts_not_heard"]), ("covered", 9.5, []))
        self.assertEqual((got[Q3]["state"], got[Q3]["first_place_s"]), ("missing", None))
        self.assertEqual(got[o.sections[0].question]["state"], "look_yourself")
        self.assertEqual(compare_with_transcript(o, [])[1]["state"], "missing")
        o, _ = build_outline("growing oyster mushrooms", ["How to grow oyster mushrooms?"], language="en")
        self.assertEqual(compare_with_transcript(o, [{"start_s": 1, "text": "To grow oyster mushrooms you fill a bucket."}])[1]["state"], "look_yourself")


class OutputTests(unittest.TestCase):
    def test_markdown_marks_what_is_not_certain_and_escapes(self):
        reading = {**READING, "statements": [statement(1, "A <b>quote</b> [x](http://evil) about fruiting temperature.", [0])], "differences": []}
        text = to_markdown(*build_outline("oyster mushrooms", [Q1], reading=reading, language="en"))
        self.assertIn("NOT CHECKED", text)
        self.assertIn("own words", text)
        self.assertNotIn("<b>", text)
        self.assertNotIn("[x](", text)

    def test_command_line(self):
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            d = Path(d)
            (d / "r.json").write_text(json.dumps({"reading": READING}), encoding="utf-8")
            (d / "t.json").write_text(json.dumps({"segments": [{"start_s": 2, "text": "temperature for fruiting"}]}), encoding="utf-8")
            args = ["build", "--topic", "oyster mushrooms", "--reading", str(d / "r.json"), "--checked", "s-1=human:Ana", "--language", "en", "--out", str(d / "o")]
            self.assertEqual([main(args), main(args)], [0, 2])
            self.assertEqual(main(["check", str(d / "o/outline.json")]), 0)
            self.assertEqual(main(["compare", str(d / "o/outline.json"), str(d / "t.json")]), 0)
            self.assertEqual(main(["check", str(d / "t.json")]), 2)
            self.assertIn("words found", out.getvalue())


if __name__ == "__main__":
    unittest.main()
