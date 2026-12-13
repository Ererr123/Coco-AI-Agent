"""
What goes in each application field (job_answers.py). The questions are the real ones from a Greenhouse, an
Ashby and a Lever form (read 2026-12-12); the person is made up.

    python -m unittest tests.test_job_answers -v     (from src/loop)
"""
import sys
import tempfile
import unittest
from pathlib import Path

LOOP = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(LOOP)]
import job_answers as ja  # noqa: E402

PROFILE = {
    "first_name": "Palmtree", "last_name": "Example", "preferred_name": "Palm", "email": "palmtree@example.com",
    "phone": "(555) 010-0000", "city": "Gainesville", "state": "FL", "country": "United States",
    "linkedin": "https://linkedin.com/in/palmtree", "github": "https://github.com/palmtree", "website": "",
    "school": "Example University", "degree": "M.S. in Computer Science", "gpa": "3.6", "graduation": "May 2027",
    "highest_education": "?", "authorized_to_work_in_us": "Yes", "need_sponsorship_now": "No",
    "need_sponsorship_future": "No", "us_citizen": "Yes", "security_clearance": "None", "earliest_start": "June 7, 2027",
    "salary_default": "72000", "salary_above_mid_pct": "5", "how_did_you_hear": "Career fair",
    "previously_worked_here": "No", "willing_to_relocate": "Yes", "remote_ok": "Yes",
    "gender": "Decline to answer", "race_ethnicity": "Decline to answer", "veteran_status": "Decline to answer",
    "disability_status": "Decline to answer", "undergrad_gpa": "3.3", "pronouns": "?", "over_18": "Yes"}


def f(label, kind="text", options=None, required=True, key="k"):
    return {"key": key, "label": label, "kind": kind, "options": options or [], "required": required}


