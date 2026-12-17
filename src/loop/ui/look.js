// Her look on screen (docs/vroid-guide.md): what VRoid Studio can't set, done when she loads.
//   shading   darker, cooler shadows with a hard edge, ink outlines, a faint cool rim: closer to a drawing
//   lights    a near-white key light in front, above on her right, and a soft fill: her VRoid colours as they are
//   faces     smirk, grin, think, curious: made from the model's own face shapes (VRoid's "relaxed" is too sweet)
// Nothing here changes the model file; a model without VRoid's face shapes keeps its own expressions.

const COOL_SHADE = [0.2, 0.22, 0.34];   // Shadows lean a touch blue-violet, like a drawing's
const INK = [0.035, 0.035, 0.06];       // Outline colour: near black, a little blue

export function applyLook(T, vrm) {
  const cool = new T.Color(...COOL_SHADE);
  vrm.scene.traverse(o => {
    for (const m of [].concat(o.material || [])) {
      if (!("shadingToonyFactor" in m)) continue;   // MToon only
      m.shadingToonyFactor = 0.97;                   // A drawn shadow edge, not a soft gradient
      m.shadingShiftFactor = 0.12;
      if (m.shadeColorFactor) m.shadeColorFactor.multiplyScalar(0.92).lerp(cool, 0.08);   // Her VRoid shadow colours, barely cooled
      if ("outlineWidthFactor" in m) m.outlineWidthFactor = Math.max(m.outlineWidthFactor, 0.0022);
      if (m.outlineColorFactor) m.outlineColorFactor.setRGB(...INK);
      if (m.parametricRimColorFactor) m.parametricRimColorFactor.setRGB(0.1, 0.12, 0.2);
      if ("parametricRimFresnelPowerFactor" in m) m.parametricRimFresnelPowerFactor = 5;
      if ("parametricRimLiftFactor" in m) m.parametricRimLiftFactor = 0;
    }
  });
}

// three.js lights are in physical units: a VRM looks as it does in VRoid Studio with a white key of about pi
export function addLights(T, scene) {
  const key = new T.DirectionalLight(0xfff8f2, 2.9);
  key.position.set(-0.8, 1.6, 2.0);                  // In front, a little above, on her right (your left)
  const fill = new T.AmbientLight(0xf2f2ff, 1.0);
  scene.add(key, fill);
  return { key, fill };
}

// Her expressions, as weights on VRoid's face shapes. Mouth and eyes are separate, so a blink can close
// her eyes without fighting the squint, and talking can loosen the mouth without losing the look.
// The brows ride with the mouth part, so they ease off while she talks too.
const FACES = {
  smirk: {   // A small knowing smile, eyes a little narrowed, one more than the other
    mouth: { Fcl_MTH_Fun: 0.32, Fcl_MTH_Small: 0.12, Fcl_BRW_Fun: 0.2 },
    eyes: { Fcl_EYE_Joy_L: 0.22, Fcl_EYE_Joy_R: 0.1 },
  },
  grin: {    // Pleased with herself: a real smile, eyes narrowed
    mouth: { Fcl_MTH_Joy: 0.45, Fcl_MTH_E: 0.15, Fcl_BRW_Joy: 0.3 },
    eyes: { Fcl_EYE_Joy_L: 0.45, Fcl_EYE_Joy_R: 0.35 },
  },
  think: {   // Mouth pursed a little, brows drawn in
    mouth: { Fcl_MTH_Small: 0.35, Fcl_MTH_Down: 0.15, Fcl_BRW_Angry: 0.22 },
    eyes: { Fcl_EYE_Joy_R: 0.12 },
  },
  curious: { // Listening: brows up a touch, eyes open
    mouth: { Fcl_MTH_Small: 0.12, Fcl_BRW_Surprised: 0.3 },
    eyes: { Fcl_EYE_Surprised: 0.12 },
  },
};

// Registers each face as "<name>" (mouth and brows) and "<name>Eyes" with her expression manager. Returns the names
// it made, so the caller can fall back to the model's own expressions when the shapes aren't there.
export function addFaces(T, vrm) {
  const face = vrm.expressionManager;
  if (!face) return [];
  const meshes = [];
  vrm.scene.traverse(o => { if (o.morphTargetDictionary && "Fcl_MTH_Fun" in o.morphTargetDictionary) meshes.push(o); });
  if (!meshes.length) return [];
  const made = [];
  for (const [name, parts] of Object.entries(FACES)) {
    for (const [part, weights] of [["", parts.mouth], ["Eyes", parts.eyes]]) {
      const e = new T.VRMExpression(name + part);
      for (const [shape, weight] of Object.entries(weights)) {
        for (const mesh of meshes) {   // The face can be split in parts; each has its own shape numbers
          const index = mesh.morphTargetDictionary[shape];
          if (index !== undefined) e.addBind(new T.VRMExpressionMorphTargetBind({ primitives: [mesh], index, weight }));
        }
      }
      face.registerExpression(e);
      made.push(name + part);
    }
  }
  return made;
}
