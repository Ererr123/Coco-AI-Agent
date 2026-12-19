// Her body for her hair and coat to collide with (docs/coco-movement-plan.md, stage 1). VRoid gives her hair only a
// few small spheres, down to her waist, and her coat skirt none at all.
//   measureBody         a cross-section every 4 cm down her torso, neck, shoulders and legs, measured from her own mesh
//   addBodyColliders    those sections as capsules her hair collides with
//   addSkirtColliders   her forearms and hands push her coat skirt aside instead of passing through it
//   springFrontStrands  her two long white front strands hang as one chain of ~6.5 cm segments from chin to tip,
//                       with real strand thicknesses, sleeve/hand capsules, and a slim lock guard
//   calmFrontStrands    her two long white front strands swing less (drag & gravity; no inflated hitRadius)
//   createSpringStepper fixed-substep spring update with per-substep drag scaling, tail displacement cap,
//                       soft PBD collision pass for front strands, and settle() from any applied clip pose
// All of it from the model, nothing per clip: a new outfit is measured again when she loads.

const TORSO = ["hips", "spine", "chest", "upperChest", "neck"];
const SHOULDERS = ["leftShoulder", "rightShoulder"];
const LEGS = ["leftUpperLeg", "rightUpperLeg", "leftLowerLeg", "rightLowerLeg"];
const NEXT = {   // The bone each one points to: the first of these the model has
  hips: ["spine"], spine: ["chest", "upperChest", "neck"], chest: ["upperChest", "neck"], upperChest: ["neck"],
  neck: ["head"], leftShoulder: ["leftUpperArm"], rightShoulder: ["rightUpperArm"],
  leftUpperLeg: ["leftLowerLeg"], rightUpperLeg: ["rightLowerLeg"], leftLowerLeg: ["leftFoot"], rightLowerLeg: ["rightFoot"],
};
const SLICE = 0.04;   // Metres between cross-sections
const SKIRTED = new Set(["hips", ...LEGS]);   // Spring bones hanging from these are skirts and coat tails
// Slices now trim the outermost 5% of vertices (p5..p95) instead of taking the raw bounding box, so flared coat
// corners don't blow up the hip capsules. At 0.92 her back hair stays close to her coat without sinking straight in.
const LEG_FIT = 0.92;
const OUTER_ARM_RE = /UpperArm|LowerArm|Hand|Thumb|Index|Middle|Ring|Little/;
const ANY_ARM_RE = /Shoulder|UpperArm|LowerArm|Hand|Thumb|Index|Middle|Ring|Little/;

const STRAND_ROOTS = /^J_Sec_Hair\d+_0[34]$/;
const TARGET_SEG = 0.065;      // Target segment length for re-rigged front strands (5–8 cm range)
const MIN_STRAND_R = 0.008;    // Clamp measured strand thickness (metres)
const MAX_STRAND_R = 0.015;
const DEFAULT_STRAND_R = 0.01;
const DEFAULT_LOCK_R = 0.012;
const REF_DT = 1 / 60;         // Reference step rate VRoid/three-vrm dragForce is authored for
const DEFAULT_SUBSTEP = 1 / 120;      // Exact 2 substeps per 60 fps frame (no 2/3/4 judder)
const DEFAULT_MAX_DT = 0.1;
const DEFAULT_MAX_SUBSTEPS = 8;
const DEFAULT_MAX_STEP = 0.012; // Max metres a tail may move per substep (1.08 m/s at 90 Hz)
const PBD_ITERATIONS = 4;
const PBD_RELAX = 0.5;
const PBD_MAX_PUSH = 0.01;     // Max metres pushed per PBD iteration
const PBD_FRICTION = 0.08;     // Very gentle dt-scaled friction so hair glides silkily over wool/skin
const PBD_MIDPOINT_WEIGHT = 0.5; // Relative weight of segment-midpoint vs tail push
const HAIR_DRAG = 0.80;        // Silky, unhurried damping in three-vrm Verlet (no whips, no brick wall)
const DEFAULT_WORLD_DAMP_LOC = 0.0;  // Optional anchor translation follow (0 leaves hair naturally trailing in world space)
const DEFAULT_WORLD_DAMP_ROT = 0.0;  // Optional anchor rotation follow (0 leaves hair naturally trailing; tested vs 0.35 spike)
const DEFAULT_MAX_ANCHOR_MOVE = 0.04; // Teleport guard (m/substep)
const DEFAULT_MAX_ANCHOR_ROT = 0.12;  // Whip guard (rad/substep)
const DEFAULT_MAX_BEND_ANGLE = (55 * Math.PI) / 180; // Soft per-joint cone limit relative to rest direction
const GUARD_SOFTNESS = 0.1;       // a brown-lock guard only nudges: firm guards squeezed strands against her bust (measured)
const BROAD_SLACK = 0.03;         // m: how far a joint may move during one substep's soft pass, for the broad phase
const FRONT_SLICE = 0.035;     // Vertical spacing (m) between front-bust collider bands
const FRONT_SECTORS = 7;       // Angular sectors across the front torso arc
const FRONT_ARC_HALF = (80 * Math.PI) / 180;
const NOOP = () => {};

const STRAND_ARMS = new WeakSet();
const STRAND_BUST = new WeakSet();
const STRAND_LOCKS = new WeakSet();
const BODY_COLLIDERS = new WeakSet();
const FRONT_STRANDS = new WeakSet();

const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
const lerp = (a, b, k) => a + (b - a) * k;

function percentile(sorted, q) {
  if (!sorted.length) return 0;
  const i = (sorted.length - 1) * q, lo = Math.floor(i), hi = Math.ceil(i);
  return sorted[lo] + (sorted[hi] - sorted[lo]) * (i - lo);
}

// Which humanoid bone each of the model's bones moves with: its own, or its nearest humanoid ancestor's
function ownerOf(T, vrm) {
  const human = new Map();
  for (const n of Object.values(T.VRMHumanBoneName)) { const r = vrm.humanoid.getRawBoneNode(n); if (r) human.set(r, n); }
  return o => { for (; o; o = o.parent) if (human.has(o)) return human.get(o); return null; };
}

// Closest parameter t in [0, 1] and squared distance from p to segment a-b
function segProject(p, a, b, outClosest) {
  const abx = b.x - a.x, aby = b.y - a.y, abz = b.z - a.z;
  const lenSq = abx * abx + aby * aby + abz * abz;
  const t = lenSq > 1e-12 ? clamp(((p.x - a.x) * abx + (p.y - a.y) * aby + (p.z - a.z) * abz) / lenSq, 0, 1) : 0;
  const cx = a.x + abx * t, cy = a.y + aby * t, cz = a.z + abz * t;
  if (outClosest) outClosest.set(cx, cy, cz);
  const dx = p.x - cx, dy = p.y - cy, dz = p.z - cz;
  return { t, distSq: dx * dx + dy * dy + dz * dz };
}

