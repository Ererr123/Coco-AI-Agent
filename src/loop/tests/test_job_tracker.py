"""
Where each application stands (job_tracker.py): stages from emails and from you, matching an email to an
application, applications found only in email, and codes left alone. Made-up companies; no Gmail, no model.

    python -m unittest tests.test_job_tracker -v     (from src/loop)
"""
import csv
import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

LOOP = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(LOOP)]
import job_tracker as jt  # noqa: E402

LOG = [{"time": "2026-11-01T10:00:00", "id": "g1", "company": "Palmtree Labs", "title": "Software Engineer",
        "url": "https://example.com/1", "resume": "swe", "fit": "8"},
       {"time": "2026-11-02T10:00:00", "id": "g2", "company": "Palmtree Labs", "title": "Data Engineer",
        "url": "https://example.com/2", "resume": "swe", "fit": "7"},
       {"time": "2026-11-03T10:00:00", "id": "g3", "company": "Acme Robotics", "title": "Junior Developer",
        "url": "https://example.com/3", "resume": "swe", "fit": "9"}]


def email(id, subject, at="2026-11-10T09:00:00", body="", sender="Hiring Team <jobs@example.com>"):
    return {"id": id, "subject": subject, "at": at, "body": body, "from": sender}


class Tracker(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.data = Path(self.dir.name)
        with (self.data / "applications.csv").open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(LOG[0]))
            w.writeheader()
            w.writerows(LOG)
        self.verdicts = {}

    def tearDown(self):
        self.dir.cleanup()

    def judge(self, e):
        v = self.verdicts[e["id"]]
        if isinstance(v, Exception):
            raise v
        return v

    def stage(self, key):
        return next(e for e in jt.entries(self.data, datetime(2026, 11, 20)) if e["key"] == key)

    def test_everything_she_logged_starts_as_applied(self):
        rows = jt.entries(self.data, datetime(2026, 11, 20))
        self.assertEqual([r["key"] for r in rows], ["g3", "g2", "g1"])   ## Newest first
        self.assertEqual({r["stage"] for r in rows}, {"applied"})
        self.assertFalse(any(r["quiet"] for r in rows))
        self.assertTrue(jt.entries(self.data, datetime(2026, 12, 20))[0]["quiet"])   ## A month without a reply

    def test_an_email_moves_the_right_application_on(self):
        self.verdicts = {"m1": {"about_application": True, "company": "Palmtree Labs Recruiting", "role": "Data Engineer",
                                "stage": "interview"},
                         "m2": {"about_application": True, "company": "ACME ROBOTICS, Inc.", "role": "", "stage": "rejected"}}
        changes = jt.apply_emails(self.data, [email("m1", "Next steps"), email("m2", "Your application")], self.judge)
        self.assertEqual(changes, ["Palmtree Labs: Data Engineer → interview", "Acme Robotics: Junior Developer → rejected"])
        self.assertEqual(self.stage("g2")["stage"], "interview")
        self.assertEqual(self.stage("g1")["stage"], "applied")   ## Same company, other role
        self.assertEqual(self.stage("g3")["stage"], "rejected")
        self.assertEqual(self.stage("g2")["events"][0]["subject"], "Next steps")

    def test_a_late_confirmation_never_undoes_a_later_step(self):
        self.verdicts = {"m1": {"about_application": True, "company": "Acme Robotics", "role": "", "stage": "assessment"},
                         "m2": {"about_application": True, "company": "Acme Robotics", "role": "", "stage": "applied"}}
        jt.apply_emails(self.data, [email("m1", "A coding task", "2026-11-05T09:00:00"),
                                    email("m2", "Thanks for applying", "2026-11-06T09:00:00")], self.judge)
        self.assertEqual(self.stage("g3")["stage"], "assessment")

    def test_an_application_sent_elsewhere_is_added_from_its_email(self):
        self.verdicts = {"m1": {"about_application": True, "company": "Shelbyville Software", "role": "Backend Engineer",
                                "stage": "applied"},
                         "m2": {"about_application": True, "company": "Shelbyville Software Careers", "role": "",
                                "stage": "rejected"}}
        changes = jt.apply_emails(self.data, [email("m1", "Thanks for applying", "2026-11-04T08:00:00"),
                                              email("m2", "An update", "2026-11-12T08:00:00")], self.judge)
        self.assertEqual(changes, ["Shelbyville Software: Backend Engineer → applied",
                                   "Shelbyville Software: Backend Engineer → rejected"])
        found = self.stage("mail-m1")
        self.assertEqual((found["company"], found["title"], found["applied"], found["stage"], found["source"]),
                         ("Shelbyville Software", "Backend Engineer", "2026-11-04T08:00", "rejected", "email"))

    def test_emails_not_about_an_application_change_nothing(self):
        self.verdicts = {"m1": {"about_application": False, "company": "Palmtree Labs", "role": "", "stage": "other"},
                         "m2": {"about_application": True, "company": "Palmtree Labs", "role": "", "stage": "other"}}
        self.assertEqual(jt.apply_emails(self.data, [email("m1", "Jobs for you"), email("m2", "Hello")], self.judge), [])
        self.assertEqual(jt.load(self.data)["apps"], {})

    def test_a_reminder_to_finish_applying_is_not_an_assessment(self):
        self.verdicts = {"m1": {"about_application": True, "company": "Acme Robotics", "role": "", "stage": "assessment"},
                         "m2": {"about_application": True, "company": "Acme Robotics", "role": "", "stage": "assessment"}}
        jt.apply_emails(self.data, [email("m1", "Next step: Complete your Junior Developer application")], self.judge)
        self.assertEqual(self.stage("g3")["stage"], "applied")
        jt.apply_emails(self.data, [email("m2", "Next step: Complete your assessment for Acme")], self.judge)
        self.assertEqual(self.stage("g3")["stage"], "assessment")

    def test_a_code_email_is_never_classified(self):
        self.verdicts = {}   ## judge() would fail on it
        jt.apply_emails(self.data, [email("m1", "Security code for your application to Palmtree Labs")], self.judge)
        self.assertEqual(jt.load(self.data)["seen"], ["m1"])

    def test_each_email_once_and_a_failed_one_is_tried_again_later(self):
        self.verdicts = {"m1": {"about_application": True, "company": "Acme Robotics", "role": "", "stage": "interview"},
                         "m2": ConnectionError("model down")}
        jt.apply_emails(self.data, [email("m1", "Let's talk"), email("m2", "Update")], self.judge)
        state = jt.load(self.data)
        self.assertEqual(state["seen"], ["m1"])
        self.assertEqual(state["last_check"], "")   ## Not done up to now: the next check looks back as far
        self.verdicts["m2"] = {"about_application": True, "company": "Acme Robotics", "role": "", "stage": "offer"}
        self.assertEqual(jt.apply_emails(self.data, [email("m1", "Let's talk"), email("m2", "Update", "2026-11-11T09:00:00")],
                                         self.judge), ["Acme Robotics: Junior Developer → offer"])
        self.assertTrue(jt.load(self.data)["last_check"])
        self.assertEqual(len(self.stage("g3")["events"]), 2)

    def test_you_can_set_a_stage_and_a_later_email_still_counts(self):
        self.assertTrue(jt.set_stage(self.data, "g1", "interview", datetime(2026, 11, 8)))
        self.assertFalse(jt.set_stage(self.data, "g1", "ghosted"))
        self.assertFalse(jt.set_stage(self.data, "nope", "offer"))
        self.assertEqual(self.stage("g1")["stage"], "interview")
        self.verdicts = {"m1": {"about_application": True, "company": "Palmtree Labs", "role": "Software Engineer", "stage": "offer"}}
        jt.apply_emails(self.data, [email("m1", "Offer", "2026-11-15T09:00:00")], self.judge)
        self.assertEqual(self.stage("g1")["stage"], "offer")

    def test_company_names_match_loosely_but_not_too_loosely(self):
        self.assertTrue(jt.same_company("Acme Robotics - Campus Recruiting", "Acme Robotics"))
        self.assertTrue(jt.same_company("iRobo", "Irobo"))
        self.assertTrue(jt.same_company("Palm Tree", "PalmTree"))
        self.assertFalse(jt.same_company("Air", "Airbnb"))   ## Too short to be part of another name
        self.assertFalse(jt.same_company("", "Acme"))


