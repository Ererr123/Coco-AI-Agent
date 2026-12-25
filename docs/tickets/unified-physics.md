# Ticket: Unified Full-Model Fixed-Timestep XPBD Physics (`unified-physics`)

Branch: `coco-movement` (or current working branch). Paths are relative to `src/loop/` unless stated. Grounded in the working tree on 2026-12-25.

## Goal
Replace Coco's split, mismatched physics loops (variable-`dt` XPBD coat cloth in `ui/coat_cloth.js` + separate 1/120 s Verlet/Jacobi spring-bone stepper in `ui/body.js`) with a **single unified fixed-timestep XPBD solver** covering hair, coat cloth, chest/bust, arms/hands, and legs with consistent full-radius collision and self-collision. Eliminate coat stretching, bouncing, and tearing/holes while keeping `ui/avatar/coco.vrm` and `ui/avatar/anims/` untouched.

## User Story
As Coco's user, I want her coat, hair, bust, arms, and legs to move together smoothly and realistically without her coat stretching, bouncing, or tearing open with holes, so that she feels like a solid, believable character in every pose and animation.

## Current State & Root Causes (Code Audit)

### Current Split Architecture
- `ui/avatar.js:116-122` initializes both solvers independently:
  1. `springFrontStrands(T, vrm)`, `addBodyColliders(T, vrm)`, `addSkirtColliders(T, vrm)`, `calmFrontStrands(vrm)`, and `createSpringStepper(vrm)` (`ui/body.js`).
  2. `createCoatCloth(T, vrm)` (`ui/coat_cloth.js`).
- `ui/avatar.js:553-554` steps them sequentially each frame:
  - First frame: `springs.settle(1.0); if (coatCloth) { coatCloth.settle(0.6); coatCloth.pushHair(); }`
  - Subsequent frames: `springs.step(d); if (coatCloth) { coatCloth.step(d); coatCloth.pushHair(); }`
- `ui/coat_cloth.js` runs an initial XPBD mesh cloth solver directly on Coco's lower coat (`Body_(merged)_1`, `N00_007_01_Tops_01_CLOTH`): ~439 lower-coat vertices welded into ~425 physical particles (`canonOf`/`uniqueVerts`), re-weighted 100% to `hips`, with stretch + opposite-triangle bending edges, 11 full-radius capsules (`hips`, `spine`, `chest`, `leftUpperLeg`, `rightUpperLeg`, `leftLowerLeg`, `rightLowerLeg`, `leftLowerArm`, `rightLowerArm`, `leftHand`, `rightHand`), and edge-midpoint vs leg-capsule collision.
- `ui/body.js` runs a separate fixed-substep (`1/120 s`, `DEFAULT_MAX_DT = 0.1`, `DEFAULT_MAX_SUBSTEPS = 8`) Verlet + Jacobi PBD spring-bone solver wrapping `vrm.springBoneManager.update(h)` for hair (`springFrontStrands`, `calmFrontStrands`), bust/front-strand colliders, and old `CoatSkirt` spring bones (`addSkirtColliders`).

### Confirmed Bugs
1. **Coat stretching, random bouncing, and visible holes (`ui/coat_cloth.js`)**:
   - **Variable-`dt` Verlet velocity**: `step(dt)` (`coat_cloth.js:421-428`) clamps `d` to `[0, 0.05]` and uses `h = d / substeps` directly with **no fixed-timestep accumulator**. Inside `solveSubstep(h)` (`coat_cloth.js:340-345`), velocity is computed as `vx = (px[u] - ox[u]) * damping` without `dt`-ratio scaling, so any frame-time jitter injects spurious momentum or stalls motion.
   - **No displacement or velocity clamping**: Unlike `ui/body.js` (`DEFAULT_MAX_STEP = 0.012`), `coat_cloth.js` applies no per-substep displacement or velocity cap, allowing explosive impulses to overstretch/invert triangles and open visible holes.
   - **Overshooting / un-reset tether**: `tetherStiffness * h * 6` (`coat_cloth.js:347-349`) is un-clamped and un-guarded against pose teleports (e.g., idle-to-sit or clip transitions). `settle(0.6)` in `avatar.js:553` defaults `reset = false`, so stale velocities are not cleared on reset/teleport.
   - **One-way post-step hair separation injects recoil**: `pushHair()` (`coat_cloth.js:445-483`) runs after both solvers finish and directly modifies `j._currentTail` without shifting `j._prevTail`, injecting artificial velocity into hair spring bones on the next substep.
