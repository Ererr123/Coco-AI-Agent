"""
The server the Chrome extension talks to (job_apply_server.py): the key, your limits, the answers and resume,
and the log after you submit. A made-up person and jobs in a temp folder; the real server on a free port.

    python -m unittest tests.test_job_apply_server -v     (from src/loop)
"""
import base64
import csv
import http.client
import json
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path

LOOP = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(LOOP)]
import job_apply_server as srv  # noqa: E402
import job_finder as jf  # noqa: E402

PROFILE = """first_name: Palmtree
last_name: Example
email: palmtree@example.com
phone: (555) 010-0000
city: Gainesville
state: FL
country: United States
authorized_to_work_in_us: Yes
need_sponsorship_now: No
need_sponsorship_future: No
salary_default: 72000
salary_above_mid_pct: 5
resume_ai: resumes/ai.pdf
resume_swe: resumes/swe.pdf
max_per_day: 2
min_minutes_between: 4
max_per_company_30_days: 1
"""
NOW = datetime(2027, 6, 1, 12, 0)


def job(id, company, title, url, fit, status="ready", ats="greenhouse", resume="swe"):
    return {"id": id, "found": "2027-05-30", "posted": "2027-05-29", "company": company, "title": title,
            "locations": "Remote in USA", "category": "Software", "url": url, "ats": ats, "resume": resume,
            "fit": str(fit), "status": status, "note": ""}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = self.data = Path(self.tmp.name)
        (d / "profile.md").write_text(PROFILE, encoding="utf-8")
        (d / "resumes").mkdir()
        (d / "resumes/swe.pdf").write_bytes(b"%PDF swe")
        (d / "resumes/ai.pdf").write_bytes(b"%PDF ai")
        (d / "descriptions").mkdir()
        (d / "descriptions/g1.txt").write_text("Pay range: $100,000 - $120,000", encoding="utf-8")
        jf.write_queue(d / "jobs.csv", [
            job("g1", "Acme", "Software Engineer", "https://job-boards.greenhouse.io/acme/jobs/5310840007", 9),
            job("g2", "Acme", "Backend Engineer", "https://job-boards.greenhouse.io/acme/jobs/5310840008", 10),
            job("l1", "Lever Co", "ML Engineer", "https://jobs.lever.co/leverco/abc-123/apply", 8, ats="lever", resume="ai"),
            job("w1", "Big Co", "Developer", "https://bigco.wd5.myworkdayjobs.com/x/job/1", 10, ats="workday"),
            job("n1", "Low Co", "Engineer", "https://jobs.ashbyhq.com/low/x", 5, status="low fit", ats="ashby")])
        self.desk = srv.Desk(d)

    def tearDown(self):
        self.tmp.cleanup()

    def log(self, *rows):
        with (self.data / "applications.csv").open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=srv.LOG_COLUMNS)
            w.writeheader()
            for when, company in rows:
                w.writerow({"time": when.isoformat(timespec="seconds"), "company": company})


class NextJob(Base):
    def test_best_fit_fillable_ready_first(self):
        ## Workday has fit 10 but the extension doesn't fill it yet; low fit never
        self.assertEqual(self.desk.next_job(NOW)["job"]["id"], "g2")

    def test_daily_cap(self):
        self.log((NOW - timedelta(hours=3), "X"), (NOW - timedelta(hours=2), "Y"))
        self.assertIn("daily limit", self.desk.next_job(NOW)["wait"])
        self.assertIn("job", self.desk.next_job(NOW + timedelta(days=1)))   ## New day

    def test_spacing(self):
        self.log((NOW - timedelta(minutes=1), "X"))
        self.assertIn("3 minute", self.desk.next_job(NOW)["wait"])
        self.assertIn("job", self.desk.next_job(NOW + timedelta(minutes=4)))

    def test_company_limit(self):
        self.log((NOW - timedelta(days=3), "acme"))
        self.assertEqual(self.desk.next_job(NOW)["job"]["id"], "l1")   ## Acme had one in the last 30 days
        self.assertEqual(self.desk.next_job(NOW + timedelta(days=30))["job"]["id"], "g2")

    def test_nothing_ready(self):
        for r in (q := self.desk.queue()):
            r["status"] = "applied"
        jf.write_queue(self.data / "jobs.csv", q)
        self.assertIn("No ready jobs", self.desk.next_job(NOW)["wait"])