// Each bone's sections, in that bone's own frame (normalized rig, rest pose): along its axis (u) from its start, the
// centre and half-sizes of what's around it across (s1: side to side, s2: front to back).
// Her torso (including neck) is cut as one column: a vertex goes to the torso bone whose stretch of her spine it's
// nearest. Shoulder-blade and upper-back vertices with moderate shoulder blend are kept (only vertices dominated by
// the raised arms/sleeves are dropped), and leftShoulder/rightShoulder get their own sections so her upper back,
// shoulder blades and nape are covered. Outlier corners are trimmed with p5..p95 when a slice has enough vertices.
export function measureBody(T, vrm) {
  const H = vrm.humanoid, node = n => H.getNormalizedBoneNode(n), owner = ownerOf(T, vrm);
  const hasEnd = n => node(n) && NEXT[n].some(c => node(c));
  const torso = TORSO.filter(hasEnd);
  const shoulders = SHOULDERS.filter(hasEnd);
  const legs = LEGS.filter(hasEnd);
  const names = [...torso, ...shoulders, ...legs];
  vrm.scene.updateMatrixWorld(true);
  const springs = new Set(vrm.springBoneManager ? [...vrm.springBoneManager.joints].map(j => j.bone) : []);
  const swings = b => { for (; b; b = b.parent) { if (springs.has(b)) return true; if (owner(b) && H.getRawBoneNode(owner(b)) === b) return false; } return false; };

  const bones = {};
  for (const n of names) {
    const b = node(n), inv = b.matrixWorld.clone().invert();
    const child = node(NEXT[n].find(c => node(c)));
    const axis = child.getWorldPosition(new T.Vector3()).applyMatrix4(inv).normalize();
    const ref = Math.abs(axis.x) < 0.9 ? new T.Vector3(1, 0, 0) : new T.Vector3(0, 1, 0);
    const p1 = ref.addScaledVector(axis, -axis.dot(ref)).normalize();
    const p2 = new T.Vector3().crossVectors(axis, p1).normalize();
    const start = b.getWorldPosition(new T.Vector3()), end = child.getWorldPosition(new T.Vector3());
    bones[n] = { name: n, node: b, inv, axis, p1, p2, start, end, buckets: new Map(), sections: [] };
  }
  const v = new T.Vector3(), seen = new Set();
  vrm.scene.traverse(mesh => {
    if (!mesh.isSkinnedMesh || seen.has(mesh.geometry.attributes.position)) return;
    seen.add(mesh.geometry.attributes.position);
    const g = mesh.geometry, idx = g.attributes.skinIndex, w = g.attributes.skinWeight;
    if (!idx || !w) return;
    const ownerAt = mesh.skeleton.bones.map(owner), swingAt = mesh.skeleton.bones.map(swings);
    for (let i = 0; i < g.attributes.position.count; i++) {
      const share = {};
      let arm = 0, outerArm = 0, skirt = 0;
      for (let k = 0; k < 4; k++) {
        const j = idx.getComponent(i, k), o = ownerAt[j], wk = w.getComponent(i, k);
        if (!o) continue;
        share[o] = (share[o] || 0) + wk;
        if (ANY_ARM_RE.test(o)) arm += wk;
        if (OUTER_ARM_RE.test(o)) outerArm += wk;
        if (swingAt[j] && SKIRTED.has(o)) skirt += wk;
      }
      if (skirt > 0.5) continue;
      const name = Object.entries(share).reduce((x, y) => (y[1] > x[1] ? y : x), [null, 0])[0];
      mesh.getVertexPosition(i, v);
      v.applyMatrix4(mesh.matrixWorld);
      let bone = null;
      if (TORSO.includes(name) && outerArm < 0.25 && arm < 0.5) {
        let best = Infinity;
        for (const n of torso) {
          const d = segProject(v, bones[n].start, bones[n].end).distSq;
          if (d < best) { best = d; bone = bones[n]; }
        }
      } else if (bones[name] && SHOULDERS.includes(name) && outerArm < 0.5) {
        bone = bones[name];
      } else if (bones[name] && LEGS.includes(name)) {
        bone = bones[name];
      }
      if (!bone) continue;
      v.applyMatrix4(bone.inv);
      const u = v.dot(bone.axis), s1 = v.dot(bone.p1), s2 = v.dot(bone.p2), k = Math.floor(u / SLICE);
      let s = bone.buckets.get(k);
      if (!s) { s = { s1: [], s2: [] }; bone.buckets.set(k, s); }
      s.s1.push(s1); s.s2.push(s2);
    }
  });
  for (const bone of Object.values(bones)) {
    const length = bone.start.distanceTo(bone.end);
    // Allow half a slice past bone.end so the seams at upperChest/neck/shoulders/hips stay covered
    bone.sections = [...bone.buckets]
      .filter(([k, s]) => s.s1.length >= 6 && (k + 0.5) * SLICE <= length + SLICE * 0.5)
      .sort((a, b) => a[0] - b[0])
      .map(([k, s]) => {
        s.s1.sort((a, b) => a - b);
        s.s2.sort((a, b) => a - b);
        const trim = s.s1.length >= 20;
        const lo1 = trim ? percentile(s.s1, 0.05) : s.s1[0];
        const hi1 = trim ? percentile(s.s1, 0.95) : s.s1[s.s1.length - 1];
        const lo2 = trim ? percentile(s.s2, 0.05) : s.s2[0];
        const hi2 = trim ? percentile(s.s2, 0.95) : s.s2[s.s2.length - 1];
        return { u: (k + 0.5) * SLICE, c1: (lo1 + hi1) / 2, c2: (lo2 + hi2) / 2,
                 r1: (hi1 - lo1) / 2, r2: (hi2 - lo2) / 2 };
      });
    delete bone.buckets; delete bone.start; delete bone.end;
  }
  return bones;
}

// Her hair against her body: a capsule per section (an ellipse is near enough a capsule as wide as it is long).
// Other hair strands keep 2 cm of room; the re-rigged front strands keep their own measured real thickness instead
// of being inflated by hairRoom. Returns how many hair joints use them.
export function addBodyColliders(T, vrm, { hairRoom = 0.02, bones = null } = {}) {
  const sb = vrm.springBoneManager;
  if (!sb || !T.VRMSpringBoneCollider) return 0;
  bones = bones || measureBody(T, vrm);
  const H = vrm.humanoid, owner = ownerOf(T, vrm), colliders = [];
  for (const bone of Object.values(bones)) {
    const raw = H.getRawBoneNode(bone.name);
    if (!raw) continue;
    const toRaw = raw.matrixWorld.clone().invert().multiply(bone.node.matrixWorld);
    for (const s of bone.sections) {
      const c = bone.axis.clone().multiplyScalar(s.u).addScaledVector(bone.p1, s.c1).addScaledVector(bone.p2, s.c2);
      const [along, half, r] = s.r1 >= s.r2 ? [bone.p1, s.r1 - s.r2, s.r2] : [bone.p2, s.r2 - s.r1, s.r1];
      const collider = new T.VRMSpringBoneCollider(new T.VRMSpringBoneColliderShapeCapsule({
        offset: c.clone().addScaledVector(along, -half).applyMatrix4(toRaw),
        tail: c.clone().addScaledVector(along, half).applyMatrix4(toRaw),
        radius: SKIRTED.has(bone.name) ? r * LEG_FIT : r }));
      raw.add(collider);
      collider.updateWorldMatrix(true, false);
      BODY_COLLIDERS.add(collider);
      colliders.push(collider);
    }
  }
  if (!colliders.length) return 0;
  const body = { colliders };
  let n = 0;
  for (const j of sb.joints) {
    const o = owner(j.bone.parent);
    if (o !== "head" && o !== "neck") continue;   // Hair
    // Ahead of a white strand's lock guard: when squeezed, her coat wins over the lock
    if (!j.colliderGroups.includes(body)) {
      const g = j.colliderGroups, k = g.findIndex(x => STRAND_LOCKS.has(x));
      g.splice(k < 0 ? g.length : k, 0, body);
    }
    const isFront = FRONT_STRANDS.has(j) || STRAND_ROOTS.test(j.bone.name);
    if (!isFront) j.settings.hitRadius = Math.max(j.settings.hitRadius, hairRoom);
    n++;
  }
  resort(sb);
  return n;
}

// Her coat skirt hangs on spring bones with stiff cardboard settings (stiff 0.75, drag 0, grav 0) and no colliders.
// Tune it to drape and swing like heavy wool, and push it aside with her forearms/hands plus her thighs (call after
// addBodyColliders so the upper-leg capsules exist) so it moves cleanly with her hips without clipping.
export function addSkirtColliders(T, vrm) {
  const sb = vrm.springBoneManager;
  if (!sb) return 0;
  const owner = ownerOf(T, vrm);
  const skirtCols = [...sb.colliders].filter(c => {
    const o = owner(c.parent) || "";
    if (!STRAND_ARMS.has(c) && /LowerArm|Hand$/.test(o)) return true;
    return BODY_COLLIDERS.has(c) && /UpperLeg$/.test(o);
  });
  const hands = { colliders: skirtCols };
  if (!hands.colliders.length) return 0;
  let n = 0;
  for (const j of sb.joints) {
    if (!SKIRTED.has(owner(j.bone.parent))) continue;
    if (!j.colliderGroups.includes(hands)) j.colliderGroups.push(hands);
    if (/CoatSkirt/.test(j.bone.name)) {
      Object.assign(j.settings, { stiffness: 0.35, dragForce: 0.55, gravityPower: 0.18 });
    }
    n++;
  }
  resort(sb);
  return n;
}

// Her hair flows with cohesive heavy damping and real gravity: previously VRoid exported her brown back hair with
// gravityPower = 0, causing it to float horizontally out in zero-G whenever her head shifted.
// Hit radii are no longer inflated to 0.055 here: springFrontStrands measures their real thickness (~0.008–0.015 m).
// Returns how many joints it changed (none on a model without those chains).
export function calmFrontStrands(vrm) {
  const sb = vrm.springBoneManager;
  if (!sb) return 0;
  if (vrm.scene && vrm.scene.updateMatrixWorld) vrm.scene.updateMatrixWorld(true);
  const head = vrm.humanoid && vrm.humanoid.getRawBoneNode ? vrm.humanoid.getRawBoneNode("head") : null;
  const tmp = head ? head.position.clone() : null;
  const headY = head && head.getWorldPosition ? head.getWorldPosition(tmp).y : Infinity;
  let n = 0;
  for (const j of sb.joints) {
    if (FRONT_STRANDS.has(j)) {
      j.settings.dragForce = HAIR_DRAG;
      j.settings.stiffness = Math.min(j.settings.stiffness, 0.55);
      j.settings.gravityPower = Math.max(j.settings.gravityPower, 0.18);
      n++;
    } else if (STRAND_ROOTS.test(j.bone.name)) {
      Object.assign(j.settings, { dragForce: HAIR_DRAG, gravityPower: 0.20 });
      n++;
    } else if (/Hair/.test(j.bone.name)) {
      j.settings.dragForce = 0.65;
      j.settings.stiffness = Math.min(j.settings.stiffness, 0.38);
      // Keep the ahoge/cowlick upright; gentle gravity (0.16) keeps waves intact without zero-G floating
      const jy = tmp && j.bone.getWorldPosition ? j.bone.getWorldPosition(tmp).y : -Infinity;
      const isTopStrand = jy > headY + 0.14;
      if (!isTopStrand) j.settings.gravityPower = Math.max(j.settings.gravityPower, 0.16);
      n++;
    }
  }
  return n;
}

