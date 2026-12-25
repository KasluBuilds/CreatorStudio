"""Tests of the worker cycle driver (T-DEV-079). Offline: disposable git repositories in temporary directories.

The workers and the reviewer are DETERMINISTIC PYTHON SCRIPTS, never a model: nothing here shows that a provider or a
language model works. In ``AcceptanceTests`` they are real processes, the test runner is the production one
(``worker_tests`` and ``testreq``) and every merge is a real git merge into a bare origin. ``DriverTests`` use a
launcher without processes for the failure paths.

Run from orchestrator/:  python -B -m unittest discover -s tests -p test_dev_orchestrate.py
"""
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dev_supervisor import cli, config as cfgmod, integrate, orchestrate, snapshot, testreq, worker_tests
from dev_supervisor.lifecycle import GitWorktreeChecker, LaunchHandle, Supervisor, SupervisorPolicy
from dev_supervisor.state_store import StateStore, parse_iso, utc_iso
from dev_supervisor.workers import Worker, WorkerRegistry, WorkerStatus

GATEWAY = {"ANTHROPIC_BASE_URL": "http://127.0.0.1:9", "ANTHROPIC_AUTH_TOKEN": "placeholder"}      # port 9: nothing listens
REVIEWER = "deterministic-reviewer"
GIT_ENV = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")}, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}

WORKER = '''
"""DETERMINISTIC WORKER: plays one task by a fixed script. No model, no network."""
import json, os, subprocess, sys, time
from pathlib import Path
task, model, scratch = sys.argv[1], sys.argv[2], Path(sys.argv[3])
prompt = sys.stdin.read()
runs = scratch / (task + ".runs")
run = (len(runs.read_text().splitlines()) if runs.exists() else 0) + 1
with open(runs, "a") as fh:
    fh.write(model + "\\n")

def finish(ok, text, code):
    print(json.dumps({"type": "result", "subtype": "success", "is_error": not ok, "result": text}), flush=True)
    sys.exit(code)

def commit(path, text):
    p = Path(path)
    p.parent.mkdir(exist_ok=True)
    p.write_text(text)
    subprocess.run(["git", "add", path], check=True)
    subprocess.run(["git", "commit", "-qm", task + ": run %d" % run], check=True)

print(json.dumps({"type": "system", "subtype": "init", "note": "deterministic worker, the text 503 here is no error"}), flush=True)
GOOD = '"""Module of %s."""\\n\\n\\ndef value():\\n    return 42\\n' % task
if task == "T-CYC-001":                         # a simulated HTTP 429 with a retry-after, then the work
    if run == 1:
        finish(False, "API Error: 429 too many requests, retry-after: 120 (SIMULATED)", 1)
    commit("alpha/mod.py", GOOD)
elif task == "T-CYC-002":                       # the first run is killed by the test with a half-written file on disk
    if run == 1:
        Path("beta").mkdir()
        Path("beta/mod.py").write_text("# half written\\n")
        (scratch / "beta.ready").write_text("x")
        time.sleep(120)
    (scratch / "beta.found").write_text(Path("beta/mod.py").read_text())
    commit("beta/mod.py", GOOD)
elif task == "T-CYC-003":                       # the first route answers a simulated HTTP 503 every time; then the module is
    if model == "sim/route-a":                  # wrong on purpose, repaired only when the prompt carries the test output
        finish(False, "API Error: 503 service unavailable (SIMULATED)", 1)
    commit("alpha/extra.py", GOOD if "AssertionError" in prompt else GOOD.replace("42", "41"))
elif task == "T-CYC-004":                       # no docstring; corrected only when the prompt carries the review findings
    if run == 1:
        (scratch / "gamma.ready").write_text("x")
        while not (scratch / "gamma.go").exists():
            time.sleep(0.02)
    commit("gamma/mod.py", GOOD if "docstring" in prompt else GOOD.split("\\n\\n\\n", 1)[1])
finish(True, "done", 0)
'''

REVIEW = '''
"""DETERMINISTIC REVIEWER: a separate process that reads the diff itself. Rejects a Python file without a docstring."""
import ast, hashlib, json, subprocess, sys
repo, base, head = sys.argv[1:4]
git = lambda *a: subprocess.run(["git", "-C", repo, *a], check=True, capture_output=True).stdout
mb = git("merge-base", base, head).decode().strip()
bad = [f for f in git("diff", "--name-only", mb, head).decode().split() if f.endswith(".py")
       and not ast.get_docstring(ast.parse(git("show", head + ":" + f)))]
print(json.dumps({"diff": hashlib.sha256(git("diff", "--binary", mb, head)).hexdigest()[:16], "reviewer": "%s",
                  "verdict": "CHANGES_REQUESTED" if bad else "APPROVE", "findings": "missing docstring: " + ", ".join(bad) if bad else ""}))
''' % REVIEWER


IDENTITY = ("-c", "user.name=gate", "-c", "user.email=gate@example.invalid")


def git(cwd, *args, stdin=None):
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, env=GIT_ENV,
                       input=None if stdin is None else stdin.encode("utf-8"))       # bytes: Windows would add carriage returns
    if r.returncode != 0:
        raise AssertionError(f"git {args}: {r.stderr.decode('utf-8', 'replace')}")
    return r.stdout.decode("utf-8").replace("\r\n", "\n").strip()


TEMPLATES, TEMPLATE_LOCK = {}, threading.Lock()


class Clock:
    """Real time plus an offset, so that recorded waiting times can be skipped but are still kept to."""
    offset = 0.0

    def __call__(self):
        return time.time() + self.offset


class ScriptLauncher:
    """Starts the deterministic worker as a real process. The claude command line of the spec is never run."""

    def __init__(self, sandbox):
        self.box, self.procs = sandbox, {}

    def launch(self, spec):
        model = spec.argv[spec.argv.index("--model") + 1]
        task = Path(spec.cwd).name.upper()
        with open(spec.stdin_path, "rb") as fin, open(spec.stdout_path, "ab") as out, open(spec.stderr_path, "ab") as err:
            p = subprocess.Popen([sys.executable, "-B", str(self.box.scripts / "worker.py"), task, model, str(self.box.scratch)],
                                 cwd=spec.cwd, stdin=fin, stdout=out, stderr=err, env=GIT_ENV)
        self.procs[p.pid] = p
        self.box.started.append(p)
        return LaunchHandle(p.pid)

    def owns(self, pid):
        return pid in self.procs

    def poll(self, pid):
        return self.procs[pid].poll()

    def terminate(self, pid):
        self.procs[pid].terminate()

    def kill(self, pid):
        self.procs[pid].kill()


class PowerCut(BaseException):
    """The driver dies here: nothing after this point runs, so the state directory holds exactly what a crash leaves."""


class FakeLauncher:
    """No process: ``play(cwd, run, model)`` does the work at once and returns (exit code or None, log text)."""

    def __init__(self, play):
        self.play, self.codes, self.models, self.prompts, self.cut_at, self.pid = play, {}, [], [], None, None

    def after_crash(self):
        """The launcher of a new driver process: it owns none of the processes, but the same launches are counted."""
        new = FakeLauncher(self.play)
        new.models, new.prompts = self.models, self.prompts
        return new

    def launch(self, spec):
        pid = self.pid or 900001 + len(self.models)
        self.models.append(spec.argv[spec.argv.index("--model") + 1])
        self.prompts.append(Path(spec.stdin_path).read_text(encoding="utf-8"))
        code, log = self.play(Path(spec.cwd), len(self.models), self.models[-1])
        Path(spec.stdout_path).write_text(log, encoding="utf-8")
        self.codes[pid] = code
        if self.cut_at == len(self.models):
            raise PowerCut                                               # the process exists, its pid was never saved
        return LaunchHandle(pid)

    def owns(self, pid):
        return pid in self.codes

    def poll(self, pid):
        return self.codes[pid]

    def terminate(self, pid):
        self.codes[pid] = 1

    kill = terminate


