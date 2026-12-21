// Her body animation clips (docs/coco-movement-plan.md, stage 1): Mixamo FBX files the user downloads into the
// git-ignored ui/avatar/anims/ folder (Mixamo's terms don't allow sharing the raw files, so they never go in
// the repo). Each clip is moved onto her VRM bones when the page loads; avatar.js plays them.
//
// A clip's role comes from its file name: a "role - " or "role_" prefix if there is one ("talk - Explaining.fbx"),
// else a word in Mixamo's own name ("Breathing Idle.fbx" is an idle). fidget: a one-off move while idle. pose
// (one-frame poses), lean and drag (dangling, falling, landing) are kept for later stages.

export const ROLES = ["idle", "fidget", "talk", "think", "listen", "walk", "point", "sit", "lean", "react", "pose", "drag"];
// Most specific first: "Sitting Idle" sits, "Thoughtful Head Nod" thinks
const WORDS = [["sit", /\bsit/], ["walk", /walk/], ["point", /point/], ["think", /think|ponder|thoughtful/],
               ["talk", /talk|explain|argu|convers/], ["listen", /listen|nod|acknowledg/],
               ["idle", /idle|weight shift|bored|breathing/]];

export function roleOf(url) {
  const name = decodeURIComponent(String(url).split("/").pop()).replace(/\.(fbx|vrma)$/i, "").toLowerCase();
  const prefix = name.match(/^([a-z]+)(?:\s+-\s+|_)/);
  if (prefix) return ROLES.includes(prefix[1]) ? prefix[1] : null;   // Labelled: the label wins, even over "Idle" in the name
  for (const [role, re] of WORDS) if (re.test(name)) return role;
  return null;   // Not used until it's named for a role
}

// Mixamo's bone names to VRM's (the mapping three-vrm's own Mixamo example uses)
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

// Her hips and legs: left out of a clip laid over another (upperBody), so a gesture never moves her feet or her height
const LOWER = new Set(["hips", "leftUpperLeg", "rightUpperLeg", "leftLowerLeg", "rightLowerLeg", "leftFoot", "rightFoot",
                       "leftToes", "rightToes"]);

// Mixamo's mannequin is slim; her coat flares at the hips, so hanging hands ended up inside it. Every clip holds her
// upper arms this much further out (about the body's forward axis, so in front view). Baked into the keyframes, so a
// held clip can't stack it up. 5 degrees clears the coat in her calm idles; 7 looked like a stiff A-pose. A stopgap
// for this coat: lower it or drop it once the coat's flare is narrowed in VRoid.
const ARM_OUT = 5 * Math.PI / 180;

// A Mixamo FBX as a clip for this VRM: each bone's motion re-expressed against her rest pose, the hips' movement
// scaled to her height. VRM 0.x models face the other way (rotateVRM0), so their x and z flip.
// upperBody: only her spine, head and arms. Every Mixamo clip stands in its own stance at its own height, so a
// whole-body gesture blended over her idle slid her feet up to 35 cm and dropped her hips up to 6 cm as it came in.
export async function loadMixamoClip(T, url, vrm, { upperBody = false, inPlace = false } = {}) {
  const asset = await new T.FBXLoader().loadAsync(url);
  return retargetMixamo(T, asset, vrm, decodeURIComponent(url.split("/").pop()), { upperBody, inPlace });
}

