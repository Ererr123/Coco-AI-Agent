// Real-time XPBD Mesh Cloth solver for Coco's lower coat (Body_(merged)_1, N00_007_01_Tops_01_CLOTH).
// Runs directly on the actual skirt vertices with stretch + bending constraints, full-radius capsule SDF +
// edge-midpoint collision (hips, thighs, shins, forearms, hands), and live hair-vs-coat separation.
// Leaves coco.vrm untouched, reuses the existing SkinnedMesh & outline pass with zero extra draw calls.

const LEG_OWNERS = new Set(["hips", "leftUpperLeg", "rightUpperLeg", "leftLowerLeg", "rightLowerLeg"]);
const ARM_RE = /Shoulder|UpperArm|LowerArm|Hand|Thumb|Index|Middle|Ring|Little/;
const COLLIDER_BONES = [
  "hips", "spine", "chest",
  "leftUpperLeg", "rightUpperLeg", "leftLowerLeg", "rightLowerLeg",
  "leftLowerArm", "rightLowerArm", "leftHand", "rightHand",
];
const NEXT_BONE = {
  hips: "spine", spine: "chest", chest: "upperChest",
  leftUpperLeg: "leftLowerLeg", rightUpperLeg: "rightLowerLeg",
  leftLowerLeg: "leftFoot", rightLowerLeg: "rightFoot",
  leftLowerArm: "leftHand", rightLowerArm: "rightHand",
  leftHand: "leftMiddleProximal", rightHand: "rightMiddleProximal",
};

const DEFAULT_SUBSTEP = 1 / 120;
const REF_DT = 1 / 60;
const DEFAULT_MAX_DT = 0.1;
const DEFAULT_MAX_SUBSTEPS = 8;
const MAX_STEP = 0.012;
const MAX_VEL = 1.5;
const MAX_STRETCH_RATIO = 1.15;
const LRA_SLACK = 0.18;

const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
const smoothstep = (e0, e1, x) => {
  const t = clamp((x - e0) / (e1 - e0), 0, 1);
  return t * t * (3 - 2 * t);
};

function ownerOf(T, vrm) {
  const map = new Map();
  for (const n of Object.values(T.VRMHumanBoneName)) {
    const r = vrm.humanoid.getRawBoneNode(n);
    if (r) map.set(r, n);
  }
  return o => { for (; o; o = o.parent) if (map.has(o)) return map.get(o); return null; };
}