class Sandbox:
    def __init__(self, tc, tasks, routes, template=False):
        self.tmp = Path(tempfile.mkdtemp(prefix="cycle-"))
        self.started = []
        unittest.addModuleCleanup(shutil.rmtree, self.tmp, True) if isinstance(tc, type) else tc.addCleanup(shutil.rmtree, self.tmp, True)
        if template:                                                     # a copy of a repository made once per task list
            with TEMPLATE_LOCK:
                key = json.dumps(tasks)
                if key not in TEMPLATES:
                    TEMPLATES[key] = Sandbox(AcceptanceTests, tasks, routes).tmp
            shutil.rmtree(self.tmp)
            shutil.copytree(TEMPLATES[key], self.tmp)
            cfg = self.tmp / "repo" / ".git" / "config"
            cfg.write_text(cfg.read_text().replace(TEMPLATES[key].name, self.tmp.name))
        self.origin, self.repo, self.state = self.tmp / "origin.git", self.tmp / "repo", self.tmp / "state"
        self.scripts, self.scratch = self.tmp / "scripts", self.tmp / "scratch"
        for d in (self.repo, self.state, self.scripts, self.scratch):
            d.mkdir(exist_ok=True)
        (self.scripts / "worker.py").write_text(WORKER, encoding="utf-8")
        (self.scripts / "review.py").write_text(REVIEW, encoding="utf-8")
        (self.state / "verified_routes.json").write_text(json.dumps({"routes": [
            {"model": m, "provider": p, "evidence": "SIMULATED route of a test", "cost_zero": True, "roles": roles, "capability": c}
            for m, p, c, roles in routes]}), encoding="utf-8")
        if not template:
            self.init(tasks)
        self.clock, self.refusals, self.merge_calls, self.before_merge, self.approved = Clock(), [], 0, None, set()

    def init(self, tasks):
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)], check=True, env=GIT_ENV)
        git(self.repo, "init", "-q", "-b", "main")
        for k, v in (("user.name", "sandbox"), ("user.email", "sandbox@example.invalid"), ("core.autocrlf", "false"), ("gc.auto", "0")):
            git(self.repo, "config", k, v)
        (self.repo / "tests").mkdir()
        for mod in ("alpha.mod", "alpha.extra", "beta.mod", "gamma.mod"):
            (self.repo / "tests" / f"test_{mod.replace('.', '_')}.py").write_text(
                f"import unittest\n\nfrom {mod} import value\n\n\nclass T(unittest.TestCase):\n    def test_value(self):\n"
                "        self.assertEqual(value(), 42)\n", encoding="utf-8")
        (self.repo / "ACTIVE_TASKS.json").write_text(json.dumps({"shared_files": {}, "tasks": tasks}, indent=1), encoding="utf-8")
        (self.repo / "DEVELOPMENT_TRACKER.json").write_text('{"tasks": []}', encoding="utf-8")
        git(self.repo, "add", "tests", "ACTIVE_TASKS.json", "DEVELOPMENT_TRACKER.json")
        git(self.repo, "commit", "-qm", "base")
        git(self.repo, "remote", "add", "origin", str(self.origin))
        git(self.repo, "push", "-q", "-u", "origin", "main")

    # ---------------------------------------------------- ports of the disposable repository

    def server_commit(self, path, text, message):
        """A commit on main made in the bare origin itself, as a hosting service does it."""
        o = self.origin
        old, blob = git(o, "rev-parse", "main"), git(o, "hash-object", "-w", "--stdin", stdin=text)
        rows = [x for x in git(o, "ls-tree", "main").splitlines() if not x.endswith("\t" + path)] + [f"100644 blob {blob}\t{path}"]
        new = git(o, *IDENTITY, "commit-tree", git(o, "mktree", stdin="\n".join(rows) + "\n"), "-p", old, "-m", message)
        git(o, "update-ref", "refs/heads/main", new, old)

    def set_status(self, task_id, status):
        """Stands in for the registry-only pull requests: a commit on main, and the main checkout sees the same file."""
        reg = json.loads(git(self.origin, "show", "main:ACTIVE_TASKS.json"))
        next(t for t in reg["tasks"] if t["id"] == task_id)["status"] = status
        text = json.dumps(reg, indent=1)
        self.server_commit("ACTIVE_TASKS.json", text, f"registry: {task_id} {status}")
        (self.repo / "ACTIVE_TASKS.json").write_text(text, encoding="utf-8")
        return True, ""

    def publish(self, w, e):
        git(w.worktree, "push", "-q", "origin", w.branch)
        return {"ok": True, "ref": w.branch}

    def review(self, w, e):
        r = subprocess.run([sys.executable, "-B", str(self.scripts / "review.py"), w.worktree, "origin/main", e["head"]],
                           capture_output=True, text=True, check=True, env=GIT_ENV)
        verdict = json.loads(r.stdout)
        self.approved |= {verdict["diff"]} if verdict["verdict"] == "APPROVE" else set()
        return verdict

    def merge(self, e):
        """The LOCAL gate, working in the bare origin only: it checks the pushed branch, the base, the verdict it saw from the
        review process for this diff and the sealed test evidence. Then it makes a real merge commit (the branch contains
        main, so the merged tree is the branch's) and moves main only if main is still what it checked."""
        self.merge_calls += 1
        if self.before_merge:
            self.before_merge(e)
        o = self.origin
        main, head = git(o, "rev-parse", "main", e["ref"]).split()
        why = ""
        if head != e["head"]:
            why = "the pushed head differs"
        elif git(o, "rev-list", "--count", f"{head}..{main}") != "0":
            why = "the branch is behind main"
        elif integrate.diff_hash(integrate.real_git_runner(o), main, head) not in self.approved:
            why = "not approved"
        elif not self.evidence_ok(e["task_id"], head, e["diff"]):
            why = "no test evidence for this head"
        if why:
            self.refusals.append((e["task_id"], why))
            return {"outcome": "REFUSED", "detail": why}
        new = git(o, *IDENTITY, "commit-tree", head + "^{tree}", "-p", main, "-p", head, "-m", f"Merge {e['task_id']}")
        git(o, "update-ref", "refs/heads/main", new, main)
        return {"outcome": "MERGED", "detail": ""}

    def evidence_ok(self, tid, head, diff):
        texts = next(t for t in json.loads((self.repo / "ACTIVE_TASKS.json").read_text())["tasks"] if t["id"] == tid)["test_requirements"]
        rec, why = testreq.EvidenceStore(self.state).load(tid, head)
        return testreq.check_evidence(testreq.classify_all(texts), texts, rec, why, task_id=tid, head=head, diff_sha=diff)[0] == testreq.PASS

    # ---------------------------------------------------- driver

    def driver(self, launcher, *, scanner=None, limits=(2, 2), **ports):
        """A new driver process as far as the code can tell: everything comes from the state directory and git."""
        store = StateStore(self.state, clock=self.clock)
        sup = Supervisor(store, launcher, worktree_checker=GitWorktreeChecker(), clock=self.clock, sleep=lambda s: None,
                         policy=SupervisorPolicy(backoff_base_s=1.0))
        scanner = scanner or (lambda st, reg, root: worker_tests.WorkerTestScanner(st, reg, root, clock=self.clock, free_memory=lambda: 8000, floor=1))
        p = {"registry": self.set_status, "publish": self.publish, "review": self.review, "merge": self.merge, **ports}
        return orchestrate.Orchestrator(self.repo, sup, orchestrate.Ports(scanner=scanner, **p), limits=limits, base_env=dict(GATEWAY),
                                        free_memory=lambda: 8000)

    def document(self):
        return StateStore(self.state, create=False).read("orchestrate")

    def events(self):
        return [{"kind": e["kind"], "ts": e["ts"], **(e.get("data") or {})} for e in StateStore(self.state, create=False).read_events()[0]]

    def skip_waits(self):
        """Move the clock to the end of the earliest recorded waiting time, if nothing else is left to do now."""
        until = [parse_iso(e["not_before"]) for e in self.document()["tasks"].values() if e["stage"] == "LAUNCH" and e.get("not_before")]
        if until and min(until) > self.clock():
            self.clock.offset += min(until) - self.clock() + 0.01


