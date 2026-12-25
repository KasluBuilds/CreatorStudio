"""Offline tests for creator_preferences (T-DNA-003, T-DNA-004)."""
import contextlib
import datetime
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from creator_preferences import (ASPECTS, PreferenceError, Store, apply, confirm, explain, history, limit, preferences, profile, reject,
                                 to_markdown)
from creator_preferences.__main__ import main
from editor import EditorConfig
from short_form import ShortsConfig

ANA = "human:Ana"


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.store = Store(self.dir / "prefs")

    def remark(self, project, aspect, says, used, **kw):
        return self.store.add(kind="remark", project=project, aspect=aspect, says=says, used=used, by=ANA, **kw)["id"]

    def get(self, aspect, project=None):
        return next((p for p in preferences(self.store.valid(), project) if p.aspect == aspect), None)


class LearningTests(Base):
    def test_one_remark_is_not_a_rule(self):
        for n, project in enumerate(("a", "b"), 1):
            self.remark(project, "pauses", "less", 0.5)
            self.assertEqual((self.get("pauses").state, self.get("pauses").value), ("too_little", None))
        for _ in range(5):
            self.remark("b", "pauses", "less", 0.5)              # the same project again is still one vote
        self.assertEqual(self.get("pauses").state, "too_little")
        last = self.remark("c", "pauses", "less", 0.5)
        got = self.get("pauses")
        self.assertEqual((got.state, got.value), ("learned", 0.35))
        self.assertEqual((len(got.because), got.because[-1], got.against), (3, last, ()))

    def test_it_settles_where_the_creator_is_content(self):
        for p, says, used in (("a", "less", 0.5), ("b", "less", 0.5), ("c", "right", 0.35), ("d", "right", 0.35)):
            self.remark(p, "pauses", says, used)
        self.assertEqual((self.get("pauses").state, self.get("pauses").value), ("learned", 0.35))

    def test_contradictions_are_shown_and_not_averaged(self):
        for p, says in (("a", "less"), ("b", "less"), ("c", "more"), ("d", "more"), ("e", "less")):
            self.remark(p, "pauses", says, 0.5)
        got = self.get("pauses")
        self.assertEqual((got.state, got.value, len(got.against)), ("mixed", None, 2))
        for p, says in (("a", "on"), ("b", "off"), ("c", "on"), ("d", "off")):
            self.remark(p, "titles", says, True)
        self.assertEqual(self.get("titles").state, "mixed")

    def test_wishes_in_one_direction_do_not_contradict(self):
        for p, used in (("a", 0.9), ("b", 0.5), ("c", 0.3)):
            self.remark(p, "pauses", "less", used)
        self.assertEqual((self.get("pauses").state, self.get("pauses").value), ("learned", 0.2))

    def test_a_video_outside_the_limits_can_be_judged(self):
        for p in "abc":
            self.remark(p, "short_length", "less", 120)
            self.remark(p, "pauses", "more", 0.1)
        self.assertEqual((self.get("short_length").value, self.get("pauses").value), (90.0, 0.25))

    def test_a_limit_never_turns_a_wish_around(self):
        for p in "abc":
            self.remark(p, "short_length", "more", 120)
            self.remark(p, "pauses", "less", 0.1)
            self.remark(p, "broll_gap", "right", 40)
        for aspect in ("short_length", "pauses", "broll_gap"):
            self.assertEqual((self.get(aspect).state, self.get(aspect).value), ("out_of_reach", None))
        out, changes, left = apply(preferences(self.store.valid()), {"shorts": {"max_duration_s": 120}})
        self.assertEqual((out, changes), ({"shorts": {"max_duration_s": 120}}, []))

    def test_spelling_does_not_make_three_projects(self):
        for p in ("my-video", "My-video", "my-video "):
            self.remark(p, "titles", "off", True)
        self.assertEqual(self.get("titles").state, "too_little")
        self.store.add(kind="instruction", project="My-Video", aspect="music", value=False, by=ANA)
        self.assertEqual(self.get("music", "my-video ").state, "instructed")

    def test_a_change_of_mind_within_a_project_replaces_the_older_vote(self):
        for p in "abc":
            self.remark(p, "titles", "off", True)
        self.assertEqual((self.get("titles").state, self.get("titles").value), ("learned", False))
        self.remark("a", "titles", "on", False)
        self.assertEqual(self.get("titles").state, "mixed")

    def test_accepted_edits_support_or_weaken_but_never_make_a_rule(self):
        for p in "abcdef":
            self.store.add(kind="accepted", project=p, by=ANA, used={"pauses": 0.5})
        self.assertIsNone(self.get("pauses"))
        for p in "ghi":
            self.remark(p, "pauses", "less", 0.5)
        self.assertEqual((self.get("pauses").state, len(self.get("pauses").against)), ("mixed", 6))
        self.store.add(kind="rejected", project="z", by=ANA, used={"pauses": 0.5})
        self.assertEqual(len(self.get("pauses").against), 6)

    def test_limits_hold(self):
        for p in "abc":
            self.remark(p, "pauses", "less", 0.2)
        self.assertEqual((self.get("pauses").state, self.get("pauses").value), ("learned", 0.2))