// Measure radial thickness of a set of vertices around segment [a, b] (world positions in flat Float32Array R)
function measureRadiusAroundSegment(T, R, indices, a, b, fallback, minR, maxR) {
  const ab = new T.Vector3().subVectors(b, a);
  const len = ab.length();
  if (len < 1e-6) return fallback;
  const dir = ab.clone().divideScalar(len);
  const mid = new T.Vector3().addVectors(a, b).multiplyScalar(0.5);
  const half = Math.max(0.025, len * 0.5);
  const dists = [], p = new T.Vector3(), rel = new T.Vector3();
  for (const i of indices) {
    p.fromArray(R, 3 * i);
    rel.subVectors(p, mid);
    const along = rel.dot(dir);
    if (Math.abs(along) > half) continue;
    rel.addScaledVector(dir, -along);
    dists.push(rel.length());
  }
  if (dists.length < 3) return fallback;
  dists.sort((x, y) => x - y);
  return clamp(percentile(dists, 0.5), minR, maxR);
}

// Measure forearm and hand capsule radii from sleeve and hand vertices (85th percentile distance to bone segment).
function armCapsules(T, vrm) {
  const H = vrm.humanoid, owner = ownerOf(T, vrm);
  vrm.scene.updateMatrixWorld(true);
  const specs = [];
  for (const side of ["left", "right"]) {
    const fore = H.getRawBoneNode(side + "LowerArm");
    const hand = H.getRawBoneNode(side + "Hand");
    const knuckle = H.getRawBoneNode(side + "MiddleProximal");
    if (fore && hand) {
      const a = fore.getWorldPosition(new T.Vector3());
      const b = hand.getWorldPosition(new T.Vector3());
      const off = a.clone().lerp(b, 0.15);
      specs.push({
        side, kind: "fore", bone: fore,
        offset: hand.position.clone().multiplyScalar(0.15), tail: hand.position.clone(),
        a: off, b, minR: 0.012, maxR: 0.04, fallback: 0.03, dists: [],
      });
    }
    if (hand && knuckle) {
      const a = hand.getWorldPosition(new T.Vector3());
      const b = a.clone().lerp(knuckle.getWorldPosition(new T.Vector3()), 1.4);
      specs.push({
        side, kind: "hand", bone: hand,
        offset: new T.Vector3(), tail: knuckle.position.clone().multiplyScalar(1.4),
        a, b, minR: 0.01, maxR: 0.03, fallback: 0.022, dists: [],
      });
    }
  }
  if (!specs.length) return { colliders: [] };

  const v = new T.Vector3(), seen = new Set();
  const handRe = new Map(["left", "right"].map(s => [s, new RegExp(`^${s}(Hand|Thumb|Index|Middle|Ring|Little)`)]));
  vrm.scene.traverse(mesh => {
    if (!mesh.isSkinnedMesh || seen.has(mesh.geometry.attributes.position)) return;
    seen.add(mesh.geometry.attributes.position);
    const g = mesh.geometry, idx = g.attributes.skinIndex, w = g.attributes.skinWeight;
    if (!idx || !w) return;
    const ownerAt = mesh.skeleton.bones.map(owner);
    for (let i = 0; i < g.attributes.position.count; i++) {
      let lFore = 0, rFore = 0, lHand = 0, rHand = 0;
      for (let k = 0; k < 4; k++) {
        const o = ownerAt[idx.getComponent(i, k)], wk = w.getComponent(i, k);
        if (!o || !wk) continue;
        if (o === "leftLowerArm") lFore += wk;
        else if (o === "rightLowerArm") rFore += wk;
        else if (handRe.get("left").test(o)) lHand += wk;
        else if (handRe.get("right").test(o)) rHand += wk;
      }
      if (lFore < 0.5 && rFore < 0.5 && lHand < 0.5 && rHand < 0.5) continue;
      mesh.getVertexPosition(i, v);
      v.applyMatrix4(mesh.matrixWorld);
      for (const sp of specs) {
        const match = sp.kind === "fore"
          ? (sp.side === "left" ? lFore : rFore) >= 0.5
          : (sp.side === "left" ? lHand : rHand) >= 0.5;
        if (!match) continue;
        const { t, distSq } = segProject(v, sp.a, sp.b);
        if (t >= 0 && t <= 1) sp.dists.push(Math.sqrt(distSq));
      }
    }
  });

  return {
    colliders: specs.map(sp => {
      sp.dists.sort((x, y) => x - y);
      const radius = sp.dists.length >= 6 ? clamp(percentile(sp.dists, 0.85), sp.minR, sp.maxR) : sp.fallback;
      const c = new T.VRMSpringBoneCollider(new T.VRMSpringBoneColliderShapeCapsule({
        offset: sp.offset, tail: sp.tail, radius,
      }));
      sp.bone.add(c);
      c.updateWorldMatrix(true, false);
      STRAND_ARMS.add(c);
      return c;
    }),
  };
}

