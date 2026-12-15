"""Her avatar's look (ui/look.js, ui/accessories.js) in headless Chromium, served over local HTTP (modules need it).
The model itself is git-ignored, so the full check runs only where ui/avatar/coco.vrm exists."""
import functools
import http.server
import threading
import unittest
from pathlib import Path

UI = Path(__file__).resolve().parent.parent / "ui"
MODEL = UI / "avatar" / "coco.vrm"

try:
    from playwright.sync_api import sync_playwright
except ImportError:   ## pragma: no cover
    sync_playwright = None


@unittest.skipIf(sync_playwright is None, "playwright not installed")
class Avatar(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(UI))
        handler.log_message = lambda *a, **k: None
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch(args=["--use-angle=swiftshader", "--enable-unsafe-swiftshader"])

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()
        cls.server.shutdown()

    def setUp(self):
        self.page = self.browser.new_page(viewport={"width": 340, "height": 720})
        self.errors = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.route("**/blank.html", lambda r: r.fulfill(body="<!doctype html><body></body>", content_type="text/html"))
        self.page.goto(f"http://127.0.0.1:{self.server.server_address[1]}/blank.html")   ## Same origin as the modules

    def tearDown(self):
        self.page.close()
        self.assertEqual(self.errors, [])

    def test_a_model_without_her_bones_or_face_shapes_is_left_alone(self):
        got = self.page.evaluate("""async () => {
            const T = await import('./vendor/three-vrm-bundle.js');
            const { addAccessories } = await import('./accessories.js');
            const { addFaces, applyLook } = await import('./look.js');
            const scene = new T.Object3D();
            const vrm = { scene, humanoid: { getRawBoneNode: () => null }, expressionManager: null };
            applyLook(T, vrm);
            return [addAccessories(T, vrm), addFaces(T, vrm)];
        }""")
        self.assertEqual(got, [None, []])

    @unittest.skipUnless(MODEL.exists(), "no avatar model here (ui/avatar/coco.vrm is git-ignored)")
    def test_her_model_wears_everything_and_keeps_moving(self):
        got = self.page.evaluate("""async () => {
            document.body.innerHTML = '<canvas style="width:340px;height:720px"></canvas>';
            const { startAvatar } = await import('./avatar.js');
            const av = await startAvatar(document.querySelector('canvas'), 'avatar/coco.vrm');
            av.setState('speaking'); av.mouth(0.8);
            await new Promise(r => setTimeout(r, 1500));
            const face = av.vrm.expressionManager;
            let parts = 0;
            av.vrm.scene.traverse(o => { if (o.isInstancedMesh || (o.isMesh && !o.morphTargetDictionary && !o.isSkinnedMesh)) parts++; });
            return { frames: av.frames, smirk: !!face.getExpression('smirk'), grin: !!face.getExpression('grinEyes'),
                     mouth: face.getValue('aa'), parts };
        }""")
        self.assertGreater(got["frames"], 1)           ## Software rendering here is slow: drawing at all is the point
        self.assertTrue(got["smirk"] and got["grin"])
        self.assertGreater(got["mouth"], 0.3)          ## Her smirk doesn't stop her mouth following her voice
        self.assertGreaterEqual(got["parts"], 2)       ## Earring, tattoo (no glasses)


if __name__ == "__main__":
    unittest.main()
