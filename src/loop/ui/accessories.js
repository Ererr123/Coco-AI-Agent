// Her one earring and her tattoo, from how she described herself. They're
// built here from simple shapes and hung on her bones, so they move with her. Everything is placed from her
// model's own surfaces (eyes, ears, wrist), measured once in her rest pose, so a remade model still fits.
// She wears no glasses.
//   ear         a single small silver ring through her left lobe
//   tattoo      a small faded half crescent moon on the inside of her left wrist
// Returns { parts, update(dt) }, or null for a model without the bones it needs.
export function addAccessories(T, vrm) {
  const raw = n => vrm.humanoid.getRawBoneNode(n);
  const head = raw("head");
  if (!head) return null;   // Not a person-shaped model: she just goes without
  vrm.scene.updateMatrixWorld(true);
  const V = (x = 0, y = 0, z = 0) => new T.Vector3(x, y, z);
  const at = bone => bone.getWorldPosition(V());

  // ---------- measure her ----------
  const eyes = { L: new T.Box3(), R: new T.Box3() };
  const skin = [];   // Skin points
  const lowArm = raw("leftLowerArm"), hand = raw("leftHand");
  const wrist = hand ? at(hand) : null;
  scan(T, vrm, (v, mat, push) => {
    if (/EyeWhite/i.test(mat)) (v.x > 0 ? eyes.L : eyes.R).expandByPoint(v);
    if (/SKIN/i.test(mat)) skin.push(v.clone());
    if (wrist && /CLOTH/i.test(mat)) push(sleeveUp(v, wrist));
  });
  const eyeL = eyes.L.isEmpty() ? at(raw("leftEye") || head).add(V(0.022)) : eyes.L.getCenter(V());
  const eyeR = eyes.R.isEmpty() ? at(raw("rightEye") || head).add(V(-0.022)) : eyes.R.getCenter(V());
  const E = eyeL.clone().add(eyeR).multiplyScalar(0.5);
  const s = eyeL.distanceTo(eyeR) / 0.078;   // 1 for her model; sizes follow a bigger or smaller face
  const metal = new T.MeshStandardMaterial({ color: 0xc2c6cc, metalness: 0.6, roughness: 0.25 });   // Silver
  const parts = [], swings = [];
  const hang = (bone, obj) => { obj.updateMatrixWorld(true); bone.attach(obj); parts.push(obj); return obj; };
  const mesh = (geo, mat = metal) => new T.Mesh(geo, mat);
  const ring = (R, r, mat = metal) => mesh(new T.TorusGeometry(R * s, r * s, 6, 24), mat);
  const place = (obj, x, y, z, rx = 0, ry = 0, rz = 0) => { obj.position.set(x * s, y * s, z * s); obj.rotation.set(rx, ry, rz); return obj; };
  // A pendant: a pivot at the chain (world point p) with its shape hanging below; it lags behind her moves
  const pendant = (bone, p, build, { free = 0 } = {}) => {
    const pivot = new T.Group();
    pivot.position.copy(p);
    build(pivot);
    hang(bone, pivot);
    swings.push({ pivot, rest: pivot.quaternion.clone(), world: pivot.getWorldQuaternion(new T.Quaternion()),
                  hangs: pivot.getWorldQuaternion(new T.Quaternion()), free });
    return pivot;
  };

  // ---------- her left ear: one small silver ring through the lobe ----------
  {
    const ear = earOf(skin, E, 1, s);
    pendant(head, V(ear.x + 0.002 * s, ear.y - 0.002 * s, ear.z + 0.002 * s), p => {
      const r = ring(0.0055, 0.0008); r.rotation.y = Math.PI / 2; p.add(place(r, 0, -0.005, 0));
    }, { free: 0.6 });
  }

  // ---------- her left wrist: a small faded half crescent moon on the inside ----------
  if (wrist && lowArm) {
    const dir = wrist.clone().sub(at(lowArm)).normalize();
    const back = 0.03 * s, centre = wrist.clone().addScaledVector(dir, -back);
    const r = armRadius(skin, centre, dir, s);
    // Rest pose: arms out to the sides, palms down, so the inside of the wrist faces down and a little forward
    const inward = V(0, -1, 0.35).addScaledVector(dir, -V(0, -1, 0.35).dot(dir)).normalize();
    const tattoo = mesh(new T.ExtrudeGeometry(crescent(T, 0.0075 * s), { depth: 0.0001 * s, bevelEnabled: false }),
                        new T.MeshBasicMaterial({ color: 0x262c3a, transparent: true, opacity: 0.5, depthWrite: false }));
    tattoo.position.copy(centre).addScaledVector(inward, r + 0.0006 * s);
    tattoo.quaternion.setFromRotationMatrix(new T.Matrix4().makeBasis(dir, inward.clone().cross(dir), inward));
    hang(lowArm, tattoo);
  }

  // Pendants lag a little behind her moves; earrings mostly hang straight down
  const q = new T.Quaternion(), parentQ = new T.Quaternion(), want = new T.Quaternion();
  function update(dt) {
    const k = 1 - Math.exp(-dt * 9);
    for (const w of swings) {
      w.pivot.parent.getWorldQuaternion(parentQ);
      want.copy(parentQ).multiply(w.rest);
      if (w.free) want.slerp(w.hangs, w.free);
      w.world.slerp(want, k);
      w.pivot.quaternion.copy(q.copy(parentQ).invert().multiply(w.world));
    }
  }
  return { parts, update, size: { s, wrist: wrist && wrist.clone() } };   // size: for checks
}

