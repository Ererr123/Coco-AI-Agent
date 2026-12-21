// Render tweaks VRoid Studio can't set, applied at load (docs/vroid-guide.md). The model file is never changed.
//   shading   hard-edged, slightly cool shadows, ink outlines, a faint cool rim
//   lights    near-white key (front, above, her right) plus a soft fill, so VRoid colours read as authored
//   faces     smirk, grin, think, curious from the model's own face shapes (VRoid's "relaxed" is too sweet)

const COOL_SHADE = [0.2, 0.22, 0.34];   // Blue-violet shadow tint
const INK = [0.035, 0.035, 0.06];       // Outline: near black, a little blue

export function applyLook(T, vrm) {
  const cool = new T.Color(...COOL_SHADE);
  vrm.scene.traverse(o => {
    for (const m of [].concat(o.material || [])) {
      if (!("shadingToonyFactor" in m)) continue;   // MToon only
      m.shadingToonyFactor = 0.97;                   // Hard shadow edge, not a gradient
      m.shadingShiftFactor = 0.12;
      if (m.shadeColorFactor) m.shadeColorFactor.multiplyScalar(0.92).lerp(cool, 0.08);   // VRoid shade, barely cooled
      if ("outlineWidthFactor" in m) m.outlineWidthFactor = Math.max(m.outlineWidthFactor, 0.0022);
      if (m.outlineColorFactor) m.outlineColorFactor.setRGB(...INK);
      if (m.parametricRimColorFactor) m.parametricRimColorFactor.setRGB(0.1, 0.12, 0.2);
      if ("parametricRimFresnelPowerFactor" in m) m.parametricRimFresnelPowerFactor = 5;
      if ("parametricRimLiftFactor" in m) m.parametricRimLiftFactor = 0;
    }
  });
}

// three.js lights use physical units: a white key of about pi matches VRoid Studio's look
export function addLights(T, scene) {
  const key = new T.DirectionalLight(0xfff8f2, 2.9);
  key.position.set(-0.8, 1.6, 2.0);                  // Front, a little above, her right (viewer's left)
  const fill = new T.AmbientLight(0xf2f2ff, 1.0);
  scene.add(key, fill);
  return { key, fill };
}

// Expressions as weights on VRoid face shapes. Mouth and eyes are split so blinks and talking can override
// one without fighting the other; brows ride with the mouth so they ease off while she talks.
const FACES = {
  smirk: {   // A clear knowing half-smile, brows eased, asymmetric narrowed eyes
    mouth: { Fcl_MTH_Fun: 0.72, Fcl_MTH_Up: 0.35, Fcl_BRW_Fun: 0.55 },
    eyes: { Fcl_EYE_Joy_L: 0.52, Fcl_EYE_Joy_R: 0.25 },
  },
  grin: {    // Pleased with herself: wide smug closed-mouth grin (Fcl_MTH_Joy opens the tongue) and smiling eyes
    mouth: { Fcl_MTH_Fun: 0.85, Fcl_MTH_Up: 0.65, Fcl_BRW_Joy: 0.70 },
    eyes: { Fcl_EYE_Joy_L: 0.62, Fcl_EYE_Joy_R: 0.55 },
  },
  think: {   // Focused / unimpressed: brows clearly drawn in, mouth pursed down
    mouth: { Fcl_MTH_Small: 0.65, Fcl_MTH_Down: 0.42, Fcl_BRW_Angry: 0.60 },
    eyes: { Fcl_EYE_Angry: 0.35, Fcl_EYE_Joy_R: 0.25 },
  },
  curious: { // Alert / listening: brows clearly lifted, eyes open wider
    mouth: { Fcl_MTH_Small: 0.30, Fcl_BRW_Surprised: 0.80 },
    eyes: { Fcl_EYE_Surprised: 0.55, Fcl_EYE_Spread: 0.35 },
  },
};

// Registers each face as "<name>" (mouth + brows) and "<name>Eyes". Returns the names registered; empty means
// the model lacks VRoid's shapes and the caller should use the model's own expressions.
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
        for (const mesh of meshes) {   // A face split across meshes has per-mesh morph indices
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