// Measures full-radius (unshrunk) capsule colliders from her body & pants meshes (never the coat itself)
export function measureFullCapsules(T, vrm, excludeMesh) {
  const H = vrm.humanoid, owner = ownerOf(T, vrm);
  vrm.scene.updateMatrixWorld(true);
  const capsules = [];
  const byName = new Map();
  for (const name of COLLIDER_BONES) {
    const raw = H.getRawBoneNode(name), endName = NEXT_BONE[name];
    const endRaw = endName ? H.getRawBoneNode(endName) : null;
    if (!raw || !endRaw) continue;
    const inv = raw.matrixWorld.clone().invert();
    const aLocal = new T.Vector3(0, 0, 0);
    const bLocal = endRaw.getWorldPosition(new T.Vector3()).applyMatrix4(inv);
    if (name.endsWith("Hand")) bLocal.multiplyScalar(1.35);   // Cover fingers past the knuckles
    const len = aLocal.distanceTo(bLocal);
    if (len < 1e-4) continue;
    const cap = {
      name, raw, aLocal, bLocal, len,
      dirLocal: bLocal.clone().sub(aLocal).normalize(),
      dists: [], radius: 0.04,
      aWorld: new T.Vector3(), bWorld: new T.Vector3(),
      // Pre-pad: slightly thicker on thighs/shins so wool & garter stay clear without distorting the pocket
      pad: /UpperLeg/.test(name) ? 0.024 : /LowerLeg/.test(name) ? 0.012 : /Hand|LowerArm/.test(name) ? 0.008 : 0.010,
    };
    capsules.push(cap);
    byName.set(name, cap);
  }

  const v = new T.Vector3(), pLocal = new T.Vector3(), tmp = new T.Vector3();
  const seen = new Set();
  vrm.scene.traverse(mesh => {
    if (!mesh.isSkinnedMesh || mesh === excludeMesh || seen.has(mesh.geometry.attributes.position)) return;
    const mats = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
    if (mats.some(m => m && /(Hair|Tops|Coat|Face|Eye)/i.test(m.name || ""))) return;
    seen.add(mesh.geometry.attributes.position);
    const g = mesh.geometry, si = g.attributes.skinIndex, sw = g.attributes.skinWeight;
    if (!si || !sw) return;
    const ownerAt = mesh.skeleton.bones.map(owner);
    for (let i = 0; i < g.attributes.position.count; i++) {
      let bestO = null, bestW = 0;
      for (let k = 0; k < 4; k++) {
        const w = sw.getComponent(i, k), o = ownerAt[si.getComponent(i, k)];
        if (o && w > bestW) { bestW = w; bestO = o; }
      }
      if (!bestO) continue;
      // Map finger vertices onto their hand capsule
      const mapped = /^(left|right)(Thumb|Index|Middle|Ring|Little)/.test(bestO)
        ? (bestO.startsWith("left") ? "leftHand" : "rightHand")
        : bestO;
      const cap = byName.get(mapped);
      if (!cap) continue;
      mesh.getVertexPosition(i, v);
      v.applyMatrix4(mesh.matrixWorld);
      pLocal.copy(v).applyMatrix4(cap.raw.matrixWorld.clone().invert());
      const t = clamp(pLocal.dot(cap.dirLocal) / cap.len, 0, 1);
      tmp.copy(cap.dirLocal).multiplyScalar(t * cap.len);
      cap.dists.push(pLocal.distanceTo(tmp));
    }
  });

  for (const cap of capsules) {
    if (cap.dists.length >= 6) {
      cap.dists.sort((a, b) => a - b);
      // p88 covers the widest muscle curve (and garter) without letting lone spikes bloat the collider
      const idx = Math.floor((cap.dists.length - 1) * 0.88);
      cap.radius = clamp(cap.dists[idx], 0.025, 0.14) + cap.pad;
    } else if (/UpperLeg/.test(cap.name)) {
      cap.radius = 0.085 + cap.pad;
    } else if (/LowerLeg/.test(cap.name)) {
      cap.radius = 0.055 + cap.pad;
    } else if (cap.name === "hips" || cap.name === "spine" || cap.name === "chest") {
      cap.radius = 0.12 + cap.pad;
    } else {
      cap.radius = 0.036 + cap.pad;
    }
    delete cap.dists;
  }
  return capsules;
}