// Calls fn(point, material name, push) for every vertex of every mesh in her rest pose, once per vertex.
// push(newPoint) moves that vertex (used to push her sleeves up).
function scan(T, vrm, fn) {
  const v = new T.Vector3();
  vrm.scene.traverse(o => {
    const geo = o.isMesh && o.geometry, pos = geo && geo.attributes.position;
    if (!pos) return;
    const mats = [].concat(o.material), idx = geo.index, seen = new Set();
    const groups = geo.groups.length ? geo.groups : [{ start: 0, count: idx ? idx.count : pos.count, materialIndex: 0 }];
    let moved = false;
    for (const g of groups) {
      const name = (mats[g.materialIndex] && mats[g.materialIndex].name) || "";
      if (/Outline/i.test(name)) continue;
      for (let i = g.start; i < g.start + g.count; i++) {
        const k = idx ? idx.getX(i) : i;
        if (seen.has(k)) continue;
        seen.add(k);
        v.fromBufferAttribute(pos, k);
        o.localToWorld(v);
        fn(v, name, p => { if (!p) return; const l = o.worldToLocal(p.clone()); pos.setXYZ(k, l.x, l.y, l.z); moved = true; });
      }
    }
    if (moved) { pos.needsUpdate = true; geo.computeBoundingSphere(); }
  });
}

// Her coat sleeves pushed up her forearms, bunched, so the wrists show. Rest pose: arms straight out sideways.
function sleeveUp(v, wrist) {
  const ax = Math.abs(wrist.x), start = ax - 0.07, x = Math.abs(v.x);
  if (x <= start || Math.abs(v.y - wrist.y) > 0.12 || Math.abs(v.z - wrist.z) > 0.12) return null;
  const k = 0.4;   // How much of the sleeve's last 7 cm is left: it ends about 2.5 cm up from her wrist. VRoid
                   // drops the skin under clothes, so pushing it further would show a hole, not her arm
  const p = v.clone();
  p.x = Math.sign(v.x) * (start + (x - start) * k);
  const bunch = 1 + 0.12 * Math.min(1, (x - start) / 0.1);   // A bit wider where it's bunched up
  p.y = wrist.y + (v.y - wrist.y) * bunch;
  p.z = wrist.z + (v.z - wrist.z) * bunch;
  return p;
}

// Where her ear is (its outer edge, middle) on one side; a fallback for models without one.
function earOf(skin, E, side, s) {
  const pts = skin.filter(p => side * (p.x - E.x) > 0.06 * s && p.y < E.y + 0.03 * s && p.y > E.y - 0.08 * s && p.z < E.z + 0.02 * s);
  if (!pts.length) return { x: E.x + side * 0.09 * s, y: E.y - 0.025 * s, z: E.z - 0.03 * s };
  const out = Math.max(...pts.map(p => side * (p.x - E.x)));
  const edge = pts.filter(p => side * (p.x - E.x) > out - 0.008 * s);
  const mid = k => edge.reduce((a, p) => a + p[k], 0) / edge.length;
  return { x: E.x + side * out, y: Math.min(...edge.map(p => p.y)) + 0.012 * s, z: mid("z") };
}

// How thick her arm is at a point on it: the furthest skin in a thin slice across the arm there.
function armRadius(skin, centre, dir, s) {
  let r = 0;
  for (const p of skin) {
    const d = p.clone().sub(centre), along = d.dot(dir);
    if (Math.abs(along) < 0.005 * s) {
      const rad = d.addScaledVector(dir, -along).length();
      if (rad < 0.05 * s) r = Math.max(r, rad);
    }
  }
  return r || 0.025 * s;
}

// The tattoo's outline: a half crescent moon of radius R, flat, in the x-y plane.
function crescent(T, R) {
  const shape = new T.Shape(), n = 24;
  for (let i = 0; i <= n; i++) {                       // The outer edge: half a circle, round on the left
    const a = Math.PI * (0.5 + i / n);
    i ? shape.lineTo(Math.cos(a) * R, Math.sin(a) * R) : shape.moveTo(Math.cos(a) * R, Math.sin(a) * R);
  }
  for (let i = 1; i < n; i++) {                        // Bitten out by a second, offset circle
    const a = Math.PI * (1.5 - i / n);
    shape.lineTo(R * 0.35 + Math.cos(a) * R * 0.8, Math.sin(a) * R);
  }
  return shape;
}
