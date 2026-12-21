// Her body clips (docs/coco-movement-plan.md): Mixamo FBX files in the git-ignored ui/avatar/anims/ (Mixamo's terms
// forbid sharing them), retargeted onto her VRM bones at page load. avatar.js plays them.
//
// Role from the file name: a "role - " or "role_" prefix ("talk - Explaining.fbx"), else a word in Mixamo's name
// ("Breathing Idle.fbx" is an idle). fidget: a one-off move while idle.

export const ROLES = ["idle", "fidget", "talk", "think", "listen", "walk", "point", "sit", "lean", "react", "pose", "drag"];
// Most specific first: "Sitting Idle" sits, "Thoughtful Head Nod" thinks
const WORDS = [["sit", /\bsit/], ["walk", /walk/], ["point", /point/], ["think", /think|ponder|thoughtful/],
               ["talk", /talk|explain|argu|convers/], ["listen", /listen|nod|acknowledg/],
               ["idle", /idle|weight shift|bored|breathing/]];

export function roleOf(url) {
  const name = decodeURIComponent(String(url).split("/").pop()).replace(/\.(fbx|vrma)$/i, "").toLowerCase();
  const prefix = name.match(/^([a-z]+)(?:\s+-\s+|_)/);
  if (prefix) return ROLES.includes(prefix[1]) ? prefix[1] : null;   // A prefix wins, even over "Idle" in the name
  for (const [role, re] of WORDS) if (re.test(name)) return role;
  return null;
}

// Mixamo bone -> VRM bone (as in three-vrm's Mixamo example)
const RIG = {
  mixamorigHips: "hips", mixamorigSpine: "spine", mixamorigSpine1: "chest", mixamorigSpine2: "upperChest",
  mixamorigNeck: "neck", mixamorigHead: "head",
  mixamorigLeftShoulder: "leftShoulder", mixamorigLeftArm: "leftUpperArm", mixamorigLeftForeArm: "leftLowerArm",
  mixamorigLeftHand: "leftHand",
  mixamorigLeftHandThumb1: "leftThumbMetacarpal", mixamorigLeftHandThumb2: "leftThumbProximal",
  mixamorigLeftHandThumb3: "leftThumbDistal",
  mixamorigLeftHandIndex1: "leftIndexProximal", mixamorigLeftHandIndex2: "leftIndexIntermediate",
  mixamorigLeftHandIndex3: "leftIndexDistal",
  mixamorigLeftHandMiddle1: "leftMiddleProximal", mixamorigLeftHandMiddle2: "leftMiddleIntermediate",
  mixamorigLeftHandMiddle3: "leftMiddleDistal",
  mixamorigLeftHandRing1: "leftRingProximal", mixamorigLeftHandRing2: "leftRingIntermediate",
  mixamorigLeftHandRing3: "leftRingDistal",
  mixamorigLeftHandPinky1: "leftLittleProximal", mixamorigLeftHandPinky2: "leftLittleIntermediate",
  mixamorigLeftHandPinky3: "leftLittleDistal",
  mixamorigRightShoulder: "rightShoulder", mixamorigRightArm: "rightUpperArm", mixamorigRightForeArm: "rightLowerArm",
  mixamorigRightHand: "rightHand",
  mixamorigRightHandThumb1: "rightThumbMetacarpal", mixamorigRightHandThumb2: "rightThumbProximal",
  mixamorigRightHandThumb3: "rightThumbDistal",
  mixamorigRightHandIndex1: "rightIndexProximal", mixamorigRightHandIndex2: "rightIndexIntermediate",
  mixamorigRightHandIndex3: "rightIndexDistal",
  mixamorigRightHandMiddle1: "rightMiddleProximal", mixamorigRightHandMiddle2: "rightMiddleIntermediate",
  mixamorigRightHandMiddle3: "rightMiddleDistal",
  mixamorigRightHandRing1: "rightRingProximal", mixamorigRightHandRing2: "rightRingIntermediate",
  mixamorigRightHandRing3: "rightRingDistal",
  mixamorigRightHandPinky1: "rightLittleProximal", mixamorigRightHandPinky2: "rightLittleIntermediate",
  mixamorigRightHandPinky3: "rightLittleDistal",
  mixamorigLeftUpLeg: "leftUpperLeg", mixamorigLeftLeg: "leftLowerLeg", mixamorigLeftFoot: "leftFoot",
  mixamorigLeftToeBase: "leftToes",
  mixamorigRightUpLeg: "rightUpperLeg", mixamorigRightLeg: "rightLowerLeg", mixamorigRightFoot: "rightFoot",
  mixamorigRightToeBase: "rightToes",
};