// asset: what FBXLoader made of a Mixamo file (its bones, and its clip in .animations)
export function retargetMixamo(T, asset, vrm, name, { upperBody = false, inPlace = false } = {}) {
  const clip = T.AnimationClip.findByName(asset.animations, "mixamo.com") || asset.animations[0];
  if (!clip) throw new Error(`no animation in ${name}`);
  const restInverse = new T.Quaternion(), parentRest = new T.Quaternion(), q = new T.Quaternion(), v = new T.Vector3();
  const vrm0 = vrm.meta && vrm.meta.metaVersion === "0";
  // The hips' movement is copied only from an upright file (Mixamo's are Y-up, in centimetres): from one stored
  // another way round it would throw her across the room, so there only the rotations are used
  const hipsNode = asset.getObjectByName("mixamorigHips");
  const rest = hipsNode ? hipsNode.position : null;
  const upright = !!rest && rest.y > 0 && rest.y >= 0.9 * rest.length();
  const hipsBone = vrm.humanoid.getNormalizedBoneNode("hips");   // A model without hips: rotations only
  const vrmHips = hipsBone ? hipsBone.getWorldPosition(v).y - vrm.scene.getWorldPosition(v).y : 0;
  const scale = upright && hipsBone ? Math.abs(vrmHips) / rest.y : 0;
  const tracks = [], out = new T.Quaternion(), forward = new T.Vector3(0, 0, 1);
  for (const track of clip.tracks) {
    const [rigName, property] = track.name.split(".");
    const node = vrm.humanoid.getNormalizedBoneNode(RIG[rigName]);
    const rig = asset.getObjectByName(rigName);
    if (!node || !rig || (upperBody && LOWER.has(RIG[rigName]))) continue;
    rig.getWorldQuaternion(restInverse).invert();
    rig.parent.getWorldQuaternion(parentRest);
    if (track instanceof T.QuaternionKeyframeTrack) {
      const values = track.values.slice();
      const side = { leftUpperArm: 1, rightUpperArm: -1 }[RIG[rigName]];   // Her left is +x; outward is +z for it
      if (side) out.setFromAxisAngle(forward, side * ARM_OUT);
      for (let i = 0; i < values.length; i += 4) {
        q.fromArray(values, i).premultiply(parentRest).multiply(restInverse);
        if (side) q.premultiply(out);
        q.toArray(values, i);
      }
      tracks.push(new T.QuaternionKeyframeTrack(`${node.name}.${property}`, track.times,
                                                vrm0 ? values.map((x, i) => (i % 2 === 0 ? -x : x)) : values));
    } else if (upright && track instanceof T.VectorKeyframeTrack && RIG[rigName] === "hips" && property === "position") {
      // Zero horizontal root motion (x, z) for inPlace clips (e.g. walk loops) while keeping vertical bob (y)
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

// Mixamo turns the palm up or down at the hand alone. Her model has no twist bones, so all of that turn landed where
// the glove meets the sleeve: at 80 to 130 degrees the wrist pinched flat. Half of each hand's turn about her forearm
// moves to the forearm. The hand ends exactly where it was, facing the same way (fingers included), and the forearm
// points where it did, so the elbow bend doesn't change: the forearm only rolls about its own length.
function splitTwist(T, vrm, tracks) {
  const q = new T.Quaternion(), prev = new T.Quaternion(), half = new T.Quaternion(), f = new T.Quaternion();
  for (const side of ["left", "right"]) {
    const fore = vrm.humanoid.getNormalizedBoneNode(side + "LowerArm"), hand = vrm.humanoid.getNormalizedBoneNode(side + "Hand");
    const h = fore && hand ? tracks.findIndex(t => t.name === `${hand.name}.quaternion`) : -1;
    if (h < 0 || !hand.position.lengthSq()) continue;   // No forearm length, no axis to turn about
    // Along her forearm, in its own frame and the hand's (normalized bones rest unrotated)
    const axis = hand.position.clone().normalize();
    const fi = tracks.findIndex(t => t.name === `${fore.name}.quaternion`);
    const handAt = tracks[h].createInterpolant(), forearmAt = fi >= 0 ? tracks[fi].createInterpolant() : null;
    // Every key of either track, so a forearm key the hand doesn't have isn't lost
    const times = Float32Array.from(new Set([...tracks[h].times, ...(fi >= 0 ? tracks[fi].times : [])])).sort();
    const hv = new Float32Array(times.length * 4), fv = new Float32Array(times.length * 4);
    let last = 0;
    for (let i = 0; i < times.length; i++) {
      q.fromArray(handAt.evaluate(times[i]));
      // The shorter way round at the first key, then each key on the same side as the last, and the angle unwrapped:
      // a turn passing 180 degrees carries on instead of snapping back the other way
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

// Every clip in urls that has a role (of roles, if given), grouped by role. One that fails to load is skipped
// (and logged), so a bad download never stops her drawing. upper: roles laid over another clip, loaded upper body only.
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