// Fit front-facing chest/bust/collar capsules directly to the torso mesh's forward-most vertices, so the front
// strands meet her real bust surface (which protrudes past the trimmed cross-section capsules) without cushions.
// Each capsule sits inside the mesh tangent to its measured surface points (offset radially toward the spine).
// Attached to her raw torso bones so they move with her breathing and torso clips; used only by front strands.
function frontSurfaceColliders(T, vrm, skinned, restOf, strandMinY, strandMaxY) {
  const H = vrm.humanoid, node = n => H.getNormalizedBoneNode(n), owner = ownerOf(T, vrm);
  if (!H.getRawBoneNode || !T.VRMSpringBoneCollider || !T.VRMSpringBoneColliderShapeCapsule) return { colliders: [] };
  const hasEnd = n => node(n) && H.getRawBoneNode(n) && NEXT[n].some(c => node(c));
  const torso = TORSO.filter(hasEnd);
  if (!torso.length) return { colliders: [] };
  vrm.scene.updateMatrixWorld(true);
  const at = o => o.getWorldPosition(new T.Vector3());
  const springs = new Set(vrm.springBoneManager ? [...vrm.springBoneManager.joints].map(j => j.bone) : []);
  const swings = b => { for (; b; b = b.parent) { if (springs.has(b)) return true; if (owner(b) && H.getRawBoneNode(owner(b)) === b) return false; } return false; };

  // Body frame (works whether or not rotateVRM0 was called: left x up = forward)
  const head = node("head"), base = node("spine") || node("hips");
  const lArm = node("leftUpperArm"), rArm = node("rightUpperArm");
  const up = head && base ? at(head).sub(at(base)).normalize() : new T.Vector3(0, 1, 0);
  if (up.lengthSq() < 1e-6) up.set(0, 1, 0);
  let left = lArm && rArm ? at(lArm).sub(at(rArm)) : new T.Vector3(1, 0, 0);
  left.addScaledVector(up, -left.dot(up));
  if (left.lengthSq() < 1e-6) left.set(1, 0, 0);
  left.normalize();
  const fwd = new T.Vector3().crossVectors(left, up).normalize();

  const segs = torso.map(n => {
    const start = at(node(n));
    const end = at(node(NEXT[n].find(c => node(c))));
    return { name: n, raw: H.getRawBoneNode(n), start, end, uStart: start.dot(up), uEnd: end.dot(up) };
  });
  const spineMinU = Math.min(...segs.map(s => Math.min(s.uStart, s.uEnd)));
  const spineMaxU = Math.max(...segs.map(s => Math.max(s.uStart, s.uEnd)));
  const headU = head ? at(head).dot(up) : spineMaxU + 0.05;
  const uBot = Math.max(spineMinU - 0.04, (Number.isFinite(strandMinY) ? strandMinY : spineMinU) - 0.08);
  const uTop = Math.min(headU - 0.04, Math.max(spineMaxU, Number.isFinite(strandMaxY) ? strandMaxY + 0.02 : spineMaxU));
  if (uTop <= uBot + FRONT_SLICE * 0.5) return { colliders: [] };

  // Find the torso bone segment and axis point at height u along up
  const spinePointAt = u => {
    let best = segs[0], bestDist = Infinity, bestP = segs[0].start.clone();
    const tmp = new T.Vector3();
    for (const s of segs) {
      const du = s.uEnd - s.uStart;
      const t = Math.abs(du) > 1e-6 ? clamp((u - s.uStart) / du, 0, 1) : 0;
      tmp.copy(s.start).lerp(s.end, t);
      const d = Math.abs(tmp.dot(up) - u);
      if (d < bestDist) { bestDist = d; best = s; bestP.copy(tmp); }
    }
    return { seg: best, center: bestP };
  };

  const bands = new Map();
  const seen = new Set();
  const v = new T.Vector3(), rel = new T.Vector3();
  const sectorWidth = (2 * FRONT_ARC_HALF) / FRONT_SECTORS;

  for (const mesh of skinned) {
    if (seen.has(mesh.geometry.attributes.position)) continue;
    seen.add(mesh.geometry.attributes.position);
    const g = mesh.geometry, idx = g.attributes.skinIndex, w = g.attributes.skinWeight;
    if (!idx || !w) continue;
    const ownerAt = mesh.skeleton.bones.map(owner), swingAt = mesh.skeleton.bones.map(swings);
    const R = restOf(mesh);
    for (let i = 0; i < g.attributes.position.count; i++) {
      const share = {};
      let arm = 0, outerArm = 0, skirt = 0;
      for (let k = 0; k < 4; k++) {
        const j = idx.getComponent(i, k), o = ownerAt[j], wk = w.getComponent(i, k);
        if (!o) continue;
        share[o] = (share[o] || 0) + wk;
        if (ANY_ARM_RE.test(o)) arm += wk;
        if (OUTER_ARM_RE.test(o)) outerArm += wk;
        if (swingAt[j] && SKIRTED.has(o)) skirt += wk;
      }
      if (skirt > 0.5 || outerArm >= 0.25 || arm >= 0.5) continue;
      const dom = Object.entries(share).reduce((x, y) => (y[1] > x[1] ? y : x), [null, 0])[0];
      if (!TORSO.includes(dom)) continue;

      v.fromArray(R, 3 * i);
      const u = v.dot(up);
      if (u < uBot || u > uTop) continue;
      const bIdx = Math.floor((u - uBot) / FRONT_SLICE);
      let band = bands.get(bIdx);
      if (!band) {
        const uMid = uBot + (bIdx + 0.5) * FRONT_SLICE;
        const { seg, center } = spinePointAt(uMid);
        band = { seg, center, sectors: Array.from({ length: FRONT_SECTORS }, () => []) };
        bands.set(bIdx, band);
      }
      rel.subVectors(v, band.center);
      const x = rel.dot(left), z = rel.dot(fwd);
      if (z <= 0.005) continue;
      const angle = Math.atan2(x, z);
      if (Math.abs(angle) > FRONT_ARC_HALF) continue;
      const sIdx = clamp(Math.floor((angle + FRONT_ARC_HALF) / sectorWidth), 0, FRONT_SECTORS - 1);
      band.sectors[sIdx].push({ rho: Math.hypot(x, z), angle });
    }
  }

  const colliders = [];
  const rawInvCache = new Map();
  const invOf = raw => {
    if (!rawInvCache.has(raw)) rawInvCache.set(raw, raw.matrixWorld.clone().invert());
    return rawInvCache.get(raw);
  };

  for (const band of [...bands.values()].sort((a, b) => a.center.dot(up) - b.center.dot(up))) {
    const samples = [];
    for (let s = 0; s < FRONT_SECTORS; s++) {
      const list = band.sectors[s];
      if (!list.length) continue;
      const rhos = list.map(e => e.rho).sort((a, b) => a - b);
      // Keep the real bust apex (don't trim peaks with p95 when few vertices; p95 on dense sectors drops single spikes)
      const rho = rhos.length >= 8 ? percentile(rhos, 0.95) : rhos[rhos.length - 1];
      const angs = list.map(e => e.angle).sort((a, b) => a - b);
      const angle = percentile(angs, 0.5);
      samples.push({ s, rho, angle });
    }
    if (!samples.length) continue;
    const allRhos = samples.map(e => e.rho).sort((a, b) => a - b);
    const bandR = clamp(percentile(allRhos, 0.5) * 0.45, 0.022, 0.06);
    const pts = samples.map(e => {
      const dist = Math.max(0, e.rho - bandR);
      const p = band.center.clone()
        .addScaledVector(left, Math.sin(e.angle) * dist)
        .addScaledVector(fwd, Math.cos(e.angle) * dist);
      return { s: e.s, p };
    });
    const toRaw = invOf(band.seg.raw);
    let connected = false;
    for (let k = 0; k < pts.length - 1; k++) {
      if (pts[k + 1].s - pts[k].s > 2) continue;
      const c = new T.VRMSpringBoneCollider(new T.VRMSpringBoneColliderShapeCapsule({
        offset: pts[k].p.clone().applyMatrix4(toRaw),
        tail: pts[k + 1].p.clone().applyMatrix4(toRaw),
        radius: bandR,
      }));
      band.seg.raw.add(c);
      c.updateWorldMatrix(true, false);
      STRAND_BUST.add(c);
      colliders.push(c);
      connected = true;
    }
    if (!connected) {
      for (const pt of pts) {
        const local = pt.p.clone().applyMatrix4(toRaw);
        const c = new T.VRMSpringBoneCollider(new T.VRMSpringBoneColliderShapeCapsule({
          offset: local, tail: local.clone(), radius: bandR,
        }));
        band.seg.raw.add(c);
        c.updateWorldMatrix(true, false);
        STRAND_BUST.add(c);
        colliders.push(c);
      }
    }
  }
  return { colliders };
}