// Dropped from upperBody clips, so a layered gesture never moves her feet or height
const LOWER = new Set(["hips", "leftUpperLeg", "rightUpperLeg", "leftLowerLeg", "rightLowerLeg", "leftFoot", "rightFoot",
                       "leftToes", "rightToes"]);

// Mixamo's mannequin is slimmer than her flared coat, so hanging hands sank into it. Upper arms are rolled out this
// much about the forward axis, baked into keys so held clips can't stack it. 5 deg clears the coat; 7 read as an
// A-pose. Stopgap: drop it once the coat's flare is narrowed in VRoid.
const ARM_OUT = 5 * Math.PI / 180;
const ARM_SIDE = { leftUpperArm: 1, rightUpperArm: -1 };

// A Mixamo FBX retargeted to this VRM: rotations re-expressed against her rest pose, hip motion scaled to her height.
// VRM 0.x faces -z (rotateVRM0), so x and z flip. upperBody: spine, head and arms only; whole-body gestures blended
// over an idle slid her feet up to 35 cm. inPlace: no horizontal root motion.
export async function loadMixamoClip(T, url, vrm, { upperBody = false, inPlace = false } = {}) {
  const asset = await new T.FBXLoader().loadAsync(url);
  return retargetMixamo(T, asset, vrm, decodeURIComponent(url.split("/").pop()), { upperBody, inPlace });
}

// asset: FBXLoader output (bones, plus the clip in .animations)
export function retargetMixamo(T, asset, vrm, name, { upperBody = false, inPlace = false } = {}) {
  const clip = T.AnimationClip.findByName(asset.animations, "mixamo.com") || asset.animations[0];
  if (!clip) throw new Error(`no animation in ${name}`);
  const restInverse = new T.Quaternion(), parentRest = new T.Quaternion(), q = new T.Quaternion(), v = new T.Vector3();
  const vrm0 = vrm.meta && vrm.meta.metaVersion === "0";
  // Hip translation only from Y-up files (Mixamo's, in cm); any other axis would fling her, so those get rotations only
  const hipsNode = asset.getObjectByName("mixamorigHips");
  const rest = hipsNode ? hipsNode.position : null;
  const upright = !!rest && rest.y > 0 && rest.y >= 0.9 * rest.length();
  const hipsBone = vrm.humanoid.getNormalizedBoneNode("hips");   // A model without hips: rotations only
  const vrmHips = hipsBone ? hipsBone.getWorldPosition(v).y - vrm.scene.getWorldPosition(v).y : 0;
  const scale = upright && hipsBone ? Math.abs(vrmHips) / rest.y : 0;
  const tracks = [], out = new T.Quaternion(), forward = new T.Vector3(0, 0, 1);
  for (const track of clip.tracks) {
    const [rigName, property] = track.name.split(".");
    const boneName = RIG[rigName];
    const node = vrm.humanoid.getNormalizedBoneNode(boneName);
    const rig = asset.getObjectByName(rigName);
    if (!node || !rig || (upperBody && LOWER.has(boneName))) continue;
    rig.getWorldQuaternion(restInverse).invert();
    rig.parent.getWorldQuaternion(parentRest);
    if (track instanceof T.QuaternionKeyframeTrack) {
      const values = track.values.slice();
      const side = ARM_SIDE[boneName];   // Her left is +x; outward is +z for it
      if (side) out.setFromAxisAngle(forward, side * ARM_OUT);
      for (let i = 0; i < values.length; i += 4) {
        q.fromArray(values, i).premultiply(parentRest).multiply(restInverse);
        if (side) q.premultiply(out);
        q.toArray(values, i);
      }
      tracks.push(new T.QuaternionKeyframeTrack(`${node.name}.${property}`, track.times,
                                                vrm0 ? values.map((x, i) => (i % 2 === 0 ? -x : x)) : values));
    } else if (upright && track instanceof T.VectorKeyframeTrack && boneName === "hips" && property === "position") {
      // inPlace zeroes x/z root motion but keeps the vertical bob (y)
      tracks.push(new T.VectorKeyframeTrack(`${node.name}.${property}`, track.times,
                                            track.values.map((x, i) => {
                                              if (inPlace && i % 3 !== 1) return 0;
                                              return (vrm0 && i % 3 !== 1 ? -x : x) * scale;
                                            })));
    }
  }
  splitTwist(T, vrm, tracks);
  return new T.AnimationClip(name, clip.duration, tracks);
}

