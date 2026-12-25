"""Trial of the worker cycle on a copy of this repository (T-DEV-080). Offline; workers, reviewer and server are scripts.

Run from orchestrator/:  python -B -I -m unittest discover -s tests -p test_dev_trial.py
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dev_supervisor import snapshot, trial
from dev_supervisor.state_store import StateStore

ROOT = Path(__file__).resolve().parents[2]


class TrialTests(unittest.TestCase):
    """One trial of this repository's committed state, judged by the git history of the copy."""

    @classmethod
    def setUpClass(cls):
        cls.t = trial.Trial(ROOT)
        cls.addClassCleanup(cls.t.remove)
        cls.lines = []
        cls.t.say = cls.lines.append
        cls.before = cls.t.canonical()
        cls.t.prepare()
        (cls.t.state / "verified_routes.json").write_text(json.dumps({"routes": [
            {"model": m, "provider": p, "evidence": "SIMULATED", "cost_zero": True, "roles": r, "capability": c} for m, p, c, r in trial.ROUTES]}), encoding="utf-8")
        (cls.t.dir / "worker.py").write_text(trial.WORKER, encoding="utf-8")
        cls.doc = cls.t.drive(live=False, launcher=trial.ScriptLauncher(cls.t.dir / "worker.py", cls.t.scratch, cls.t.env), limit_s=900)
        cls.report = cls.t.report(cls.doc, cls.before, live=False)

    def show(self, name):
        return self.t.server("show", "main:" + name)

    def test_three_tasks_are_merged_and_recorded_in_the_copy(self):
        self.assertTrue(self.report["ok"], (self.report, self.lines[-15:]))
        for name in ("headroom_mb", "floor_text"):
            self.assertIn("def " + name, self.show(trial.MODULE))
        self.assertIn("def minutes_text", self.show(trial.NEW))
        merges = self.t.server("log", "--first-parent", "--merges", "--format=%H", f"{self.t.start}..main").split()
        self.assertEqual(sorted(merges), sorted(x["merge_commit"] for x in self.report["tasks"].values()))
        self.assertIn("def check(", self.show(trial.MODULE))                       # the real module is still whole

    def test_the_planned_incidents_happened_and_were_recovered(self):
        got = {t: x["recoveries"] for t, x in self.report["tasks"].items()}
        self.assertEqual([r for r in got["T-TRIAL-001"] if r.startswith("unavailable")], ["unavailable: retry"] * 2 + ["unavailable: fallback"])
        self.assertIn("tests_failed: retry", got["T-TRIAL-002"])
        self.assertIn("dead_process: retry", got["T-TRIAL-003"])
        self.assertIn("review_rejected: retry", got["T-TRIAL-003"])
        self.assertEqual(self.report["tasks"]["T-TRIAL-003"]["reviews"], ["CHANGES_REQUESTED", "APPROVE"])

    def test_nothing_reached_the_canonical_repository(self):
        c = self.report["canonical"]
        self.assertEqual(c["trial_commits_found_there"], [])
        self.assertTrue(c["remotes_of_the_copy_are_local"])
        branches = subprocess.run(["git", "-C", str(ROOT), "branch", "--list", "task/t-trial-*"], capture_output=True, text=True).stdout
        self.assertEqual(branches.strip(), "")

    def test_the_copy_has_no_way_to_the_network(self):
        env = {k: v for k, v in self.t.env.items() if k != "GIT_ALLOW_PROTOCOL"}            # the copy's own configuration alone forbids it too
        for url in ("https://127.0.0.1:9/x.git", "ssh://127.0.0.1/x.git"):
            p = subprocess.run(["git", "-C", str(self.t.repo), "push", url, "main"], capture_output=True, text=True, env=env)
            self.assertNotEqual(p.returncode, 0)
            self.assertIn("not allowed", p.stderr)
        self.assertFalse([k for k in self.t.env if "TOKEN" in k.upper() or "KEY" in k.upper()])

    def test_the_report_and_the_dashboard_say_that_it_was_simulated(self):
        self.assertIn("the workers", self.report["scripted"])
        self.assertFalse([x for x in self.report["real"] if "session" in x])
        doc = StateStore(self.t.state, create=False).read("orchestrate")
        view = snapshot.build_snapshot(orchestration=doc)["orchestration"]
        self.assertEqual(view["data_state"], "simulated")
        self.assertIn(view["last_successful_cycle"]["task_id"], self.report["tasks"])


class EdgeTests(unittest.TestCase):
    def test_the_reviewer_sees_a_missing_docstring_and_a_removed_function(self):
        old = 'def a():\n    """A."""\n'
        self.assertEqual(trial.script_review(lambda f: old, lambda f: old + 'def b():\n    """B."""\n', ["x.py"]), [])
        self.assertEqual(trial.script_review(lambda f: old, lambda f: "def b():\n    pass\n", ["x.py"]), ["x.py: a was removed", "x.py: b has no docstring"])

    def test_a_git_directory_in_the_environment_is_refused(self):
        with mock.patch.dict(os.environ, {"GIT_DIR": str(ROOT / ".git")}), self.assertRaises(trial.TrialRefused):
            trial.run(ROOT)

    def test_a_folder_that_cannot_be_removed_does_not_lose_the_report(self):
        def drive(t, **kw):
            return {"tasks": {}, "recoveries": [], "reviews": [], "stopped": "at once"}
        said = []
        with mock.patch.object(trial.Trial, "drive", drive), mock.patch.object(trial.Trial, "remove", side_effect=PermissionError):
            r = trial.run(ROOT, say=said.append)
        self.assertFalse(r["ok"])
        self.assertIn(r["folder"], said[-1])
        t = trial.Trial.__new__(trial.Trial)
        t.dir = Path(r["folder"])
        self.assertTrue(t.dir.name.startswith("supervisor-trial-"))
        t.remove()

    def test_live_workers_need_the_state_directory_with_verified_routes(self):
        with self.assertRaises(SystemExit), open(os.devnull, "w") as null:
            err, sys.stderr = sys.stderr, null
            try:
                trial.main(["--workers", "live"])
            finally:
                sys.stderr = err
        with tempfile.TemporaryDirectory() as d, self.assertRaises(OSError):       # no registry: nothing is started
            trial.run(ROOT, live=True, state_dir=Path(d))


if __name__ == "__main__":
    unittest.main()
