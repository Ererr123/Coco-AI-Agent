"""
The fit check (job_fit.py): finding each system's public job data, turning it into text, and the rules that
turn a rating into a status. No network, no model (a scripted fake).

    python -m unittest tests.test_job_fit -v     (from src/loop)
"""
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

LOOP = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(LOOP)]
import job_fit  # noqa: E402


class ApiUrlTest(unittest.TestCase):
    def test_each_system(self):
        cases = [
            ("greenhouse", "https://job-boards.greenhouse.io/air/jobs/4531343009",
             "https://boards-api.greenhouse.io/v1/boards/air/jobs/4531343009?pay_transparency=true"),
            ("greenhouse", "https://boards.greenhouse.io/acme/jobs/123?gh_src=x",
             "https://boards-api.greenhouse.io/v1/boards/acme/jobs/123?pay_transparency=true"),
            ("lever", "https://jobs.lever.co/glsllc/29f103bb-e60d/apply",
             "https://api.lever.co/v0/postings/glsllc/29f103bb-e60d"),
            ("ashby", "https://jobs.ashbyhq.com/fullstory/90e5e445-c726/application?embed=true",
             "https://api.ashbyhq.com/posting-api/job-board/fullstory?includeCompensation=true#90e5e445-c726"),
            ("smartrecruiters", "https://jobs.smartrecruiters.com/Resultant/744000164646320",
             "https://api.smartrecruiters.com/v1/companies/Resultant/postings/744000164646320"),
            ("workday", "https://varsitybrands.wd503.myworkdayjobs.com/externalcareersite/job/Full-Stack-Developer_JR114516",
             "https://varsitybrands.wd503.myworkdayjobs.com/wday/cxs/varsitybrands/externalcareersite/job/Full-Stack-Developer_JR114516"),
            ("workday", "https://acme.wd5.myworkdayjobs.com/en-US/Careers/job/Boston-MA/Engineer_R1",
             "https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/Careers/job/Boston-MA/Engineer_R1"),
            ("workday", "https://wd5.myworkdaysite.com/recruiting/chewy/External/job/Boston-MA/Software-Engineer_R31648-1",
             "https://wd5.myworkdaysite.com/wday/cxs/chewy/External/job/Boston-MA/Software-Engineer_R31648-1"),
        ]
        for ats, url, want in cases:
            self.assertEqual(job_fit.api_url(url, ats), want, url)

    def test_others_have_none(self):
        self.assertIsNone(job_fit.api_url("https://eb-eidebailly.icims.com/jobs/10092/job", "icims"))
        self.assertIsNone(job_fit.api_url("https://job-boards.greenhouse.io/air", "greenhouse"))


class TextTest(unittest.TestCase):
    def test_html_to_text(self):
        text = job_fit.html_to_text("<script>x()</script><h2>About</h2><p>We&#39;re hiring.</p>"
                                    "<ul><li>Python</li><li>SQL</li></ul>")
        self.assertEqual(text, "About\n\nWe're hiring.\n\n- Python\n- SQL")

    def test_greenhouse_content_is_escaped_html_plus_pay(self):
        data = {"content": "&lt;p&gt;Build things&lt;/p&gt;",
                "pay_input_ranges": [{"title": "US", "min_cents": 10_000_000, "max_cents": 12_000_000}]}
        text = job_fit.text_from_api(data, "greenhouse")
        self.assertIn("Build things", text)
        self.assertIn("Pay range: US: $100,000 - $120,000", text)

    def test_lever(self):
        data = {"openingPlain": "Hi.", "descriptionPlain": "Build.", "additionalPlain": "Benefits.",
                "lists": [{"text": "Requirements", "content": "<li>Python</li>"}], "salaryRange": {"min": 90000, "max": 110000}}
        text = job_fit.text_from_api(data, "lever")
        for part in ("Hi.", "Build.", "Requirements", "- Python", "Benefits.", "$90,000 - $110,000"):
            self.assertIn(part, text)

    def test_ashby_finds_its_job_on_the_board(self):
        data = {"jobs": [{"id": "other", "descriptionPlain": "no"},
                         {"id": "mine", "descriptionPlain": "Yes this one.",
                          "compensation": {"compensationTierSummary": "$100K - $120K"}}]}
        self.assertEqual(job_fit.text_from_api(data, "ashby", "mine"), "Yes this one.\n\nPay range: $100K - $120K")
        self.assertEqual(job_fit.text_from_api(data, "ashby", "gone"), "")

    def test_workday_and_smartrecruiters(self):
        self.assertEqual(job_fit.text_from_api({"jobPostingInfo": {"jobDescription": "<p>Do work</p>"}}, "workday"), "Do work")
        sr = {"jobAd": {"sections": {"a": {"title": "Qualifications", "text": "<p>Java</p>"}}}}
        self.assertEqual(job_fit.text_from_api(sr, "smartrecruiters"), "Qualifications\nJava")

    def test_a_careers_page_with_a_greenhouse_job_is_read_from_greenhouse(self):
        self.assertEqual(job_fit.page_url("https://example.com/job-post/?gh_jid=8228702003"),
                         "https://boards.greenhouse.io/embed/job_app?token=8228702003")
        self.assertEqual(job_fit.page_url("https://example.com/careers?team=x&gh_jid=55"),
                         "https://boards.greenhouse.io/embed/job_app?token=55")
        self.assertEqual(job_fit.page_url("https://example.com/jobs/123"), "https://example.com/jobs/123")

    def test_a_page_of_menus_is_not_a_description(self):
        menus = "\n".join(["Skip to content", "Who We Are", "Leadership", "Careers", "Open Roles",
                           "Contact Us", "Privacy Policy", "Go to Top"] * 20)
        self.assertGreater(len(menus), job_fit.MIN_DESCRIPTION_CHARS)
        self.assertLess(job_fit.prose_chars(menus), job_fit.MIN_DESCRIPTION_CHARS)
        posting = "You will build and test the services our customers use every single day.\n" * 6
        self.assertGreaterEqual(job_fit.prose_chars(menus + "\n" + posting), job_fit.MIN_DESCRIPTION_CHARS)