def task(n, paths, module, *, priority=0, depends=()):
    tid = f"T-CYC-{n:03d}"
    return {"id": tid, "title": f"task {n}", "description": "write the module", "status": "PLANNED", "owner": "claude:sandbox",
            "branch": f"task/t-cyc-{n:03d}", "worktree": f"../wt/{tid.lower()}", "depends_on": list(depends), "owned_paths": paths,
            "acceptance_criteria": ["value() returns 42"], "test_requirements": [f"python -B -m unittest tests.test_{module}"],
            "priority": priority}


ROUTES = [("sim/route-a", "gemini", 2, ["implementation"]), ("sim/route-b", "groq", 2, ["implementation"]),
          ("sim/reviewer", "gemini", 3, ["review"])]


class AcceptanceTests(unittest.TestCase):
    """One run of four tasks with real processes, judged by git history and the durable state only."""

    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(cls.stop_processes)
        cls.box = box = Sandbox(cls, [
            task(3, ["alpha/extra.py"], "alpha_extra", priority=8),        # inside alpha/, so it must wait for task 1
            task(4, ["gamma/"], "gamma_mod", priority=5, depends=["T-CYC-002"]),
            task(2, ["beta/"], "beta_mod", priority=9),
            task(1, ["alpha/"], "alpha_mod", priority=10)], ROUTES)
        cls.first, cls.restarted_at, cls.killed = None, None, False
        launcher = ScriptLauncher(box)
        orch = box.driver(launcher)

        def another_developer(e):                                            # main moves right before the first merge
            box.before_merge = None
            box.server_commit("NOTES.txt", "unrelated\n", "unrelated change")
        box.before_merge = another_developer
        end = time.time() + 300
        while time.time() < end:
            moved = orch.step()
            if os.environ.get("CYCLE_TRACE"):
                print(round(time.time() - end + 300, 1), moved, flush=True)
            doc = box.document()
            if cls.first is None:
                cls.first = doc
            if not cls.killed and (box.scratch / "beta.ready").exists():
                pid = next(w.pid for w in orch.registry.for_task("T-CYC-002"))
                launcher.procs[pid].kill()                                   # a process this test started
                launcher.procs[pid].wait()
                cls.killed = True
            if cls.restarted_at is None and (box.scratch / "gamma.ready").exists():
                # The driver goes away while a worker runs; the worker finishes unobserved; a new driver starts.
                orch.sup.close()
                (box.scratch / "gamma.go").write_text("x")
                for p in box.started:
                    p.wait(timeout=30)
                cls.restarted_at = len(box.events())
                launcher = ScriptLauncher(box)
                orch = box.driver(launcher)
            if all(e["stage"] in orchestrate.FINISHED for e in doc["tasks"].values()) and not doc["queue"]:
                break
            box.skip_waits()
            if not moved:
                time.sleep(0.2)
        orch.sup.close()
        cls.doc, cls.log = box.document(), box.events()
        cls.log_git = git(box.origin, "log", "--first-parent", "--format=%H %s", "main").splitlines()
        cls.merges = {line.split()[-1]: line.split()[0] for line in cls.log_git if " Merge T-CYC" in line}

    @classmethod
    def stop_processes(cls):
        for p in cls.box.started:
            if p.poll() is None:
                p.kill()
            p.wait()

    def ev(self, kind, tid):
        return [(i, e) for i, e in enumerate(self.log) if e["kind"] == kind and e.get("task_id") == tid]

    def recoveries(self, tid, kind):
        return [r for r in self.doc["recoveries"] if r["task_id"] == tid and r["kind"] == kind]

    def test_every_task_is_really_merged_and_closed_and_the_queue_is_empty(self):
        self.assertEqual({t: e["stage"] for t, e in self.doc["tasks"].items()}, {f"T-CYC-00{n}": "DONE" for n in range(1, 5)})
        self.assertEqual(self.doc["queue"], [])
        self.assertEqual(sorted(self.merges), [f"T-CYC-00{n}" for n in range(1, 5)])        # one merge commit per task
        self.assertEqual(sum(" Merge T-CYC" in line for line in self.log_git), 4)
        reg = json.loads(git(self.box.origin, "show", "main:ACTIVE_TASKS.json"))
        self.assertEqual({t["status"] for t in reg["tasks"]}, {"COMPLETED"})
        for f in ("alpha/mod.py", "alpha/extra.py", "beta/mod.py", "gamma/mod.py"):
            self.assertIn("return 42", git(self.box.origin, "show", "main:" + f))
        for t, sha in self.merges.items():
            self.assertEqual(self.doc["tasks"][t]["merge_commit"], sha)
        self.assertIn(self.doc["last_success"]["merge_commit"], self.merges.values())

    def test_every_merged_head_has_its_own_tests_and_an_independent_review_of_its_exact_diff(self):
        for t, sha in self.merges.items():
            head, base = git(self.box.origin, "rev-parse", sha + "^2"), git(self.box.origin, "rev-parse", sha + "^1")
            raw = subprocess.run(["git", "-C", str(self.box.origin), "diff", "--binary", git(self.box.origin, "merge-base", base, head), head],
                                 capture_output=True, env=GIT_ENV).stdout
            diff = hashlib.sha256(raw).hexdigest()[:16]
            self.assertTrue(self.box.evidence_ok(t, head, diff), t)
            ok = [r for r in self.doc["reviews"] if r["task_id"] == t and r["diff"] == diff and r["verdict"] == "APPROVE"]
            self.assertTrue(ok, t)
            self.assertEqual(ok[-1]["reviewer"], REVIEWER)
            self.assertNotEqual(ok[-1]["reviewer"], ok[-1]["author"])

    def test_two_workers_ran_at_once_and_never_more(self):
        live, most, together = set(), 0, set()
        for e in self.log:
            if e["kind"] == "launch_done":
                live.add(e["task_id"])
            elif e["kind"] in ("worker_exited", "worker_failed", "worker_blocked", "worker_lost", "worker_stopped"):
                live.discard(e["task_id"])
            if len(live) >= most:
                most, together = len(live), set(live)
        self.assertEqual(most, 2, together)
        self.assertEqual(sorted(t for t, e in self.first["tasks"].items()), ["T-CYC-001", "T-CYC-002"])    # highest priority first

    def test_the_third_task_waited_for_the_path_and_the_fourth_for_its_dependency(self):
        why = {q["task_id"]: " ".join(q["reasons"]) for q in self.first["queue"]}
        self.assertIn("path conflict: alpha/extra.py is also owned by T-CYC-001", why["T-CYC-003"])
        self.assertIn("waits for T-CYC-002", why["T-CYC-004"])
        for later, earlier in (("T-CYC-003", "T-CYC-001"), ("T-CYC-004", "T-CYC-002")):
            first_commit = git(self.box.origin, "log", "--reverse", "--format=%H", f"--grep={later}: run", "main").splitlines()[0]
            self.assertIn(self.merges[earlier], git(self.box.origin, "rev-list", first_commit).splitlines())   # it started from that merge

    def test_the_killed_worker_was_recovered_with_its_uncommitted_file(self):
        self.assertTrue(self.killed)
        self.assertEqual((self.box.scratch / "beta.found").read_text(), "# half written\n")
        self.assertEqual(len(self.recoveries("T-CYC-002", "dead_process")), 1)
        self.assertEqual(WorkerRegistry(StateStore(self.box.state, create=False)).for_task("T-CYC-002")[0].restart_count, 1)

    def test_the_simulated_429_waited_for_retry_after_and_the_503_changed_the_route(self):
        (_, a), (_, b) = self.ev("launch_done", "T-CYC-001")[:2]
        self.assertGreaterEqual(parse_iso(b["ts"]) - parse_iso(a["ts"]), 119)
        self.assertEqual(self.recoveries("T-CYC-001", "rate_limited")[0]["retry_after"], 120)
        self.assertEqual((self.box.scratch / "T-CYC-003.runs").read_text().split(), ["sim/route-a"] * 3 + ["sim/route-b"] * 2)
        r = self.recoveries("T-CYC-003", "unavailable")
        self.assertEqual([x["action"] for x in r], ["retry", "retry", "fallback"])
        self.assertEqual((r[-1]["from"], r[-1]["to"]), ("gemini/sim/route-a", "groq/sim/route-b"))

    def test_failed_tests_and_a_rejected_review_were_corrected_with_the_findings(self):
        for t, kind, n in (("T-CYC-003", "tests_failed", 2), ("T-CYC-004", "review_rejected", 2)):
            self.assertEqual(len(self.recoveries(t, kind)), 1, t)
            commits = git(self.box.origin, "log", "--format=%s", f"--grep={t}: run", "main").splitlines()
            self.assertEqual(len(commits), n)
        self.assertIn("return 41", git(self.box.origin, "log", "-p", "--format=", "main", "--", "alpha/extra.py"))
        verdicts = [r["verdict"] for r in self.doc["reviews"] if r["task_id"] == "T-CYC-004"]
        self.assertEqual((verdicts[0], verdicts[-1]), ("CHANGES_REQUESTED", "APPROVE"))

    def test_the_gate_refused_a_branch_behind_main_and_the_merge_came_after_a_new_test_run(self):
        t, why = self.box.refusals[0]
        self.assertEqual(why, "the branch is behind main")
        self.assertTrue(self.recoveries(t, "base_moved"))
        unrelated = next(line.split()[0] for line in self.log_git if line.endswith("unrelated change"))
        self.assertIn(unrelated, git(self.box.origin, "rev-list", self.merges[t] + "^2").splitlines())

    def test_the_restarted_driver_took_over_the_running_worker_without_starting_it_again(self):
        self.assertIsNotNone(self.restarted_at)
        self.assertEqual([r["action"] for r in self.recoveries("T-CYC-004", "dead_process")], ["result_adopted"])
        self.assertEqual(len((self.box.scratch / "T-CYC-004.runs").read_text().split()), 2)          # the second run is the review correction
        self.assertTrue(any(e["kind"] == "worker_lost" for e in self.log[self.restarted_at:]))
        after = {e["task_id"] for e in self.log[self.restarted_at:] if e["kind"] == "cycle_stage" and e["stage"] == "DONE"}
        self.assertIn("T-CYC-004", after)

    def test_the_record_calls_itself_simulated(self):
        snap = snapshot.build_snapshot(orchestration=self.doc)
        self.assertEqual(snap["orchestration"]["data_state"], "simulated")
        self.assertEqual(snap["orchestration"]["last_successful_cycle"], self.doc["last_success"])