class Filling(Base):
    def test_answers_resume_and_salary_for_the_job(self):
        out = self.desk.answers("https://job-boards.greenhouse.io/acme/jobs/5310840007?gh_src=abc", "",
                                [{"key": "a", "label": "First Name*", "kind": "text", "required": True},
                                 {"key": "b", "label": "Desired salary", "kind": "text", "required": True},
                                 {"key": "c", "label": "Resume", "kind": "file", "required": True}])
        self.assertEqual(out["job"]["id"], "g1")
        self.assertEqual([a["value"] for a in out["answers"]], ["Palmtree", "$116,000", "resume"])
        self.assertEqual(out["resume"]["name"], "swe.pdf")
        self.assertEqual(base64.b64decode(out["resume"]["data"]), b"%PDF swe")

    def test_lever_apply_page_and_ai_resume(self):
        out = self.desk.answers("https://jobs.lever.co/leverco/abc-123/apply", "", [])
        self.assertEqual((out["job"]["id"], out["resume"]["name"]), ("l1", "ai.pdf"))

    def test_embedded_greenhouse_form_found_by_job_number(self):
        out = self.desk.answers("https://careers.acme.com/open-roles?gh_jid=5310840008", "", [])
        self.assertEqual(out["job"]["id"], "g2")

    def test_unknown_page_still_fills_with_resume_by_title(self):
        out = self.desk.answers("https://jobs.ashbyhq.com/other/zzz/application", "Machine Learning Engineer - Other", [])
        self.assertIsNone(out["job"])
        self.assertEqual(out["resume_kind"], "ai")


class Submitting(Base):
    def test_logs_marks_applied_and_remembers_new_answers(self):
        out = self.desk.submitted("https://job-boards.greenhouse.io/acme/jobs/5310840007", "", [
            {"label": "Willing to take a drug test?", "value": "Yes"},
            {"label": "I certify my answers are true", "value": "checked"}], now=NOW)
        self.assertEqual(out["remembered"], ["Willing to take a drug test?"])   ## Never the attestation
        row = next(r for r in self.desk.queue() if r["id"] == "g1")
        self.assertEqual(row["status"], "applied")
        log = self.desk.log()
        self.assertEqual((log[0]["company"], log[0]["time"]), ("Acme", "2027-06-01T12:00:00"))
        ## Twice (a double click): logged once
        again = self.desk.submitted("https://job-boards.greenhouse.io/acme/jobs/5310840007", "", [], now=NOW)
        self.assertFalse(again["logged"])
        self.assertEqual(len(self.desk.log()), 1)

    def test_a_page_not_in_the_queue_is_still_logged(self):
        out = self.desk.submitted("https://jobs.ashbyhq.com/other/zzz", "Some Job", [], now=NOW)
        self.assertEqual((out["logged"], out["known_job"]), (True, False))
        self.assertEqual(self.desk.log()[0]["title"], "Some Job")

    def test_skip(self):
        self.assertTrue(self.desk.skip("https://jobs.lever.co/leverco/abc-123", "not interested")["skipped"])
        row = next(r for r in self.desk.queue() if r["id"] == "l1")
        self.assertEqual((row["status"], row["note"]), ("skipped", "you skipped it: not interested"))


class Http(Base):
    def setUp(self):
        super().setUp()
        self.server = srv.make_server(self.desk, "sekret", port=0)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        super().tearDown()

    def call(self, method, path, body=None, key="sekret", headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {**({"X-Coco-Key": key} if key else {}), **(headers or {})}
        c.request(method, path, body=json.dumps(body) if body is not None else None, headers=h)
        r = c.getresponse()
        data = r.read()
        return r.status, (json.loads(data) if data else None), dict(r.getheaders())

    def test_needs_the_key(self):
        self.assertEqual(self.call("GET", "/status", key=None)[0], 403)
        self.assertEqual(self.call("GET", "/status", key="guess")[0], 403)
        self.assertEqual(self.call("POST", "/submitted", {"url": "x"}, key=None)[0], 403)
        self.assertEqual(self.call("GET", "/status")[0], 200)

    def test_pages_cant_read_replies(self):
        ## No CORS headers on anything, and a preflight is refused
        status, _, headers = self.call("OPTIONS", "/answers", key=None, headers={"Origin": "https://evil.example"})
        self.assertEqual(status, 403)
        _, _, headers = self.call("GET", "/status")
        self.assertNotIn("Access-Control-Allow-Origin", headers)

    def test_round_trip(self):
        status, body, _ = self.call("POST", "/answers", {"url": "https://jobs.lever.co/leverco/abc-123/apply",
                                                         "fields": [{"key": "e", "label": "Email", "kind": "text"}]})
        self.assertEqual((status, body["answers"][0]["value"]), (200, "palmtree@example.com"))
        self.assertEqual(self.call("POST", "/nope", {})[0], 404)
        self.assertEqual(self.call("POST", "/answers", None)[0], 200)   ## Empty body: no fields, no crash


if __name__ == "__main__":
    unittest.main()
