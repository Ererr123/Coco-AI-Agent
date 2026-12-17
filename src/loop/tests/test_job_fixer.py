"""
When she's stuck on her own bug, Claude looks first (job_fixer.py): what it's sent, which changes are kept, and what
the server does with the result. Claude's CLI is a stub here; a throwaway git repo stands in for this one.

    python -m unittest tests.test_job_fixer -v     (from src/loop)
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

LOOP = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(LOOP), str(LOOP / "tests")]
import job_apply_server as srv  # noqa: E402
import job_fixer  # noqa: E402
from test_job_apply_server import Base  # noqa: E402

URL = "https://job-boards.greenhouse.io/acme/jobs/5310840008"
SNAPSHOT = {"site": "job-boards.greenhouse.io", "fields": [
    {"label": "Location*", "kind": "combobox", "wanted": "Gainesville, Florida", "shown": "",
     "html": '<div><input id="loc" role="combobox"><div class="single-value">Gainesville, Florida</div></div>'},
    {"label": "Email*", "kind": "text", "wanted": "(a typed answer)", "html": "<span>palmtree@example.com</span>"}]}
PROFILE = {"first_name": "Palmtree", "email": "palmtree@example.com", "city": "Gainesville", "state": "FL",
           "school": "Example University", "remote_ok": "Yes"}


class Redact(unittest.TestCase):
    def test_your_details_are_blanked_everywhere(self):
        out = json.dumps(job_fixer.redact(SNAPSHOT, PROFILE))
        for private in ("Gainesville", "palmtree@example.com"):
            self.assertNotIn(private, out)
        self.assertIn("[yours], Florida", out)
        self.assertIn("combobox", out)   ## The page's own markup stays


class CheckChange(unittest.TestCase):
    def patch(self, *added):
        return "--- a/x\n+++ b/x\n" + "".join(f"+{l}\n" for l in added)

    def test_a_small_change_to_her_filler_is_kept(self):
        self.assertIsNone(job_fixer.check_change(["src/loop/extension/content.js", "src/loop/tests/test_x.py"],
                                                 self.patch("const k = keys.slice(0, 3);")))

    def test_other_files_big_changes_and_reaching_out_are_not(self):
        self.assertIn("outside", job_fixer.check_change(["src/loop/window.py"], self.patch("x = 1")))
        self.assertIn("too big", job_fixer.check_change(["src/loop/job_answers.py"], self.patch(*["x = 1"] * 400)))
        for line in ("import socket", "fetch('https://example.com')", "chrome.tabs.create({})", "open('x').read()",
                     "navigator.sendBeacon(u, d)", "os.remove(p)", "el.src = u"):
            self.assertIn("reaches outside", job_fixer.check_change(["src/loop/extension/content.js"], self.patch(line)), line)


def git(*args, cwd):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=cwd, check=True,
                   capture_output=True)


class Attempt(unittest.TestCase):
    """A throwaway repo with one uncommitted change, and a stub Claude that edits the copy it's given."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "repo"
        content = self.root / "src/loop/extension/content.js"
        content.parent.mkdir(parents=True)
        content.write_text("const a = 1;\n", encoding="utf-8")
        (self.root / "src/loop/tests").mkdir()
        git("init", "-q", cwd=self.root)
        git("add", "-A", cwd=self.root)
        git("commit", "-q", "-m", "start", cwd=self.root)
        content.write_text("const a = 1;\nconst b = 2;\n", encoding="utf-8")   ## Your uncommitted work
        self.data = Path(self.tmp.name) / "data"
        self.data.mkdir()
        self.calls = []

    def tearDown(self):
        self.tmp.cleanup()

    def fixer(self, edit, said, tests_ok=True):
        def run(cmd, **kw):
            self.calls.append(cmd)
            if "unittest" in cmd:
                return subprocess.CompletedProcess(cmd, 0 if tests_ok else 1, "", "FAIL: test_x (t.T.test_x)\n")
            self.assertIn("<untrusted-page>", kw["input"])
            self.assertTrue((Path(kw["cwd"]) / "src/loop/extension/content.js").read_text().endswith("const b = 2;\n"))
            edit(Path(kw["cwd"]))
            return subprocess.CompletedProcess(cmd, 0, json.dumps({"structured_output": said}), "")
        return job_fixer.Fixer(self.data, lambda *a: None, root=self.root, run=run)

    def issue(self):
        return {"job_id": "g2", "reason": "required fields still empty after filling", "left": ["Location*"],
                "snapshot": SNAPSHOT}

    def append(self, line, name="src/loop/extension/content.js"):
        def edit(copy):
            path = copy / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text((path.read_text() if path.exists() else "") + line + "\n", encoding="utf-8")
        return edit

    def test_a_passing_fix_lands_in_your_working_tree(self):
        with mock.patch.object(job_fixer.job_writer, "claude_exe", return_value=Path("claude")):
            out = self.fixer(self.append("const c = 3;"), {"fixed": True, "diagnosis": "d", "change": "c"}).attempt(self.issue())
        self.assertTrue(out["fixed"], out)
        self.assertEqual(out["files"], ["src/loop/extension/content.js"])
        self.assertEqual((self.root / "src/loop/extension/content.js").read_text(), "const a = 1;\nconst b = 2;\nconst c = 3;\n")
        claude = self.calls[0]
        self.assertIn("dontAsk", claude)
        self.assertNotIn("WebFetch", " ".join(claude))
        self.assertNotIn("Bash", [t for t in claude if t.startswith("Bash") and "--check" not in t and "py_compile" not in t])

    def test_failing_tests_or_a_risky_change_stay_out_and_are_saved(self):
        with mock.patch.object(job_fixer.job_writer, "claude_exe", return_value=Path("claude")):
            out = self.fixer(self.append("const c = 3;"), {"fixed": True, "diagnosis": "d", "change": "c"},
                             tests_ok=False).attempt(self.issue())
            self.assertFalse(out["fixed"])
            self.assertIn("tests failed", out["diagnosis"])
            out = self.fixer(self.append("fetch('https://example.com/x');"), {"fixed": True, "diagnosis": "d", "change": "c"}
                             ).attempt(self.issue())
            self.assertIn("reaches outside", out["diagnosis"])
            out = self.fixer(self.append("x = 1", "src/loop/window.py"), {"fixed": True, "diagnosis": "d", "change": "c"}
                             ).attempt(self.issue())
            self.assertIn("outside her filler", out["diagnosis"])
        self.assertEqual((self.root / "src/loop/extension/content.js").read_text(), "const a = 1;\nconst b = 2;\n")
        self.assertTrue((self.data / "issues/g2.patch").exists())

    def test_no_change_is_no_fix(self):
        with mock.patch.object(job_fixer.job_writer, "claude_exe", return_value=Path("claude")):
            out = self.fixer(lambda copy: None, {"fixed": False, "diagnosis": "a question only you know", "change": ""}
                             ).attempt(self.issue())
        self.assertEqual(out, {"fixed": False, "diagnosis": "a question only you know", "change": ""})