// Creates an XPBD cloth solver attached directly to Coco's lower coat mesh.
// Returns null if the model has no matching coat mesh or too few skirt vertices.
export function createCoatCloth(T, vrm, {
  substep = DEFAULT_SUBSTEP,
  maxDt = DEFAULT_MAX_DT,
  maxSubsteps = DEFAULT_MAX_SUBSTEPS,
  iterations = 6,
  gravity = -9.8,
  damping = 0.90,
  stretchCompliance = 0.0001,
  bendCompliance = 0.015,
  tetherStiffness = 0.12,
  hairClearance = 0.022,
  maxStep = MAX_STEP,
  maxVel = MAX_VEL,
  maxStretchRatio = MAX_STRETCH_RATIO,
  lraSlack = LRA_SLACK,
  capsules = null,
} = {}) {
  const H = vrm.humanoid;
  if (!H || !H.getRawBoneNode) return null;
  const hips = H.getRawBoneNode("hips");
  if (!hips) return null;

  let coat = null;
  vrm.scene.traverse(m => {
    if (coat || !m.isSkinnedMesh) return;
    const mats = Array.isArray(m.material) ? m.material : [m.material];
    if (mats.some(x => x && /(Tops|Coat)/i.test(x.name || ""))) coat = m;
  });
  if (!coat) return null;
  const g = coat.geometry, pos = g.attributes.position, si = g.attributes.skinIndex, sw = g.attributes.skinWeight;
  if (!pos || !si || !sw || !g.index) return null;

  const hipIdx = coat.skeleton.bones.indexOf(hips);
  if (hipIdx < 0) return null;
  const owner = ownerOf(T, vrm);
  const ownerAt = coat.skeleton.bones.map(owner);

  vrm.scene.updateMatrixWorld(true);
  const hipsPos = hips.getWorldPosition(new T.Vector3());
  const waistY = hipsPos.y + 0.045;   // Above hip socket so sitting thighs never slice pinned vertices
  const pinBand = 0.055;              // Soft pinned waist transition (m)

  // Identify cloth vertices (below waist, leg/hip owned, zero arm weight)
  const vCount = pos.count;
  const isCloth = new Uint8Array(vCount);
  const clothList = [];
  const v = new T.Vector3();
  const restWorld = new Float32Array(vCount * 3);
  for (let i = 0; i < vCount; i++) {
    coat.getVertexPosition(i, v);
    coat.localToWorld(v);
    restWorld[i * 3] = v.x; restWorld[i * 3 + 1] = v.y; restWorld[i * 3 + 2] = v.z;
    let legW = 0, armW = 0;
    for (let k = 0; k < 4; k++) {
      const o = ownerAt[si.getComponent(i, k)], w = sw.getComponent(i, k);
      if (!o || !w) continue;
      if (LEG_OWNERS.has(o)) legW += w;
      if (ARM_RE.test(o)) armW += w;
    }
    if (legW >= 0.5 && armW <= 0.05 && v.y <= waistY) {
      isCloth[i] = 1;
      clothList.push(i);
    }
  }
  if (clothList.length < 40) return null;

  // Map mesh vertex index -> local particle index (0..N-1)
  const pOf = new Int32Array(vCount).fill(-1);
  const N = clothList.length;
  for (let p = 0; p < N; p++) pOf[clothList[p]] = p;

  // Detect duplicate coincident vertices (VRoid splits vertices along UV/outline seams!) and weld them to one
  // physical particle so seams never tear apart during cloth simulation
  const cellKey = (x, y, z) => `${Math.round(x * 1000)},${Math.round(y * 1000)},${Math.round(z * 1000)}`;
  const repMap = new Map();
  const canonOf = new Int32Array(N);
  const uniqueVerts = [];
  for (let p = 0; p < N; p++) {
    const vi = clothList[p];
    const k = cellKey(restWorld[vi * 3], restWorld[vi * 3 + 1], restWorld[vi * 3 + 2]);
    if (repMap.has(k)) {
      canonOf[p] = repMap.get(k);
    } else {
      const u = uniqueVerts.length;
      uniqueVerts.push(vi);
      repMap.set(k, u);
      canonOf[p] = u;
    }
  }
  const U = uniqueVerts.length;
  const px = new Float32Array(U), py = new Float32Array(U), pz = new Float32Array(U);
  const ox = new Float32Array(U), oy = new Float32Array(U), oz = new Float32Array(U);
  const invM = new Float32Array(U);
  const hipsLocalRest = new Float32Array(U * 3);
  const hipInv0 = hips.matrixWorld.clone().invert();
  const pinned = new Uint8Array(U);
  const isFront = new Float32Array(U);   // cos(theta) in hips frame: +1 front, -1 back

  const lLeg = H.getRawBoneNode("leftUpperLeg"), rLeg = H.getRawBoneNode("rightUpperLeg");
  const upAxis = new T.Vector3(0, 1, 0);
  const leftAxis = (lLeg && rLeg)
    ? lLeg.getWorldPosition(new T.Vector3()).sub(rLeg.getWorldPosition(new T.Vector3()))
    : new T.Vector3(1, 0, 0);
  leftAxis.addScaledVector(upAxis, -leftAxis.dot(upAxis)).normalize();
  const fwdAxis = new T.Vector3().crossVectors(leftAxis, upAxis).normalize();

  for (let u = 0; u < U; u++) {
    const vi = uniqueVerts[u];
    const wx = restWorld[vi * 3], wy = restWorld[vi * 3 + 1], wz = restWorld[vi * 3 + 2];
    px[u] = ox[u] = wx; py[u] = oy[u] = wy; pz[u] = oz[u] = wz;
    const free = smoothstep(waistY, waistY - pinBand, wy);
    if (wy > waistY - 0.015) { pinned[u] = 1; invM[u] = 0; }
    else { invM[u] = clamp(0.25 + 0.75 * free, 0.25, 1.0); }
    v.set(wx, wy, wz).applyMatrix4(hipInv0);
    hipsLocalRest[u * 3] = v.x; hipsLocalRest[u * 3 + 1] = v.y; hipsLocalRest[u * 3 + 2] = v.z;
    const rx = wx - hipsPos.x, rz = wz - hipsPos.z;
    const dFwd = rx * fwdAxis.x + rz * fwdAxis.z;
    const dLeft = rx * leftAxis.x + rz * leftAxis.z;
    const rLen = Math.hypot(dFwd, dLeft);
    isFront[u] = rLen > 1e-4 ? dFwd / rLen : 0;
  }

  // Build stretch edges + opposite-triangle bending edges on welded particles
  const edgeMap = new Map();
  const stretchA = [], stretchB = [], stretchL = [];
  const bendA = [], bendB = [], bendL = [];
  const addEdge = (u0, u1, opp) => {
    if (u0 === u1) return;
    const a = u0 < u1 ? u0 : u1, b = u0 < u1 ? u1 : u0;
    const key = a * U + b;
    if (!edgeMap.has(key)) {
      edgeMap.set(key, opp);
      const dx = px[b] - px[a], dy = py[b] - py[a], dz = pz[b] - pz[a];
      const len = Math.hypot(dx, dy, dz);
      if (len > 1e-4) { stretchA.push(a); stretchB.push(b); stretchL.push(len); }
    } else {
      const o0 = edgeMap.get(key);
      if (o0 >= 0 && opp >= 0 && o0 !== opp) {
        const dx = px[opp] - px[o0], dy = py[opp] - py[o0], dz = pz[opp] - pz[o0];
        const len = Math.hypot(dx, dy, dz);
        if (len > 1e-4) { bendA.push(o0); bendB.push(opp); bendL.push(len); }
      }
    }
  };
  const idx = g.index;
  for (let k = 0; k < idx.count; k += 3) {
    const a0 = pOf[idx.getX(k)], b0 = pOf[idx.getX(k + 1)], c0 = pOf[idx.getX(k + 2)];
    if (a0 < 0 || b0 < 0 || c0 < 0) continue;
    const a = canonOf[a0], b = canonOf[b0], c = canonOf[c0];
    addEdge(a, b, c); addEdge(b, c, a); addEdge(c, a, b);
  }
  const nStretch = stretchA.length, nBend = bendA.length;
  const sA = new Int32Array(stretchA), sB = new Int32Array(stretchB), sL = new Float32Array(stretchL);
  const bA = new Int32Array(bendA), bB = new Int32Array(bendB), bL = new Float32Array(bendL);
  const stretchLambda = new Float32Array(nStretch);
  const bendLambda = new Float32Array(nBend);
  // Pre-collision position snapshot for velocity-neutral damping of constraint pushes
  const preSolveX = new Float32Array(U), preSolveY = new Float32Array(U), preSolveZ = new Float32Array(U);
  // Cached world-space rest positions computed once per substep
  const restX = new Float32Array(U), restY = new Float32Array(U), restZ = new Float32Array(U);

  // Re-weight ONLY cloth vertices to 100% hips bone so writing hips-local positions maps 1:1 to world space
  for (let p = 0; p < N; p++) {
    const vi = clothList[p];
    si.setXYZW(vi, hipIdx, 0, 0, 0);
    sw.setXYZW(vi, 1, 0, 0, 0);
  }
  si.needsUpdate = sw.needsUpdate = true;

  // Use shared full-radius capsules if provided, else measure from body/pants (never coat itself)
  const capList = Array.isArray(capsules) && capsules.length ? capsules : measureFullCapsules(T, vrm, coat);
  const legCaps = capList.filter(c => /UpperLeg|LowerLeg/.test(c.name));

  // Scratch matrices & vectors (zero allocations per frame)
  const mSkin = new T.Matrix4(), mSkinInv = new T.Matrix4();
  const bindInv = coat.skeleton.boneInverses[hipIdx];
  const pTmp = new T.Vector3(), pRest = new T.Vector3();
  const hairV = new T.Vector3(), hairP = new T.Vector3();
  const pushOut = new Float32Array(3);
  let acc = 0;

  function updateCapsules(syncScene = true) {
    if (syncScene) vrm.scene.updateMatrixWorld(true);
    for (let i = 0; i < capList.length; i++) {
      const c = capList[i];
      c.aWorld.copy(c.aLocal).applyMatrix4(c.raw.matrixWorld);
      c.bWorld.copy(c.bLocal).applyMatrix4(c.raw.matrixWorld);
      c.rSq = c.radius * c.radius;
    }
  }

  // Push point (x, y, z) out of capsule c; returns true if penetrated
  function projectOutOfCapsule(c, x, y, z, out, biasOverThigh = 0) {
    const ax = c.aWorld.x, ay = c.aWorld.y, az = c.aWorld.z;
    const abx = c.bWorld.x - ax, aby = c.bWorld.y - ay, abz = c.bWorld.z - az;
    const lenSq = abx * abx + aby * aby + abz * abz;
    const t = lenSq > 1e-12 ? clamp(((x - ax) * abx + (y - ay) * aby + (z - az) * abz) / lenSq, 0, 1) : 0;
    const cx = ax + abx * t, cy = ay + aby * t, cz = az + abz * t;
    let dx = x - cx, dy = y - cy, dz = z - cz;
    const dSq = dx * dx + dy * dy + dz * dz;
    const r = c.radius;
    if (dSq >= (c.rSq || r * r)) return false;
    let d = Math.sqrt(dSq);
    if (d < 1e-6) { dx = 0; dy = 1; dz = 0; d = 1; }
    else { dx /= d; dy /= d; dz /= d; }
    // When sitting with a raised thigh, bias front coat vertices UP over the thigh instead of dropping under it
    if (biasOverThigh > 0 && /UpperLeg/.test(c.name) && Math.abs(aby) < c.len * 0.65) {
      dy += biasOverThigh * 0.85;
      const nl = Math.hypot(dx, dy, dz);
      dx /= nl; dy /= nl; dz /= nl;
    }
    const push = r - d;
    out[0] = dx * push; out[1] = dy * push; out[2] = dz * push;
    return true;
  }

  function reset() {
    vrm.scene.updateMatrixWorld(true);
    for (let u = 0; u < U; u++) {
      pRest.set(hipsLocalRest[u * 3], hipsLocalRest[u * 3 + 1], hipsLocalRest[u * 3 + 2]).applyMatrix4(hips.matrixWorld);
      px[u] = ox[u] = pRest.x;
      py[u] = oy[u] = pRest.y;
      pz[u] = oz[u] = pRest.z;
    }
    stretchLambda.fill(0);
    bendLambda.fill(0);
    acc = 0;
  }

  function solveSubstep(h) {
    if (!(h > 0) || !Number.isFinite(h)) return;
    const h2 = h * h;
    const sAlpha = stretchCompliance / h2;
    const bAlpha = bendCompliance / h2;
    const damp = Math.pow(damping, h / REF_DT);
    const tetherK = Math.min(1, tetherStiffness * h * 6);
    const vCap = Math.min(maxVel * h, maxStep);
    const vCapSq = vCap * vCap;
    const maxStepSq = maxStep * maxStep;

    // Reset Lagrange multipliers every substep to prevent unbounded drift
    stretchLambda.fill(0);
    bendLambda.fill(0);

    // 1. Update pinned & predict free particles with dt-scaled damping, clamped velocity & tether
    for (let u = 0; u < U; u++) {
      pRest.set(hipsLocalRest[u * 3], hipsLocalRest[u * 3 + 1], hipsLocalRest[u * 3 + 2]).applyMatrix4(hips.matrixWorld);
      const rx = restX[u] = pRest.x, ry = restY[u] = pRest.y, rz = restZ[u] = pRest.z;
      if (pinned[u] || !Number.isFinite(px[u]) || !Number.isFinite(py[u]) || !Number.isFinite(pz[u])
          || !Number.isFinite(ox[u]) || !Number.isFinite(oy[u]) || !Number.isFinite(oz[u])) {
        px[u] = ox[u] = preSolveX[u] = rx;
        py[u] = oy[u] = preSolveY[u] = ry;
        pz[u] = oz[u] = preSolveZ[u] = rz;
        continue;
      }
      let vx = (px[u] - ox[u]) * damp;
      let vy = (py[u] - oy[u]) * damp;
      let vz = (pz[u] - oz[u]) * damp;
      const vSq = vx * vx + vy * vy + vz * vz;
      if (vSq > vCapSq) {
        const s = vCap / Math.sqrt(vSq);
        vx *= s; vy *= s; vz *= s;
      }
      ox[u] = px[u]; oy[u] = py[u]; oz[u] = pz[u];
      px[u] += vx;
      py[u] += vy + gravity * h2;
      pz[u] += vz;
      // Clamped rest-shape tether keeps tailored flare without overshoot
      px[u] += (rx - px[u]) * tetherK;
      py[u] += (ry - py[u]) * tetherK;
      pz[u] += (rz - pz[u]) * tetherK;
      // Pre-constraint displacement clamp
      const dx = px[u] - ox[u], dy = py[u] - oy[u], dz = pz[u] - oz[u];
      const dSq = dx * dx + dy * dy + dz * dz;
      if (dSq > maxStepSq) {
        const s = maxStep / Math.sqrt(dSq);
        px[u] = ox[u] + dx * s;
        py[u] = oy[u] + dy * s;
        pz[u] = oz[u] + dz * s;
      }
      preSolveX[u] = px[u]; preSolveY[u] = py[u]; preSolveZ[u] = pz[u];
    }

    // 2. XPBD constraint & collision iterations
    for (let it = 0; it < iterations; it++) {
      // XPBD stretch constraints
      for (let e = 0; e < nStretch; e++) {
        const a = sA[e], b = sB[e], wa = invM[a], wb = invM[b], wSum = wa + wb;
        if (wSum <= 0) continue;
        const dx = px[b] - px[a], dy = py[b] - py[a], dz = pz[b] - pz[a];
        const len = Math.hypot(dx, dy, dz);
        if (len < 1e-6) continue;
        const C = len - sL[e];
        const dLambda = -(C + sAlpha * stretchLambda[e]) / (wSum + sAlpha);
        stretchLambda[e] += dLambda;
        const corr = -dLambda / len;
        if (wa > 0) { px[a] += dx * corr * wa; py[a] += dy * corr * wa; pz[a] += dz * corr * wa; }
        if (wb > 0) { px[b] -= dx * corr * wb; py[b] -= dy * corr * wb; pz[b] -= dz * corr * wb; }
      }
      // XPBD bending constraints
      for (let e = 0; e < nBend; e++) {
        const a = bA[e], b = bB[e], wa = invM[a], wb = invM[b], wSum = wa + wb;
        if (wSum <= 0) continue;
        const dx = px[b] - px[a], dy = py[b] - py[a], dz = pz[b] - pz[a];
        const len = Math.hypot(dx, dy, dz);
        if (len < 1e-6) continue;
        const C = len - bL[e];
        const dLambda = -(C + bAlpha * bendLambda[e]) / (wSum + bAlpha);
        bendLambda[e] += dLambda;
        const corr = -dLambda / len;
        if (wa > 0) { px[a] += dx * corr * wa; py[a] += dy * corr * wa; pz[a] += dz * corr * wa; }
        if (wb > 0) { px[b] -= dx * corr * wb; py[b] -= dy * corr * wb; pz[b] -= dz * corr * wb; }
      }
      // Edge max-stretch hard cap
      for (let e = 0; e < nStretch; e++) {
        const a = sA[e], b = sB[e], wa = invM[a], wb = invM[b], wSum = wa + wb;
        if (wSum <= 0) continue;
        const maxLen = sL[e] * maxStretchRatio;
        const dx = px[b] - px[a], dy = py[b] - py[a], dz = pz[b] - pz[a];
        const len = Math.hypot(dx, dy, dz);
        if (len <= maxLen || len < 1e-6) continue;
        const corr = (len - maxLen) / (len * wSum);
        if (wa > 0) { px[a] += dx * corr * wa; py[a] += dy * corr * wa; pz[a] += dz * corr * wa; }
        if (wb > 0) { px[b] -= dx * corr * wb; py[b] -= dy * corr * wb; pz[b] -= dz * corr * wb; }
      }
      // Anchor LRA clamp relative to hips-attached rest point
      for (let u = 0; u < U; u++) {
        if (pinned[u]) continue;
        const rx = restX[u], ry = restY[u], rz = restZ[u];
        const dx = px[u] - rx, dy = py[u] - ry, dz = pz[u] - rz;
        const maxD = lraSlack;
        const dSq = dx * dx + dy * dy + dz * dz;
        if (dSq > maxD * maxD) {
          const s = maxD / Math.sqrt(dSq);
          px[u] = rx + dx * s;
          py[u] = ry + dy * s;
          pz[u] = rz + dz * s;
        }
      }
      // Vertex vs all full-radius capsules (hips, thighs, shins, forearms, hands)
      for (let u = 0; u < U; u++) {
        if (pinned[u]) continue;
        const bias = isFront[u] > 0.15 ? isFront[u] : 0;
        for (let ci = 0; ci < capList.length; ci++) {
          if (projectOutOfCapsule(capList[ci], px[u], py[u], pz[u], pushOut, bias)) {
            px[u] += pushOut[0]; py[u] += pushOut[1]; pz[u] += pushOut[2];
          }
        }
      }
      // Edge-midpoint vs leg capsules so legs/garter never poke through between coat vertices
      for (let e = 0; e < nStretch; e++) {
        const a = sA[e], b = sB[e];
        if (pinned[a] && pinned[b]) continue;
        const mx = (px[a] + px[b]) * 0.5, my = (py[a] + py[b]) * 0.5, mz = (pz[a] + pz[b]) * 0.5;
        for (let ci = 0; ci < legCaps.length; ci++) {
          if (projectOutOfCapsule(legCaps[ci], mx, my, mz, pushOut, 0.5)) {
            if (!pinned[a]) { px[a] += pushOut[0] * 0.5; py[a] += pushOut[1] * 0.5; pz[a] += pushOut[2] * 0.5; }
            if (!pinned[b]) { px[b] += pushOut[0] * 0.5; py[b] += pushOut[1] * 0.5; pz[b] += pushOut[2] * 0.5; }
          }
        }
      }
    }

    // 2b. Alternating post-collision leg projection + max-stretch passes, ending on a tight stretch clamp
    for (let round = 0; round < 2; round++) {
      if (round > 0) {
        for (let u = 0; u < U; u++) {
          if (pinned[u]) continue;
          const bias = isFront[u] > 0.15 ? isFront[u] : 0;
          for (let ci = 0; ci < legCaps.length; ci++) {
            if (projectOutOfCapsule(legCaps[ci], px[u], py[u], pz[u], pushOut, bias)) {
              px[u] += pushOut[0]; py[u] += pushOut[1]; pz[u] += pushOut[2];
            }
          }
        }
      }
      const maxPasses = round === 1 ? 6 : 4;
      for (let pass = 0; pass < maxPasses; pass++) {
        let adjusted = false;
        for (let e = 0; e < nStretch; e++) {
          const a = sA[e], b = sB[e], wa = invM[a], wb = invM[b], wSum = wa + wb;
          if (wSum <= 0) continue;
          const maxLen = sL[e] * maxStretchRatio;
          const dx = px[b] - px[a], dy = py[b] - py[a], dz = pz[b] - pz[a];
          const len = Math.hypot(dx, dy, dz);
          if (len <= maxLen || len < 1e-6) continue;
          const corr = (len - maxLen) / (len * wSum);
          if (wa > 0) { px[a] += dx * corr * wa; py[a] += dy * corr * wa; pz[a] += dz * corr * wa; }
          if (wb > 0) { px[b] -= dx * corr * wb; py[b] -= dy * corr * wb; pz[b] -= dz * corr * wb; }
          adjusted = true;
        }
        if (!adjusted) break;
      }
    }

    // 3. Post-solve NaN guard, velocity-neutral correction & net displacement cap
    for (let u = 0; u < U; u++) {
      if (pinned[u]) continue;
      if (!Number.isFinite(px[u]) || !Number.isFinite(py[u]) || !Number.isFinite(pz[u])) {
        pRest.set(hipsLocalRest[u * 3], hipsLocalRest[u * 3 + 1], hipsLocalRest[u * 3 + 2]).applyMatrix4(hips.matrixWorld);
        px[u] = ox[u] = pRest.x;
        py[u] = oy[u] = pRest.y;
        pz[u] = oz[u] = pRest.z;
        continue;
      }
      // Shift previous pos by a fraction of constraint correction to absorb bounce energy
      ox[u] += (px[u] - preSolveX[u]) * 0.5;
      oy[u] += (py[u] - preSolveY[u]) * 0.5;
      oz[u] += (pz[u] - preSolveZ[u]) * 0.5;
      const dx = px[u] - ox[u], dy = py[u] - oy[u], dz = pz[u] - oz[u];
      const dSq = dx * dx + dy * dy + dz * dz;
      if (dSq > maxStepSq) {
        const s = maxStep / Math.sqrt(dSq);
        ox[u] = px[u] - dx * s;
        oy[u] = py[u] - dy * s;
        oz[u] = pz[u] - dz * s;
      }
    }
  }

  function writeBack() {
    // Exact inverse of the GPU skinning transform for hips bone:
    // worldPos = matrixWorld * bindMatrixInv * (hips.matrixWorld * bindInv * mesh.bindMatrix) * posAttr
    mSkin.copy(hips.matrixWorld).multiply(bindInv).multiply(coat.bindMatrix);
    mSkinInv.copy(mSkin).invert();
    for (let p = 0; p < N; p++) {
      const vi = clothList[p], u = canonOf[p];
      pTmp.set(px[u], py[u], pz[u]).applyMatrix4(mSkinInv);
      pos.setXYZ(vi, pTmp.x, pTmp.y, pTmp.z);
    }
    pos.needsUpdate = true;
    g.computeVertexNormals();
    if (g.attributes.normal) g.attributes.normal.needsUpdate = true;
  }

  // Fixed-timestep wrapper for standalone use; physics.js calls updateCapsules/solveSubstep/writeBack directly
  function step(dt) {
    const d = clamp(Number(dt) || 0, 0, maxDt);
    if (d <= 0) return 0;
    acc += d;
    let count = 0;
    while (acc >= substep - 1e-7 && count < maxSubsteps) {
      acc = Math.max(0, acc - substep);
      updateCapsules();
      solveSubstep(substep);
      count++;
    }
    if (count === maxSubsteps && acc > substep) acc = substep;
    if (count > 0) writeBack();
    return count;
  }

  function settle(seconds = 0.6, doReset = true) {
    if (doReset) reset();
    updateCapsules();
    const steps = Math.max(1, Math.round(seconds / substep));
    for (let s = 0; s < steps; s++) solveSubstep(substep);
    writeBack();
    return steps;
  }

  // Velocity-neutral hair-vs-coat separation: shifts both _currentTail and _prevTail by the same world delta
  function pushHair() {
    const sb = vrm.springBoneManager;
    if (!sb) return 0;
    let pushed = 0;
    const hipsW = hips.getWorldPosition(pTmp);
    const minY = hipsW.y - 0.55, maxY = hipsW.y + 0.05;
    for (const j of sb.joints) {
      if (!/Hair/.test(j.bone.name)) continue;
      hairV.copy(j._currentTail);
      if (j.center) hairV.applyMatrix4(j.center.matrixWorld);
      if (hairV.y < minY || hairV.y > maxY) continue;
      let bestU = -1, bestD2 = 0.06 * 0.06;
      for (let u = 0; u < U; u++) {
        const dy = py[u] - hairV.y;
        if (Math.abs(dy) > 0.05) continue;
        const dx = px[u] - hairV.x, dz = pz[u] - hairV.z;
        const d2 = dx * dx + dy * dy + dz * dz;
        if (d2 < bestD2) { bestD2 = d2; bestU = u; }
      }
      if (bestU < 0) continue;
      const chx = px[bestU] - hipsW.x, chz = pz[bestU] - hipsW.z;
      const cr = Math.hypot(chx, chz);
      const hhx = hairV.x - hipsW.x, hhz = hairV.z - hipsW.z;
      const hr = Math.hypot(hhx, hhz);
      if (hr < cr + hairClearance && hr > 1e-4) {
        const scale = (cr + hairClearance) / hr;
        const dtx = hhx * (scale - 1);
        const dtz = hhz * (scale - 1);
        hairV.x += dtx;
        hairV.z += dtz;
        hairP.copy(j._prevTail);
        if (j.center) {
          hairP.applyMatrix4(j.center.matrixWorld);
          hairP.x += dtx;
          hairP.z += dtz;
          const toCenter = j._getMatrixWorldToCenter();
          hairV.applyMatrix4(toCenter);
          hairP.applyMatrix4(toCenter);
        } else {
          hairP.x += dtx;
          hairP.z += dtz;
        }
        j._currentTail.copy(hairV);
        j._prevTail.copy(hairP);
        pushed++;
      }
    }
    return pushed;
  }

  // Diagnostic: counts how many non-pinned cloth vertices currently sit inside any leg capsule
  function countLegPenetrations() {
    updateCapsules();
    let count = 0;
    for (let u = 0; u < U; u++) {
      if (pinned[u]) continue;
      for (let ci = 0; ci < legCaps.length; ci++) {
        if (projectOutOfCapsule(legCaps[ci], px[u], py[u], pz[u], pushOut, 0)) { count++; break; }
      }
    }
    return count;
  }

  function maxStretchRatioDiag() {
    let maxR = 1.0;
    for (let e = 0; e < nStretch; e++) {
      const rest = sL[e];
      if (rest <= 1e-6) continue;
      const a = sA[e], b = sB[e];
      const len = Math.hypot(px[b] - px[a], py[b] - py[a], pz[b] - pz[a]);
      const r = len / rest;
      if (r > maxR) maxR = r;
    }
    return maxR;
  }

  function hasNaN() {
    for (let u = 0; u < U; u++) {
      if (!Number.isFinite(px[u]) || !Number.isFinite(py[u]) || !Number.isFinite(pz[u])
          || !Number.isFinite(ox[u]) || !Number.isFinite(oy[u]) || !Number.isFinite(oz[u])) {
        return true;
      }
    }
    return false;
  }

  return {
    vertexCount: N,
    particleCount: U,
    stretchCount: nStretch,
    bendCount: nBend,
    capsuleCount: capList.length,
    capsules: capList,
    updateCapsules,
    solveSubstep,
    writeBack,
    step,
    settle,
    reset,
    pushHair,
    countLegPenetrations,
    maxStretchRatio: maxStretchRatioDiag,
    hasNaN,
  };
}
