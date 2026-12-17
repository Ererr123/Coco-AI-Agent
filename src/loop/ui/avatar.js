// Her 3D avatar (phase 10, B2/B3): a VRM model (made in VRoid Studio) drawn with three.js + three-vrm.
// No model changes, nothing from the model's text: she moves from the window's events only.
//   state     idle (breathes, blinks, looks around), listening (looks at you, head tilt), thinking (glances away),
//             tool (looks down; at the screen for a look), speaking (mouth), waiting (looks at you, half smile)
//   mouth(v)  loudness of the audio playing right now (0..1, from speaker.py), so her mouth follows her voice
// GPU budget (B.5): capped fps, small canvas, no shadows, and nothing drawn while the page is hidden.
import * as T from "./vendor/three-vrm-bundle.js";
import { addAccessories } from "./accessories.js";
import { applyLook, addLights, addFaces } from "./look.js";

const lerp = (a, b, k) => a + (b - a) * k;
const rand = (a, b) => a + Math.random() * (b - a);

// Where she looks in each state, relative to her head (x: her left, y: up, z: towards you)
const GAZE = {
  idle: null,                                  // looks around now and then
  listening: { x: 0, y: 0, z: 1 },
  speaking: { x: 0, y: -0.02, z: 1 },
  waiting: { x: 0, y: 0, z: 1 },
  thinking: { x: 0.45, y: 0.28, z: 0.8 },
  tool: { x: -0.1, y: -0.45, z: 0.7 },
};
const TILT = { listening: 0.09, thinking: -0.06, waiting: 0.05 };   // Head roll (radians)
const SMILE = { idle: 0.25, listening: 0.3, waiting: 0.45, speaking: 0.15, thinking: 0, tool: 0 };   // Models without her faces
// Her face per state (look.js): which expression and how much. Talking loosens it so her mouth can move.
// Idle has none of its own: her face rests, and a smirk comes and goes now and then (see moodFor).
const FACE = { listening: ["curious", 0.8], waiting: ["grin", 0.75], speaking: ["smirk", 0.45],
               thinking: ["think", 0.85], tool: ["think", 0.45] };
const BASE_TILT = 0.06;   // Her head rests tilted a little to her right

