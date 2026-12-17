"""
The job finder (job_finder.py): profile parsing, filters, resume choice, application-system detection and
the queue. Made-up jobs and a made-up profile; no network.

    python -m unittest tests.test_job_finder -v     (from src/loop)
"""
import sys
import tempfile
import unittest
from pathlib import Path

LOOP = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(LOOP)]
import job_finder as jf  # noqa: E402

NOW = 1_800_000_000.0
DAY = 86400

PROFILE_TEXT = """# Job profile
## Contact
first_name: Palmtree
email: palmtree@example.com
website: ?
## What to look for
# a comment: line
categories: Software; AI/ML/Data
skip_titles: senior; phd; intern
locations: remote; FL; New York, NY
posted_within_days: 14
skip_companies: Evil Corp
us_citizen: ?
max_per_company_30_days: 2
"""


def job(**kw):
    base = dict(id="j1", active=True, is_visible=True, category="Software", company_name="Acme",
                title="Software Engineer, New Grad", locations=["Gainesville, FL"], date_posted=NOW - 2 * DAY,
                url="https://boards.greenhouse.io/acme/jobs/1", sponsorship="Other", degrees=["Bachelor's"])
    base.update(kw)
    return base


class ProfileTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "profile.md"
        self.path.write_text(PROFILE_TEXT, encoding="utf-8")

    def tearDown(self):
        self.dir.cleanup()

    def test_reads_keys_and_skips_headings_and_comments(self):
        p = jf.load_profile(self.path)
        self.assertEqual(p["first_name"], "Palmtree")
        self.assertEqual(p["website"], "?")
        self.assertNotIn("a comment", " ".join(p))
        self.assertEqual(jf.items(p["categories"]), ["Software", "AI/ML/Data"])
        self.assertEqual(p["max_per_company_30_days"], "2")   ## Keys with digits (was silently skipped)

    def test_unanswered_and_empty_are_no_items(self):
        self.assertEqual(jf.items("?"), [])
        self.assertEqual(jf.items(""), [])
        self.assertEqual(jf.items(None), [])


class FilterTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        path = Path(self.dir.name) / "profile.md"
        path.write_text(PROFILE_TEXT, encoding="utf-8")
        self.profile = jf.load_profile(path)

    def tearDown(self):
        self.dir.cleanup()

    def why(self, **kw):
        return jf.why_not(job(**kw), self.profile, NOW)

    def test_a_matching_job_passes(self):
        self.assertIsNone(self.why())

    def test_each_filter(self):
        self.assertEqual(self.why(active=False), "closed")
        self.assertEqual(self.why(is_visible=False), "closed")
        self.assertEqual(self.why(category="Hardware"), "category Hardware")
        self.assertEqual(self.why(date_posted=NOW - 20 * DAY), "too old")
        self.assertEqual(self.why(title="Senior Software Engineer"), "title has 'senior'")
        self.assertEqual(self.why(degrees=["PhD"]), "PhD only")
        self.assertEqual(self.why(company_name="evil corp"), "company on skip list")
        self.assertEqual(self.why(locations=["Austin, TX"]), "location")

    def test_skip_words_are_whole_words(self):
        ## "intern" skips intern jobs, not "Internal Tools" or "International"
        self.assertEqual(self.why(title="Software Engineer Intern"), "title has 'intern'")
        self.assertIsNone(self.why(title="Software Engineer, Internal Tools"))
        self.assertIsNone(self.why(title="Software Engineer, International Payments"))

    def test_phd_or_other_degrees_passes(self):
        self.assertIsNone(self.why(degrees=["Master's", "PhD"]))
        self.assertIsNone(self.why(degrees=[]))

    def test_any_matching_location_passes(self):
        self.assertIsNone(self.why(locations=["Austin, TX", "Remote in USA"]))
        self.assertIsNone(self.why(locations=["New York, NY"]))

    def test_citizenship_only_when_the_profile_says_citizen(self):
        self.assertEqual(self.why(sponsorship="U.S. Citizenship is Required"), "needs U.S. citizenship")
        self.profile["us_citizen"] = "Yes"
        self.assertIsNone(self.why(sponsorship="U.S. Citizenship is Required"))

    def test_no_sponsorship_only_matters_if_needed(self):
        self.assertIsNone(self.why(sponsorship="Does Not Offer Sponsorship"))
        self.profile["need_sponsorship_now"] = "Yes"
        self.assertEqual(self.why(sponsorship="Does Not Offer Sponsorship"), "no sponsorship")

    def test_unanswered_locations_filter_nothing(self):
        self.profile["locations"] = "?"
        self.assertIsNone(self.why(locations=["Austin, TX"]))
        self.profile["locations"] = "any"
        self.assertIsNone(self.why(locations=["Austin, TX"]))