// Re-rig her two long white front strands (VRoid hair chains 03 and 04) as one continuous spring chain from her chin
// down to the tip, with ~6.5 cm segments (5–8 cm range), real mesh-measured hitRadius (~0.008–0.015 m), sleeve/hand
// capsules sized from her mesh, and a slim lock guard. Guarantees: nothing moves at load, idempotent, no throw on
// models without these chains. Returns how many new joints it added.
export function springFrontStrands(T, vrm) {
  const sb = vrm.springBoneManager, H = vrm.humanoid;
  const first = sb && sb.joints.values().next().value;
  if (!first || !H || !H.getRawBoneNode) return 0;
  const head = H.getRawBoneNode("head"), neck = H.getRawBoneNode("neck");
  if (!head || !neck || !T.VRMSpringBoneColliderShapeCapsule) return 0;
  const Joint = first.constructor, Bone = head.constructor;
  vrm.scene.updateMatrixWorld(true);
  const all = [...sb.joints], byBone = new Map(all.map(j => [j.bone, j]));
  const at = o => o.getWorldPosition(new T.Vector3());
  const release = at(head).y - 0.03;   // About her chin: above it the strand lies along her face and stays with it
  const roots = all.filter(j => STRAND_ROOTS.test(j.bone.name) && j.bone.parent === head && at(j.bone).y < release);
  if (!roots.length) return 0;

  let arms = null;
  const skinned = []; vrm.scene.traverse(m => { if (m.isSkinnedMesh) skinned.push(m); });
  const meshes = skinned.filter(m => m.skeleton.bones.includes(head));
  const v = new T.Vector3(), rebound = new Map(), rest = new Map();
  const restOf = mesh => {
    if (!rest.has(mesh)) {
      const n = mesh.geometry.attributes.position.count, a = new Float32Array(n * 3);
      for (let i = 0; i < n; i++) { mesh.getVertexPosition(i, v); mesh.localToWorld(v).toArray(a, 3 * i); }
      rest.set(mesh, a);
    }
    return rest.get(mesh);
  };

  let added = 0;
  let strandMinY = Infinity, strandMaxY = -Infinity;
  const strandGroups = [];
  const toDelete = [];
  for (const root of roots) {
    // Follow the existing lower spring chain from root down to its last joint
    const oldJoints = [], oldChain = new Set();
    for (let b = root.bone; byBone.has(b); ) {
      const j = byBone.get(b);
      oldJoints.push(j); oldChain.add(b);
      b = j.child;
      if (!b || oldChain.has(b)) break;
    }
    const lastJ = oldJoints[oldJoints.length - 1];
    const tipWorld = lastJ.child
      ? at(lastJ.child)
      : lastJ.initialLocalChildPosition.clone().applyMatrix4(lastJ.bone.matrixWorld);
    const pr = at(root.bone);

    for (const mesh of meshes) {
      const g = mesh.geometry, pos = g.attributes.position;
      let si = g.attributes.skinIndex, sw = g.attributes.skinWeight;
      if (!si || !sw || !g.index) continue;
      const curBones = rebound.get(mesh) || mesh.skeleton.bones;
      // Copy shared attributes once before editing
      if (skinned.some(o => o !== mesh && (o.geometry.attributes.skinIndex === si || o.geometry.attributes.skinWeight === sw))) {
        g.setAttribute("skinIndex", si = si.clone());
        g.setAttribute("skinWeight", sw = sw.clone());
      }
      const hi = curBones.indexOf(head);
      const oldIdxSet = new Set();
      for (const b of oldChain) { const k = curBones.indexOf(b); if (k >= 0) oldIdxSet.add(k); }
      const inChain = i => {
        for (let k = 0; k < 4; k++) if (sw.getComponent(i, k) > 0 && oldIdxSet.has(si.getComponent(i, k))) return true;
        return false;
      };
      const headW = i => {
        let w = 0;
        for (let k = 0; k < 4; k++) if (si.getComponent(i, k) === hi) w += sw.getComponent(i, k);
        return w;
      };
      const R = restOf(mesh), y = i => R[3 * i + 1], p3 = i => v.fromArray(R, 3 * i);
      const n = pos.count, nb = Array.from({ length: n }, () => []);
      for (let k = 0; k < g.index.count; k += 3) {
        const a = g.index.getX(k), b = g.index.getX(k + 1), c = g.index.getX(k + 2);
        nb[a].push(b, c); nb[b].push(a, c); nb[c].push(a, b);
      }
      const seen = new Uint8Array(n), queue = [], strand = [];
      for (let i = 0; i < n; i++) if (inChain(i)) { seen[i] = 1; queue.push(i); }
      if (!queue.length) continue;
      while (queue.length) {
        const i = queue.pop();
        strand.push(i);
        for (const k of nb[i]) {
          if (!seen[k] && headW(k) > 0 && y(k) <= release && y(k) >= pr.y - 0.03) {
            seen[k] = 1;
            queue.push(k);
          }
        }
      }
      const upper = strand.filter(i => y(i) > pr.y && headW(i) > 0);
      if (upper.length < 8) continue;

      // Build one continuous centerline from chin down through the old chain to its tip
      const bands = new Map();
      for (const i of upper) {
        p3(i);
        const k = Math.floor(v.y / 0.02);
        const b = bands.get(k) || bands.set(k, [new T.Vector3(), 0]).get(k);
        b[0].add(v); b[1]++;
      }
      const line = [...bands.entries()]
        .sort((a, b) => b[0] - a[0])
        .map(([, [p, c]]) => p.divideScalar(c))
        .filter(p => p.y > pr.y + 0.005);
      for (const j of oldJoints) line.push(at(j.bone));
      line.push(tipWorld.clone());
      // Remove duplicate adjacent points
      const clean = [line[0]];
      for (let k = 1; k < line.length; k++) if (line[k].distanceTo(clean[clean.length - 1]) > 1e-4) clean.push(line[k]);
      if (clean.length < 2) continue;

      const cumLen = [0];
      for (let k = 1; k < clean.length; k++) cumLen.push(cumLen[k - 1] + clean[k].distanceTo(clean[k - 1]));
      const totalLen = cumLen[cumLen.length - 1];
      if (totalLen < 0.04) continue;
      const numSegs = Math.max(2, Math.round(totalLen / TARGET_SEG));
      if (si.array instanceof Uint8Array && curBones.length + numSegs > 255) continue;

      const sampleAt = d => {
        let k = 1;
        while (k < clean.length - 1 && cumLen[k] < d) k++;
        const seg = Math.max(1e-6, cumLen[k] - cumLen[k - 1]);
        const t = clamp((d - cumLen[k - 1]) / seg, 0, 1);
        return clean[k - 1].clone().lerp(clean[k], t);
      };
      // numSegs + 1 points: joints at 0..numSegs-1, tipNode at numSegs
      const pts = Array.from({ length: numSegs + 1 }, (_, k) => sampleAt(totalLen * k / numSegs));
      for (const p of pts) { strandMinY = Math.min(strandMinY, p.y); strandMaxY = Math.max(strandMaxY, p.y); }

      // Create the new unified chain under head
      const made = [];
      let parent = head;
      for (let k = 0; k < numSegs; k++) {
        const b = new Bone();
        b.name = `${root.bone.name}_seg${k + 1}`;
        parent.add(b);
        b.position.copy(parent.worldToLocal(pts[k].clone()));
        b.updateMatrixWorld(true);
        made.push(b);
        parent = b;
      }
      const tipNode = new T.Object3D();
      tipNode.name = `${root.bone.name}_tip`;
      parent.add(tipNode);
      tipNode.position.copy(parent.worldToLocal(pts[numSegs].clone()));
      tipNode.updateMatrixWorld(true);
      vrm.scene.updateMatrixWorld(true);

      // Re-weight every strand vertex (both previously head-held and old-chain vertices) by arc length
      const projectArc = p => {
        let best = Infinity, s = 0;
        for (let k = 0; k < numSegs; k++) {
          const { t, distSq } = segProject(p, pts[k], pts[k + 1]);
          if (distSq < best) { best = distSq; s = k + t; }
        }
        return s;
      };
      const newBones = [...curBones, ...made];
      const baseIdx = curBones.length;
      for (const i of strand) {
        const w = new Map();
        let wStrand = 0;
        for (let k = 0; k < 4; k++) {
          const bi = si.getComponent(i, k), ww = sw.getComponent(i, k);
          if (!ww) continue;
          if (bi === hi || oldIdxSet.has(bi)) wStrand += ww;
          else w.set(bi, (w.get(bi) || 0) + ww);
        }
        if (wStrand <= 0) continue;
        const s = projectArc(p3(i));
        const j0 = Math.min(numSegs - 1, Math.floor(s));
        const t = s - j0;
        if (j0 < numSegs - 1) {
          w.set(baseIdx + j0, (w.get(baseIdx + j0) || 0) + wStrand * (1 - t));
          w.set(baseIdx + j0 + 1, (w.get(baseIdx + j0 + 1) || 0) + wStrand * t);
        } else {
          w.set(baseIdx + numSegs - 1, (w.get(baseIdx + numSegs - 1) || 0) + wStrand);
        }
        const top = [...w.entries()].sort((a, b) => b[1] - a[1]).slice(0, 4);
        const sum = top.reduce((a, e) => a + e[1], 0);
        for (let k = 0; k < 4; k++) {
          si.setComponent(i, k, top[k] ? top[k][0] : 0);
          sw.setComponent(i, k, top[k] ? top[k][1] / sum : 0);
        }
      }
      si.needsUpdate = sw.needsUpdate = true;
      rebound.set(mesh, newBones);

      // Remove old chain joints from the spring bone manager and add the unified chain sharing its collider list
      const groups = root.colliderGroups;
      const tipStiff = clamp(root.settings.stiffness || 0.28, 0.22, 0.32);
      const strandJoints = new Set();
      for (let k = 0; k < numSegs; k++) {
        const u = k / Math.max(1, numSegs - 1);
        const hitRadius = measureRadiusAroundSegment(T, R, strand, pts[k], pts[k + 1], DEFAULT_STRAND_R, MIN_STRAND_R, MAX_STRAND_R);
        const joint = new Joint(made[k], k < numSegs - 1 ? made[k + 1] : tipNode, {
          ...root.settings,
          gravityDir: root.settings.gravityDir.clone(),
          stiffness: lerp(0.55, tipStiff, Math.pow(u, 0.7)),
          dragForce: HAIR_DRAG,
          gravityPower: lerp(0.14, 0.22, u),
          hitRadius,
        }, groups);
        joint.center = root.center;
        FRONT_STRANDS.add(joint);
        strandJoints.add(joint);
        sb.addJoint(joint);
        added++;
      }
      for (const oj of oldJoints) toDelete.push(oj);

      arms = arms || armCapsules(T, vrm);
      if (arms.colliders.length && !groups.includes(arms)) groups.push(arms);
      if (!strandGroups.includes(groups)) strandGroups.push(groups);

      // Slim guard capsule along the brown lock beside the strand (measured radius or DEFAULT_LOCK_R)
      const mid = pts[Math.min(1, made.length - 1)];
      const lock = all.filter(j => j.bone.parent === head && j.child && !STRAND_ROOTS.test(j.bone.name) && j.colliderGroups !== groups && !FRONT_STRANDS.has(j))
        .reduce((a, j) => (!a || at(j.bone).distanceTo(mid) < at(a.bone).distanceTo(mid) ? j : a), null);
      if (lock && at(lock.bone).distanceTo(mid) < 0.2) {
        const lockA = at(lock.bone), lockB = at(lock.child);
        const lockBones = new Set();
        const li = curBones.indexOf(lock.bone); if (li >= 0) lockBones.add(li);
        const lci = curBones.indexOf(lock.child); if (lci >= 0) lockBones.add(lci);
        const lockVerts = [];
        for (let i = 0; i < n; i++) {
          for (let k = 0; k < 4; k++) if (sw.getComponent(i, k) > 0.2 && lockBones.has(si.getComponent(i, k))) { lockVerts.push(i); break; }
        }
        const lockR = measureRadiusAroundSegment(T, R, lockVerts, lockA, lockB, DEFAULT_LOCK_R, MIN_STRAND_R, MAX_STRAND_R);
        const c = new T.VRMSpringBoneCollider(new T.VRMSpringBoneColliderShapeCapsule({
          offset: new T.Vector3(), tail: lock.child.position.clone(), radius: lockR,
        }));
        lock.bone.add(c); c.updateWorldMatrix(true, false);
        // One-sided: the strand rests on one side of the lock and is always pushed back to that side. A plain
        // capsule throws a strand that slips past its axis out the far side, which reads as a sudden flick.
        const axis = lock.child.position.clone().normalize();
        const side = lock.bone.worldToLocal(mid.clone());
        side.addScaledVector(axis, -side.dot(axis));
        if (side.lengthSq() > 1e-8) c.userData.lockSide = side.normalize();
        c.userData.strandJoints = strandJoints;   // this strand's guard only, even when strands share a list
        const guard = { colliders: [c] };
        STRAND_LOCKS.add(guard);
        groups.push(guard);
      }
      break;   // One mesh holds a strand
    }
  }

  for (const oj of toDelete) sb.deleteJoint(oj);

  // Add front-facing chest/bust/collar capsules measured from her torso mesh to the front strands only,
  // inserted before any lock guard so her real bust surface always wins when squeezed.
  if (added && strandGroups.length) {
    const bust = frontSurfaceColliders(T, vrm, skinned, restOf, strandMinY, strandMaxY);
    if (bust.colliders.length) {
      for (const g of strandGroups) {
        if (g.includes(bust)) continue;
        const k = g.findIndex(x => STRAND_LOCKS.has(x));
        g.splice(k < 0 ? g.length : k, 0, bust);
      }
    }
  }

  // Bind each re-weighted mesh to its bones plus the new ones; a new bone's bind matrix equals head's so nothing moves at load
  for (const [mesh, bones] of rebound) {
    const old = mesh.skeleton, hi = old.bones.indexOf(head);
    const inv = bones.map((b, k) => k < old.bones.length
      ? old.boneInverses[k]
      : b.matrixWorld.clone().invert().multiply(head.matrixWorld).multiply(old.boneInverses[hi]));
    mesh.bind(new old.constructor(bones, inv), mesh.bindMatrix);
  }
  if (added) { sb.setInitState(); resort(sb); }
  return added;
}

