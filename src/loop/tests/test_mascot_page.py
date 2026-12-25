"""Coco's mascot page (ui/mascot.html) in headless Chromium, with a stand-in for window.pywebview.api."""
import functools
import http.server
import math
import threading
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
        opts = {"viewport": {"width": 320, "height": 580}}   ## Her window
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
        self.assertEqual(self.calls("mascot_shape"), [])          ## Nothing until Python numbers the showing
        self.page.evaluate("coco.pause(false, 1)")
        self.page.wait_for_function("window.calls.some(c => c[0] === 'mascot_shape')")
        _, show_id, seq, view_w, view_h, rects = self.calls("mascot_shape")[-1]
        self.assertEqual((show_id, view_w, view_h), (1, 320, 580))
        self.assertGreaterEqual(seq, 1)
        values = [int(v) for v in rects.split(",")]
        self.assertTrue(values and len(values) % 4 == 0)
        box = self.page.locator("#toolbar").bounding_box()
        self.assertIsNotNone(box)
        self.assertGreaterEqual(box["x"], 0)
        self.assertLessEqual(box["x"] + box["width"], 320)
        self.assertLessEqual(box["y"] + box["height"], 580)

    def test_nothing_moves_by_css_animation_or_transition_with_or_without_reduced_motion(self):
        """The window's cut follows drawn frames and the script's changes, so CSS may not move anything."""
        for motion in ("no-preference", "reduce"):
            with self.subTest(motion):
                p = self._open_page(reduced_motion=motion)
                try:
                    p.evaluate("coco.receive([{ type: 'notice', text: 'Coffee is ready' }])")
                    moving = p.evaluate("""[...document.querySelectorAll('*')].filter(e => {
                        if (e.classList.contains('load-ring')) return false;
                        const c = getComputedStyle(e);
                        return c.animationName !== 'none' || c.transitionDuration.split(', ').some(d => d !== '0s');
                    }).map(e => e.id || e.tagName)""")
                    anims = p.evaluate("document.getAnimations().filter(a => !a.effect?.target?.classList?.contains('load-ring')).length")
                    self.assertEqual((moving, anims), ([], 0))
                    if motion == "reduce":
                        self.assertEqual(p.evaluate("getComputedStyle(document.querySelector('.load-ring')).animationName"), "none")
                finally:
                    p.close()

    def _unloaded_page(self):
        """Served over HTTP with a stand-in avatar.js: no model, and it loads only when the test calls release()."""
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(LOOP / "ui"))
        handler.log_message = lambda *a, **k: None
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        p = self.browser.new_page(viewport={"width": 320, "height": 580})
        self.addCleanup(p.close)
        p.on("pageerror", lambda e: self.errors.append(str(e)))
        p.route("**/avatar.js", lambda r: r.fulfill(content_type="text/javascript", body="""
            export async function startAvatar(canvas, url, opts) {
              window.opts = { fidgets: opts.fidgets, fps: opts.fps };
              window.outline = { onFrame: typeof opts.onFrame, boxHeight: opts.boxHeight };
              await new Promise(r => { window.release = r; });
              window.done = true;
              return new Proxy({}, { get: (_, name) => name === 'then' ? undefined
                  : (...args) => (window.got.push([name, ...args]), true) });
            }"""))
        p.add_init_script("""window.got = [];
            window.pywebview = { api: new Proxy({}, { get: (_, name) => () => Promise.resolve(
                name === 'hello' ? { state: ['speaking', ''] } : name === 'avatar' ? 'stand-in.vrm' : true) }) };
            window.addEventListener('DOMContentLoaded', () => window.dispatchEvent(new Event('pywebviewready')));""")
        p.goto(f"http://127.0.0.1:{server.server_address[1]}/mascot.html")
        p.wait_for_function("!!window.release")
        return p

    def test_what_lasts_is_kept_until_she_loads_and_one_off_events_are_not(self):
        p = self._unloaded_page()
        p.evaluate("""() => { coco.sit('cross legged'); coco.pause(true);
            coco.receive([{ type: 'react', emotion: 'greet' }, { type: 'listen' }]); window.release(); }""")
        p.wait_for_function("window.got.some(c => c[0] === 'pause')")
        self.assertEqual(p.evaluate("window.got"), [["setState", "speaking", ""], ["sit", "cross legged"], ["pause", True]])
        self.assertEqual(p.evaluate("window.opts"), {"fidgets": False, "fps": 30})
        self.assertEqual(p.evaluate("window.outline"), {"onFrame": "function", "boxHeight": 350})
        got = p.evaluate("""() => { window.got = [];
            coco.receive([{ type: 'react', emotion: 'curious' }, { type: 'listen' }]); coco.fidget('glove');
            coco.stand(); coco.gazeTo(null, null); return window.got; }""")
        self.assertEqual(got, [["react", "curious"], ["listen"], ["fidget", "glove"], ["stand"], ["gazeTo", None, None]])

    def test_a_walk_sent_before_she_loads_is_replayed_unless_something_later_overrides_it(self):
        walk = "coco.walk('left'); "
        for calls, expected in ((walk, [["walk", "left"]]),
                                (walk + "coco.sit('cross legged')", [["sit", "cross legged"]]),
                                (walk + "coco.stand()", []),
                                (walk + "coco.walk(null)", []),
                                ("coco.sit('cross legged'); " + walk, [["walk", "left"]])):
            with self.subTest(calls):
                p = self._unloaded_page()
                p.evaluate("() => { " + calls + "; window.release(); }")
                p.wait_for_function("window.done && window.got.some(c => c[0] === 'setState')")
                got = p.evaluate("window.got")
                self.assertEqual(got, [["setState", "speaking", ""]] + expected)


