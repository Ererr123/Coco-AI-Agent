// Her 3D avatar (phase 10, B2/B3): a VRoid VRM drawn with three.js + three-vrm, driven only by window events.
//   state     idle, listening, thinking, tool, speaking, waiting
//   mouth(v)  current playback loudness 0..1 (speaker.py)
// Body: clips from ui/avatar/anims/ (anims.js) crossfade by state; without them, the hand-made pose below. Gaze,
// head, breathing, blinks and face layer on top either way. Movement rules (docs/coco-look.md): no short loops,
// everything eases out, eyes arrive last. GPU budget: capped fps, small canvas, no shadows, paused while hidden.
import * as T from "./vendor/three-vrm-bundle.js";
import { addAccessories } from "./accessories.js";
import { applyLook, addLights, addFaces } from "./look.js";
import { loadClips } from "./anims.js";
import { createPhysics } from "./physics.js";
import { ACCENT_OUT, LISTEN_GAP, POINT_GAZE_LAG, REACT_DELAY, createGaze, createPicker, createReactGate, nextTalk,
         range, seatedClips, seatedTalkClips, spring } from "./moves.js";

const lerp = (a, b, k) => a + (b - a) * k;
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
// Expression and amount per state (look.js). Idle has none: a smirk comes and goes (moodFor).
const FACE = { listening: ["curious", 0.8], waiting: ["grin", 0.75], speaking: ["smirk", 0.45],
               thinking: ["think", 0.85], tool: ["think", 0.45] };
const BASE_TILT = 0.06;   // Her head rests tilted a little to her right
// Each state has a base clip (idle if it has none of its own) plus upper-body-only accents now and then, so her feet
// never slide. tool uses idle, not think: think's hand-at-chin pose put her face in her hand when she looked down.
const BASE = { idle: "idle", waiting: "idle", listening: "idle", speaking: "idle", thinking: "think", tool: "idle" };
const ACCENTS = ["talk", "listen", "fidget"];   // Upper body only. Talk timing is in moves.js
const HOLD = new Set(["think"]);   // Stopped where her hand is nearest her face, and held: a beat too long
const USED = [...new Set([...Object.values(BASE), ...ACCENTS, "react", "point", "sit", "walk"])];
const VOWELS = ["aa", "ih", "ou", "ee", "oh"];
// Walk direction -> body yaw (camera orbit target): her own left is +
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
// Walk transition clips by name, and how long each phase holds before the loop (or idle) takes over
const WALK_TRANS = { start: ["start walking", 1.1], stop: ["stop walking", 1.0],
                     "turn-left": ["turn left", 0.75], "turn-right": ["turn right", 0.75] };
const WALK_EXCLUDE = ["start", "stop", "turn", "cowgirl", "sexy"];   // Not plain walk loops
function shortestYaw(from, to) {
  let diff = (to - from + Math.PI) % (2 * Math.PI);
  if (diff < 0) diff += 2 * Math.PI;
  return from + diff - Math.PI;
}
const clampN = (v, lim) => Math.max(-lim, Math.min(lim, Number(v) || 0));
// Reactions (speech/emotion.py): a face override, plus name hints for "react - *.fbx" clips
const REACT_FACE = {
  sarcastic: ["smirk", 0.8], amused: ["grin", 0.75], dismissive: ["think", 0.65],
  relieved: ["smirk", 0.5], greet: ["grin", 0.7], curious: ["curious", 0.8], annoyed: ["think", 0.7],
};
// [clip name, start s, end s, eye x (her left), eye y (up)]: eyes follow the clip's head turn; her own glances wait
const ACCENT_EYES = [[/Glance/, 1.5, 3.5, -0.75, -0.03],   // An unimpressed look off to her right
                     [/Cuff/, 1.2, 3.6, 0.3, -0.9],        // Down at the cuff she's fixing
                     [/Glove/, 1.4, 3.8, -0.45, -0.9]];    // Down at her hand
export function accentLook(name) {
  const e = ACCENT_EYES.find(([re]) => re.test(name));
  return e ? { from: e[1], to: e[2], x: e[3], y: e[4] } : null;
}