def rating(**kw):
    base = dict(duties=["Builds web apps"], coding="most", years_required=0, clearance="none",
                required=[{"item": "React", "met": "yes"}], fit=8)
    base.update(kw)
    return base


class DecideTest(unittest.TestCase):
    PROFILE = {"min_fit": "7", "security_clearance": "None"}

    def test_ready_and_low_fit(self):
        self.assertEqual(job_fit.decide(rating(fit=7), self.PROFILE)[0], "ready")
        self.assertEqual(job_fit.decide(rating(fit=6), self.PROFILE)[0], "low fit")

    def test_years_are_a_hard_line_whatever_the_fit(self):
        self.assertEqual(job_fit.decide(rating(years_required=2, fit=9), self.PROFILE)[0], "ready")
        status, note = job_fit.decide(rating(years_required=3, fit=9), self.PROFILE)
        self.assertEqual(status, "skipped")
        self.assertTrue(note.startswith("needs 3+ years"))

    def test_clearance(self):
        self.assertEqual(job_fit.decide(rating(clearance="active clearance required"), self.PROFILE)[0], "skipped")
        self.assertEqual(job_fit.decide(rating(clearance="must be able to obtain"), self.PROFILE)[0], "ready")
        self.assertEqual(job_fit.decide(rating(clearance="active clearance required"),
                                        {**self.PROFILE, "security_clearance": "Secret"})[0], "ready")

    def test_a_posting_only_for_a_group_you_are_not_in(self):
        ## 2026-12-17: a gap-year program for enrolled undergraduates got a 9 and was nearly sent
        status, note = job_fit.decide(rating(fit=9, only_for="currently enrolled undergraduates.",
                                             candidate_eligible="no"), self.PROFILE)
        self.assertEqual((status, note.split(". ")[0]), ("skipped", "only for currently enrolled undergraduates"))
        self.assertTrue(job_fit.fit_decided({"status": status, "note": note, "fit": "9"}))   ## Re-rating may undo it
        for eligible in ("yes", "unclear"):
            self.assertEqual(job_fit.decide(rating(only_for="UIUC students", candidate_eligible=eligible),
                                            self.PROFILE)[0], "ready")
        self.assertEqual(job_fit.decide(rating(), self.PROFILE)[0], "ready")   ## A rating saved before the field

    def test_note_names_the_gaps(self):
        reqs = [{"item": "Go", "met": "no"}, {"item": "React", "met": "yes"}, {"item": "Kubernetes", "met": "no"}]
        _, note = job_fit.decide(rating(fit=6, required=reqs), self.PROFILE)
        self.assertEqual(note, "6/10, most coding. Builds web apps. Missing: Go; Kubernetes.")


