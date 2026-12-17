"""
Favored places (job_finder.favored, weighted_fit), the extra GitHub list, and local employers' own job boards
(job_boards.py). Made-up companies, places and boards; no network.

    python -m unittest tests.test_job_boards -v     (from src/loop)
"""
import sys
import tempfile
import unittest
from pathlib import Path

LOOP = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(LOOP)]
import job_boards as jb  # noqa: E402
import job_finder as jf  # noqa: E402
import job_fit  # noqa: E402

NOW = 1_800_000_000.0
DAY = 86400
PROFILE = {"categories": "Software; AI/ML/Data", "skip_titles": "senior; staff", "locations": "remote; IL",
           "posted_within_days": "14", "favor_locations": "Springfield, IL; Shelbyville", "favor_posted_within_days": "45",
           "favor_bonus": "2", "min_fit": "7"}


def job(**kw):
    base = dict(id="j1", active=True, is_visible=True, category="Software", company_name="Palmtree Labs",
                title="Software Engineer", locations=["Springfield, IL"], date_posted=NOW - 2 * DAY,
                url="https://boards.greenhouse.io/palmtree/jobs/1", sponsorship="Other", degrees=[])
    base.update(kw)
    return base


class Favored(unittest.TestCase):
    def test_a_favored_place_matches_any_of_a_jobs_locations(self):
        self.assertTrue(jf.favored(["Capital City, NY", "Springfield, IL"], PROFILE))
        self.assertTrue(jf.favored("Remote in USA; Shelbyville", PROFILE))
        self.assertFalse(jf.favored(["Springfield, MO"], PROFILE))   ## "Springfield, IL" names the state
        self.assertFalse(jf.favored(["Springfield, IL"], {}))
        self.assertFalse(jf.favored(["Shelbyvilleton, OH"], PROFILE))   ## A whole name, not the start of another

    def test_a_favored_place_passes_the_location_filter_and_may_be_older(self):
        self.assertIsNone(jf.why_not(job(), PROFILE, NOW))                     ## IL isn't in locations
        self.assertIsNone(jf.why_not(job(date_posted=NOW - 30 * DAY), PROFILE, NOW))
        self.assertEqual(jf.why_not(job(date_posted=NOW - 50 * DAY), PROFILE, NOW), "too old")
        self.assertEqual(jf.why_not(job(locations=["Ogdenville, IL"], date_posted=NOW - 30 * DAY), PROFILE, NOW), "too old")
        self.assertEqual(jf.why_not(job(locations=["Capital City, NY"]), PROFILE, NOW), "location")

    def test_the_bonus_counts_toward_rank_and_min_fit_but_not_the_hard_lines(self):
        self.assertEqual(jf.weighted_fit({"fit": "6", "locations": "Shelbyville"}, PROFILE), 8)
        self.assertEqual(jf.weighted_fit({"fit": "6", "locations": "Ogdenville, IL"}, PROFILE), 6)
        self.assertEqual(jf.weighted_fit({"fit": "", "locations": "Shelbyville"}, PROFILE), 0)   ## Not rated yet
        rating = {"fit": 5, "years_required": 0, "clearance": "none", "required": [], "coding": "most", "duties": []}
        self.assertEqual(job_fit.decide(rating, PROFILE, "Shelbyville")[0], "ready")
        self.assertEqual(job_fit.decide(rating, PROFILE, "Ogdenville, IL")[0], "low fit")
        self.assertEqual(job_fit.decide({**rating, "years_required": 5}, PROFILE, "Shelbyville")[0], "skipped")