2. **Un-unified physics & inconsistent colliders (`ui/body.js` vs `ui/coat_cloth.js`)**:
   - Two different timesteps: `1/120 s` fixed accumulator for springs vs variable `d / 3` for cloth.
   - Two different collider definitions: `body.js` uses 4 cm cross-section capsules with `LEG_FIT = 0.92` shrink on legs, while `coat_cloth.js` measures 11 separate full-radius (`p88 + pad`) bone capsules.
   - No unified substep loop coupling hair, coat cloth, chest/bust, arms/hands, and legs with consistent collision and self-collision.
   - Old `CoatSkirt` spring bones are still retuned (`body.js:242-265`) and updated inside `springBoneManager.update` even though `coat_cloth.js` owns the lower coat mesh.

## Acceptance Criteria
1. **Single fixed-timestep XPBD loop**: All simulated secondary motion—hair (including front strands), lower coat cloth, chest/bust coupling, and arm/hand/leg collision—advances inside one fixed-timestep accumulator (e.g., `1/120 s`, bounded `maxDt` and `maxSubsteps`, backlog dropped instead of spiralling). No variable-`dt` Verlet step remains for the coat or hair.
2. **Consistent Verlet/XPBD stability & clamping**: Every simulated particle/joint has a bounded per-substep displacement and velocity clamp, safe `dt`/substep handling (including `dt = 0`, `dt = 1/30`, `dt = 1/60`, `dt = 1/144`, and `dt > 0.1` spikes), and velocity-neutral position corrections (shifting previous position by the net constraint/collision push so constraints never inject bounce/recoil energy).
3. **Zero coat holes, tearing, or runaway stretching**: Seam-welded coat particles preserve their topology and rest edge lengths within a tight tolerance across idle, walk, turn, sit, stand, point clips, and sudden frame-time spikes or pose teleports. No runaway stretching, random bouncing, or triangle inversion/holes occur.
4. **Reset / teleport guard**: On initial load (`settle`) and on large anchor jumps (clip switch or `hips`/root teleport exceeding a named threshold), velocities reset or clamp cleanly without whipping the coat or hair.
5. **Unified full-radius collider set**: Hair, coat cloth, and bust/chest resolve against a single shared set of full-radius capsule colliders measured from Coco's body/pants meshes (hips, spine, chest/bust, upper/lower legs, forearms, hands), eliminating drift between shrunk (`LEG_FIT`) and unshrunk (`p88 + pad`) leg/torso colliders.
6. **Mutual hair–coat–body separation & self-collision**: Hair strands and the lower coat shell separate cleanly within the unified substep loop (not as an un-coupled post-step mutating `_currentTail` alone), with no velocity injection, and hair/cloth avoid passing through the bust, arms, hands, thighs, or shins.
7. **Old `CoatSkirt` spring bones retired/deactivated cleanly**: Redundant `CoatSkirt` spring-bone simulation no longer competes with or wastes work alongside the XPBD coat cloth solver (without modifying `coco.vrm`).
8. **Zero extra runtime allocations in hot loops & zero extra draw calls**: Reuse pre-allocated typed arrays / scratch vectors/matrices in the per-substep loop, and keep reusing Coco's existing `SkinnedMesh` and outline pass.
9. **Standing repo constraints respected**:
   - `src/loop/ui/avatar/coco.vrm` and `src/loop/ui/avatar/anims/` are untouched.
   - Pure JS/Three.js only (zero new WASM dependencies).
   - Repo comment style preserved (`//` in JS, `##` in Python).
