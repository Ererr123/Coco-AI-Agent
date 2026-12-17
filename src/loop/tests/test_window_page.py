"""Coco's window page (ui/index.html) in headless Chromium, with a stand-in for window.pywebview.api."""
import sys
import unittest
from pathlib import Path

LOOP = Path(__file__).resolve().parent.parent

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
                     {"type": "tool", "name": "read_file"}, {"type": "tool_done", "name": "read_file", "ok": True, "ms": 5},
                     {"type": "text", "text": "Use **`x`** here."}, {"type": "reply_end", "text": "", "streamed": True})
        bubble = self.page.locator(".msg.coco .bubble").last
        self.assertEqual(bubble.inner_text(), "Reading it. Use x here.")
        self.assertEqual(bubble.locator("b code").inner_text(), "x")
        self.assertEqual(self.page.locator(".tool.ok").inner_text(), "read file")

    def test_markup_in_a_reply_is_text_not_html(self):
        self.receive({"type": "reply_start"},
                     {"type": "text", "text": '<img src=x onerror="window.pwned=1"><script>window.pwned=2</script>'},
                     {"type": "reply_end", "text": "", "streamed": True})
        self.assertIsNone(self.page.evaluate("window.pwned"))
        self.assertIn("<img src=x", self.page.locator(".msg.coco .bubble").last.inner_text())

    def test_typing_sends_and_shows_your_message(self):
        self.page.fill("#input", "hello <b>there</b>")
        self.page.press("#input", "Enter")
        self.assertEqual(self.calls("send"), [["send", "hello <b>there</b>", []]])
        self.assertEqual(self.page.locator(".msg.you .bubble").last.inner_text(), "hello <b>there</b>")

    def test_attaching_from_the_menu_then_sending(self):
        self.page.click("#plus")
        self.page.click("[data-pick=files]")
        self.page.click("#plus")
        self.page.click("[data-pick=screen]")
        self.page.click("#plus")
        self.page.click("[data-pick=screen]")      ## Your screen once is enough
        self.assertEqual(self.page.locator("#attachments .att .nm").all_inner_texts(), ["notes.py", "Your screen"])
        self.page.locator("#attachments .att .x").last.click()
        self.assertEqual(self.calls("remove_attachment"), [["remove_attachment", "s1"]])
        self.page.fill("#input", "what does this do?")
        self.page.press("#input", "Enter")
        self.assertEqual(self.calls("send"), [["send", "what does this do?", ["f1"]]])
        self.assertEqual(self.page.locator(".msg.you .files .att .nm").all_inner_texts(), ["notes.py"])
        self.assertEqual(self.page.locator("#attachments .att").count(), 0)

    def test_files_alone_send_and_a_typed_y_with_files_is_a_message(self):
        self.receive({"type": "approval", "id": "a1", "kind": "edit x.py", "details": "Replace:\na\n\nWith:\nb"})
        self.page.click("#plus")
        self.page.click("[data-pick=files]")
        self.page.fill("#input", "y")
        self.page.press("#input", "Enter")
        self.assertEqual(self.calls("answer"), [])
        self.page.click("#plus")
        self.page.click("[data-pick=files]")
        self.page.click("#send")
        self.assertEqual(self.calls("send"), [["send", "y", ["f1"]], ["send", "", ["f1"]]])
        self.assertEqual(self.page.locator(".msg.you").last.locator(".bubble").count(), 0)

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
        self.page.click(".tab[data-id=memory]")
        self.page.wait_for_selector(".mem")
        self.assertIn("Palmtree", self.page.locator(".mem").inner_text())
        self.receive({"type": "state", "state": "tool", "detail": "look at screen"})
        self.assertEqual(self.page.locator("#statusText").inner_text(), "Using look at screen")

    def test_answered_approval_does_not_swallow_next_yes_and_clear_dot(self):
        self.receive({"type": "approval", "id": "a3", "kind": "edit x.py", "details": "Replace:\na\n\nWith:\nb"})
        self.page.click(".approve .btn.primary")
        self.page.fill("#input", "yes")
        self.page.press("#input", "Enter")
        self.assertEqual(self.calls("send"), [["send", "yes", []]])
        self.receive({"type": "approval_done", "id": "a3", "yes": True})
        self.assertEqual(self.page.locator(".approve .verdict.yes").inner_text(), "Approved")
        before = self.page.locator(".msg.you").count()
        self.page.fill("#input", "clear.")
        self.page.press("#input", "Enter")
        self.assertEqual(self.page.locator(".msg.you").count(), before)


if __name__ == "__main__":
    unittest.main()