# ------------------------------------------------------------------ failure paths without processes

OK_LOG = json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "done"}) + "\n"


def err_log(text):
    return json.dumps({"type": "result", "subtype": "success", "is_error": True, "result": text}) + "\n"


def write(cwd, text='"""Doc."""\n\n\ndef value():\n    return 42\n', path="alpha/mod.py", commit=True):
    p = cwd / path
    p.parent.mkdir(exist_ok=True)
    p.write_text(text, encoding="utf-8")
    if commit:
        git(cwd, "add", path)
        git(cwd, "commit", "-qm", "work")


def good(cwd, run, model):
    write(cwd, f'"""Run {run}."""\n')
    return 0, OK_LOG


class InstantScanner:
    """Stands in for the production scanner: every finished head passes at once (the acceptance test uses the real one)."""

    def __init__(self, store, view, root):
        self.store, self.view = store, view

    def scan(self):
        entries = {}
        for w in self.view.workers.values():
            if w.status == WorkerStatus.EXITED:
                g = integrate.real_git_runner(Path(w.worktree))
                entries[w.worker_id] = {"state": "PASSED", "detail": "instant", "head": g(["rev-parse", "HEAD"])[1].decode().strip(),
                                        "diff_sha256": integrate.diff_hash(g, "origin/main", "HEAD")}
        self.store.write("worker_tests", {"entries": entries})


