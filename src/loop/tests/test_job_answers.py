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

    def test_a_residence_choice_is_answered_from_your_state(self):
        notice = ("It is unlawful in Massachusetts to require or administer a lie detector test as a condition of "
                  "employment or continued employment.*")
        options = ["I reside in Massachusetts and acknowledge that I have received notice of this statement.",
                   "I don\u2019t reside in Massachusetts."]
        self.assertEqual(self.value(notice, "combobox", options), options[1])   ## The test profile lives elsewhere
        there = ja.answer_field(f(notice, "combobox", options), {**PROFILE, "state": "MA"}, {})
        self.assertIsNone(there["value"])                                     ## Living there: an acknowledgment, yours
        unknown = ja.answer_field(f(notice, "combobox", options), {**PROFILE, "state": "?"}, {})
        self.assertIsNone(unknown["value"])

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
                      "Are you willing to submit to a drug test and a background check upon an offer?*"):
            a = self.ans(f(label, "combobox"))
            self.assertIsNone(a["value"], label)
            self.assertIn("you answer it", a["why"])
            self.assertFalse(a.get("write"), label)
        ## Highest education is "?" in the profile: asked, never assumed from the degree in progress
        self.assertIsNone(self.value("What is your highest level of education?*"))

    def test_worked_there_and_relocation_in_the_wordings_real_forms_use(self):
        ## Asked 2026-12-16: "worked at X?" is always No, and you're always open to relocating
        for label in ("Are you an employee of Flutter or a Flutter brand?*", "Are you currently employed by PokerStars?*",
                      "Have you ever been employed by Acme or its subsidiaries?*", "Were you ever a contractor for Acme?*"):
            self.assertEqual(self.value(label, "select", ["Yes", "No"]), "No", label)
        for label in ("Are you open to working out of the Pittsburgh office? *", "Are you willing to relocate to Austin, TX?*",
                      "Are you willing to work in one of our offices (NYC, Atlanta)?*"):
            self.assertEqual(self.value(label, "select", ["Yes", "No"]), "Yes", label)
        ## Still yours: whether you have a job now, someone you're related to, where you live now, onsite every day
        for label in ("Are you currently employed?*",
                      "Are you related to, or in a close personal relationship with, an employee of Pathward?*",
                      "Can you currently commute to our office in Chicago?*",
                      "Are you located within 120 miles of the New York office?*",
                      "Are you open to working onsite full-time, five days a week?*"):
            self.assertIsNone(self.value(label, "select", ["Yes", "No"]), label)

    def test_standing_answers_in_any_wording(self):
        prof = dict(PROFILE, drug_test_ok="Yes", onsite_ok="Yes", related_to_employee="No", travel="Up to 25%",
                    has_vehicle="No")
        v = lambda label, kind="select", options=("Yes", "No"): ja.answer_field(f(label, kind, list(options)), prof, {}, "")["value"]
        self.assertEqual(v("Are you willing to submit to a drug test and a background check upon an offer?*"), "Yes")
        self.assertEqual(v("Are you open to working onsite full-time, five days a week?*"), "Yes")
        self.assertEqual(v("Can you meet the on-site requirements for this role? *"), "Yes")
        self.assertEqual(v("Are you related to, or are you in a close personal relationship with, any current Pathward employee?*"), "No")
        self.assertEqual(v("Do you have access to a reliable vehicle you can use for work-related travel? *"), "No")
        self.assertEqual(v("What is your ability to travel? *", "text", ()), "Up to 25%")
        ## A list worded its own way: left for Claude to pick (value None), not forced
        self.assertIsNone(v("What is your ability to travel? *", "select", ("0-10%", "10-50%", "50%+")))
        ## Interviews aren't the job: not answered by these rules
        self.assertIsNone(v("Are you able to attend an in-person interview in Chicago?*"))
        self.assertIsNone(v("Are you willing to travel to our office for a final interview?*", "text", ()))
        self.assertEqual(v("What percentage of travel are you comfortable with?*", "text", ()), "Up to 25%")
        ## Where you live now isn't "on-site": still not answered by the rule
        self.assertIsNone(v("Can you currently commute to our office in Bucktown, Chicago?*"))
        ## A consent you sign stays yours, even with drug_test_ok
        self.assertIsNone(ja.answer_field(f("I consent to a background check", "checkbox", ["I consent to a background check"]),
                                          prof, {}, "")["value"])

    def test_personal_questions_that_read_like_statements(self):
        prof = dict(PROFILE, opt_in_updates="No", bound_by_agreement="No", applied_here="No", attest_standard="yes")
        a = lambda label, kind="radio", options=("Yes", "No"): ja.answer_field(f(label, kind, list(options)), prof, {}, "")
        ## Opt-ins: a box is left unticked, a question gets No
        box = a("I would like to receive promotional texts and SMS messages about job opportunities", "checkbox", ["I agree"])
        self.assertIsNone(box["value"])
        self.assertIn("opt-in", box["why"])
        self.assertEqual(a("Would you like to receive updates from a recruiter about your application?*")["value"], "No")
        ## Agreements with an employer: your standing No, though the wording says "agreement"
        self.assertEqual(a("Are you subject to a non-compete or any other agreements that may prohibit you from working here?*",
                           "select", ["Select...", "Yes", "No"])["value"], "No")
        self.assertEqual(a("Are you subject to any existing agreements with a current or former employer?*")["value"], "No")
        ## Past applications: from her log (the server fills applied_here in)
        self.assertEqual(a("Have you applied for another role with Example Co within the last 6 months?*")["value"], "No")
        self.assertEqual(ja.answer_field(f("Have you previously applied to Example Co?*", "radio", ["Yes", "No"]),
                                         dict(prof, applied_here="Yes"), {}, "")["value"], "Yes")
        ## A statement you sign is still a statement: arbitration stays yours
        self.assertIsNone(a("I agree to resolve any disputes through binding arbitration", "checkbox",
                            ["I agree to resolve any disputes through binding arbitration"])["value"])
        ## Without the settings: yours, as before
        self.assertIsNone(ja.answer_field(f("Are you subject to a non-compete agreement?*", "radio", ["Yes", "No"]),
                                          PROFILE, {}, "")["value"])

    def test_the_massachusetts_lie_detector_notice_is_a_standard_statement(self):
        label = ("It is unlawful in Massachusetts to require or administer a lie detector test as a condition of "
                 "employment or continued employment.*")
        self.assertEqual(ja.answer_field(f(label, "checkbox", ["I acknowledge"]), dict(PROFILE, attest_standard="yes"), {},
                                         "")["value"], "I acknowledge")
        self.assertIsNone(ja.answer_field(f(label, "checkbox", ["I acknowledge"]), PROFILE, {}, "")["value"])

    def test_education_end_date_and_the_wordings_your_standing_answers_cover(self):
        prof = dict(PROFILE, graduation="May 2027", drug_test_ok="Yes", previously_worked_here="No")
        v = lambda label, kind="text", options=(): ja.answer_field(f(label, kind, list(options)), prof, {}, "")["value"]
        self.assertEqual(v("Education End date month*", "combobox"), "May")
        self.assertEqual(v("Education End date year*"), "2027")
        self.assertIsNone(v("End date month*", "combobox"))   ## Not marked as education: whose date it is isn't known
        self.assertEqual(v("Are you comfortable with a background check?*", "radio", ["Yes", "No"]), "Yes")
        self.assertEqual(v("Have you worked here before?*", "radio", ["Yes", "No"]), "No")
        self.assertIsNone(v("Have you ever failed a drug test?*", "radio", ["Yes", "No"]))

    def test_education_start_date(self):
        v = lambda prof, label: ja.answer_field(f(label, "combobox"), prof, {}, "")["value"]
        self.assertEqual(v(dict(PROFILE, education_start="August 2023"), "Education Start date month*"), "August")
        self.assertEqual(v(dict(PROFILE, education_start="August 2023"), "Education Start date year*"), "2023")
        self.assertEqual(v(dict(PROFILE, education_start="2023"), "Education Start date year*"), "2023")
        self.assertIsNone(v(dict(PROFILE, education_start="2023"), "Education Start date month*"))   ## Only the year known
        self.assertIsNone(v(PROFILE, "Education Start date year*"))

    def test_who_referred_you(self):
        v = lambda prof, label: ja.answer_field(f(label, "text"), prof, {}, "")["value"]
        self.assertEqual(v(PROFILE, "If referred by a current Example Co employee, who referred you?*"), "N/A")
        self.assertEqual(v(PROFILE, "Referrer's name"), "N/A")
        self.assertEqual(v(dict(PROFILE, referred_by="Pat Palmtree"), "Who referred you?"), "Pat Palmtree")
        self.assertEqual(v(dict(PROFILE, how_did_you_hear="LinkedIn"), "Referral source"), "LinkedIn")

    def test_antigravity_round_two(self):
        prof = dict(PROFILE, willing_to_relocate="Yes", onsite_ok="No", remote_ok="Yes", attest_standard="yes",
                    consent_background_check="yes")
        v = lambda label, kind="text", options=(): ja.answer_field(f(label, kind, list(options)), prof, {}, "")["value"]
        ## Signatures in other words
        self.assertIsNone(v("Please sign your full name"))
        self.assertIsNone(v("Type your full name below"))
        self.assertEqual(v("Full name*"), "Palmtree Example")
        ## Consents bundled with criminal history or a waiver
        for label in ("I certify my answers are accurate and I have no criminal record or prior arrests",
                      "I consent to a background check and confirm I have never been arrested",
                      "I agree to the Privacy Policy, waiving all legal claims"):
            self.assertIsNone(v(label, "checkbox", ["I agree"]), label)
        self.assertEqual(v("I agree to the Privacy Policy", "checkbox", ["I agree"]), "I agree")
        ## Office days are on-site questions, not relocation
        self.assertIsNone(v("Are you able to work in our Chicago office 5 days a week?", "radio", ["Yes", "No"]))
        self.assertEqual(v("Are you open to working out of the Pittsburgh office?", "radio", ["Yes", "No"]), "Yes")
        ## Requiring remote isn't being open to it
        self.assertIsNone(v("Do you require remote work?", "radio", ["Yes", "No"]))
        ## A signature is never saved for reuse
        with tempfile.TemporaryDirectory() as d:
            self.assertFalse(ja.remember("Signature*", "Palmtree Example", Path(d) / "answers.md"))

    def test_the_other_school_follow_up_gets_your_school(self):
        prof = dict(PROFILE, school="Example State University")
        a = ja.answer_field(f('If you selected "other" above, please write your school below.', "text", [], required=False),
                            prof, {}, "")
        self.assertEqual(a["value"], "Example State University")

    def test_background_check_consent_ticked_only_when_allowed(self):
        allowed = dict(PROFILE, consent_background_check="yes")
        tick = lambda label, kind="checkbox", options=None: ja.answer_field(
            f(label, kind, [label] if options is None else options), allowed, {}, "")["value"]
        self.assertEqual(tick("I consent to a background check and drug screening*"),
                         "I consent to a background check and drug screening*")
        self.assertEqual(tick("Do you consent to a background check (consumer report)?*", "radio", ["Yes", "No"]), "Yes")
        ## Anything else bundled into the same box stays yours
        for label in ("I consent to a background check and agree to binding arbitration",
                      "I consent to a background check and to receive text messages",
                      "Type your full name to consent to the background check"):
            self.assertIsNone(tick(label), label)
        ## Not allowed: yours
        self.assertIsNone(ja.answer_field(f("I consent to a background check", "checkbox", ["I consent to a background check"]),
                                          PROFILE, {}, "")["value"])

    def test_a_required_upload_is_the_resume_unless_its_another_file(self):
        self.assertEqual(self.value("or drag and drop here", "file"), "resume")
        self.assertIsNone(self.value("Cover letter: or drag and drop here", "file"))
        self.assertIsNone(self.value("Unofficial transcript", "file"))
        self.assertIsNone(self.value("or drag and drop here", "file", required=False))

    def test_written_questions_are_marked_for_drafting_never_filled(self):
        for label, kind in (("Share a project where you used a real camera, built a fixture, or brought a prototype up", "textarea"),
                            ("Why do you want to work at Example Co?*", "text"),
                            ("Tell us about a project you are proud of", "textarea")):
            a = self.ans(f(label, kind))
            self.assertIsNone(a["value"], label)
            self.assertTrue(a.get("write"), label)
        ## Optional ones are left empty, and a short factual text box is never "written"
        self.assertFalse(self.ans(f("Anything else you'd like us to know?", "textarea", required=False)).get("write"))
        self.assertFalse(self.ans(f("How many years of Python experience do you have?*")).get("write"))

    def test_standard_statements_ticked_only_when_allowed(self):
        allowed = dict(PROFILE, attest_standard="yes")
        tick = lambda field: ja.answer_field(field, allowed, {}, "")
        self.assertEqual(tick(f("I certify that the information in this application is true and complete.*", "checkbox",
                                ["I certify that the information in this application is true and complete."]))["value"],
                         "I certify that the information in this application is true and complete.")
        self.assertEqual(tick(f("Please confirm you have read the terms of our Applicant Privacy Policy.*", "select",
                                ["Select...", "Yes", "No"]))["value"], "Yes")
        self.assertEqual(tick(f("I Acknowledge", "checkbox", ["I Acknowledge"]))["value"], "I Acknowledge")
        ## Never the ones that aren't standard, even when allowed
        for label in ("I consent to a background check and drug screening*",
                      "I agree to receive text messages about my application",
                      "I acknowledge this role requires signing a non-compete agreement",
                      "By typing your full name you agree this is your electronic signature"):
            self.assertIsNone(tick(f(label, "checkbox", [label]))["value"], label)
        ## A dropdown whose choices load as you type (Greenhouse): "Yes" is tried
        self.assertEqual(tick(f("Acme Applicant Privacy Notice*", "combobox"))["value"], "Yes")
        ## A typed "I agree" box stays yours
        self.assertIsNone(tick(f("Type 'I agree' to confirm the privacy policy*", "text"))["value"])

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
        ## Without sponsorship asks about authorization (Yes), not whether you need sponsorship (No)
        self.assertEqual(self.value("Are you legally authorized to work in the US without sponsorship?"), "Yes")
        self.assertEqual(self.value("Will you now or in the future require sponsorship?"), "No")

    def test_rules_that_were_too_broad(self):
        ## Each of these used to get an answer that was a false statement or the wrong field
        for label in ("Have you ever worked with Python in production?", "Have you ever worked remotely?",
                      "Have you ever worked for a startup?",
                      "Are you able to obtain a security clearance?", "Are you willing to obtain a clearance?",
                      "Do you have experience with mobile development?", "Phone type", "Phone country code",
                      "Have you ever failed a drug test?", "Current salary", "Previous salary", "Citizenship"):
            self.assertIsNone(self.value(label), label)
        self.assertEqual(self.value("Have you ever worked for Acme?"), "No")
        self.assertEqual(self.value("Do you hold an active security clearance?"), "No")
        self.assertEqual(self.value("Mobile phone number"), "(555) 010-0000")
        prof = dict(PROFILE, drug_test_ok="Yes")
        self.assertEqual(ja.answer_field(f("Are you willing to take a drug test?"), prof, {}, "")["value"], "Yes")
        self.assertIsNone(ja.answer_field(f("Have you ever failed a drug test?"), prof, {}, "")["value"])
        self.assertEqual(self.value("Are you a US citizen?"), "Yes")

    def test_pick_option_needs_a_word_boundary(self):
        self.assertIsNone(ja.pick_option("No", ["Not sure", "Yes"]))
        self.assertIsNone(ja.pick_option("Man", ["Manager", "Other"]))
        self.assertEqual(ja.pick_option("No", ["No, I am not", "Yes"]), "No, I am not")
        self.assertEqual(ja.pick_option("Bachelor's degree", ["Bachelor's Degree (BA/BS)", "Master's"]), "Bachelor's Degree (BA/BS)")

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


