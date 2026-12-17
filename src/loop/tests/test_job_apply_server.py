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

    def test_random_spacing_between_min_and_max(self):
        p = {"min_minutes_between": "1", "max_minutes_between": "5"}
        gaps = {srv.Desk.gap_after(NOW + timedelta(minutes=i * 7), p) for i in range(40)}
        self.assertTrue(all(timedelta(minutes=1) <= g <= timedelta(minutes=5) for g in gaps))
        self.assertGreater(len(gaps), 30)   ## Different each time
        self.assertEqual(srv.Desk.gap_after(NOW, p), srv.Desk.gap_after(NOW, p))   ## But the same for one application
        ## No max: the min, as before
        self.assertEqual(srv.Desk.gap_after(NOW, {"min_minutes_between": "4"}), timedelta(minutes=4))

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


class AutoApply(Base):
    """2026-12-16: written questions drafted (a stub here, Claude for real), auto-submit flag, needs-you, mark applied."""
    WRITTEN = {"key": "w", "label": "Why do you want to work at Acme?*", "kind": "textarea", "required": True}
    FACT = {"key": "f", "label": "Do you have a non-compete agreement?*", "kind": "select", "options": ["Yes", "No"],
            "required": True}
    URL = "https://job-boards.greenhouse.io/acme/jobs/5310840007"

    def allow(self, extra):
        (self.data / "profile.md").write_text(PROFILE + extra, encoding="utf-8")

    def test_nothing_drafted_or_submitted_unless_allowed(self):
        calls = []
        self.desk.write = lambda *a: calls.append(a) or "Drafted."
        out = self.desk.answers(self.URL, "", [self.WRITTEN])
        self.assertEqual((out["answers"][0]["value"], out["auto_submit"], calls), (None, False, []))

    def test_written_questions_drafted_facts_never(self):
        self.allow("draft_written: yes\nauto_submit: yes\n")
        calls = []
        self.desk.write = lambda q, company, title, desc, resume: calls.append((q, company, title)) or "Because of X."
        out = self.desk.answers(self.URL, "", [self.WRITTEN, self.FACT])
        drafted, fact = out["answers"]
        self.assertEqual((drafted["value"], drafted.get("drafted")), ("Because of X.", True))
        self.assertIsNone(fact["value"])                                  ## A fact about you: never sent to be written
        self.assertEqual(calls, [("Why do you want to work at Acme?*", "Acme", "Software Engineer")])
        self.assertTrue(out["auto_submit"])

    def test_no_draft_means_its_yours(self):
        self.allow("draft_written: yes\n")
        self.desk.write = lambda *a: None                                 ## The resume can't answer it honestly
        a = self.desk.answers(self.URL, "", [self.WRITTEN])["answers"][0]
        self.assertIsNone(a["value"])
        self.assertIn("you write it", a["why"])

    def test_sent_record_has_what_was_filled_and_typed(self):
        self.allow("draft_written: yes\n")
        self.desk.write = lambda *a: "Because of X."
        self.desk.answers(self.URL, "", [{"key": "a", "label": "First Name*", "kind": "text", "required": True},
                                         self.WRITTEN, self.FACT])
        self.desk.submitted(self.URL, "", [{"label": "Do you have a non-compete agreement?*", "value": "No"}], now=NOW)
        sent = (self.data / "sent").glob("*.md")
        text = next(sent).read_text(encoding="utf-8")
        for part in ("Software Engineer at Acme", "Palmtree", "Because of X.", "non-compete", "No"):
            self.assertIn(part, text)

    def test_stuck_job_needs_you_and_isnt_opened_again(self):
        out = self.desk.stuck("https://job-boards.greenhouse.io/acme/jobs/5310840008", "", ["Do you have a non-compete?"],
                              "questions only you can answer")
        self.assertTrue(out["marked"])
        row = next(r for r in self.desk.queue() if r["id"] == "g2")
        self.assertEqual(row["status"], srv.NEEDS_YOU)
        self.assertIn("non-compete", row["note"])
        self.assertEqual(self.desk.next_job(NOW)["job"]["id"], "g1")    ## g2 (fit 10) isn't picked any more
        ## You finish it yourself later: logged as applied
        self.desk.submitted("https://job-boards.greenhouse.io/acme/jobs/5310840008", "", [], now=NOW)
        self.assertEqual(next(r for r in self.desk.queue() if r["id"] == "g2")["status"], "applied")

    def test_mark_applied_by_hand_for_any_job(self):
        out = self.desk.mark_applied("w1", now=NOW)                       ## Workday: applied on their site
        self.assertTrue(out["logged"])
        self.assertEqual(next(r for r in self.desk.queue() if r["id"] == "w1")["status"], "applied")
        self.assertEqual(self.desk.log()[0]["company"], "Big Co")
        self.assertFalse(self.desk.mark_applied("nope", now=NOW)["logged"])


