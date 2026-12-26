"""T-ORB-001: a snapshot written by the real command for a real git repository is shown under its own project only."""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dev_supervisor import snapshot as sn  # noqa: E402

DESKTOP = Path(__file__).resolve().parents[2] / "dashboard" / "desktop"
NODE, GIT = shutil.which("node"), shutil.which("git")
LOAD = """
const orbit = require('./src/orbit'); const file = require('./src/orbit-file');
const v = orbit.fromLoad(file.load(process.argv[1]), Date.now(), process.argv[2]);
console.log(JSON.stringify({ state: v.state, message: v.message, sections: v.sections.map((s) => s.id), rows: v.sections.flatMap((s) => s.rows) }));
"""


@unittest.skipUnless(NODE and GIT, "needs node and git")
class SnapshotOfAProject(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def write(self, remote):
        repo = self.root / "repo"
        repo.mkdir()
        run = lambda *a: subprocess.run([GIT, "-C", str(repo), *a], check=True, capture_output=True)
        run("init", "-q", "-b", "trunk")
        run("-c", "user.name=t", "-c", "user.email=t@example.org", "commit", "-q", "--allow-empty", "-m", "x")
        if remote:
            run("remote", "add", "origin", remote)
        for d in ("state", "sessions", "projects"):
            (self.root / d).mkdir()
        out = self.root / "snap.json"
        self.assertEqual(sn.main(["--out", str(out), "--repo", str(repo), "--state-dir", str(self.root / "state"),
                                  "--sessions-dir", str(self.root / "sessions"), "--projects-dir", str(self.root / "projects")]), 0)
        return out

    def show(self, path, project):
        p = subprocess.run([NODE, "-e", LOAD, str(path), project], cwd=DESKTOP, capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def test_shown_under_its_own_project_and_refused_under_another(self):
        out = self.write("https://github.com/someone/thing.git")
        own = self.show(out, "someone/thing")
        rows = {r["name"]: r["text"] for r in own["rows"]}
        self.assertEqual((rows["project"], rows["branch"]), ("someone/thing", "trunk"))
        other = self.show(out, "KasluBuilds/CreatorStudio")
        self.assertEqual((other["state"], other["sections"]), ("invalid", []))
        self.assertIn("belongs to someone/thing", other["message"])

    def test_a_repository_without_a_remote_is_marked(self):
        got = self.show(self.write(None), "someone/thing")
        self.assertNotEqual(got["state"], "invalid")
        self.assertIn("does not say which project", got["message"])

    def test_a_file_cut_off_while_writing_is_an_error_not_an_empty_view(self):
        out = self.write(None)
        out.write_bytes(out.read_bytes()[:200])
        got = self.show(out, "someone/thing")
        self.assertEqual((got["state"], got["sections"]), ("invalid", []))
        self.assertEqual(self.show(self.root / "gone.json", "someone/thing")["state"], "offline")


if __name__ == "__main__":
    unittest.main()