10. **Regression tests stay green**: All existing tests (64 tests across `src/loop/tests/test_avatar_page.py` and `src/loop/tests/test_mascot_page.py`) remain passing, plus new automated unit/headless checks covering fixed-timestep stability, spike/teleport safety, edge-stretch bounds, and zero penetration / zero NaN outputs.

## Dependencies / Risks
- **Model & asset immutability**: Cannot edit `coco.vrm` or `anims/`. All collider measurements, seam welding, and vertex re-weighting must happen at runtime load time from the VRM meshes/skeleton.
- **Performance budget**: Unifying hair, coat, bust, and self-collision at `1/120 s` (2 substeps per 60 fps frame, more on 30 fps) increases per-frame JS work. Broad-phase culling / spatial checks and typed-array buffers are essential to keep frame times smooth on the mascot and main windows.
- **Three.js / three-vrm coupling**: `vrm.springBoneManager` owns hair joints (`_currentTail`, `_prevTail`, `_worldSpaceBoneLength`, `center`). Care is needed when migrating hair chains into the unified XPBD step so bone rotations and `applyBoneRotation` / `updateNonSpringChildren` remain exact.
- **Sitting/lap drape & front-strand feel**: Preserve existing visual tuning that already works—front strands keeping their chin-to-tip spring and bust drape, ahoge staying upright, and coat panels draping over raised thighs while sitting.
- **No per-frame `computeVertexNormals()` bloat**: Currently `coat_cloth.js:418` recomputes normals on the entire coat mesh every frame; consider whether normal recomputation can be limited or kept cheap.

## Out of Scope
- Editing `src/loop/ui/avatar/coco.vrm` or `src/loop/ui/avatar/anims/`.
- Adding WASM physics engines (e.g., Ammo/Rapier/Bullet) or new external npm/Python dependencies.
- Windowing, DPI, cutout/region, drag, or mascot-brain changes (tracked in `docs/tickets/mascot-overhaul.md`).
- New animation clips, expressions, lip sync, voice, persona, or LLM changes.
- Multi-outfit authoring UI or offline baking tools.

## Handoff to `architect`
Design the minimal, clean architecture for the unified XPBD physics engine before `backend`/`frontend` implementation:
1. **Module structure**: Should the unified solver live in a new `ui/physics.js` (or consolidate into `ui/body.js` + `ui/coat_cloth.js`), exposing a single `createPhysics(T, vrm, opts)` API (`step(dt)`, `settle(seconds, reset)`, `reset()`, plus diagnostics like `countLegPenetrations()`, max stretch ratio, NaN check)?
2. **State representation**: Unify coat cloth particles (typed arrays) and hair/bust chain particles in one XPBD particle/constraint representation, or run them as two typed-array subsystems inside the same fixed-timestep `substep(h)` loop? How does `springBoneManager` get synced back (or bypassed cleanly)?
3. **Shared collider registry**: How should the full-radius capsule colliders (torso/hips/spine/chest/bust, thighs/shins, forearms/hands) be measured once at load and shared across hair, coat, and bust without `LEG_FIT = 0.92` vs `p88 + pad` mismatch?
4. **Stability parameters**: Specify exact named constants for `substep` (`1/120`), `maxDt`, `maxSubsteps`, `iterations`, `maxStep`, `maxVel`, `stretchCompliance`, `bendCompliance`, `tetherStiffness`, `damping`, `teleportThreshold`, and hair–coat clearance.
5. **Mutual separation & self-collision**: Define the cheapest stable way to resolve hair-vs-coat and coat/hair self-collision inside each substep with velocity-neutral correction (no `_currentTail`-only mutation).
6. **Testability**: Ensure the solver's math and lifecycle can be exercised cleanly in unit/Playwright tests (extending `test_avatar_page.py` / `test_mascot_page.py` or adding a focused JS/Playwright physics check).
