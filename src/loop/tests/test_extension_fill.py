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

    def test_a_dropdowns_hidden_twin_and_greenhouse_education_dates(self):
        page = self.open("greenhouse.html")
        page.evaluate("""() => {
            const box = document.createElement('div');
            box.innerHTML = '<h4>Example Co Applicant Privacy Notice</h4><input required tabindex="-1" aria-hidden="true"' +
                ' style="width:5px;height:5px" value="">' +
                '<label id="end-month--0-label" for="end-month--0">End date month</label><input id="end-month--0" type="text">';
            document.querySelector('form').appendChild(box); }""")
        labels = [f["label"] for f in page.evaluate("window.__coco.collect()")]
        self.assertFalse(any("Privacy Notice" in l for l in labels), labels)   ## Not a question of its own
        self.assertIn("Education End date month", labels)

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


## Auto-submit (2026-12-16): the server's reply is set per test (window.__reply); "next" says nothing's ready
AUTO_STUB = """
window.__sent = [];
window.chrome = { runtime: { sendMessage: (msg, cb) => {
  window.__sent.push(msg);
  const r = msg.type === "auto" ? {ok: true, data: {auto: false}}
          : msg.type === "answers" ? {ok: true, data: window.__reply}
          : msg.type === "submitted" ? {ok: true, data: {logged: true, remembered: []}}
          : msg.type === "stuck" ? {ok: true, data: {marked: true}}
          : msg.type === "next" ? {ok: true, data: {wait: "No ready jobs the extension can fill right now."}}
          : msg.type === "pending?" ? {ok: true, data: window.__pendingNote || null}
          : msg.type === "pending" || msg.type === "pending-clear" ? {ok: true, data: {}}
          : {ok: false, error: "stub"};
  setTimeout(() => cb(r), 0);
}}};
"""