class _DriverCases(unittest.TestCase):
    """Run by ``DriverTests``, several at a time: almost all of their time is spent waiting for git."""

    def make(self, play=good, routes=ROUTES, tasks=None, **kw):
        self.box = Sandbox(self, tasks or [task(1, ["alpha/"], "alpha_mod")], routes, template=True)
        self.launcher = FakeLauncher(play)
        self.ports = {"scanner": InstantScanner, "registry": lambda t, s: (True, ""), "publish": lambda w, e: {"ok": True, "ref": w.branch},
                      "review": self.approve, "merge": self.push_merge, **kw}
        self.orch = self.box.driver(self.launcher, **self.ports)
        self.addCleanup(lambda: self.orch.sup.close())

    @staticmethod
    def approve(w, e):
        return {"verdict": "APPROVE", "reviewer": REVIEWER, "diff": e["diff"], "findings": ""}

    def push_merge(self, e):
        self.box.merge_calls += 1
        git(e["worktree"], "push", "-q", "origin", e["head"] + ":main")
        return {"outcome": "MERGED", "detail": ""}

    def cut(self, step_until):
        """Run until the armed PowerCut hits, then start a new driver from what is on disk."""
        with self.assertRaises(PowerCut):
            for _ in range(60):
                step_until()
                self.box.skip_waits()
        self.launcher = self.launcher.after_crash()
        self.again()

    def cut_before_running_is_written(self, nth):
        """Dies after the nth launch is in the worker registry and before stage RUNNING is in the state document."""
        go = self.orch._go

        def dying(e, stage, *a, **kw):
            if stage == "RUNNING" and len(self.launcher.models) == nth:
                raise PowerCut
            return go(e, stage, *a, **kw)
        self.orch._go = dying
        self.cut(self.orch.step)

    def merge_outside(self, tid="T-CYC-001"):
        """Someone merges the task's branch with a merge commit; main moves on afterwards."""
        git(self.box.document()["tasks"][tid]["worktree"], "push", "-q", "-f", "origin", "HEAD:refs/heads/outside")
        return self.merge_pushed()

    def merge_pushed(self):
        o = self.box.origin
        new = git(o, *IDENTITY, "commit-tree", git(o, "merge-tree", "--write-tree", "main", "outside"), "-p", "main", "-p", "outside", "-m", "outside merge")
        git(o, "update-ref", "refs/heads/main", new)
        self.box.server_commit("NOTES.txt", "later\n", "later change")
        return new

    def again(self):
        self.orch.sup.close()
        self.orch = self.box.driver(self.launcher, **self.ports)

    def run_to(self, *stages, tid="T-CYC-001", steps=60):
        for _ in range(steps):
            self.orch.step()
            e = self.box.document()["tasks"].get(tid)
            if e and e["stage"] in stages:
                return e
            self.box.skip_waits()
        self.fail(f"never reached {stages}: {e}")

    def kinds(self):
        return [(r["kind"], r["action"]) for r in self.box.document()["recoveries"]]

    def test_a_crash_between_the_merge_and_its_record_never_merges_twice(self):
        self.make()
        self.run_to("MERGE")
        merge = self.ports["merge"]

        def merge_then_die(e):
            merge(e)
            raise PowerCut
        self.orch.ports.merge = merge_then_die
        with self.assertRaises(PowerCut):
            self.orch.step()
        self.assertEqual(self.box.document()["tasks"]["T-CYC-001"]["stage"], "MERGE")      # merged, never recorded
        self.again()
        self.run_to("DONE")
        self.assertEqual(self.box.merge_calls, 1)

    def test_a_crash_between_assignment_and_launch_uses_the_assigned_worker_through_the_gate(self):
        self.make()

        def die(worker_id):
            raise PowerCut
        self.orch.sup.spawn = die
        self.cut(self.orch.step)
        w, = self.orch.registry.for_task("T-CYC-001")
        self.assertEqual(w.status, WorkerStatus.ASSIGNED)
        self.orch.free_memory = lambda: 1
        for _ in range(3):
            self.orch.step()
        self.assertEqual(self.launcher.models, [])                               # the gate refuses: too little memory
        self.assertIn("memory guard", self.box.document()["tasks"]["T-CYC-001"]["waiting"])
        self.orch.free_memory = lambda: 8000
        self.assertEqual(self.run_to("DONE")["worker_id"], w.worker_id)
        self.assertEqual(len(self.launcher.models), 1)

    def crash_play(self, nth, end):
        """Every run before the nth fails, the nth ends as given, later ones do the work."""
        return lambda cwd, run, model: (1, "") if run < nth else end(cwd, run, model) if run == nth else good(cwd, run, model)

    def test_a_crash_inside_a_launch_is_blocked_and_never_started_twice(self):
        for nth in (1, 2):                                                       # the first launch, and the launch of a retry
            with self.subTest(launch=nth):
                self.make(self.crash_play(nth, lambda *a: (None, "")))
                self.launcher.cut_at = nth
                self.cut(self.orch.step)
                self.assertIn("during a launch", self.run_to("BLOCKED")["blocked_reason"])
                for _ in range(3):
                    self.orch.step()
                self.assertEqual(len(self.launcher.models), nth)
                w, = self.orch.registry.for_task("T-CYC-001")
                self.assertEqual(w.status, WorkerStatus.LOST)
                self.orch.unblock("T-CYC-001", "no worker session is running")
                self.assertEqual(self.orch.registry.workers[w.worker_id].status, WorkerStatus.STOPPED)
                self.run_to("DONE")
                self.assertEqual(len(self.launcher.models), nth + 1)

    def test_a_crash_inside_a_launch_keeps_the_slot_until_unblock(self):
        two = [task(1, ["alpha/"], "alpha_mod", priority=2), task(2, ["beta/"], "beta_mod", priority=1)]
        self.make(lambda cwd, run, model: (None, ""), tasks=two, limits=(1, 1))
        self.launcher.cut_at = 1
        self.cut(self.orch.step)
        self.run_to("BLOCKED")
        for _ in range(4):
            self.orch.step()
        doc = self.box.document()
        self.assertEqual((len(self.launcher.models), list(doc["tasks"])), (1, ["T-CYC-001"]))
        self.assertEqual(doc["queue"][0]["reasons"], ["waiting for a worker slot (1 of 1 in use)"])
        self.orch.unblock("T-CYC-001", "no worker session is running")
        self.run_to("RUNNING")
        self.assertEqual(len(self.launcher.models), 2)

    def merged_earlier(self, play):
        """The task's branch exists and an earlier pull request of it, one note, is merged with a merge commit."""
        self.make(play)
        wt = self.box.tmp / "earlier"
        git(self.box.repo, "worktree", "add", "-q", "-b", "task/t-cyc-001", str(wt), "origin/main")
        write(wt, "note\n", "alpha/NOTE.txt")
        git(self.box.repo, "worktree", "remove", "--force", str(wt))
        self.merge_branch()

    def merge_branch(self):
        git(self.box.repo, "push", "-q", "-f", "origin", "task/t-cyc-001:refs/heads/outside")
        return self.merge_pushed()

    def test_an_earlier_merge_of_the_same_branch_is_not_the_tasks_work(self):
        def draft(cwd, run, model):
            write(cwd, "half\n", commit=False)
            return 0, OK_LOG
        first = {"draft": draft, "429": lambda *a: (1, err_log("API Error: 429")), "nothing": lambda *a: (0, OK_LOG)}
        for name, end in first.items():
            with self.subTest(name):
                self.merged_earlier(lambda cwd, run, model: end(cwd, run, model) if run == 1 else good(cwd, run, model))
                e = self.run_to("DONE", "BLOCKED")
                self.assertEqual((e["stage"], len(self.launcher.models), self.box.merge_calls), ("DONE", 2, 1))
                self.assertIn("alpha/mod.py", git(self.box.origin, "ls-tree", "-r", "--name-only", "main"))

    def test_work_merged_by_someone_else_on_a_branch_merged_earlier_is_still_found(self):
        def play(cwd, run, model):
            good(cwd, run, model)
            self.sha = self.merge_branch()                                       # before CHECK has seen the head
            return 0, OK_LOG
        self.merged_earlier(play)
        e = self.run_to("DONE", "BLOCKED")
        self.assertEqual((e["stage"], e["merge_commit"], len(self.launcher.models), self.box.merge_calls), ("DONE", self.sha, 1, 0))

    def test_an_entry_without_a_recorded_start_is_a_question_never_done(self):
        self.merged_earlier(lambda cwd, run, model: (0, OK_LOG) if run == 1 else good(cwd, run, model))
        self.run_to("RUNNING")
        self.orch.doc["tasks"]["T-CYC-001"].pop("start")
        e = self.run_to("DONE", "BLOCKED")
        self.assertEqual((e["stage"], len(self.launcher.models)), ("BLOCKED", 1))
        self.assertIn("check whether the task's work is merged", e["blocked_reason"])
        self.orch.unblock("T-CYC-001", "it is not merged")
        self.run_to("DONE")
        self.assertEqual((len(self.launcher.models), self.box.merge_calls), (2, 1))

    def test_a_worker_that_finished_around_a_crash_is_taken_over_not_repeated(self):
        for nth in (1, 2):
            for inside in (True, False):
                with self.subTest(launch=nth, inside=inside):
                    self.make(self.crash_play(nth, good))
                    if inside:
                        self.launcher.cut_at = nth
                        self.cut(self.orch.step)
                    else:
                        self.cut_before_running_is_written(nth)
                    self.run_to("DONE")
                    self.assertEqual(len(self.launcher.models), nth)
                    self.assertIn(("dead_process", "result_adopted"), self.kinds())

    def test_a_worker_still_running_after_a_crash_is_watched_not_repeated(self):
        for nth in (1, 2):
            with self.subTest(launch=nth):
                self.make(self.crash_play(nth, lambda *a: (None, "")))
                if nth == 2:
                    self.run_to("RUNNING")
                self.launcher.pid = os.getpid() if nth == 1 else None
                launch = self.launcher.launch

                def alive_second(spec):                                          # only the crashed run has a living pid
                    self.launcher.pid = os.getpid() if len(self.launcher.models) + 1 == nth else None
                    return launch(spec)
                self.launcher.launch = alive_second
                self.cut_before_running_is_written(nth)
                self.run_to("RUNNING")
                for _ in range(4):
                    self.orch.step()
                self.assertEqual(self.box.document()["tasks"]["T-CYC-001"]["stage"], "RUNNING")
                self.assertEqual(len(self.launcher.models), nth)

    def test_a_task_merged_by_someone_else_is_closed_and_not_worked_on_again(self):
        def rejected(w, e):
            return {**self.approve(w, e), "verdict": "CHANGES_REQUESTED", "findings": "x"}
        for stage, review in (("CHECK", None), ("PUBLISH", None), ("REVIEW", None), ("LAUNCH", rejected), ("MERGE", None)):
            with self.subTest(stage):
                self.make(**({"review": review} if review else {}))
                e = self.run_to("REVIEW" if review else stage)
                if review:
                    self.orch.step()
                    self.assertEqual(self.box.document()["tasks"]["T-CYC-001"]["stage"], "LAUNCH")
                sha = self.merge_outside()
                if stage == "MERGE":                                             # and its worktree is already cleaned up
                    git(self.box.repo, "worktree", "remove", "--force", e["worktree"])
                e = self.run_to("DONE")
                self.assertEqual((e["merge_commit"], len(self.launcher.models), self.box.merge_calls), (sha, 1, 0))

    def test_a_new_head_is_tested_days_after_the_worker_ended(self):
        state = {"approve": False}

        def slow_review(w, e):
            if not state["approve"]:
                return {"verdict": "PENDING", "findings": "asked"}
            self.box.approved.add(e["diff"])
            return self.approve(w, e)
        def play(cwd, run, model):
            write(cwd)
            return 0, OK_LOG
        self.make(play, scanner=None, registry=lambda t, st: self.box.set_status(t, st), publish=lambda w, e: self.box.publish(w, e),
                  merge=lambda e: self.box.merge(e), review=slow_review)

        def reach(stage):
            end = time.time() + 240
            while time.time() < end:
                self.orch.step()
                e = self.box.document()["tasks"]["T-CYC-001"]
                if e["stage"] in (stage, "BLOCKED"):
                    return e
                time.sleep(0.2)
            self.fail(e)
        first = reach("REVIEW")
        self.box.clock.offset += 49 * 3600
        self.box.server_commit("NOTES.txt", "later\n", "later change")
        state["approve"] = True
        e = reach("DONE")
        self.assertEqual(e["stage"], "DONE", e.get("blocked_reason"))
        self.assertNotEqual(e["tested_head"], first["head"])
        self.assertTrue(self.box.refusals)
        self.assertEqual(len(self.launcher.models), 1)

    def test_a_worktree_held_by_another_task_is_a_duplicate_assignment(self):
        self.make(tasks=[task(1, ["alpha/"], "alpha_mod"), {**task(2, ["beta/"], "beta_mod"), "status": "COMPLETED"}])
        self.run_to("LAUNCH")
        wt = self.orch.doc["tasks"]["T-CYC-001"]["worktree"]
        git(self.box.repo, "worktree", "add", "-q", "-b", "task/t-cyc-001", wt, "origin/main")
        self.orch.registry.add(Worker(worker_id="w-other", role="worker", task_id="T-CYC-002", branch="task/x", worktree=wt, owner_stream="s",
                                      provider="gemini", model="sim/route-a"))
        e = self.run_to("BLOCKED")
        self.assertIn("duplicate assignment", e["blocked_reason"])
        self.assertEqual(self.launcher.models, [])

    def test_uncommitted_work_is_kept_recorded_and_finished_by_the_next_worker(self):
        def play(cwd, run, model):
            if run == 1:
                write(cwd, "half\n", "alpha/my draft.txt", commit=False)
                return 0, OK_LOG
            self.assertEqual((cwd / "alpha/my draft.txt").read_text(), "half\n")
            git(cwd, "add", "alpha/my draft.txt")
            return good(cwd, run, model)
        self.make(play)
        self.orch.step()
        e = self.run_to("LAUNCH")
        for _ in range(8):
            self.orch.step()
            e = self.box.document()["tasks"]["T-CYC-001"]
            if e.get("kept_work"):
                break
        self.assertEqual(e["kept_work"]["worktree"], e["worktree"])
        self.assertTrue(any("alpha" in f for f in e["kept_work"]["uncommitted"]))
        self.run_to("DONE")
        self.assertIn("uncommitted work of an earlier attempt", self.launcher.prompts[1])
        self.assertIn("alpha/my draft.txt", git(self.box.origin, "ls-tree", "-r", "--name-only", "main"))

    def test_never_committing_ends_blocked_with_the_work_kept_and_unblock_tries_again(self):
        def play(cwd, run, model):
            if run <= 3:
                write(cwd, f"draft {run}\n", commit=False)
                return 0, OK_LOG
            return good(cwd, run, model)
        self.make(play)
        e = self.run_to("BLOCKED")
        self.assertIn("incomplete_commit", e["blocked_reason"])
        self.assertEqual(len(self.launcher.models), 3)                         # first run and two retries
        self.assertEqual((Path(e["worktree"]) / "alpha/mod.py").read_text(), "draft 3\n")
        self.orch.step()
        self.assertEqual(len(self.launcher.models), 3)                         # blocked means nothing starts
        with self.assertRaises(RuntimeError):
            self.orch.unblock("T-CYC-001", " ")
        self.orch.unblock("T-CYC-001", "looked at the draft")
        self.run_to("DONE")

    def test_files_outside_the_owned_paths_never_reach_the_merge(self):
        def play(cwd, run, model):
            write(cwd, f"{run}\n", "beta/x.py")
            return 0, OK_LOG
        self.make(play)
        self.assertIn("beta/x.py", self.run_to("BLOCKED")["blocked_reason"])
        self.assertEqual(self.box.merge_calls, 0)

    def test_timeout_and_silence_stop_the_worker_and_retry(self):
        for jump, kind in ((SupervisorPolicy().max_runtime_s + 5, "timeout"), (SupervisorPolicy().heartbeat_stale_s + 5, "stale")):
            with self.subTest(kind):
                self.make(lambda cwd, run, model: (None, "") if run == 1 else good(cwd, run, model))
                self.run_to("RUNNING")
                self.box.clock.offset += jump
                self.run_to("DONE")
                self.assertEqual(self.kinds(), [(kind, "retry")])

    def test_no_fallback_to_a_weaker_or_unverified_route(self):
        self.make(lambda cwd, run, model: (1, err_log("API Error: 503")),
                  routes=[("sim/strong", "gemini", 3, ["implementation", "review"]), ("sim/rev", "groq", 3, ["review"])])
        # The weaker route appears after the first choice; allocation would prefer it, the fallback must not take it.
        self.run_to("RUNNING")
        p = self.box.state / "verified_routes.json"
        reg = json.loads(p.read_text())
        reg["routes"] += [{"model": "sim/weak", "provider": "groq", "evidence": "x", "cost_zero": True, "roles": ["implementation"], "capability": 2},
                          {"model": "sim/paid", "provider": "groq", "evidence": "x", "cost_zero": False, "roles": ["implementation"], "capability": 5}]
        p.write_text(json.dumps(reg))
        e = self.run_to("BLOCKED")
        self.assertIn("no other verified route of at least the same capability", e["blocked_reason"])
        self.assertEqual(set(self.launcher.models), {"sim/strong"})
        self.assertEqual(len(self.launcher.models), 3)

    def test_a_provider_that_is_away_or_answers_rubbish_is_left_and_used_again_once_it_works(self):
        for text, kind in (("API Error: Unable to connect to API (ECONNREFUSED)", "unavailable"),
                           ("API returned an empty or malformed response (HTTP 200)", "invalid_answer")):
            with self.subTest(kind):
                two = [task(1, ["alpha/"], "alpha_mod", priority=2), task(2, ["beta/"], "beta_mod", priority=1)]

                def play(cwd, run, model):
                    if model == "sim/route-a" and cwd.name == "t-cyc-001":       # down during the first task only
                        return 1, err_log(text)
                    write(cwd, path=("alpha" if cwd.name == "t-cyc-001" else "beta") + "/mod.py")
                    return 0, OK_LOG
                self.make(play, tasks=two, limits=(1, 1))
                self.assertEqual(self.run_to("DONE")["route"]["model"], "sim/route-b")
                self.assertEqual(self.kinds(), [(kind, "retry"), (kind, "retry"), (kind, "fallback")])
                self.assertEqual(self.run_to("TEST", "PUBLISH", "REVIEW", "MERGE", tid="T-CYC-002")["route"]["model"], "sim/route-a")
                self.assertEqual(self.launcher.models, ["sim/route-a"] * 3 + ["sim/route-b", "sim/route-a"])

    def test_without_an_eligible_route_nothing_starts_until_there_is_one(self):
        self.make(routes=[("sim/rev", "groq", 3, ["review"])])
        for _ in range(3):
            self.orch.step()
        doc = self.box.document()
        self.assertEqual((doc["tasks"], self.launcher.models), ({}, []))
        self.assertIn("route", " ".join(doc["queue"][0]["reasons"]))
        p = self.box.state / "verified_routes.json"
        reg = json.loads(p.read_text())
        reg["routes"].append({"model": "sim/new", "provider": "gemini", "evidence": "x", "cost_zero": True, "roles": ["implementation"], "capability": 2})
        p.write_text(json.dumps(reg))
        self.box.clock.offset += orchestrate.SELECT_EVERY_S + 1
        self.assertEqual(self.run_to("DONE")["route"]["model"], "sim/new")

    def test_a_review_by_the_author_or_for_another_diff_is_never_accepted(self):
        for change in ({"reviewer": "SIM/route-a"}, {"diff": "0" * 16}, {"reviewer": ""}, {"verdict": "LGTM"}):
            with self.subTest(change):
                self.make(review=lambda w, e: {**self.approve(w, e), **change})
                self.assertIn("no valid independent review", self.run_to("BLOCKED")["blocked_reason"])
                self.assertEqual(self.box.merge_calls, 0)

    def test_a_pending_review_waits_with_its_reason(self):
        self.make(review=lambda w, e: {"verdict": "PENDING", "findings": "asked"})
        self.run_to("REVIEW")
        for _ in range(5):
            self.orch.step()
        e = self.box.document()["tasks"]["T-CYC-001"]
        self.assertEqual((e["stage"], e["waiting"]), ("REVIEW", "review: asked"))

    def test_a_gate_that_keeps_refusing_or_lies_about_a_merge_ends_blocked(self):
        for outcome in ("REFUSED", "MERGED"):
            with self.subTest(outcome):
                self.make(merge=lambda e: {"outcome": outcome, "detail": "policy says no"})
                e = self.run_to("BLOCKED")
                self.assertIn("the merge gate refused 4 times", e["blocked_reason"])
                self.assertEqual(git(self.box.origin, "log", "--format=%s", "main"), "base")

    def test_a_failing_port_is_retried_and_then_blocked(self):
        token = "ghp_" + "a1B2" * 9
        printed = []

        def broken(w, e):
            raise OSError("no network " + token)
        self.make(publish=broken)
        step = self.orch.step
        self.orch.step = lambda: printed.extend(step())
        self.assertIn("stage PUBLISH failed 4 times: OSError", self.run_to("BLOCKED")["blocked_reason"])
        self.assertTrue(any("BLOCKED" in p for p in printed))
        self.assertNotIn(token, "".join(printed))                                # what the command prints is scrubbed too

    def test_single_errors_over_a_long_review_do_not_block(self):
        polls = []

        def flaky(w, e):
            polls.append(1)
            if len(polls) % 3 == 0:
                raise OSError("no network")
            return self.approve(w, e) if len(polls) > 20 else {"verdict": "PENDING", "findings": "asked"}
        self.make(review=flaky)
        self.assertEqual(self.run_to("DONE", "BLOCKED")["stage"], "DONE")

    def test_a_supervised_reviewer_of_the_task_is_not_its_author(self):
        def by_worker(w, e):
            self.orch.registry.workers.setdefault("w-reviewer", Worker(
                worker_id="w-reviewer", role="reviewer", task_id="T-CYC-001", branch="b", worktree="elsewhere", owner_stream="s",
                provider="gemini", model="sim/reviewer", status=WorkerStatus.EXITED))
            return {**self.approve(w, e), "reviewer": "w-reviewer"}
        self.make(review=by_worker)
        self.assertEqual(self.run_to("DONE", "BLOCKED")["stage"], "DONE")

    def test_an_exclusive_resource_has_one_holder(self):
        two = [{**task(1, ["alpha/"], "alpha_mod"), "exclusive_resources": ["resolve"]},
               {**task(2, ["beta/"], "beta_mod"), "exclusive_resources": ["resolve"]}]
        self.make(tasks=two)
        self.orch.step()
        doc = self.box.document()
        self.assertEqual(list(doc["tasks"]), ["T-CYC-001"])
        self.assertEqual(doc["queue"][0]["reasons"], ["exclusive resource resolve is held by T-CYC-001"])

    def test_per_route_limit_uses_the_second_route(self):
        two = [task(1, ["alpha/"], "alpha_mod"), task(2, ["beta/"], "beta_mod")]
        self.make(lambda cwd, run, model: (None, ""), tasks=two, limits=(2, 1))
        for _ in range(4):
            self.orch.step()
        self.assertEqual(self.orch.queue()[0], [])
        self.assertEqual(sorted(self.launcher.models), ["sim/route-a", "sim/route-b"])

    def test_a_free_slot_is_needed_and_the_higher_priority_goes_first(self):
        self.make(tasks=[task(1, ["alpha/"], "alpha_mod", priority=1), task(2, ["beta/"], "beta_mod", priority=2)], limits=(1, 1))
        self.orch.step()
        doc = self.box.document()
        self.assertEqual(list(doc["tasks"]), ["T-CYC-002"])
        self.assertEqual(doc["queue"][0]["reasons"], ["waiting for a worker slot (1 of 1 in use)"])

    def test_the_plan_writes_nothing_and_names_the_next_step_and_the_reasons(self):
        self.make(tasks=[task(1, ["alpha/"], "alpha_mod"), task(3, ["alpha/extra.py"], "alpha_extra")])
        self.orch.step()
        self.orch.sup.close()
        before = {p: p.read_bytes() for p in self.box.state.rglob("*") if p.is_file()}
        cfg = cfgmod.from_dict({"state_dir": str(self.box.state), "repo_root": str(self.box.repo)})
        out = io.StringIO()
        svc = cli.build_services(cfg)
        svc.out, svc.env = out, {}
        self.assertEqual(cli.main(["orchestrate"], services=svc), 0)
        self.assertIn("T-CYC-001 ACTIVATING: wait until the task is ACTIVE", out.getvalue())
        self.assertRegex(out.getvalue(), r"T-CYC-003 waits: .*path conflict: alpha/extra.py")
        self.assertEqual(before, {p: p.read_bytes() for p in self.box.state.rglob("*") if p.is_file()})


