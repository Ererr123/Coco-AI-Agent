// Her 3D avatar (phase 10, B2/B3): a VRM model (made in VRoid Studio) drawn with three.js + three-vrm.
// No model changes, nothing from the model's text: she moves from the window's events only.
//   state     idle (breathes, blinks, looks around), listening (looks at you, head tilt), thinking (glances away),
//             tool (looks down; at the screen for a look), speaking (mouth), waiting (looks at you, half smile)
//   mouth(v)  loudness of the audio playing right now (0..1, from speaker.py), so her mouth follows her voice
// Her body (docs/coco-movement-plan.md, stage 1): with clips in ui/avatar/anims/ (anims.js), real motion plays and
// crossfades by state, a different idle each time; without them, the hand-made pose below. Either way her gaze,
// head, breathing, blinks and face are this file's layer on top. Her movement rules (docs/coco-look.md): nothing
// loops on a short cycle, everything eases out, she's half a beat behind, and her eyes arrive last.
// GPU budget (B.5): capped fps, small canvas, no shadows, and nothing drawn while the page is hidden.
import * as T from "./vendor/three-vrm-bundle.js";
import { addAccessories } from "./accessories.js";
import { applyLook, addLights, addFaces } from "./look.js";
import { loadClips } from "./anims.js";
import { addBodyColliders, addSkirtColliders, calmFrontStrands, createSpringStepper, springFrontStrands } from "./body.js";

const lerp = (a, b, k) => a + (b - a) * k;
const rand = (a, b) => a + Math.random() * (b - a);

// A critically damped spring: eases out, never overshoots or bounces. omega: how quickly it gets there.
function spring(s, goal, omega, dt) {
  const f = 1 + 2 * dt * omega, oo = omega * omega, hoo = dt * oo, hhoo = dt * hoo, inv = 1 / (f + hhoo);
  const x = (f * s.x + dt * s.v + hhoo * goal) * inv;
  s.v = (s.v + hoo * (goal - s.x)) * inv;
  s.x = x;
  return x;
}
const sp = (x = 0) => ({ x, v: 0 });

// Smooth noise: wanders without a cycle you can spot (sines repeat; this doesn't)
function makeNoise(seed) {
  const r = i => { const s = Math.sin((i + seed * 101.7) * 127.1) * 43758.5453; return s - Math.floor(s); };
  return t => {
    const i = Math.floor(t), f = t - i, k = f * f * (3 - 2 * f);
    return lerp(r(i), r(i + 1), k) * 2 - 1;
  };
}

// Where she looks in each state, relative to her head (x: her left, y: up, z: towards you)
const GAZE = {
  idle: null,                                  // looks around now and then
  listening: { x: 0, y: 0, z: 1 },
  speaking: { x: 0, y: -0.02, z: 1 },
  waiting: { x: 0, y: 0, z: 1 },
  thinking: { x: 0.45, y: 0.28, z: 0.8 },      // Up and to her left
  tool: { x: -0.1, y: -0.45, z: 0.7 },
};
const TILT = { listening: 0.09, thinking: -0.06, waiting: 0.05 };   // Head roll (radians)
const SMILE = { idle: 0.25, listening: 0.3, waiting: 0.45, speaking: 0.15, thinking: 0, tool: 0 };   // Models without her faces
// Her face per state (look.js): which expression and how much. Talking loosens it so her mouth can move.
// Idle has none of its own: her face rests, and a smirk comes and goes now and then (see moodFor).
const FACE = { listening: ["curious", 0.8], waiting: ["grin", 0.75], speaking: ["smirk", 0.45],
               thinking: ["think", 0.85], tool: ["think", 0.45] };
const BASE_TILT = 0.06;   // Her head rests tilted a little to her right
// Her clips (anims.js roles). Each state has a base she stands in (idle when she has no clip of its own kind), and
// one-off moves dropped in on top now and then: a gesture while she talks, a nod while you talk, a fidget when idle.
// The one-off moves are loaded upper body only: her hips and legs stay in the base, so her feet never slide.
// While she runs a tool she stands in her idle and looks at the screen: the thinking clip holds her thumb 6 mm from her
// lip with her head turned up and to the left, so looking down at the screen put her face into her hand.
const BASE = { idle: "idle", waiting: "idle", listening: "idle", speaking: "idle", thinking: "think", tool: "idle" };
const ACCENT = { speaking: ["talk", [0.4, 1], [1.5, 3.5]],      // kind, first one after (s), then one every (s)
                 listening: ["listen", [2, 4], [4, 8]],         // Only while you're talking to her ("talk now")
                 idle: ["fidget", [15, 30], [25, 50]] };