class InstructionTests(Base):
    def test_an_instruction_holds_at_once_within_its_scope(self):
        self.store.add(kind="instruction", project="a", aspect="captions", value=True, by=ANA)
        self.assertIsNone(self.get("captions", "b"))
        self.assertEqual((self.get("captions", "a").state, self.get("captions", "a").value), ("instructed", True))
        self.store.add(kind="instruction", project="*", aspect="captions", value=False, by=ANA)
        self.assertEqual((self.get("captions", "a").value, self.get("captions", "b").value, self.get("captions").value), (True, False, False))
        for p in "cde":
            self.remark(p, "captions", "on", False)
        self.assertEqual(self.get("captions").value, False)

    def test_taking_back_restores_what_was_there(self):
        first = self.store.add(kind="instruction", project="*", aspect="music", value=False, by=ANA)["id"]
        second = self.store.add(kind="instruction", project="*", aspect="music", value=True, by=ANA)["id"]
        self.store.add(kind="withdraw", entry=second, by=ANA)
        self.assertEqual((self.get("music").value, self.get("music").because), (False, (first,)))
        self.store.add(kind="withdraw", entry=first, by=ANA)
        self.assertIsNone(self.get("music"))
        self.assertEqual(len(self.store.entries()), 4)
        with self.assertRaises(PreferenceError):
            self.store.add(kind="withdraw", entry="f-none", by=ANA)


class SettingsTests(Base):
    def test_every_aspect_is_a_real_setting_with_its_real_default(self):
        configs = {"editor": EditorConfig, "shorts": ShortsConfig}
        for a in ASPECTS.values():
            with self.subTest(a.key):
                self.assertEqual(getattr(configs[a.target](), a.setting), a.default)
                for value in ((True, False) if a.switch else (a.low, a.default, a.high)):
                    configs[a.target](**{a.setting: a.clean(value)})

    def test_changes_are_explained_and_the_projects_own_settings_win(self):
        ids = {k: self.store.add(kind="instruction", project="*", aspect=k, value=v, by=ANA)["id"] for k, v in
               (("captions", True), ("music", False), ("short_length", 45), ("titles", True))}
        self.remark("a", "pauses", "less", 0.5)
        base = {"editor": {"captions": False}, "shorts": {}}
        out, changes, left = apply(preferences(self.store.valid()), base, fixed=["editor.music"])
        self.assertEqual(out, {"editor": {"captions": True}, "shorts": {"max_duration_s": 45.0}})
        self.assertEqual({(c.aspect, c.before, c.after, c.because) for c in changes},
                         {("captions", False, True, (ids["captions"],)), ("short_length", 90.0, 45.0, (ids["short_length"],))})
        self.assertEqual([x.split(":")[0] for x in left], ["pauses", "music"])
        self.assertEqual(base, {"editor": {"captions": False}, "shorts": {}})
        EditorConfig(**out["editor"]), ShortsConfig(**out["shorts"])


