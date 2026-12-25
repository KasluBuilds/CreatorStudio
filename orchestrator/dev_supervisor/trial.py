"""Controlled trial of the worker cycle on a copy of a real repository (T-DEV-080).

    python -B -m dev_supervisor.trial [--json FILE] [--keep]                # scripted workers: needs no provider and no network
    python -B -m dev_supervisor.trial --workers live [--state-dir DIR]      # real worker sessions on verified zero-cost routes

The trial copies the committed state of this repository into a new temporary folder: a bare repository that plays the server
and a checkout whose only remote is that folder. Three small tasks with tests are added to the copy's registry, and the
production driver takes them from selection to a merged and closed record. The production parts are used unchanged:
``orchestrate`` with ``live_ports``, ``intake``, ``integrate`` with all nine gates, ``worker_tests``, the registry rules.

What is not real is replaced at the edges, and the report says so: ``LocalGitHub`` answers the ``gh`` commands from the bare
repository; its check "validate" runs the registry and handoff checks of the real workflow, not the whole test suite;
reviewer and record keeper are scripts. With ``--workers scripted`` the workers are scripts too, with three planned
incidents: a provider that answers 503, a worker killed in the middle, and work that fails its tests or its review first.

A scripted trial cannot change the canonical repository: it is only read to make the copy, the copy knows no other remote, git in
the copy may use no protocol but local files, and a trial refuses to start where the environment points git at another repository.
Live workers are ordinary sessions of this user account; for them only the copy's own configuration and the worker policy hold. At the end the report compares the canonical branch before and after and asks the
canonical repository for the trial's merge commits. Standard library only.
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from governance import handoff as gov_handoff

from . import dispatch_routing, integrate, memory_guard, orchestrate, review
from .lifecycle import GitWorktreeChecker, LaunchHandle, Supervisor, SupervisorPolicy
from .state_store import StateStore, parse_iso, utc_iso

__all__ = ["Trial", "TrialRefused", "run", "TASKS"]

REVIEWER = "trial-script-reviewer"
MODULE = "orchestrator/dev_supervisor/memory_guard.py"          # a real module of the repository; tasks 1 and 2 both change it
NEW = "orchestrator/dev_supervisor/trial_sample.py"
GATEWAY = {"ANTHROPIC_BASE_URL": "http://127.0.0.1:9", "ANTHROPIC_AUTH_TOKEN": "placeholder"}      # port 9: nothing listens
ROUTES = [("sim/route-a", "gemini", 2, ["implementation"]), ("sim/route-b", "groq", 2, ["implementation"]), ("sim/reviewer", "gemini", 3, ["review"])]

_TEST = '''"""Acceptance test of a trial task."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class T(unittest.TestCase):
    def test_it(self):
        from dev_supervisor.%s import %s as f
        for args, want in %r:
            self.assertEqual(f(*args), want, args)
'''


def _task(n: int, name: str, path: str, title: str, what: str, cases: list, extra: Sequence[str] = ()) -> Dict[str, Any]:
    return {"id": f"T-TRIAL-{n:03d}", "name": name, "path": path, "title": title, "description": what,
            "test": f"orchestrator/tests/test_trial_{n:03d}.py", "text": _TEST % (Path(path).stem, name, cases),
            "commands": [f"cd orchestrator && python -B -I -m unittest discover -s tests -p test_trial_{n:03d}.py", *extra]}


REAL_TEST = "cd orchestrator && python -B -I -m unittest discover -s tests -p test_dev_memory_guard.py"
TASKS = [
    _task(1, "headroom_mb", MODULE, "Memory guard: how much memory is left above the floor",
          "Add headroom_mb(free_mb, floor_mb): the free memory above the floor in whole MB, 0 when there is none, None when the reading is None.",
          [((3000, 1000), 2000), ((900, 1000), 0), ((None, 1000), None)], [REAL_TEST]),
    _task(2, "floor_text", MODULE, "Memory guard: the floor in words",
          "Add floor_text(floor_mb): '1.5 GB' for 1536, '512 MB' below 1024.", [((1536,), "1.5 GB"), ((512,), "512 MB"), ((2048,), "2.0 GB")], [REAL_TEST]),
    _task(3, "minutes_text", NEW, "A duration in words",
          "New module with minutes_text(seconds): '2 min 5 s' for 125, '45 s' below a minute.", [((125,), "2 min 5 s"), ((45,), "45 s")]),
]

# ------------------------------------------------------------------ the scripted people

WORKER = r'''
"""SCRIPTED WORKER of a trial: writes prepared text. No model, no network."""
import json, subprocess, sys, time
from pathlib import Path
task, model, scratch = sys.argv[1], sys.argv[2], Path(sys.argv[3])
prompt = sys.stdin.read()
runs = scratch / (task + ".runs")
run = (len(runs.read_text().splitlines()) if runs.exists() else 0) + 1
with open(runs, "a") as fh:
    fh.write(model + "\n")