const HOLD = new Set(["think"]);   // Stopped where her hand is nearest her face, and held: a beat too long
const ACCENTS = Object.values(ACCENT).map(a => a[0]);
const USED = [...new Set([...Object.values(BASE), ...ACCENTS, "react", "point", "sit", "walk"])];
const EYES_LAG = 0.22;   // Seconds after her head starts turning that her eyes follow
// Stage 3 reactions (speech/emotion.py): temporary face override + matching upper-body react - *.fbx clip hints.
const REACT_FACE = {
  sarcastic: ["smirk", 0.8], amused: ["grin", 0.75], dismissive: ["think", 0.65],
  relieved: ["smirk", 0.5], greet: ["grin", 0.7], curious: ["curious", 0.8],
};
const REACT_HINTS = {
  sarcastic: ["sarcastically", "whatever"],
  amused: ["dry chuckle"],
  dismissive: ["dismissively", "annoyed"],
  relieved: ["sighing in relief"],
  greet: ["brief nod greet"],
  curious: ["curious tilt"],
};
// Fidgets that look at something (by clip name): the clip turns her head, and her eyes get there after it, from
// [start, end] seconds into the clip, to x (her left), y (up). Her own glances wait while one plays.
const ACCENT_EYES = [[/Glance/, 1.5, 3.5, -0.75, -0.03],   // An unimpressed look off to her right
                     [/Cuff/, 1.2, 3.6, 0.3, -0.9],        // Down at the cuff she's fixing
                     [/Glove/, 1.4, 3.8, -0.45, -0.9]];    // Down at her hand
export function accentLook(name) {
  const e = ACCENT_EYES.find(([re]) => re.test(name));
  return e ? { from: e[1], to: e[2], x: e[3], y: e[4] } : null;
}