class FitScoreTest(unittest.TestCase):
    def score(self, coding, *met):
        return job_fit.fit_score({"coding": coding, "required": [{"item": str(i), "met": m} for i, m in enumerate(met)]})

    def test_all_met_in_the_right_kind_of_work(self):
        self.assertEqual(self.score("most", "yes", "yes", "yes"), 10)

    def test_missing_requirements_pull_it_down(self):
        self.assertEqual(self.score("most", "yes", "partly", "no", "no"), 6)   ## 37.5% met
        self.assertEqual(self.score("most", "no", "no", "no"), 4)

    def test_wrong_kind_of_work_caps_it(self):
        ## Part-coding work only reaches 7 (min_fit) when every requirement is met; one partly is below it
        self.assertEqual(self.score("some", "yes", "yes"), 7)
        self.assertEqual(self.score("some", "yes", "yes", "partly"), 6)
        self.assertEqual(self.score("little", "yes"), 3)

    def test_a_plain_dev_title_counts_as_mostly_coding(self):
        r = {"coding": "some", "required": [{"item": "x", "met": "yes"}]}
        for title in ("Junior Full Stack Developer", "Data Engineer", "Software Engineer 1 - Backend", "ML Engineer"):
            self.assertEqual(job_fit.fit_score(r, title), 10, title)
        ## Not when the title says the work is something else, and not a vague title
        for title in ("Software Support Analyst", "Data Analyst", "GIS Technician", "AI Automation Specialist"):
            self.assertEqual(job_fit.fit_score(r, title), job_fit.CODING["some"], title)

    def test_saved_rating_scores_again_the_same(self):
        r = job_fit.score({"coding": "some", "required": [{"item": "x", "met": "no"}], "described": False}, "Data Analyst")
        self.assertEqual((r["fit"], r["coding_used"]), (3, "some"))
        r = job_fit.score({"coding": "little", "required": [], "described": False}, "Software Engineer")
        self.assertEqual((r["fit"], r["coding_used"]), (6, "most"))   ## No description: never above 6

    def test_no_listed_requirements_is_middling(self):
        self.assertEqual(self.score("most"), 7)


class FitDecidedTest(unittest.TestCase):
    def test_re_rating_leaves_skips_it_didnt_make(self):
        row = lambda status, note, fit="8": {"status": status, "note": note, "fit": fit}
        self.assertTrue(job_fit.fit_decided(row("ready", "8/10, most coding. Builds apps.")))
        self.assertTrue(job_fit.fit_decided(row("low fit", "5/10, some coding. Reports.")))
        self.assertTrue(job_fit.fit_decided(row("skipped", "needs 3+ years. 6/10, most coding. Builds apps.")))
        self.assertTrue(job_fit.fit_decided(row("skipped", "needs an active clearance. 9/10, most coding. Apps.")))
        ## Duplicates and filtered titles were skipped by job_finder: re-rating must not bring them back
        self.assertFalse(job_fit.fit_decided(row("skipped", "duplicate of 1234")))
        self.assertFalse(job_fit.fit_decided(row("skipped", "title has 'senior'")))
        self.assertFalse(job_fit.fit_decided(row("applied", "8/10, most coding.")))
        self.assertFalse(job_fit.fit_decided(row("ready", "", fit="")))


class RateTest(unittest.TestCase):
    def client(self, out):
        self.requests = []

        def create(**kw):
            self.requests.append(kw)
            return NS(choices=[NS(message=NS(content=json.dumps(out)))])
        return NS(chat=NS(completions=NS(create=create)))

    ROW = {"company": "Acme", "title": "Software Engineer", "locations": "Remote in USA"}

    def test_sends_resume_and_posting_and_asks_for_json(self):
        out = job_fit.rate(self.ROW, "We use Python.", "RESUME TEXT", self.client(rating(fit=2)), "m")
        self.assertEqual(out["fit"], 10)   ## Computed from kind and requirements, not the model's number
        sent = self.requests[0]
        self.assertIn("RESUME TEXT", sent["messages"][1]["content"])
        self.assertIn("We use Python.", sent["messages"][1]["content"])
        self.assertEqual(sent["response_format"]["type"], "json_schema")
        self.assertNotIn("Coco", sent["messages"][0]["content"])   ## No persona

    def test_no_description_caps_the_fit(self):
        out = job_fit.rate(self.ROW, "", "RESUME", self.client(rating()), "m")
        self.assertEqual(out["fit"], 6)
        self.assertIn("couldn't be read", self.requests[0]["messages"][1]["content"])

    def test_long_descriptions_are_cut(self):
        job_fit.rate(self.ROW, "x" * 50_000, "RESUME", self.client(rating()), "m")
        self.assertLess(len(self.requests[0]["messages"][1]["content"]), job_fit.MAX_DESCRIPTION_CHARS + 500)

    def test_unanswered_clearance_skips_active_clearance(self):
        status, _ = job_fit.decide(rating(clearance="active clearance required"), {"security_clearance": "?"})
        self.assertEqual(status, "skipped")


if __name__ == "__main__":
    unittest.main()