class Fixes(Base):
    URL = "https://job-boards.greenhouse.io/acme/jobs/5310840007"

    def test_written_and_long_answers_are_not_saved_for_every_form(self):
        self.desk.answers(self.URL, "", [{"key": "a", "label": "Anything else?", "kind": "textarea"}])
        out = self.desk.submitted(self.URL, "", [
            {"label": "Why do you want to work here?", "value": "Because."},
            {"label": "Anything else?", "value": "No."},
            {"label": "Favorite color?", "value": "x" * 300},
            {"label": "Willing to relocate?", "value": "Yes"}], now=NOW)
        self.assertEqual(out["remembered"], ["Willing to relocate?"])

    def test_query_job_id_stays_in_the_key_and_matches_exactly(self):
        self.assertNotEqual(srv.url_key("https://acme.com/careers?gh_jid=111"), srv.url_key("https://acme.com/careers?gh_jid=222"))
        self.assertIsNone(self.desk.find("https://x.com/c?gh_jid=310840007", self.desk.queue()))   ## inside 5310840007
        self.assertEqual(self.desk.find("https://x.com/c?gh_jid=5310840007", self.desk.queue())["id"], "g1")

    def test_bad_profile_numbers_fall_back(self):
        (self.data / "profile.md").write_text(PROFILE + "max_per_day: ?\nmax_minutes_between: ?\n", encoding="utf-8")
        self.log((NOW - timedelta(hours=3), "Other Co"))   ## A log row, so gap_after sees the "?" too
        self.assertEqual(self.desk.status(NOW)["cap"], 10)
        self.assertIn("job", self.desk.next_job(NOW))

    def test_low_fit_ready_rows_are_not_offered(self):
        jf.write_queue(self.data / "jobs.csv", [job("a", "Acme", "SWE", "https://boards.greenhouse.io/acme/jobs/1234567", 5)])
        self.assertIn("wait", self.desk.next_job(NOW))

    def test_off_list_application_counts_for_its_company(self):
        self.desk.submitted("manual:Acme:SWE", "SWE at Acme", [], now=NOW - timedelta(hours=3))
        self.assertEqual(self.desk.log()[0]["company"], "Acme")
        self.assertEqual(self.desk.next_job(NOW)["job"]["company"], "Lever Co")   ## Acme is at its per-company limit

    def test_the_file_lock_blocks_a_second_holder(self):
        with self.desk.lock:
            other = srv.DeskLock(threading.Lock(), self.data / ".desk.lock", timeout=0.2)
            with self.assertRaises(TimeoutError):
                other.__enter__()
        with self.desk.lock:
            pass

    def test_write_queue_leaves_no_temp_files(self):
        jf.write_queue(self.data / "jobs.csv", self.desk.queue())
        self.assertEqual(list(self.data.glob("*.tmp")), [])

    def test_manual_rows_logged_once_a_day_and_need_a_company(self):
        url = "manual:Elsewhere:Data Analyst"
        self.assertTrue(self.desk.submitted(url, "Data Analyst at Elsewhere", [], now=NOW)["logged"])
        self.assertFalse(self.desk.submitted(url, "Data Analyst at Elsewhere", [], now=NOW)["logged"])
        self.assertFalse(self.desk.submitted("manual::Data Analyst", "Data Analyst", [], now=NOW)["logged"])
        self.assertEqual(len(self.desk.log()), 1)

    def test_a_failing_resolve_leaves_that_question_yours(self):
        (self.data / "profile.md").write_text(PROFILE + "resolve_with_claude: yes\n", encoding="utf-8")
        def boom(*a):
            raise RuntimeError("down")
        self.desk.resolve = boom
        q = {"key": "d", "label": "Will you take a drug test?*", "kind": "select", "options": ["Yes", "No"], "required": True}
        self.assertIsNone(self.desk.answers(self.URL, "", [q])["answers"][0]["value"])

    def test_a_cleared_question_sends_jobs_waiting_only_on_it_back(self):
        self.desk.stuck(self.URL, "", ["It is unlawful in Massachusetts to require a lie detector test.*"],
                        "questions only you can answer")
        job_id = next(iter(self.desk.questions()))
        self.assertEqual(self.desk.clear_question("It is unlawful in Massachusetts to require a lie detector test.*"),
                         {"requeued": [job_id]})
        self.assertEqual(self.desk.questions(), {})
        self.assertEqual(next(r for r in self.desk.queue() if r["id"] == job_id)["status"], "ready")
        self.assertEqual(self.desk.clear_question("Not asked anywhere"), {"requeued": []})

    def test_done_jobs_drop_their_waiting_questions(self):
        for url, how in (("https://job-boards.greenhouse.io/acme/jobs/5310840008", "skip"), (self.URL, "submit")):
            self.desk.stuck(url, "", ["Will you take a drug test?*"], "questions only you can answer")
            self.assertTrue(self.desk.questions())
            self.desk.skip(url, "no") if how == "skip" else self.desk.submitted(url, "", [], now=NOW)
            self.assertEqual(self.desk.questions(), {})