class Reading(unittest.TestCase):
    def test_new_emails_skips_seen_ones_and_never_reads_a_code(self):
        class G:
            @staticmethod
            def header(m, name):
                return {h["name"]: h["value"] for h in m["payload"]["headers"]}.get(name, "")

            @staticmethod
            def extract_body(payload):
                return payload["body"]
        messages = {"a": ("Thanks for applying", "Fri, 13 Nov 2026 10:00:00 +0000", "We got it"),
                    "b": ("Your security code", "Fri, 13 Nov 2026 09:00:00 +0000", "12345678"),
                    "c": ("Old one", "Fri, 13 Nov 2026 08:00:00 +0000", "x")}

        def get(path, **params):
            if path == "/messages":
                return {"messages": [{"id": i} for i in messages]}
            s, d, b = messages[path.rsplit("/", 1)[1]]
            return {"payload": {"headers": [{"name": "Subject", "value": s}, {"name": "Date", "value": d},
                                            {"name": "From", "value": "x@example.com"}], "body": b}}
        got = jt.new_emails(get, G, "q", {"c"})
        self.assertEqual([e["id"] for e in got], ["b", "a"])   ## Oldest first
        self.assertEqual(got[0]["body"], "")
        self.assertEqual(got[1]["body"], "We got it")


if __name__ == "__main__":
    unittest.main()