// Compute signed distance and outward unit normal from point p to collider c (with hitRadius).
// Returns negative when penetrating. Safe against zero-length vectors (no NaN).
function colliderSignedDist(c, p, hitRadius, outN, tmpA, tmpB, tmpAB, tmpDiff) {
  const m = c.colliderMatrix;
  const sh = c.shape;
  if (sh.type === "sphere") {
    tmpA.setFromMatrixPosition(m);
    tmpDiff.subVectors(p, tmpA);
    const dist = tmpDiff.length();
    if (dist > 1e-6) outN.copy(tmpDiff).multiplyScalar(1 / dist);
    else outN.set(0, 0, 1);
    const sd = sh.inside ? sh.radius - hitRadius - dist : dist - hitRadius - sh.radius;
    if (sh.inside) outN.negate();
    return sd;
  }
  if (sh.type === "capsule") {
    tmpA.setFromMatrixPosition(m);
    tmpB.subVectors(sh.tail, sh.offset).applyMatrix4(m);
    tmpAB.subVectors(tmpB, tmpA);
    const lenSq = tmpAB.lengthSq();
    tmpDiff.subVectors(p, tmpA);
    const s = lenSq > 1e-12 ? clamp(tmpDiff.dot(tmpAB) / lenSq, 0, 1) : 0;
    tmpDiff.addScaledVector(tmpAB, -s);
    const dist = tmpDiff.length();
    const side = c.userData && c.userData.lockSide;
    if (side && !sh.inside && dist < hitRadius + sh.radius) {
      tmpB.copy(side).transformDirection(m);
      const s = tmpDiff.dot(tmpB);
      if (s < 0) { outN.copy(tmpB); return s - hitRadius - sh.radius; }   // past the axis: back to its own side
    }
    if (dist > 1e-6) outN.copy(tmpDiff).multiplyScalar(1 / dist);
    else outN.set(0, 0, 1);
    const sd = sh.inside ? sh.radius - hitRadius - dist : dist - hitRadius - sh.radius;
    if (sh.inside) outN.negate();
    return sd;
  }
  if (sh.type === "plane") {
    tmpA.setFromMatrixPosition(m);
    tmpDiff.subVectors(p, tmpA);
    // Transform normal by upper 3x3 of m
    const e = m.elements;
    outN.set(
      e[0] * sh.normal.x + e[4] * sh.normal.y + e[8] * sh.normal.z,
      e[1] * sh.normal.x + e[5] * sh.normal.y + e[9] * sh.normal.z,
      e[2] * sh.normal.x + e[6] * sh.normal.y + e[10] * sh.normal.z,
    );
    const nLen = outN.length();
    if (nLen > 1e-6) outN.multiplyScalar(1 / nLen);
    else outN.set(0, 0, 1);
    return tmpDiff.dot(outN) - hitRadius;
  }
  return Infinity;
}

