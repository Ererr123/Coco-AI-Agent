"""Her avatar's look (ui/look.js, ui/accessories.js) in headless Chromium, served over local HTTP (modules need it).
The model itself is git-ignored, so the full check runs only where ui/avatar/coco.vrm exists."""
import functools
import http.server
import threading
import unittest
from pathlib import Path

UI = Path(__file__).resolve().parent.parent / "ui"
MODEL = UI / "avatar" / "coco.vrm"
## Our own clip on a skeleton with Mixamo's bone names (tests/fixtures/make_mixamo_test_clip.py, Blender): by its
## last frame the head has turned 30 degrees about the vertical and the right forearm has bent 60 degrees
CLIP = Path(__file__).resolve().parent / "fixtures" / "mixamo-style-test.fbx"

try:
    from playwright.sync_api import sync_playwright
except ImportError:   ## pragma: no cover
    sync_playwright = None


## A bare VRM (humanoid bones only) and startAvatar on it with stand-in clips under the real names, a seeded rng and a
## clock that only moves in adv(), so nothing depends on coco.vrm, anims/ or real time
STAGE = r"""
window.clipNames = ['idle - Composed Still', 'fidget - Glove Check', 'fidget - Cuff Adjust',
    'talk - Composed Dismiss', 'talk - Composed Head Shake', 'talk - Composed Side To Side', 'talk - Composed Thoughtful Nod',
    'listen - Composed Nod', 'listen - Composed Agree',
    'react - Brief Nod Greet', 'react - Curious Tilt', 'react - Dry Chuckle', 'react - Sarcastically Looking Away',
    'react - Sarcastically Nodding Head Yes', 'react - Shaking Head No Annoyed', 'react - Shaking Head No Dismissively',
    'react - Sighing In Relief', 'react - Whatever Gesture',
    'point - Casual Point Left', 'point - Casual Point Right', 'point - Subtle Side Point',
    'sit - Little Girl Sitting On A Bench Swinging Her Legs', 'sit - Sitting And Impatiently Waiting',
    'sit - Sitting And Talking To Another Person 2', 'sit - Sitting And Talking To Another Person',
    'sit - Sitting Cross Legged', 'sit - Sitting In Chair Hands Resting On Thighs', 'sit - Sitting To Standing',
    'sit - Standing To Sitting Transition', 'walk - Composed Walk', 'walk - Composed Stop Walking'];
window.seeded = a => () => { a = (a + 0x6D2B79F5) | 0; let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
window.stage = async (seed = 1, extra = {}, css = 'width:20px;height:40px') => {
    const T = await import('./vendor/three-vrm-bundle.js');
    const { startAvatar } = await import('./avatar.js');
    const real = T.AnimationMixer.prototype.clipAction, actions = {};   // By clip name, to read weights
    T.AnimationMixer.prototype.clipAction = function (clip, ...rest) { return (actions[clip.name] = real.call(this, clip, ...rest)); };
    const nodes = [], bones = {};
    const add = (bone, parent, t) => { nodes.push({ name: 'J_' + bone, translation: t });
        if (parent !== null) (nodes[bones[parent].node].children ||= []).push(nodes.length - 1);
        bones[bone] = { node: nodes.length - 1 }; };
    add('hips', null, [0, 0.9, 0]); add('spine', 'hips', [0, 0.12, 0]); add('neck', 'spine', [0, 0.36, 0]);
    add('head', 'neck', [0, 0.1, 0]);
    for (const [side, x] of [['left', 1], ['right', -1]]) {
        add(side + 'UpperArm', 'spine', [0.16 * x, 0.3, 0]); add(side + 'LowerArm', side + 'UpperArm', [0.22 * x, 0, 0]);
        add(side + 'Hand', side + 'LowerArm', [0.22 * x, 0, 0]); add(side + 'UpperLeg', 'hips', [0.09 * x, -0.05, 0]);
        add(side + 'LowerLeg', side + 'UpperLeg', [0, -0.4, 0]); add(side + 'Foot', side + 'LowerLeg', [0, -0.4, 0]);
    }
    const json = { asset: { version: '2.0' }, extensionsUsed: ['VRMC_vrm'], scene: 0, scenes: [{ nodes: [0] }], nodes,
        extensions: { VRMC_vrm: { specVersion: '1.0', meta: { name: 'Mini', authors: ['test'], licenseUrl: 'https://vrm.dev/licenses/1.0/' },
                                  humanoid: { humanBones: bones },
                                  expressions: { preset: { blink: {} } },
                                  lookAt: { type: 'bone', offsetFromHeadBone: [0, 0, 0] } } } };
    document.body.innerHTML = `<canvas style="${css}"></canvas>`;
    let now = 1000;
    const av = await startAvatar(document.querySelector('canvas'), URL.createObjectURL(new Blob([JSON.stringify(json)])),
        { clips: clipNames.map(n => 'avatar/anims/' + encodeURIComponent(n) + '.fbx'), fidgets: false,
          clock: () => now, rng: seeded(seed), ...extra });
    const adv = async (s, each) => { for (let i = 0; i < Math.round(s * 10); i++) {
        const f = av.frames; now += 100;
        while (av.frames === f) await new Promise(requestAnimationFrame);
        if (each) each((i + 1) / 10); } };
    await adv(0.5);
    const jump = s => { now += s * 1000; };   // Cooldowns read the clock: no frames needed to pass them
    return { av, adv, jump, actions, T, weight: n => actions[n] && actions[n].isScheduled() ? actions[n].getEffectiveWeight() : 0 };
};
"""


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

    def serve_clips(self):
        """avatar/anims/<anything>.fbx is the test clip; one called broken.fbx is junk"""
        self.page.route("**/anims/**", lambda r: r.fulfill(
            body=b"not an fbx" if "broken" in r.request.url else CLIP.read_bytes(), content_type="application/octet-stream"))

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

    def test_clip_names_say_what_they_are_for(self):
        got = self.page.evaluate("""async () => {
            const { roleOf } = await import('./anims.js');
            return ['Breathing%20Idle.fbx', 'Sitting%20Idle.fbx', 'Thoughtful%20Head%20Nod.fbx', 'Talking.fbx',
                    'Walking.fbx', 'Pointing.fbx', 'Head%20Nod%20Yes.fbx', 'talk%20-%20Bored.fbx', 'idle_Explaining.fbx',
                    'Samba%20Dancing.fbx', 'drag%20-%20Mid-Air%20Falling%20Idle.fbx', 'dance%20-%20Idle.fbx',
                    'Pose%20-%20Hands.fbx'].map(n => roleOf('avatar/anims/' + n));
        }""")
        self.assertEqual(got, ["idle", "sit", "think", "talk", "walk", "point", "listen", "talk", "idle", None,
                               "drag", None, "pose"])   ## A label wins over a word in the name, even an unknown one

    def test_a_fidget_that_looks_at_something_gets_her_eyes_there_after_her_head(self):
        got = self.page.evaluate("""async () => {
            const { accentLook } = await import('./avatar.js');
            return ['fidget - Unimpressed Glance.fbx', 'fidget - Cuff Adjust.fbx', 'fidget - Glove Check.fbx',
                    'fidget - Turning Head To The Side In A Cocky Manner.fbx'].map(accentLook);
        }""")
        glance, cuff, glove, cocky = got
        self.assertIsNone(cocky)                                 ## A clip without a hint: her own glances carry on
        self.assertLess(glance["x"], -0.5)                       ## Off to her right...
        self.assertLess(cuff["y"], -0.5)                         ## ...down at the cuff on her left wrist...
        self.assertGreater(cuff["x"], 0)
        self.assertLess(glove["y"], -0.5)                        ## ...down at her right hand
        self.assertLess(glove["x"], 0)
        for look in (glance, cuff, glove):
            self.assertGreaterEqual(look["from"], 1.2)           ## Only once her head has turned (the clips turn it by 1.2-1.8 s)
            self.assertGreater(look["to"] - look["from"], 1.5)   ## And they stay a beat

    @unittest.skipUnless(MODEL.exists() and (UI / "avatar" / "anims" / "idle - Settled On One Hip.fbx").exists(),
                         "no avatar model or authored clips here (ui/avatar/ is git-ignored)")
    def test_her_authored_idle_loops_and_her_fidgets_start_and_end_in_her_idle(self):
        got = self.page.evaluate("""async () => {
            const T = await import('./vendor/three-vrm-bundle.js');
            const { loadMixamoClip } = await import('./anims.js');
            const loader = new T.GLTFLoader();
            loader.register(p => new T.VRMLoaderPlugin(p));
            const vrm = (await loader.loadAsync('avatar/coco.vrm')).userData.vrm, H = vrm.humanoid;
            const url = n => 'avatar/anims/' + encodeURIComponent(n) + '.fbx';
            const names = Object.values(T.VRMHumanBoneName).filter(n => H.getNormalizedBoneNode(n));
            const pose = (clip, t) => { const m = new T.AnimationMixer(vrm.scene), a = m.clipAction(clip); a.play(); m.setTime(t);
                vrm.scene.updateMatrixWorld(true);
                const r = Object.fromEntries(names.map(n => [n, H.getNormalizedBoneNode(n).quaternion.clone()]));
                r.hipsAt = H.getNormalizedBoneNode('hips').position.clone(); a.stop(); m.uncacheRoot(vrm.scene); H.resetNormalizedPose(); return r; };
            const apart = (a, b, only) => Math.max(...names.filter(n => !only || only.test(n)).map(n => a[n].angleTo(b[n]) * 180 / Math.PI));
            const idle = await loadMixamoClip(T, url('idle - Settled On One Hip'), vrm);
            const base = await loadMixamoClip(T, url('idle - Composed Still'), vrm), b0 = pose(base, 0);
            const i0 = pose(idle, 0), i1 = pose(idle, idle.duration - 1e-3);
            const out = { idleLen: idle.duration, seam: apart(i0, i1), hipsSeam: i0.hipsAt.distanceTo(i1.hipsAt) };
            const upper = /spine|chest|neck|head|Shoulder|Arm|Hand|Thumb|Index|Middle|Ring|Little/i;
            for (const n of ['Unimpressed Glance', 'Cuff Adjust', 'Glove Check']) {
                const c = await loadMixamoClip(T, url('fidget - ' + n), vrm, { upperBody: true });
                out[n] = { len: c.duration, start: apart(pose(c, 0), b0, upper), end: apart(pose(c, c.duration - 1e-3), pose(base, c.duration), upper),
                           legs: c.tracks.filter(t => /Leg|Foot|Toes|Hips/.test(t.name)).length };
            }
            return out;
        }""")
        self.assertGreater(got["idleLen"], 15)                   ## A weight shift every 15-20 s, not on a short cycle...
        self.assertLess(got["seam"], 0.5)                        ## ...and it loops without a jump
        self.assertLess(got["hipsSeam"], 0.002)                  ## (her hips too, in metres)
        for n in ("Unimpressed Glance", "Cuff Adjust", "Glove Check"):
            self.assertLess(got[n]["start"], 1, n)               ## Each fidget starts and ends in her idle's own pose,
            self.assertLess(got[n]["end"], 3, n)                 ## so blending it in and out never pops
            self.assertEqual(got[n]["legs"], 0, n)               ## Upper body only: her feet stay in her base
            self.assertLess(got[n]["len"], 6, n)                 ## Brief

    @unittest.skipUnless(MODEL.exists() and any((UI / "avatar" / "anims").glob("idle - *.fbx")),
                         "no avatar model or idles here (ui/avatar/ is git-ignored)")
    def test_every_idle_she_stands_in_is_upright(self):
        idles = sorted(p.stem for role in ("idle", "listen", "talk")       ## Listen and talk clips play over her idles
                       for p in (UI / "avatar" / "anims").glob(role + " - *.fbx"))
        got = self.page.evaluate("""async (idles) => {
            const T = await import('./vendor/three-vrm-bundle.js');
            const { loadMixamoClip } = await import('./anims.js');
            const loader = new T.GLTFLoader();
            loader.register(p => new T.VRMLoaderPlugin(p));
            const vrm = (await loader.loadAsync('avatar/coco.vrm')).userData.vrm, H = vrm.humanoid;
            T.VRMUtils.rotateVRM0(vrm);   // As the page loads her: facing +z
            const P = n => H.getNormalizedBoneNode(n).getWorldPosition(new T.Vector3());
            const out = {};
            for (const name of idles) {
                const clip = await loadMixamoClip(T, 'avatar/anims/' + encodeURIComponent(name) + '.fbx', vrm);
                const m = new T.AnimationMixer(vrm.scene); m.clipAction(clip).play();
                let n = 0, neck = 0, fwd = 0, chin = 0;
                for (let t = 0; t < clip.duration; t += 0.5, n++) {
                    m.setTime(t); vrm.scene.updateMatrixWorld(true);
                    const nk = P('neck'), hd = P('head'), uc = P('upperChest');
                    const sh = P('leftUpperArm').add(P('rightUpperArm')).multiplyScalar(0.5);
                    const f = new T.Vector3(0, 0, 1).applyQuaternion(H.getNormalizedBoneNode('head').getWorldQuaternion(new T.Quaternion()));
                    neck += Math.atan2(hd.z - nk.z, hd.y - nk.y) * 180 / Math.PI;   // she faces +z
                    fwd += (sh.z - uc.z) * 100;
                    chin += Math.atan2(-f.y, f.z) * 180 / Math.PI;
                }
                m.stopAllAction(); m.uncacheRoot(vrm.scene); H.resetNormalizedPose();
                out[name] = { neck: neck / n, shouldersForward: fwd / n, chinDown: chin / n };
            }
            return out;
        }""", idles)
        for name, p in got.items():                              ## Tall and composed, never slouched (docs/coco-look.md):
            self.assertLess(p["neck"], 10, name)                 ## her head stacked over her neck, not craned forward,
            self.assertLess(p["shouldersForward"], -2.2, name)   ## her shoulders back (cm behind her upper chest)...
            if name.startswith("idle"):
                self.assertLess(p["chinDown"], 1, name)          ## ...and her chin level, not dropped (a nod drops it)

    @unittest.skipUnless(MODEL.exists(), "no avatar model here (ui/avatar/coco.vrm is git-ignored)")
    def test_a_mixamo_clip_moves_her_own_bones(self):
        self.serve_clips()
        got = self.page.evaluate("""async () => {
            const T = await import('./vendor/three-vrm-bundle.js');
            const { loadClips } = await import('./anims.js');
            const loader = new T.GLTFLoader();
            loader.register(p => new T.VRMLoaderPlugin(p));
            const vrm = (await loader.loadAsync('avatar/coco.vrm')).userData.vrm;
            T.VRMUtils.rotateVRM0(vrm);
            const lib = await loadClips(T, ['avatar/anims/idle%20-%20test.fbx', 'avatar/anims/talk%20-%20broken.fbx',
                                            'avatar/anims/Samba.fbx', 'avatar/anims/listen%20-%20test.fbx'], vrm,
                                        null, ['listen']);
            const mixer = new T.AnimationMixer(vrm.scene);
            mixer.clipAction(lib.idle[0]).play();
            mixer.setTime(0.99);
            const turn = name => {
                const q = vrm.humanoid.getNormalizedBoneNode(name).quaternion;
                return { deg: 2 * Math.acos(Math.min(1, Math.abs(q.w))) * 180 / Math.PI, y: Math.abs(q.y) };
            };
            const hips = vrm.humanoid.getNormalizedBoneNode('hips').position;
            const lower = c => c.tracks.filter(t => /Hips|Leg|Foot|Toes/.test(t.name)).length;
            return { roles: Object.keys(lib).sort(), name: lib.idle[0].name, head: turn('head'), fore: turn('rightLowerArm'),
                     neck: turn('neck'), hips: hips.length(), lowerWhole: lower(lib.idle[0]), lowerUpper: lower(lib.listen[0]),
                     upperTracks: lib.listen[0].tracks.length,
                     armL: { ...turn('leftUpperArm'), z: vrm.humanoid.getNormalizedBoneNode('leftUpperArm').quaternion.z },
                     armR: { ...turn('rightUpperArm'), z: vrm.humanoid.getNormalizedBoneNode('rightUpperArm').quaternion.z } };
        }""")
        self.assertEqual(got["roles"], ["idle", "listen"])       ## The junk file and the unnamed one are left out
        self.assertEqual(got["name"], "idle - test.fbx")
        self.assertAlmostEqual(got["head"]["deg"], 30, delta=1)   ## About the vertical, as in the file
        self.assertAlmostEqual(got["head"]["y"], 0.259, delta=0.01)
        self.assertAlmostEqual(got["fore"]["deg"], 60, delta=1)
        self.assertLess(got["neck"]["deg"], 1)
        self.assertLess(got["hips"], 2)                          ## Not thrown across the room by a sideways file
        self.assertGreater(got["lowerWhole"], 0)
        self.assertEqual(got["lowerUpper"], 0)                   ## A move laid over the base leaves her hips and legs to it...
        self.assertGreater(got["upperTracks"], 5)                ## ...and keeps her spine, head and arms
        for arm, out in ((got["armL"], 1), (got["armR"], -1)):  ## Upper arms held 5 degrees out, clear of her coat
            self.assertAlmostEqual(arm["deg"], 5, delta=0.5)
            self.assertGreater(arm["z"] * out, 0)

    @unittest.skipUnless(MODEL.exists(), "no avatar model here (ui/avatar/coco.vrm is git-ignored)")
    def test_a_turning_hand_shares_its_twist_with_the_forearm(self):
        got = self.page.evaluate("""async () => {
            const T = await import('./vendor/three-vrm-bundle.js');
            const { retargetMixamo } = await import('./anims.js');
            const loader = new T.GLTFLoader();
            loader.register(p => new T.VRMLoaderPlugin(p));
            const vrm = (await loader.loadAsync('avatar/coco.vrm')).userData.vrm;
            // A Mixamo-named skeleton in a T-pose: the right forearm bends 60 degrees and the hand turns 115 degrees
            // about the forearm (palm up)
            const root = new T.Object3D(), bone = (name, parent, x, y) => { const b = new T.Object3D(); b.name = 'mixamorig' + name;
                b.position.set(x, y, 0); parent.add(b); return b; };
            const hipsB = bone('Hips', root, 0, 100), spine = bone('Spine2', bone('Spine1', bone('Spine', hipsB, 0, 10), 0, 10), 0, 10);
            bone('Hand', bone('RightForeArm', bone('RightArm', bone('RightShoulder', spine, -5, 5), -10, 0), -25, 0), -25, 0);
            root.updateMatrixWorld(true);
            const bend = new T.Quaternion().setFromAxisAngle(new T.Vector3(0, 0, 1), Math.PI / 3);
            const palm = new T.Quaternion().setFromAxisAngle(new T.Vector3(1, 0, 0), 2.0);
            root.animations = [new T.AnimationClip('mixamo.com', 1, [
                new T.QuaternionKeyframeTrack('mixamorigRightForeArm.quaternion', [0, 1], [...bend.toArray(), ...bend.toArray()]),
                new T.QuaternionKeyframeTrack('mixamorigHand.quaternion', [0, 1], [...palm.toArray(), ...palm.toArray()])])];
            root.getObjectByName('mixamorigHand').name = 'mixamorigRightHand';
            root.animations[0].tracks[1].name = 'mixamorigRightHand.quaternion';
            const clip = retargetMixamo(T, root, vrm, 'twist');
            const n = name => vrm.humanoid.getNormalizedBoneNode(name);
            const mixer = new T.AnimationMixer(vrm.scene);
            mixer.clipAction(clip).play(); mixer.setTime(0.5); vrm.scene.updateMatrixWorld(true);
            const deg = q => 2 * Math.acos(Math.min(1, Math.abs(q.w))) * 180 / Math.PI;
            const want = bend.clone().multiply(palm);   // Where the hand faces in the file (rest is unrotated)
            const handOff = deg(n('rightHand').getWorldQuaternion(new T.Quaternion()).invert().multiply(want));
            const fore = n('rightHand').getWorldPosition(new T.Vector3()).sub(n('rightLowerArm').getWorldPosition(new T.Vector3())).normalize();
            const foreOff = fore.angleTo(new T.Vector3(-1, 0, 0).applyQuaternion(bend)) * 180 / Math.PI;
            const roll = q => Math.abs(2 * Math.atan2(q.x, q.w)) * 180 / Math.PI;   // Turn about the forearm (x)
            return { handOff, foreOff, foreRoll: roll(bend.clone().invert().multiply(n('rightLowerArm').quaternion)),
                     handRoll: roll(n('rightHand').quaternion) };
        }""")
        self.assertLess(got["handOff"], 1)                       ## The hand faces exactly where the file says
        self.assertLess(got["foreOff"], 1)                       ## The forearm points the same way: the elbow bend is kept
        self.assertAlmostEqual(got["foreRoll"], 57.3, delta=2)   ## Half the turn is the forearm's...
        self.assertAlmostEqual(got["handRoll"], 57.3, delta=2)   ## ...and half the wrist's, not all of it at the wrist

    @unittest.skipUnless(MODEL.exists(), "no avatar model here (ui/avatar/coco.vrm is git-ignored)")
    def test_a_twist_split_keeps_forearm_keys_and_turns_past_half_a_turn(self):
        got = self.page.evaluate("""async () => {
            const T = await import('./vendor/three-vrm-bundle.js');
            const { retargetMixamo } = await import('./anims.js');
            const loader = new T.GLTFLoader();
            loader.register(p => new T.VRMLoaderPlugin(p));
            const vrm = (await loader.loadAsync('avatar/coco.vrm')).userData.vrm;
            const root = new T.Object3D(), bone = (name, parent, x, y) => { const b = new T.Object3D(); b.name = 'mixamorig' + name;
                b.position.set(x, y, 0); parent.add(b); return b; };
            const hipsB = bone('Hips', root, 0, 100), spine = bone('Spine2', bone('Spine1', bone('Spine', hipsB, 0, 10), 0, 10), 0, 10);
            bone('RightHand', bone('RightForeArm', bone('RightArm', bone('RightShoulder', spine, -5, 5), -10, 0), -25, 0), -25, 0);
            root.updateMatrixWorld(true);
            const q = (x, y, z, a) => new T.Quaternion().setFromAxisAngle(new T.Vector3(x, y, z), a).toArray();
            // The forearm bends 90 degrees only at its middle key, which the hand track doesn't have; the hand turns
            // from 170 to 190 degrees about the forearm
            root.animations = [new T.AnimationClip('mixamo.com', 1, [
                new T.QuaternionKeyframeTrack('mixamorigRightForeArm.quaternion', [0, 0.5, 1], [...q(0, 0, 1, 0), ...q(0, 0, 1, Math.PI / 2), ...q(0, 0, 1, 0)]),
                new T.QuaternionKeyframeTrack('mixamorigRightHand.quaternion', [0, 1], [...q(1, 0, 0, 170 * Math.PI / 180), ...q(1, 0, 0, 190 * Math.PI / 180)])])];
            const clip = retargetMixamo(T, root, vrm, 'twist2');
            const n = name => vrm.humanoid.getNormalizedBoneNode(name);
            const mixer = new T.AnimationMixer(vrm.scene); mixer.clipAction(clip).play();
            const at = t => { mixer.setTime(t); vrm.scene.updateMatrixWorld(true);
                const fore = n('rightHand').getWorldPosition(new T.Vector3()).sub(n('rightLowerArm').getWorldPosition(new T.Vector3())).normalize();
                const hand = n('rightLowerArm').getWorldQuaternion(new T.Quaternion()).invert().multiply(n('rightHand').getWorldQuaternion(new T.Quaternion()));
                const lower = n('rightLowerArm').quaternion;
                return { bend: fore.angleTo(new T.Vector3(-1, 0, 0)) * 180 / Math.PI,
                         turn: Math.abs(2 * Math.atan2(Math.abs(lower.x), lower.w) * 180 / Math.PI) + 2 * Math.atan2(Math.abs(hand.x), Math.abs(hand.w)) * 180 / Math.PI }; };
            mixer.setTime(0); const t0 = at(0), mid = at(0.5);
            const total = (() => { mixer.setTime(0.5); vrm.scene.updateMatrixWorld(true);
                const w = n('rightHand').getWorldQuaternion(new T.Quaternion()), b = n('rightLowerArm').getWorldQuaternion(new T.Quaternion());
                const rel = new T.Quaternion().setFromAxisAngle(new T.Vector3(0, 0, 1), Math.PI / 2).invert().multiply(w);   // take the bend out
                return 2 * Math.acos(Math.min(1, Math.abs(rel.w))) * 180 / Math.PI; })();
            // With the bend (known: 90 degrees at 0.5 back to 0 at 1) taken out: the hand's whole turn in the world, and how
            // much of it the forearm and the hand each carry. An angle is folded to 0..180 (190 reads as 170).
            const angle = r => 2 * Math.acos(Math.min(1, Math.abs(r.w))) * 180 / Math.PI;
            const split = t => { mixer.setTime(t); vrm.scene.updateMatrixWorld(true);
                const unbend = new T.Quaternion().setFromAxisAngle(new T.Vector3(0, 0, 1), (t <= 0.5 ? t / 0.5 : 1 - (t - 0.5) / 0.5) * Math.PI / 2).invert();
                return { total: angle(unbend.clone().multiply(n('rightHand').getWorldQuaternion(new T.Quaternion()))),
                         fore: angle(unbend.clone().multiply(n('rightLowerArm').quaternion)), hand: angle(n('rightHand').quaternion) }; };
            return { bendMid: mid.bend, total, s5: split(0.5), s75: split(0.75), s1: split(1) };
        }""")
        self.assertAlmostEqual(got["bendMid"], 90, delta=2)      ## The forearm's own middle key is kept
        self.assertAlmostEqual(got["total"], 180, delta=3)       ## Halfway from 170 to 190 the hand is at 180, not back at 0
        self.assertAlmostEqual(got["s5"]["fore"], 90, delta=3)   ## Half the turn on the forearm...
        self.assertAlmostEqual(got["s5"]["hand"], 90, delta=3)   ## ...and half left on the hand
        self.assertAlmostEqual(got["s75"]["total"], 175, delta=3)  ## 185 degrees (folded): still turning on, no snap back past 180
        self.assertAlmostEqual(got["s1"]["total"], 170, delta=3)   ## 190 degrees (folded) at the end

    @unittest.skipUnless(MODEL.exists(), "no avatar model here (ui/avatar/coco.vrm is git-ignored)")
    def test_her_hair_and_coat_skirt_collide_with_her_body(self):
        got = self.page.evaluate("""async () => {
            const T = await import('./vendor/three-vrm-bundle.js');
            const { measureBody, addBodyColliders, addSkirtColliders, calmFrontStrands } = await import('./body.js');
            const loader = new T.GLTFLoader();
            loader.register(p => new T.VRMLoaderPlugin(p));
            const gltf = await loader.loadAsync('avatar/coco.vrm'), vrm = gltf.userData.vrm;
            T.VRMUtils.removeUnnecessaryVertices(gltf.scene);
            T.VRMUtils.rotateVRM0(vrm);
            const sb = vrm.springBoneManager, bones = measureBody(T, vrm);
            const torso = ['hips', 'spine', 'chest', 'upperChest'].flatMap(n => bones[n].sections.map(s => ({ n, ...s })));
            const gaps = ['hips', 'spine', 'chest'].map(n => bones[n].sections).flatMap(l => l.slice(1).map((s, i) => s.u - l[i].u));
            const widest = n => Math.max(0, ...bones[n].sections.map(s => s.r1));
            const before = new Set(sb.colliders);
            const hair = addBodyColliders(T, vrm, { bones });
            const ours = [...sb.colliders].filter(c => !before.has(c));
            const skirt = addSkirtColliders(T, vrm);
            const strands = calmFrontStrands(vrm);
            const white = [...sb.joints].find(j => j.bone.name === 'J_Sec_Hair1_03').settings;
            // Each capsule's radius against its section's half depth: smaller on her hips than up her spine
            const fit = n => { const raw = vrm.humanoid.getRawBoneNode(n), s = bones[n].sections[0];
                               return ours.find(c => c.parent === raw).shape.radius / Math.min(s.r1, s.r2); };
            // How far each hair joint starts inside her body (beyond its room), in her rest pose
            vrm.scene.updateMatrixWorld(true);
            const w = o => o.getWorldPosition(new T.Vector3());
            const gap = (c, p) => { const a = c.shape.offset.clone().applyMatrix4(c.matrixWorld), b = c.shape.tail.clone().applyMatrix4(c.matrixWorld);
                const ab = b.clone().sub(a), t = Math.max(0, Math.min(1, p.clone().sub(a).dot(ab) / ab.lengthSq()));
                return p.distanceTo(a.addScaledVector(ab, t)) - c.shape.radius; };
            const inside = {};
            for (const j of sb.joints) if (/Hair/.test(j.bone.name) && j.child) {
                const d = Math.min(...ours.map(c => gap(c, w(j.child)) - j.settings.hitRadius));
                if (d < 0) inside[j.bone.name] = d;
            }
            const handGroups = [...sb.joints].filter(j => /CoatSkirt/.test(j.bone.name)).map(j => j.colliderGroups.length);
            // Each hair joint gets her body once, even though a chain's joints share one list
            const bodyCopies = [...sb.joints].filter(j => /Hair/.test(j.bone.name)).map(j => j.colliderGroups.filter(g => g.colliders.some(c => ours.includes(c))).length);
            return { chest: widest('upperChest'), hips: widest('hips'), thinnest: Math.min(...torso.slice(1, -1).map(s => Math.max(s.r1, s.r2))),
                     maxGap: Math.max(...gaps), hair, skirt, added: ours.length, handGroups, inside,
                     deepest: Math.min(0, ...Object.values(inside)), strands, white: { ...white }, hipsFit: fit('hips'), bodyCopies,
                     spineFit: fit('spine') };
        }""")
        self.assertGreater(got["chest"], 0.08)                    ## Her chest and coat, measured from her mesh
        self.assertLess(got["chest"], 0.25)                      ## Not counting the seams that bend with her arms
        self.assertGreater(got["hips"], got["chest"] * 0.8)
        self.assertLess(got["maxGap"], 0.041)                    ## Her torso in one column: a slice every 4 cm, no gaps...
        self.assertGreater(got["thinnest"], 0.05)                ## ...and no thin slivers between her ribs and hips
        self.assertGreater(got["added"], 30)                     ## Capsules down her body and legs...
        self.assertEqual(got["hair"], 65)                        ## ...that every hair joint collides with
        self.assertEqual(got["skirt"], 14)                       ## Her coat skirt's joints...
        self.assertTrue(all(n == 1 for n in got["handGroups"]))  ## ...get her forearms and hands, and nothing else
        ## Hair that starts inside her: only her long back strands where they lie on her coat at her hips (the model
        ## has them in it), and her front strands' last joint, resting on her collar; none of it deep
        self.assertTrue(all(any(n.endswith(f"_{k}") for k in ("11", "12", "13", "14", "16", "17")) for n in got["inside"]),
                        got["inside"])
        self.assertGreater(got["deepest"], -0.035)
        self.assertAlmostEqual(got["hipsFit"], 0.92, places=3)   ## Her hips/legs slightly inside p5..p95 outline...
        self.assertAlmostEqual(got["spineFit"], 1, places=3)     ## ...her torso above them full size
        self.assertEqual(got["strands"], 65)                     ## Every hair joint gets cohesive calm drag/stiffness...
        self.assertAlmostEqual(got["white"]["dragForce"], 0.80, places=3)   ## ...front strands hang heavier and swing less
        self.assertAlmostEqual(got["white"]["gravityPower"], 0.20, places=3)
        self.assertAlmostEqual(got["white"]["stiffness"], 0.4, places=3)    ## (their stiffness is the model's)
        self.assertLess(got["white"]["hitRadius"], 0.02)         ## ...no longer inflated to 0.055 or hairRoom
        self.assertEqual(set(got["bodyCopies"]), {1})            ## Her body once per hair joint, not once per joint in its chain

    @unittest.skipUnless(MODEL.exists(), "no avatar model here (ui/avatar/coco.vrm is git-ignored)")
    def test_with_clips_she_plays_one_for_what_shes_doing(self):
        self.serve_clips()
        got = self.page.evaluate("""async () => {
            document.body.innerHTML = '<canvas style="width:340px;height:720px"></canvas>';
            const { startAvatar } = await import('./avatar.js');
            const av = await startAvatar(document.querySelector('canvas'), 'avatar/coco.vrm',
                { clips: ['avatar/anims/idle%20-%20one.fbx', 'avatar/anims/idle%20-%20two.fbx', 'avatar/anims/Thinking.fbx',
                          'avatar/anims/talk%20-%20shrug.fbx', 'avatar/anims/walk%20-%20later.fbx'] });
            const wait = ms => new Promise(r => setTimeout(r, ms));
            await wait(600);
            const idle = av.body;
            av.setState('thinking');
            await wait(1600);
            const thinking = av.body;
            // Held: the mixer stops writing bones whose value didn't change, so what's added on top must not pile up
            // or wipe the clip's own pose (the test clip turns her head 30 degrees)
            const turn = () => { const q = av.vrm.humanoid.getNormalizedBoneNode('head').quaternion; return 2 * Math.acos(Math.min(1, Math.abs(q.w))) * 180 / Math.PI; };
            const arm = () => av.vrm.humanoid.getNormalizedBoneNode('leftUpperArm').quaternion.clone();
            const head1 = turn(), arm1 = arm();
            await wait(800);
            const held = { head1, head2: turn(), armDrift: 2 * Math.acos(Math.min(1, Math.abs(arm1.dot(arm())))) * 180 / Math.PI };
            av.setState('speaking');   // Stands in an idle, a gesture now and then
            let gesture = null;
            for (let i = 0; i < 40 && !gesture; i++) { await wait(100); gesture = av.body.accent; }
            return { clips: av.clips, idle, thinking, held, speaking: av.body, gesture, frames: av.frames };
        }""")
        self.assertEqual(sorted(got["clips"]["idle"]), ["idle - one.fbx", "idle - two.fbx"])
        self.assertEqual(got["clips"]["think"], ["Thinking.fbx"])
        self.assertIn("walk", got["clips"])                      ## Stage 4 roaming loads walk clips now
        self.assertEqual(got["idle"]["role"], "idle")
        self.assertEqual(got["thinking"]["role"], "think")
        self.assertTrue(got["thinking"]["held"])                 ## Stopped and held, not played through
        self.assertGreater(got["held"]["head1"], 20)            ## The clip's head turn stays while held...
        self.assertGreater(got["held"]["head2"], 20)
        self.assertLess(got["held"]["armDrift"], 1)              ## ...and nothing creeps (degrees over 0.8 s)
        self.assertEqual(got["speaking"]["role"], "idle")
        self.assertNotEqual(got["speaking"]["clip"], got["idle"]["clip"])   ## A different idle from last time
        self.assertEqual(got["gesture"], "talk - shrug.fbx")    ## Within 4 s of starting to talk
        self.assertGreater(got["frames"], 1)

    @unittest.skipUnless(MODEL.exists(), "no avatar model here (ui/avatar/coco.vrm is git-ignored)")
    def test_without_an_idle_clip_she_keeps_her_hand_made_pose(self):
        self.serve_clips()
        got = self.page.evaluate("""async () => {
            document.body.innerHTML = '<canvas style="width:340px;height:720px"></canvas>';
            const { startAvatar } = await import('./avatar.js');
            const av = await startAvatar(document.querySelector('canvas'), 'avatar/coco.vrm',
                { clips: ['avatar/anims/Thinking.fbx', 'avatar/anims/talk%20-%20shrug.fbx'] });
            const wait = ms => new Promise(r => setTimeout(r, ms));
            await wait(400); av.setState('thinking'); await wait(800);
            const thinking = av.body;
            av.setState('tool'); await wait(400);
            // Her upper arm hangs (hand-made pose), not out sideways in the T-pose
            const a = av.vrm.humanoid.getNormalizedBoneNode('leftUpperArm').quaternion;
            return { thinking, tool: av.body, armDown: 2 * Math.acos(Math.min(1, Math.abs(a.w))) * 180 / Math.PI };
        }""")
        self.assertIsNone(got["thinking"])                       ## No clip to stand in, so no held thinking clip either
        self.assertIsNone(got["tool"])
        self.assertGreater(got["armDown"], 30)

    def test_hair_colliders_on_a_model_without_spring_bones_do_nothing(self):
        got = self.page.evaluate("""async () => {
            const T = await import('./vendor/three-vrm-bundle.js');
            const { addBodyColliders, addSkirtColliders, calmFrontStrands, springFrontStrands } = await import('./body.js');
            const vrm = { scene: new T.Object3D(), humanoid: {}, springBoneManager: null };   // nothing to measure either
            return [addBodyColliders(T, vrm), addSkirtColliders(T, vrm), calmFrontStrands(vrm), springFrontStrands(T, vrm)];
        }""")
        self.assertEqual(got, [0, 0, 0, 0])

    @unittest.skipUnless(MODEL.exists(), "no avatar model here (ui/avatar/coco.vrm is git-ignored)")
    def test_her_long_white_strands_hang_on_springs_from_her_chin(self):
        got = self.page.evaluate("""async () => {
            const T = await import('./vendor/three-vrm-bundle.js');
            const { springFrontStrands, addBodyColliders, addSkirtColliders } = await import('./body.js');
            const loader = new T.GLTFLoader();
            loader.register(p => new T.VRMLoaderPlugin(p));
            const gltf = await loader.loadAsync('avatar/coco.vrm'), vrm = gltf.userData.vrm;
            T.VRMUtils.removeUnnecessaryVertices(gltf.scene);
            T.VRMUtils.combineSkeletons(gltf.scene);   // As the page loads her: her meshes share one skeleton
            T.VRMUtils.rotateVRM0(vrm);
            const sb = vrm.springBoneManager, H = vrm.humanoid, head = H.getRawBoneNode('head');
            vrm.scene.updateMatrixWorld(true);
            const chin = head.getWorldPosition(new T.Vector3()).y - 0.03;
            // Every vertex of the white strands' mesh, where it is, and how much of it her head holds below her chin
            const white = []; vrm.scene.traverse(m => { if (m.isSkinnedMesh && /HAIR_02/.test((m.material[0] || m.material).name)) white.push(m); });
            const v = new T.Vector3();
            const snap = () => white.flatMap(m => { const out = []; for (let i = 0; i < m.geometry.attributes.position.count; i++) { m.getVertexPosition(i, v); m.localToWorld(v); out.push(v.toArray()); } return out; });
            const headHeld = () => { let n = 0; for (const m of white) { const g = m.geometry, si = g.attributes.skinIndex, sw = g.attributes.skinWeight, hi = m.skeleton.bones.indexOf(head);
                for (let i = 0; i < g.attributes.position.count; i++) { m.getVertexPosition(i, v); m.localToWorld(v); if (v.y >= chin - 0.05 || v.y < chin - 0.3) continue;
                    let w = 0; for (let k = 0; k < 4; k++) if (si.getComponent(i, k) === hi) w += sw.getComponent(i, k); if (w > 0.5) n++; } } return n; };
            const a = snap(), heldBefore = headHeld();
            const added = springFrontStrands(T, vrm);
            vrm.scene.updateMatrixWorld(true);
            const b = snap(), heldAfter = headHeld();
            const moved = Math.max(...a.map((p, i) => Math.hypot(p[0] - b[i][0], p[1] - b[i][1], p[2] - b[i][2])));
            const segs = [...sb.joints].filter(j => /_seg\\d+$/.test(j.bone.name));
            const root3 = [...sb.joints].find(j => /^J_Sec_Hair1_03_seg1$/.test(j.bone.name));
            const w = o => o.getWorldPosition(new T.Vector3());
            const segLens = segs.map(j => j.child ? w(j.bone).distanceTo(w(j.child)) : j.initialLocalChildPosition.length());
            // Her forearms and hands, sized from her sleeve and hand vertices, in the strands' collider groups
            const arms = root3.colliderGroups.find(g => g.colliders.length === 4 && g.colliders.every(c => c.shape.tail));
            const armBones = arms ? arms.colliders.map(c => c.parent.name) : [];
            // Each strand's guard: a slim capsule on the first segment of the brown lock beside it, last in its groups
            const locks = ['J_Sec_Hair1_03_seg1', 'J_Sec_Hair1_04_seg1'].map(n => { const g = [...sb.joints].find(j => j.bone.name === n).colliderGroups;
                return g.filter(x => x.colliders.length === 1 && /^J_Sec_Hair1_\\d+$/.test(x.colliders[0].parent.name)).map(x => [x.colliders[0].parent.name, x.colliders[0].shape.radius]); });
            const bodyN = addBodyColliders(T, vrm);
            addSkirtColliders(T, vrm);
            const lockLast = ['J_Sec_Hair1_03_seg1', 'J_Sec_Hair1_04_seg1'].every(n => { const g = [...sb.joints].find(j => j.bone.name === n).colliderGroups;
                return /^J_Sec_Hair1_\\d+$/.test(g[g.length - 1].colliders[0].parent.name); });
            const lockSelf = [...sb.joints].filter(j => /^J_Sec_Hair\\d+_0[12]$/.test(j.bone.name)).some(j => j.colliderGroups.some(g => g.colliders.some(c => /^J_Sec_Hair\\d+_0[12]$/.test(c.parent.name))));
            const skirtGetsStrandArms = [...sb.joints].filter(j => /CoatSkirt/.test(j.bone.name))
                .some(j => j.colliderGroups.some(g => g.colliders.some(c => arms && arms.colliders.includes(c))));
            const rootOf = j => [...sb.joints].find(r => r.bone.name === j.bone.name.replace(/_seg\\d+$/, '_seg1'));
            const sameSpace = segs.every(j => j.center && j.center === rootOf(j).center);
            const shared = segs.every(j => j.colliderGroups === rootOf(j).colliderGroups);
            const oldLeft = [...sb.joints].filter(j => /^J_Sec_Hair\\d+_0[34]$/.test(j.bone.name)).length;
            return { added, moved, heldBefore, heldAfter, oldLeft, segLens, radii: segs.map(j => j.settings.hitRadius),
                     rootParent: root3.bone.parent.name, armBones, shared, bodyN, skirtGetsStrandArms, sameSpace, locks, lockLast, lockSelf, again: springFrontStrands(T, vrm) };
        }""")
        self.assertGreaterEqual(got["added"], 10)                ## Dense unified chains from chin to tip
        self.assertEqual(got["oldLeft"], 0)                      ## Old sparse chain joints removed (no double sim)
        self.assertEqual(got["rootParent"], "J_Bip_C_Head")      ## Each chain hangs directly from her head
        self.assertLess(got["moved"], 1e-4)                      ## Nothing moves when she loads...
        self.assertGreater(got["heldBefore"], 100)               ## ...but the strand below her chin, fixed to her head before...
        self.assertEqual(got["heldAfter"], 0)                    ## ...now hangs on its joints
        self.assertTrue(all(0.045 <= l <= 0.085 for l in got["segLens"]), got["segLens"])   ## ~5-8 cm segments
        self.assertTrue(all(0.008 <= r <= 0.015 for r in got["radii"]), got["radii"])       ## Real strand thickness
        self.assertEqual(sorted(got["armBones"]), sorted(["J_Bip_L_LowerArm", "J_Bip_L_Hand", "J_Bip_R_LowerArm", "J_Bip_R_Hand"]))
        self.assertTrue(got["shared"])                           ## The chain joints share one collider group list
        self.assertGreater(got["bodyN"], 70)                     ## Her body colliders reach the new joints too
        self.assertEqual(got["again"], 0)                        ## Running it twice adds nothing
        self.assertTrue(got["sameSpace"])                        ## Simulated in the same space as the rest of their chain
        self.assertFalse(got["skirtGetsStrandArms"])             ## Her coat skirt keeps the model's own hand colliders
        self.assertTrue(all(len(l) == 1 and 0.008 <= l[0][1] <= 0.015 for l in got["locks"]), got["locks"])
        self.assertTrue(got["lockLast"])                         ## off the brown lock beside it, after her body,
        self.assertFalse(got["lockSelf"])                        ## and the lock itself isn't pushed by its own guard

    def test_coat_cloth_xpbd_prevents_thigh_clipping(self):
        """createCoatCloth runs XPBD vertex cloth on the lower coat with full-radius capsules and hair separation."""
        got = self.page.evaluate("""async () => {
            const T = await import('./vendor/three-vrm-bundle.js');
            const { addBodyColliders, addSkirtColliders, calmFrontStrands, createSpringStepper, springFrontStrands } = await import('./body.js');
            const { createCoatCloth } = await import('./coat_cloth.js');
            const loader = new T.GLTFLoader();
            loader.register(p => new T.VRMLoaderPlugin(p));
            const vrm = (await loader.loadAsync('./avatar/coco.vrm')).userData.vrm;
            T.VRMUtils.removeUnnecessaryVertices(vrm.scene);
            if (T.VRMUtils.combineSkeletons) T.VRMUtils.combineSkeletons(vrm.scene);
            T.VRMUtils.rotateVRM0(vrm);
            vrm.scene.updateMatrixWorld(true);
            springFrontStrands(T, vrm);
            addBodyColliders(T, vrm);
            addSkirtColliders(T, vrm);
            calmFrontStrands(vrm);
            const springs = createSpringStepper(vrm);
            const cloth = createCoatCloth(T, vrm);
            springs.settle(0.5);
            cloth.settle(0.8, true);
            const pushed = cloth.pushHair();
            return {
                verts: cloth.vertexCount,
                particles: cloth.particleCount,
                stretch: cloth.stretchCount,
                bend: cloth.bendCount,
                capsules: cloth.capsuleCount,
                restPens: cloth.countLegPenetrations(),
                pushed,
            };
        }""")
        self.assertGreater(got["verts"], 300)                    ## Lower coat skirt vertices
        self.assertGreater(got["stretch"], 500)                  ## Real mesh edge constraints
        self.assertGreater(got["bend"], 500)                     ## Real bending constraints
        self.assertGreaterEqual(got["capsules"], 10)             ## Full-radius body/leg/arm capsules
        self.assertLessEqual(got["restPens"], 3)                 ## Clean standing separation

    @unittest.skipUnless(MODEL.exists(), "no avatar model here (ui/avatar/coco.vrm is git-ignored)")
    def test_unified_physics_stability_and_velocity_neutral_push_hair(self):
        """createPhysics unifies hair + coat cloth at 1/120 s, retires CoatSkirt, clamps jitter, and keeps pushHair velocity-neutral."""
        got = self.page.evaluate("""async () => {
            const T = await import('./vendor/three-vrm-bundle.js');
            const { createPhysics } = await import('./physics.js');
            const loader = new T.GLTFLoader();
            loader.register(p => new T.VRMLoaderPlugin(p));
            const vrm = (await loader.loadAsync('./avatar/coco.vrm')).userData.vrm;
            T.VRMUtils.removeUnnecessaryVertices(vrm.scene);
            if (T.VRMUtils.combineSkeletons) T.VRMUtils.combineSkeletons(vrm.scene);
            T.VRMUtils.rotateVRM0(vrm);
            vrm.scene.updateMatrixWorld(true);

            const physics = createPhysics(T, vrm);
            physics.settle(0.8, true);
            const initStats = physics.stats();
            const remainingSkirt = [...vrm.springBoneManager.joints].filter(j => /CoatSkirt/.test(j.bone.name)).length;
            const standingPens = physics.countLegPenetrations();
            const standingStretch = physics.maxStretchRatio();
            const standingNaN = physics.hasNaN();

            // Variable frame-delta jitter/hitch stress test
            const dts = [1/120, 1/30, 0.05, 0.1, 1/60, 0.08, 1/24];
            let maxSubstepsSeen = 0;
            let maxJitterStretch = 0;
            let jitterNaN = false;
            const lLeg = vrm.humanoid.getNormalizedBoneNode('leftUpperLeg');
            const rLeg = vrm.humanoid.getNormalizedBoneNode('rightUpperLeg');
            for (let i = 0; i < dts.length; i++) {
                const swing = (i % 2 === 0 ? 0.25 : -0.25);
                if (lLeg) lLeg.rotation.x = swing;
                if (rLeg) rLeg.rotation.x = -swing;
                vrm.humanoid.update();
                vrm.scene.updateMatrixWorld(true);
                const sub = physics.step(dts[i]);
                maxSubstepsSeen = Math.max(maxSubstepsSeen, sub);
                maxJitterStretch = Math.max(maxJitterStretch, physics.maxStretchRatio());
                if (physics.hasNaN()) jitterNaN = true;
            }

            // Walking pose check (swung legs)
            if (lLeg) lLeg.rotation.x = 0.45;
            if (rLeg) rLeg.rotation.x = -0.45;
            vrm.humanoid.update();
            vrm.scene.updateMatrixWorld(true);
            for (let i = 0; i < 30; i++) physics.step(1 / 60);
            const walkPens = physics.countLegPenetrations();
            const walkStretch = physics.maxStretchRatio();
            const walkNaN = physics.hasNaN();

            // Check velocity-neutral pushHair(): place a hair joint inside the coat shell with a small velocity
            const cloth = physics.coatCloth;
            const hairJoint = [...vrm.springBoneManager.joints].find(j => /Hair/.test(j.bone.name) && j._currentTail && j._prevTail);
            let pushed = 0, velDelta = -1;
            if (hairJoint && cloth) {
                const hips = vrm.humanoid.getRawBoneNode('hips');
                const targetWorld = hips.getWorldPosition(new T.Vector3()).add(new T.Vector3(0.01, -0.05, 0.01));
                const toLocal = m => hairJoint.center
                    ? targetWorld.clone().applyMatrix4(hairJoint._getMatrixWorldToCenter ? hairJoint._getMatrixWorldToCenter() : new T.Matrix4())
                    : targetWorld.clone();
                const insidePos = toLocal();
                hairJoint._currentTail.copy(insidePos);
                hairJoint._prevTail.copy(insidePos).add(new T.Vector3(0.002, -0.001, 0.001));
                const speedBefore = hairJoint._currentTail.distanceTo(hairJoint._prevTail);
                pushed = cloth.pushHair();
                const speedAfter = hairJoint._currentTail.distanceTo(hairJoint._prevTail);
                velDelta = Math.abs(speedAfter - speedBefore);
            }

            // Teleport guard check
            const hipsNorm = vrm.humanoid.getNormalizedBoneNode('hips');
            const resetsBefore = physics.stats().teleportResets;
            if (hipsNorm) {
                hipsNorm.position.x += 0.5;
                vrm.humanoid.update();
                vrm.scene.updateMatrixWorld(true);
                physics.step(1 / 60);
            }
            const resetsAfter = physics.stats().teleportResets;
            const postTeleportNaN = physics.hasNaN();
            const postTeleportStretch = physics.maxStretchRatio();

            return {
                initStats,
                capsuleLen: physics.capsules.length,
                remainingSkirt,
                standingPens,
                standingStretch,
                standingNaN,
                maxSubstepsSeen,
                maxJitterStretch,
                jitterNaN,
                walkPens,
                walkStretch,
                walkNaN,
                pushed,
                velDelta,
                resetsBefore,
                resetsAfter,
                postTeleportNaN,
                postTeleportStretch,
            };
        }""")
        self.assertTrue(got["initStats"]["hasCloth"])
        self.assertGreaterEqual(got["initStats"]["deactivatedCoatJoints"], 14)
        self.assertEqual(got["remainingSkirt"], 0)
        self.assertGreaterEqual(got["capsuleLen"], 10)
        self.assertFalse(got["standingNaN"])
        self.assertLessEqual(got["standingPens"], 3)
        self.assertLessEqual(got["standingStretch"], 1.25)
        self.assertLessEqual(got["maxSubstepsSeen"], 8)
        self.assertLessEqual(got["maxJitterStretch"], 1.25)
        self.assertFalse(got["jitterNaN"])
        self.assertLessEqual(got["walkPens"], 5)
        self.assertLessEqual(got["walkStretch"], 1.25)
        self.assertFalse(got["walkNaN"])
        self.assertGreaterEqual(got["pushed"], 1)
        self.assertLess(got["velDelta"], 1e-5)
        self.assertGreater(got["resetsAfter"], got["resetsBefore"])
        self.assertFalse(got["postTeleportNaN"])
        self.assertLessEqual(got["postTeleportStretch"], 1.25)

    def _synthetic_vrm_js(self):
        """JS helper that builds a genuine VRM 1.0 model via GLTFLoader + VRMLoaderPlugin, with front white strands,
        a neighboring brown lock, back hair, torso/neck/shoulder-blade/hip-outlier geometry, and sleeves/hands."""
        return """
        async function loadSyntheticVRM(T) {
            // Node list: local translations from parent
            const nodes = [];
            const addNode = (name, parent, t) => {
                const idx = nodes.length;
                const n = { name, translation: t };
                nodes.push(n);
                if (parent >= 0) {
                    nodes[parent].children = nodes[parent].children || [];
                    nodes[parent].children.push(idx);
                }
                return idx;
            };
            const root = addNode('Root', -1, [0, 0, 0]);
            const hips = addNode('J_Bip_C_Hips', root, [0, 0.90, 0]);
            const spine = addNode('J_Bip_C_Spine', hips, [0, 0.12, 0]);
            const chest = addNode('J_Bip_C_Chest', spine, [0, 0.14, 0]);
            const upperChest = addNode('J_Bip_C_UpperChest', chest, [0, 0.14, 0]);
            const neck = addNode('J_Bip_C_Neck', upperChest, [0, 0.12, 0]);
            const head = addNode('J_Bip_C_Head', neck, [0, 0.10, 0]);
            const lSh = addNode('J_Bip_L_Shoulder', upperChest, [0.05, 0.10, 0]);
            const lUA = addNode('J_Bip_L_UpperArm', lSh, [0.11, 0, 0]);
            const lLA = addNode('J_Bip_L_LowerArm', lUA, [0.22, 0, 0]);
            const lHa = addNode('J_Bip_L_Hand', lLA, [0.22, 0, 0]);
            const lKn = addNode('J_Bip_L_MiddleProximal', lHa, [0.08, 0, 0]);
            const rSh = addNode('J_Bip_R_Shoulder', upperChest, [-0.05, 0.10, 0]);
            const rUA = addNode('J_Bip_R_UpperArm', rSh, [-0.11, 0, 0]);
            const rLA = addNode('J_Bip_R_LowerArm', rUA, [-0.22, 0, 0]);
            const rHa = addNode('J_Bip_R_Hand', rLA, [-0.22, 0, 0]);
            const rKn = addNode('J_Bip_R_MiddleProximal', rHa, [-0.08, 0, 0]);
            const lUL = addNode('J_Bip_L_UpperLeg', hips, [0.09, -0.05, 0]);
            const lLL = addNode('J_Bip_L_LowerLeg', lUL, [0, -0.40, 0]);
            const lFt = addNode('J_Bip_L_Foot', lLL, [0, -0.40, 0]);
            const rUL = addNode('J_Bip_R_UpperLeg', hips, [-0.09, -0.05, 0]);
            const rLL = addNode('J_Bip_R_LowerLeg', rUL, [0, -0.40, 0]);
            const rFt = addNode('J_Bip_R_Foot', rLL, [0, -0.40, 0]);
            // Front white strand (03, left): root starts below chin (head.y - 0.03 = 1.49), 3x 10cm segments down
            const s3a = addNode('J_Sec_Hair1_03', head, [0.08, -0.18, 0.09]);
            const s3b = addNode('J_Sec_Hair1_03_b', s3a, [0, -0.10, 0]);
            const s3c = addNode('J_Sec_Hair1_03_c', s3b, [0, -0.10, 0]);
            const s3d = addNode('J_Sec_Hair1_03_d', s3c, [0, -0.10, 0]);
            // Neighboring brown lock (01)
            const b1a = addNode('J_Sec_Hair1_01', head, [0.11, -0.05, 0.07]);
            const b1b = addNode('J_Sec_Hair1_01_b', b1a, [0, -0.12, 0]);
            // Back hair (05)
            const k5a = addNode('J_Sec_Hair1_05', head, [0, -0.04, -0.10]);
            const k5b = addNode('J_Sec_Hair1_05_b', k5a, [0, -0.14, 0]);
            const k5c = addNode('J_Sec_Hair1_05_c', k5b, [0, -0.14, 0]);

            // Compute world positions of every node
            const parentOf = new Array(nodes.length).fill(-1);
            nodes.forEach((n, i) => (n.children || []).forEach(c => parentOf[c] = i));
            const wp = nodes.map((_, i) => {
                let x = 0, y = 0, z = 0;
                for (let k = i; k >= 0; k = parentOf[k]) {
                    x += nodes[k].translation[0]; y += nodes[k].translation[1]; z += nodes[k].translation[2];
                }
                return [x, y, z];
            });

            const skinJoints = [hips, spine, chest, upperChest, neck, head,
                                lSh, lUA, lLA, lHa, lKn, rSh, rUA, rLA, rHa, rKn,
                                lUL, lLL, lFt, rUL, rLL, rFt,
                                s3a, s3b, s3c, s3d, b1a, b1b, k5a, k5b, k5c];
            const jIdx = n => skinJoints.indexOf(n);

            // Geometry builder: positions, joints (4x u16), weights (4x f32), indices (u16)
            const pos = [], joi = [], wei = [], ind = [];
            const addV = (p, js, ws) => {
                const i = pos.length / 3;
                pos.push(p[0], p[1], p[2]);
                joi.push(js[0] ?? 0, js[1] ?? 0, js[2] ?? 0, js[3] ?? 0);
                wei.push(ws[0] ?? 0, ws[1] ?? 0, ws[2] ?? 0, ws[3] ?? 0);
                return i;
            };
            const addTubeY = (cx, cz, yTop, yBot, rings, sides, r, weightFn) => {
                const base = [];
                for (let iy = 0; iy <= rings; iy++) {
                    const y = yTop + (yBot - yTop) * (iy / rings);
                    const ring = [];
                    for (let ix = 0; ix < sides; ix++) {
                        const a = ix / sides * Math.PI * 2;
                        const [js, ws] = weightFn(y, Math.cos(a), Math.sin(a));
                        ring.push(addV([cx + Math.cos(a) * r, y, cz + Math.sin(a) * r], js, ws));
                    }
                    base.push(ring);
                }
                for (let iy = 0; iy < rings; iy++) for (let ix = 0; ix < sides; ix++) {
                    const nx = (ix + 1) % sides;
                    const a = base[iy][ix], b = base[iy][nx], c = base[iy + 1][ix], d = base[iy + 1][nx];
                    ind.push(a, c, b, b, c, d);
                }
            };
            const addTubeX = (x0, x1, cy, cz, rings, sides, r, weightFn) => {
                const base = [];
                for (let ix = 0; ix <= rings; ix++) {
                    const x = x0 + (x1 - x0) * (ix / rings);
                    const ring = [];
                    for (let ia = 0; ia < sides; ia++) {
                        const a = ia / sides * Math.PI * 2;
                        const [js, ws] = weightFn(x);
                        ring.push(addV([x, cy + Math.cos(a) * r, cz + Math.sin(a) * r], js, ws));
                    }
                    base.push(ring);
                }
                for (let ix = 0; ix < rings; ix++) for (let ia = 0; ia < sides; ia++) {
                    const na = (ia + 1) % sides;
                    const a = base[ix][ia], b = base[ix][na], c = base[ix + 1][ia], d = base[ix + 1][na];
                    ind.push(a, c, b, b, c, d);
                }
            };

            // Front white strand tube (r = 0.011 m): from chin (1.50) to tip (1.04)
            // Above s3a.y (1.34) weighted 100% to head; below s3a.y weighted to s3a/s3b/s3c/s3d
            const sp3 = wp[s3a];
            addTubeY(sp3[0], sp3[2], 1.50, 1.04, 24, 6, 0.011, (y) => {
                if (y > sp3[1]) return [[jIdx(head)], [1]];
                if (y > wp[s3b][1]) return [[jIdx(s3a)], [1]];
                if (y > wp[s3c][1]) return [[jIdx(s3b)], [1]];
                return [[jIdx(s3c)], [1]];
            });
            // Brown lock tube (r = 0.012 m)
            const bp1 = wp[b1a];
            addTubeY(bp1[0], bp1[2], bp1[1], wp[b1b][1], 8, 6, 0.012, () => [[jIdx(b1a)], [1]]);
            // Back hair tube (r = 0.012 m)
            const kp5 = wp[k5a];
            addTubeY(kp5[0], kp5[2], kp5[1], wp[k5c][1], 8, 6, 0.012, () => [[jIdx(k5a)], [1]]);

            // Torso + neck cylinder (r = 0.12 torso, 0.055 neck). Back vertices at upperChest blend 20% to shoulder
            addTubeY(0, 0, 1.48, 0.90, 20, 12, 0.12, (y, cx, cz) => {
                if (y > 1.40) return [[jIdx(neck)], [1]];
                if (y > 1.28 && cz < -0.3) return [[jIdx(upperChest), jIdx(cx >= 0 ? lSh : rSh)], [0.8, 0.2]];
                if (y > 1.24) return [[jIdx(upperChest)], [1]];
                if (y > 1.12) return [[jIdx(chest)], [1]];
                if (y > 1.00) return [[jIdx(spine)], [1]];
                return [[jIdx(hips)], [1]];
            });
            // Hip corner outliers (2 far vertices at y=0.92; <5% of slice so p5..p95 trims them)
            for (const sx of [-1, 1]) {
                addV([sx * 0.22, 0.92, 0], [jIdx(hips)], [1]);
            }
            // Shoulder-blade tubes along leftShoulder and rightShoulder (r = 0.045)
            addTubeX(wp[lSh][0], wp[lUA][0], wp[lSh][1], wp[lSh][2], 4, 8, 0.045, () => [[jIdx(lSh)], [1]]);
            addTubeX(wp[rSh][0], wp[rUA][0], wp[rSh][1], wp[rSh][2], 4, 8, 0.045, () => [[jIdx(rSh)], [1]]);
            // Sleeves (r = 0.025) and hands (r = 0.018) on both sides
            addTubeX(wp[lLA][0], wp[lHa][0], wp[lLA][1], wp[lLA][2], 6, 8, 0.025, () => [[jIdx(lLA)], [1]]);
            addTubeX(wp[lHa][0], wp[lKn][0] + 0.03, wp[lHa][1], wp[lHa][2], 4, 8, 0.018, () => [[jIdx(lHa)], [1]]);
            addTubeX(wp[rLA][0], wp[rHa][0], wp[rLA][1], wp[rLA][2], 6, 8, 0.025, () => [[jIdx(rLA)], [1]]);
            addTubeX(wp[rHa][0], wp[rKn][0] - 0.03, wp[rHa][1], wp[rHa][2], 4, 8, 0.018, () => [[jIdx(rHa)], [1]]);

            // Pack binary buffer (4-byte aligned chunks)
            const fPos = new Float32Array(pos);
            const uJoi = new Uint16Array(joi);
            const fWei = new Float32Array(wei);
            const uInd = new Uint16Array(ind);
            const fIBM = new Float32Array(skinJoints.length * 16);
            skinJoints.forEach((ni, k) => {
                const o = k * 16;
                fIBM[o] = fIBM[o + 5] = fIBM[o + 10] = fIBM[o + 15] = 1;
                fIBM[o + 12] = -wp[ni][0]; fIBM[o + 13] = -wp[ni][1]; fIBM[o + 14] = -wp[ni][2];
            });
            const chunks = [fPos, uJoi, fWei, uInd, fIBM];
            const byteLens = chunks.map(a => a.byteLength);
            const offsets = [];
            let total = 0;
            for (const bl of byteLens) { offsets.push(total); total += (bl + 3) & ~3; }
            const buf = new Uint8Array(total);
            chunks.forEach((a, i) => buf.set(new Uint8Array(a.buffer), offsets[i]));
            let bin = '';
            for (let i = 0; i < buf.length; i++) bin += String.fromCharCode(buf[i]);
            const dataUri = 'data:application/octet-stream;base64,' + btoa(bin);

            const minP = [Infinity, Infinity, Infinity], maxP = [-Infinity, -Infinity, -Infinity];
            for (let i = 0; i < fPos.length; i += 3) for (let k = 0; k < 3; k++) {
                minP[k] = Math.min(minP[k], fPos[i + k]); maxP[k] = Math.max(maxP[k], fPos[i + k]);
            }
            const humanBones = {
                hips: { node: hips }, spine: { node: spine }, chest: { node: chest }, upperChest: { node: upperChest },
                neck: { node: neck }, head: { node: head },
                leftShoulder: { node: lSh }, leftUpperArm: { node: lUA }, leftLowerArm: { node: lLA }, leftHand: { node: lHa }, leftMiddleProximal: { node: lKn },
                rightShoulder: { node: rSh }, rightUpperArm: { node: rUA }, rightLowerArm: { node: rLA }, rightHand: { node: rHa }, rightMiddleProximal: { node: rKn },
                leftUpperLeg: { node: lUL }, leftLowerLeg: { node: lLL }, leftFoot: { node: lFt },
                rightUpperLeg: { node: rUL }, rightLowerLeg: { node: rLL }, rightFoot: { node: rFt },
            };
            const gltfJson = {
                asset: { version: '2.0' },
                extensionsUsed: ['VRMC_vrm', 'VRMC_springBone'],
                scene: 0,
                scenes: [{ nodes: [root, nodes.length] }],
                nodes: [...nodes, { name: 'BodyMesh', mesh: 0, skin: 0 }],
                meshes: [{ primitives: [{ attributes: { POSITION: 0, JOINTS_0: 1, WEIGHTS_0: 2 }, indices: 3 }] }],
                skins: [{ inverseBindMatrices: 4, joints: skinJoints, skeleton: root }],
                buffers: [{ uri: dataUri, byteLength: total }],
                bufferViews: [
                    { buffer: 0, byteOffset: offsets[0], byteLength: byteLens[0], target: 34962 },
                    { buffer: 0, byteOffset: offsets[1], byteLength: byteLens[1], target: 34962 },
                    { buffer: 0, byteOffset: offsets[2], byteLength: byteLens[2], target: 34962 },
                    { buffer: 0, byteOffset: offsets[3], byteLength: byteLens[3], target: 34963 },
                    { buffer: 0, byteOffset: offsets[4], byteLength: byteLens[4] },
                ],
                accessors: [
                    { bufferView: 0, componentType: 5126, count: fPos.length / 3, type: 'VEC3', min: minP, max: maxP },
                    { bufferView: 1, componentType: 5123, count: uJoi.length / 4, type: 'VEC4' },
                    { bufferView: 2, componentType: 5126, count: fWei.length / 4, type: 'VEC4' },
                    { bufferView: 3, componentType: 5123, count: uInd.length, type: 'SCALAR' },
                    { bufferView: 4, componentType: 5126, count: skinJoints.length, type: 'MAT4' },
                ],
                extensions: {
                    VRMC_vrm: {
                        specVersion: '1.0',
                        meta: { name: 'Synthetic', authors: ['test'], licenseUrl: 'https://vrm.dev/licenses/1.0/' },
                        humanoid: { humanBones },
                    },
                    VRMC_springBone: {
                        specVersion: '1.0',
                        springs: [
                            { name: 'FrontWhite', joints: [
                                { node: s3a, hitRadius: 0.01, stiffness: 0.4, gravityPower: 0, gravityDir: [0, -1, 0], dragForce: 0.4 },
                                { node: s3b, hitRadius: 0.01, stiffness: 0.4, gravityPower: 0, gravityDir: [0, -1, 0], dragForce: 0.4 },
                                { node: s3c, hitRadius: 0.01, stiffness: 0.4, gravityPower: 0, gravityDir: [0, -1, 0], dragForce: 0.4 },
                                { node: s3d, hitRadius: 0.01, stiffness: 0.4, gravityPower: 0, gravityDir: [0, -1, 0], dragForce: 0.4 },
                            ]},
                            { name: 'BrownLock', joints: [
                                { node: b1a, hitRadius: 0.01, stiffness: 0.5, gravityPower: 0, gravityDir: [0, -1, 0], dragForce: 0.4 },
                                { node: b1b, hitRadius: 0.01, stiffness: 0.5, gravityPower: 0, gravityDir: [0, -1, 0], dragForce: 0.4 },
                            ]},
                            { name: 'BackHair', joints: [
                                { node: k5a, hitRadius: 0.01, stiffness: 0.4, gravityPower: 0.1, gravityDir: [0, -1, 0], dragForce: 0.4 },
                                { node: k5b, hitRadius: 0.01, stiffness: 0.4, gravityPower: 0.1, gravityDir: [0, -1, 0], dragForce: 0.4 },
                                { node: k5c, hitRadius: 0.01, stiffness: 0.4, gravityPower: 0.1, gravityDir: [0, -1, 0], dragForce: 0.4 },
                            ]},
                        ],
                    },
                },
            };
            const loader = new T.GLTFLoader();
            loader.register(p => new T.VRMLoaderPlugin(p));
            return new Promise((resolve, reject) => loader.parse(JSON.stringify(gltfJson), '', g => resolve(g.userData.vrm), reject));
        }
        """

    def test_hair_stepper_is_frame_rate_independent_and_caps_jumps(self):
        got = self.page.evaluate(f"""async () => {{
            const T = await import('./vendor/three-vrm-bundle.js');
            const {{ springFrontStrands, addBodyColliders, calmFrontStrands, createSpringStepper }} = await import('./body.js');
            {self._synthetic_vrm_js()}
            const runAt = async (fps) => {{
                const vrm = await loadSyntheticVRM(T);
                springFrontStrands(T, vrm);
                addBodyColliders(T, vrm);
                calmFrontStrands(vrm);
                const stepper = createSpringStepper(vrm);
                const head = vrm.humanoid.getRawBoneNode('head');
                const dt = 1 / fps;
                const frames = Math.round(1.0 * fps);
                for (let f = 1; f <= frames; f++) {{
                    const t = f * dt;
                    head.rotation.y = 0.45 * Math.sin(t * 4);
                    head.rotation.x = 0.15 * Math.sin(t * 2.5);
                    vrm.scene.updateMatrixWorld(true);
                    stepper.step(dt);
                }}
                vrm.scene.updateMatrixWorld(true);
                const tails = [...vrm.springBoneManager.joints].map(j =>
                    [j.bone.name, (j.child ? j.child.getWorldPosition(new T.Vector3()) : j.bone.getWorldPosition(new T.Vector3())).toArray()]);
                const authoredDrag = [...vrm.springBoneManager.joints].filter(j => /_seg\\d+$/.test(j.bone.name)).map(j => j.settings.dragForce);
                return {{ tails, authoredDrag }};
            }};
            const a = await runAt(30), b = await runAt(60);
            const maxDiff = Math.max(...a.tails.map(([n, p], i) => Math.hypot(p[0] - b.tails[i][1][0], p[1] - b.tails[i][1][1], p[2] - b.tails[i][1][2])));

            // Huge injected Verlet velocity: displacement per substep is capped and velocity stays bounded
            const vrm = await loadSyntheticVRM(T);
            springFrontStrands(T, vrm);
            addBodyColliders(T, vrm);
            calmFrontStrands(vrm);
            const stepper = createSpringStepper(vrm, {{ maxStep: 0.04 }});
            const sb = vrm.springBoneManager;
            const seg = [...sb.joints].find(j => /^J_Sec_Hair1_03_seg2$/.test(j.bone.name));
            const tailOf = j => (j.child ? j.child.getWorldPosition(new T.Vector3()) : j.bone.getWorldPosition(new T.Vector3()));
            const before = tailOf(seg);
            seg._prevTail.x -= 0.5;   // Inject huge velocity
            const ran = stepper.step(1 / 90);
            vrm.scene.updateMatrixWorld(true);
            const after = tailOf(seg);
            const maxJump = before.distanceTo(after);
            const storedVel = seg._currentTail.distanceTo(seg._prevTail);
            // Sudden head teleport: no NaNs and stored velocity stays capped
            const head = vrm.humanoid.getRawBoneNode('head');
            head.rotation.y = 1.6;
            vrm.scene.updateMatrixWorld(true);
            stepper.step(1 / 90);
            const maxStoredVel = Math.max(...[...sb.joints].map(j => j._currentTail.distanceTo(j._prevTail)));
            const anyNaN = [...sb.joints].some(j => [j.bone.quaternion.x, j.bone.quaternion.y, j.bone.quaternion.z, j.bone.quaternion.w].some(Number.isNaN));
            return {{ maxDiff, authoredDrag: a.authoredDrag, ran, maxJump, storedVel, maxStoredVel, anyNaN }};
        }}""")
        self.assertLess(got["maxDiff"], 0.005)                   ## 30 fps and 60 fps end up in the same place
        self.assertTrue(all(abs(d - 0.80) < 1e-6 for d in got["authoredDrag"]))   ## Authored dragForce restored
        self.assertEqual(got["ran"], 1)
        self.assertLessEqual(got["maxJump"], 0.045)              ## Per-substep displacement capped (~0.04 m, +arc projection)
        self.assertLessEqual(got["storedVel"], 0.041)            ## Stored Verlet velocity capped
        self.assertLessEqual(got["maxStoredVel"], 0.041)         ## Head teleport leaves no explosive velocity
        self.assertFalse(got["anyNaN"])

    def test_hair_settles_quietly_on_load_with_no_spike(self):
        got = self.page.evaluate(f"""async () => {{
            const T = await import('./vendor/three-vrm-bundle.js');
            const {{ springFrontStrands, addBodyColliders, calmFrontStrands, createSpringStepper }} = await import('./body.js');
            {self._synthetic_vrm_js()}
            const vrm = await loadSyntheticVRM(T);
            springFrontStrands(T, vrm);
            addBodyColliders(T, vrm);
            calmFrontStrands(vrm);
            const stepper = createSpringStepper(vrm);
            // Apply an initial non-rest clip pose before settling
            const head = vrm.humanoid.getRawBoneNode('head');
            const lArm = vrm.humanoid.getRawBoneNode('leftUpperArm');
            head.rotation.set(0.18, 0.35, -0.1);
            lArm.rotation.set(0, 0, -1.0);
            const steps = stepper.settle(1.0);
            const sb = vrm.springBoneManager;
            const tailOf = j => (j.child ? j.child.getWorldPosition(new T.Vector3()) : j.bone.getWorldPosition(new T.Vector3()));
            vrm.scene.updateMatrixWorld(true);
            let prev = [...sb.joints].map(tailOf);
            let maxMove = 0;
            for (let f = 0; f < 5; f++) {{
                stepper.step(1 / 30);
                vrm.scene.updateMatrixWorld(true);
                const cur = [...sb.joints].map(tailOf);
                for (let i = 0; i < cur.length; i++) maxMove = Math.max(maxMove, cur[i].distanceTo(prev[i]));
                prev = cur;
            }}
            return {{ steps, maxMove }};
        }}""")
        self.assertGreaterEqual(got["steps"], 80)                ## ~1 s of substeps ran silently
        self.assertLess(got["maxMove"], 0.003)                   ## First frames move < 3 mm (no pop/whip)

    def test_front_strands_re_rig_to_dense_chain_with_real_radii_and_idempotency(self):
        got = self.page.evaluate(f"""async () => {{
            const T = await import('./vendor/three-vrm-bundle.js');
            const {{ springFrontStrands, addBodyColliders, calmFrontStrands }} = await import('./body.js');
            {self._synthetic_vrm_js()}
            const vrm = await loadSyntheticVRM(T);
            const sb = vrm.springBoneManager, head = vrm.humanoid.getRawBoneNode('head');
            vrm.scene.updateMatrixWorld(true);
            const mesh = []; vrm.scene.traverse(m => {{ if (m.isSkinnedMesh) mesh.push(m); }});
            const m0 = mesh[0], v = new T.Vector3();
            const snap = () => {{
                const out = [];
                for (let i = 0; i < m0.geometry.attributes.position.count; i++) {{
                    m0.getVertexPosition(i, v); m0.localToWorld(v); out.push(v.toArray());
                }}
                return out;
            }};
            const before = snap();
            const added = springFrontStrands(T, vrm);
            vrm.scene.updateMatrixWorld(true);
            const after = snap();
            const moved = Math.max(...before.map((p, i) => Math.hypot(p[0] - after[i][0], p[1] - after[i][1], p[2] - after[i][2])));
            const again = springFrontStrands(T, vrm);
            addBodyColliders(T, vrm);
            calmFrontStrands(vrm);

            const segs = [...sb.joints].filter(j => /^J_Sec_Hair1_03_seg\\d+$/.test(j.bone.name));
            const oldLeft = [...sb.joints].filter(j => /^J_Sec_Hair1_03/.test(j.bone.name) && !/_seg\\d+$/.test(j.bone.name)).length;
            const w = o => o.getWorldPosition(new T.Vector3());
            const segLens = segs.map(j => w(j.bone).distanceTo(w(j.child)));
            const radii = segs.map(j => j.settings.hitRadius);
            const arms = segs[0].colliderGroups.find(g => g.colliders.length === 4);
            const foreR = arms.colliders.find(c => /LowerArm/.test(c.parent.name)).shape.radius;
            const handR = arms.colliders.find(c => /Hand/.test(c.parent.name)).shape.radius;
            const locks = segs[0].colliderGroups.filter(g => g.colliders.length === 1 && /^J_Sec_Hair1_01/.test(g.colliders[0].parent.name))
                .map(g => g.colliders[0].shape.radius);
            const lockLast = /^J_Sec_Hair1_01/.test(segs[0].colliderGroups[segs[0].colliderGroups.length - 1].colliders[0].parent.name);
            const backHair = [...sb.joints].find(j => j.bone.name === 'J_Sec_Hair1_05');
            // Verify no vertex of the strand below chin remains weighted to head
            const si = m0.geometry.attributes.skinIndex, sw = m0.geometry.attributes.skinWeight;
            const hi = m0.skeleton.bones.indexOf(head);
            const chin = head.getWorldPosition(new T.Vector3()).y - 0.03;
            let strandHeadHeld = 0;
            for (let i = 0; i < m0.geometry.attributes.position.count; i++) {{
                m0.getVertexPosition(i, v); m0.localToWorld(v);
                if (v.x < 0.05 || v.z < 0.05 || v.y > chin - 0.01 || v.y < 1.0) continue;
                let hw = 0; for (let k = 0; k < 4; k++) if (si.getComponent(i, k) === hi) hw += sw.getComponent(i, k);
                if (hw > 0.01) strandHeadHeld++;
            }}
            return {{ added, again, moved, oldLeft, segLens, radii, foreR, handR, locks, lockLast,
                      backHairR: backHair.settings.hitRadius, strandHeadHeld,
                      effFore: Math.max(...radii) + foreR, effHand: Math.max(...radii) + handR }};
        }}""")
        self.assertGreaterEqual(got["added"], 6)
        self.assertEqual(got["again"], 0)                        ## Idempotent
        self.assertEqual(got["oldLeft"], 0)                      ## Old sparse chain removed
        self.assertLess(got["moved"], 1e-4)                      ## Nothing moves at load
        self.assertEqual(got["strandHeadHeld"], 0)               ## Entire strand below chin hangs on springs
        self.assertTrue(all(0.05 <= l <= 0.08 for l in got["segLens"]), got["segLens"])   ## 5-8 cm segments
        self.assertTrue(all(0.008 <= r <= 0.015 for r in got["radii"]), got["radii"])     ## Real strand thickness
        self.assertAlmostEqual(got["foreR"], 0.025, delta=0.004) ## Measured from 2.5 cm sleeve vertices
        self.assertAlmostEqual(got["handR"], 0.018, delta=0.004) ## Measured from 1.8 cm hand vertices
        self.assertLess(got["effFore"], 0.045)                   ## Effective clearance < 4.5 cm (was ~10 cm)
        self.assertLess(got["effHand"], 0.040)
        self.assertTrue(len(got["locks"]) == 1 and 0.008 <= got["locks"][0] <= 0.015, got["locks"])
        self.assertTrue(got["lockLast"])
        self.assertGreaterEqual(got["backHairR"], 0.02)          ## Non-front hair keeps hairRoom

    def test_body_colliders_cover_upper_back_shoulder_blades_and_nape(self):
        got = self.page.evaluate(f"""async () => {{
            const T = await import('./vendor/three-vrm-bundle.js');
            const {{ measureBody, addBodyColliders }} = await import('./body.js');
            {self._synthetic_vrm_js()}
            const vrm = await loadSyntheticVRM(T);
            const bones = measureBody(T, vrm);
            const before = new Set(vrm.springBoneManager.colliders);
            addBodyColliders(T, vrm, {{ bones }});
            const ours = [...vrm.springBoneManager.colliders].filter(c => !before.has(c));
            const hips = bones.hips.sections[0];
            const hipsRaw = vrm.humanoid.getRawBoneNode('hips');
            const hipsFit = ours.find(c => c.parent === hipsRaw).shape.radius / Math.min(hips.r1, hips.r2);
            return {{
                neck: bones.neck ? bones.neck.sections.length : 0,
                lShoulder: bones.leftShoulder ? bones.leftShoulder.sections.length : 0,
                rShoulder: bones.rightShoulder ? bones.rightShoulder.sections.length : 0,
                upperChest: bones.upperChest ? bones.upperChest.sections.length : 0,
                hipsR1: hips.r1, hipsFit,
            }};
        }}""")
        self.assertGreater(got["neck"], 0)                       ## Nape covered
        self.assertGreater(got["lShoulder"], 0)                  ## Shoulder blades covered
        self.assertGreater(got["rShoulder"], 0)
        self.assertGreater(got["upperChest"], 0)                 ## Upper back kept despite 20% shoulder blend
        self.assertLess(got["hipsR1"], 0.16)                     ## p5..p95 trimmed the 0.22 m hip corner outliers
        self.assertAlmostEqual(got["hipsFit"], 0.92, places=3)   ## Updated LEG_FIT

    def test_pbd_soft_collision_prevents_squeeze_flipping_and_midpoint_tunneling(self):
        got = self.page.evaluate(f"""async () => {{
            const T = await import('./vendor/three-vrm-bundle.js');
            const {{ springFrontStrands, calmFrontStrands, createSpringStepper }} = await import('./body.js');
            {self._synthetic_vrm_js()}
            const vrm = await loadSyntheticVRM(T);
            springFrontStrands(T, vrm);
            calmFrontStrands(vrm);
            const sb = vrm.springBoneManager;
            const segs = [...sb.joints].filter(j => /^J_Sec_Hair1_03_seg\\d+$/.test(j.bone.name));
            const j = segs[2];
            vrm.scene.updateMatrixWorld(true);
            const p = j.child.getWorldPosition(new T.Vector3());
            // Two opposing spheres gently squeezing j's tail
            const c1 = new T.VRMSpringBoneCollider(new T.VRMSpringBoneColliderShapeSphere({{ offset: new T.Vector3(), radius: 0.025 }}));
            const c2 = new T.VRMSpringBoneCollider(new T.VRMSpringBoneColliderShapeSphere({{ offset: new T.Vector3(), radius: 0.025 }}));
            c1.position.set(p.x, p.y, p.z + 0.025);
            c2.position.set(p.x, p.y, p.z - 0.025);
            vrm.scene.add(c1, c2);
            c1.updateWorldMatrix(true, false);
            c2.updateWorldMatrix(true, false);
            j.colliderGroups.push({{ colliders: [c1, c2] }});
            const stepper = createSpringStepper(vrm);
            for (let f = 0; f < 25; f++) stepper.step(1 / 30);
            const tailOf = () => j.child.getWorldPosition(new T.Vector3());
            vrm.scene.updateMatrixWorld(true);
            let prev = tailOf(), maxJitter = 0;
            for (let f = 0; f < 15; f++) {{
                stepper.step(1 / 30);
                vrm.scene.updateMatrixWorld(true);
                const cur = tailOf();
                maxJitter = Math.max(maxJitter, cur.distanceTo(prev));
                prev = cur;
            }}
            const anyNaN = segs.some(s => [s.bone.quaternion.x, s.bone.quaternion.y, s.bone.quaternion.z, s.bone.quaternion.w].some(Number.isNaN));
            // Also check midpoint anti-tunneling against a thin sphere sitting right on a segment midpoint
            const vrm2 = await loadSyntheticVRM(T);
            springFrontStrands(T, vrm2);
            calmFrontStrands(vrm2);
            const seg2 = [...vrm2.springBoneManager.joints].find(x => /^J_Sec_Hair1_03_seg4$/.test(x.bone.name));
            vrm2.scene.updateMatrixWorld(true);
            const r2 = seg2.bone.getWorldPosition(new T.Vector3());
            const t2 = seg2.child.getWorldPosition(new T.Vector3());
            const m2 = r2.clone().add(t2).multiplyScalar(0.5);
            const thin = new T.VRMSpringBoneCollider(new T.VRMSpringBoneColliderShapeSphere({{ offset: new T.Vector3(), radius: 0.02 }}));
            thin.position.set(m2.x, m2.y, m2.z + 0.005);
            vrm2.scene.add(thin);
            thin.updateWorldMatrix(true, false);
            seg2.colliderGroups.push({{ colliders: [thin] }});
            const stepper2 = createSpringStepper(vrm2);
            for (let f = 0; f < 15; f++) stepper2.step(1 / 30);
            vrm2.scene.updateMatrixWorld(true);
            const mAfter = seg2.bone.getWorldPosition(new T.Vector3()).add(seg2.child.getWorldPosition(new T.Vector3())).multiplyScalar(0.5);
            const midClear = mAfter.distanceTo(thin.position) - 0.02 - seg2.settings.hitRadius;
            return {{ maxJitter, anyNaN, midClear }};
        }}""")
        self.assertFalse(got["anyNaN"])
        self.assertLess(got["maxJitter"], 0.002)                 ## Smooth equilibrium under squeeze, no flipping
        self.assertGreater(got["midClear"], -0.006)              ## Midpoint pushed clear of thin collider

    def test_soft_pbd_chain_pressed_between_two_colliders_does_not_spike(self):
        got = self.page.evaluate(f"""async () => {{
            const T = await import('./vendor/three-vrm-bundle.js');
            const {{ springFrontStrands, calmFrontStrands, createSpringStepper }} = await import('./body.js');
            {self._synthetic_vrm_js()}
            const vrm = await loadSyntheticVRM(T);
            springFrontStrands(T, vrm);
            calmFrontStrands(vrm);
            const sb = vrm.springBoneManager;
            const segs = [...sb.joints].filter(j => /^J_Sec_Hair1_03_seg\\d+$/.test(j.bone.name));
            vrm.scene.updateMatrixWorld(true);
            // Two large opposing wall capsules pressing the entire strand chain tightly between them
            // (gap narrower than 2 * hitRadius so every joint is continuously in contact on both sides)
            const pMid = segs[Math.floor(segs.length / 2)].bone.getWorldPosition(new T.Vector3());
            const wallL = new T.VRMSpringBoneCollider(new T.VRMSpringBoneColliderShapeCapsule({{
                offset: new T.Vector3(0, 0.25, 0), tail: new T.Vector3(0, -0.25, 0), radius: 0.04,
            }}));
            const wallR = new T.VRMSpringBoneCollider(new T.VRMSpringBoneColliderShapeCapsule({{
                offset: new T.Vector3(0, 0.25, 0), tail: new T.Vector3(0, -0.25, 0), radius: 0.04,
            }}));
            wallL.position.set(pMid.x, pMid.y, pMid.z + 0.042);
            wallR.position.set(pMid.x, pMid.y, pMid.z - 0.042);
            vrm.scene.add(wallL, wallR);
            wallL.updateWorldMatrix(true, false);
            wallR.updateWorldMatrix(true, false);
            segs[0].colliderGroups.push({{ colliders: [wallL, wallR] }});
            const stepper = createSpringStepper(vrm);
            // Let the chain run pressed between the colliders for 2 seconds, gently moving the head
            const head = vrm.humanoid.getRawBoneNode('head');
            const tailPos = () => segs.map(j => j.child.getWorldPosition(new T.Vector3()));
            for (let f = 0; f < 60; f++) {{
                stepper.step(1 / 30);
            }}
            // Measure tail displacement and second-difference jitter for another 2 seconds once settled
            vrm.scene.updateMatrixWorld(true);
            let p0 = tailPos();
            stepper.step(1 / 30);
            vrm.scene.updateMatrixWorld(true);
            let p1 = tailPos();
            let maxMove = 0, maxAccel = 0;
            for (let f = 0; f < 60; f++) {{
                stepper.step(1 / 30);
                vrm.scene.updateMatrixWorld(true);
                const p2 = tailPos();
                for (let i = 0; i < segs.length; i++) {{
                    maxMove = Math.max(maxMove, p2[i].distanceTo(p1[i]));
                    const ax = p2[i].x - 2 * p1[i].x + p0[i].x;
                    const ay = p2[i].y - 2 * p1[i].y + p0[i].y;
                    const az = p2[i].z - 2 * p1[i].z + p0[i].z;
                    maxAccel = Math.max(maxAccel, Math.hypot(ax, ay, az));
                }}
                p0 = p1; p1 = p2;
            }}
            // Also verify no spike when pressed while swaying slowly
            let maxSwayAccel = 0;
            for (let f = 0; f < 60; f++) {{
                head.rotation.y = 0.08 * Math.sin(f * 0.1);
                vrm.scene.updateMatrixWorld(true);
                stepper.step(1 / 30);
                vrm.scene.updateMatrixWorld(true);
                const p2 = tailPos();
                for (let i = 0; i < segs.length; i++) {{
                    const ax = p2[i].x - 2 * p1[i].x + p0[i].x;
                    const ay = p2[i].y - 2 * p1[i].y + p0[i].y;
                    const az = p2[i].z - 2 * p1[i].z + p0[i].z;
                    maxSwayAccel = Math.max(maxSwayAccel, Math.hypot(ax, ay, az));
                }}
                p0 = p1; p1 = p2;
            }}
            const anyNaN = segs.some(s => [s.bone.quaternion.x, s.bone.quaternion.y, s.bone.quaternion.z, s.bone.quaternion.w].some(Number.isNaN));
            return {{ maxMove, maxAccel, maxSwayAccel, anyNaN }};
        }}""")
        self.assertFalse(got["anyNaN"])
        self.assertLess(got["maxMove"], 0.002)                   ## < 2 mm per 30 fps frame once settled
        self.assertLess(got["maxAccel"], 0.002)                  ## < 0.2 cm jitter max under continuous squeeze
        self.assertLess(got["maxSwayAccel"], 0.005)              ## < 0.5 cm jitter max while swaying in squeeze

    def test_a_lock_guard_returns_a_strand_to_its_own_side_and_leaves_other_strands_alone(self):
        got = self.page.evaluate(f"""async () => {{
            const T = await import('./vendor/three-vrm-bundle.js');
            const {{ springFrontStrands, calmFrontStrands, createSpringStepper }} = await import('./body.js');
            {self._synthetic_vrm_js()}
            const run = async (mode, axisX) => {{
                const vrm = await loadSyntheticVRM(T);
                springFrontStrands(T, vrm);
                calmFrontStrands(vrm);
                const segs = [...vrm.springBoneManager.joints].filter(j => /^J_Sec_Hair1_03_seg\\d+$/.test(j.bone.name));
                vrm.scene.updateMatrixWorld(true);
                const j = segs[Math.floor(segs.length / 2)];
                const tail = j.child.getWorldPosition(new T.Vector3());
                if (mode !== 'none') {{
                    // A brown lock beside the strand, its axis 6 mm to the +x of where the strand settles on its own,
                    // the strand meant to rest on its +x side: the strand sits past the axis, inside the guard
                    const c = new T.VRMSpringBoneCollider(new T.VRMSpringBoneColliderShapeCapsule({{
                        offset: new T.Vector3(0, 0.1, 0), tail: new T.Vector3(0, -0.1, 0), radius: 0.012,
                    }}));
                    c.position.set(axisX, tail.y, tail.z);
                    vrm.scene.add(c); c.updateWorldMatrix(true, false);
                    c.userData.lockSide = new T.Vector3(1, 0, 0);
                    c.userData.strandJoints = new Set(mode === 'own' ? segs : []);
                    segs[0].colliderGroups.push({{ colliders: [c] }});
                }}
                const stepper = createSpringStepper(vrm, {{ guardSoftness: 1 }});
                for (let f = 0; f < 45; f++) stepper.step(1 / 30);
                vrm.scene.updateMatrixWorld(true);
                return j.child.getWorldPosition(new T.Vector3()).x;
            }};
            const free = await run('none');
            const axis = free + 0.006;
            return {{ own: await run('own', axis) - axis, other: await run('other', axis) - free }};
        }}""")
        self.assertGreater(got["own"], 0.012)               ## pushed back out on its own side, not thrown out the far side
        self.assertLess(abs(got["other"]), 0.001)           ## another strand's guard doesn't touch it

    def test_front_bust_colliders_reach_protruding_surface_without_cushions(self):
        got = self.page.evaluate(f"""async () => {{
            const T = await import('./vendor/three-vrm-bundle.js');
            const {{ springFrontStrands, addBodyColliders, calmFrontStrands, createSpringStepper }} = await import('./body.js');
            {self._synthetic_vrm_js()}
            const vrm = await loadSyntheticVRM(T);
            // Push front torso vertices outward around y = 1.30 m to mimic a bust protruding ~13.5 cm in front of spine
            const meshes = []; vrm.scene.traverse(m => {{ if (m.isSkinnedMesh) meshes.push(m); }});
            const pos = meshes[0].geometry.attributes.position;
            let bustVerts = 0;
            for (let i = 0; i < pos.count; i++) {{
                const x = pos.getX(i), y = pos.getY(i), z = pos.getZ(i);
                if (z > 0.03 && y >= 1.22 && y <= 1.38 && Math.abs(x) < 0.12) {{
                    const bump = Math.max(0, 1 - Math.abs(y - 1.30) / 0.08) * 0.035;
                    if (bump > 0) {{ pos.setZ(i, z + bump); bustVerts++; }}
                }}
            }}
            pos.needsUpdate = true;
            const before = new Set(vrm.springBoneManager.colliders);
            springFrontStrands(T, vrm);
            const afterSpring = new Set(vrm.springBoneManager.colliders);
            const bustCols = [...afterSpring].filter(c => !before.has(c) && /Spine|Chest|UpperChest|Neck/.test(c.parent.name));
            addBodyColliders(T, vrm);
            calmFrontStrands(vrm);
            const afterBody = new Set(vrm.springBoneManager.colliders);
            const bodyCols = [...afterBody].filter(c => !afterSpring.has(c));
            // Verify bust colliders reach forward to ~0.135+ m at y = 1.30 m without poking far past it
            vrm.scene.updateMatrixWorld(true);
            const frontReach = cols => {{
                let mx = -Infinity;
                for (const c of cols) {{
                    const a = c.shape.offset.clone().applyMatrix4(c.matrixWorld);
                    const b = c.shape.tail.clone().applyMatrix4(c.matrixWorld);
                    const r = c.shape.radius;
                    for (const p of [a, b]) {{
                        if (Math.abs(p.y - 1.30) < 0.05) mx = Math.max(mx, p.z + r);
                    }}
                }}
                return mx;
            }};
            // Verify front strand settles outside the protruding bust surface with a tight gap
            const stepper = createSpringStepper(vrm, {{ bustMargin: 0, bodyMargin: 0, armMargin: 0 }});
            stepper.settle(1.0);
            vrm.scene.updateMatrixWorld(true);
            const segs = [...vrm.springBoneManager.joints].filter(j => /^J_Sec_Hair1_03_seg\\d+$/.test(j.bone.name));
            const atBust = segs.map(j => {{
                const p = j.child.getWorldPosition(new T.Vector3());
                return {{ x: p.x, y: p.y, z: p.z, r: j.settings.hitRadius }};
            }}).filter(p => Math.abs(p.y - 1.30) < 0.06);
            // Closest distance from strand joints near bust to the bust capsules (0 = touching surface)
            const distToCaps = (cols, p) => Math.min(...cols.map(c => {{
                const a = c.shape.offset.clone().applyMatrix4(c.matrixWorld);
                const b = c.shape.tail.clone().applyMatrix4(c.matrixWorld);
                const ab = b.clone().sub(a), lenSq = ab.lengthSq();
                const t = lenSq > 1e-12 ? Math.max(0, Math.min(1, new T.Vector3(p.x, p.y, p.z).sub(a).dot(ab) / lenSq)) : 0;
                return new T.Vector3(p.x, p.y, p.z).distanceTo(a.addScaledVector(ab, t)) - c.shape.radius;
            }}));
            const minGap = Math.min(...atBust.map(p => distToCaps(bustCols, p)));
            const maxGap = Math.max(...atBust.map(p => distToCaps(bustCols, p)));
            // Also verify the strand is clear of the bumped torso mesh surface at its (x, y)
            const minMeshClear = Math.min(...atBust.map(p => {{
                const bump = Math.max(0, 1 - Math.abs(p.y - 1.30) / 0.08) * 0.035;
                const surfZ = Math.sqrt(Math.max(0, 0.12 * 0.12 - p.x * p.x)) + bump;
                return p.z - surfZ;
            }}));
            // Verify non-front back hair does not receive the front bust colliders
            const backHair = [...vrm.springBoneManager.joints].find(j => j.bone.name === 'J_Sec_Hair1_05');
            const backGetsBust = backHair.colliderGroups.some(g => g.colliders.some(c => bustCols.includes(c)));
            return {{ bustVerts, bustCount: bustCols.length, bustReach: frontReach(bustCols),
                      bodyReach: frontReach(bodyCols), minGap, maxGap, minMeshClear, backGetsBust }};
        }}""")
        self.assertGreater(got["bustVerts"], 0)
        self.assertGreater(got["bustCount"], 4)                  ## Multiple front-surface capsules fitted
        self.assertGreater(got["bustReach"], got["bodyReach"])   ## Reaches past trimmed cross-section capsules
        self.assertGreater(got["bustReach"], 0.145)              ## Reaches the protruding bust curve (0.155 peak)
        self.assertLess(got["bustReach"], 0.165)                 ## No inflated cushion past the real surface
        self.assertGreater(got["minMeshClear"], 0.005)           ## Strand rests outside the bumped mesh surface
        self.assertGreater(got["minGap"], 0.005)                 ## Not sunk inside the bust capsules
        self.assertLess(got["maxGap"], 0.04)                     ## Gap stays well under 4 cm
        self.assertFalse(got["backGetsBust"])                    ## Front strands only

    def test_start_avatar_runs_with_synthetic_vrm_and_settles_before_first_frame(self):
        # Serve the synthetic VRM JSON as a data URI to startAvatar (exercises avatar.js end-to-end)
        got = self.page.evaluate(f"""async () => {{
            const T = await import('./vendor/three-vrm-bundle.js');
            const {{ startAvatar }} = await import('./avatar.js');
            document.body.innerHTML = '<canvas style="width:340px;height:720px"></canvas>';
            // Build the same synthetic VRM JSON bytes as a blob URL so GLTFLoader.loadAsync fetches it
            const nodes = [];
            const addNode = (name, parent, t) => {{
                const idx = nodes.length; nodes.push({{ name, translation: t }});
                if (parent >= 0) {{ (nodes[parent].children = nodes[parent].children || []).push(idx); }}
                return idx;
            }};
            const root = addNode('Root', -1, [0, 0, 0]);
            const hips = addNode('J_Bip_C_Hips', root, [0, 0.90, 0]);
            const spine = addNode('J_Bip_C_Spine', hips, [0, 0.12, 0]);
            const neck = addNode('J_Bip_C_Neck', spine, [0, 0.36, 0]);
            const head = addNode('J_Bip_C_Head', neck, [0, 0.10, 0]);
            const lUA = addNode('J_Bip_L_UpperArm', spine, [0.16, 0.30, 0]);
            const lLA = addNode('J_Bip_L_LowerArm', lUA, [0.22, 0, 0]);
            const lHa = addNode('J_Bip_L_Hand', lLA, [0.22, 0, 0]);
            const rUA = addNode('J_Bip_R_UpperArm', spine, [-0.16, 0.30, 0]);
            const rLA = addNode('J_Bip_R_LowerArm', rUA, [-0.22, 0, 0]);
            const rHa = addNode('J_Bip_R_Hand', rLA, [-0.22, 0, 0]);
            const lUL = addNode('J_Bip_L_UpperLeg', hips, [0.09, -0.05, 0]);
            const lLL = addNode('J_Bip_L_LowerLeg', lUL, [0, -0.40, 0]);
            const lFt = addNode('J_Bip_L_Foot', lLL, [0, -0.40, 0]);
            const rUL = addNode('J_Bip_R_UpperLeg', hips, [-0.09, -0.05, 0]);
            const rLL = addNode('J_Bip_R_LowerLeg', rUL, [0, -0.40, 0]);
            const rFt = addNode('J_Bip_R_Foot', rLL, [0, -0.40, 0]);
            const s3a = addNode('J_Sec_Hair1_03', head, [0.08, -0.18, 0.09]);
            const s3b = addNode('J_Sec_Hair1_03_b', s3a, [0, -0.12, 0]);
            const json = {{
                asset: {{ version: '2.0' }},
                extensionsUsed: ['VRMC_vrm', 'VRMC_springBone'],
                scene: 0, scenes: [{{ nodes: [root] }}], nodes,
                extensions: {{
                    VRMC_vrm: {{
                        specVersion: '1.0',
                        meta: {{ name: 'Mini', authors: ['test'], licenseUrl: 'https://vrm.dev/licenses/1.0/' }},
                        humanoid: {{ humanBones: {{
                            hips: {{ node: hips }}, spine: {{ node: spine }}, neck: {{ node: neck }}, head: {{ node: head }},
                            leftUpperArm: {{ node: lUA }}, leftLowerArm: {{ node: lLA }}, leftHand: {{ node: lHa }},
                            rightUpperArm: {{ node: rUA }}, rightLowerArm: {{ node: rLA }}, rightHand: {{ node: rHa }},
                            leftUpperLeg: {{ node: lUL }}, leftLowerLeg: {{ node: lLL }}, leftFoot: {{ node: lFt }},
                            rightUpperLeg: {{ node: rUL }}, rightLowerLeg: {{ node: rLL }}, rightFoot: {{ node: rFt }},
                        }} }},
                    }},
                    VRMC_springBone: {{
                        specVersion: '1.0',
                        springs: [{{ name: 'Hair', joints: [
                            {{ node: s3a, hitRadius: 0.01, stiffness: 0.4, gravityPower: 0.3, gravityDir: [0, -1, 0], dragForce: 0.8 }},
                            {{ node: s3b, hitRadius: 0.01, stiffness: 0.4, gravityPower: 0.3, gravityDir: [0, -1, 0], dragForce: 0.8 }},
                        ] }}],
                    }},
                }},
            }};
            const url = URL.createObjectURL(new Blob([JSON.stringify(json)], {{ type: 'application/json' }}));
            const av = await startAvatar(document.querySelector('canvas'), url, {{ fps: 30 }});
            const tailOf = () => {{
                av.vrm.scene.updateMatrixWorld(true);
                const j = [...av.vrm.springBoneManager.joints][0];
                return j.child.getWorldPosition(new T.Vector3());
            }};
            while (av.frames < 1) await new Promise(r => setTimeout(r, 10));
            const f1 = tailOf();
            while (av.frames < 3) await new Promise(r => setTimeout(r, 10));
            const f3 = tailOf();
            av.pause(true);
            URL.revokeObjectURL(url);
            return {{ frames: av.frames, earlyMove: f1.distanceTo(f3), hitR: [...av.vrm.springBoneManager.joints][0].settings.hitRadius }};
        }}""")
        self.assertGreaterEqual(got["frames"], 3)
        self.assertLess(got["earlyMove"], 0.02)                 ## No T-pose whip on the first rendered frames
        self.assertLess(got["hitR"], 0.02)                       ## Front strand hitRadius not inflated

    @unittest.skipUnless(MODEL.exists(), "no avatar model here (ui/avatar/coco.vrm is git-ignored)")
    def test_mouth_track_drives_vowel_shapes_and_clears(self):
        got = self.page.evaluate("""async () => {
            document.body.innerHTML = '<canvas style="width:200px;height:200px"></canvas>';
            const { startAvatar } = await import('./avatar.js');
            const av = await startAvatar(document.querySelector('canvas'), 'avatar/coco.vrm', { fps: 60 });
            const face = av.vrm.expressionManager;
            const frames = Array.from({ length: 120 }, () => [0, 0.8, 0, 0, 0.4]);
            const open = Array.from({ length: 120 }, () => 0.8);
            av.mouthTrack({ fps: 60, frames, open, stress: [0.2] });
            const f0 = av.frames;
            while (av.frames < f0 + 3) await new Promise(r => setTimeout(r, 20));
            const during = { aa: face.getValue('aa'), ih: face.getValue('ih'), oh: face.getValue('oh') };
            av.mouthTrack(null);
            const f1 = av.frames;
            while (av.frames < f1 + 3) await new Promise(r => setTimeout(r, 20));
            const after = { aa: face.getValue('aa'), ih: face.getValue('ih'), oh: face.getValue('oh') };
            av.pause(true);
            return { during, after };
        }""")
        self.assertGreater(got["during"]["ih"], 0.5)
        self.assertGreater(got["during"]["oh"], 0.2)
        self.assertAlmostEqual(got["during"]["aa"], 0.0, places=2)
        self.assertAlmostEqual(got["after"]["ih"], 0.0, places=2)

    ## ---------- reactivity (docs/tickets/coco-reactivity.md) ----------
    def staged(self, body):
        """Runs body with { av, adv, jump, actions, weight } from STAGE."""
        self.serve_clips()
        self.page.add_script_tag(content=STAGE)
        return self.page.evaluate("async () => { const { av, adv, jump, actions, weight } = await stage(); " + body + " }")

    def test_c3_a_reaction_clip_belongs_to_its_emotion(self):
        ## Through av.react alone, so this also runs against a page that plays the clip at once
        got = self.staged("""
            const out = [];
            for (const tag of ['sarcastic', 'dismissive', 'amused', 'sarcastic', 'curious', 'dismissive']) {
                av.react(tag);
                out.push([tag, av.body.pending || av.body.accent]);
                jump(61); await adv(3);
            }
            return out;""")
        words = {"sarcastic": ("Sarcastically", "Whatever"), "dismissive": ("Dismissively", "Annoyed"),
                 "amused": ("Chuckle",), "curious": ("Curious",)}
        for tag, clip in got:
            self.assertTrue(clip and any(w in clip for w in words[tag]), (tag, clip, got))

    def test_c3_c4_the_gate_over_many_reactions(self):
        got = self.page.evaluate("""async () => {
            const m = await import('./moves.js');
            let a = 7; const rng = () => (a = (a * 16807) % 2147483647) / 2147483647;
            const clips = ['Brief Nod Greet', 'Curious Tilt', 'Dry Chuckle', 'Sarcastically Looking Away',
                'Sarcastically Nodding Head Yes', 'Shaking Head No Annoyed', 'Shaking Head No Dismissively',
                'Sighing In Relief', 'Whatever Gesture'].map(n => ({ name: 'react - ' + n }));
            const tags = ['sarcastic', 'amused', 'dismissive', 'relieved', 'greet', 'curious'];
            const hints = Object.fromEntries(Object.keys(m.REACT_HINTS).map(t => [t, m.reactClips(clips, t).map(c => c.name)]));
            const gate = m.createReactGate(rng), apart = [];
            for (let i = 0; i < 200; i++) {
                const tag = tags[Math.floor(rng() * 6)], got = gate.ask(tag, clips, i * 61);
                apart.push([tag, got && got.clip.name]);
            }
            const dense = m.createReactGate(rng), hits = [];
            for (let t = 0; t < 1200; t += 0.5) {
                const got = dense.ask(tags[Math.floor(rng() * 6)], clips, t);
                if (got) hits.push([got.at - t, got.at, got.clip.name]);
            }
            return { hints, apart, hits };
        }""")
        for tag, clip in got["apart"]:
            self.assertIn(clip, got["hints"][tag])
        for tag, names in got["hints"].items():
            played = [c for t, c in got["apart"] if t == tag]
            for i in range(0, len(played) - len(names) + 1, len(names)):   ## All of them before any repeat
                self.assertEqual(sorted(played[i:i + len(names)]), sorted(names), tag)
        hits = got["hits"]
        self.assertGreater(len(hits), 50)
        self.assertTrue(all(0.3 <= d <= 0.8 for d, _, _ in hits))
        self.assertTrue(all(b[1] - a[1] >= 12 for a, b in zip(hits, hits[1:])))
        for i, (_, at, name) in enumerate(hits):
            self.assertFalse([h for h in hits[i + 1:] if h[2] == name and h[1] - at < 60], name)

    def test_c4_a_reaction_starts_late_and_a_dropped_one_never_replays(self):
        got = self.staged("""
            const out = {};
            av.react('greet');
            out.atOnce = av.body.accent;
            await adv(0.2); out.at02 = av.body.accent;
            await adv(0.8); out.at1 = av.body.accent;
            av.react('curious'); out.within12 = av.body.pending;
            await adv(3); jump(15);
            for (const [name, interrupt, undo] of [['sit', () => av.sit(), () => av.stand()],
                    ['walk', () => av.walk('left'), () => av.walk(null)],
                    ['pause', () => av.pause(true), () => av.pause(false)]]) {
                const tag = { sit: 'curious', walk: 'amused', pause: 'relieved' }[name];
                av.react(tag); const pending = av.body.pending;
                interrupt(); await adv(name === 'pause' ? 0 : 0.2); undo();
                let played = false;
                await adv(5, () => { played ||= !!av.body.accent; });
                out[name] = { pending: !!pending, played };
                jump(15);
            }
            av.pause(true);
            out.paused = [av.react('dismissive'), av.listen(), av.fidget(), av.pointAt(0.5, 0)];
            av.pause(false);
            let late = false;
            await adv(3, () => { late ||= !!(av.body.accent || av.body.pending); });
            out.late = late;
            return out;""")
        self.assertEqual((got["atOnce"], got["at02"]), (None, None))
        self.assertEqual(got["at1"], "react - Brief Nod Greet.fbx")
        self.assertIsNone(got["within12"])
        for name in ("sit", "walk", "pause"):
            self.assertEqual(got[name], {"pending": True, "played": False}, name)
        self.assertEqual((got["paused"], got["late"]), ([False] * 4, False))

    def test_c6_talk_gestures_are_spaced_and_never_twice_running(self):
        got = self.staged("""
            av.setState('speaking');
            const starts = []; let prev = null;
            const watch = off => t => { const a = av.body.accent; if (a && a !== prev) starts.push([off + t, a]); prev = a; };
            await adv(20, watch(0));
            av.setState('tool'); await adv(1, watch(20)); av.setState('speaking');
            await adv(40, watch(21));
            const ends = {};
            return starts;""")
        self.assertGreaterEqual(len(got), 3)
        self.assertTrue(all(name.startswith("talk - ") for _, name in got), got)
        self.assertTrue(all(a[1] != b[1] for a, b in zip(got, got[1:])), got)
        self.assertTrue(all(b[0] - a[0] >= 5 for a, b in zip(got, got[1:])), got)

    def test_c9_no_fidget_while_seated_or_walking(self):
        got = self.staged("""
            const out = {};
            av.sit(); await adv(1); out.seated = av.fidget('glove');
            av.stand(); await adv(1);
            av.walk('left'); await adv(1); out.walking = av.fidget('glove');
            av.walk(null); out.stopping = av.fidget('glove');
            await adv(2); out.standing = av.fidget('glove'); out.clip = av.body.accent;
            return out;""")
        self.assertEqual(got, {"seated": False, "walking": False, "stopping": False, "standing": True,
                               "clip": "fidget - Glove Check.fbx"})

    def test_c8_c21_seated_clips_and_talking_while_seated(self):
        got = self.staged("""
            const m = await import('./moves.js');
            const clips = clipNames.filter(n => n.startsWith('sit')).map(name => ({ name }));
            const out = { resting: m.seatedClips(clips).map(c => c.name), talk: m.seatedTalkClips(clips).map(c => c.name), sat: [] };
            for (const hint of ['hands resting', 'cross legged', 'impatiently', 'little girl', 'standing', 'talking']) {
                av.sit(hint); await adv(1); out.sat.push(av.body.clip);
            }
            av.setState('speaking'); await adv(2); out.speaking = [av.body.clip, av.body.seated, av.body.accent];
            av.setState('thinking'); await adv(2); out.thinking = [av.body.role, av.body.seated];
            av.setState('idle'); await adv(2); out.after = av.body.clip;
            return out;""")
        self.assertEqual(sorted(got["resting"]), ["sit - Sitting And Impatiently Waiting", "sit - Sitting Cross Legged",
                                                  "sit - Sitting In Chair Hands Resting On Thighs"])
        self.assertEqual(got["talk"], ["sit - Sitting And Talking To Another Person 2"])   ## The one that faces you
        for clip in got["sat"]:
            self.assertIn(clip.removesuffix(".fbx"), got["resting"])
        self.assertEqual(len(set(got["sat"][:3])), 3)
        self.assertEqual(got["speaking"], ["sit - Sitting And Talking To Another Person 2.fbx", True, None])
        self.assertEqual(got["thinking"], ["sit", True])
        self.assertIn(got["after"].removesuffix(".fbx"), got["resting"])

    def test_c12_eyes_arrive_after_her_head(self):
        got = self.page.evaluate("""async () => {
            const { createGaze } = await import('./moves.js');
            const reach = (fps, clipEyes) => {
                const g = createGaze(); let head = 0, eyes = 0;
                for (let i = 1; i <= fps * 4; i++) {
                    const t = i / fps;
                    g.look(1, 0, t); g.step(t, 1 / fps, clipEyes, !!clipEyes);
                    if (!head && g.head.x.x >= 0.9) head = t;
                    if (!eyes && g.eyes.x.x >= 0.9) eyes = t;
                }
                return [head, eyes];
            };
            const moving = createGaze();   // A goal that keeps changing: her eyes still set off
            for (let i = 1; i <= 30; i++) { moving.look(i / 30, 0, i / 30); moving.step(i / 30, 1 / 30, null, false); }
            return { fast: reach(30), slow: reach(10), clip: reach(30, { x: 1, y: 0 }), moving: moving.eyes.x.x };
        }""")
        for head, eyes in (got["fast"], got["slow"]):
            self.assertTrue(0 < head < eyes, (head, eyes))
        self.assertLess(got["clip"][1], got["fast"][1])   ## A fidget's eye hint still leads
        self.assertGreater(got["moving"], 0.2)

    def test_c13_point_picks_by_side_and_looks_after_the_arm(self):
        got = self.staged("""
            const eyes = () => av.vrm.lookAt.target.position.x;
            av.gazeTo(0, 0); await adv(3);
            const before = eyes();
            av.pointAt(0.8, 0); const left = av.body.accent;
            await adv(0.3); const early = Math.abs(eyes() - before);
            await adv(1.5); const later = eyes() - before;
            av.pointAt(-0.6, 0); const right = av.body.accent;
            av.sit(); av.pointAt(0.8, 0);
            return { left, right, early, later, seatedPoint: av.body.accent };""")
        self.assertEqual((got["left"], got["right"]), ("point - Casual Point Left.fbx", "point - Casual Point Right.fbx"))
        self.assertLess(got["early"], 0.02)
        self.assertGreater(got["later"], 0.1)
        self.assertEqual(got["seatedPoint"], "point - Casual Point Left.fbx")

    def test_c15_listen_once_when_addressed_and_not_from_the_state(self):
        got = self.staged("""
            let nodded = false;
            av.setState('listening', 'talk now'); await adv(20, () => { nodded ||= !!av.body.accent; });
            av.setState('listening', 'wake'); await adv(20, () => { nodded ||= !!av.body.accent; });
            const first = av.listen(); await adv(1); const clip = av.body.accent;
            await adv(3); const soon = av.listen();
            await adv(6); return { nodded, first, clip, soon, again: av.listen() };""")
        self.assertEqual((got["nodded"], got["first"], got["soon"], got["again"]), (False, True, False, True))
        self.assertTrue(got["clip"].startswith("listen - "))

    def test_c20_a_reaction_eases_an_accent_out(self):
        ## The stand-in clip is under 1 s: stretched to 8 s, so only the reaction can end the accent this soon
        got = self.staged("""
            const old = 'fidget - Glove Check.fbx';
            av.fidget('glove'); const clip = actions[old].getClip(); await adv(3);
            clip.duration = 8; av.fidget('glove'); await adv(1);
            const before = weight(old);
            av.react('greet');
            const trace = [];
            await adv(2, () => trace.push([weight(old), weight('react - Brief Nod Greet.fbx')]));
            return { before, trace };""")
        trace = got["trace"]
        self.assertGreater(got["before"], 100)   ## Weight w is a share of w/(1+w): she was fully in it
        start = next(i for i, (_, new) in enumerate(trace) if new > 0)
        self.assertTrue(all(w > 100 for w, _ in trace[:start]), trace)
        fading = [w for w, _ in trace[start:] if w > 0.001]
        self.assertGreaterEqual(len(fading), 3, trace)          ## 0.1 s frames: at least 0.3 s of fade
        self.assertEqual(trace[-1][0], 0)

    def test_a_point_is_not_replaced_by_a_reaction_or_a_nod_and_costs_neither(self):
        got = self.staged("""
            const point = 'point - Casual Point Left.fbx';
            av.pointAt(0.8, 0, 0.75, 8); await adv(1);
            const during = [av.react('curious'), av.listen(), av.body.pending];
            await adv(2); const held = [av.body.accent, weight(point)];
            await adv(6); const over = av.body.accent;
            const nod = [av.listen(), av.body.pending]; await adv(1.5);
            av.react('curious');   // Under 12 s since the first: allowed only if that one cost nothing
            return { during, held, over, nod, later: av.body.pending };""")
        self.assertEqual(got["during"], [True, False, None])   ## The face may change; no clip is queued
        self.assertEqual(got["held"][0], "point - Casual Point Left.fbx")
        self.assertGreater(got["held"][1], 100)
        self.assertIsNone(got["over"])
        self.assertTrue(got["nod"][0] and got["nod"][1].startswith("listen - "), got["nod"])
        self.assertEqual(got["later"], "react - Curious Tilt.fbx")

    def test_the_same_point_again_keeps_her_arm_up(self):
        got = self.staged("""
            const name = 'point - Casual Point Left.fbx';
            av.pointAt(0.8, 0); const clip = actions[name].getClip(); await adv(3);
            clip.duration = 8;
            const share = () => { const w = weight(name); return w / (1 + w); };
            const out = [];
            for (const wait of [4, 7.7]) {   // Holding, then part way through lowering
                av.pointAt(0.8, 0); await adv(wait);
                const before = share(); av.pointAt(0.8, 0);
                let low = 1; const time = actions[name].time;
                await adv(1, () => { low = Math.min(low, share()); });
                out.push({ before, low, time, accent: av.body.accent });
                await adv(10);
            }
            return out;""")
        for again in got:
            self.assertGreater(again["before"], 0.2, got)
            self.assertGreaterEqual(again["low"], again["before"] - 0.01, got)
            self.assertEqual(again["accent"], "point - Casual Point Left.fbx")
        self.assertGreater(got[0]["time"], 2, got)   ## Back to the hold, not to the start of the clip

    ## ---------- the mascot's outline and framing (docs/tickets/mascot-overhaul.md) ----------
    def test_c10_shift_is_infinite_first_then_zero_while_still_and_above_zero_when_a_hand_moves(self):
        self.page.add_script_tag(content=STAGE)
        got = self.page.evaluate("""async () => {
            const shifts = [], gls = [];
            const { av, adv } = await stage(1, { clips: [], view: 'full',
                onFrame: (gl, s) => { shifts.push(s === Infinity ? 'inf' : s); gls.push(!!gl.readPixels); } },
                'width:320px;height:430px');
            const first = shifts[0];
            av.vrm.humanoid.autoUpdateHumanBones = false;   // Hold the bones where they are: only what we move moves
            await adv(0.3);
            let n = shifts.length; await adv(0.5);
            const still = shifts.slice(n);
            const moved = [];
            for (const name of ['leftHand', 'rightHand']) {
                av.vrm.humanoid.getRawBoneNode(name).position.y += 0.1;
                n = shifts.length; await adv(0.1);
                moved.push(shifts.slice(n)[0]);
            }
            n = shifts.length; await adv(0.2);
            const after = shifts.slice(n);
            av.pause(true); n = shifts.length;
            for (let i = 0; i < 5; i++) await new Promise(requestAnimationFrame);
            const paused = shifts.length - n;
            av.pause(false);
            document.querySelector('canvas').style.height = '400px';
            await new Promise(r => setTimeout(r, 100));
            n = shifts.length; await adv(0.3);
            return { first, still, moved, after, paused, resized: shifts.slice(n - 1), gl: gls.every(Boolean) };
        }""")
        self.assertEqual(got["first"], "inf")
        self.assertTrue(got["still"] and max(got["still"]) < 0.01, got["still"])
        self.assertTrue(all(s > 3 for s in got["moved"]), got["moved"])   ## 10 cm is many CSS px at this size
        self.assertLess(max(got["after"]), 0.01)
        self.assertEqual(got["paused"], 0)
        self.assertIn("inf", got["resized"])
        self.assertTrue(got["gl"])

    def test_box_height_adds_room_without_moving_or_resizing_her(self):
        self.page.add_script_tag(content=STAGE)
        got = self.page.evaluate("""async () => {
            const shoot = async (css, extra) => {
                let box = null, mesh = null;
                const { av, adv, T } = await stage(1, { clips: [], view: 'full', pixelRatio: 1, ...extra, onFrame: gl => {
                    const w = gl.drawingBufferWidth, h = gl.drawingBufferHeight, px = new Uint8Array(w * h * 4);
                    gl.readPixels(0, 0, w, h, gl.RGBA, gl.UNSIGNED_BYTE, px);
                    let x0 = w, x1 = -1, y0 = h, y1 = -1;
                    for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) if (px[(y * w + x) * 4 + 3] > 64) {
                        x0 = Math.min(x0, x); x1 = Math.max(x1, x); y0 = Math.min(y0, h - 1 - y); y1 = Math.max(y1, h - 1 - y);
                    }
                    box = [x0, y0, x1, y1];
                } }, css);
                mesh = new T.Mesh(new T.SphereGeometry(0.2, 32, 16), new T.MeshBasicMaterial({ color: 0xffffff }));
                mesh.scale.set(0.8, 1.5, 0.1);
                mesh.position.set(0.1, 0.8, 0);
                av.vrm.scene.parent.add(mesh);
                await adv(0.2);
                av.pause(true);
                return { box, fov: av.camera.fov, at: [[0, 0, 0], [0.4, 1.5, 0], [-0.3, 0.2, 0.2]].map(p => {
                    const v = new T.Vector3(...p).project(av.camera);
                    const c = document.querySelector('canvas');
                    return [(v.x + 1) / 2 * c.clientWidth, (1 - v.y) / 2 * c.clientHeight];
                }) };
            };
            return { plain: await shoot('width:320px;height:350px', {}),
                     tall: await shoot('width:320px;height:430px', { boxHeight: 350 }),
                     same: await shoot('width:320px;height:350px', { boxHeight: 350 }),
                     bust: await shoot('width:200px;height:500px', { view: 'bust' }) };
        }""")
        plain, tall = got["plain"], got["tall"]
        for (x, y), (tx, ty) in zip(plain["at"], tall["at"], strict=True):
            self.assertAlmostEqual(tx, x, delta=0.01)
            self.assertAlmostEqual(ty, y + 40, delta=0.01)       ## The same place in the box, 40 px below the new top
        x0, y0, x1, y1 = plain["box"]
        self.assertTrue(0 < x0 < x1 and 0 < y0 < y1, plain["box"])
        for a, b in zip((x0, y0 + 40, x1, y1 + 40), tall["box"], strict=True):
            self.assertAlmostEqual(a, b, delta=1, msg=(plain["box"], tall["box"]))
        self.assertGreater(tall["fov"], 26)
        self.assertEqual(got["same"]["at"], plain["at"])
        self.assertEqual([plain["fov"], got["same"]["fov"], got["bust"]["fov"]], [26, 26, 26])   ## Default: unchanged

    def test_an_unchanged_size_doesnt_clear_the_canvas_again(self):
        """ResizeObserver reports once unasked: resizing then would wipe a canvas that has just been shown."""
        self.page.add_script_tag(content=STAGE)
        got = self.page.evaluate("""async () => {
            let sets = 0;
            new MutationObserver(m => { sets += m.length; })
                .observe(document.body, { subtree: true, attributes: true, attributeFilter: ['width'] });
            await stage(1, { clips: [], view: 'full' }, 'width:320px;height:430px');
            const settle = async () => { for (let i = 0; i < 4; i++) await new Promise(requestAnimationFrame); };
            await settle();
            const started = sets;
            document.querySelector('canvas').style.height = '400px';
            await settle();
            return [started, sets - started];
        }""")
        self.assertEqual(got, [2, 1])   ## The renderer's own first set and frame()'s; then one per real resize


if __name__ == "__main__":
    unittest.main()