class ClaudeCli(Base):
    def test_newest_version_by_number_and_path_first(self):
        import job_writer
        from unittest import mock
        for v in ("2.1.9", "2.1.10"):
            exe = self.data / ".vscode/extensions" / f"anthropic.claude-code-{v}-win32-x64/resources/native-binary/claude.exe"
            exe.parent.mkdir(parents=True)
            exe.write_bytes(b"")
        with mock.patch("pathlib.Path.home", return_value=self.data), mock.patch("shutil.which", return_value=None):
            self.assertIn("2.1.10", str(job_writer.claude_exe()))
        with mock.patch("shutil.which", return_value="C:/bin/claude.exe"):
            self.assertEqual(job_writer.claude_exe(), Path("C:/bin/claude.exe"))

    def test_both_callers_share_one_cli_call(self):
        import job_resolver, job_writer
        from unittest import mock
        out = mock.Mock(stdout=json.dumps({"structured_output": {"answer": "Hi.", "decided": True, "reason": "r"}}))
        with mock.patch.object(job_writer, "claude_exe", return_value=Path("claude")):
            self.assertEqual(job_writer.draft("Why?", "Acme", "Eng", "", "resume", run=lambda *a, **k: out), "Hi.")
            got = job_resolver.resolve("Q?", "text", [], self.data, {}, "swe", run=lambda *a, **k: out)
        self.assertTrue(got["decided"])