@unittest.skipIf(sync_playwright is None, "playwright isn't installed")
class AutoSubmit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()

    JOB = {"id": "j1", "company": "Example Co", "title": "Software Engineer", "fit": 8, "status": "ready"}

    def reply(self, form, auto_submit=True, **profile):
        """The server's reply for this form: the real answer logic, standard statements allowed."""
        page = self.browser.new_page()
        page.add_init_script(STUB)
        page.goto((FORMS / form).as_uri())
        page.add_script_tag(path=str(CONTENT))
        page.wait_for_selector("#coco-panel-host", state="attached", timeout=10000)
        fields = page.evaluate("window.__coco.collect()")
        page.close()
        answers = ja.answer_form(fields, dict(PROFILE, attest_standard="yes", **profile), "", saved={})
        return {"answers": answers, "resume": RESUME, "job": self.JOB, "auto_submit": auto_submit}

    def open(self, form, reply, opened_by_coco=True, before=""):
        page = self.browser.new_page()
        page.add_init_script(AUTO_STUB + f"window.__reply = {__import__('json').dumps(reply)};" + before)
        page.goto((FORMS / form).as_uri() + ("#coco-auto" if opened_by_coco else ""))
        page.add_script_tag(path=str(CONTENT))
        self.addCleanup(page.close)
        return page

    def sent(self, page, kind):
        return page.evaluate(f"window.__sent.filter(m => m.type === '{kind}')")

    def test_a_complete_form_is_submitted_logged_and_the_next_job_asked_for(self):
        page = self.open("ashby.html", self.reply("ashby.html"))
        page.wait_for_function("window.__sent.some(m => m.type === 'next')", timeout=20000)
        self.assertEqual(page.evaluate("window.__submits"), 1)       ## One click on the form's own button
        self.assertEqual(len(self.sent(page, "submitted")), 1)
        self.assertEqual(self.sent(page, "stuck"), [])

    def test_a_complete_greenhouse_form_with_dropdowns_is_submitted(self):
        ## Its dropdowns show the choice beside an empty search box: the check before Submit reads them there
        page = self.open("greenhouse.html", self.reply("greenhouse.html", drug_test_ok="Yes"))
        page.wait_for_function("window.__sent.some(m => m.type === 'next' || m.type === 'stuck')", timeout=30000)
        self.assertEqual(self.sent(page, "stuck"), [])
        self.assertEqual(page.evaluate("window.__submits"), 1)

    def test_a_submit_click_that_lands_elsewhere_is_made_again_directly(self):
        ## The real click "worked" but hit something else (her own panel sat over Greenhouse's Submit button)
        lost = """const send0 = window.chrome.runtime.sendMessage;
            window.chrome.runtime.sendMessage = (msg, cb) => msg.type === "click"
                ? (window.__sent.push(msg), setTimeout(() => cb({ok: true, data: {}}), 0)) : send0(msg, cb);"""
        page = self.open("ashby.html", self.reply("ashby.html"), before=lost)
        page.wait_for_function("window.__sent.some(m => m.type === 'submitted')", timeout=30000)
        self.assertEqual(page.evaluate("window.__submits"), 1)

    def test_a_required_question_left_means_it_needs_you(self):
        page = self.open("greenhouse.html", self.reply("greenhouse.html"))    ## The drug test question
        page.wait_for_function("window.__sent.some(m => m.type === 'stuck')", timeout=20000)
        stuck = self.sent(page, "stuck")[0]
        self.assertTrue(any("drug test" in l for l in stuck["left"]), stuck)
        self.assertTrue(page.is_checked("#q6"))                       ## "I Acknowledge": allowed, so ticked
        page.wait_for_timeout(2500)
        self.assertEqual(page.evaluate("window.__submits"), 0)

    def test_never_in_a_tab_coco_didnt_open(self):
        page = self.open("ashby.html", self.reply("ashby.html"), opened_by_coco=False)
        page.wait_for_selector("#coco-panel-host", state="attached", timeout=10000)
        page.evaluate("window.__coco.run()")                          ## You pressed Fill yourself
        page.wait_for_timeout(4000)
        self.assertEqual(self.val(page, "#_systemfield_name"), "Palmtree Example")
        self.assertEqual(page.evaluate("window.__submits"), 0)

    def test_never_unless_the_profile_allows_it(self):
        page = self.open("ashby.html", self.reply("ashby.html", auto_submit=False))
        page.wait_for_function("window.__sent.some(m => m.type === 'answers')", timeout=10000)
        page.wait_for_timeout(4000)
        self.assertEqual(page.evaluate("window.__submits"), 0)

    def test_a_captcha_showing_is_left_for_you(self):
        captcha = """document.addEventListener('DOMContentLoaded', () => {
            const f = document.createElement('iframe');
            f.src = 'about:blank#https://www.google.com/recaptcha/api2/bframe';
            f.style.cssText = 'width:300px;height:400px';
            document.body.appendChild(f);
            Object.defineProperty(f, 'src', {get: () => 'https://www.google.com/recaptcha/api2/bframe?k=x'});
        });"""
        page = self.open("ashby.html", self.reply("ashby.html"), before=captcha)
        page.wait_for_function("window.__sent.some(m => m.type === 'stuck')", timeout=20000)
        self.assertIn("CAPTCHA", self.sent(page, "stuck")[0]["reason"])
        self.assertEqual(page.evaluate("window.__submits"), 0)

    def test_a_field_the_page_empties_goes_to_claude_with_a_snapshot_but_not_what_you_typed(self):
        resets = "setInterval(() => { const e = document.getElementById('_systemfield_email'); if (e) e.value = ''; }, 100);"
        page = self.open("ashby.html", self.reply("ashby.html"), before=resets)
        page.wait_for_function("window.__sent.some(m => m.type === 'stuck')", timeout=20000)
        stuck = self.sent(page, "stuck")[0]
        self.assertEqual(stuck["reason"], "required fields still empty after filling")
        field = stuck["snapshot"]["fields"][0]
        self.assertEqual((field["label"], field["kind"], field["wanted"]), ("Email", "text", "(a typed answer)"))
        self.assertIn("_systemfield_email", field["html"])
        self.assertNotIn("palmtree@example.com", __import__("json").dumps(stuck["snapshot"]))
        self.assertEqual(page.evaluate("window.__submits"), 0)

    def test_a_page_that_redraws_itself_mid_fill_is_filled_again(self):
        ## A React page whose first draw didn't match: it throws the page away (the panel and filled answers too)
        redraw = """document.addEventListener('DOMContentLoaded', () => {
            const html = document.body.innerHTML;
            const t = setInterval(() => {
                if (!window.__sent.some(m => m.type === 'answers')) return;
                clearInterval(t);
                document.body.innerHTML = html;
                const host = document.getElementById('coco-panel-host');
                if (host) host.remove();
            }, 20);
        });"""
        page = self.open("ashby.html", self.reply("ashby.html"), before=redraw)
        page.wait_for_function("window.__sent.some(m => m.type === 'next')", timeout=40000)
        self.assertEqual(len(self.sent(page, "answers")), 2)
        self.assertEqual(self.sent(page, "stuck"), [])
        self.assertEqual(len(self.sent(page, "submitted")), 1)
        self.assertTrue(page.evaluate("!!document.getElementById('coco-panel-host')"))   ## The panel came back

    def test_a_form_redrawn_under_her_panel_before_submit_is_filled_again(self):
        ## The page draws its fields again after filling and leaves her panel be: the fields she read are gone, and the
        ## new ones are empty. Filled again, not sent to you
        redraw = """document.addEventListener('DOMContentLoaded', () => {
            const html = document.body.innerHTML;
            const t = setInterval(() => {
                const msg = document.getElementById('coco-panel-host')?.shadowRoot.querySelector('#msg');
                if (!msg || !/Submitting/.test(msg.textContent)) return;
                clearInterval(t);
                document.body.innerHTML = html;
            }, 20);
        });"""
        page = self.open("ashby.html", self.reply("ashby.html"), before=redraw)
        page.wait_for_function("window.__sent.some(m => m.type === 'next' || m.type === 'stuck')", timeout=40000)
        self.assertEqual(self.sent(page, "stuck"), [])
        self.assertEqual(len(self.sent(page, "answers")), 2)
        self.assertEqual(page.evaluate("window.__submits"), 1)

    def test_an_emailed_code_after_submit_is_yours_and_the_run_goes_on_in_a_new_tab(self):
        ## 2026-12-17: Greenhouse emailed a code "to confirm you're a human". She never types it: the tab stays for you
        page = self.open("ashby.html", self.reply("ashby.html"), before="window.__humanCode = true;")
        page.wait_for_function("window.__sent.some(m => m.type === 'stuck')", timeout=30000)
        self.assertIn("code", self.sent(page, "stuck")[0]["reason"])
        page.wait_for_function("window.__sent.some(m => m.type === 'next')", timeout=10000)
        self.assertEqual([m["newTab"] for m in self.sent(page, "next")], [True])
        self.assertEqual(self.val(page, "#security-code"), "")              ## Untouched, and still on the page
        self.assertEqual(page.evaluate("window.__submits"), 1)
        ## You type the code and press Submit: logged, and this tab doesn't start a second run
        page.fill("#security-code", "AB12CD34")
        page.evaluate("window.__humanCode = false")
        page.click("button[type=submit]")
        page.wait_for_function("window.__sent.some(m => m.type === 'submitted')", timeout=15000)
        page.wait_for_timeout(4000)
        self.assertEqual(len(self.sent(page, "next")), 1)

    def test_a_job_not_on_your_list_is_filled_never_sent(self):
        page = self.open("ashby.html", dict(self.reply("ashby.html"), job=None))   ## Any link ending in #coco-auto
        page.wait_for_function("window.__sent.some(m => m.type === 'answers')", timeout=10000)
        page.wait_for_timeout(4500)
        self.assertEqual(self.val(page, "#_systemfield_name"), "Palmtree Example")
        self.assertEqual(page.evaluate("window.__submits"), 0)

    def test_fill_pressed_twice_submits_once(self):
        page = self.open("ashby.html", self.reply("ashby.html"))
        page.wait_for_selector("#coco-panel-host", state="attached", timeout=10000)
        page.evaluate("window.__coco.run(); window.__coco.run()")
        page.wait_for_function("window.__sent.some(m => m.type === 'next')", timeout=20000)
        page.wait_for_timeout(1500)
        self.assertEqual(page.evaluate("window.__submits"), 1)

    def test_a_closed_posting_is_skipped_never_filled(self):
        closed = """document.addEventListener('DOMContentLoaded', () => {
            document.body.innerHTML = '<p>The job you are looking for is no longer open.</p>' +
                '<form><input type="email" id="alert" placeholder="Email"><button type="submit">Submit</button></form>'; });"""
        page = self.open("ashby.html", self.reply("ashby.html"), before=closed)
        page.wait_for_function("window.__sent.some(m => m.type === 'closed')", timeout=15000)
        self.assertEqual(self.sent(page, "answers"), [])          ## The job-alert box is left alone
        self.assertEqual(page.evaluate("window.__submits"), 0)

    def test_a_thanks_page_after_submit_is_logged_and_the_run_goes_on(self):
        ## Submit loaded a whole new page: the old page left a note, this page confirms and logs it
        ## (The note is kept by the extension's background, per tab: the stub hands it back)
        thanks = """window.__pendingNote = {url: 'https://jobs.example.com/acme/1/apply', title: 'Acme', typed: [],
                                         auto: true, at: Date.now()};
                    document.addEventListener('DOMContentLoaded', () => {
                        document.body.innerHTML = '<h1>Thank you for applying!</h1>'; });"""
        page = self.open("ashby.html", self.reply("ashby.html"), opened_by_coco=False, before=thanks)
        page.wait_for_function("window.__sent.some(m => m.type === 'next')", timeout=20000)
        self.assertEqual([m["url"] for m in self.sent(page, "submitted")], ["https://jobs.example.com/acme/1/apply"])

    def test_the_form_again_after_submit_is_not_logged(self):
        ## A validation error that reloads the form, with "Thank you for your interest" in its intro: not sent
        again = """window.__pendingNote = {url: 'https://jobs.example.com/acme/1/apply', title: 'Acme', typed: [],
                                        auto: true, at: Date.now()};
                   document.addEventListener('DOMContentLoaded', () => {
                       document.body.insertAdjacentHTML('afterbegin', '<p>Thank you for your interest in Acme!</p>'); });"""
        page = self.open("ashby.html", self.reply("ashby.html"), opened_by_coco=False, before=again)
        page.wait_for_function("window.__sent.some(m => m.type === 'pending-clear')", timeout=15000)
        self.assertEqual(self.sent(page, "submitted"), [])

    def val(self, page, selector):
        return page.eval_on_selector(selector, "e => e.value")


if __name__ == "__main__":
    unittest.main()