class Answers(unittest.TestCase):
    def ans(self, field, saved=None, description=""):
        return ja.answer_field(field, PROFILE, saved or {}, description)

    def value(self, *args, **kw):
        return self.ans(f(*args, **kw))["value"]

    def test_greenhouse_questions(self):
        self.assertEqual(self.value("First Name*"), "Palmtree")
        self.assertEqual(self.value("Last Name*"), "Example")
        self.assertEqual(self.value("Email*"), "palmtree@example.com")
        self.assertEqual(self.value("Phone*"), "(555) 010-0000")
        self.assertEqual(self.value("Country*", "combobox"), "United States")
        self.assertEqual(self.value("Location (City)*", "combobox"), "Gainesville, FL")
        self.assertEqual(self.value("Have you previously worked for Sparksoft?*", "combobox"), "No")
        self.assertEqual(self.value("LinkedIn Profile*"), "https://linkedin.com/in/palmtree")
        self.assertEqual(self.value("Are you legally authorized to work in the United States?*", "combobox"), "Yes")
        self.assertEqual(self.value("Do you now or in the future require sponsorship to work in the United States?*",
                                    "combobox"), "No")
        self.assertEqual(self.value("Do you currently hold an active security clearance? If yes, please provide details. *"), "No")
        self.assertEqual(self.value("What is your target salary range for this role?*"), "$72,000")

    def test_questions_the_profile_doesnt_answer_are_left_for_you(self):
        for label in ("Have you lived in the United States for at least 3 of the past 5 years, excluding vacations",
                      "Are you willing to submit to a drug test and a background check upon an offer?*",
                      "Share a project where you used a real camera, built a fixture, or brought a prototype up"):
            a = self.ans(f(label, "textarea" if label.startswith("Share") else "combobox"))
            self.assertIsNone(a["value"], label)
            self.assertIn("you answer it", a["why"])
        ## Highest education is "?" in the profile: asked, never assumed from the degree in progress
        self.assertIsNone(self.value("What is your highest level of education?*"))

    def test_attestations_are_always_yours(self):
        a = self.ans(f("I Acknowledge", "checkbox", ["I Acknowledge"]))
        self.assertIsNone(a["value"])
        self.assertIn("yours to tick", a["why"])
        ## Even with a saved answer for the same wording
        a = self.ans(f("I Acknowledge", "checkbox", ["I Acknowledge"]), saved={"i acknowledge": "I Acknowledge"})
        self.assertIsNone(a["value"])

    def test_a_policy_to_confirm_is_yours_in_any_form(self):
        a = self.ans(f("Please confirm you have read the terms of our Applicant Privacy Policy.*", "select", ["Yes", "No"]))
        self.assertIsNone(a["value"])
        self.assertIn("yours to tick", a["why"])

    def test_ashby_questions(self):
        self.assertEqual(self.value("Name"), "Palmtree Example")
        self.assertEqual(self.value("How did you hear about this role?"), "Career fair")
        self.assertIsNone(self.value("If you referred by someone, please enter their name", required=False))

    def test_lever_questions_and_eeo_selects(self):
        self.assertEqual(self.value("Full name ✱"), "Palmtree Example")
        self.assertEqual(self.value("Current location", required=False), "Gainesville, FL")
        self.assertEqual(self.value("LinkedIn URL", required=False), "https://linkedin.com/in/palmtree")
        self.assertEqual(self.value("Gender", "select", ["Select ...", "Male", "Female", "Decline to self-identify"]),
                         "Decline to self-identify")
        self.assertEqual(self.value("Veteran status", "select", ["Select ...", "I am a veteran", "I am not a veteran",
                                                                 "Decline to self-identify"]), "Decline to self-identify")
        self.assertEqual(self.value("Race", "select", ["Select ...", "White", "I don't wish to answer"]),
                         "I don't wish to answer")

    def test_yes_no_as_radio_or_select(self):
        self.assertEqual(self.value("Are you willing to relocate?", "radio", ["Yes", "No"]), "Yes")
        self.assertEqual(self.value("Are you a U.S. citizen?", "select", ["--", "Yes, I am", "No, I am not"]), "Yes, I am")

    def test_an_answer_that_isnt_a_choice_is_left_for_you(self):
        a = self.ans(f("Are you willing to relocate?", "radio", ["Maybe", "Depends"]))
        self.assertIsNone(a["value"])
        self.assertIn("isn't one of the choices", a["why"])

    def test_resume_file_only(self):
        self.assertEqual(self.value("Resume/CV ✱ ATTACH RESUME/CV", "file"), "resume")
        self.assertEqual(self.value("", "file"), "resume")                 ## Ashby's unlabeled required upload
        self.assertIsNone(self.value("Cover Letter", "file", required=False))

    def test_salary_from_the_posting(self):
        a = self.ans(f("Desired salary"), description="The pay range is $100,000 - $120,000 per year.")
        self.assertEqual(a["value"], "$116,000")

    def test_website_left_empty_when_you_have_none(self):
        self.assertIsNone(self.value("Website", required=False))

    def test_sponsorship_wording(self):
        self.assertEqual(self.value("Will you require visa sponsorship?"), "No")
        self.assertEqual(self.value("Are you authorized to work in the US without sponsorship?"), "No")

    def test_wordings_seen_on_real_forms(self):
        ## From the ready jobs' real forms (2026-12-12): each was left for the user before
        cases = {
            "Please list legal first and last name*": "Palmtree Example",
            "What is your preferred name? *": "Palm",
            "How did you first learn about Acme as an employer? *": "Career fair",
            "What school do you currently attend? ✱": "Example University",
            "Are you a current or previous Acme employee? *": "No",
            "Do you have unlimited and unrestricted authorization to work in the United States?*": "Yes",
            "Are you currently a F-1 visa holder on Optional Practical Training (OPT) or STEM OPT?*": "No",
            "Are you currently on a nonimmigrant visa (ex. F-1)?": "No",
            "Which U.S. State or Canadian Province do you reside in?*": "Florida",
            "Are you over 18 years of age?*": "Yes",
            "What US university are you currently enrolled at?": "Example University",
            "When do you expect to graduate? Month and year": "May 2027",
        }
        for label, want in cases.items():
            self.assertEqual(self.value(label), want, label)

    def test_wordings_that_stay_yours(self):
        for label in ("Are you related to, or in a close personal relationship with, any current Acme employee?*",
                      "What is your visa status?", "Pronouns *", "Have you applied for another role with Acme in the last 6 months?*",
                      "If you are on F-1 or OPT, what is your expiration date?",
                      "What is your country of citizenship?",
                      "Have you ever worked for a competitor?"):
            self.assertIsNone(self.value(label), label)

    def test_undergraduate_gpa_and_ranges(self):
        ## The B.S. GPA, not the M.S. one; and the range that holds it
        self.assertEqual(self.value("What is your undergraduate GPA?"), "3.3")
        self.assertEqual(self.value("What is your undergraduate GPA?", "select",
                                    ["Select ...", "Below 3.0", "3.0 - 3.49", "3.5 - 3.99", "4.0"]), "3.0 - 3.49")
        self.assertEqual(self.value("GPA", "select", ["Under 3.0", "3.5+"]), "3.5+")

    def test_saved_answer_wins_and_matches_loosely(self):
        saved = {ja.norm("Are you willing to submit to a drug test and a background check upon an offer?"): "Yes"}
        a = self.ans(f("Are you willing to submit to a drug test and a background check upon an offer?*", "combobox"),
                     saved=saved)
        self.assertEqual((a["value"], a["why"]), ("Yes", "your earlier answer"))


class Remember(unittest.TestCase):
    def test_saves_reads_and_skips(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "answers.md"
            self.assertTrue(ja.remember("Willing to take a drug test?", "Yes", path))
            self.assertFalse(ja.remember("Willing to take a drug test?", "No", path))   ## Already have one
            self.assertFalse(ja.remember("I certify that my answers are true", "checked", path))
            self.assertFalse(ja.remember("Empty one", "  ", path))
            self.assertTrue(ja.remember("Ratio: of things?", "3:1", path))
            saved = ja.load_answers(path)
            self.assertEqual(saved, {"willing to take a drug test": "Yes", "ratio of things": "3:1"})


if __name__ == "__main__":
    unittest.main()
