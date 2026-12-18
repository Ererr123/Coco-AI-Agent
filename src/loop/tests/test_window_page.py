"""Coco's window page (ui/index.html) in headless Chromium, with a stand-in for window.pywebview.api."""
import json
import sys
import unittest
from pathlib import Path

LOOP = Path(__file__).resolve().parent.parent

## Made-up jobs for the Jobs panel
JOBS = {
    "status": {"today": 1, "cap": 10, "ready": 2}, "wait": None, "auto": True, "connected": True, "key": "k", "extension": "ext",
    "needs": [{"id": "n1", "company": "Shelbyville Co", "title": "Platform Engineer", "fit": 8, "ats": "greenhouse", "resume": "swe",
               "locations": "Remote", "url": "", "note": "questions only you can answer", "favored": False}],
    "questions": {"n1": {"company": "Shelbyville Co", "questions": [{"label": "Willing to relocate?", "options": ["Yes", "No"]}]}},
    "fill": [{"id": "f1", "company": "Springfield Nuclear", "title": "Software Engineer", "fit": 9, "ats": "greenhouse", "resume": "swe",
              "locations": "Springfield, IL", "url": "", "note": "", "favored": True}],
    "yourself": [{"id": "y1", "company": "Big Co", "title": "Data Engineer", "fit": 7, "ats": "workday", "resume": "swe",
                  "locations": "Remote", "url": "", "note": "", "favored": False}],
    "applied": [{"key": "a1", "company": "Acme", "title": "Engineer", "stage": "interview", "applied": "2026-12-01",
                 "updated": "2026-12-04", "source": "email", "quiet": False, "events": []},
                {"key": "a2", "company": "Globex", "title": "Developer", "stage": "rejected", "applied": "2026-12-01",
                 "updated": "2026-12-03", "source": "Coco", "quiet": False, "events": []}],
    "stages": ["applied", "assessment", "interview", "offer", "rejected", "withdrawn"], "email": {"checking": False, "last": ""},
}

FAKE_API = """
window.calls = [];
window.pywebview = { api: new Proxy({}, { get: (_, name) => (...args) => {
  window.calls.push([name, ...args]);
  if (name === "hello") return Promise.resolve({ voice: { voice: true, can_listen: true, listening: false, muted: false }, problems: [] });
  if (name === "pick_files") return Promise.resolve([{ id: "f1", name: "notes.py", kind: "text", size: 2048, error: "" }]);
  if (name === "add_data") return Promise.resolve({ id: "d" + window.calls.length, name: args[0], kind: "image", size: 9, error: "",
                                                     thumb: "data:image/jpeg;base64,AAAA" });
  if (name === "add_screen") return Promise.resolve({ id: "s1", name: "Your screen", kind: "screen", size: 0, error: "" });
  if (name === "memory") return Promise.resolve({ sections: [{ name: "Facts", items: ["The user's name is Palmtree"] }] });
  if (name === "jobs") return Promise.resolve(window.JOBS || { error: "no job data" });
  if (name === "set_muted") return Promise.resolve({ voice: true, can_listen: true, listening: false, muted: !!args[0] });
  if (name === "set_listening") return Promise.resolve({ voice: true, can_listen: true, listening: !!args[0], muted: false });
  return Promise.resolve(true);
} }) };
window.addEventListener("DOMContentLoaded", () => window.dispatchEvent(new Event("pywebviewready")));
"""

try:
    from playwright.sync_api import sync_playwright
except ImportError:   ## pragma: no cover
    sync_playwright = None