## A stand-in avatar.js that draws only when the test says: an opaque box, in CSS px from her canvas's top left, on a
## WebGL buffer at 1.5x, then onFrame in the same task, as avatar.js does
STAND_IN = """
export async function startAvatar(canvas, url, opts) {
  const gl = canvas.getContext('webgl', { alpha: true, antialias: false });
  canvas.width = canvas.clientWidth * 1.5; canvas.height = canvas.clientHeight * 1.5;
  window.reads = 0;
  const read = gl.readPixels.bind(gl);
  gl.readPixels = (...a) => { window.reads++; return read(...a); };
  window.draw = (box, shift) => {
    gl.disable(gl.SCISSOR_TEST); gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT);
    for (const [x, y, w, h] of !box ? [] : Array.isArray(box[0]) ? box : [box]) {   // One box, or several
      gl.enable(gl.SCISSOR_TEST); gl.scissor(x * 1.5, canvas.height - (y + h) * 1.5, w * 1.5, h * 1.5);
      gl.clearColor(1, 1, 1, 1); gl.clear(gl.COLOR_BUFFER_BIT);
    }
    opts.onFrame(gl, shift);
  };
  return { setState() { window.loaded = true; }, pause() {}, frames: 0 };
}
"""

## mascot_shape waits for the test unless window.auto
HELD_API = """
window.calls = []; window.shapes = []; window.auto = true;
window.pywebview = { api: new Proxy({}, { get: (_, name) => (...args) => {
  window.calls.push([name, ...args]);
  if (name === "hello") return Promise.resolve({ voice: { voice: true, can_listen: true, muted: false }, state: ["idle", ""] });
  if (name === "avatar") return Promise.resolve("stand-in.vrm");
  if (name !== "mascot_shape") return Promise.resolve(true);
  return new Promise((resolve, reject) => {
    window.shapes.push({ args, resolve, reject });
    if (window.auto) resolve(true);
  });
} }) };
window.addEventListener("DOMContentLoaded", () => window.dispatchEvent(new Event("pywebviewready")));
"""


def covered(box, rects):
    """Whether every px of box (x, y, w, h) is inside rects, which don't overlap."""
    x, y, w, h = box
    area = sum(max(0, min(x + w, a + c) - max(x, a)) * max(0, min(y + h, b + d) - max(y, b)) for a, b, c, d in rects)
    return area == w * h


