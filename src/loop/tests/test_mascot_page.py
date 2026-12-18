"""Coco's mascot page (ui/mascot.html) in headless Chromium, with a stand-in for window.pywebview.api."""
import unittest
from pathlib import Path

LOOP = Path(__file__).resolve().parent.parent

FAKE_API = """
window.calls = [];
window.pywebview = { api: new Proxy({}, { get: (_, name) => (...args) => {
  window.calls.push([name, ...args]);
  if (name === "hello") return Promise.resolve({ voice: { voice: true, can_listen: true, listening: false, muted: false } });
  if (name === "avatar") return Promise.resolve(null);
  if (name === "set_muted") return Promise.resolve({ voice: true, can_listen: true, listening: false, muted: Boolean(args[0]) });
  return Promise.resolve(true);
} }) };
window.addEventListener("DOMContentLoaded", () => window.dispatchEvent(new Event("pywebviewready")));
"""

try:
    from playwright.sync_api import sync_playwright
except ImportError:   ## pragma: no cover
    sync_playwright = None


@unittest.skipIf(sync_playwright is None, "playwright not installed")
class MascotPage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()

    def _open_page(self, extra_init="", reduced_motion=None):
        opts = {"viewport": {"width": 260, "height": 580}}
        if reduced_motion is not None:
            opts["reduced_motion"] = reduced_motion
        page = self.browser.new_page(**opts)
        page.on("pageerror", lambda e: self.errors.append(str(e)))
        if extra_init:
            page.add_init_script(extra_init)
        page.add_init_script(FAKE_API)
        page.goto((LOOP / "ui" / "mascot.html").as_uri())
        page.wait_for_function("window.calls.some(c => c[0] === 'hello')")
        return page

    def setUp(self):
        self.errors = []
        self.page = self._open_page()

    def tearDown(self):
        self.page.close()
        self.assertEqual(self.errors, [])

    def receive(self, *events):
        self.page.evaluate("evs => coco.receive(evs)", list(events))

    def calls(self, name):
        return self.page.evaluate("n => window.calls.filter(c => c[0] === n)", name)

    def test_notice_shows_plain_text_and_buttons(self):
        self.receive({"type": "notice", "text": "**3 new jobs**, 1 near **Springfield**"})
        speech = self.page.locator("#speech")
        self.assertTrue(speech.is_visible())
        text = self.page.locator("#speechText").inner_text()
        self.assertEqual(text, "3 new jobs, 1 near Springfield")
        self.assertNotIn("**", text)
        self.assertEqual(speech.locator("b").count(), 0)
        self.assertTrue(self.page.locator("#noticeShow").is_visible())
        self.assertTrue(self.page.locator("#noticeLater").is_visible())

        self.page.click("#noticeShow")
        self.assertEqual(self.calls("to_window"), [["to_window", "jobs"]])
        self.assertFalse(speech.is_visible())

        self.receive({"type": "notice", "text": "Follow up **today**"})
        self.assertTrue(speech.is_visible())
        self.page.click("#noticeLater")
        self.assertFalse(speech.is_visible())
        self.assertEqual(len(self.calls("to_window")), 1)

    def test_streamed_reply_shows_without_buttons(self):
        self.receive({"type": "reply_start"},
                     {"type": "text", "text": "Fresh "},
                     {"type": "text", "text": "coffee ready."},
                     {"type": "reply_end", "text": "", "streamed": True})
        self.assertTrue(self.page.locator("#speech").is_visible())
        self.assertEqual(self.page.locator("#speechText").inner_text(), "Fresh coffee ready.")
        self.assertFalse(self.page.locator("#speechActions").is_visible())

    def test_toolbar_buttons_and_figure_click(self):
        self.page.click("#open")
        self.page.click("#talk")
        self.page.click("#mute")
        self.assertEqual(self.calls("to_window"), [["to_window"]])
        self.assertEqual(self.calls("talk_now"), [["talk_now"]])
        self.assertEqual(self.calls("set_muted"), [["set_muted", True]])

        self.page.click("#figure")
        self.assertEqual(self.calls("to_window"), [["to_window"], ["to_window"]])

    def test_voice_event_updates_mute_and_visibility(self):
        self.receive({"type": "voice", "voice": True, "can_listen": True, "listening": False, "muted": True})
        self.assertTrue(self.page.locator("#mute .icon-muted").is_visible())
        self.assertFalse(self.page.locator("#mute .icon-unmuted").is_visible())
        self.page.click("#mute")
        self.assertEqual(self.calls("set_muted"), [["set_muted", False]])
        self.assertTrue(self.page.locator("#mute .icon-unmuted").is_visible())

        self.receive({"type": "voice", "voice": False, "can_listen": False, "listening": False, "muted": False})
        self.assertFalse(self.page.locator("#talk").is_visible())
        self.assertFalse(self.page.locator("#mute").is_visible())

    def test_day_and_night_by_local_time(self):
        for hour, expected in [(13, "day"), (22, "night")]:
            patch = f"""
            (() => {{
              const RealDate = Date;
              const fixed = "2026-06-15T{hour:02d}:00:00";
              window.Date = class extends RealDate {{
                constructor(...args) {{ super(...(args.length ? args : [fixed])); }}
                static now() {{ return new RealDate(fixed).getTime(); }}
              }};
            }})();
            """
            p = self._open_page(patch)
            try:
                self.assertEqual(p.evaluate("document.documentElement.dataset.time"), expected)
            finally:
                p.close()

    def test_reshape_and_toolbar_fit_window(self):
        self.receive({"type": "notice", "text": "**3 new jobs**, 1 near Springfield"})
        self.page.wait_for_function("window.calls.some(c => c[0] === 'mascot_shape')")
        shape_calls = self.calls("mascot_shape")
        self.assertGreater(len(shape_calls[-1][1]), 0)
        box = self.page.locator("#toolbar").bounding_box()
        self.assertIsNotNone(box)
        self.assertGreaterEqual(box["x"], 0)
        self.assertLessEqual(box["x"] + box["width"], 260)
        self.assertLessEqual(box["y"] + box["height"], 580)

    def test_prefers_reduced_motion(self):
        p = self._open_page(reduced_motion="reduce")
        try:
            self.assertEqual(p.evaluate("getComputedStyle(document.getElementById('placeholder')).animationName"), "none")
            self.assertEqual(p.evaluate("getComputedStyle(document.getElementById('speech')).transitionDuration"), "0s")
        finally:
            p.close()


if __name__ == "__main__":
    unittest.main()
