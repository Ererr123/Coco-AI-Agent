// Unified fixed-timestep physics orchestrator for hair, bust/front-strand collisions, and lower-coat XPBD cloth.
// Advances all secondary motion inside a single 1/120 s accumulator with shared full-radius capsules and teleport guard.
import { addBodyColliders, calmFrontStrands, createSpringStepper, disableCoatSkirtJoints, springFrontStrands } from "./body.js";
import { createCoatCloth, measureFullCapsules } from "./coat_cloth.js";

const DEFAULT_SUBSTEP = 1 / 120;
const DEFAULT_MAX_DT = 0.1;
const DEFAULT_MAX_SUBSTEPS = 8;
const DEFAULT_TELEPORT_THRESHOLD = 0.15;

const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

function findCoatMesh(vrm) {
  let coat = null;
  if (!vrm || !vrm.scene) return null;
  vrm.scene.traverse(m => {
    if (coat || !m.isSkinnedMesh) return;
    const mats = Array.isArray(m.material) ? m.material : [m.material];
    if (mats.some(x => x && /(Tops|Coat)/i.test(x.name || ""))) coat = m;
  });
  return coat;
}

export function createPhysics(T, vrm, {
  substep = DEFAULT_SUBSTEP,
  maxDt = DEFAULT_MAX_DT,
  maxSubsteps = DEFAULT_MAX_SUBSTEPS,
  teleportThreshold = DEFAULT_TELEPORT_THRESHOLD,
  clothOptions = {},
  springOptions = {},
} = {}) {
  springFrontStrands(T, vrm);
  addBodyColliders(T, vrm);
  const deactivatedCoatJoints = disableCoatSkirtJoints(vrm);
  calmFrontStrands(vrm);

  const coatMesh = findCoatMesh(vrm);
  const capsules = (vrm && vrm.humanoid && vrm.humanoid.getRawBoneNode)
    ? measureFullCapsules(T, vrm, coatMesh)
    : [];

  const springs = createSpringStepper(vrm, { substep, maxDt, maxSubsteps, ...springOptions });
  const coatCloth = createCoatCloth(T, vrm, { substep, maxDt, maxSubsteps, ...clothOptions, capsules });

  const hips = vrm && vrm.humanoid && vrm.humanoid.getRawBoneNode
    ? vrm.humanoid.getRawBoneNode("hips")
    : null;
  const lastHipsPos = new T.Vector3();
  const tmpHipsPos = new T.Vector3();
  let hasLastHips = false;
  let acc = 0;
  let lastSubsteps = 0;
  let teleportResets = 0;

  function syncHipsAnchor() {
    if (!hips) return;
    if (vrm.scene) vrm.scene.updateMatrixWorld(true);
    hips.getWorldPosition(lastHipsPos);
    hasLastHips = true;
  }

  function reset() {
    acc = 0;
    springs.reset();
    if (coatCloth) coatCloth.reset();
    syncHipsAnchor();
  }

  function runOneSubstep(firstInFrame) {
    if (coatCloth) coatCloth.updateCapsules(false);   // Scene world matrices already synced once per frame
    springs.runSubstep(substep, firstInFrame);
    if (coatCloth) {
      coatCloth.solveSubstep(substep);
      coatCloth.pushHair();
    }
  }

  function step(dt) {
    const d = clamp(Number(dt) || 0, 0, maxDt);
    if (d <= 0) {
      lastSubsteps = 0;
      return 0;
    }

    // Teleport / clip-switch guard: reset velocities if hips jumped past threshold in one frame
    // Always sync scene world matrices once per step before teleport check and substeps
    if (vrm.scene) vrm.scene.updateMatrixWorld(true);
    if (hips) {
      hips.getWorldPosition(tmpHipsPos);
      if (hasLastHips && tmpHipsPos.distanceTo(lastHipsPos) > teleportThreshold) {
        teleportResets++;
        reset();
      } else {
        lastHipsPos.copy(tmpHipsPos);
        hasLastHips = true;
      }
    }

    acc += d;
    let count = 0;
    while (acc >= substep - 1e-7 && count < maxSubsteps) {
      acc = Math.max(0, acc - substep);
      runOneSubstep(count === 0);
      count++;
    }
    if (count === maxSubsteps && acc > substep) acc = substep;   // Drop backlog instead of spiralling
    if (count > 0 && coatCloth) coatCloth.writeBack();
    lastSubsteps = count;
    return count;
  }

  function settle(seconds = 0.8, doReset = true) {
    if (doReset) reset();
    else {
      acc = 0;
      syncHipsAnchor();
    }
    const steps = Math.max(1, Math.round(seconds / substep));
    for (let i = 0; i < steps; i++) runOneSubstep(i === 0);
    if (coatCloth) coatCloth.writeBack();
    lastSubsteps = steps;
    return steps;
  }

  return {
    step,
    settle,
    reset,
    countLegPenetrations: () => (coatCloth ? coatCloth.countLegPenetrations() : 0),
    maxStretchRatio: () => (coatCloth ? coatCloth.maxStretchRatio() : 1.0),
    hasNaN: () => !!(springs.hasNaN() || (coatCloth && coatCloth.hasNaN())),
    stats: () => ({
      substeps: lastSubsteps,
      acc,
      teleportResets,
      deactivatedCoatJoints,
      hasCloth: !!coatCloth,
      capsuleCount: capsules.length,
    }),
    springs,
    coatCloth,
    capsules,
  };
}