@unittest.skipIf(sync_playwright is None, "playwright not installed")
class MascotOutline(unittest.TestCase):
    """docs/tickets/mascot-overhaul.md; the numbers in the names are its acceptance criteria."""

    @classmethod
    def setUpClass(cls):
        class Quiet(http.server.SimpleHTTPRequestHandler):
            def log_message(self, *a):
                pass
        handler = functools.partial(Quiet, directory=str(LOOP / "ui"))
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch(args=["--use-angle=swiftshader", "--enable-unsafe-swiftshader"])

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()
        cls.server.shutdown()
        cls.server.server_close()

    def html(self):
        """The page as served: a seam for checking these tests against a deliberately broken copy."""
        return (LOOP / "ui" / "mascot.html").read_text(encoding="utf-8")

    def setUp(self):
        """The page with the stand-in loaded, on a clock that only moves in run(), not yet shown."""
        self.errors = []
        p = self.page = self.browser.new_page(viewport={"width": 320, "height": 580})
        self.addCleanup(p.close)
        p.on("pageerror", lambda e: self.errors.append(str(e)))
        p.route("**/mascot.html", lambda r: r.fulfill(content_type="text/html", body=self.html()))
        p.route("**/avatar.js", lambda r: r.fulfill(content_type="text/javascript", body=STAND_IN))
        p.add_init_script(HELD_API)
        p.clock.install(time=1_000_000)
        p.goto(f"http://127.0.0.1:{self.server.server_address[1]}/mascot.html")
        p.wait_for_function("window.loaded && document.getElementById('placeholder').complete")
        p.evaluate("document.fonts.ready.then(() => 0)")
        p.clock.pause_at(1_100_000)

    def tearDown(self):
        self.assertEqual(self.errors, [])

    def run_ms(self, ms):
        self.page.clock.run_for(ms)

    def shapes(self):
        """Every outline sent: (show id, seq, view w, view h, [(x, y, w, h), ...])."""
        out = []
        for show_id, seq, view_w, view_h, rects in self.page.evaluate("shapes.map(s => s.args)"):
            v = [int(n) for n in rects.split(",")]
            out.append((show_id, seq, view_w, view_h, [tuple(v[i:i + 4]) for i in range(0, len(v), 4)]))
        return out

    def draw(self, box, shift=0.0):
        """One drawn frame. Returns the box in window px; the reply to anything sent has arrived by then."""
        left, top = self.page.evaluate("""async ([box, shift]) => {
            draw(box, shift);
            await null;
            const c = document.getElementById('avatar3d').getBoundingClientRect();
            return [c.left, c.top]; }""", [box, shift])
        if not box or isinstance(box[0], list):
            return None
        return int(left) + box[0], int(top) + box[1], box[2], box[3]

    def show(self, box=(100, 140, 120, 200), show_id=1):
        """Shown, with two frames drawn: the outline in force is box's."""
        self.page.evaluate("id => coco.pause(false, id)", show_id)
        self.draw(list(box))
        return self.draw(list(box))

    def respond(self, how):
        self.page.evaluate("async how => { const s = shapes.at(-1); "
                           "how === 'reject' ? s.reject(new Error('lost')) : s.resolve(how); await null; }", how)

    def rect_of(self, selector):
        b = self.page.locator(selector).bounding_box()
        return b["x"], b["y"], b["width"], b["height"]

    def middle_of(self, selector):
        """A box inside a rounded element, clear of its corners."""
        x, y, w, h = self.rect_of(selector)
        return math.ceil(x + 18), math.ceil(y + 2), int(w - 36), int(h - 4)

    def test_c4_every_frame_of_a_moving_figure_is_inside_the_region_even_one_frame_late(self):
        for name, (dx, dy) in {"right": (2, 0), "left": (-2, 0), "down": (0, 2), "up": (0, -2)}.items():
            with self.subTest(name):
                x, y = 100, 140
                self.show((x, y, 100, 180), show_id=len(self.shapes()) + 1)
                for frame in range(20):
                    before = self.shapes()[-1][4]
                    x, y = x + dx, y + dy
                    box = self.draw([x, y, 100, 180], shift=2.0)
                    self.assertTrue(covered(box, self.shapes()[-1][4]), (name, frame))
                    self.assertTrue(covered(box, before), (name, frame, "with the outline a frame late"))

    def test_c4_the_overhang_above_and_below_the_figure_is_in_the_outline(self):
        self.show()
        figure = self.rect_of("#figure")
        above = self.draw([20, 0, 40, 30], shift=50.0)
        self.assertLess(above[1], figure[1])
        self.assertTrue(covered(above, self.shapes()[-1][4]))
        below = self.draw([240, 400, 40, 30], shift=50.0)
        self.assertGreater(below[1] + below[3], figure[1] + figure[3])
        self.assertTrue(covered(below, self.shapes()[-1][4]))

    def test_c4_a_row_with_more_runs_than_fit_keeps_the_rest_of_her(self):
        strands = [[20 + 24 * i, 100, 4, 40] for i in range(12)]   ## 12 runs in a row; MAX_RUNS is 8
        self.page.evaluate("coco.pause(false, 1)")
        self.draw(strands, shift=50.0)
        self.draw(strands, shift=50.0)
        left, top = self.page.evaluate("(() => { const c = document.getElementById('avatar3d').getBoundingClientRect(); "
                                       "return [c.left, c.top]; })()")
        rects = self.shapes()[-1][4]
        for x, y, w, h in strands:
            self.assertTrue(covered((int(left) + x, int(top) + y, w, h), rects), x)
        row = int(top) + 120
        self.assertEqual(sum(y <= row < y + h for _, y, _, h in rects), 8)

    def test_c5_nothing_more_than_4_px_beyond_her_the_toolbar_and_the_bubble(self):
        box = self.show((101, 141, 117, 197))   ## Off the 2 px grid on every side
        for bubble in (False, True):
            with self.subTest(bubble=bubble):
                if bubble:
                    self.receive({"type": "notice", "text": "Three new jobs, one near Springfield"})
                rects = self.shapes()[-1][4]
                solid = [box, self.rect_of("#toolbar")] + ([self.rect_of("#speech")] if bubble else [])
                near = [(x - 4, y - 4, x + w + 4, y + h + 4) for x, y, w, h in solid]
                for x, y, w, h in rects:
                    for py in (y, y + h - 1):
                        for px in range(x, x + w):
                            self.assertTrue(any(a <= px and px + 1 <= c and b <= py and py + 1 <= d
                                                for a, b, c, d in near), (px, py, solid))
                    self.assertTrue(any(b <= y and y + h <= d and a <= x and x + w <= c for a, b, c, d in near)
                                    or all(any(a <= x and x + w <= c and b <= r and r + 1 <= d for a, b, c, d in near)
                                           for r in range(y, y + h)), (x, y, w, h))
                self.assertTrue(covered(box, rects))
                self.assertTrue(covered(self.middle_of("#toolbar"), rects))
                if bubble:
                    self.assertTrue(covered(self.middle_of("#speech"), rects))

    def receive(self, *events):
        self.page.evaluate("evs => coco.receive(evs)", list(events))

    def test_c6_the_bubble_joins_and_leaves_the_outline_in_the_same_task(self):
        self.show()
        sent = self.page.evaluate("""() => { const n = shapes.length;
            coco.receive([{ type: 'notice', text: 'Coffee is ready' }]);
            return shapes.length - n; }""")
        self.assertEqual(sent, 1)
        bubble = self.middle_of("#speech")
        self.assertTrue(covered(bubble, self.shapes()[-1][4]))
        sent = self.page.evaluate("""() => { const n = shapes.length;
            document.getElementById('noticeLater').click(); return shapes.length - n; }""")
        self.assertEqual(sent, 1)
        self.assertFalse(any(y < bubble[1] + bubble[3] and y + h > bubble[1] and x < bubble[0] + 8
                             for x, y, w, h in self.shapes()[-1][4]))

    def test_c7_one_call_at_a_time_in_order_then_the_latest_outline(self):
        self.page.evaluate("auto = false")
        self.show()
        self.assertEqual(len(self.shapes()), 1)
        for i in range(1, 6):
            box = self.draw([100 + 4 * i, 140, 120, 200], shift=4.0)
        self.assertEqual(len(self.shapes()), 1)
        self.respond(True)
        first, latest = self.shapes()
        self.assertEqual(latest[1], first[1] + 1)
        self.assertTrue(covered(box, latest[4]))
        self.respond(True)
        self.run_ms(2000)
        self.assertEqual(len(self.shapes()), 2)

    def test_c7_a_refused_lost_or_unanswered_shape_is_sent_again_though_nothing_changed(self):
        self.page.evaluate("auto = false")
        self.show()
        for how, wait in ((False, 500), ("reject", 500), (None, 1100)):
            with self.subTest(how=how):
                sent = self.shapes()
                if how is None:
                    self.run_ms(400)   ## Not given up on yet
                    self.assertEqual(len(self.shapes()), len(sent))
                else:
                    self.respond(how)
                    self.assertEqual(len(self.shapes()), len(sent))   ## Not at once: that could spin
                self.run_ms(wait)
                again = self.shapes()
                self.assertEqual(len(again), len(sent) + 1)
                self.assertEqual(again[-1][4], sent[-1][4])
                self.assertGreater(again[-1][1], sent[-1][1])
        self.respond(True)
        self.run_ms(2000)
        self.assertEqual(len(self.shapes()), len(again))

    def test_c7_a_late_reply_to_an_abandoned_call_is_ignored(self):
        self.page.evaluate("auto = false")
        self.show()
        self.run_ms(1600)
        self.assertEqual(len(self.shapes()), 2)
        self.page.evaluate("async () => { shapes[0].resolve(false); await null; }")
        self.draw([160, 140, 120, 200], shift=60.0)
        self.assertEqual(len(self.shapes()), 2)   ## The second is still in flight

    def test_c8_an_unchanged_outline_is_not_sent_and_a_still_figure_is_read_less(self):
        self.show()
        self.run_ms(1000)
        sent, reads = len(self.shapes()), self.page.evaluate("reads")
        for _ in range(42):
            self.draw([100, 140, 120, 200])
        self.run_ms(2000)
        self.assertEqual(len(self.shapes()), sent)
        self.assertLessEqual(self.page.evaluate("reads") - reads, 6)   ## One in 7 frames

    def test_c8_paused_or_hidden_she_reads_and_sends_nothing(self):
        for how in ("paused", "hidden"):
            with self.subTest(how):
                self.show(show_id=len(self.shapes()) + 1)
                if how == "paused":
                    self.page.evaluate("coco.pause(true)")
                else:
                    self.page.evaluate("Object.defineProperty(document, 'hidden', { get: () => true, configurable: true })")
                sent, reads = len(self.shapes()), self.page.evaluate("reads")
                for i in range(30):
                    self.draw([60 + 3 * i, 140, 120, 200], shift=3.0)
                self.receive({"type": "notice", "text": "Coffee is ready"})
                self.run_ms(2000)
                self.assertEqual((len(self.shapes()), self.page.evaluate("reads")), (sent, reads))
                self.page.evaluate("delete document.hidden; document.getElementById('noticeLater').click()")

    def opaque_placeholder(self):
        """Window px (as 1x1 boxes, a sample of them) where the placeholder picture is opaque."""
        return self.page.evaluate("""() => {
            const img = document.getElementById('placeholder'), b = img.getBoundingClientRect();
            const c = document.createElement('canvas'), w = img.offsetWidth, h = img.offsetHeight;
            c.width = w; c.height = h;
            const g = c.getContext('2d'); g.drawImage(img, 0, 0, w, h);
            const a = g.getImageData(0, 0, w, h).data, out = [];
            for (let y = 0; y < h; y += 3) for (let x = 0; x < w; x += 3)
                if (a[(y * w + x) * 4 + 3] > 64) out.push([Math.floor(b.left) + x, Math.floor(b.top) + y, 1, 1]);
            return out;
        }""")

    def test_c11_every_outline_has_the_placeholder_or_the_figure_in_it(self):
        picture = self.opaque_placeholder()
        self.assertGreater(len(picture), 100)
        self.page.evaluate("coco.pause(false, 1)")
        self.receive({"type": "notice", "text": "Before her first frame"})
        self.run_ms(600)
        early = self.shapes()
        self.assertTrue(early)
        for shape in early:
            self.assertTrue(all(covered(p, shape[4]) for p in picture))
        box = self.draw([10, 140, 40, 200], shift=50.0)
        self.assertTrue(covered(box, self.shapes()[-1][4]))
        self.draw(None, shift=50.0)   ## Nothing drawn (a lost context): the placeholder is back
        self.assertTrue(all(covered(p, self.shapes()[-1][4]) for p in picture))
        self.assertTrue(self.page.locator("#placeholder").is_visible())
        self.page.evaluate("coco.pause(true); coco.pause(false, 2)")
        self.run_ms(600)
        self.assertEqual(self.shapes()[-1][0], 2)
        self.assertTrue(all(covered(p, self.shapes()[-1][4]) for p in picture))

    def test_c12_the_first_outline_of_a_showing_follows_two_new_frames(self):
        for show_id, x in ((1, 40), (2, 180)):
            with self.subTest(show_id=show_id):
                sent = len(self.shapes())
                self.page.evaluate("id => coco.pause(false, id)", show_id)
                self.receive({"type": "notice", "text": "Coffee is ready"})   ## Not even this jumps the queue
                self.draw([x, 140, 80, 200])
                self.assertEqual(len(self.shapes()), sent)
                box = self.draw([x + 20, 140, 80, 200])
                self.assertEqual(len(self.shapes()), sent + 1)
                shape = self.shapes()[-1]
                self.assertEqual(shape[0], show_id)
                self.assertTrue(covered(box, shape[4]))
                self.page.evaluate("document.getElementById('noticeLater').click(); coco.pause(true)")

    def test_with_no_fresh_frame_the_outline_it_has_goes_after_500_ms(self):
        box = self.show()
        self.page.evaluate("coco.pause(true); coco.pause(false, 2)")
        sent = len(self.shapes())
        self.run_ms(499)
        self.assertEqual(len(self.shapes()), sent)
        self.run_ms(2)
        self.assertEqual(len(self.shapes()), sent + 1)
        self.assertEqual(self.shapes()[-1][0], 2)
        self.assertTrue(covered(box, self.shapes()[-1][4]))

    def test_c17_a_plain_bubble_takes_its_own_click_and_she_and_the_buttons_stay_on_top(self):
        self.show((0, 0, 320, 430))   ## Her canvas, overhang and all, is showing
        self.receive({"type": "reply_start"}, {"type": "text", "text": "Coffee is ready."},
                     {"type": "reply_end", "streamed": True})
        x, y, w, h = self.rect_of("#speech")
        self.page.mouse.click(x + w / 2, y + h / 2)
        self.page.mouse.click(x + w / 2, y + h - 2)   ## Where her canvas reaches up behind it
        self.assertEqual(self.page.evaluate("calls.filter(c => c[0] === 'to_window')"), [])
        x, y, w, h = self.rect_of("#figure")
        self.page.mouse.click(x + w / 2, y + h / 2)
        self.assertEqual(self.page.evaluate("calls.filter(c => c[0] === 'to_window')"), [["to_window"]])
        for button in ("grip", "open", "talk", "mute"):   ## Her canvas reaches down behind the toolbar
            x, y, w, h = self.rect_of("#" + button)
            for px, py in ((x + w / 2, y + 2), (x + w / 2, y + h / 2)):
                hit = self.page.evaluate("p => !!document.elementFromPoint(...p).closest('#' + p[2])", [px, py, button])
                self.assertTrue(hit, (button, px, py))

    def test_the_grip_starts_a_drag_with_the_left_button_only(self):
        x, y, w, h = self.rect_of("#grip")
        self.page.mouse.move(x + w / 2, y + h / 2)
        for button, drags in (("right", 0), ("middle", 0), ("left", 1)):
            self.page.mouse.down(button=button)
            self.page.mouse.up(button=button)
            self.assertEqual(len(self.page.evaluate("calls.filter(c => c[0] === 'mascot_drag')")), drags, button)
        self.assertEqual(self.page.evaluate("calls.filter(c => c[0] === 'to_window')"), [])
        self.assertIsNone(self.page.evaluate("document.querySelector('.pywebview-drag-region')"))


if __name__ == "__main__":
    unittest.main()