class ClaudeDecides(Base):
    """2026-12-16: a question the rules can't answer goes to Claude; what it decides is saved, the rest waits for you."""
    URL = "https://job-boards.greenhouse.io/acme/jobs/5310840007"
    COMMUTE = {"key": "c", "label": "Can you commute to our Chicago office?*", "kind": "select", "options": ["Yes", "No"],
               "required": True}
    DRUG = {"key": "d", "label": "Will you take a drug test?*", "kind": "select", "options": ["Yes", "No"], "required": True}
    CERT = {"key": "s", "label": "I certify my answers are true*", "kind": "checkbox", "options": ["I certify"], "required": True}

    def setUp(self):
        super().setUp()
        (self.data / "profile.md").write_text(PROFILE + "resolve_with_claude: yes\n", encoding="utf-8")
        self.asked = []
        def resolve(label, kind, options, data, profile, resume_kind, company, title):
            self.asked.append(label)
            if "commute" in label:
                return {"decided": True, "answer": "No", "reason": "They live in Gainesville, FL."}
            return {"decided": False, "answer": "", "reason": "A consent only they can give."}
        self.desk.resolve = resolve
        self.alerts = []
        self.desk.on_needs_you = lambda row, questions, reason: self.alerts.append((row["id"], [q["label"] for q in questions]))

    def test_decided_ones_are_filled_and_saved_with_the_reason_the_rest_are_yours(self):
        out = self.desk.answers(self.URL, "", [self.COMMUTE, self.DRUG, self.CERT])
        commute, drug, cert = out["answers"]
        self.assertEqual((commute["value"], commute.get("decided")), ("No", True))
        self.assertIsNone(drug["value"])
        self.assertIn("consent", drug["why"])
        self.assertIsNone(cert["value"])                                     ## A statement: never sent to Claude
        self.assertEqual(self.asked, ["Can you commute to our Chicago office?*", "Will you take a drug test?*"])
        saved = (self.data / "answers.md").read_text(encoding="utf-8")
        self.assertIn("# Claude decided", saved)
        self.assertIn("Gainesville", saved)
        self.assertIn("Can you commute to our Chicago office?* => No", saved)
        ## Next form with the same question: from the saved answer, Claude isn't asked again
        self.asked.clear()
        self.desk.answers(self.URL, "", [self.COMMUTE])
        self.assertEqual(self.asked, [])

    def test_you_are_told_and_your_answer_puts_the_job_back(self):
        self.desk.answers("https://job-boards.greenhouse.io/acme/jobs/5310840008", "", [self.DRUG])
        self.desk.stuck("https://job-boards.greenhouse.io/acme/jobs/5310840008", "", ["Will you take a drug test?*"],
                        "questions only you can answer")
        self.assertEqual(self.alerts, [("g2", ["Will you take a drug test?*"])])
        waiting = self.desk.questions()
        self.assertEqual(waiting["g2"]["questions"][0]["options"], ["Yes", "No"])
        out = self.desk.answer_question("Will you take a drug test?*", "Yes")
        self.assertEqual(out, {"saved": True, "requeued": ["g2"]})
        self.assertEqual(next(r for r in self.desk.queue() if r["id"] == "g2")["status"], "ready")
        self.assertEqual(self.desk.questions(), {})
        self.assertIn("# You answered", (self.data / "answers.md").read_text(encoding="utf-8"))

    def test_a_new_answer_replaces_the_saved_one(self):
        self.desk.answer_question("Will you take a drug test?*", "No")
        self.desk.stuck(self.URL, "", ["Will you take a drug test?*"], "questions only you can answer")
        out = self.desk.answer_question("Will you take a drug test?*", "Yes")
        self.assertEqual(out, {"saved": True, "requeued": ["g1"]})
        text = (self.data / "answers.md").read_text(encoding="utf-8")
        self.assertIn("=> Yes", text)
        self.assertNotIn("=> No", text)

    def test_criminal_and_signature_questions_never_go_to_claude(self):
        import re
        import job_answers as ja
        crim = {"key": "k", "label": "Have you been convicted of a felony?*", "kind": "select", "options": ["Yes", "No"], "required": True}
        sign = {"key": "g", "label": "Type your full name as your signature*", "kind": "text", "options": [], "required": True}
        from unittest import mock
        with mock.patch.object(ja, "CRIMINAL", re.compile(r"convicted|felony", re.I), create=True), \
                mock.patch.object(ja, "SIGNATURE", re.compile(r"signature", re.I), create=True):
            self.desk.answers(self.URL, "", [crim, sign])
        self.assertEqual(self.asked, [])

    def test_a_statement_left_keeps_the_job_with_you(self):
        self.desk.answers(self.URL, "", [self.DRUG, self.CERT])
        self.desk.stuck(self.URL, "", ["Will you take a drug test?*", "I certify my answers are true*"],
                        "questions only you can answer")
        self.assertEqual(self.desk.answer_question("Will you take a drug test?*", "Yes")["requeued"], [])
        self.assertEqual(next(r for r in self.desk.queue() if r["id"] == "g1")["status"], srv.NEEDS_YOU)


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
        self.assertEqual(self.call("GET", "/status", key="k\u00e9y")[0], 403)   ## Non-ASCII: refused, not a dropped connection

    def test_an_extension_older_than_its_files_is_told_to_reload_once(self):
        """2026-12-17: Chrome kept running the old extension after an update, and every dropdown read back empty."""
        now = srv.extension_version()
        self.assertRegex(now, r"^\d+\.\d+\.\d+$")
        self.assertEqual(self.call("GET", "/next?v=0.0.1")[1], {"reload": True})
        self.assertNotIn("reload", self.call("GET", "/next?v=0.0.1")[1])   ## Still old after reloading: no loop
        self.assertEqual(self.call("GET", "/next")[1], {"reload": True})   ## Too old to say its version
        self.assertNotIn("reload", self.call("GET", f"/next?v={now}")[1])

    def test_a_stop_keeps_what_she_saw(self):
        snap = {"extension": "0.4.2", "fields": [{"label": "Degree*", "shown": ""}]}
        self.call("POST", "/stuck", {"url": "https://job-boards.greenhouse.io/acme/jobs/5310840007",
                                     "left": ["Degree*"], "reason": "required fields still empty after filling",
                                     "snapshot": snap})
        saved = json.loads((self.data / "stuck" / "g1.json").read_text(encoding="utf-8"))
        self.assertEqual((saved["snapshot"], saved["left"]), (snap, ["Degree*"]))

    def test_a_get_that_fails_is_an_error_reply(self):
        self.desk.status = lambda: 1 / 0
        self.assertEqual(self.call("GET", "/status")[0], 400)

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