@unittest.skipIf(sync_playwright is None, "playwright not installed")
class Page(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()

    def setUp(self):
        self.page = self.browser.new_page()
        self.errors = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.add_init_script(FAKE_API)
        self.page.goto((LOOP / "ui" / "index.html").as_uri())
        self.page.wait_for_function("window.calls.some(c => c[0] === 'hello')")

    def tearDown(self):
        self.page.close()
        self.assertEqual(self.errors, [])

    def receive(self, *events):
        self.page.evaluate("evs => coco.receive(evs)", list(events))

    def calls(self, name):
        return self.page.evaluate("n => window.calls.filter(c => c[0] === n)", name)

    def test_a_reply_streams_in_with_its_tools(self):
        self.receive({"type": "reply_start"}, {"type": "text", "text": "Reading it. "},
                     {"type": "tool", "name": "read_file"})
        self.assertEqual(self.page.locator(".turn.busy .live").inner_text(), "Using read file")
        self.receive({"type": "tool_done", "name": "read_file", "ok": True, "ms": 5},
                     {"type": "text", "text": "Use **`x`** here."}, {"type": "reply_end", "text": "", "streamed": True})
        text = self.page.locator(".turn .text").last
        self.assertEqual(text.inner_text(), "Reading it. Use x here.")
        self.assertEqual(text.locator("b code").inner_text(), "x")
        self.assertEqual(self.page.locator(".turn.busy").count(), 0)
        ## The steps fold into one line that opens
        steps = self.page.locator(".steps")
        self.assertEqual(steps.inner_text(), "Used read file")
        self.assertFalse(self.page.locator(".todo li.done").is_visible())
        steps.click()
        self.assertTrue(self.page.locator(".todo li.done").is_visible())

    def test_markup_in_a_reply_is_text_not_html(self):
        self.receive({"type": "reply_start"},
                     {"type": "text", "text": '<img src=x onerror="window.pwned=1"><script>window.pwned=2</script>'},
                     {"type": "reply_end", "text": "", "streamed": True})
        self.receive({"type": "notice", "text": "<img src=x onerror=\"window.pwned=3\"> **Sent**"})
        self.assertIsNone(self.page.evaluate("window.pwned"))
        self.assertIn("<img src=x", self.page.locator(".turn .text").first.inner_text())
        self.assertIn("<img src=x", self.page.locator(".card .text").inner_text())

    def test_typing_sends_and_shows_your_message(self):
        self.page.fill("#input", "hello <b>there</b>")
        self.page.press("#input", "Enter")
        self.assertEqual(self.calls("send"), [["send", "hello <b>there</b>", []]])
        self.assertEqual(self.page.locator(".you .text").last.inner_text(), "hello <b>there</b>")

    def test_attaching_from_the_menu_then_sending(self):
        self.page.click("#plus")
        self.page.click("#addMenu [data-pick=files]")
        self.page.click("#screenBtn")
        self.page.click("#screenBtn")      ## Your screen once is enough
        self.assertEqual(self.page.locator("#attachments .att .nm").all_inner_texts(), ["notes.py", "Your screen"])
        self.page.locator("#attachments .att .x").last.click()
        self.assertEqual(self.calls("remove_attachment"), [["remove_attachment", "s1"]])
        self.page.fill("#input", "what does this do?")
        self.page.press("#input", "Enter")
        self.assertEqual(self.calls("send"), [["send", "what does this do?", ["f1"]]])
        self.assertEqual(self.page.locator(".you .files .att .nm").all_inner_texts(), ["notes.py"])
        self.assertEqual(self.page.locator("#attachments .att").count(), 0)

    def test_files_alone_send_and_a_typed_y_with_files_is_a_message(self):
        self.receive({"type": "approval", "id": "a1", "kind": "edit x.py", "details": "Replace:\na\n\nWith:\nb"})
        self.page.click("#plus")
        self.page.click("#addMenu [data-pick=files]")
        self.page.fill("#input", "y")
        self.page.press("#input", "Enter")
        self.assertEqual(self.calls("answer"), [])
        self.page.click("#plus")
        self.page.click("#addMenu [data-pick=files]")
        self.page.click("#send")
        self.assertEqual(self.calls("send"), [["send", "y", ["f1"]], ["send", "", ["f1"]]])
        self.assertEqual(self.page.locator(".you").last.locator(".text").count(), 0)

    def test_dropped_and_too_big_files(self):
        self.page.evaluate("""() => {
            const dt = new DataTransfer();
            dt.items.add(new File([new Uint8Array([1, 2, 3])], "beach.png", { type: "image/png" }));
            const big = new File(["x"], "huge.mov");
            Object.defineProperty(big, "size", { value: 25 * 1048576 });
            dt.items.add(big);
            document.querySelector(".messages").dispatchEvent(new DragEvent("drop", { dataTransfer: dt, bubbles: true, cancelable: true }));
        }""")
        self.page.wait_for_function("document.querySelectorAll('#attachments .att').length === 2")
        self.page.wait_for_function("!document.querySelector('#attachments .att.loading')")
        add = self.calls("add_data")
        self.assertEqual([(c[1], c[2]) for c in add], [("beach.png", "AQID")])
        self.assertEqual(self.page.locator("#attachments .att img").count(), 1)
        self.assertIn("over 20 MB", self.page.locator("#attachments .att.big").inner_text())

    def test_without_a_model_she_is_the_picture_with_a_way_to_add_one(self):
        self.assertTrue(self.page.locator("#placeholder").is_visible())
        self.assertFalse(self.page.locator("#avatar3d").is_visible())
        self.page.evaluate("coco.mouth(0.5); coco.pause(true)")   ## No model: these do nothing, and don't fail
        self.page.click("#addModel")
        self.assertEqual(self.calls("pick_avatar"), [["pick_avatar"]])

    def test_an_approval_is_a_click_or_a_typed_y(self):
        self.receive({"type": "approval", "id": "a1", "kind": "edit parse.py", "details": "Replace:\nold\n\nWith:\nnew"})
        self.assertEqual(self.page.locator(".diff .del").inner_text(), "-old")
        self.assertEqual(self.page.locator(".diff .add").inner_text(), "+new")
        self.page.click(".approve .btn.primary")
        self.assertEqual(self.calls("answer"), [["answer", "a1", True]])
        ## A typed "n" answers the newest waiting change instead of being sent as a message
        self.receive({"type": "approval", "id": "a2", "kind": "run a command", "details": "pip install x"})
        self.page.fill("#input", "n")
        self.page.press("#input", "Enter")
        self.assertEqual(self.calls("answer")[-1], ["answer", "a2", False])
        self.assertEqual(self.calls("send"), [])
        self.receive({"type": "approval_done", "id": "a2", "yes": False})
        self.assertEqual(self.page.locator(".approve .verdict.no").inner_text(), "Rejected")

    def test_memory_panel_and_states(self):
        self.page.click("[data-panel=memory]")
        self.page.wait_for_selector(".mem")
        self.assertIn("Palmtree", self.page.locator(".mem").inner_text())
        self.assertFalse(self.page.locator("#her").is_visible())   ## She stands beside the chat only
        self.receive({"type": "state", "state": "tool", "detail": "look at screen"})
        self.assertEqual(self.page.locator("#statusText").inner_text(), "Working")
        self.assertEqual(self.page.locator("#pillText").inner_text(), "Working on it")
        self.receive({"type": "state", "state": "listening", "detail": "wake"})
        self.assertEqual(self.page.locator("#statusText").inner_text(), 'Listening for "hey Coco"')
        self.assertFalse(self.page.locator("#pill").is_visible())

    def test_answered_approval_does_not_swallow_next_yes_and_clear_dot(self):
        self.receive({"type": "approval", "id": "a3", "kind": "edit x.py", "details": "Replace:\na\n\nWith:\nb"})
        self.page.click(".approve .btn.primary")
        self.page.fill("#input", "yes")
        self.page.press("#input", "Enter")
        self.assertEqual(self.calls("send"), [["send", "yes", []]])
        self.receive({"type": "approval_done", "id": "a3", "yes": True})
        self.assertEqual(self.page.locator(".approve .verdict.yes").inner_text(), "Approved")
        before = self.page.locator(".you").count()
        self.page.fill("#input", "clear.")
        self.page.press("#input", "Enter")
        self.assertEqual(self.page.locator(".you").count(), before)

    def test_send_becomes_stop_while_she_works(self):
        self.assertTrue(self.page.locator("#send").is_visible())
        self.receive({"type": "reply_start"}, {"type": "text", "text": "Let me"})
        self.assertFalse(self.page.locator("#send").is_visible())
        self.page.click("#stopBtn")
        self.assertEqual(self.calls("stop_reply"), [["stop_reply"]])
        self.receive({"type": "reply_end", "text": None, "stopped": True}, {"type": "state", "state": "idle"})
        self.assertEqual(self.page.locator(".stopped").inner_text(), "Stopped")
        self.assertEqual(self.page.locator(".turn .text").last.inner_text(), "Let me")
        self.assertTrue(self.page.locator("#send").is_visible())
        ## Talking counts as working: stop ends her voice too
        self.receive({"type": "state", "state": "speaking"})
        self.assertTrue(self.page.locator("#stopBtn").is_visible())

    def test_copy_try_again_and_read_aloud_under_a_reply(self):
        self.page.fill("#input", "what's new?")
        self.page.press("#input", "Enter")
        self.receive({"type": "reply_start"}, {"type": "text", "text": "Two **emails**."}, {"type": "reply_end", "text": "", "streamed": True})
        acts = self.page.locator(".turn .acts").last
        acts.locator("[aria-label='Read it aloud']").click()
        self.assertEqual(self.calls("read_aloud"), [["read_aloud", "Two **emails**."]])
        acts.locator("[aria-label='Try again']").click()
        self.assertEqual(self.calls("send")[-1], ["send", "what's new?", []])
        self.assertEqual(self.page.locator(".you .text").last.inner_text(), "what's new?")
        ## An error has nothing to copy or retry
        self.receive({"type": "reply_start"}, {"type": "reply_end", "text": None, "error": "boom"})
        self.assertEqual(self.page.locator(".turn .text.error").inner_text(), "Something went wrong: boom")
        self.assertEqual(self.page.locator(".turn").last.locator(".acts").count(), 0)

    def test_a_job_alert_is_a_card_and_her_pop_in_elsewhere(self):
        self.page.evaluate(f"window.JOBS = {json.dumps(JOBS)}")
        self.receive({"type": "notice", "text": "Found **2** new jobs."})
        self.assertFalse(self.page.locator("#pop").is_visible())   ## On the chat, the card is enough
        self.assertEqual(self.page.locator(".card .text b").inner_text(), "2")
        self.page.click("[data-panel=activity]")
        self.receive({"type": "notice", "text": "Sent: **Engineer** at **Acme**."})
        self.assertTrue(self.page.locator("#pop").is_visible())
        self.assertIn("Sent: Engineer at Acme.", self.page.locator("#popText").inner_text())
        self.page.click("#popYes")
        self.assertTrue(self.page.locator("#jobs").is_visible())
        self.assertFalse(self.page.locator("#pop").is_visible())
        self.assertTrue(self.page.locator("#jobsDot").is_visible())   ## Something needs you
        self.page.click("[data-panel=chat]")
        self.page.locator(".card .btn").first.click()
        self.assertTrue(self.page.locator("#jobs").is_visible())

    def test_jobs_tabs_filters_search_and_actions(self):
        self.page.evaluate(f"window.JOBS = {json.dumps(JOBS)}")
        self.page.click("[data-panel=jobs]")
        self.page.wait_for_selector(".table.applied")
        rows = lambda: self.page.locator(".table .tr:not(.head)").all_inner_texts()
        self.assertEqual(len(rows()), 2)
        self.assertIn("Interview", rows()[0])   ## What matters first
        self.page.click("[data-filter=rejected]")
        self.assertEqual(len(rows()), 1)
        self.assertIn("Globex", rows()[0])
        self.page.select_option("[data-stage=a2]", "offer")
        self.assertEqual(self.calls("set_stage"), [["set_stage", "a2", "offer"]])
        ## To apply: hers and yours together, a row opens the posting
        self.page.click("[data-tab=toapply]")
        self.assertEqual(len(rows()), 2)
        self.page.fill("#jobSearch", "springfield")
        self.assertEqual(len(rows()), 1)
        self.page.click(".tr[data-open=f1] .role")
        self.assertEqual(self.calls("open_job"), [["open_job", "f1"]])
        self.page.hover(".tr[data-open=f1]")
        self.page.click(".tr[data-open=f1] [data-skip]")
        self.assertEqual(self.calls("skip_job"), [["skip_job", "f1"]])
        self.assertEqual(len(self.calls("open_job")), 1)   ## Skip doesn't also open it
        self.page.fill("#jobSearch", "")
        self.page.click("#startApplying")
        self.assertEqual(self.calls("start_applying"), [["start_applying"]])
        ## Needs you: her questions, answered or cleared here
        self.page.click("[data-tab=needs]")
        self.page.select_option(".ask select", "No")
        self.page.click("[data-answer]")
        self.assertEqual(self.calls("answer_question"), [["answer_question", "Willing to relocate?", "No"]])
        self.page.click("[data-clear]")
        self.assertEqual(self.calls("clear_question"), [["clear_question", "Willing to relocate?"]])
        self.page.click("#checkEmail")
        self.assertEqual(self.calls("check_email"), [["check_email"]])

    def test_setup_line_only_when_the_extension_isnt_connected(self):
        self.page.evaluate(f"window.JOBS = {json.dumps({**JOBS, 'connected': False})}")
        self.page.click("[data-panel=jobs]")
        self.page.click("#setupBtn")
        self.assertIn("k", self.page.locator(".setup-steps").inner_text())
        self.page.evaluate(f"window.JOBS = {json.dumps(JOBS)}")
        self.page.click("[data-panel=chat]")
        self.page.click("[data-panel=jobs]")
        self.assertEqual(self.page.locator(".setup").count(), 0)

    def test_voice_controls_and_shrink(self):
        self.page.click("#status")
        self.assertEqual(self.calls("set_listening"), [["set_listening", True]])
        self.page.click("#muteBtn")
        self.assertEqual(self.calls("set_muted"), [["set_muted", True]])
        self.page.click("#talkBtn")
        self.page.click("#shrinkBtn")
        self.assertEqual([c[0] for c in self.page.evaluate("window.calls")][-2:], ["talk_now", "to_mascot"])
        self.receive({"type": "voice", "voice": False, "can_listen": False, "listening": False, "muted": False})
        self.assertFalse(self.page.locator("#muteBtn").is_visible())
        self.assertFalse(self.page.locator("#talkBtn").is_visible())

    def test_dark_after_sunset(self):
        self.assertIn(self.page.evaluate("document.documentElement.dataset.time"), ("day", "night"))
        for hour, want in ((13, "day"), (6, "night"), (21, "night")):
            page = self.browser.new_page()
            page.add_init_script(f"""(() => {{ const R = Date, f = "2026-06-15T{hour:02d}:00:00";
                window.Date = class extends R {{ constructor(...a) {{ super(...(a.length ? a : [f])); }} }}; }})();""")
            page.add_init_script(FAKE_API)
            page.goto((LOOP / "ui" / "index.html").as_uri())
            self.assertEqual(page.evaluate("document.documentElement.dataset.time"), want, hour)
            page.close()


if __name__ == "__main__":
    unittest.main()