def setUpModule():
    """The failure cases start now and run side by side with the acceptance run; ``DriverTests`` collects them."""
    def one(name):
        result = unittest.TestResult()
        DriverTests.Cases(name).run(result)
        return result
    pool = ThreadPoolExecutor(6)
    unittest.addModuleCleanup(pool.shutdown)
    DriverTests.results = {n: pool.submit(one, n) for n in unittest.defaultTestLoader.getTestCaseNames(DriverTests.Cases)}


class DriverTests(unittest.TestCase):
    Cases, results = _DriverCases, {}

    def test_failure_paths(self):
        self.assertGreater(len(self.results), 15)
        for name, future in self.results.items():
            with self.subTest(name):
                result = future.result()
                self.assertEqual(result.testsRun, 1)
                self.assertTrue(result.wasSuccessful(), "\n".join(t for _, t in result.errors + result.failures))


del _DriverCases                       # not collected a second time by the loader


class ClassifyTests(unittest.TestCase):
    def kind(self, status, log="", err="", **kw):
        w = Worker(worker_id="w", role="worker", task_id="T", branch="b", worktree="x", owner_stream="s", status=status, **kw)
        facts = orchestrate.log_facts(log, err)
        return orchestrate.classify_failure(w, facts)[0], facts["retry_after"]

    def test_failure_kinds(self):
        F, E, L = WorkerStatus.FAILED, WorkerStatus.EXITED, WorkerStatus.LOST
        bad = {"failures": ["exit:1"], "exit_code": 1}
        for want, got in (
                (("rate_limited", 30), self.kind(F, err_log("API Error: 429 {'retry-after': '30'}"), **bad)),
                (("rate_limited", None), self.kind(F, "", "HTTP 429", **bad)),
                (("unavailable", None), self.kind(F, err_log("API Error: 503"), **bad)),
                (("unavailable", None), self.kind(F, err_log("API Error: Connection error."), **bad)),
                (("unavailable", None), self.kind(F, err_log("API Error: Request timed out."), **bad)),
                (("unavailable", None), self.kind(F, err_log('API Error: 502 {"error":"bad gateway"}'), **bad)),
                (("invalid_answer", None), self.kind(F, err_log("API returned an empty or malformed response (HTTP 200)"), **bad)),
                (("invalid_answer", None), self.kind(F, err_log("API Error: invalid JSON in the response"), **bad)),
                (("worker_error", None), self.kind(F, err_log("my script got connection refused on port 5000"), **bad)),
                (("unavailable", None), self.kind(F, err_log("API Error (500 {'type':'api_error'})"), **bad)),
                (("unavailable", None), self.kind(F, "", "API Error: Connection error.", **bad)),
                (("worker_error", None), self.kind(F, err_log("API Error: 400 invalid request"), **bad)),
                (("worker_error", None), self.kind(F, err_log('API Error: 400 {"message":"Invalid JSON body in request"}'), **bad)),
                (("worker_error", None), self.kind(F, err_log("The client under test raises API error: connection refused in test_x"), **bad)),
                (("context_exhausted", None), self.kind(F, err_log("API Error: 500 prompt is too long, context window exceeded"), **bad)),
                (("context_exhausted", None), self.kind(F, err_log("Prompt is too long"), **bad)),
                (("timeout", None), self.kind(F, "", failures=["timeout"])),
                (("launch_error", None), self.kind(F, "", failures=["launch_error:OSError"])),
                (("dead_process", None), self.kind(F, "", **bad)),
                (("dead_process", None), self.kind(L, "")),
                (("launch_unknown", None), self.kind(L, "", note="launch outcome unknown")),
                (("interrupted", None), self.kind(F, "", failures=["exit:3221225786"], exit_code=0xC000013A)),
                (("interrupted", None), self.kind(E, "", exit_code=0)),
                (("worker_error", None), self.kind(F, err_log("the disk is full"), **bad))):
            self.assertEqual(got, want)

    def test_a_worker_that_only_talks_about_429_is_not_rate_limited(self):
        log = json.dumps({"type": "assistant", "message": "HTTP 429 and 503 are handled, retry-after: 5"}) + "\n"
        self.assertEqual(self.kind(WorkerStatus.FAILED, log, failures=["exit:1"], exit_code=1), ("dead_process", None))


