"""
The Chrome extension's filler (extension/content.js) on test forms modelled on real Greenhouse, Lever and Ashby
pages (tests/job_forms/), with the real answer logic (job_answers.py) in place of the server. Headless Chromium,
local files only; a stub stands in for Chrome's extension messaging.

    python -m unittest tests.test_extension_fill -v     (from src/loop)
"""
import base64
import sys
import unittest
from pathlib import Path

LOOP = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(LOOP)]
import job_answers as ja  # noqa: E402
from tests.test_job_answers import PROFILE  # noqa: E402

try:
    from playwright.sync_api import sync_playwright
except ImportError:  ## Voice-only installs don't have it
    sync_playwright = None

FORMS = LOOP / "tests" / "job_forms"
CONTENT = LOOP / "extension" / "content.js"
RESUME = {"name": "swe.pdf", "type": "application/pdf", "data": base64.b64encode(b"%PDF-1.4 test").decode()}

## Chrome's extension messaging, recorded: "auto" says the tab wasn't opened by Coco, "submitted" is logged
STUB = """
window.__sent = [];
window.chrome = { runtime: { sendMessage: (msg, cb) => {
  window.__sent.push(msg);
  const r = msg.type === "auto" ? {ok: true, data: {auto: false}}
          : msg.type === "submitted" ? {ok: true, data: {logged: true, remembered: []}} : {ok: false, error: "stub"};
  setTimeout(() => cb(r), 0);
}}};
"""