def finish(ok, text):
    print(json.dumps({"type": "result", "subtype": "success", "is_error": not ok, "result": text}), flush=True)
    sys.exit(0 if ok else 1)

def commit(path, add, new=False):
    p = Path(path)
    p.write_text(add if new else p.read_text(encoding="utf-8").rstrip("\n") + "\n\n\n" + add, encoding="utf-8", newline="\n")
    subprocess.run(["git", "add", path], check=True)
    subprocess.run(["git", "commit", "-qm", "%s: scripted run %d" % (task, run)], check=True)

guard, sample = "orchestrator/dev_supervisor/memory_guard.py", "orchestrator/dev_supervisor/trial_sample.py"
if task == "T-TRIAL-001":
    if model == "sim/route-a":
        finish(False, "API Error: 503 service unavailable (SIMULATED)")
    commit(guard, 'def headroom_mb(free_mb, floor_mb):\n    """Free memory above the floor in MB, None when the reading is unknown."""\n'
                  '    return None if free_mb is None else max(0, free_mb - floor_mb)\n')
elif task == "T-TRIAL-002":                                  # wrong first; corrected only when the prompt carries the test output
    good = 'def floor_text(floor_mb):\n    """The floor in words."""\n    return f"{floor_mb} MB" if floor_mb < 1024 else f"{floor_mb / 1024:.1f} GB"\n'
    if "AssertionError" in prompt:
        text = Path(guard).read_text(encoding="utf-8")
        Path(guard).write_text(text[:text.index("def floor_text")].rstrip("\n") + "\n", encoding="utf-8", newline="\n")
        commit(guard, good)
    else:
        commit(guard, good.replace(":.1f", ":.0f"))
else:                                                        # killed with a half-written file, then rejected for a missing docstring
    if run == 1:
        Path(sample).write_text("# half written\n")
        (scratch / "half").write_text("x")
        time.sleep(300)
    body = '    minutes, rest = divmod(seconds, 60)\n    return f"{minutes} min {rest} s" if minutes else f"{rest} s"\n'
    doc = '    """A duration in words."""\n' if "has no docstring" in prompt else ""
    commit(sample, '"""Durations in words."""\n\n\ndef minutes_text(seconds):\n' + doc + body, new=True)