// Mixamo rolls the palm at the hand alone; with no twist bones the wrist pinched flat at 80-130 deg. Half of each
// hand's roll about the forearm axis moves to the forearm. The hand's final pose and the elbow bend are unchanged.
function splitTwist(T, vrm, tracks) {
  const q = new T.Quaternion(), prev = new T.Quaternion(), half = new T.Quaternion(), f = new T.Quaternion();
  for (const side of ["left", "right"]) {
    const fore = vrm.humanoid.getNormalizedBoneNode(side + "LowerArm"), hand = vrm.humanoid.getNormalizedBoneNode(side + "Hand");
    const h = fore && hand ? tracks.findIndex(t => t.name === `${hand.name}.quaternion`) : -1;
    if (h < 0 || !hand.position.lengthSq()) continue;   // No forearm length, no axis to turn about
    // Forearm axis; same in forearm and hand frames since normalized bones rest unrotated
    const axis = hand.position.clone().normalize();
    const fi = tracks.findIndex(t => t.name === `${fore.name}.quaternion`);
    const handAt = tracks[h].createInterpolant(), forearmAt = fi >= 0 ? tracks[fi].createInterpolant() : null;
    // Union of both tracks' keys
    const times = Float32Array.from(new Set([...tracks[h].times, ...(fi >= 0 ? tracks[fi].times : [])])).sort();
    const hv = new Float32Array(times.length * 4), fv = new Float32Array(times.length * 4);
    let last = 0;
    for (let i = 0; i < times.length; i++) {
      q.fromArray(handAt.evaluate(times[i]));
      // Keep quaternions in one hemisphere and unwrap the angle, so a roll past 180 deg carries on instead of snapping back
      if (i === 0 ? q.w < 0 : q.dot(prev) < 0) q.set(-q.x, -q.y, -q.z, -q.w);
      prev.copy(q);
      let a = Math.atan2(q.x * axis.x + q.y * axis.y + q.z * axis.z, q.w);   // Half its turn about the axis
      if (i) { while (a - last > Math.PI) a -= 2 * Math.PI; while (a - last < -Math.PI) a += 2 * Math.PI; }
      last = a;
      half.setFromAxisAngle(axis, a);
      (forearmAt ? f.fromArray(forearmAt.evaluate(times[i])) : f.identity()).multiply(half).toArray(fv, 4 * i);
      q.premultiply(half.invert()).toArray(hv, 4 * i);
    }
    tracks[h] = new T.QuaternionKeyframeTrack(tracks[h].name, times, hv);
    const forearm = new T.QuaternionKeyframeTrack(`${fore.name}.quaternion`, times, fv);
    if (fi >= 0) tracks[fi] = forearm; else tracks.push(forearm);
  }
}

// Clips grouped by role (filtered to roles, if given). A failed load is logged and skipped so a bad file never blocks
// her. upper / inPlace: roles loaded with those options.
export async function loadClips(T, urls, vrm, roles = null, upper = [], inPlace = []) {
  const byRole = {};
  await Promise.all((urls || []).map(async url => {
    const role = roleOf(url);
    if (!role || (roles && !roles.includes(role))) return;
    try {
      const clip = await loadMixamoClip(T, url, vrm, { upperBody: upper.includes(role), inPlace: inPlace.includes(role) });
      (byRole[role] = byRole[role] || []).push(clip);
    } catch (e) { console.error("animation", url, e); }
  }));
  return byRole;
}