// keepFrame: keep the last drawn frame readable (the mascot traces her outline from it to shape its window)
// pixelRatio: drawn pixels per screen pixel. The small mascot is drawn at 2x and shrunk by the page, which smooths
// her hair and face; at 1x she looks blocky.
export async function startAvatar(canvas, url, { fps = 30, view = "bust", keepFrame = false, pixelRatio = 0 } = {}) {
  const renderer = new T.WebGLRenderer({ canvas, alpha: true, antialias: true, powerPreference: "low-power",
                                         preserveDrawingBuffer: keepFrame });
  renderer.setPixelRatio(pixelRatio || Math.min(window.devicePixelRatio || 1, 1.5));
  renderer.outputColorSpace = T.SRGBColorSpace;
  const scene = new T.Scene();
  const camera = new T.PerspectiveCamera(26, 1, 0.1, 20);
  addLights(T, scene);

  const loader = new T.GLTFLoader();
  loader.register(parser => new T.VRMLoaderPlugin(parser));
  const gltf = await loader.loadAsync(url);
  const vrm = gltf.userData.vrm;
  if (!vrm) throw new Error("not a VRM model");
  T.VRMUtils.removeUnnecessaryVertices(gltf.scene);
  if (T.VRMUtils.combineSkeletons) T.VRMUtils.combineSkeletons(gltf.scene);
  T.VRMUtils.rotateVRM0(vrm);   // VRM 0.x models face the other way
  vrm.scene.traverse(o => { o.frustumCulled = false; });
  scene.add(vrm.scene);
  applyLook(T, vrm);
  const jewellery = addAccessories(T, vrm);   // Earring, tattoo: measured in her rest pose, before she moves

  const bone = name => vrm.humanoid.getNormalizedBoneNode(name);
  const B = Object.fromEntries(["hips", "spine", "chest", "upperChest", "neck", "head", "leftUpperArm", "rightUpperArm",
    "leftLowerArm", "rightLowerArm", "leftHand", "rightHand", "leftShoulder", "rightShoulder"].map(n => [n, bone(n)]));
  const face = vrm.expressionManager;
  const has = name => !!(face && face.getExpression(name));
  const faces = addFaces(T, vrm);   // Her smirk and grin; empty for a model without VRoid's face shapes
  const smileName = faces.length ? null : has("relaxed") ? "relaxed" : has("happy") ? "happy" : null;

  // Frame her: bust in the window, whole figure for the mascot
  vrm.scene.updateMatrixWorld(true);
  const headPos = new T.Vector3();
  (B.head || vrm.scene).getWorldPosition(headPos);
  const target = new T.Object3D();
  scene.add(target);
  if (vrm.lookAt) vrm.lookAt.target = target;
  function frame() {
    const w = canvas.clientWidth || 300, h = canvas.clientHeight || 400;
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    const top = headPos.y + 0.3, bottom = view === "full" ? 0 : headPos.y - 0.68;   // The head bone is at the jaw: leave room for hair
    const height = top - bottom, centre = (top + bottom) / 2;
    const tan = Math.tan(T.MathUtils.degToRad(camera.fov / 2));
    const halfWidth = view === "full" ? 0.3 : 0.24;   // Shoulders, with a little room
    const dist = Math.max(height / 2 / tan, halfWidth / (tan * camera.aspect)) * 1.04;
    camera.position.set(-dist * 0.1, centre + 0.03 + dist * 0.06, dist);   // A little above her, off to her right
    camera.lookAt(0, centre, 0);
    camera.updateProjectionMatrix();
  }
  frame();
  new ResizeObserver(frame).observe(canvas);

  // ---------- what she's doing ----------
  let state = "idle", detail = "";
  let mouthTarget = 0, mouth = 0;
  const gaze = new T.Vector3(0, 0, 1), gazeGoal = new T.Vector3(0, 0, 1);
  let nextGlance = 0, nextBlink = rand(1, 4), blinkT = -1;
  let tilt = 0, smile = 0, nod = 0, gesture = 0, shift = 0, shiftGoal = 0, nextShift = rand(4, 9);
  const faceW = Object.fromEntries(faces.filter(n => !n.endsWith("Eyes")).map(n => [n, 0]));
  // Idle: her face mostly rests; every few seconds a smirk comes and goes
  let mood = null, moodUntil = 0, nextMood = rand(3, 7);
  function moodFor(t) {
    if (state !== "idle") return FACE[state] || null;
    if (mood && t > moodUntil) { mood = null; nextMood = t + rand(5, 12); }
    if (!mood && t > nextMood) { mood = Math.random() < 0.8 ? ["smirk", rand(0.5, 0.8)] : ["grin", 0.4]; moodUntil = t + rand(2, 4); }
    return mood;
  }

  function pickGlance(t) {
    // Idle: mostly at you, sometimes off to the side for a moment
    const away = Math.random() < 0.45;
    gazeGoal.set(away ? rand(-0.5, 0.5) : rand(-0.08, 0.08), away ? rand(-0.15, 0.2) : rand(-0.04, 0.04), 1);
    nextGlance = t + (away ? rand(0.8, 2) : rand(2.5, 6));
  }

  let last = performance.now(), elapsed = 0, since = 0, paused = false, frames = 0;
  const step = 1 / fps;
  function tick() {
    requestAnimationFrame(tick);
    const now = performance.now(), dt = Math.min((now - last) / 1000, 0.1);
    last = now;
    if (paused || document.hidden) return;
    since += dt;
    if (since < step) return;           // fps cap: the GPU is mostly hers (the language model's)
    const d = since; since = 0; elapsed += d;
    const t = elapsed;

    // Gaze: a goal per state, idle picks its own; eyes move fast, the head follows slowly
    const g = GAZE[state];
    if (g) gazeGoal.set(g.x, g.y, g.z);
    else if (t > nextGlance) pickGlance(t);
    if (state === "tool" && /look|screen|image/.test(detail)) gazeGoal.set(0, -0.2, 1);   // Looking at your screen
    gaze.lerp(gazeGoal, 1 - Math.exp(-d * 12));
    target.position.set(headPos.x + gaze.x, headPos.y + gaze.y, headPos.z + gaze.z * 1.2);

    // Body: relaxed, breathing, a slow sway, and now and then her weight moves to the other hip
    if (t > nextShift) { shiftGoal = shiftGoal > 0 ? rand(-1, -0.4) : rand(0.4, 1); nextShift = t + rand(6, 14); }
    shift = lerp(shift, shiftGoal, 1 - Math.exp(-d * 1.2));
    const breath = Math.sin(t * 1.6), sway = Math.sin(t * 0.35);
    if (B.hips) { B.hips.rotation.z = shift * 0.035 - sway * 0.015; B.hips.rotation.y = sway * 0.03; }
    if (B.spine) { B.spine.rotation.x = 0.02 + breath * 0.012; B.spine.rotation.z = -shift * 0.03 + sway * 0.012; }
    if (B.chest) { B.chest.rotation.x = breath * 0.018; B.chest.rotation.y = -sway * 0.02; }
    // Talking: her right hand comes up and moves with her voice; thinking: a little slower to settle
    const talking = state === "speaking" ? 0.55 + mouth * 0.8 : 0;
    gesture = lerp(gesture, Math.min(1, talking), 1 - Math.exp(-d * (talking ? 3 : 1.5)));
    poseArms(breath, sway, gesture, t);

    // Head: follows the eyes a little, tilts with the state, nods while talking
    tilt = lerp(tilt, TILT[state] || 0, 1 - Math.exp(-d * 3));
    nod = state === "speaking" ? lerp(nod, mouth * 0.05, 0.3) : lerp(nod, 0, 0.1);
    if (B.neck) { B.neck.rotation.y = gaze.x * 0.25; B.neck.rotation.x = -gaze.y * 0.2; }
    if (B.head) {
      B.head.rotation.y = gaze.x * 0.2 + Math.sin(t * 0.5) * 0.02;
      B.head.rotation.x = -gaze.y * 0.15 + nod + Math.sin(t * 0.8) * 0.01;
      B.head.rotation.z = BASE_TILT + tilt + Math.sin(t * 0.4) * 0.015;
    }

    // Face: blinking, a resting smile per state, and the mouth from her voice
    if (face) {
      if (blinkT < 0 && t > nextBlink) blinkT = 0;
      let blink = 0;
      if (blinkT >= 0) {
        blinkT += d;
        blink = blinkT < 0.07 ? blinkT / 0.07 : Math.max(0, 1 - (blinkT - 0.07) / 0.1);
        if (blinkT > 0.17) { blinkT = -1; nextBlink = t + (Math.random() < 0.2 ? 0.25 : rand(2, 5.5)); }
      }
      face.setValue("blink", blink);
      const k = mouthTarget > mouth ? 0.6 : 0.3;   // Opens fast, closes a little slower
      mouth = lerp(mouth, state === "speaking" || mouthTarget > 0 ? mouthTarget : 0, k);
      smile = lerp(smile, SMILE[state] ?? 0.2, 1 - Math.exp(-d * 2));
      if (smileName) face.setValue(smileName, smile * (1 - mouth * 0.6));
      if (faces.length) {
        const [want, amount] = moodFor(t) || [null, 0];
        for (const name in faceW) {
          faceW[name] = lerp(faceW[name], name === want ? amount : 0, 1 - Math.exp(-d * 2.5));
          face.setValue(name, faceW[name] * (1 - mouth * 0.7));        // Her mouth needs room to talk
          face.setValue(name + "Eyes", faceW[name] * (1 - blink));     // A blink closes the squint too
        }
      }
      face.setValue("aa", mouth * 0.9);
      if (has("oh")) face.setValue("oh", mouth * 0.35 * (0.5 + 0.5 * Math.sin(t * 7)));
    }

    vrm.update(d);
    if (jewellery) jewellery.update(d);
    renderer.render(scene, camera);
    frames++;
  }
  // Arms: both hang relaxed, elbows a little bent, swinging slightly with her sway. While she talks her right
  // forearm comes up in front of her and moves with her voice. (Normalized VRM bones: rest is a T-pose; her
  // right arm lies along -x, so +z on the upper arm lowers it, -x swings it forward and +y bends the forearm forward.)
  function poseArms(breath, sway, g, t) {
    const set = (b, x, y, z) => b && b.rotation.set(x, y, z);
    const beat = Math.sin(t * 2.3) * 0.12 + Math.sin(t * 3.7) * 0.06;   // Hand movement while talking
    set(B.rightShoulder, 0, 0, 0.04 + breath * 0.008);
    set(B.rightUpperArm, 0.05 + sway * 0.03 - g * 0.35, 0, 1.22 - g * 0.05 + breath * 0.01);
    set(B.rightLowerArm, 0, 0.22 + g * (1.3 + beat), 0);
    set(B.rightHand, 0, g * 0.3, 0.12 - g * 0.2);
    set(B.leftShoulder, 0, 0, -0.04 - breath * 0.008);
    set(B.leftUpperArm, 0.05 - sway * 0.03, 0, -1.22 - breath * 0.01);
    set(B.leftLowerArm, 0, -0.22, 0);
    set(B.leftHand, 0, 0, -0.12);
  }

  pickGlance(0);
  tick();

  return {
    setState(s, det) { state = s in SMILE ? s : "idle"; detail = det || ""; },
    mouth(v) { mouthTarget = Math.max(0, Math.min(1, Number(v) || 0)); },
    pause(p) { paused = !!p; },
    get frames() { return frames; },   // Drawn so far (checking the fps cap and that it pauses)
    vrm, camera,
  };
}