class StoreTests(Base):
    def test_only_a_person_and_only_sensible_values(self):
        good = dict(kind="remark", project="a", aspect="pauses", says="less", used=0.5, by=ANA)
        for bad in ({"by": "model:x"}, {"by": "human:"}, {"by": None}, {"aspect": "colour"}, {"says": "on"}, {"used": True}, {"used": float("nan")}, {"used": 1e9}, {"project": "*"},
                    {"project": ""}, {"kind": "guess"}, {"note": 3}, {"extra": 1}, {"aspect": []}):
            with self.subTest(bad=bad), self.assertRaises(PreferenceError):
                self.store.add(**{**good, **bad})
        for bad in ({"kind": "accepted", "used": [1]}, {"kind": "accepted", "used": {"x": 1}}, {"kind": "instruction", "aspect": "music", "value": 1}):
            with self.subTest(bad=bad), self.assertRaises(PreferenceError):
                self.store.add(project="a", by=ANA, **bad)
        self.assertFalse(self.store.path.exists())

    def test_a_placeholder_or_a_model_is_nobody(self):
        good = dict(kind="instruction", project="*", aspect="music", value=False)
        for name in ("<name>", "<Ana>", "NAME", "(erased)", "claude", "Claude Opus 5", "claude_code", "gpt-4o", "ChatGPT", "gemini-2.5-pro", "AI", "123", "--"):
            with self.subTest(name), self.assertRaisesRegex(PreferenceError, "person"):
                self.store.add(**good, by="human:" + name)
        for name in ("Ana", "Claude Monet", "Aida", "\u0160ime Ime\u0107", "Prokop", "\u674e", "M. K."):
            self.store.add(**good, by="human:" + name)

    def test_a_damaged_file_is_named_and_not_written_to(self):
        self.remark("a", "titles", "off", True)
        self.store.path.write_text(self.store.path.read_text(encoding="utf-8") + '{"kind": "rem', encoding="utf-8")
        before = self.store.path.read_bytes()
        for call in (self.store.entries, lambda: self.remark("b", "titles", "off", True), lambda: self.store.erase(everything=True)):
            with self.assertRaisesRegex(PreferenceError, "line 2"):
                call()
        self.assertEqual(self.store.path.read_bytes(), before)

    def test_any_text_can_be_read_back(self):
        for note in ("a\u2028b", "a\u2029b", "a\x85b", "a\nb\r\nc", "\x1c"):
            self.remark("p", "titles", "off", True, note=note)
        self.assertEqual([e["note"] for e in self.store.entries()][:2], ["a\u2028b", "a\u2029b"])
        self.store.path.write_bytes(self.store.path.read_bytes().rstrip(b"\n"))        # saved by an editor without a last line break
        self.remark("q", "titles", "off", True)
        self.assertEqual(len(self.store.entries()), 6)
        for damage in (b"\xff\xfe\n", b"[" * 100000 + b"\n"):
            before = self.store.path.read_bytes()
            self.store.path.write_bytes(before + damage)
            with self.assertRaisesRegex(PreferenceError, "line 7"):
                self.store.entries()
            self.store.path.write_bytes(before)

    def test_what_an_erased_person_took_back_stays_taken_back(self):
        one = self.store.add(kind="instruction", project="*", aspect="music", value=False, by="human:Marko")["id"]
        self.store.add(kind="withdraw", entry=one, by=ANA, note="private")
        self.store.erase(person=ANA)
        self.assertIsNone(self.get("music"))
        text = self.store.path.read_text(encoding="utf-8")
        self.assertNotIn("Ana", text)
        self.assertNotIn("private", text)

    def test_erasing_is_complete_and_only_what_was_named(self):
        one = self.remark("a", "titles", "off", True, note="private words")
        self.store.add(kind="withdraw", entry=one, by=ANA)
        self.remark("b", "titles", "off", True)
        with self.assertRaises(PreferenceError):
            self.store.erase()
        self.assertEqual(self.store.erase(project="a"), 2)
        self.assertNotIn("private words", self.store.path.read_text(encoding="utf-8"))
        self.assertEqual([e["project"] for e in self.store.entries()], ["b"])
        self.assertEqual((self.store.erase(person="human:Else"), self.store.erase(person=ANA), self.store.entries()), (0, 1, []))

    def test_not_inside_a_repository_unless_ignored(self):
        repo = self.dir / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)], check=True, capture_output=True)
        (repo / ".gitignore").write_text("Projects/\n", encoding="utf-8")
        entry = dict(kind="instruction", project="*", aspect="music", value=False, by=ANA)
        with self.assertRaisesRegex(PreferenceError, "Git"):
            Store(repo / "prefs").add(**entry)
        self.assertFalse((repo / "prefs").exists())
        Store(repo / "Projects/prefs").add(**entry)

    def test_command_line(self):
        def run(*args):
            with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
                return main(["--store", str(self.dir / "prefs"), *args]), out.getvalue()
        (self.dir / "used.json").write_text('{"music": true}', encoding="utf-8")
        self.assertIn("music_level", run("ask")[1])
        for p in "abc":
            self.assertEqual(run("remark", "music_level", "less", "--used", "-26", "--project", p, "--by", ANA)[0], 0)
        self.assertIn("learned     -29", run("show")[1])
        code, entry = run("always", "music", "off", "--by", ANA)
        self.assertIn("instructed  False", run("show", "--project", "a")[1])
        self.assertEqual(run("withdraw", entry.strip(), "--by", ANA)[0], 0)
        self.assertNotIn("instructed", run("show")[1])
        self.assertIn("teaches nothing", run("rejected", "--used", str(self.dir / "used.json"), "--project", "a", "--by", ANA)[1])
        self.assertEqual([run("export", str(self.dir / "e.json"))[0] for _ in range(2)], [0, 2])
        self.assertEqual(len(json.loads((self.dir / "e.json").read_text(encoding="utf-8"))["entries"]), 6)
        self.assertEqual(run("remark", "music", "less", "--used", "on", "--project", "a", "--by", ANA)[0], 2)
        self.assertEqual((run("erase", "--everything")[0], run("erase", "--everything", "--yes")[1]), (1, "6 entries erased\n"))


