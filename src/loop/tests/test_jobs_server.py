"""
Coco's job tools (servers/jobs_server.py), run as a real MCP server on made-up job data.

    python -m unittest tests.test_jobs_server -v     (from src/loop)
"""
import csv
import sys
import tempfile
import unittest
from pathlib import Path

LOOP = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(LOOP)]
import job_finder as jf  # noqa: E402
from mcp_host import MCPHost  # noqa: E402
from tests.test_job_apply_server import PROFILE, job  # noqa: E402

SERVER = str(LOOP / "servers" / "jobs_server.py")


class JobTools(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = self.data = Path(self.tmp.name)
        (d / "profile.md").write_text(PROFILE, encoding="utf-8")
        jf.write_queue(d / "jobs.csv", [
            job("g1", "Acme", "Software Engineer", "https://job-boards.greenhouse.io/acme/jobs/1", 9, status="applied"),
            job("w1", "Big Co", "Backend Developer", "https://bigco.wd5.myworkdayjobs.com/x/job/1", 10, ats="workday"),
            job("w2", "Big Co", "Frontend Developer", "https://bigco.wd5.myworkdayjobs.com/x/job/2", 8, ats="workday"),
            job("n1", "Needy", "Engineer", "https://jobs.ashbyhq.com/needy/x", 8, status="needs you", ats="ashby")])
        self.host = MCPHost({"jobs": {"command": sys.executable, "args": [SERVER, "--job-data", str(d)],
                                      "tools": {"job_applications": {}, "mark_job_applied": {}, "start_applying": {}}}})
        self.host.__enter__()

    def tearDown(self):
        self.host.__exit__(None, None, None)
        self.tmp.cleanup()

    def call(self, name, args="{}"):
        result = self.host.call(name, args)
        self.assertTrue(result.ok, result.text)
        return result.text

    def test_records_an_application_you_sent_yourself(self):
        self.assertIn("More than one", self.call("mark_job_applied", '{"company": "big co"}'))
        self.assertIn("Logged: Backend Developer at Big Co", self.call("mark_job_applied",
                                                                        '{"company": "big co", "title": "backend"}'))
        self.assertEqual(next(r for r in jf.read_queue(self.data / "jobs.csv") if r["id"] == "w1")["status"], "applied")
        ## Not on her list: still recorded, by name
        self.assertIn("by name only", self.call("mark_job_applied", '{"company": "Elsewhere", "title": "Data Analyst"}'))
        with (self.data / "applications.csv").open(encoding="utf-8", newline="") as f:
            self.assertIn("Elsewhere", [r["company"] for r in csv.DictReader(f)])
        summary = self.call("job_applications")
        self.assertIn("Applied in the last 30 days: 2", summary)
        self.assertIn("Backend Developer at Big Co", summary)
        self.assertIn("Needs the user (she couldn't finish alone): 1", summary)

    def test_a_company_is_required_and_a_bad_log_row_is_skipped(self):
        result = self.host.call("mark_job_applied", '{"company": "  "}')
        self.assertFalse(result.ok)
        self.call("mark_job_applied", '{"company": "big co", "title": "backend"}')
        with (self.data / "applications.csv").open("a", encoding="utf-8", newline="") as f:
            f.write(",,Palmtree Inc,Odd Job,,,\n")   ## No usable time
        self.assertIn("Applied in the last 30 days: 1", self.call("job_applications"))

    def test_a_missing_profile_does_not_break_the_summary(self):
        (self.data / "profile.md").unlink()
        self.assertIn("Applying right now", self.call("job_applications"))

    def test_start_applying_says_why_not_when_nothing_she_can_fill_is_ready(self):
        self.assertIn("Not now", self.call("start_applying"))   ## Only Workday left: hers to skip, not to open


if __name__ == "__main__":
    unittest.main()