class ReviewFixes(unittest.TestCase):
    P = dict(PROFILE, attest_standard="Yes", consent_background_check="Yes", bound_by_agreement="No",
             applied_here="No", related_to_employee="No")

    def ans(self, label, kind="text", options=None, saved=None):
        return ja.answer_field(f(label, kind, options), self.P, saved or {})

    def test_signature_is_never_typed(self):
        label = "Please type your full name as your electronic signature*"
        a = self.ans(label)
        self.assertIsNone(a["value"])
        self.assertEqual(a["why"], "a signature: yours")
        self.assertIsNone(self.ans(label, saved={ja.norm(label): "Palmtree Example"})["value"])
        for label in ("Signature", "Sign here", "E-sign below", "Type your name to sign"):
            self.assertIsNone(self.ans(label)["value"], label)
            self.assertTrue(ja.SIGNATURE.search(label), label)
        self.assertEqual(self.ans("Full name")["value"], "Palmtree Example")
        self.assertFalse(ja.SIGNATURE.search("Do you have design experience?"))

    def test_mixed_statements_stay_yours(self):
        for label in ("I certify my application is accurate and electronically sign this form",
                      "I consent to a background check and promotional emails",
                      "I agree to the Privacy Policy and waive any right to a jury trial",
                      "I agree to the Privacy Policy and a confidentiality agreement"):
            self.assertIsNone(self.ans(label, "checkbox", ["I agree"])["value"], label)
        self.assertEqual(self.ans("I agree to the Privacy Policy", "checkbox", ["I agree"])["value"], "I agree")
        self.assertIsNone(ja.agree_option(["I do not agree"], "checkbox", "x"))
        self.assertIsNone(ja.agree_option(["I decline"], "checkbox", "x"))

    def test_standing_answer_is_picked_from_the_options(self):
        a = self.ans("Are you bound by a non-compete agreement?", "radio", ["No, I am not", "Yes, I am"])
        self.assertEqual(a["value"], "No, I am not")
        a = self.ans("Are you bound by a non-compete agreement?", "radio", ["Maybe", "Sometimes"])
        self.assertIsNone(a["value"])

    def test_negated_questions_are_left_to_claude(self):
        for label in ("Do you certify you are NOT bound by any non-compete agreement?",
                      "Have you never applied here before?"):
            self.assertIsNone(self.ans(label, "radio", ["Yes", "No"])["value"], label)
        self.assertEqual(self.ans("Have you applied here before?", "radio", ["Yes", "No"])["value"], "No")

    def test_work_authorization_is_about_the_us(self):
        self.assertIsNone(self.ans("Are you legally authorized to work in Canada?", "radio", ["Yes", "No"])["value"])
        self.assertIsNone(self.ans("Will you require sponsorship to work in the UK?", "radio", ["Yes", "No"])["value"])
        for label in ("Can you work in the US without employer sponsorship?",
                      "Are you able to work in the United States without sponsorship?"):
            self.assertEqual(self.ans(label, "radio", ["Yes", "No"])["value"], "Yes", label)
        self.assertEqual(self.ans("Do you require sponsorship?", "radio", ["Yes", "No"])["value"], "No")

    def test_written_question_never_gets_a_bare_yes_no(self):
        a = self.ans("Describe a project related to the work you will do", "textarea")
        self.assertIsNone(a["value"])
        self.assertTrue(a.get("write"))

    def test_remote_experience_is_not_remote_willingness(self):
        self.assertIsNone(self.ans("Do you have remote work experience?", "radio", ["Yes", "No"])["value"])
        self.assertEqual(self.ans("Are you open to remote work?", "radio", ["Yes", "No"])["value"], "Yes")

    def test_pick_option_prefers_the_highest_threshold(self):
        self.assertEqual(ja.pick_option("5", ["1+ years", "3+ years", "5+ years"]), "5+ years")
        self.assertEqual(ja.pick_option("4", ["1+ years", "3+ years", "5+ years"]), "3+ years")
        self.assertEqual(ja.pick_option("4", ["1+ years", "3-5 years", "5+ years"]), "3-5 years")

    def test_criminal_questions_have_no_rule_answer(self):
        for label in ("Have you been convicted of a felony?", "Have you ever been arrested?", "Do you have a criminal record?"):
            self.assertTrue(ja.CRIMINAL.search(label), label)
            self.assertIsNone(self.ans(label, "radio", ["Yes", "No"])["value"], label)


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

    def test_file_without_a_final_newline(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "answers.md"
            path.write_text("First thing => Yes", encoding="utf-8")
            self.assertTrue(ja.remember("Second thing", "No", path))
            self.assertEqual(ja.load_answers(path), {"first thing": "Yes", "second thing": "No"})


if __name__ == "__main__":
    unittest.main()