class ProfileTests(Base):
    def setUp(self):
        super().setUp()
        self.today = datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)
        self.store = Store(self.dir / "prefs", clock=lambda: self.today)

    def later(self, days):
        self.today += datetime.timedelta(days=days)

    def always(self, aspect, value, project="*", by=ANA):
        return self.store.add(kind="instruction", project=project, aspect=aspect, value=value, by=by)["id"]

    def learn(self, projects="abc", aspect="pauses", says="less", used=0.5):
        return [self.remark(p, aspect, says, used) for p in projects]

    def items(self, aspect):
        return {(i.scope, i.origin): i for i in profile(self.store.valid(), now=self.today, aspects=[aspect])}

    def now(self, aspect, project=None):
        return next((p for p in preferences(self.store.valid(), project, now=self.today) if p.aspect == aspect), None)

    def test_every_preference_with_its_source(self):
        ids = self.learn()
        self.later(10)
        ids += self.learn("d")
        general, own = self.always("pauses", 0.6), self.always("pauses", 0.8, "e")
        got = self.items("pauses")
        self.assertEqual(set(got), {("general", "stated"), ("general", "learned"), ("e", "stated")})
        rule = got["general", "learned"]
        self.assertEqual((rule.value, rule.used, set(rule.evidence), rule.first, rule.last), (0.35, False, set(ids), "2026-01-01", "2026-01-11"))
        self.assertEqual((got["general", "stated"].evidence, got["general", "stated"].used, got["e", "stated"].evidence, got["e", "stated"].value), ((general,), True, (own,), 0.8))
        self.assertEqual((self.now("pauses").value, self.now("pauses", "e").value), (0.6, 0.8))         # the project's own word comes first
        json.dumps([i.to_dict() for i in got.values()])

    def test_one_isolated_remark(self):
        self.remark("a", "titles", "off", True)
        item = self.items("titles")["general", "learned"]
        self.assertEqual((item.state, item.value, item.used, item.confidence), ("too_little", None, False, 0.25))

    def test_confidence_follows_projects_agreement_and_age(self):
        self.learn()
        three = self.now("pauses").confidence
        self.learn("d")
        four = self.now("pauses").confidence
        self.remark("e", "pauses", "more", 0.5)
        split = self.now("pauses").confidence
        self.assertEqual((three, four, split), (0.75, 0.95, 0.8))
        self.later(300)
        self.assertLess(self.now("pauses").confidence, split)

    def test_an_old_rule_is_due_for_review_and_says_so_when_used(self):
        self.learn()
        self.later(365)
        self.assertEqual(self.now("pauses").state, "learned")
        self.later(1)
        old = self.now("pauses")
        self.assertEqual((old.state, old.value), ("review_due", 0.35))
        self.assertLess(old.confidence, 0.4)
        out, changes, _ = apply([old], {"editor": {}})
        self.assertEqual(out, {"editor": {"kept_pause_s": 0.35}})
        self.assertIn("366 days", changes[0].why)
        self.remark("z", "pauses", "more", 0.5)                         # a contradiction does not make the rule young again
        self.assertEqual(self.now("pauses").state, "review_due")
        self.assertIn("still hold", to_markdown(self.store.entries(), now=self.today))
        self.store.add(kind="accepted", project="y", used={"pauses": 0.35}, by=ANA)
        self.assertEqual(self.now("pauses").state, "learned")

    def test_confirming_starts_the_age_again(self):
        self.learn()
        self.later(400)
        before = self.now("pauses").confidence
        done = confirm(self.store, "pauses", by=ANA)["id"]
        got = self.now("pauses")
        self.assertEqual((got.state, got.confidence, done in got.because), ("learned", 0.95, True))
        self.assertLess(before, 0.5)
        self.later(400)
        self.assertEqual(self.now("pauses").state, "review_due")
        for aspect in ("titles", "nonsense"):
            with self.assertRaises(PreferenceError):
                confirm(self.store, aspect, by=ANA)

    def test_an_instruction_does_not_age(self):
        self.always("music", False)
        self.later(4000)
        self.assertEqual((self.now("music").state, self.now("music").confidence), ("instructed", 0.95))

    def test_a_rejected_rule_needs_new_feedback(self):
        self.learn()
        self.learn("a")                                                 # an older remark of the same project may not step in either
        self.store.add(kind="accepted", project="f", used={"pauses": 0.35}, by=ANA)
        turned = reject(self.store, "pauses", by=ANA)["id"]
        self.assertIsNone(self.now("pauses"))
        self.learn("de")
        self.assertEqual(self.now("pauses").state, "too_little")
        self.learn("g")
        self.assertEqual((self.now("pauses").state, len(self.now("pauses").because)), ("learned", 3))
        self.store.add(kind="withdraw", entry=turned, by=ANA)
        self.assertEqual(len(self.now("pauses").because), 7)
        with self.assertRaises(PreferenceError):
            reject(self.store, "music", by=ANA)

    def test_no_to_a_rule_is_not_yes_to_its_opposite(self):
        answers = {"reject": lambda aspect: reject(self.store, aspect, by=ANA), "limit": lambda aspect: limit(self.store, aspect, "a", by=ANA)}
        cases = {"replaced switch": ("captions", False, [("abc", "on", False), ("abc", "off", True)]),
                 "replaced number": ("pauses", 0.5, [("abc", "more", 0.5), ("abc", "less", 0.65)]),
                 "outvoted": ("captions", False, [("defghiabc", "off", True), ("xyz", "on", False)])}
        for answer, turn in answers.items():
            for name, (aspect, value, said) in cases.items():
                with self.subTest(answer=answer, case=name):
                    self.store.erase(everything=True)
                    for projects, says, used in said:
                        self.learn(projects, aspect, says, used)
                    self.assertEqual((self.now(aspect).state, self.now(aspect).value), ("learned", value))
                    turn(aspect)
                    self.assertIsNone(self.now(aspect, "b"))
                    self.assertEqual(apply(preferences(self.store.valid(), "b", now=self.today), {"editor": {}})[0], {"editor": {}})
                    self.learn("bc", aspect, *said[0][1:])
                    self.assertEqual(self.now(aspect, "b").state, "too_little")     # only what is said from now on counts
                    self.learn("d", aspect, *said[0][1:])
                    self.assertEqual(self.now(aspect, "b").state, "learned")

    def test_a_confirmation_needs_the_rule_it_agreed_with(self):
        ids = self.learn()
        confirm(self.store, "pauses", by=ANA)
        self.assertEqual(self.now("pauses").confidence, 0.95)
        for x in ids[1:]:
            self.store.add(kind="withdraw", entry=x, by=ANA)
        self.assertEqual((self.now("pauses").state, self.now("pauses").confidence), ("too_little", 0.25))

    def test_what_somebody_else_said_stays_visible(self):
        ana, bob = self.always("captions", True), self.always("captions", False, by="human:Bob")
        item = self.items("captions")["general", "stated"]
        self.assertEqual((item.value, item.evidence, item.against), (False, (bob,), (ana,)))
        self.assertLess(item.confidence, 0.95)
        self.assertIn(ana, explain(self.store.entries(), "captions", now=self.today))
        self.assertIn("Which one holds?", item.conflict.question)
        self.always("captions", False)                                  # Ana agrees now
        self.assertEqual((self.items("captions")["general", "stated"].against, self.now("captions").confidence), ((), 0.95))
        self.learn("abc", "titles", "off", True)
        old = confirm(self.store, "titles", by=ANA)["id"]
        self.learn("abc", "titles", "on", False)
        rule = self.items("titles")["general", "learned"]
        self.assertEqual((rule.value, rule.against, rule.conflict.sides[1]["evidence"]), (True, (old,), [old]))
        confirm(self.store, "titles", by=ANA)
        self.assertIsNone(self.items("titles")["general", "learned"].conflict)

    def test_a_rejected_rule_does_not_speak_against_an_instruction(self):
        self.always("captions", True)
        self.learn("abc", "captions", "off", True)
        self.assertEqual(len(self.now("captions").against), 3)
        reject(self.store, "captions", by=ANA)
        self.assertEqual((self.now("captions").against, self.now("captions").confidence), ((), 0.95))

    def test_an_old_confirmation_does_not_survive_the_rejection(self):
        self.learn()
        confirm(self.store, "pauses", by=ANA)
        reject(self.store, "pauses", by=ANA)
        self.learn("def")
        self.assertEqual(self.now("pauses").confidence, 0.75)

    def test_limiting_a_rule_to_a_project(self):
        self.learn()
        limit(self.store, "pauses", "A", by=ANA)
        self.assertEqual((self.now("pauses"), self.now("pauses", "b"), self.now("pauses", "a").value), (None, None, 0.35))
        self.always("captions", False)
        self.always("captions", True)
        self.learn("abc", "captions", "on", False)
        limit(self.store, "captions", "d", by=ANA)
        self.assertEqual((self.now("captions"), self.now("captions", "d").value), (None, True))         # neither the older instruction nor the rule under it returns
        for aspect, project in (("music", "d"), ("captions", "*")):
            with self.assertRaises(PreferenceError):
                limit(self.store, aspect, project, by=ANA)

    def test_conflicts_show_both_sides_and_ask(self):
        told = self.always("captions", True)
        self.assertIsNone(self.items("captions")["general", "stated"].conflict)
        self.later(5)
        against = self.remark("a", "captions", "off", True)
        self.remark("b", "captions", "on", False)                       # fits
        self.always("captions", False, "c")
        self.remark("c", "captions", "off", True)                       # this project has its own rule
        item = self.items("captions")["general", "stated"]
        self.assertEqual([s["evidence"] for s in item.conflict.sides], [[told], [against]])
        self.assertEqual([s["last"] for s in item.conflict.sides], ["2026-01-01", "2026-01-06"])
        self.assertTrue("?" in item.conflict.question and item.used and item.confidence < 0.95)
        self.assertIsNone(self.items("captions")["c", "stated"].conflict)
        self.always("captions", True)                                   # said again: settled
        self.assertIsNone(self.items("captions")["general", "stated"].conflict)
        for p, says in zip("abcd", ("off", "on", "off", "on")):
            self.remark(p, "titles", says, True)
        mixed = self.items("titles")["general", "learned"]
        self.assertEqual((mixed.used, [len(s["evidence"]) for s in mixed.conflict.sides]), (False, [2, 2]))

    def test_a_project_instruction_against_its_own_later_remark(self):
        self.always("pauses", 0.5, "a")
        self.remark("b", "pauses", "less", 0.5)
        self.assertIsNone(self.items("pauses")["a", "stated"].conflict)
        self.remark("a", "pauses", "less", 0.5)
        self.assertIsNotNone(self.items("pauses")["a", "stated"].conflict)

    def test_history_and_explanation(self):
        self.learn()
        self.later(1)
        reject(self.store, "pauses", by=ANA, note="depends on the topic")
        first = self.always("music", False)
        self.store.add(kind="withdraw", entry=first, by=ANA)
        rows = [(r["did"], r["before"], r["after"]) for r in history(self.store.entries(), "pauses")]
        self.assertEqual(rows, [("remark", None, ("too_little", None)), ("remark", ("too_little", None), ("learned", 0.35)), ("reject", ("learned", 0.35), None)])
        self.assertEqual([(r["did"], r["after"]) for r in history(self.store.entries(), "music")], [("instruction", ("instructed", False)), ("withdraw", None)])
        self.assertEqual(len(history(self.store.entries())), 5)
        self.learn("def")
        text = explain(self.store.entries(), "pauses", now=self.today)
        for word in ("kept_pause_s", "0.35", "2026-01-02", "agreement 1.00", *self.now("pauses").because):
            self.assertIn(word, text)
        for call in (explain, history):
            with self.assertRaises(PreferenceError):
                call(self.store.entries(), "colour")
        for a in ASPECTS:
            explain(self.store.entries(), a)

    def test_an_old_store_stays_readable(self):
        old = [{"id": f"f-{n}", "kind": "remark", "aspect": "pauses", "says": "less", "used": 0.5, "project": p, "by": ANA, "note": "bila sam bolesna"} for n, p in enumerate("abc")]
        old[2]["at"] = "2025-12-30T10:00:00+00:00"
        old.append({"id": "f-9", "kind": "accepted", "used": {"pauses": 0.35}, "project": "d", "by": ANA, "at": "sometime"})
        self.store.path.parent.mkdir(parents=True)
        self.store.path.write_text("".join(json.dumps(e) + "\n" for e in old), encoding="utf-8")
        self.assertEqual((self.now("pauses").state, self.now("pauses").value), ("learned", 0.35))
        self.assertEqual((self.items("pauses")["general", "learned"].first, len(history(self.store.entries()))), ("2025-12-30", 2))
        for at in (20260101, ["x"], None):
            old[3]["at"] = at
            self.store.path.write_text("".join(json.dumps(e) + "\n" for e in old), encoding="utf-8")
            self.assertIn("date unknown", explain(self.store.entries(), "pauses", now=self.today))
        for e in old:
            e.pop("at", None)
        self.store.path.write_text("".join(json.dumps(e) + "\n" for e in old), encoding="utf-8")
        got = self.now("pauses")
        self.assertEqual((got.state, "date unknown" in got.confidence_why, got.confidence), ("learned", True, 0.38))
        self.assertIn("date unknown", to_markdown(self.store.entries(), now=self.today))

    def test_personal_things_do_not_belong_in_a_note(self):
        for note in ("Dijagnosticirana mi je depresija", "my cancer treatment", "Glasao za njih", "as a Catholic", "kao musliman", "her pregnancy", "on je gay"):
            with self.subTest(note), self.assertRaisesRegex(PreferenceError, "personal"):
                self.remark("a", "music", "off", True, note=note)
        self.assertEqual(self.store.entries(), [])
        for note in ("Glazba je preglasna", "captions were disabled", "the crack in the wall is not visible", "previše titlova, umara", "right side is dark", "sick beat"):
            self.remark("a", "music", "off", True, note=note)

    def test_erasing_a_person_keeps_what_they_turned_down(self):
        self.learn()
        marko = "human:Marko"
        reject(self.store, "pauses", by=marko, note="private")
        self.always("music", True)
        limit(self.store, "music", "secret-project", by=marko)
        taken = self.learn("abc", "titles", "off", True) and reject(self.store, "titles", by=marko)["id"]
        self.store.add(kind="withdraw", entry=taken, by=marko)
        self.store.erase(person=marko)
        text = self.store.path.read_text(encoding="utf-8")
        for word in ("Marko", "private", "secret-project"):
            self.assertNotIn(word, text)
        self.assertEqual((self.now("pauses"), self.now("music"), self.now("music", "secret-project")), (None, None, None))
        self.assertEqual(self.now("titles").state, "learned")            # that rejection had been taken back
        self.store.erase(person=ANA)
        self.assertEqual(self.store.entries(), [])

    def test_answers_are_checked_like_everything_else(self):
        good = dict(kind="reject", aspect="pauses", value=0.35, project="*", seen=["f-1"], by=ANA)
        for bad in ({"by": "model:x"}, {"seen": []}, {"seen": "f-1"}, {"seen": [1]}, {"value": 9}, {"project": "a"}, {"says": "less"}, {"aspect": "x"}):
            with self.subTest(bad=bad), self.assertRaises(PreferenceError):
                self.store.add(**{**good, **bad})
        self.assertFalse(self.store.path.exists())

    def test_commands(self):
        def run(*args):
            with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
                return main(["--store", str(self.dir / "prefs"), *args]), out.getvalue()
        self.today = datetime.datetime.now(datetime.timezone.utc)
        self.learn()
        self.assertEqual(run("confirm", "pauses", "--by", ANA)[0], 0)
        self.assertEqual(json.loads(run("profile", "--json")[1])[0]["confidence"], 0.95)
        self.assertIn("## pauses", run("profile")[1])
        self.assertIn("confirm", run("explain", "pauses")[1])
        self.assertEqual(run("limit", "pauses", "--project", "a", "--by", ANA)[0], 0)
        self.assertEqual([run(c, "pauses", "--by", ANA)[0] for c in ("reject", "confirm")], [2, 2])
        self.assertEqual(json.loads(run("history", "pauses")[1])[-1]["did"], "limit")
        self.assertEqual(run("export", str(self.dir / "profile.md"))[0], 0)
        self.assertTrue((self.dir / "profile.md").read_text(encoding="utf-8").startswith("# Creator profile"))
        self.store.path.write_text("{broken", encoding="utf-8")
        for args in (("profile",), ("explain", "pauses"), ("history",), ("reject", "pauses", "--by", ANA), ("export", str(self.dir / "x.md"))):
            self.assertEqual(run(*args)[0], 2, args)
        self.assertFalse((self.dir / "x.md").exists())


if __name__ == "__main__":
    unittest.main()
