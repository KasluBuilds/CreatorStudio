"""Offline tests for creator_preferences (T-DNA-003)."""
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from creator_preferences import ASPECTS, PreferenceError, Store, apply, preferences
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


if __name__ == "__main__":
    unittest.main()