// onFrame(gl, shift): called in the task that drew a frame, so the mascot can read her outline off it. shift: how far
// she moved since the last drawn frame, in CSS px (Infinity on the first one and after a resize)
// boxHeight: CSS px of canvas height she is framed for. A taller canvas shows more above and below, evenly, without
// moving or resizing her: room for poses that reach past the box. 0: the whole canvas
// pixelRatio: the mascot draws at 2x and is scaled down; 1x looks blocky
// clips: animation URLs (window.py lists ui/avatar/anims/); none keeps the hand-made pose
// fidgets: false leaves idle fidgets to the caller (the mascot). clock (ms) and rng: seams for tests
export async function startAvatar(canvas, url,
                                  { fps = 30, view = "bust", onFrame = null, boxHeight = 0, pixelRatio = 0, clips = [],
                                    fidgets = true, clock = () => performance.now(), rng = Math.random } = {}) {
  const rand = (a, b) => a + rng() * (b - a);
  const renderer = new T.WebGLRenderer({ canvas, alpha: true, antialias: true, powerPreference: "low-power" });
  renderer.setPixelRatio(pixelRatio || Math.min(window.devicePixelRatio || 1, 1.5));
  renderer.outputColorSpace = T.SRGBColorSpace;
  const scene = new T.Scene();
  const camera = new T.PerspectiveCamera(26, 1, 0.1, 20);
  const boxTan = Math.tan(T.MathUtils.degToRad(camera.fov / 2));   // Of the box's vertical field of view
  addLights(T, scene);

  const loader = new T.GLTFLoader();
  loader.register(parser => new T.VRMLoaderPlugin(parser));
  const gltf = await loader.loadAsync(url);
  const vrm = gltf.userData.vrm;
  if (!vrm) throw new Error("not a VRM model");
  T.VRMUtils.removeUnnecessaryVertices(gltf.scene);
  if (T.VRMUtils.combineSkeletons) T.VRMUtils.combineSkeletons(gltf.scene);
  T.VRMUtils.rotateVRM0(vrm);   // VRM 0.x models face the other way
  vrm.scene.traverse(o => { o.frustumCulled = false; });   // Skinned bounds are rest-pose only; posed parts could be culled
  scene.add(vrm.scene);
  applyLook(T, vrm);
  const jewellery = addAccessories(T, vrm);   // Measured in rest pose, before any clip moves her
  // Unified fixed-timestep physics: hair, bust/front-strand collisions, and lower-coat XPBD cloth (physics.js)
  const physics = createPhysics(T, vrm);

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
  let viewW = 0, viewH = 0, resized = true;
  function frame() {
    const w = canvas.clientWidth || 300, h = canvas.clientHeight || 400;
    if (w === viewW && h === viewH) return;   // setSize clears the canvas, and ResizeObserver reports once unasked
    viewW = w; viewH = h; resized = true;
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    const top = headPos.y + 0.3, bottom = view === "full" ? 0 : headPos.y - 0.68;   // The head bone is at the jaw: leave room for hair
    const height = top - bottom, centre = (top + bottom) / 2;
    const halfWidth = view === "full" ? 0.42 : 0.24;   // Full-body stride needs extra width so walking limbs never clip
    const boxH = boxHeight || h;   // Distance as for the box alone; the field of view then widens to the canvas
    const dist = Math.max(height / 2 / boxTan, halfWidth / (boxTan * w / boxH)) * 1.04;
    if (boxHeight) camera.fov = 2 * T.MathUtils.radToDeg(Math.atan(boxTan * h / boxH));
    camDist = dist; camCentre = centre; camY = centre + 0.03 + dist * 0.06; camXOff = -dist * 0.1;
    camera.position.set(camXOff, camY, dist);   // A little above her, off to her right
    camera.lookAt(0, centre, 0);
    camera.updateProjectionMatrix();
  }
  frame();
  new ResizeObserver(frame).observe(canvas);

  // ---------- her clips ----------
  const library = clips && clips.length ? await loadClips(T, clips, vrm, USED, [...ACCENTS, "react", "point"], ["walk"]) : {};   // Only kinds she plays now
  const hasRole = role => !!(library[role] && library[role].length);
  // No idle clip, no clips at all: every state falls back to idle, else she'd T-pose. Hand-made pose instead.
  const mixer = hasRole("idle") ? new T.AnimationMixer(vrm.scene) : null;
  // Held clips freeze where a hand comes nearest her head (hand to chin), found by sampling 24 steps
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
  // Last mixer-written pose of the bones we add rotation to (see the held-clip note in tick)
  const clipPose = new Map(["neck", "head", "chest"].map(bone).filter(Boolean).map(b => [b, new T.Quaternion()]));
  const picker = createPicker(rng);   // Shuffle bag per role
  const pick = role => picker.take(library[role], role);
  const restSeats = seatedClips(library.sit), talkSeats = seatedTalkClips(library.sit);
  let seatTalk = null;   // The seated clip for this stretch of talking
  function playOnce(clip) {   // Accent, reaction or point over the base
    const action = mixer.clipAction(clip);
    action.reset(); action.setLoop(T.LoopOnce, 1); action.clampWhenFinished = true; action.play();
    return action;
  }
  // Base clips crossfade by weight
  const fades = new Map();   // action -> { w, to, rate }
  const base = { role: null, clip: null, action: null, until: 0 };
  let sitting = false, sitClip = null, walking = null, walkCamTarget = 0;
  let walkPhase = null, walkPhaseUntil = 0, walkClip = null;   // start | loop | turn-left | turn-right | stop | null
  const bodyYaw = sp(), camDepth = sp(1);
  function walkLoopClips() {
    if (!hasRole("walk")) return [];
    const loops = library.walk.filter(c => { const n = c.name.toLowerCase(); return !WALK_EXCLUDE.some(w => n.includes(w)); });
    return loops.length ? loops : library.walk;
  }
  function setWalkPhase(phase, clip, until) { walkPhase = phase; walkClip = clip; walkPhaseUntil = until; }
  const walkLoop = () => setWalkPhase("loop", walkLoopClips()[0] || null, Infinity);
  // Plays a walk transition clip if she has one; false if not
  function walkTransition(kind) {
    const [name, hold] = WALK_TRANS[kind];
    const clip = hasRole("walk") && library.walk.find(c => c.name.toLowerCase().includes(name));
    if (clip) setWalkPhase(kind, clip, elapsed + Math.min(clip.duration, hold));
    return !!clip;
  }
  function beginWalk(dir, yaw) {
    const wasWalking = !!walking, prevYaw = walkCamTarget;
    sitting = false; sitClip = null; walking = dir; walkCamTarget = yaw;
    if (!wasWalking) {
      endAccent(); pending = null;
      if (!walkTransition("start")) walkLoop();
      return;
    }
    const delta = shortestYaw(prevYaw, yaw) - prevYaw;   // Positive: turning to her left
    if (Math.abs(delta) > Math.PI * 0.35 && walkTransition(delta > 0 ? "turn-left" : "turn-right")) return;
    if (walkPhase === "stop" || !walkPhase) walkLoop();
  }
  function endWalk() {
    const wasWalking = !!walking;
    walking = null; walkCamTarget = 0;
    if (wasWalking && !walkTransition("stop")) setWalkPhase(null, null, 0);
  }
  function playBase(role, t, fade, forcedClip = null, once = false) {
    const clip = forcedClip || pick(role), action = mixer.clipAction(clip);
    if (action !== base.action) {
      action.reset();
      action.setLoop(HOLD.has(role) || once ? T.LoopOnce : T.LoopRepeat, Infinity);
      action.clampWhenFinished = true;
      action.play();
      for (const f of fades.values()) Object.assign(f, { to: 0, rate: 1 / fade });
      // First clip starts at full weight: missing weight shows the rest pose (T-pose)
      fades.set(action, { w: !base.action ? 1 : fades.has(action) ? fades.get(action).w : 0, to: 1, rate: 1 / fade });
    }
    action.paused = false;
    // Short clips loop to ~9 s, long ones play through; then another of the same kind
    base.until = HOLD.has(role) ? Infinity : t + Math.max(clip.duration * Math.ceil(9 / Math.max(clip.duration, 1)), rand(9, 15));
    Object.assign(base, { role, clip, action });
  }
  // Accents blend in over 1/3 s and out over the clip's last 1/2 s. One plays; one more may be fading out under it
  let accent = null, leaving = null, nextAccent = Infinity, talkEnd = -Infinity;
  let pending = null, lastListen = -Infinity;   // pending: {clip, at}, due on the clock, not `elapsed`
  const ease = x => { x = Math.max(0, Math.min(1, x)); return x * x * (3 - 2 * x); };
  const strength = (a, t) => ease((t - a.start) / 0.35) * ease((a.end - t) / ACCENT_OUT);
  const standing = () => !sitting && !walking && !walkPhase;
  const pointing = () => !!accent && accent.isPoint;   // She asked for it: no reaction or nod takes its place
  function startAccent(clip, dur = clip.duration) {
    const action = mixer.clipAction(clip);
    if (leaving && leaving.action === action) leaving = null;   // Reused: must not be stopped as the old one later
    if (accent) {
      if (accent.isPoint) pointTarget = null;
      if (accent.action !== action) {
        if (leaving) leaving.action.stop();
        leaving = accent;
        leaving.end = Math.min(leaving.end, elapsed + ACCENT_OUT);
      }
    }
    playOnce(clip).setEffectiveWeight(0);
    accent = { action, start: elapsed, end: elapsed + dur, clip, eyes: null, isReact: false, isPoint: false };
    return accent;
  }
  function endAccent() {   // Eases out whatever's playing
    if (!accent) return;
    accent.end = Math.min(accent.end, elapsed + ACCENT_OUT);
    accent.eyes = null;
    if (accent.isPoint) pointTarget = null;
  }
  // The point clips raise the arm, hold it (0.2 to 0.8 of their length) and lower it. Asked again for the one playing:
  // back to the start of the hold, or up again from the mirror of where it's lowering, so nothing restarts or freezes
  function extendPoint(holdS) {
    const { action, clip } = accent, at = action.time / clip.duration;
    if (at > 0.8) action.time = clip.duration - action.time;
    else if (at > 0.3) action.time = clip.duration * 0.3;
    action.paused = false;
    // Ease back in from the weight she has now, if it had started easing out
    accent.start = elapsed - 0.35 * (0.5 - Math.sin(Math.asin(1 - 2 * strength(accent, elapsed)) / 3));
    accent.end = Math.max(accent.end, elapsed + (holdS ?? clip.duration - action.time));
  }
  function playPending(now) {
    const { clip, at } = pending;
    pending = null;
    if (!standing() || pointing() || now - at > 1) return;   // Late, seated or pointing: dropped, never replayed
    startAccent(clip).isReact = true;   // State changes don't cut it
    nextAccent = Math.max(nextAccent, accent.end + 1.5);
  }

  // ---------- what she's doing ----------
  let state = "idle", detail = "", stateSince = 0;
  const hasVowel = VOWELS.map(has), vOut = [0, 0, 0, 0, 0];   // vOut: this frame's vowel weights from the track
  let mouthTarget = 0, mouth = 0, activeTrack = null;   // activeTrack: { fps, frames, open, stress, nextStress, startMs }
  let reactFace = null;                                 // { name, amount, until }
  let customGaze = null;                                // { x, y } from mouse pointer (Stage 4 mascot)
  let pointTarget = null;                               // { x, y, from, until } gaze while a point clip plays
  const stressNod = sp();
  const gaze = createGaze(), head = gaze.head, eyes = gaze.eyes, chestTurn = sp();
  let nextGlance = 0, nextBlink = rand(1, 4), blinkT = -1;
  const reactGate = createReactGate(rng);
  const tilt = sp(), smile = sp(), nod = sp(), gesture = sp(), shift = sp();
  let shiftGoal = 0, nextShift = rand(4, 9);
  const noise = [1, 2, 3, 4, 5, 6].map(makeNoise);
  const faceW = Object.fromEntries(faces.filter(n => !n.endsWith("Eyes")).map(n => [n, sp()]));
  // Reaction face first, then the state's face; idle gets an occasional smirk
  let mood = null, moodUntil = 0, nextMood = rand(3, 7);
  function moodFor(t) {
    if (reactFace) {
      if (t < reactFace.until) return [reactFace.name, reactFace.amount];
      reactFace = null;
    }
    if (state !== "idle") return FACE[state] || null;
    if (mood && t > moodUntil) { mood = null; nextMood = t + rand(5, 12); }
    if (!mood && t > nextMood) { mood = rng() < 0.8 ? ["smirk", rand(0.5, 0.8)] : ["grin", 0.4]; moodUntil = t + rand(2, 4); }
    return mood;
  }
  function pickGlance(t) {
    // Idle: mostly at you, sometimes off to the side for a moment
    const away = rng() < 0.45;
    gaze.look(away ? rand(-0.5, 0.5) : rand(-0.08, 0.08), away ? rand(-0.15, 0.2) : rand(-0.04, 0.04), t);
    nextGlance = t + (away ? rand(0.8, 2) : rand(2.5, 6));
  }

  // How far she moved on screen since the last drawn frame, from the bones that reach the edges of her outline and a
  // point above her head for her hair. Only measured for onFrame
  const gl = onFrame && renderer.getContext();
  const raw = name => onFrame ? vrm.humanoid.getRawBoneNode(name) : null;
  const crown = raw("head");
  const tracked = ["head", "leftLowerArm", "rightLowerArm", "leftHand", "rightHand", "leftMiddleDistal",
    "rightMiddleDistal", "leftFoot", "rightFoot", "leftToes", "rightToes"].map(raw).filter(Boolean);
  const tracks = tracked.length + (crown ? 1 : 0), seen = new Float32Array(tracks * 2), probe = new T.Vector3();
  function measureShift() {
    let most = 0;
    for (let i = 0; i < tracks; i++) {
      if (i < tracked.length) probe.setFromMatrixPosition(tracked[i].matrixWorld);
      else probe.set(0, 0.25, 0).applyMatrix4(crown.matrixWorld);
      probe.project(camera);
      const x = probe.x * viewW / 2, y = probe.y * viewH / 2, dx = x - seen[i * 2], dy = y - seen[i * 2 + 1];
      most = Math.max(most, Math.sqrt(dx * dx + dy * dy));
      seen[i * 2] = x; seen[i * 2 + 1] = y;
    }
    if (!resized) return most;
    resized = false;
    return Infinity;
  }

  const qOffset = new T.Quaternion(), eOffset = new T.Euler();
  function addRotation(b, x, y, z) {   // On top of whatever the clip set this frame
    if (!b) return;
    qOffset.setFromEuler(eOffset.set(x, y, z));
    b.quaternion.multiply(qOffset);
  }

  let last = clock(), elapsed = 0, since = 0, paused = false, frames = 0, settled = false;
  const step = 1 / fps, stepGate = step * 0.85;   // Slack so rAF jitter doesn't skip every other frame
  function tick() {
    requestAnimationFrame(tick);
    const now = clock(), dt = Math.min((now - last) / 1000, 0.1);
    last = now;
    if (paused || document.hidden) { pending = null; return; }
    since += dt;
    if (since < stepGate) return;       // fps cap: the GPU belongs to the language model
    const d = since; since = 0; elapsed += d;
    const t = elapsed;
    // Idle energy decays to half over 90 s
    const energy = state === "idle" ? 1 - 0.5 * Math.min(1, (t - stateSince) / 90) : 1;

    // Gaze priority: walking ahead, point target, mouse, state goal, accent's own head turn, idle glances
    if (pointTarget && t >= pointTarget.until) pointTarget = null;
    // Waiting for the wake word is her resting state with voice on, so she glances about as when idle
    const resting = state === "idle" || (state === "listening" && detail === "wake");
    const g = resting ? null : GAZE[state], ae = accent && accent.eyes, at = ae ? t - accent.start : 0;
    if (walking) gaze.look(0, 0, t);
    else if (pointTarget && t >= pointTarget.from) gaze.look(pointTarget.x * 0.75, pointTarget.y * 0.65, t);
    else if (customGaze && state !== "thinking" && state !== "tool") gaze.look(customGaze.x, customGaze.y, t);
    else if (g) gaze.look(g.x, g.y, t);
    else if (ae) { gaze.look(0, 0, t); nextGlance = t + rand(1, 2.5); }   // The clip turns her head
    else if (t > nextGlance) pickGlance(t);
    if (state === "tool" && !pointTarget && /look|screen|image/.test(detail)) gaze.look(0, -0.2, t);   // Screen tools: look down
    gaze.step(t, d, ae && at > ae.from && at < ae.to ? ae : null, !!ae);
    target.position.set(headPos.x + eyes.x.x, headPos.y + eyes.y.x, headPos.z + 1.2);
    spring(chestTurn, head.x.x * 0.35, 2.2, d);   // Shoulders follow the head, slower

    // Turns orbit the camera, not vrm.scene: rotating the scene whips the world-space spring bones (hair, skirt).
    // Walking toward/away gently scales camera distance for depth (closer = bigger, away = smaller).
    const cy = spring(bodyYaw, shortestYaw(bodyYaw.x, walking ? walkCamTarget : 0), 4.0, d);
    const depthCos = walking ? Math.cos(walkCamTarget) : 0;
    const targetDepth = depthCos >= 0 ? 1 - 0.14 * depthCos : 1 - 0.22 * depthCos;
    const effDist = camDist * spring(camDepth, targetDepth, 2.2, d);
    const wrap = Math.abs(Math.atan2(Math.sin(cy), Math.cos(cy)));
    const ox = wrap < 0.01 ? camXOff : camXOff * Math.max(0, 1 - wrap / 0.5);   // Side offset fades out as she turns
    const r = Math.hypot(ox, effDist);
    const baseAng = Math.atan2(ox, effDist);
    camera.position.set(r * Math.sin(cy + baseAng), camY, r * Math.cos(cy + baseAng));
    camera.lookAt(0, camCentre, 0);

    const breath = Math.sin(t * 1.6);
    const n = k => noise[k]((t + k * 17) * 0.23) * energy;   // Slow wandering, never on a cycle
    if (mixer) {
      // start / turn -> loop, stop -> idle
      if (walkPhase && walkPhase !== "loop" && t >= walkPhaseUntil) {
        if (walkPhase === "stop" || !walking) setWalkPhase(null, null, 0);
        else walkLoop();
      }
      const want = walkPhase && hasRole("walk") ? "walk"
        : sitting && hasRole("sit") ? "sit"   // Stays down while thinking: on a perch, standing would be mid-air
        : hasRole(BASE[state]) ? BASE[state]
        : hasRole("idle") ? "idle" : null;
      const isTrans = want === "walk" && walkPhase !== "loop";
      const seat = (state === "speaking" && seatTalk) || sitClip;
      if (want && want !== base.role) {
        const forced = want === "sit" ? seat
          : want === "walk" ? (walkClip || walkLoopClips()[0] || null) : null;
        playBase(want, t, want === "walk" ? 0.28 : HOLD.has(want) ? 0.9 : 0.7, forced, isTrans);
      } else if (want === "walk" && walkClip && base.clip !== walkClip) {
        playBase("walk", t, 0.25, walkClip, isTrans);
      } else if (want === "sit" && seat && base.clip !== seat) {
        playBase("sit", t, 0.8, seat);
      } else if (want && want !== "sit" && want !== "walk" && t > base.until) {
        playBase(want, t, 1.4);
      }
      const ba = base.action;
      if (ba) {
        if (base.role === "idle") ba.timeScale = 0.85 + 0.15 * energy;
        else if (base.role === "walk") ba.timeScale = walkPhase === "loop" ? 0.65 : 1.0;   // mascot_brain.WALK_TIME_SCALE
        else ba.timeScale = 1;
        if (holdAt.has(base.clip) && ba.time >= holdAt.get(base.clip)) ba.paused = true;
      }
      if (pending && now / 1000 >= pending.at) playPending(now / 1000);
      // Talk gestures and idle fidgets, only on her feet; fidgets get rarer as energy drops
      const kind = !standing() ? null : state === "speaking" ? "talk" : state === "idle" && fidgets ? "fidget" : null;
      if (!kind || !hasRole(kind)) nextAccent = Infinity;
      else if (nextAccent === Infinity) nextAccent = kind === "talk" ? nextTalk(t, talkEnd, rng) : t + rand(15, 30);
      else if (!accent && !pending && t > nextAccent) {
        const clip = pick(kind);
        startAccent(clip).eyes = accentLook(clip.name);
        if (kind === "talk") { talkEnd = accent.end; nextAccent = nextTalk(t, talkEnd, rng); }
        else nextAccent = accent.end + rand(25, 50) / energy;
      }
      let e = 0, out = 0;
      if (leaving) {
        if (t >= leaving.end) { leaving.action.stop(); leaving = null; }
        else out = strength(leaving, t);
      }
      if (accent) {
        if (t >= accent.end) { accent.action.stop(); accent = null; }
        else e = strength(accent, t);
      }
      for (const [a, f] of fades) {
        f.w += Math.sign(f.to - f.w) * Math.min(Math.abs(f.to - f.w), f.rate * d);
        if (f.w <= 0 && f.to === 0) { a.stop(); fades.delete(a); }
      }
      // Base weights normalised to 1: three.js fills any shortfall with the T-pose (arms flew up mid-crossfade)
      let total = 0;
      for (const f of fades.values()) total += ease(f.w);
      for (const [a, f] of fades) a.setEffectiveWeight(total > 0 ? ease(f.w) / total : 0);
      // Weight e/(1-e) against the base's 1 gives the accent a share of exactly e on its bones; legs stay all base.
      // Two crossfading: the same, split between them
      const k = e + out > 0.999 ? 0.999 / (e + out) : 1, rest = 1 - (e + out) * k;
      if (accent) accent.action.setEffectiveWeight(e * k / rest);
      if (leaving) leaving.action.setEffectiveWeight(out * k / rest);
      // The mixer skips bones whose value didn't change, so on a held clip our added rotations would accumulate.
      // Restore last frame's clip pose before the mixer runs.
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
      const talking = state === "speaking" ? Math.min(1, 0.55 + mouth * 0.8) : 0;
      spring(gesture, talking, talking ? 3.5 : 2, d);
      poseArms(breath, sway, gesture.x, t);
      if (B.neck) B.neck.rotation.set(0, 0, 0);
      if (B.head) B.head.rotation.set(0, 0, 0);
    }

    // Head, added on top of the clip: gaze, state tilt, voice nod, stress beats
    spring(tilt, TILT[state] || 0, 3, d);
    spring(nod, state === "speaking" ? mouth * 0.0785 : 0, 8, d);   // Up to ~4.5 deg
    spring(stressNod, 0, 9, d);
    addRotation(B.neck, -head.y.x * 0.2, head.x.x * 0.25, 0);
    addRotation(B.head, -head.y.x * 0.15 + nod.x + stressNod.x + n(1) * 0.012, head.x.x * 0.2 + n(2) * 0.025,
                (mixer ? 0 : BASE_TILT) + tilt.x + n(3) * 0.018);

    if (face) {
      if (blinkT < 0 && t > nextBlink) blinkT = 0;
      let blink = 0;
      if (blinkT >= 0) {
        blinkT += d;
        blink = blinkT < 0.07 ? blinkT / 0.07 : Math.max(0, 1 - (blinkT - 0.07) / 0.1);
        if (blinkT > 0.17) { blinkT = -1; nextBlink = t + (rng() < 0.2 ? 0.25 : rand(2, 5.5)); }
      }
      // Big head turns often bring a blink
      if (blinkT < 0 && t - gaze.changedAt < d && Math.abs(gaze.goal.x - head.x.x) > 0.3 && rng() < 0.6) blinkT = 0;
      face.setValue("blink", blink);
      vOut.fill(0);
      if (activeTrack && activeTrack.frames.length) {
        const sec = (now - activeTrack.startMs) / 1000;
        const pos = sec * (activeTrack.fps || 60);
        if (pos >= activeTrack.frames.length) {
          activeTrack = null;
          mouthTarget = 0;
        } else {
          // Nod on stress beats; beats older than 0.15 s (after a pause or hidden tab) are skipped
          while (activeTrack.nextStress < activeTrack.stress.length && sec >= activeTrack.stress[activeTrack.nextStress]) {
            if (sec - activeTrack.stress[activeTrack.nextStress] <= 0.15) stressNod.v += 0.9;
            activeTrack.nextStress++;
          }
          const i0 = Math.max(0, Math.floor(pos)), i1 = Math.min(activeTrack.frames.length - 1, i0 + 1);
          const f = Math.max(0, Math.min(1, pos - i0));
          for (let v = 0; v < 5; v++) vOut[v] = lerp(activeTrack.frames[i0][v] || 0, activeTrack.frames[i1][v] || 0, f);
          const open = activeTrack.open;   // No jaw envelope: the widest vowel
          mouthTarget = open ? lerp(open[i0] || 0, open[i1] || 0, f) : Math.max(...vOut);
        }
      }
      const k = mouthTarget > mouth ? 0.6 : 0.3;   // Opens fast, closes slower
      mouth = lerp(mouth, state === "speaking" || mouthTarget > 0 ? mouthTarget : 0, k);
      spring(smile, SMILE[state] ?? 0.2, 2, d);
      if (smileName) face.setValue(smileName, smile.x * (1 - mouth * 0.6));
      if (faces.length) {
        const [want, amount] = moodFor(t) || [null, 0];
        for (const name in faceW) {
          const w = Math.max(0, spring(faceW[name], name === want ? amount : 0, 2.5, d));
          face.setValue(name, w * (1 - mouth * 0.7));        // Loosened so the mouth can move
          face.setValue(name + "Eyes", w * (1 - blink));     // Squint yields to a blink
        }
      }
      if (activeTrack) {
        for (let v = 0; v < VOWELS.length; v++) if (hasVowel[v]) face.setValue(VOWELS[v], vOut[v]);
      } else {
        face.setValue("aa", mouth * 0.9);
        for (let v = 1; v < VOWELS.length; v++) {
          if (hasVowel[v]) face.setValue(VOWELS[v], VOWELS[v] === "oh" ? mouth * 0.35 * (0.5 + 0.5 * Math.sin(t * 7)) : 0);
        }
      }
    }

    // VRM.update(d) minus its spring update: body.js steps springs at a fixed substep, and settles them on the
    // first frame so hair doesn't pop on load
    vrm.humanoid.update();
    if (vrm.lookAt) vrm.lookAt.update(d);
    if (vrm.expressionManager) vrm.expressionManager.update();
    if (vrm.nodeConstraintManager) vrm.nodeConstraintManager.update();
    if (!settled) { settled = true; physics.settle(0.8, true); }
    else { physics.step(d); }
    if (vrm.materials) for (const m of vrm.materials) if (m.update) m.update(d);
    if (jewellery) jewellery.update(d);
    renderer.render(scene, camera);
    frames++;
    if (onFrame) onFrame(gl, measureShift());   // Now: the drawing buffer is cleared once this task ends
  }
  // Hand-made arms (no clips): relaxed, right forearm gestures while talking. Normalized bones rest in a T-pose with
  // the right arm along -x: +z on the upper arm lowers it, -x swings it forward, +y bends the forearm.
  function poseArms(breath, sway, g, t) {
    const set = (b, x, y, z) => b && b.rotation.set(x, y, z);
    const beat = noise[4](t * 1.3) * 0.15 + noise[5](t * 2.1) * 0.06;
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

  const dropped = () => paused || document.hidden;   // Events for a page nobody sees are lost, never replayed
  return {
    setState(s, det) {
      const next = s in SMILE ? s : "idle";
      if (next !== state) {   // Reschedule accents; a non-reaction accent eases out
        stateSince = elapsed; nextAccent = Infinity;
        if (accent && !accent.isReact) endAccent();
        if (next === "speaking") seatTalk = picker.take(talkSeats, "seat-talk");
      }
      state = next; detail = det || "";
    },
    mouth(v) { if (!activeTrack) mouthTarget = Math.max(0, Math.min(1, Number(v) || 0)); },
    mouthTrack(track) {
      activeTrack = track && Array.isArray(track.frames) && track.frames.length
        ? { fps: track.fps || 60, frames: track.frames, open: track.open || null,
            stress: Array.isArray(track.stress) ? track.stress : [], nextStress: 0, startMs: clock() }
        : null;
      if (!activeTrack) mouthTarget = 0;
    },
    react(emotion) {   // The face at once; the clip half a beat later, if the gate allows and she's standing
      const f = REACT_FACE[emotion];
      if (!f || dropped()) return false;
      reactFace = { name: f[0], amount: f[1], until: elapsed + 2.4 };
      if (mixer && hasRole("react") && standing() && !pointing()) {   // Not asked: no cooldown or clip spent
        const got = reactGate.ask(emotion, library.react, clock() / 1000);
        if (got) pending = got;
      }
      return true;
    },
    listen() {
      if (dropped() || !mixer || !hasRole("listen") || !standing() || pointing() || pending) return false;
      const now = clock() / 1000;
      if (now - lastListen < LISTEN_GAP) return false;
      lastListen = now;
      pending = { clip: pick("listen"), at: now + range(rng, REACT_DELAY) };
      return true;
    },
    fidget(hint = null) {
      if (dropped() || !mixer || !hasRole("fidget") || !standing() || accent || pending
          || (state !== "idle" && state !== "listening")) return false;
      const h = hint ? String(hint).toLowerCase() : "";
      const clip = (h && library.fidget.find(c => c.name.toLowerCase().includes(h))) || pick("fidget");
      startAccent(clip).eyes = accentLook(clip.name);
      return true;
    },
    gazeTo(gx, gy) {   // null: back to her own gaze
      customGaze = gx == null || gy == null ? null : { x: clampN(gx, 0.9), y: clampN(gy, 0.7) };
    },
    pointAt(dx, dy, dz = 0.75, holdS = null) {
      if (dx == null || dy == null) {
        pointTarget = null;
        if (accent && accent.isPoint) endAccent();
        return false;
      }
      const x = clampN(dx, 1), y = clampN(dy, 1);
      if (dropped() || !mixer || !hasRole("point")) return false;
      const want = x > 0.05 ? "left" : (y < -0.15 || Math.abs(x) > 0.72) ? "side" : "right";   // +x is her left
      const match = library.point.find(c => c.name.toLowerCase().includes(want)) || library.point[0];
      const hold = holdS == null || Number.isNaN(Number(holdS)) ? null : Math.max(0.9, Number(holdS));
      pending = null;
      const again = pointing() && accent.clip === match;
      if (again) extendPoint(hold);
      else {
        const a = startAccent(match, hold ?? match.duration);
        a.isReact = a.isPoint = true;
      }
      nextAccent = Math.max(nextAccent, accent.end + 1.5);
      const from = (again && pointTarget?.from) || elapsed + POINT_GAZE_LAG;   // Arm first, then she looks
      pointTarget = { x, y, from, until: accent.end };
      return true;
    },
    sit(hint = null) {
      if (!mixer || !restSeats.length) return false;
      const h = hint ? String(hint).toLowerCase() : "";
      const match = (h && restSeats.find(c => c.name.toLowerCase().includes(h)))
        || restSeats.find(c => c.name.toLowerCase().includes("hands resting"))
        || restSeats[0];
      if (!sitting) endAccent();   // Already seated, it can only be a point, which may carry on
      pending = null;
      walking = null; walkPhase = null; walkClip = null; sitting = true; sitClip = match;
      return true;
    },
    stand() { sitting = false; sitClip = null; endWalk(); },
    walk(dir) {
      if (typeof dir === "string" && dir in WALK_YAWS) {
        if (!mixer || !hasRole("walk")) return false;
        beginWalk(dir, WALK_YAWS[dir]);
        return true;
      }
      endWalk();
      return true;
    },
    walkVec(vx, vy) {
      const x = Number(vx) || 0, y = Number(vy) || 0;
      if (Math.hypot(x, y) < 0.05) { endWalk(); return true; }
      if (!mixer || !hasRole("walk")) return false;
      // +x = screen-right (-pi/2), -x = screen-left (+pi/2), +y = toward viewer (0), -y = away (pi)
      beginWalk("vec", Math.atan2(-x, y));
      return true;
    },
    pause(p) { paused = !!p; if (paused) pending = null; },
    get frames() { return frames; },   // For tests: fps cap and pausing
    get clips() { return Object.fromEntries(Object.entries(library).map(([r, l]) => [r, l.map(c => c.name)])); },
    get body() {
      return base.role ? { role: base.role, clip: base.clip.name, held: !!(base.action && base.action.paused),
                           accent: accent ? accent.clip.name : null, seated: sitting,
                           pending: pending ? pending.clip.name : null } : null;
    },
    vrm, camera,
  };
}