// Fixed-substep spring bone stepper used by avatar.js in place of VRM.update's springBoneManager.update(d).
// - Fixed substeps (default 1/90 s, max 6/frame, d capped at 0.1 s) with dragForce converted per substep so
//   motion matches across 30 and 60 fps.
// - Parent/head inertia damping (worldDampingLoc / worldDampingRot, KawaiiPhysics-style) plus a teleport/whip guard
//   so brisk head turns, nods, and clip crossfades never yank long hair violently.
// - Per-substep tail displacement cap (and velocity cap) so nothing teleports on clip switches or hitches.
// - Soft position-based collision pass (PBD) for hair checking tail and segment midpoint, with a per-iteration push
//   cap and gentle dt-scaled tangential friction so strands glide instead of sticking like Velcro.
// - Soft per-joint cone limit (maxBendAngle) relative to rest direction so strands curve smoothly without whipping.
// - settle(seconds): resets springs from the currently applied clip pose and runs silent substeps before render.
export function createSpringStepper(vrm, {
  substep = DEFAULT_SUBSTEP,
  refDt = REF_DT,
  maxDt = DEFAULT_MAX_DT,
  maxSubsteps = DEFAULT_MAX_SUBSTEPS,
  maxStep = DEFAULT_MAX_STEP,
  pbdIterations = PBD_ITERATIONS,
  pbdRelax = PBD_RELAX,
  pbdMaxPush = PBD_MAX_PUSH,
  pbdFriction = PBD_FRICTION,
  pbdMidpointWeight = PBD_MIDPOINT_WEIGHT,
  worldDampingLoc = DEFAULT_WORLD_DAMP_LOC,
  worldDampingRot = DEFAULT_WORLD_DAMP_ROT,
  maxAnchorMove = DEFAULT_MAX_ANCHOR_MOVE,
  maxAnchorRot = DEFAULT_MAX_ANCHOR_ROT,
  maxBendAngle = DEFAULT_MAX_BEND_ANGLE,
  guardSoftness = GUARD_SOFTNESS,
  softHair = true,     // all hair, not only the front strands, gets the soft pass with its midpoint check
  bustMargin = 0,
  bodyMargin = 0,
  armMargin = 0,
} = {}) {
  const sb = vrm && vrm.springBoneManager;
  if (!sb) return { step: () => 0, settle: () => 0, reset: () => {} };
  const dragScale = substep / refDt;
  const convertDrag = d => 1 - Math.pow(1 - clamp(d, 0, 1), dragScale);
  const frictionKeep = Math.pow(1 - clamp(pbdFriction, 0, 1), dragScale);

  // Borrow Vector3/Matrix4/Quaternion constructors from any joint so we don't need T passed in
  const sample = sb.joints.values().next().value;
  if (!sample) return { step: () => 0, settle: () => 0, reset: () => {} };
  const V3 = sample._currentTail.constructor;
  const M4 = sample._initialLocalMatrix.constructor;
  const Q4 = sample.bone.quaternion.constructor;

  const tmpRoot = new V3(), tmpCur = new V3(), tmpPrev = new V3(), tmpMid = new V3();
  const tmpDelta = new V3(), tmpN = new V3(), tmpN2 = new V3(), tmpDir = new V3(), tmpVel = new V3();
  const tmpA = new V3(), tmpB = new V3(), tmpAB = new V3(), tmpDiff = new V3();
  const tmpRestDir = new V3(), tmpRel = new V3(), tmpAxis = new V3();
  const tmpQ = new Q4(), tmpQInv = new Q4(), tmpQPart = new Q4();
  const tmpId = new M4(), tmpInv = new M4();
  const anchorState = new Map();   // non-spring anchor bone -> { pos, quat, dPos, dQuat, dAng, dLen }
  const MAX_CONTACT_NORMALS = 8;

  let acc = 0;

  function marginOf(c) {
    if (STRAND_BUST.has(c)) return bustMargin;
    if (STRAND_ARMS.has(c)) return armMargin;
    if (BODY_COLLIDERS.has(c)) return bodyMargin;
    return 0;
  }

  function toWorld(j, v) {
    if (j.center) v.applyMatrix4(j.center.matrixWorld);
    return v;
  }
  function toCenter(j, v) {
    if (j.center) v.applyMatrix4(j._getMatrixWorldToCenter());
    return v;
  }
  function applyBoneRotation(j, worldTail) {
    tmpId.copy(j._parentMatrixWorld).multiply(j._initialLocalMatrix);
    tmpInv.copy(tmpId).invert();
    tmpDir.copy(worldTail).applyMatrix4(tmpInv).normalize();
    if (tmpDir.lengthSq() > 1e-12) {
      j.bone.quaternion.setFromUnitVectors(j._boneAxis, tmpDir).premultiply(j._initialLocalRotation);
      j.bone.updateMatrix();
      j.bone.matrixWorld.multiplyMatrices(j._parentMatrixWorld, j.bone.matrix);
    }
  }
  function sortedJoints() {
    sb._sortJoints();
    return sb._sortedJoints || [...sb.joints];
  }
  function isFrontStrand(j) {
    return FRONT_STRANDS.has(j) || STRAND_ROOTS.test(j.bone.name) || (softHair && /Hair/.test(j.bone.name));
  }
  function updateNonSpringChildren(bone, springBones) {
    for (const ch of bone.children) {
      if (springBones.has(ch)) continue;
      ch.updateWorldMatrix(false, false);
      updateNonSpringChildren(ch, springBones);
    }
  }

  // World end points of each collider, cached per substep (stamp) for the broad phase
  let stamp = 0;
  const bounds = new Map();
  function boundOf(c) {
    let e = bounds.get(c);
    if (!e) { e = { a: new V3(), b: new V3(), s: -1 }; bounds.set(c, e); }
    if (e.s !== stamp) {
      e.s = stamp;
      const m = c.colliderMatrix, sh = c.shape;
      e.a.setFromMatrixPosition(m);
      if (sh.type === "capsule") e.b.subVectors(sh.tail, sh.offset).applyMatrix4(m); else e.b.copy(e.a);
    }
    return e;
  }
  function withinReach(p, e, reach) {
    tmpAB.subVectors(e.b, e.a);
    tmpDiff.subVectors(p, e.a);
    const l2 = tmpAB.lengthSq();
    const s = l2 > 1e-12 ? clamp(tmpDiff.dot(tmpAB) / l2, 0, 1) : 0;
    tmpDiff.addScaledVector(tmpAB, -s);
    return tmpDiff.lengthSq() < reach * reach;
  }

  function applyAnchorDamping(joints, springBones, locScale, rotScale) {
    if (worldDampingLoc <= 0 && worldDampingRot <= 0) return;
    for (let i = 0; i < joints.length; i++) {
      const j = joints[i];
      if (!isFrontStrand(j)) continue;
      let anchor = j.bone.parent;
      while (anchor && springBones.has(anchor)) anchor = anchor.parent;
      if (!anchor) continue;
      let st = anchorState.get(anchor);
      if (!st) {
        st = {
          pos: anchor.getWorldPosition(new V3()),
          quat: anchor.getWorldQuaternion(new Q4()),
          dPos: new V3(), dQuat: new Q4(), dLen: 0, dAng: 0, updated: -1,
        };
        anchorState.set(anchor, st);
      }
      if (st.updated !== stamp) {
        st.updated = stamp;
        anchor.getWorldPosition(tmpA);
        anchor.getWorldQuaternion(tmpQ);
        st.dPos.subVectors(tmpA, st.pos);
        st.dLen = st.dPos.length();
        tmpQInv.copy(st.quat).invert();
        st.dQuat.multiplyQuaternions(tmpQ, tmpQInv);
        st.dAng = 2 * Math.acos(clamp(Math.abs(st.dQuat.w), 0, 1));
        st.pos.copy(tmpA);
        st.quat.copy(tmpQ);
      }
      const locK = st.dLen * locScale > maxAnchorMove ? clamp(worldDampingLoc, 0, 0.5) : clamp(worldDampingLoc, 0, 1);
      const rotK = st.dAng * rotScale > maxAnchorRot ? clamp(worldDampingRot, 0, 0.5) : clamp(worldDampingRot, 0, 1);
      if (locK <= 1e-6 && rotK <= 1e-6) continue;
      if (rotK > 1e-6 && st.dAng > 1e-6) tmpQPart.identity().slerp(st.dQuat, rotK);
      else tmpQPart.identity();
      const applyTail = tVec => {
        toWorld(j, tVec);
        tVec.addScaledVector(st.dPos, locK);
        if (rotK > 1e-6 && st.dAng > 1e-6) {
          tVec.sub(st.pos).applyQuaternion(tmpQPart).add(st.pos);
        }
        toCenter(j, tVec);
      };
      applyTail(j._currentTail);
      applyTail(j._prevTail);
    }
    stamp++;
  }

  function runSubstep(h, firstInFrame = true) {
    const joints = sortedJoints();
    const springBones = new Set(joints.map(j => j.bone));

    // KawaiiPhysics-style world/parent inertia damping: carry hair tails partially with their nearest
    // non-spring anchor bone (e.g. head/neck) so brisk turns and nods don't whip long strands violently.
    if (firstInFrame) applyAnchorDamping(joints, springBones, 1, 1);

    const front = [], savedDrag = [], savedCol = [], prevWorld = [];
    for (let i = 0; i < joints.length; i++) {
      const j = joints[i];
      savedDrag.push(j.settings.dragForce);
      j.settings.dragForce = convertDrag(j.settings.dragForce);
      prevWorld.push(toWorld(j, new V3().copy(j._currentTail)));
      if (isFrontStrand(j) && j.colliderGroups.length) {
        front.push(j);
        savedCol.push(j._collision);
        j._collision = NOOP;
      }
    }
    try {
      sb.update(h);
    } finally {
      for (let i = 0; i < joints.length; i++) joints[i].settings.dragForce = savedDrag[i];
      for (let i = 0; i < front.length; i++) front[i]._collision = savedCol[i];
    }

    // Soft per-joint cone limit relative to rest direction (KawaiiPhysics LimitAngle): keeps hair curving smoothly
    // so strands never fold back on themselves or whip sideways past the limit.
    if (maxBendAngle > 0 && maxBendAngle < Math.PI) {
      const cosLim = Math.cos(maxBendAngle);
      for (let i = 0; i < joints.length; i++) {
        const j = joints[i];
        if (!isFrontStrand(j)) continue;
        const L = j._worldSpaceBoneLength;
        if (L <= 1e-6) continue;
        j.bone.matrixWorld.multiplyMatrices(j._parentMatrixWorld, j.bone.matrix);
        tmpRoot.setFromMatrixPosition(j.bone.matrixWorld);
        toWorld(j, tmpCur.copy(j._currentTail));
        tmpDir.subVectors(tmpCur, tmpRoot);
        const curLen = tmpDir.length();
        if (curLen <= 1e-6) continue;
        tmpDir.multiplyScalar(1 / curLen);
        tmpId.copy(j._parentMatrixWorld).multiply(j._initialLocalMatrix);
        tmpRestDir.copy(j._boneAxis).transformDirection(tmpId).normalize();
        const dot = clamp(tmpDir.dot(tmpRestDir), -1, 1);
        if (dot >= cosLim) continue;
        tmpAxis.crossVectors(tmpRestDir, tmpDir);
        if (tmpAxis.lengthSq() < 1e-12) continue;
        tmpAxis.normalize();
        tmpQ.setFromAxisAngle(tmpAxis, maxBendAngle);
        tmpRel.copy(tmpRestDir).applyQuaternion(tmpQ).multiplyScalar(L).add(tmpRoot);
        tmpDelta.subVectors(tmpRel, tmpCur);
        toWorld(j, tmpPrev.copy(j._prevTail)).add(tmpDelta);
        j._currentTail.copy(tmpRel); toCenter(j, j._currentTail);
        j._prevTail.copy(tmpPrev); toCenter(j, j._prevTail);
        applyBoneRotation(j, tmpRel);
        updateNonSpringChildren(j.bone, springBones);
      }
    }

    // Soft position-based collision pass for front strands (tail + segment midpoint).
    // Uses Jacobi penetration-weighted averaging across colliders per joint so opposing contacts find
    // equilibrium in one step instead of fighting/oscillating, propagates parent rotations cleanly,
    // and shifts _prevTail by the total net correction AFTER the loop so pushes never inject velocity.
    if (front.length && pbdIterations > 0) {
      const nf = front.length;
      const preCur = new Array(nf), prePrev = new Array(nf);
      const contacted = new Uint8Array(nf), moved = new Uint8Array(nf);
      const contactNormals = Array.from({ length: nf }, () => []);
      const sums = [new Float64Array(4), new Float64Array(4)];
      const hardNormals = Array.from({ length: MAX_CONTACT_NORMALS }, () => new V3());
      const movedBones = new Set();

      // Broad phase, once per substep: each joint keeps only the colliders its segment can reach, so the
      // iterations below test a handful of shapes rather than every collider in its list
      stamp++;
      const cand = new Array(nf);
      for (let i = 0; i < nf; i++) {
        const j = front[i];
        preCur[i] = toWorld(j, new V3().copy(j._currentTail));
        prePrev[i] = toWorld(j, new V3().copy(j._prevTail));
        tmpRoot.setFromMatrixPosition(j.bone.matrixWorld);
        const list = cand[i] = [];
        for (let g = 0; g < j.colliderGroups.length; g++) {
          const cols = j.colliderGroups[g].colliders;
          for (let k = 0; k < cols.length; k++) {
            const c = cols[k], own = c.userData && c.userData.strandJoints;
            if (own && !own.has(j)) continue;
            const sh = c.shape;
            if (sh.type === "plane" || sh.inside) { list.push(c); continue; }
            const reach = (sh.radius || 0) + j.settings.hitRadius + marginOf(c) + j._worldSpaceBoneLength + BROAD_SLACK;
            if (withinReach(tmpRoot, boundOf(c), reach)) list.push(c);
          }
        }
      }

      for (let it = 0; it < pbdIterations; it++) {
        movedBones.clear();
        for (let i = 0; i < nf; i++) {
          const j = front[i];
          const L = j._worldSpaceBoneLength;
          if (L <= 1e-6) continue;
          j.bone.matrixWorld.multiplyMatrices(j._parentMatrixWorld, j.bone.matrix);
          tmpRoot.setFromMatrixPosition(j.bone.matrixWorld);
          toWorld(j, tmpCur.copy(j._currentTail));

          // Solid contacts (her body, bust, arms) and soft ones (the guard along a brown lock) gather apart: where
          // both press, the guard may slide the strand along her body but never push it into her.
          const S = sums[0].fill(0), G = sums[1].fill(0); let anyHit = false, nHard = 0;
          const ns = contactNormals[i];
          const add = (soft, w, pen) => {
            const a = soft ? G : S;
            a[0] += tmpN.x * w * pen; a[1] += tmpN.y * w * pen; a[2] += tmpN.z * w * pen; a[3] += w;
            if (!soft && nHard < hardNormals.length) hardNormals[nHard++].copy(tmpN);
            anyHit = true;
            if (it === pbdIterations - 1 && ns.length < MAX_CONTACT_NORMALS) ns.push(tmpN.clone());
          };

          {
            const cols = cand[i];
            for (let k = 0; k < cols.length; k++) {
              const c = cols[k];
              const own = c.userData && c.userData.strandJoints;
              const effR = j.settings.hitRadius + marginOf(c);
              // Check tail point
              let sd = colliderSignedDist(c, tmpCur, effR, tmpN, tmpA, tmpB, tmpAB, tmpDiff);
              if (sd < 0) add(!!own, -sd, -sd);
              // Check segment midpoint to keep short-radius segments from slicing across thin capsules/bust
              if (pbdMidpointWeight > 0) {
                tmpMid.addVectors(tmpRoot, tmpCur).multiplyScalar(0.5);
                sd = colliderSignedDist(c, tmpMid, effR, tmpN, tmpA, tmpB, tmpAB, tmpDiff);
                if (sd < 0) {
                  // Only push what the midpoint can actually relieve: if root is already deep inside,
                  // don't let midpoint pushes endlessly lever the strand straight out horizontally.
                  const sdRoot = colliderSignedDist(c, tmpRoot, effR, tmpN2, tmpA, tmpB, tmpAB, tmpDiff);
                  const relief = sdRoot < 0 ? -sd - 0.5 * (-sdRoot) : -sd;
                  if (relief > 1e-4) add(!!own, relief * pbdMidpointWeight, relief);
                }
              }
            }
          }

          if (anyHit) {
            tmpDelta.set(0, 0, 0);
            if (G[3] > 1e-12) {
              tmpDelta.set(G[0] / G[3], G[1] / G[3], G[2] / G[3]).multiplyScalar(pbdRelax * guardSoftness);
              for (let h = 0; h < nHard; h++) {
                const into = tmpDelta.dot(hardNormals[h]);
                if (into < 0) tmpDelta.addScaledVector(hardNormals[h], -into);
              }
            }
            if (S[3] > 1e-12) tmpDelta.add(tmpN.set(S[0] / S[3], S[1] / S[3], S[2] / S[3]).multiplyScalar(pbdRelax));
            const dLen = tmpDelta.length();
            if (pbdMaxPush > 0 && dLen > pbdMaxPush) tmpDelta.multiplyScalar(pbdMaxPush / dLen);
            tmpCur.add(tmpDelta);
            contacted[i] = 1;
            moved[i] = 1;
            tmpDir.subVectors(tmpCur, tmpRoot);
            const len = tmpDir.length();
            if (len > 1e-6) tmpCur.copy(tmpRoot).addScaledVector(tmpDir, L / len);
            j._currentTail.copy(tmpCur); toCenter(j, j._currentTail);
            applyBoneRotation(j, tmpCur);
            updateNonSpringChildren(j.bone, springBones);
            movedBones.add(j.bone);
          } else if (movedBones.has(j.bone.parent)) {
            // Keep child world-space tail coherent with a rotated parent root
            tmpDir.subVectors(tmpCur, tmpRoot);
            const len = tmpDir.length();
            if (len > 1e-6) tmpCur.copy(tmpRoot).addScaledVector(tmpDir, L / len);
            j._currentTail.copy(tmpCur); toCenter(j, j._currentTail);
            applyBoneRotation(j, tmpCur);
            updateNonSpringChildren(j.bone, springBones);
            moved[i] = 1;
            movedBones.add(j.bone);
          }
        }
        if (!movedBones.size) break;   // nothing touched anything: later passes would change nothing
      }

      // Shift _prevTail by the total net correction so pushes, midpoint lifts, and length projections
      // inject zero artificial velocity; on contact, cancel normal velocity and apply gentle dt-scaled friction once.
      for (let i = 0; i < nf; i++) {
        if (!moved[i]) continue;
        const j = front[i];
        toWorld(j, tmpCur.copy(j._currentTail));
        tmpDelta.subVectors(tmpCur, preCur[i]);
        tmpPrev.copy(prePrev[i]).add(tmpDelta);
        if (contacted[i]) {
          tmpVel.subVectors(tmpCur, tmpPrev);
          const ns = contactNormals[i];
          for (let m = 0; m < ns.length; m++) {
            const n = ns[m];
            const vn = tmpVel.dot(n);
            if (Math.abs(vn) > 1e-9) tmpVel.addScaledVector(n, -vn);
          }
          tmpVel.multiplyScalar(frictionKeep);
          tmpPrev.copy(tmpCur).sub(tmpVel);
        }
        j._prevTail.copy(tmpPrev); toCenter(j, j._prevTail);
      }
    }

    // Per-substep displacement and velocity cap across all joints so nothing teleports
    if (maxStep > 0) {
      const maxStepSq = maxStep * maxStep;
      for (let i = 0; i < joints.length; i++) {
        const j = joints[i];
        const L = j._worldSpaceBoneLength;
        if (L <= 1e-6) continue;
        j.bone.matrixWorld.multiplyMatrices(j._parentMatrixWorld, j.bone.matrix);
        toWorld(j, tmpCur.copy(j._currentTail));
        toWorld(j, tmpPrev.copy(j._prevTail));
        tmpVel.subVectors(tmpCur, tmpPrev);
        tmpDelta.subVectors(tmpCur, prevWorld[i]);
        let moved = false;
        if (tmpDelta.lengthSq() > maxStepSq) {
          tmpDelta.multiplyScalar(maxStep / tmpDelta.length());
          tmpCur.copy(prevWorld[i]).add(tmpDelta);
          tmpRoot.setFromMatrixPosition(j.bone.matrixWorld);
          tmpDir.subVectors(tmpCur, tmpRoot);
          const dLen = tmpDir.length();
          if (dLen > 1e-6) tmpCur.copy(tmpRoot).addScaledVector(tmpDir, L / dLen);
          j._currentTail.copy(tmpCur); toCenter(j, j._currentTail);
          applyBoneRotation(j, tmpCur);
          moved = true;
        }
        // Cap stored Verlet velocity (using pre-clamp velocity so clamping a PBD push never creates recoil)
        if (tmpVel.lengthSq() > maxStepSq) {
          tmpVel.multiplyScalar(maxStep / tmpVel.length());
          moved = true;
        }
        if (moved) {
          tmpPrev.copy(tmpCur).sub(tmpVel);
          j._prevTail.copy(tmpPrev); toCenter(j, j._prevTail);
          updateNonSpringChildren(j.bone, springBones);
        }
      }
    }
  }

  function refreshColliders() {
    if (vrm.scene) vrm.scene.updateMatrixWorld(true);
    for (const c of sb.colliders) c.updateWorldMatrix(false, false);
  }

  return {
    step(dt) {
      const d = clamp(Number(dt) || 0, 0, maxDt);
      if (d <= 0) return 0;
      acc += d;
      let count = 0;
      while (acc >= substep - 1e-7 && count < maxSubsteps) {
        acc = Math.max(0, acc - substep);
        runSubstep(substep, count === 0);
        count++;
      }
      if (count === maxSubsteps && acc > substep) acc = substep;
      return count;
    },
    settle(seconds = 1.0) {
      refreshColliders();
      sb.reset();
      anchorState.clear();
      acc = 0;
      const steps = Math.max(1, Math.round(seconds / substep));
      for (let i = 0; i < steps; i++) runSubstep(substep);
      return steps;
    },
    reset() {
      refreshColliders();
      sb.reset();
      anchorState.clear();
      acc = 0;
    },
  };
}

// The manager orders joints by what they depend on, colliders included: make it sort again
function resort(sb) {
  const first = sb.joints.values().next().value;
  if (first) { sb.deleteJoint(first); sb.addJoint(first); }
}