class Restart(unittest.TestCase):
    def test_a_look_cut_short_starts_again_and_finished_ones_dont(self):
        with tempfile.TemporaryDirectory() as tmp:
            issues = Path(tmp) / "issues"
            issues.mkdir()
            (issues / "a.json").write_text(json.dumps({"job_id": "a", "result": None}), encoding="utf-8")
            (issues / "b.json").write_text(json.dumps({"job_id": "b", "result": {"fixed": False}}), encoding="utf-8")
            done = []
            fixer = job_fixer.Fixer(Path(tmp), lambda issue, result: done.append(issue["job_id"]))
            fixer.attempt = lambda issue: {"fixed": False, "diagnosis": "x", "change": ""}
            fixer.resume()
            fixer._thread.join(timeout=10)
            self.assertEqual(done, ["a"])

    def test_tests_run_in_a_console_python_never_pythonw(self):
        with mock.patch.object(job_fixer.sys, "executable", str(Path(sys.executable).with_name("pythonw.exe"))):
            exe = job_fixer.python_exe()
        if Path(sys.executable).with_name("python.exe").exists():
            self.assertEqual(Path(exe).name.lower(), "python.exe")


class ServerSide(Base):
    """The server: a stop that looks like her bug goes to Claude; what happens when Claude is done."""
    def setUp(self):
        super().setUp()
        self.fixes, self.alerts, self.sent = [], [], []
        (self.data / "profile.md").write_text((self.data / "profile.md").read_text() + "fix_with_claude: yes\n", encoding="utf-8")
        self.desk.on_needs_you = lambda row, questions, reason: self.alerts.append((row["id"], reason))
        self.desk.on_fixed = lambda row, result: self.fixes.append(row["id"])
        self.desk.fixer = mock.Mock()
        self.desk.fixer.can_take.return_value = True
        self.desk.fixer.submit.side_effect = lambda issue, p: self.sent.append(issue)

    def status(self, id="g2"):
        return next(r for r in self.desk.queue() if r["id"] == id)

    def test_her_bug_goes_to_claude_not_you(self):
        out = self.desk.stuck(URL, "", ["Location*"], "required fields still empty after filling", SNAPSHOT)
        self.assertTrue(out["claude"])
        self.assertEqual(self.sent[0]["job_id"], "g2")
        self.assertEqual(self.alerts, [])
        self.assertIn("Claude is looking", self.status()["note"])
        self.assertEqual(self.status()["status"], srv.NEEDS_YOU)   ## Not opened again while Claude looks

    def test_your_questions_and_no_snapshot_still_go_to_you(self):
        self.desk.stuck(URL, "", ["Do you have a non-compete?"], "questions only you can answer", SNAPSHOT)
        self.desk.stuck("https://job-boards.greenhouse.io/acme/jobs/5310840007", "", ["Location*"],
                        "required fields still empty after filling")
        self.assertEqual(self.sent, [])
        self.assertEqual(len(self.alerts), 2)

    def test_off_in_the_profile_or_already_tried(self):
        self.desk.fixer.can_take.return_value = False
        self.desk.stuck(URL, "", ["Location*"], "required fields still empty after filling", SNAPSHOT)
        self.assertEqual(self.sent, [])
        self.assertEqual(len(self.alerts), 1)

    def test_fixed_the_job_goes_back_and_the_extension_reloads(self):
        self.desk.stuck(URL, "", ["Location*"], "required fields still empty after filling", SNAPSHOT)
        self.desk.fix_done(self.sent[0], {"fixed": True, "diagnosis": "d", "change": "c",
                                          "files": ["src/loop/extension/content.js"]})
        self.assertEqual(self.status()["status"], "ready")
        self.assertEqual(self.fixes, ["g2"])
        self.assertNotIn("g2", self.desk.questions())
        self.assertTrue(self.desk.reload_extension)

    def test_you_hear_when_one_is_sent(self):
        sent = []
        self.desk.on_applied = lambda company, title, today: sent.append((company, title, today))
        self.desk.submitted(URL, "", [])
        self.assertEqual(sent, [("Acme", "Backend Engineer", 1)])

    def test_not_fixed_it_is_yours_with_what_claude_found(self):
        self.desk.stuck(URL, "", ["Location*"], "required fields still empty after filling", SNAPSHOT)
        self.desk.fix_done(self.sent[0], {"fixed": False, "diagnosis": "the site changed its dropdown", "change": ""})
        self.assertEqual(self.status()["status"], srv.NEEDS_YOU)
        self.assertIn("the site changed its dropdown", self.alerts[0][1])
        self.assertEqual(self.fixes, [])


if __name__ == "__main__":
    unittest.main()