@unittest.skipIf(sync_playwright is None, "playwright isn't installed")
class Fill(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()

    def open(self, form):
        page = self.browser.new_page()
        page.add_init_script(STUB)
        page.goto((FORMS / form).as_uri())
        page.add_script_tag(path=str(CONTENT))
        page.wait_for_selector("#coco-panel-host", state="attached", timeout=10000)
        self.addCleanup(page.close)
        return page

    def fill(self, page):
        fields = page.evaluate("window.__coco.collect()")
        answers = ja.answer_form(fields, PROFILE, "", saved={})
        out = page.evaluate("r => window.__coco.fill(r).then(o => ({filled: o.filled, left: o.left.map(x => x.label)}))",
                            {"answers": answers, "resume": RESUME, "job": None})
        return fields, out

    def val(self, page, selector):
        return page.eval_on_selector(selector, "e => e.value")

    def files(self, page, selector):
        return page.eval_on_selector(selector, "e => [...e.files].map(f => f.name)")

    def test_greenhouse(self):
        page = self.open("greenhouse.html")
        fields, out = self.fill(page)
        self.assertEqual(self.val(page, "#first_name"), "Palmtree")
        self.assertEqual(self.val(page, "#email"), "palmtree@example.com")
        self.assertEqual(page.eval_on_selector("#country", "e => e.dataset.picked"), "United States")
        self.assertEqual(page.eval_on_selector("#q1", "e => e.dataset.picked"), "No")       ## Worked here before
        self.assertEqual(page.eval_on_selector("#q4", "e => e.dataset.picked"), "No")       ## Sponsorship
        self.assertEqual(self.val(page, "#q2"), "https://linkedin.com/in/palmtree")
        self.assertEqual(self.val(page, "#q5"), "$72,000")
        self.assertEqual(self.files(page, "#resume"), ["swe.pdf"])
        self.assertEqual(self.files(page, "#cover_letter"), [])
        ## Left for you: the question the profile doesn't answer, and the statement you agree to
        self.assertTrue(any("drug test" in l for l in out["left"]), out["left"])
        self.assertIn("I Acknowledge", out["left"])
        self.assertFalse(page.is_checked("#q6"))
        ## And it never submitted
        self.assertEqual(page.evaluate("window.__submits"), 0)

    def test_greenhouse_you_submit_then_it_logs(self):
        page = self.open("greenhouse.html")
        self.fill(page)
        ## You answer what was left and submit
        page.fill("#q3", "Ye")
        page.click("text=Yes")
        page.check("#q6")
        page.click("button[type=submit]")
        page.wait_for_function("window.__sent.some(m => m.type === 'submitted')", timeout=10000)
        sent = page.evaluate("window.__sent.find(m => m.type === 'submitted')")
        labels = [t["label"] for t in sent["typed"]]
        self.assertTrue(any("drug test" in l for l in labels))      ## Your new answer, saved for next time
        self.assertNotIn("I Acknowledge", labels)                    ## Never the statement you agreed to
        self.assertEqual(page.evaluate("window.__submits"), 1)       ## Your one click

    def test_a_submit_that_doesnt_go_through_isnt_logged(self):
        page = self.open("greenhouse.html")
        self.fill(page)
        page.evaluate("window.__invalid = true")
        page.click("button[type=submit]")
        page.wait_for_timeout(1500)
        self.assertFalse(page.evaluate("window.__sent.some(m => m.type === 'submitted')"))

    def test_lever(self):
        page = self.open("lever.html")
        fields, out = self.fill(page)
        labels = {f["label"] for f in fields}
        self.assertIn("Gender", labels)                              ## Not "Gender Select ... Male Female ..."
        self.assertEqual(self.val(page, "input[name=name]"), "Palmtree Example")
        self.assertEqual(self.val(page, "input[name=location]"), "Gainesville, FL")
        self.assertTrue(page.is_checked("input[name='cards[c1][field4]'][value=Yes]"))
        self.assertFalse(page.is_checked("input[name='cards[c1][field4]'][value=No]"))
        self.assertEqual(page.eval_on_selector("select[name='cards[c1][field3]']", "e => e.selectedOptions[0].text"),
                         "June 7, 2027")
        self.assertEqual(page.eval_on_selector("select[name='eeo[gender]']", "e => e.selectedOptions[0].text"),
                         "Decline to self-identify")
        self.assertEqual(self.files(page, "input[name=resume]"), ["swe.pdf"])
        self.assertEqual(self.val(page, "textarea"), "")             ## Free text: never written for you
        self.assertTrue(any("project you are proud of" in l for l in out["left"]))
        self.assertEqual(page.evaluate("window.__submits"), 0)

    def test_ashby(self):
        page = self.open("ashby.html")
        self.fill(page)
        self.assertEqual(self.val(page, "#_systemfield_name"), "Palmtree Example")
        self.assertEqual(self.files(page, "#_systemfield_resume"), ["swe.pdf"])
        self.assertEqual(self.files(page, "#autofill"), [])          ## Ashby's "autofill from resume" box: left alone
        self.assertTrue(page.is_checked("#s1"))                      ## Sponsorship: No
        self.assertEqual(self.val(page, "#hear"), "Career fair")
        self.assertEqual(page.evaluate("window.__submits"), 0)

    def test_it_doesnt_overwrite_what_you_typed(self):
        page = self.open("ashby.html")
        page.fill("#hear", "A friend")
        self.fill(page)
        self.assertEqual(self.val(page, "#hear"), "A friend")

    def test_unnamed_attestation_checkbox_stays_checkbox_and_unchecked(self):
        page = self.open("greenhouse.html")
        page.evaluate("""() => {
            const cb = document.createElement('input');
            cb.type = 'checkbox'; cb.id = 'unnamed_cert';
            const lbl = document.createElement('label');
            lbl.htmlFor = 'unnamed_cert'; lbl.textContent = 'I certify everything is true';
            document.querySelector('form').append(cb, lbl);
        }""")
        fields, out = self.fill(page)
        unnamed = next(f for f in fields if "I certify everything is true" in f["label"])
        self.assertEqual(unnamed["kind"], "checkbox")
        self.assertIn("I certify everything is true", out["left"])
        self.assertFalse(page.is_checked("#unnamed_cert"))

    def test_thank_you_in_intro_does_not_log_failed_submit(self):
        page = self.open("greenhouse.html")
        page.evaluate("""() => {
            const p = document.createElement('p');
            p.textContent = 'Thank you for your interest in joining Acme!';
            document.body.prepend(p);
            window.__invalid = true;
        }""")
        self.fill(page)
        page.click("button[type=submit]")
        page.wait_for_timeout(1200)
        self.assertFalse(page.evaluate("window.__sent.some(m => m.type === 'submitted')"))


if __name__ == "__main__":
    unittest.main()
