"""
The fit check benchmark (evals/fit_bench.py): picking the jobs, reading the user's answers, the agreement
math. Made-up jobs; no model, no network.

    python -m unittest tests.test_fit_bench -v     (from src/loop)
"""
import sys
import unittest
from pathlib import Path

LOOP = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(LOOP), str(LOOP / "evals")]
import fit_bench as fb  # noqa: E402


def job(i, status, resume="swe", title="Software Engineer", note=""):
    return {"id": f"j{i:03}", "status": status, "resume": resume, "title": title, "company": f"Palmtree Co {i}",
            "note": note or ("needs an active clearance. 4/10" if status == "skipped" else f"8/10, most coding."),
            "locations": "Remote in USA", "ats": "greenhouse"}


def queue():
    rows = [job(i, "ready", "ai" if i % 3 == 0 else "swe") for i in range(20)]
    rows += [job(100 + i, "low fit", "ai" if i % 2 else "swe", title="Data Analyst", note="5/10, some coding.")
             for i in range(20)]
    ## Rated "some coding" but the title is plainly a coding job: the dev-title cases
    rows += [job(200 + i, "low fit", title="Junior Full Stack Developer", note="6/10, some coding.") for i in range(4)]
    rows += [job(300 + i, "skipped") for i in range(8)]
    rows += [job(400 + i, "skipped", note="duplicate of j001") for i in range(5)]
    return rows


class PickTest(unittest.TestCase):
    def test_counts_strata_and_dev_title_cases(self):
        picks = fb.pick(queue(), lambda r: True)
        self.assertEqual(len(picks), 30)
        by = {p["stratum"]: 0 for p in picks}
        for p in picks:
            by[p["stratum"]] += 1
        self.assertEqual(by, {"ready": 11, "low fit": 13, "skipped": 6})
        self.assertEqual(sum(p["dev_title"] for p in picks), 4)          ## All of them
        self.assertEqual([p["n"] for p in picks], list(range(1, 31)))

    def test_only_hard_line_skips_and_described_jobs(self):
        rows = {r["id"]: r for r in queue()}
        picks = fb.pick(queue(), lambda r: r["id"] != "j005")
        ids = {p["id"] for p in picks}
        self.assertNotIn("j005", ids)
        self.assertFalse(any(rows[i]["note"].startswith("duplicate") for i in ids))

    def test_both_resumes_in_a_stratum(self):
        rows = {r["id"]: r for r in queue()}
        ready = [rows[p["id"]]["resume"] for p in fb.pick(queue(), lambda r: True) if p["stratum"] == "ready"]
        self.assertGreaterEqual(min(ready.count("ai"), ready.count("swe")), 4)

    def test_same_seed_same_picks(self):
        self.assertEqual(fb.pick(queue(), lambda r: True), fb.pick(queue(), lambda r: True))
        self.assertNotEqual(fb.pick(queue(), lambda r: True), fb.pick(queue(), lambda r: True, seed=7))


class LabelTest(unittest.TestCase):
    def test_formats(self):
        self.assertEqual(fb.parse_labels("1 y, 2 n, 3: apply, 4 no\n5) yes 6=skip"),
                         {1: True, 2: False, 3: True, 4: False, 5: True, 6: False})

    def test_mistakes_are_errors_not_no(self):
        with self.assertRaises(ValueError):
            fb.parse_labels("1 maybe")
        with self.assertRaises(ValueError):
            fb.parse_labels("31 y")


class AgreementTest(unittest.TestCase):
    def test_counts(self):
        truth = {1: True, 2: True, 3: False, 4: False, 5: True}
        pred = {1: True, 2: False, 3: True, 4: False, 6: True}   ## 6 unlabeled: ignored
        a = fb.agreement(pred, truth)
        self.assertEqual((a["n"], a["agree"], a["tp"], a["tn"], a["fp"], a["fn"]), (4, 2, 1, 1, 1, 1))
        self.assertEqual(a["rate"], 0.5)
        self.assertEqual(a["disagree"], [2, 3])

    def test_table_reads(self):
        text = fb.confusion(fb.agreement({1: True, 2: False}, {1: True, 2: True}), "Coco")
        self.assertIn("agrees on 1/2 (50%)", text)


class SheetTest(unittest.TestCase):
    def test_lines_have_no_scores(self):
        rows = {r["id"]: r for r in queue()}
        picks = fb.pick(queue(), lambda r: True)
        text = fb.sheet(picks, rows, {picks[0]["id"]: "Builds web apps."})
        self.assertIn("1. **Palmtree Co", text)
        self.assertIn("Builds web apps.", text)
        self.assertNotIn("/10", text)
        self.assertEqual(text.count("apply / no: ___"), 30)


if __name__ == "__main__":
    unittest.main()