// keepFrame: keep the last drawn frame readable (the mascot traces her outline from it to shape its window)
// pixelRatio: drawn pixels per screen pixel. The small mascot is drawn at 2x and shrunk by the page, which smooths
// her hair and face; at 1x she looks blocky.
// clips: URLs of her animation clips (window.py lists ui/avatar/anims/); none, she keeps the hand-made pose.
export async function startAvatar(canvas, url,
                                  { fps = 30, view = "bust", keepFrame = false, pixelRatio = 0, clips = [] } = {}) {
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
  // Her body, measured from her mesh in her rest pose, for her hair to collide with; her hands push her coat skirt
  // aside; her long white front strands hang on springs from her chin (not stiff from her crown) and swing less (body.js)
  springFrontStrands(T, vrm);
  addBodyColliders(T, vrm);
  addSkirtColliders(T, vrm);
  calmFrontStrands(vrm);
  const springs = createSpringStepper(vrm);

  const bone = name => vrm.humanoid.getNormalizedBoneNode(name);
  const B = Object.fromEntries(["hips", "spine", "chest", "upperChest", "neck", "head", "leftUpperArm", "rightUpperArm",
    "leftLowerArm", "rightLowerArm", "leftHand", "rightHand", "leftShoulder", "rightShoulder"].map(n => [n, bone(n)]));
  const face = vrm.expressionManager;
  const has = name => !!(face && face.getExpression(name));
  const faces = addFaces(T, vrm);   // Her smirk and grin; empty for a model without VRoid's face shapes
  const smileName = faces.length ? null : has("relaxed") ? "relaxed" : has("happy") ? "happy" : null;

  // Frame her: bust in the window, whole figure for the mascot (measured in her rest pose, before any clip)
  vrm.scene.updateMatrixWorld(true);
  const headPos = new T.Vector3();
  (B.head || vrm.scene).getWorldPosition(headPos);
  const target = new T.Object3D();
  scene.add(target);
  if (vrm.lookAt) vrm.lookAt.target = target;
  let camDist = 1, camCentre = headPos.y, camY = headPos.y, camXOff = 0;
  function frame() {
    const w = canvas.clientWidth || 300, h = canvas.clientHeight || 400;
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    const top = headPos.y + 0.3, bottom = view === "full" ? 0 : headPos.y - 0.68;   // The head bone is at the jaw: leave room for hair
    const height = top - bottom, centre = (top + bottom) / 2;
    const tan = Math.tan(T.MathUtils.degToRad(camera.fov / 2));
    const halfWidth = view === "full" ? 0.3 : 0.24;   // Shoulders, with a little room
    const dist = Math.max(height / 2 / tan, halfWidth / (tan * camera.aspect)) * 1.04;
    camDist = dist; camCentre = centre; camY = centre + 0.03 + dist * 0.06; camXOff = -dist * 0.1;
    camera.position.set(camXOff, camY, dist);   // A little above her, off to her right
    camera.lookAt(0, centre, 0);
    camera.updateProjectionMatrix();
  }
  frame();
  new ResizeObserver(frame).observe(canvas);

  // ---------- her clips ----------
  const library = clips && clips.length ? await loadClips(T, clips, vrm, USED, [...ACCENTS, "react", "point"], ["walk"]) : {};   // Only kinds she plays now
  const has_ = role => !!(library[role] && library[role].length);
  // Clips only with an idle to stand in: every state falls back to it, so without one she'd stand in her rest pose
  // (a T-pose) or stay in a held thinking clip after she stopped thinking. Then she keeps the hand-made pose.
  const mixer = has_("idle") ? new T.AnimationMixer(vrm.scene) : null;
  // Where a held clip stops: the moment one hand is nearest her head (hand to chin), found by stepping through it
  const holdAt = new Map();
  const hands = [B.leftHand, B.rightHand].filter(Boolean);
  for (const role of HOLD) for (const clip of B.head && hands.length ? library[role] || [] : []) {
    const m = new T.AnimationMixer(vrm.scene), a = m.clipAction(clip), hp = new T.Vector3(), hand = new T.Vector3();
    a.play();
    let best = clip.duration * 0.5, near = Infinity;
    for (let k = 1; k < 24; k++) {
      m.setTime(clip.duration * k / 24); vrm.scene.updateMatrixWorld(true); B.head.getWorldPosition(hp);
      for (const h of hands) {
        const dist = h.getWorldPosition(hand).distanceTo(hp);
        if (dist < near) { near = dist; best = clip.duration * k / 24; }
      }
    }
    a.stop(); m.uncacheRoot(vrm.scene); vrm.humanoid.resetNormalizedPose();
    holdAt.set(clip, best);
  }
  // The clip's pose of each bone we add to (head, neck, chest), as the mixer last set it: rest until then
  const clipPose = new Map(["neck", "head", "chest"].map(bone).filter(Boolean).map(b => [b, new T.Quaternion()]));
  const lastOf = {};   // The last clip of each kind: never the same twice running
  function pick(role) {
    const list = library[role];
    let clip = list[Math.floor(Math.random() * list.length)];
    if (list.length > 1 && clip === lastOf[role]) clip = list[(list.indexOf(clip) + 1) % list.length];
    return (lastOf[role] = clip);
  }
  // The base: clips crossfading by weight (fades), one at full weight once a fade is done
  const fades = new Map();   // action -> { w, to, rate }
  const base = { role: null, clip: null, action: null, until: 0 };
  let sitting = false, sitClip = null, walking = null, walkCamTarget = 0;
  let walkPhase = null, walkPhaseUntil = 0, walkClip = null;   // start | loop | turn-left | turn-right | stop | null
  const bodyYaw = sp();
  const WALK_YAWS = {
    front: 0, down: 0,
    back: Math.PI, up: Math.PI,
    left: Math.PI * 0.5,
    right: -Math.PI * 0.5,
    "front-left": Math.PI * 0.25, "down-left": Math.PI * 0.25,
    "front-right": -Math.PI * 0.25, "down-right": -Math.PI * 0.25,
    "back-left": Math.PI * 0.75, "up-left": Math.PI * 0.75,
    "back-right": -Math.PI * 0.75, "up-right": -Math.PI * 0.75,
  };
  function shortestYaw(from, to) {
    let diff = (to - from + Math.PI) % (2 * Math.PI);
    if (diff < 0) diff += 2 * Math.PI;
    return from + diff - Math.PI;
  }
  function walkLoopClips() {
    if (!has_("walk")) return [];
    const loops = library.walk.filter(c => {
      const n = c.name.toLowerCase();
      return !n.includes("start") && !n.includes("stop") && !n.includes("turn") && !n.includes("cowgirl") && !n.includes("sexy");
    });
    return loops.length ? loops : library.walk;
  }
  function walkTransClip(kind) {
    if (!has_("walk")) return null;
    const key = kind === "start" ? "start walking"
      : kind === "stop" ? "stop walking"
      : kind === "turn-left" ? "turn left"
      : kind === "turn-right" ? "turn right" : null;
    if (!key) return null;
    return library.walk.find(c => c.name.toLowerCase().includes(key)) || null;
  }
  function beginWalk(dir, yaw) {
    const wasWalking = !!walking;
    const prevYaw = walkCamTarget;
    sitting = false; sitClip = null; walking = dir; walkCamTarget = yaw;
    if (!wasWalking) {
      const startClip = walkTransClip("start");
      if (startClip) { walkPhase = "start"; walkClip = startClip; walkPhaseUntil = elapsed + Math.min(startClip.duration, 1.1); return; }
      walkPhase = "loop"; walkClip = walkLoopClips()[0] || null; walkPhaseUntil = Infinity;
      return;
    }
    const delta = shortestYaw(prevYaw, yaw) - prevYaw;
    if (Math.abs(delta) > Math.PI * 0.35) {
      const tKind = delta > 0 ? "turn-left" : "turn-right";
      const tClip = walkTransClip(tKind);
      if (tClip) { walkPhase = tKind; walkClip = tClip; walkPhaseUntil = elapsed + Math.min(tClip.duration, 0.75); return; }
    }
    if (walkPhase === "stop" || !walkPhase) {
      walkPhase = "loop"; walkClip = walkLoopClips()[0] || null; walkPhaseUntil = Infinity;
    }
  }
  function endWalk() {
    if (!walking) { walkCamTarget = 0; return; }
    walking = null; walkCamTarget = 0;
    const stopClip = walkTransClip("stop");
    if (stopClip) { walkPhase = "stop"; walkClip = stopClip; walkPhaseUntil = elapsed + Math.min(stopClip.duration, 1.0); }
    else { walkPhase = null; walkClip = null; walkPhaseUntil = 0; }
  }
  function playBase(role, t, fade, forcedClip = null, once = false) {
    const clip = forcedClip || pick(role), action = mixer.clipAction(clip);
    if (action !== base.action) {
      action.reset();
      action.setLoop(HOLD.has(role) || once ? T.LoopOnce : T.LoopRepeat, Infinity);
      action.clampWhenFinished = true;
      action.play();
      for (const f of fades.values()) Object.assign(f, { to: 0, rate: 1 / fade });
      // The first clip starts at full weight: whatever weight is missing shows her rest pose, a T-pose
      fades.set(action, { w: !base.action ? 1 : fades.has(action) ? fades.get(action).w : 0, to: 1, rate: 1 / fade });
    }
    action.paused = false;
    // A short clip loops a few times, a long one plays through; then another of the same kind takes over
    base.until = HOLD.has(role) ? Infinity : t + Math.max(clip.duration * Math.ceil(9 / Math.max(clip.duration, 1)), rand(9, 15));
    Object.assign(base, { role, clip, action });
  }
  // One-off moves: blended in over a third of a second, out over half a second as the clip ends
  let accent = null, nextAccent = Infinity;
  const ease = x => { x = Math.max(0, Math.min(1, x)); return x * x * (3 - 2 * x); };
  function accentFor(s, det) {
    const a = ACCENT[s];
    if (!a || !has_(a[0]) || (s === "listening" && det !== "talk now")) return null;
    return a;
  }

  // ---------- what she's doing ----------
  let state = "idle", detail = "", stateSince = 0;
  const VOWELS = ["aa", "ih", "ou", "ee", "oh"];
  let mouthTarget = 0, mouth = 0, activeTrack = null;   // activeTrack: { fps, frames, open, stress, nextStress, startMs }
  let reactFace = null;                                 // { name, amount, until }
  let customGaze = null;                                // { x, y } from mouse pointer (Stage 4 mascot)
  let pointTarget = null;                               // { x, y, until } gaze while a Stage 5 point clip plays
  const stressNod = sp();
  const goal = new T.Vector3(0, 0, 1);      // Where she means to look
  const eyeGoal = new T.Vector3(0, 0, 1);   // Where her eyes are headed: the goal, a beat after her head starts
  let goalChanged = 0;
  const head = { x: sp(), y: sp(0) }, eyes = { x: sp(), y: sp() }, chestTurn = sp();
  let nextGlance = 0, nextBlink = rand(1, 4), blinkT = -1;
  const tilt = sp(), smile = sp(), nod = sp(), gesture = sp(), shift = sp();
  let shiftGoal = 0, nextShift = rand(4, 9);
  const noise = [1, 2, 3, 4, 5, 6].map(makeNoise);
  const faceW = Object.fromEntries(faces.filter(n => !n.endsWith("Eyes")).map(n => [n, sp()]));
  // Idle: her face mostly rests; every few seconds a smirk comes and goes
  let mood = null, moodUntil = 0, nextMood = rand(3, 7);
  function moodFor(t) {
    if (reactFace) {
      if (t < reactFace.until) return [reactFace.name, reactFace.amount];
      reactFace = null;
    }
    if (state !== "idle") return FACE[state] || null;
    if (mood && t > moodUntil) { mood = null; nextMood = t + rand(5, 12); }
    if (!mood && t > nextMood) { mood = Math.random() < 0.8 ? ["smirk", rand(0.5, 0.8)] : ["grin", 0.4]; moodUntil = t + rand(2, 4); }
    return mood;
  }
  function lookTo(x, y, z, t) {
    if (Math.abs(goal.x - x) + Math.abs(goal.y - y) > 0.02) goalChanged = t;
    goal.set(x, y, z);
  }
  function pickGlance(t) {
    // Idle: mostly at you, sometimes off to the side for a moment
    const away = Math.random() < 0.45;
    lookTo(away ? rand(-0.5, 0.5) : rand(-0.08, 0.08), away ? rand(-0.15, 0.2) : rand(-0.04, 0.04), 1, t);
    nextGlance = t + (away ? rand(0.8, 2) : rand(2.5, 6));
  }

  const qOffset = new T.Quaternion(), eOffset = new T.Euler();
  function addRotation(b, x, y, z) {   // On top of whatever the clip set this frame
    if (!b) return;
    qOffset.setFromEuler(eOffset.set(x, y, z));
    b.quaternion.multiply(qOffset);
  }

  let last = performance.now(), elapsed = 0, since = 0, paused = false, frames = 0, settled = false;
  const step = 1 / fps, stepGate = step * 0.85;   // Small tolerance prevents rAF beat/skip micro-stutter
  function tick() {
    requestAnimationFrame(tick);
    const now = performance.now(), dt = Math.min((now - last) / 1000, 0.1);
    last = now;
    if (paused || document.hidden) return;
    since += dt;
    if (since < stepGate) return;       // fps cap: the GPU is mostly hers (the language model's)
    const d = since; since = 0; elapsed += d;
    const t = elapsed;
    // The longer she's idle, the less she moves (down to about half)
    const energy = state === "idle" ? 1 - 0.5 * Math.min(1, (t - stateSince) / 90) : 1;

    // Gaze: pointing target (Stage 5), mouse override (Stage 4 mascot, skipped while walking), state goal, or idle picks its own.
    const g = GAZE[state], ae = state === "idle" && accent && accent.eyes, at = ae ? t - accent.start : 0;
    if (walking) lookTo(0, 0, 1, t);
    else if (pointTarget && t < pointTarget.until) lookTo(pointTarget.x * 0.75, pointTarget.y * 0.65, 1, t);
    else if (customGaze && state !== "thinking" && state !== "tool") lookTo(customGaze.x, customGaze.y, 1, t);
    else if (g) lookTo(g.x, g.y, g.z, t);
    else if (ae) { lookTo(0, 0, 1, t); nextGlance = t + rand(1, 2.5); }   // The clip turns her head
    else if (t > nextGlance) pickGlance(t);
    if (state === "tool" && /look|screen|image/.test(detail) && !(pointTarget && t < pointTarget.until)) lookTo(0, -0.2, 1, t);   // Looking at your screen
    if (t - goalChanged > EYES_LAG) eyeGoal.copy(goal);
    if (ae && at > ae.from && at < ae.to) eyeGoal.set(ae.x, ae.y, 1);
    spring(head.x, goal.x, 4.5, d); spring(head.y, goal.y, 4.5, d);
    spring(eyes.x, eyeGoal.x, 9, d); spring(eyes.y, eyeGoal.y, 9, d);
    target.position.set(headPos.x + eyes.x.x, headPos.y + eyes.y.x, headPos.z + 1.2);
    spring(chestTurn, head.x.x * 0.35, 2.2, d);   // Shoulders follow the head, slower

    // Orbit the camera instead of rotating vrm.scene.rotation.y so world-space spring-bone hair,
    // front strands, ahoge and coat skirt never whip or fold on turns (supports full 360° omni-directional walk).
    const targetCamYaw = walking ? shortestYaw(bodyYaw.x, walkCamTarget) : shortestYaw(bodyYaw.x, 0);
    const cy = spring(bodyYaw, targetCamYaw, 4.0, d);
    const wrap = Math.abs(Math.atan2(Math.sin(cy), Math.cos(cy)));
    const ox = wrap < 0.01 ? camXOff : camXOff * Math.max(0, 1 - wrap / 0.5);
    const r = Math.hypot(ox, camDist);
    const baseAng = Math.atan2(ox, camDist);
    camera.position.set(r * Math.sin(cy + baseAng), camY, r * Math.cos(cy + baseAng));
    camera.lookAt(0, camCentre, 0);

    // Body: a clip when she has them, else the hand-made pose
    const breath = Math.sin(t * 1.6);
    const n = k => noise[k]((t + k * 17) * 0.23) * energy;   // Slow wandering, never on a cycle
    if (mixer) {
      // Advance walk transition phases (start / turn -> loop, stop -> idle)
      if (walkPhase && walkPhase !== "loop" && t >= walkPhaseUntil) {
        if (walkPhase === "stop" || !walking) { walkPhase = null; walkClip = null; walkPhaseUntil = 0; }
        else { walkPhase = "loop"; walkClip = walkLoopClips()[0] || null; walkPhaseUntil = Infinity; }
      }
      const want = walkPhase && has_("walk") ? "walk"
        : sitting && has_("sit") && state !== "thinking" ? "sit"
        : has_(BASE[state]) ? BASE[state]
        : has_("idle") ? "idle" : null;
      const isTrans = want === "walk" && walkPhase !== "loop";
      if (want && want !== base.role) {
        const forced = want === "sit" ? sitClip
          : want === "walk" ? (walkClip || walkLoopClips()[0] || null) : null;
        playBase(want, t, want === "walk" ? 0.28 : HOLD.has(want) ? 0.9 : 0.7, forced, isTrans);
      } else if (want === "walk" && walkClip && base.clip !== walkClip) {
        playBase("walk", t, 0.25, walkClip, isTrans);
      } else if (want && want === "sit" && sitClip && base.clip !== sitClip) playBase("sit", t, 0.8, sitClip);
      else if (want && t > base.until && want !== "sit" && want !== "walk") playBase(want, t, 1.4);
      if (base.action && base.role === "idle") base.action.timeScale = 0.85 + 0.15 * energy;
      else if (base.action && base.role === "walk") base.action.timeScale = walkPhase === "loop" ? 0.65 : 1.0;
      else if (base.action) base.action.timeScale = 1;
      if (base.action && holdAt.has(base.clip) && base.action.time >= holdAt.get(base.clip)) base.action.paused = true;
      // A one-off move now and then (fidgets get rarer the longer she's idle)
      const spec = accentFor(state, detail);
      if (!spec) nextAccent = Infinity;
      else if (nextAccent === Infinity) nextAccent = t + rand(...spec[1]);
      else if (!accent && t > nextAccent) {
        const clip = pick(spec[0]), action = mixer.clipAction(clip);
        action.reset(); action.setLoop(T.LoopOnce, 1); action.clampWhenFinished = true; action.play();
        accent = { action, start: t, end: t + clip.duration, clip, eyes: accentLook(clip.name) };
        nextAccent = accent.end + rand(...spec[2]) / (state === "idle" ? energy : 1);
      }
      let e = 0;
      if (accent) {
        if (t >= accent.end) { accent.action.stop(); accent = null; }
        else e = ease((t - accent.start) / 0.35) * ease((accent.end - t) / 0.5);
      }
      for (const [a, f] of fades) {
        f.w += Math.sign(f.to - f.w) * Math.min(Math.abs(f.to - f.w), f.rate * d);
        if (f.w <= 0 && f.to === 0) { a.stop(); fades.delete(a); }
      }
      // The base weights always add up to 1: a new state in the middle of a crossfade left them short (down to 0.4),
      // and three.js fills whatever is missing with her rest pose, a T-pose, so her arms flew up for a moment
      let total = 0;
      for (const f of fades.values()) total += ease(f.w);
      for (const [a, f] of fades) a.setEffectiveWeight(total > 0 ? ease(f.w) / total : 0);
      // The move goes over the base at full weight: three.js gives it a share e/(1-e) of 1+e/(1-e), that is e, on the
      // bones it moves; her hips and legs, which it doesn't, stay all base
      if (accent) accent.action.setEffectiveWeight(Math.min(e, 0.999) / (1 - Math.min(e, 0.999)));
      // three.js only writes a bone when the clip's value changed since last frame. A held clip (thinking) doesn't,
      // so what we add on top (her gaze) would stay and pile up frame after frame. Put back the clip's own pose from
      // last frame first, then let the mixer write what's new.
      clipPose.forEach((q, b) => b.quaternion.copy(q));
      mixer.update(d);
      clipPose.forEach((q, b) => q.copy(b.quaternion));
      addRotation(B.chest, 0, -chestTurn.x * 0.25, 0);
    } else {
      if (t > nextShift) { shiftGoal = shiftGoal > 0 ? rand(-1, -0.4) : rand(0.4, 1); nextShift = t + rand(15, 20); }
      spring(shift, shiftGoal * energy, 1.1, d);
      const sway = n(0);
      if (B.hips) { B.hips.rotation.z = shift.x * 0.035 - sway * 0.015; B.hips.rotation.y = sway * 0.03; }
      if (B.spine) { B.spine.rotation.x = 0.02 + breath * 0.012; B.spine.rotation.z = -shift.x * 0.03 + sway * 0.012; }
      if (B.chest) { B.chest.rotation.set(breath * 0.018, -sway * 0.02 - chestTurn.x * 0.25, 0); }
      // Talking: her right hand comes up and moves with her voice
      const talking = state === "speaking" ? Math.min(1, 0.55 + mouth * 0.8) : 0;
      spring(gesture, talking, talking ? 3.5 : 2, d);
      poseArms(breath, sway, gesture.x, t);
      if (B.neck) B.neck.rotation.set(0, 0, 0);
      if (B.head) B.head.rotation.set(0, 0, 0);
    }

    // Head: follows where she looks, tilts with the state, a small nod with her voice + stress beats; on top of the clip
    spring(tilt, TILT[state] || 0, 3, d);
    spring(nod, state === "speaking" ? mouth * 0.0785 : 0, 8, d);   // Up to about 4.5 degrees with her voice
    spring(stressNod, 0, 9, d);
    addRotation(B.neck, -head.y.x * 0.2, head.x.x * 0.25, 0);
    addRotation(B.head, -head.y.x * 0.15 + nod.x + stressNod.x + n(1) * 0.012, head.x.x * 0.2 + n(2) * 0.025,
                (mixer ? 0 : BASE_TILT) + tilt.x + n(3) * 0.018);

    // Face: blinking, a resting smile per state, and the mouth from her voice
    if (face) {
      if (blinkT < 0 && t > nextBlink) blinkT = 0;
      let blink = 0;
      if (blinkT >= 0) {
        blinkT += d;
        blink = blinkT < 0.07 ? blinkT / 0.07 : Math.max(0, 1 - (blinkT - 0.07) / 0.1);
        if (blinkT > 0.17) { blinkT = -1; nextBlink = t + (Math.random() < 0.2 ? 0.25 : rand(2, 5.5)); }
      }
      // A head turn brings a blink with it, as people do
      if (blinkT < 0 && t - goalChanged < d && Math.abs(goal.x - head.x.x) > 0.3 && Math.random() < 0.6) blinkT = 0;
      face.setValue("blink", blink);
      const vOut = [0, 0, 0, 0, 0];
      if (activeTrack && activeTrack.frames.length) {
        const sec = (now - activeTrack.startMs) / 1000;
        const pos = sec * (activeTrack.fps || 60);
        if (pos >= activeTrack.frames.length) {
          activeTrack = null;
          mouthTarget = 0;
        } else {
          // Stage 3: nudge her head gently downward on each stress beat (skip stale beats after pause/hidden tab)
          while (activeTrack.nextStress < activeTrack.stress.length && sec >= activeTrack.stress[activeTrack.nextStress]) {
            if (sec - activeTrack.stress[activeTrack.nextStress] <= 0.15) stressNod.v += 0.9;
            activeTrack.nextStress++;
          }
          const i0 = Math.max(0, Math.floor(pos)), i1 = Math.min(activeTrack.frames.length - 1, i0 + 1);
          const f = Math.max(0, Math.min(1, pos - i0));
          for (let v = 0; v < 5; v++) vOut[v] = lerp(activeTrack.frames[i0][v] || 0, activeTrack.frames[i1][v] || 0, f);
          const o0 = activeTrack.open ? activeTrack.open[i0] || 0 : Math.max(...vOut);
          const o1 = activeTrack.open ? activeTrack.open[i1] || 0 : Math.max(...vOut);
          mouthTarget = lerp(o0, o1, f);
        }
      }
      const k = mouthTarget > mouth ? 0.6 : 0.3;   // Opens fast, closes a little slower
      mouth = lerp(mouth, state === "speaking" || mouthTarget > 0 ? mouthTarget : 0, k);
      spring(smile, SMILE[state] ?? 0.2, 2, d);
      if (smileName) face.setValue(smileName, smile.x * (1 - mouth * 0.6));
      if (faces.length) {
        const [want, amount] = moodFor(t) || [null, 0];
        for (const name in faceW) {
          const w = Math.max(0, spring(faceW[name], name === want ? amount : 0, 2.5, d));
          face.setValue(name, w * (1 - mouth * 0.7));        // Her mouth needs room to talk
          face.setValue(name + "Eyes", w * (1 - blink));     // A blink closes the squint too
        }
      }
      if (activeTrack) {
        for (let v = 0; v < VOWELS.length; v++) if (has(VOWELS[v])) face.setValue(VOWELS[v], vOut[v]);
      } else {
        face.setValue("aa", mouth * 0.9);
        for (let v = 1; v < VOWELS.length; v++) {
          if (has(VOWELS[v])) face.setValue(VOWELS[v], VOWELS[v] === "oh" ? mouth * 0.35 * (0.5 + 0.5 * Math.sin(t * 7)) : 0);
        }
      }
    }

    if (pointTarget && t >= pointTarget.until) pointTarget = null;

    // Match VRM.update(d) without its direct springBoneManager.update(d): run fixed-substep springs via body.js,
    // settling silently from the first applied pose before the first rendered frame so hair never pops on load.
    vrm.humanoid.update();
    if (vrm.lookAt) vrm.lookAt.update(d);
    if (vrm.expressionManager) vrm.expressionManager.update();
    if (vrm.nodeConstraintManager) vrm.nodeConstraintManager.update();
    if (!settled) { settled = true; springs.settle(1.0); }
    else springs.step(d);
    if (vrm.materials) vrm.materials.forEach(m => { if (m.update) m.update(d); });
    if (jewellery) jewellery.update(d);
    renderer.render(scene, camera);
    frames++;
  }
  // Arms without clips: both hang relaxed, elbows a little bent, swinging slightly with her sway. While she talks
  // her right forearm comes up in front of her and moves with her voice. (Normalized VRM bones: rest is a T-pose;
  // her right arm lies along -x, so +z on the upper arm lowers it, -x swings it forward and +y bends the forearm.)
  function poseArms(breath, sway, g, t) {
    const set = (b, x, y, z) => b && b.rotation.set(x, y, z);
    const beat = noise[4](t * 1.3) * 0.15 + noise[5](t * 2.1) * 0.06;   // Hand movement while talking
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
    setState(s, det) {
      const next = s in SMILE ? s : "idle";
      if (next !== state) {   // A new state: its own first move, and the last non-reaction move eases out now
        stateSince = elapsed; nextAccent = Infinity;
        if (accent && !accent.isReact) { accent.end = Math.min(accent.end, elapsed + 0.5); accent.eyes = null; }
      }
      state = next; detail = det || "";
    },
    mouth(v) { if (!activeTrack) mouthTarget = Math.max(0, Math.min(1, Number(v) || 0)); },
    mouthTrack(track) {
      activeTrack = track && Array.isArray(track.frames) && track.frames.length
        ? { fps: track.fps || 60, frames: track.frames, open: track.open || null,
            stress: Array.isArray(track.stress) ? track.stress : [], nextStress: 0, startMs: performance.now() }
        : null;
      if (!activeTrack) mouthTarget = 0;
    },
    react(emotion) {
      const f = REACT_FACE[emotion];
      if (!f) return false;
      reactFace = { name: f[0], amount: f[1], until: elapsed + 2.4 };
      const hints = REACT_HINTS[emotion];
      if (mixer && has_("react") && hints && hints.length) {
        const matches = library.react.filter(c => hints.some(h => c.name.toLowerCase().includes(h)));
        if (matches.length) {
          let match = matches[Math.floor(Math.random() * matches.length)];
          if (matches.length > 1 && match === lastOf.react) match = matches[(matches.indexOf(match) + 1) % matches.length];
          lastOf.react = match;
          // Replace any in-flight accent immediately so the reaction lands on the beat
          if (accent) { if (accent.isPoint) pointTarget = null; accent.action.stop(); accent = null; }
          const action = mixer.clipAction(match);
          action.reset(); action.setLoop(T.LoopOnce, 1); action.clampWhenFinished = true; action.play();
          accent = { action, start: elapsed, end: elapsed + match.duration, clip: match, eyes: null, isReact: true };
          nextAccent = accent.end + 1.5;
        }
      }
      return true;
    },
    gazeTo(gx, gy) {
      if (gx === null || gx === undefined || gy === null || gy === undefined) { customGaze = null; return; }
      customGaze = { x: Math.max(-0.9, Math.min(0.9, Number(gx) || 0)), y: Math.max(-0.7, Math.min(0.7, Number(gy) || 0)) };
    },
    pointAt(dx, dy, dz = 0.75, holdS = null) {
      if (dx === null || dx === undefined || dy === null || dy === undefined) {
        pointTarget = null;
        if (accent && accent.isPoint) accent.end = Math.min(accent.end, elapsed + 0.5);
        return false;
      }
      const x = Math.max(-1, Math.min(1, Number(dx) || 0));
      const y = Math.max(-1, Math.min(1, Number(dy) || 0));
      if (!mixer || !has_("point")) return false;
      const want = x > 0.05 ? "left" : (y < -0.15 || Math.abs(x) > 0.72) ? "side" : "right";
      const match = library.point.find(c => c.name.toLowerCase().includes(want)) || library.point[0];
      if (accent) { accent.action.stop(); accent = null; }
      const action = mixer.clipAction(match);
      action.reset(); action.setLoop(T.LoopOnce, 1); action.clampWhenFinished = true; action.play();
      const dur = (holdS === null || holdS === undefined || Number.isNaN(Number(holdS)))
        ? match.duration : Math.max(0.9, Number(holdS));
      accent = { action, start: elapsed, end: elapsed + dur, clip: match, eyes: null, isReact: true, isPoint: true };
      nextAccent = accent.end + 1.5;
      pointTarget = { x, y, until: elapsed + dur };
      return true;
    },
    sit(hint = null) {
      if (!mixer || !has_("sit")) return false;
      // Exclude one-shot stand/sit transitions from looping seated idles
      const loops = library.sit.filter(c => {
        const n = c.name.toLowerCase();
        return !n.includes("to standing") && !n.includes("to sitting");
      });
      const pool = loops.length ? loops : library.sit;
      const h = hint ? String(hint).toLowerCase() : "";
      const match = (h && pool.find(c => c.name.toLowerCase().includes(h)))
        || pool.find(c => c.name.toLowerCase().includes("hands resting"))
        || pool[0];
      walking = null; walkPhase = null; walkClip = null; sitting = true; sitClip = match;
      return true;
    },
    stand() { sitting = false; sitClip = null; endWalk(); },
    walk(dir) {
      if (dir && typeof dir === "string" && dir in WALK_YAWS) {
        if (!mixer || !has_("walk")) return false;
        beginWalk(dir, WALK_YAWS[dir]);
        return true;
      }
      endWalk();
      return true;
    },
    walkVec(vx, vy) {
      const x = Number(vx) || 0, y = Number(vy) || 0;
      if (Math.hypot(x, y) < 0.05) { endWalk(); return true; }
      if (!mixer || !has_("walk")) return false;
      // +x = screen-right (-pi/2), -x = screen-left (+pi/2), +y = toward viewer (0), -y = away (pi)
      beginWalk("vec", Math.atan2(-x, y));
      return true;
    },
    pause(p) { paused = !!p; },
    get frames() { return frames; },   // Drawn so far (checking the fps cap and that it pauses)
    get clips() { return Object.fromEntries(Object.entries(library).map(([r, l]) => [r, l.map(c => c.name)])); },
    get body() {
      return base.role ? { role: base.role, clip: base.clip.name, held: !!(base.action && base.action.paused),
                           accent: accent ? accent.clip.name : null } : null;
    },
    vrm, camera,
  };
}