finish(True, "done")
'''


class ScriptLauncher:
    """Starts the scripted worker instead of claude; everything else of the lifecycle is the production code."""

    def __init__(self, script: Path, scratch: Path, env: Mapping[str, str]) -> None:
        self.script, self.scratch, self.env, self.procs = script, scratch, dict(env), {}

    def launch(self, spec: Any) -> LaunchHandle:
        model = spec.argv[spec.argv.index("--model") + 1]
        with open(spec.stdin_path, "rb") as fin, open(spec.stdout_path, "ab") as out, open(spec.stderr_path, "ab") as err:
            p = subprocess.Popen([sys.executable, "-B", "-I", str(self.script), Path(spec.cwd).name.upper(), model, str(self.scratch)],
                                 cwd=spec.cwd, stdin=fin, stdout=out, stderr=err, env=self.env)
        self.procs[p.pid] = p
        return LaunchHandle(p.pid)

    def owns(self, pid: int) -> bool:
        return pid in self.procs

    def poll(self, pid: int) -> Optional[int]:
        return self.procs[pid].poll()

    def terminate(self, pid: int) -> None:
        self.procs[pid].terminate()

    def kill(self, pid: int) -> None:
        self.procs[pid].kill()


def script_review(before: Callable[[str], str], after: Callable[[str], str], files: Sequence[str]) -> List[str]:
    """What the scripted reviewer looks at: every new function has a docstring and nothing that was there is gone."""
    findings = []
    for f in files:
        old, new = ({n.name: n for n in ast.walk(ast.parse(text)) if isinstance(n, ast.FunctionDef)} for text in (before(f), after(f)))
        findings += [f"{f}: {name} was removed" for name in old if name not in new]
        findings += [f"{f}: {name} has no docstring" for name, n in new.items() if name not in old and not ast.get_docstring(n)]
    return findings


# ------------------------------------------------------------------ the local stand-in for the server

class LocalGitHub:
    """Answers the ``gh`` commands the Supervisor uses, from a bare repository in the trial folder. Nothing leaves the machine."""

    def __init__(self, trial: "Trial") -> None:
        self.t, self.prs, self.checked = trial, {}, {}

    def __call__(self, args: Sequence[str], input: Optional[str] = None) -> Tuple[int, str]:
        a = list(args)
        opt = lambda k: a[a.index(k) + 1]                                                       # noqa: E731
        if a[:2] == ["pr", "list"]:
            found = [{"number": n} for n, p in self.prs.items() if p["branch"] == opt("--head") and p["state"] == "OPEN"]
            return 0, str(len(found)) if "--jq" in a else json.dumps(found)
        if a[:2] == ["pr", "create"]:
            self.prs[n := len(self.prs) + 1] = {"branch": opt("--head"), "state": "OPEN", "title": opt("--title"), "comments": [], "merge": None}
            return 0, f"https://local.invalid/pull/{n}\n"
        if a[0] == "api":
            return 0, json.dumps(self.prs[int(a[2].split("/")[-2])]["comments"])
        n = int(a[2])
        if a[:2] == ["pr", "comment"]:
            self.comment(n, input or "")
            return 0, ""
        if a[:2] == ["pr", "view"]:
            return 0, json.dumps(self.view(n))
        if a[:2] == ["pr", "merge"]:
            return self.merge(n, opt("--match-head-commit"))
        return 1, "this command is not known to the local stand-in"

    def comment(self, n: int, body: str) -> None:
        c = self.prs[n]["comments"]
        c.append({"id": 1000 * n + len(c), "body": body, "author_association": "OWNER", "created_at": utc_iso(time.time())})

    def view(self, n: int) -> Dict[str, Any]:
        p, git = self.prs[n], self.t.server
        head = git("rev-parse", "refs/heads/" + p["branch"])
        contains = git("rev-list", "--count", f"{head}..main") == "0"
        commits = [{"oid": c, "messageBody": "", "authors": [{"name": "trial worker"}]} for c in git("rev-list", f"main..{head}").split()]
        return {"number": n, "state": p["state"], "isDraft": False, "baseRefName": "main", "headRefName": p["branch"], "headRefOid": head,
                "mergeStateStatus": "CLEAN" if contains else "BEHIND", "files": [], "commits": commits,
                "statusCheckRollup": [{"name": integrate.REQUIRED_CHECK, "status": "COMPLETED", "conclusion": self.check(head)}],
                "mergeCommit": {"oid": p["merge"]} if p["merge"] else None}

    def check(self, head: str) -> str:
        """The offline commands of the real workflow's first step, on a clean export of the pushed head."""
        if head not in self.checked:
            where = self.t.dir / "check"
            self.t.git(self.t.repo, "worktree", "add", "--detach", str(where), head)
            try:
                ok = all(subprocess.run([sys.executable, "-B", "-m", "governance", *c], cwd=str(where / "orchestrator"), env=self.t.env,
                                        capture_output=True, timeout=120).returncode == 0 for c in (["validate"], ["handoff", "--check"]))
            finally:
                self.t.git(self.t.repo, "worktree", "remove", "--force", str(where))            # the export made above
            self.checked[head] = "SUCCESS" if ok else "FAILURE"
        return self.checked[head]

    def merge(self, n: int, head: str) -> Tuple[int, str]:
        p, git = self.prs[n], self.t.server
        if p["state"] != "OPEN" or git("rev-parse", "refs/heads/" + p["branch"]) != head:
            return 1, "the head moved"
        main = git("rev-parse", "main")
        if git("rev-list", "--count", f"{head}..{main}") != "0":
            return 1, "the branch is behind main"
        new = git("commit-tree", head + "^{tree}", "-p", main, "-p", head, "-m", f"Merge pull request #{n}: {p['title']}")
        git("update-ref", "refs/heads/main", new, main)
        p.update(state="MERGED", merge=new)
        return 0, ""


# ------------------------------------------------------------------ the trial

class TrialRefused(RuntimeError):
    pass


class Clock:
    """Real time plus what the trial skipped: a recorded waiting time is kept, but nobody sits through it."""
    offset = 0.0

    def __call__(self) -> float:
        return time.time() + self.offset


class Trial:
    def __init__(self, source: Path, *, say: Callable[[str], None] = lambda s: None) -> None:
        # These win over `git -C <copy>`, for example inside a git hook: every git call of the driver would work on that repository.
        aimed = sorted(k for k in os.environ if k.upper() in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY",
                                                               "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE", "GIT_CONFIG", "GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS"))
        if aimed:
            raise TrialRefused(f"{', '.join(aimed)} is set: git would work on another repository than the copy")
        self.source, self.say = Path(source).resolve(), say
        self.dir = Path(tempfile.mkdtemp(prefix="supervisor-trial-")).resolve()
        self.bare, self.repo, self.state, self.scratch = (self.dir / x for x in ("server.git", "repo", "state", "scratch"))
        # No token, no user configuration, and no way out: git may use local files only, whoever calls it in the copy.
        keep = ("PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE", "LANG", "LC_ALL")
        self.env = {k: v for k, v in os.environ.items() if k.upper() in keep}
        self.env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_ALLOW_PROTOCOL="file", GIT_TERMINAL_PROMPT="0")
        self.clock, self.killed, self.seen = Clock(), False, set()
        self.github = LocalGitHub(self)

    def git(self, cwd: Path, *args: str, stdin: Optional[str] = None, env: Optional[Mapping[str, str]] = None) -> str:
        p = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, env=dict(env or self.env), timeout=300,
                           input=None if stdin is None else stdin.encode("utf-8"))
        if p.returncode != 0:
            raise RuntimeError(f"git {args[0]} failed: {p.stderr.decode('utf-8', 'replace')[-300:]}")
        return p.stdout.decode("utf-8", "replace").strip()

    def server(self, *args: str) -> str:
        return self.git(self.bare, *args)

    def canonical(self) -> Dict[str, str]:
        """The branches a merge could have moved, read only."""
        out = {}
        for ref in ("refs/heads/main", "refs/remotes/origin/main"):
            p = subprocess.run(["git", "-C", str(self.source), "rev-parse", "--verify", "--quiet", ref], capture_output=True, text=True, timeout=60)
            out[ref] = p.stdout.strip()
        return out

    def prepare(self) -> None:
        for d in (self.bare, self.repo, self.state, self.scratch):
            d.mkdir()
        self.server("init", "-q", "--bare", "-b", "main")
        self.server("fetch", "-q", "--no-tags", "--update-shallow", str(self.source), "+HEAD:refs/heads/main")
        self.start = self.server("rev-parse", "main")
        for who in (self.bare, self.repo):
            if who is self.repo:
                self.git(self.repo, "init", "-q", "-b", "main")
            for k, v in (("user.name", "trial"), ("user.email", "trial@example.invalid"), ("core.autocrlf", "false"), ("gc.auto", "0"),
                         ("protocol.allow", "never"), ("protocol.file.allow", "always")):
                self.git(who, "config", k, v)
        self.git(self.repo, "remote", "add", "origin", str(self.bare))
        self.git(self.repo, "fetch", "-q", "--update-shallow", "origin")
        self.git(self.repo, "checkout", "-q", "-B", "main", "--track", "origin/main")
        reg = self.registry()
        now = datetime.now(timezone.utc).replace(microsecond=0)
        self.parked = [t["id"] for t in reg["tasks"] if t.get("status") == "PLANNED"]
        for t in reg["tasks"]:
            if t["id"] in self.parked:
                t["status"] = "BLOCKED"                          # only in the copy: a trial must not start the project's own tasks
        owner = reg["package_owners"]["dev_supervisor"]["owner"]          # only a package's owner may claim files in it
        for i, t in enumerate(TASKS):
            reg["tasks"].append({
                "id": t["id"], "title": t["title"], "description": t["description"], "owner": owner, "branch": f"task/{t['id'].lower()}",
                "worktree": f"../wt/{t['id'].lower()}", "status": "PLANNED", "depends_on": [], "exclusive_resources": [], "integration_agreements": [],
                "owned_paths": [t["path"]], "acceptance_criteria": [t["description"], "every new function has a docstring"],
                "test_requirements": list(t["commands"]), "integration_notes": "Exists only in the copy of a trial.", "priority": 10 - i,
                "lease": {"acquired": now.isoformat(), "expires": (now + timedelta(hours=24)).isoformat()}})
            (self.repo / t["test"]).write_text(t["text"], encoding="utf-8", newline="\n")
        self.git(self.repo, "add", *[t["test"] for t in TASKS])
        self.git(self.repo, "commit", "-qm", "trial: acceptance tests")
        self.git(self.repo, "push", "-q", "origin", "main")
        self.record(reg, "trial: three planned tasks")

    def registry(self) -> Dict[str, Any]:
        return json.loads(self.server("show", "main:ACTIVE_TASKS.json"))

    def record(self, reg: Mapping[str, Any], message: str) -> None:
        """Stands in for a registry-only pull request: registry and handoff change together on the server's main."""
        status = json.loads(self.server("show", "main:PROJECT_STATUS.json"))
        texts = {"ACTIVE_TASKS.json": json.dumps(reg, indent=2, ensure_ascii=False) + "\n", "SESSION_HANDOFF.md": gov_handoff.render(status, reg)}
        env = {**self.env, "GIT_INDEX_FILE": str(self.dir / "index")}
        main = self.server("rev-parse", "main")
        self.git(self.bare, "read-tree", main, env=env)
        for name, text in texts.items():
            blob = self.git(self.bare, "hash-object", "-w", "--stdin", stdin=text)
            self.git(self.bare, "update-index", "--add", "--cacheinfo", f"100644,{blob},{name}", env=env)
        new = self.git(self.bare, "commit-tree", self.git(self.bare, "write-tree", env=env), "-p", main, "-m", message)
        self.server("update-ref", "refs/heads/main", new, main)
        self.git(self.repo, "pull", "-q", "--ff-only", "origin", "main")

    # ---------------------------------------------------- the people of the trial

    def people(self, orch: orchestrate.Orchestrator, launcher: Any) -> bool:
        """What happens outside the driver: registry records, a review, and (scripted) a killed worker."""
        acted = False
        wanted = {"ACTIVATING": "ACTIVE", "CLOSING": "COMPLETED"}
        reg = self.registry()
        now = {t["id"]: t for t in reg["tasks"]}
        due = [e["task_id"] for e in orch.doc["tasks"].values() if e["stage"] in wanted and now[e["task_id"]]["status"] != wanted[e["stage"]]]
        if due:
            for tid in due:
                now[tid]["status"] = wanted[orch.doc["tasks"][tid]["stage"]]
            self.record(reg, "registry: " + ", ".join(f"{t} {now[t]['status']}" for t in due))
            acted = True
        for e in orch.doc["tasks"].values():
            if e["stage"] == "REVIEW" and (e["task_id"], e["diff"]) not in self.seen:
                self.seen.add((e["task_id"], e["diff"]))
                base = self.server("merge-base", "main", e["head"])
                files = self.server("diff", "--name-only", base, e["head"]).split()
                known = set(self.server("ls-tree", "-r", "--name-only", base).splitlines())
                findings = script_review(lambda f: self.server("show", f"{base}:{f}") if f in known else "", lambda f: self.server("show", f"{e['head']}:{f}"), files)
                raw = subprocess.run(["git", "-C", str(self.bare), "diff", "--binary", base, e["head"]], capture_output=True, env=self.env, timeout=60).stdout
                digest = integrate.diff_hash(integrate.real_git_runner(self.bare), "main", e["head"])
                self.github.comment(e["ref"], review.format_marker(e["ref"], digest, "CHANGES_REQUESTED" if findings else "APPROVE", REVIEWER)
                                    + "\n" + ("\n".join(findings) or f"read {len(raw)} bytes of diff; nothing to change"))
                acted = True
        if isinstance(launcher, ScriptLauncher) and not self.killed and (self.scratch / "half").exists():
            w = next(w for w in orch.registry.for_task("T-TRIAL-003") if w.pid in launcher.procs)
            launcher.procs[w.pid].kill()
            launcher.procs[w.pid].wait()
            self.killed = acted = True
        return acted

    def drive(self, *, live: bool, launcher: Any, supervisor: Optional[Callable[[StateStore, Any], Supervisor]] = None,
              base_env: Optional[Mapping[str, str]] = None, limit_s: float = 600.0) -> Dict[str, Any]:
        store = StateStore(self.state, clock=self.clock)
        sup = supervisor(store, launcher) if supervisor else Supervisor(
            store, launcher, worktree_checker=GitWorktreeChecker(), clock=self.clock, policy=SupervisorPolicy(backoff_base_s=1.0))
        ports = orchestrate.live_ports(self.repo, self.state, gh=self.github)
        ports.mode = orchestrate.SIMULATED                               # the server is a stand-in, so the record never says "live"
        memory = {} if live else {"free_memory": lambda: 8000}
        orch = orchestrate.Orchestrator(self.repo, sup, ports, limits=(2, 2), base_env=dict(base_env or GATEWAY), **memory)
        began, last = time.monotonic(), ""
        try:
            while time.monotonic() - began < limit_s:
                moved = orch.step()
                for line in moved:
                    self.say(line)
                tasks = orch.doc["tasks"]
                if len(tasks) == len(TASKS) and all(e["stage"] in orchestrate.FINISHED for e in tasks.values()):
                    break
                if self.people(orch, launcher) or moved:
                    continue
                waits = [parse_iso(e["not_before"]) for e in tasks.values() if e["stage"] == "LAUNCH" and e.get("not_before")]
                if not live and waits and min(waits) > self.clock():
                    self.clock.offset += min(waits) - self.clock() + 0.01
                time.sleep(2.0 if live else 0.1)
            else:
                last = f"stopped after {limit_s:.0f} s"
        finally:
            for p in getattr(launcher, "procs", {}).values():            # the trial's own children only
                if p.poll() is None:
                    p.kill()
                    p.wait()
            sup.close()
        return {**orch.doc, "stopped": last}

    def report(self, doc: Mapping[str, Any], before: Mapping[str, str], *, live: bool) -> Dict[str, Any]:
        after = self.canonical()
        merges = {t: e.get("merge_commit") for t, e in doc["tasks"].items() if e["stage"] == "DONE"}
        made = self.server("rev-list", f"{self.start}..main").split()

        def known(c: str) -> bool:
            return subprocess.run(["git", "-C", str(self.source), "cat-file", "-e", c + "^{commit}"], capture_output=True, timeout=60).returncode == 0
        if not known(self.start):                                        # otherwise "not found" would mean nothing
            raise RuntimeError("the canonical repository cannot be asked for commits")
        reached = [c for c in made if known(c)]
        statuses = {t["id"]: t["status"] for t in self.registry()["tasks"]}
        remotes = self.git(self.repo, "remote", "-v").split()
        tasks = {t["id"]: {"stage": (doc["tasks"].get(t["id"]) or {}).get("stage", "not started"), "registry": statuses[t["id"]],
                           "merge_commit": merges.get(t["id"]), "blocked": (doc["tasks"].get(t["id"]) or {}).get("blocked_reason", ""),
                           "recoveries": [f"{r['kind']}: {r['action']}" for r in doc["recoveries"] if r["task_id"] == t["id"]],
                           "reviews": [r["verdict"] for r in doc["reviews"] if r["task_id"] == t["id"]]} for t in TASKS}
        return {
            "ok": all(t["stage"] == "DONE" and t["registry"] == "COMPLETED" for t in tasks.values()) and not reached,
            "copied_commit": self.start, "tasks": tasks, "stopped": doc["stopped"], "parked_in_the_copy": self.parked,
            "canonical": {"unchanged": dict(before) == after, "before": dict(before), "after": after, "trial_commits_found_there": reached,
                          "remotes_of_the_copy_are_local": bool(remotes) and all(r in ("origin", "(fetch)", "(push)") or Path(r) == self.bare for r in remotes)},
            "real": ["the repository's files, history and registry rules", "processes, worktrees, commits and merges", "selection, dispatch gate, task tests, "
                     "intake, all merge gates"] + (["the worker sessions and their provider routes"] if live else []),
            "scripted": ["the server (a bare repository; its check runs only the registry and handoff checks)", "the reviewer", "the registry records"]
                        + ([] if live else ["the workers", "the provider and its 503", "the reading of free memory", "waiting times are skipped, not sat through"])}

    def remove(self) -> None:
        """Delete the trial's own temporary folder (git marks its objects read-only on Windows)."""
        def writable(fn: Any, path: str, _: Any) -> None:
            os.chmod(path, stat.S_IWRITE)
            fn(path)
        shutil.rmtree(self.dir, onexc=writable) if sys.version_info >= (3, 12) else shutil.rmtree(self.dir, onerror=writable)


def run(source: Path, *, live: bool = False, state_dir: Optional[Path] = None, say: Callable[[str], None] = lambda s: None,
        keep: bool = False, limit_s: Optional[float] = None) -> Dict[str, Any]:
    trial, out = Trial(source, say=say), {}
    try:
        before = trial.canonical()
        trial.prepare()
        routes = trial.state / "verified_routes.json"
        if live:
            from . import cli
            shutil.copyfile(dispatch_routing.registry_path(state_dir), routes)
            env = {**os.environ, "GIT_ALLOW_PROTOCOL": "file"}
            launcher = dispatch_routing.make_worker_launcher("claude", trial.state, env)
            sup = lambda store, la: cli.ConfiguredSupervisor(store, la, worktree_checker=GitWorktreeChecker(), repo_root=trial.repo)     # noqa: E731
            doc = trial.drive(live=True, launcher=launcher, supervisor=sup, base_env=env, limit_s=limit_s or 3600.0)
        else:
            routes.write_text(json.dumps({"routes": [{"model": m, "provider": p, "evidence": "SIMULATED route of a trial", "cost_zero": True,
                                                      "roles": r, "capability": c} for m, p, c, r in ROUTES]}), encoding="utf-8")
            (script := trial.dir / "worker.py").write_text(WORKER, encoding="utf-8")
            doc = trial.drive(live=False, launcher=ScriptLauncher(script, trial.scratch, trial.env), limit_s=limit_s or 600.0)
        out = trial.report(doc, before, live=live)
        return out
    finally:
        try:
            if not keep:
                trial.remove()
        except OSError:                                                  # a file in it is still open: the report matters more
            say(f"the trial folder could not be removed: {trial.dir}")
        if trial.dir.exists():
            out["folder"] = str(trial.dir)


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="python -B -m dev_supervisor.trial", description="Trial of the worker cycle on a copy of this repository.")
    ap.add_argument("--workers", choices=("scripted", "live"), default="scripted")
    ap.add_argument("--state-dir", help="live only: the Supervisor's state directory with verified_routes.json")
    ap.add_argument("--json", metavar="FILE", help="also write the report to a new file")
    ap.add_argument("--keep", action="store_true", help="keep the trial folder")
    a = ap.parse_args(argv)
    live = a.workers == "live"
    if live and not a.state_dir:
        ap.error("--workers live needs --state-dir")
    if live and not memory_guard.check(memory_guard.free_memory_mb(), memory_guard.min_free_mb())[0]:
        print("refused: not enough free memory for a worker session")
        return 1
    try:
        r = run(Path(__file__).resolve().parents[2], live=live, state_dir=Path(a.state_dir) if a.state_dir else None, say=lambda s: print("  " + s, flush=True), keep=a.keep)
    except TrialRefused as exc:
        print(f"refused: {exc}")
        return 1
    if a.json:
        with open(a.json, "x", encoding="utf-8") as fh:
            json.dump(r, fh, indent=1)
    for t, x in r["tasks"].items():
        print(f"{t}: {x['stage']}, registry {x['registry']}, merge {str(x['merge_commit'])[:12]}; {'; '.join(x['recoveries']) or 'no incident'}{' | ' + x['blocked'] if x['blocked'] else ''}")
    c = r["canonical"]
    print(f"canonical repository: {'unchanged' if c['unchanged'] else 'its main moved during the trial (by someone else if no trial commit is there)'}; "
          f"trial commits found there: {len(c['trial_commits_found_there'])}")
    print("real: " + "; ".join(r["real"]))
    print("scripted: " + "; ".join(r["scripted"]))
    if r["stopped"]:
        print(r["stopped"])
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