class MoreLists(unittest.TestCase):
    def test_another_lists_categories_become_simplifys(self):
        self.assertEqual(jf.same_categories({"category": "Software Engineering", "title": "x"})["category"], "Software")
        self.assertEqual(jf.same_categories({"category": None, "title": "Machine Learning Engineer"})["category"], "AI/ML/Data")
        self.assertEqual(jf.same_categories({"category": None, "title": "Backend Developer"})["category"], "Software")
        self.assertEqual(jf.same_categories({"category": None, "title": "Accountant"})["category"], "")

    def test_a_job_on_two_lists_is_kept_once_first_lists_copy(self):
        a, b, c = job(id="1", url="u1"), job(id="1", url="u2", title="copy"), job(id="2", url="u1", title="copy")
        self.assertEqual(jf.first_of_each([a, b, c, job(id="3", url="u3")]), [a, job(id="3", url="u3")])


class Discover(unittest.TestCase):
    def test_a_posting_link_names_its_board(self):
        self.assertEqual(jb.board_of("https://job-boards.greenhouse.io/palmtree/jobs/123"), "greenhouse:palmtree")
        self.assertEqual(jb.board_of("https://boards.greenhouse.io/embed/job_app?for=palmtree&token=1"), "greenhouse:palmtree")
        self.assertEqual(jb.board_of("https://jobs.lever.co/palm-tree/abc"), "lever:palm-tree")
        self.assertEqual(jb.board_of("https://jobs.ashbyhq.com/palmtree/abc/application"), "ashby:palmtree")
        self.assertEqual(jb.board_of("https://palmtree.wd5.myworkdayjobs.com/en-US/Careers/job/Springfield/SWE_R1"),
                         "workday:https://palmtree.wd5.myworkdayjobs.com/Careers")
        self.assertIsNone(jb.board_of("https://palmtree.example.com/careers/1"))

    def test_companies_with_a_posting_in_a_favored_place_closed_or_not(self):
        listings = [job(company_name="Near", url="https://jobs.lever.co/near/1", active=False),
                    job(company_name="Far", url="https://jobs.lever.co/far/1", locations=["Capital City, NY"]),
                    job(company_name="Own Site", url="https://example.com/1")]
        self.assertEqual(jb.discover(listings, PROFILE), {"lever:near": "Near"})

    def test_new_boards_are_added_and_hand_edits_kept(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "boards.txt"
            self.assertEqual(jb.add_boards({"lever:near": "Near", "ashby:off": "Off"}, path), 2)
            path.write_text(path.read_text(encoding="utf-8").replace("ashby:off", "# ashby:off"), encoding="utf-8")
            self.assertEqual(jb.add_boards({"lever:near": "Near", "ashby:off": "Off", "greenhouse:new": "New"}, path), 1)
            self.assertEqual(jb.read_boards(path), [("lever:near", "Near"), ("greenhouse:new", "New")])


class Boards(unittest.TestCase):
    def fake(self, routes):
        calls = []

        def get(url, body=None):
            calls.append((url, body))
            for key, value in routes:
                if key in url and (not callable(value)):
                    return value
                if key in url:
                    return value(body)
            raise OSError(url)
        return get, calls

    def test_greenhouse_lever_and_ashby_jobs_in_favored_places(self):
        get, _ = self.fake([
            ("greenhouse.io/v1/boards/gh/jobs", {"jobs": [
                {"id": 1, "title": "Software Engineer", "location": {"name": "Springfield, IL"},
                 "absolute_url": "https://gh/1", "first_published": "2026-12-01T00:00:00Z"},
                {"id": 2, "title": "Software Engineer", "location": {"name": "Capital City, NY"}, "absolute_url": "u"}]}),
            ("lever.co/v0/postings/lv", [{"id": "a", "text": "Data Engineer", "hostedUrl": "https://lv/a", "createdAt": 1_700_000_000_000,
                                          "categories": {"location": "Shelbyville", "allLocations": ["Shelbyville", "Remote"]}}]),
            ("ashbyhq.com/posting-api/job-board/ab", {"jobs": [
                {"id": "x", "title": "ML Engineer", "location": "Remote", "secondaryLocations": [{"location": "Shelbyville"}],
                 "jobUrl": "https://ab/x", "publishedAt": "2026-12-02T00:00:00Z"},
                {"id": "y", "title": "ML Engineer", "location": "Shelbyville", "isListed": False, "jobUrl": "u"}]})])
        jobs = jb.fetch([("greenhouse:gh", "GH Co"), ("lever:lv", "LV Co"), ("ashby:ab", "AB Co")], PROFILE, get, NOW)
        self.assertEqual([(j["company_name"], j["url"]) for j in jobs],
                         [("GH Co", "https://gh/1"), ("LV Co", "https://lv/a"), ("AB Co", "https://ab/x")])
        self.assertEqual(jobs[1]["date_posted"], 1_700_000_000)
        self.assertEqual(jobs[2]["category"], "AI/ML/Data")
        self.assertEqual(len({j["id"] for j in jobs}), 3)
        self.assertIsNone(jf.why_not(jobs[0], PROFILE, jobs[0]["date_posted"] + DAY))   ## Same shape as the list's

    def test_workday_filters_to_favored_places_and_reads_only_titles_that_pass(self):
        site = "https://palmtree.wd5.myworkdayjobs.com/Careers"
        facets = [{"facetParameter": "locationMainGroup", "values": [
            {"facetParameter": "locations", "values": [{"descriptor": "Springfield, IL (IL1)", "id": "spr"},
                                                       {"descriptor": "Capital City, NY", "id": "cap"}]}]}]

        def search(body):
            if body["limit"] == 1:
                return {"total": 50, "facets": facets, "jobPostings": []}
            self.assertEqual(body["appliedFacets"], {"locations": ["spr"]})
            return {"total": 3, "jobPostings": [
                {"title": "Software Engineer", "externalPath": "/job/Springfield/Software-Engineer_R1", "postedOn": "Posted 3 Days Ago"},
                {"title": "Senior Software Engineer", "externalPath": "/job/Springfield/Senior_R2"},
                {"title": "Accountant", "externalPath": "/job/Springfield/Accountant_R3"}]}
        get, calls = self.fake([("/jobs", search), ("/job/Springfield/Software-Engineer_R1", {"jobPostingInfo": {
            "location": "Springfield, IL (IL1)", "additionalLocations": ["Capital City, NY"], "jobReqId": "R1",
            "externalUrl": "https://palmtree.wd5.myworkdayjobs.com/Careers/job/Springfield/Software-Engineer_R1"}})])
        jobs = jb.workday(site, "Palmtree", get, PROFILE, NOW, pause=lambda s: None)
        self.assertEqual([(j["title"], j["locations"]) for j in jobs],
                         [("Software Engineer", ["Springfield, IL (IL1)", "Capital City, NY"])])
        self.assertEqual(jobs[0]["date_posted"], NOW - 3 * DAY)
        self.assertEqual(len([c for c in calls if "/job/" in c[0]]), 1)   ## The senior job and the accountant weren't opened
        self.assertTrue(all(c[0].startswith("https://palmtree.wd5.myworkdayjobs.com/wday/cxs/palmtree/Careers") for c in calls))

    def test_a_workday_site_without_a_favored_place_is_one_request(self):
        get, calls = self.fake([("/jobs", {"total": 5, "facets": [{"facetParameter": "locations", "values": [
            {"descriptor": "Capital City, NY", "id": "cap"}]}]})])
        self.assertEqual(jb.workday("https://palmtree.wd1.myworkdayjobs.com/Jobs", "P", get, PROFILE, NOW, pause=lambda s: None), [])
        self.assertEqual(len(calls), 1)

    def test_a_board_that_fails_is_reported_and_the_rest_still_read(self):
        get, _ = self.fake([("lever.co/v0/postings/ok", [])])
        said = []
        self.assertEqual(jb.fetch([("lever:gone", "Gone"), ("lever:ok", "OK")], PROFILE, get, NOW, log=said.append), [])
        self.assertEqual(said, ["  Gone: board not read (OSError)"])


if __name__ == "__main__":
    unittest.main()