class LivePortTests(unittest.TestCase):
    """The production ports with a fake ``gh``: nothing here contacts GitHub."""

    def merge(self, gates, outcome="MERGED"):
        calls = []

        def fake(pr, *, yes=False, **kw):
            calls.append(yes)
            return integrate.Result(pr=pr, gates=gates, outcome=outcome if yes else "DRY_RUN", note="n")
        with mock.patch.object(integrate, "integrate", fake):
            r = orchestrate.live_ports(Path("."), "x", gh=lambda *a, **k: self.fail("gh was called")).merge({"ref": 7})
        return r["outcome"], calls

    def gates(self, **bad):
        names = orchestrate.cycle.EXPECTED_GATES + ("tests",)
        return [integrate.Gate(i + 1, n, bad.get(n, integrate.PASS), "pending" if n == "checks" else "") for i, n in enumerate(names)]

    def test_merging_goes_through_integrate_and_only_when_its_dry_run_passes(self):
        self.assertEqual(self.merge(self.gates()), ("MERGED", [False, True]))
        self.assertEqual(self.merge(self.gates(), "LOCKED"), ("WAIT", [False, True]))
        self.assertEqual(self.merge(self.gates(checks=integrate.FAIL)), ("WAIT", [False]))
        self.assertEqual(self.merge(self.gates(scope=integrate.FAIL)), ("REFUSED", [False]))
        self.assertEqual(self.merge(self.gates(tests=integrate.FAIL)), ("REFUSED", [False]))

    def test_a_review_counts_only_for_the_current_diff_and_not_from_the_author(self):
        d = "a" * 16

        def comment(reviewer, digest):
            body = orchestrate.review.format_marker(7, digest, "APPROVE", reviewer)
            return {"id": 1, "body": body, "created_at": "2026-01-01T00:00:00Z", "author_association": "OWNER"}
        for c, want in ((comment("rev-1", d), "APPROVE"), (comment("rev-1", "b" * 16), "PENDING"), (comment("w-1", d), "PENDING"), (None, "PENDING")):
            gh = lambda args, inp=None: (0, json.dumps([c] if c else []))      # noqa: E731, B023
            r = orchestrate.live_ports(Path("."), "x", gh=gh).review(SimpleNamespace(worker_id="w-1"), {"ref": 7, "diff": d})
            self.assertEqual(r["verdict"], want)


class SnapshotTests(unittest.TestCase):
    def test_data_state(self):
        from datetime import datetime, timezone
        now = time.time()
        doc = {"tasks": {"T": {"task_id": "T", "stage": "BLOCKED", "waiting": "", "blocked_reason": "why"}}, "mode": "live", "updated": utc_iso(now)}
        view = lambda d: snapshot.build_snapshot(orchestration=d, now=datetime.fromtimestamp(now, timezone.utc))["orchestration"]   # noqa: E731
        self.assertEqual(view(doc)["data_state"], "live")
        self.assertEqual(view(doc)["waiting"], [{"task_id": "T", "stage": "BLOCKED", "reason": "why"}])
        self.assertEqual(view({**doc, "updated": utc_iso(now - 5000)})["data_state"], "stale")
        self.assertEqual(view({**doc, "mode": None})["data_state"], "simulated")
        for damaged in (None, {"tasks": {"T": {}}}, {"tasks": {"T": None}}, {"tasks": {}, "reviews": 3}, {"tasks": {}, "limits": 7}):
            self.assertEqual(view(damaged)["data_state"], "unavailable", damaged)


if __name__ == "__main__":
    unittest.main()