class PlaceTest(unittest.TestCase):
    def test_state_code(self):
        for loc in ("Gainesville, FL", "Miami, FL, USA", "Florida", " Tampa, FL "):
            self.assertTrue(jf.place_matches("FL", loc), loc)
        ## Not a city that starts with the letters, not a Canadian province, not another state
        for loc in ("Flower Mound, TX", "Florham Park, NJ", "Florence, KY", "Toronto, ON, Canada", "Austin, TX"):
            self.assertFalse(jf.place_matches("FL", loc), loc)

    def test_short_city_names(self):
        self.assertTrue(jf.place_matches("NY", "NYC"))
        self.assertFalse(jf.place_matches("NY", "SF"))

    def test_remote_means_us_remote(self):
        for loc in ("Remote in USA", "Remote", "remote in the US"):
            self.assertTrue(jf.place_matches("remote", loc), loc)
        for loc in ("Remote in Canada", "Remote in UK", "Remote in Germany"):
            self.assertFalse(jf.place_matches("remote", loc), loc)

    def test_city_name(self):
        self.assertTrue(jf.place_matches("Chicago", "Chicago, IL"))
        self.assertFalse(jf.place_matches("Chicago", "Evanston, IL"))


class ResumeTest(unittest.TestCase):
    def test_ai_titles(self):
        for t in ("Machine Learning Engineer", "AI Engineer, New Grad", "Data Scientist I", "ML Platform Engineer",
                  "Applied Scientist", "Software Engineer, LLM Inference", "Computer Vision Engineer"):
            self.assertEqual(jf.pick_resume(t, "Software"), "ai", t)

    def test_swe_titles(self):
        for t in ("Software Engineer", "Backend Engineer", "Full Stack Developer", "Data Engineer I"):
            self.assertEqual(jf.pick_resume(t, "AI/ML/Data"), "swe", t)

    def test_category_decides_a_vague_title(self):
        self.assertEqual(jf.pick_resume("Engineer I", "AI/ML/Data"), "ai")
        self.assertEqual(jf.pick_resume("Engineer I", "Software"), "swe")

    def test_words_inside_other_words_dont_count(self):
        ## "ai" in "Maintenance", "ml" in "HTML"
        self.assertEqual(jf.pick_resume("Maintenance Systems Engineer", "Software"), "swe")
        self.assertEqual(jf.pick_resume("HTML Developer", "Software"), "swe")


class AtsTest(unittest.TestCase):
    def test_hosts(self):
        self.assertEqual(jf.ats_of("https://boards.greenhouse.io/acme/jobs/1"), "greenhouse")
        self.assertEqual(jf.ats_of("https://job-boards.greenhouse.io/acme/jobs/1?gh_src=x"), "greenhouse")
        self.assertEqual(jf.ats_of("https://jobs.lever.co/acme/abc"), "lever")
        self.assertEqual(jf.ats_of("https://jobs.ashbyhq.com/acme/abc"), "ashby")
        self.assertEqual(jf.ats_of("https://acme.wd5.myworkdayjobs.com/en-US/careers/job/1"), "workday")
        self.assertEqual(jf.ats_of("https://careers.acme.com/jobs/1"), "other")
        self.assertEqual(jf.ats_of(""), "other")

    def test_host_only_not_path(self):
        ## A Workday link whose path mentions greenhouse is still Workday
        self.assertEqual(jf.ats_of("https://acme.wd1.myworkdayjobs.com/x?ref=greenhouse.io"), "workday")


class QueueTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "jobs.csv"
        self.profile = {"categories": "Software", "posted_within_days": "14"}

    def tearDown(self):
        self.dir.cleanup()

    def test_adds_once_and_keeps_status(self):
        listings = [job(id="a", url="https://jobs.lever.co/acme/a"), job(id="b", url="https://x.com/b", title="Backend Engineer"),
                    job(id="c", category="Hardware", url="https://x.com/c", title="Board Designer")]
        new, left_out, _ = jf.update(listings, self.profile, [], NOW)
        self.assertEqual([r["id"] for r in new], ["a", "b"])
        self.assertEqual(left_out["category Hardware"], 1)
        self.assertEqual(new[0]["ats"], "lever")
        self.assertEqual(new[0]["status"], "new")
        new[0]["status"] = "applied"
        jf.write_queue(self.path, new)

        queue = jf.read_queue(self.path)
        again, _, _ = jf.update(listings, self.profile, queue, NOW)
        self.assertEqual(again, [])
        self.assertEqual(jf.read_queue(self.path)[0]["status"], "applied")

    def test_same_link_twice_is_one_job(self):
        listings = [job(id="a", url="https://x.com/1"), job(id="b", url="https://x.com/1")]
        new, _, _ = jf.update(listings, self.profile, [], NOW)
        self.assertEqual(len(new), 1)

    def test_queue_round_trip_keeps_columns(self):
        new, _, _ = jf.update([job(locations=["Gainesville, FL", "Remote"])], self.profile, [], NOW)
        jf.write_queue(self.path, new)
        back = jf.read_queue(self.path)
        self.assertEqual(back[0]["locations"], "Gainesville, FL; Remote")
        self.assertEqual(list(back[0]), jf.COLUMNS)

    def test_a_queued_job_that_no_longer_matches_is_skipped(self):
        listings = [job(id="a", url="https://x.com/a", title="Web Developer"), job(id="b", url="https://x.com/b"),
                    job(id="c", url="https://x.com/c", title="Data Engineer")]
        queue, _, _ = jf.update(listings, self.profile, [], NOW)
        queue[2]["status"] = "applied"
        ## a closed; b's title is now skipped; c closed too but was already applied to: history stays
        later = [job(id="a", url="https://x.com/a", title="Web Developer", active=False),
                 job(id="b", url="https://x.com/b", title="Software Engineer II"),
                 job(id="c", url="https://x.com/c", title="Data Engineer", active=False)]
        _, _, skipped = jf.update(later, {**self.profile, "skip_titles": "ii"}, queue, NOW)
        self.assertEqual(skipped, 2)
        self.assertEqual([(r["status"], r["note"]) for r in queue],
                         [("skipped", "closed"), ("skipped", "title has 'ii'"), ("applied", "")])

    def test_same_company_and_title_is_one_job(self):
        ## Listed twice, once per city: applied to once
        listings = [job(id="a", url="https://x.com/a", locations=["Boston, MA"]),
                    job(id="b", url="https://x.com/b", company_name="ACME", title="Software Engineer - New Grad",
                        locations=["Miami, FL"]),
                    job(id="c", url="https://x.com/c", title="Data Engineer")]
        new, left_out, _ = jf.update(listings, self.profile, [], NOW)
        self.assertEqual([r["id"] for r in new], ["a", "c"])
        self.assertEqual(left_out["duplicate"], 1)

    def test_a_queued_duplicate_is_skipped_not_dropped(self):
        a = jf.row(job(id="a", url="https://x.com/a"), NOW)
        b = jf.row(job(id="b", url="https://x.com/b"), NOW)
        queue = [a, b]
        _, _, skipped = jf.update([], self.profile, queue, NOW)
        self.assertEqual((skipped, a["status"], b["status"], b["note"]), (1, "new", "skipped", "duplicate of a"))

    def test_getting_older_doesnt_skip_a_queued_job(self):
        queue, _, _ = jf.update([job(id="a")], self.profile, [], NOW)
        _, _, skipped = jf.update([job(id="a")], self.profile, queue, NOW + 30 * DAY)
        self.assertEqual((skipped, queue[0]["status"]), (0, "new"))


class SalaryTest(unittest.TestCase):
    PROFILE = {"salary_default": "72000", "salary_above_mid_pct": "5"}

    def answer(self, text):
        return jf.salary_answer(text, self.PROFILE)

    def test_no_range_is_the_default(self):
        self.assertEqual(self.answer("Great team, free snacks."), (72000, "year"))
        self.assertEqual(self.answer(""), (72000, "year"))

    def test_a_little_above_the_midpoint(self):
        ## Midpoint 122,000, +5% = 128,100, rounded to 128,000
        self.assertEqual(self.answer("The base pay range is $103,000 - $141,000 per year."), (128000, "year"))
        self.assertEqual(self.answer("Salary: $103K-$141K/yr"), (128000, "year"))
        self.assertEqual(self.answer("$90,000 to $110,000 USD"), (105000, "year"))
        self.assertEqual(self.answer("pay: $100,000\u2013$120,000"), (116000, "year"))

    def test_never_above_the_top(self):
        self.assertEqual(self.answer("$100,000 - $101,000"), (101000, "year"))
        self.assertEqual(self.answer("$120,000 - $120,000"), (120000, "year"))

    def test_hourly(self):
        ## Midpoint 45, +5% = 47.25, to the nearest 0.50
        self.assertEqual(self.answer("$40.00 - $50.00 per hour"), (47.0, "hour"))

    def test_not_a_salary(self):
        ## A funding round or a small dollar figure isn't a pay range
        self.assertEqual(self.answer("We raised $5M - $10M in funding"), (72000, "year"))
        self.assertEqual(self.answer("A $1,000 - $2,000 learning budget"), (72000, "year"))


if __name__ == "__main__":
    unittest.main()
