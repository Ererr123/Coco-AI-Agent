# Design: Unified Full-Model Fixed-Timestep XPBD Physics (`unified-physics`)

Ticket: [unified-physics.md](file:///c:/Users/djpal/OneDrive/Documents/GitHub/AI%20Agent%20Learning/docs/tickets/unified-physics.md)
Status: Design ready for `frontend` implementation and `qa` verification.

## Design Summary

This design replaces Coco's split physics loops (variable-`dt` cloth in `ui/coat_cloth.js` and a separate `1/120 s` Verlet/Jacobi stepper in `ui/body.js`) with a single orchestrator module, `src/loop/ui/physics.js`, that advances hair, bust/front-strand collisions, and lower-coat XPBD cloth together inside one synchronized fixed `1/120 s` accumulator. Both subsystems share one full-radius capsule registry measured once at load from Coco's body/pants meshes, while redundant `CoatSkirt` spring bones are deactivated without modifying `coco.vrm`. The cloth solver gains proper per-substep XPBD Lagrange multipliers (`stretchLambda`, `bendLambda`), `dt`-scaled damping, clamped tethers, LRA/max-stretch limits, per-substep displacement and velocity clamps, teleport/NaN guards, and a velocity-neutral `pushHair()` that shifts both `_currentTail` and `_prevTail` so separation injects zero recoil. Existing `body.js` exports and `test_avatar_page.py` / `test_mascot_page.py` contracts remain intact, with zero per-frame allocations in hot loops and zero extra draw calls.

## Architecture / Data Flow

```mermaid
flowchart TD
    A["avatar.js tick(d)"] --> B["physics.step(d) (ui/physics.js)"]
    B --> C{"Teleport guard:\nhips jump > 0.15 m?"}
    C -- "Yes" --> D["reset() velocities &\nsnap cloth to hips-rest"]
    C -- "No" --> E["Fixed 1/120 s accumulator\n(maxDt=0.1, maxSubsteps=8,\ndrop excess backlog)"]
    D --> E
    E --> F["updateCapsules()\n(shared 11 full-radius capsules)"]
    F --> G["springs.runSubstep(h, firstInFrame)\n(hair, front strands, bust, arms, lock guards)"]
    G --> H["cloth.solveSubstep(h)\n(reset λ=0, dt-scaled damping, clamped tether,\nXPBD stretch+bend, LRA/max-stretch,\ncapsule + edge-midpoint SDF, vel/step clamp)"]
    H --> I["cloth.pushHair()\n(velocity-neutral: shifts both\n_currentTail & _prevTail by Δ)"]
    I -->|"next substep"| F
    I -->|"accumulator done"| J["cloth.writeBack()\n(1× GPU pos upload + normals/frame)"]
    J --> K["renderer.render(scene, camera)"]
```

### Unified Substep Pipeline (`h = 1/120 s`)

1. **Frame clamping & accumulator** (`ui/physics.js`):
   - `const d = clamp(Number(dt) || 0, 0, DEFAULT_MAX_DT)` with `DEFAULT_MAX_DT = 0.1`.
   - If `d <= 0`, return `0` without stepping.
   - `acc += d`; while `acc >= substep - 1e-7 && count < maxSubsteps` (`maxSubsteps = 8`), decrement `acc`, run one unified substep, increment `count`.
   - If `count === maxSubsteps && acc > substep`, clamp `acc = substep` to drop backlog instead of spiralling.
2. **Teleport / clip-switch guard** (once per `step(dt)`, before substeps):
   - Compare current `hips` world position against `lastHipsPos`.
   - If distance exceeds `TELEPORT_THRESHOLD = 0.15` (m), call `reset()` internally: snap cloth particles to hips-rest pose (`px = ox`), reset spring-bone tails via `sb.reset()`, clear `anchorState`, zero Lagrange multipliers, and update `lastHipsPos`.
3. **Shared full-radius capsule registry** (`measureFullCapsules` in `ui/coat_cloth.js`, owned & refreshed by `ui/physics.js`):
   - Measured once at load from Coco's body and pants meshes (explicitly excluding coat, hair, face, and eye materials).
   - 11 bones: `hips`, `spine`, `chest`, `leftUpperLeg`, `rightUpperLeg`, `leftLowerLeg`, `rightLowerLeg`, `leftLowerArm`, `rightLowerArm`, `leftHand`, `rightHand` (fingers mapped to their hand capsule; hand segment extended `1.35×` past knuckles).
   - Radius = `clamp(p88, 0.025, 0.14) + pad` with `pad`: `0.018` upper leg, `0.012` lower leg, `0.008` lower arm/hand, `0.010` torso.
   - Refreshed **once per substep** into pre-allocated `aWorld`/`bWorld` vectors (zero allocations).
   - Shared across coat cloth (vertex + edge-midpoint SDF) and hair/bust separation. `body.js` continues registering its fine 4 cm elliptical torso/bust/arm/lock capsules for `springFrontStrands` and `addBodyColliders`, while `CoatSkirt` spring bones are deactivated by `disableCoatSkirtJoints(vrm)` so there is no competing shrunk (`LEG_FIT = 0.92`) skirt simulation.
4. **Hair + bust substep** (`springs.runSubstep(h, firstInFrame)` in `ui/body.js`):
   - Steps `vrm.springBoneManager.update(h)` with `dragForce` rescaled for `1/120 s`.
   - Applies soft cone limit (`maxBendAngle`), Jacobi PBD collision pass against torso/bust/arm/lock capsules (`_prevTail` shifted by net push), and per-substep displacement/velocity cap (`maxStep = 0.012 m`).
   - Skips redundant `CoatSkirt` joints (already removed from active simulation).
5. **Coat cloth XPBD substep** (`cloth.solveSubstep(h)` in `ui/coat_cloth.js`):
   - **Zero Lagrange multipliers at the start of every substep**: `stretchLambda.fill(0)`, `bendLambda.fill(0)`.
   - **`dt`-scaled Verlet damping**: `const damp = Math.pow(damping, h / REF_DT)` (`REF_DT = 1/60`, `damping = 0.90`). Velocity `vx = (px[u] - ox[u]) * damp`.
   - **Clamped rest-shape tether**: `const tetherK = Math.min(1, tetherStiffness * h * 6)` (`tetherStiffness = 0.12`). Prevents overshoot on large `h` or pose changes.
   - **Prediction clamp & gravity**: Clamp per-substep velocity magnitude to `maxVel * h` (`maxVel = 1.5 m/s`, i.e., `0.0125 m/substep` at `1/120 s`) and displacement to `maxStep = 0.012 m` before applying constraints.
   - **XPBD stretch & bending constraints** (`iterations = 6` Gauss-Seidel passes per substep):
     ```js
     // Stretch (and identically for bend with bA, bB, bL, bendLambda, bAlpha):
     const C = len - sL[e];
     const dLambda = -(C + sAlpha * stretchLambda[e]) / (wSum + sAlpha);
     stretchLambda[e] += dLambda;
     const corr = -dLambda / len;   // Sign pushes b toward a when C > 0
     if (wa > 0) { px[a] -= dx * corr * wa; py[a] -= dy * corr * wa; pz[a] -= dz * corr * wa; }
     if (wb > 0) { px[b] += dx * corr * wb; py[b] += dy * corr * wb; pz[b] += dz * corr * wb; }
     ```
     (Check sign carefully: `grad_b C = (b-a)/len = +n`, `grad_a C = -n`. With `dLambda = -(C + αλ)/(wSum + α)`, `Δx_a = w_a * (-n) * dLambda = -dx/len * dLambda * w_a`, `Δx_b = +dx/len * dLambda * w_b`. When `C > 0` (stretched), `dLambda < 0`, so `a` moves `+n` toward `b` and `b` moves `-n` toward `a`.)
   - **LRA / max-stretch clamp** (once per iteration or after constraint passes):
     - Edge max-stretch: if `len > sL[e] * MAX_STRETCH_RATIO` (`1.15`), project `a` and `b` strictly back to `1.15 * sL[e]` (mass-weighted).
     - Anchor LRA: for every non-pinned particle `u`, clamp distance from `pRest` (its hips-attached rest point) to at most `restDist[u] + LRA_SLACK` (e.g. `LRA_SLACK = 0.18 m`), pulling strictly along `(p - pRest)` so the hem can drape over seated thighs without ever stretching infinitely.
   - **Capsule & edge-midpoint collision** (inside the iteration loop):
     - Vertex vs all 11 shared full-radius capsules (with front-panel upward bias over raised thighs when sitting).
     - Edge-midpoint vs leg capsules (`leftUpperLeg`, `rightUpperLeg`, `leftLowerLeg`, `rightLowerLeg`).
   - **Post-solve velocity-neutral clamp & NaN guard**:
     - If any particle `px[u]/py[u]/pz[u]` is non-finite (`!Number.isFinite`), revert it to `pRest` and set `ox[u]=px[u], oy[u]=py[u], oz[u]=pz[u]`.
     - Limit net step `|p - o|` to `maxStep = 0.012 m`.
     - Adjust `ox/oy/oz` by a bounded fraction of the collision correction so constraint pushes never inject explosive bounce energy.
6. **Velocity-neutral hair–coat separation** (`cloth.pushHair()` inside each substep):
   - Runs at the end of every substep after both `springs.runSubstep` and `cloth.solveSubstep`.
   - Computes world-space radial correction `(Δx, 0, Δz)` for any hair joint tail inside the solved coat shell (`hr < cr + hairClearance`, `hairClearance = 0.022 m`).
   - **Fixes recoil bug**: applies the exact same world-space delta to **both** `j._currentTail` and `j._prevTail` (transformed into `j.center` space using the cached `_getMatrixWorldToCenter()` matrix when `j.center` is set), so `(_currentTail - _prevTail)` is unchanged and zero artificial velocity is injected.
7. **Writeback** (once per rendered frame, after the accumulator loop):
   - `cloth.writeBack()` writes solved positions back in hips-local space via pre-allocated `mSkin`/`mSkinInv`/`pTmp`, marks `pos.needsUpdate = true`, and calls `g.computeVertexNormals()` once per frame (never per substep).

## Stability Constants

| Constant | Value | File | Purpose |
| --- | --- | --- | --- |
| `DEFAULT_SUBSTEP` | `1 / 120` s | `physics.js`, `body.js`, `coat_cloth.js` | Fixed physics step (2 substeps per 60 fps frame) |
| `REF_DT` | `1 / 60` s | `body.js`, `coat_cloth.js` | Reference step for `dragForce` / `damping` scaling |
| `DEFAULT_MAX_DT` | `0.1` s | `physics.js`, `body.js`, `coat_cloth.js` | Caps frame hitch input |
| `DEFAULT_MAX_SUBSTEPS` | `8` | `physics.js`, `body.js` | Caps substeps per frame; drops excess backlog |
| `CLOTH_ITERATIONS` | `6` | `coat_cloth.js` | XPBD Gauss-Seidel passes per substep |
| `MAX_STEP` | `0.012` m | `body.js`, `coat_cloth.js` | Max particle/tail displacement per substep |
| `MAX_VEL` | `1.5` m/s | `coat_cloth.js` | Max Verlet speed (`0.0125 m` at `1/120 s`) |
| `MAX_STRETCH_RATIO` | `1.15` | `coat_cloth.js` | Hard edge length cap relative to rest length |
| `LRA_SLACK` | `0.18` m | `coat_cloth.js` | Max extra distance from hips-anchored rest point |
| `STRETCH_COMPLIANCE` | `0.0001` | `coat_cloth.js` | Very low compliance for tailored wool |
| `BEND_COMPLIANCE` | `0.015` | `coat_cloth.js` | Soft wool crease resistance |
| `TETHER_STIFFNESS` | `0.12` | `coat_cloth.js` | Soft rest-shape tether (clamped to `[0, 1]`) |
| `CLOTH_DAMPING` | `0.90` | `coat_cloth.js` | Per-`REF_DT` (`1/60 s`) damping, scaled via `Math.pow(d, h / REF_DT)` |
| `HAIR_CLEARANCE` | `0.022` m | `coat_cloth.js` | Radial margin between hair tails and coat shell |
| `TELEPORT_THRESHOLD` | `0.15` m | `physics.js` | Single-frame `hips` jump that triggers velocity reset |

## Contracts

### 1. `src/loop/ui/physics.js` (new)

```js
export function createPhysics(T, vrm, {
  substep = 1 / 120,
  maxDt = 0.1,
  maxSubsteps = 8,
  teleportThreshold = 0.15,
  clothOptions = {},
  springOptions = {},
} = {})
```

Returns:
```js
{
  step(dt),                    // -> number (substeps executed, 0..maxSubsteps)
  settle(seconds = 0.8, reset = true), // -> number (substeps executed)
  reset(),                     // -> void (zeros velocities, clears acc, resets hips anchor)
  countLegPenetrations(),      // -> number (0 if no coat mesh)
  maxStretchRatio(),           // -> number (>= 1.0; 1.0 if no coat mesh)
  hasNaN(),                    // -> boolean (checks all cloth particles & spring bones)
  stats(),                     // -> { substeps, acc, teleportResets, deactivatedCoatJoints, hasCloth, capsuleCount }
  springs,                     // spring stepper handle from body.js
  coatCloth,                   // cloth handle from coat_cloth.js (or null)
  capsules,                    // shared full-radius capsule array
}
```

Invariants:
- Safe on bare/minimal VRMs with no `springBoneManager` or no coat mesh (`coatCloth === null`, all diagnostics return safe defaults `0`, `1.0`, `false`).
- `step(dt)` never throws on `dt = 0`, negative `dt`, `NaN`, `Infinity`, or `dt > 0.1`.
- Never allocates `Vector3`, `Matrix4`, `Quaternion`, or arrays inside `step(dt)` substeps.
- Runs `cloth.writeBack()` at most **once** per `step(dt)` call (when `substeps > 0`).

### 2. `src/loop/ui/coat_cloth.js` (updated)

```js
export function measureFullCapsules(T, vrm, excludeMesh) // -> Capsule[]
export function createCoatCloth(T, vrm, {
  substep = 1 / 120,
  maxDt = 0.1,
  maxSubsteps = 8,
  iterations = 6,
  gravity = -9.8,
  damping = 0.90,
  stretchCompliance = 0.0001,
  bendCompliance = 0.015,
  tetherStiffness = 0.12,
  hairClearance = 0.022,
  maxStep = 0.012,
  maxVel = 1.5,
  maxStretchRatio = 1.15,
  lraSlack = 0.18,
  capsules = null,           // optional shared registry from physics.js
} = {})
```

Returns (or `null` if no coat mesh / `< 40` cloth vertices):
```js
{
  vertexCount, particleCount, stretchCount, bendCount, capsuleCount,
  capsules,
  updateCapsules(),          // -> void (refreshes aWorld/bWorld in place)
  solveSubstep(h),           // -> void (single XPBD substep, λ reset to 0)
  writeBack(),               // -> void (updates pos + normals once per frame)
  step(dt),                  // -> number (fixed 1/120 s accumulator wrapper + writeBack)
  settle(seconds = 0.6, reset = true), // -> number (fixed 1/120 s settle + writeBack)
  reset(),                   // -> void (snaps px/ox to hips-rest, zeros λ & acc)
  pushHair(),                // -> number (velocity-neutral: shifts _currentTail & _prevTail)
  countLegPenetrations(),    // -> number
  maxStretchRatio(),         // -> number
  hasNaN(),                  // -> boolean
}
```

### 3. `src/loop/ui/body.js` (minimal additive update)

Existing exports unchanged: `measureBody`, `addBodyColliders`, `addSkirtColliders`, `calmFrontStrands`, `springFrontStrands`, `springCoatSkirt`, `createSpringStepper`.

New export:
```js
export function disableCoatSkirtJoints(vrm) // -> number (deactivated / removed CoatSkirt joints)
```
Removes joints matching `/CoatSkirt/` from `vrm.springBoneManager` so they no longer update or waste CPU alongside `coat_cloth.js` (idempotent; leaves `coco.vrm` untouched).

Additive method on `createSpringStepper(vrm, opts)` return object:
```js
runSubstep(h, firstInFrame = true) // -> void (exposed so physics.js can interleave cloth inside 1/120 s)
```
And `createSpringStepper` also exposes `hasNaN()` returning `true` if any spring bone quaternion or tail vector has a non-finite component.

### 4. `src/loop/ui/avatar.js` (minimal swap)

- Import `{ createPhysics } from "./physics.js";` (remove direct imports of `body.js` and `coat_cloth.js` that `physics.js` now wraps).
- Replace lines 116-122 with `const physics = createPhysics(T, vrm);`.
- Replace lines 553-554 with:
  ```js
  if (!settled) { settled = true; physics.settle(0.8, true); }
  else { physics.step(d); }
  ```

## Frontend Tasks

Disjoint file ownership for `frontend`. All edits use `//` comments, zero per-frame allocations, and leave `src/loop/ui/avatar/coco.vrm` and `src/loop/ui/avatar/anims/` untouched.

1. **`src/loop/ui/coat_cloth.js`**:
   - Export `measureFullCapsules(T, vrm, excludeMesh)` (reused by `physics.js`).
   - Add optional `capsules` param so a shared registry can be injected.
   - Add pre-allocated `stretchLambda = new Float32Array(nStretch)`, `bendLambda = new Float32Array(nBend)`, and `restAnchorDist = new Float32Array(U)` (for LRA). Zero lambdas at the start of every `solveSubstep(h)`.
   - Replace variable-`dt` `step(dt)` with fixed `1/120 s` accumulator (`acc`, `maxDt`, `maxSubsteps`, drop excess backlog).
   - Switch damping to `Math.pow(damping, h / REF_DT)` and clamp tether factor to `Math.min(1, tetherStiffness * h * 6)`.
   - Replace PBD stretch/bend update with true XPBD Lagrange-multiplier accumulation (`dLambda = -(C + alpha * lambda) / (wSum + alpha)`).
   - Add edge max-stretch clamp (`maxStretchRatio = 1.15`), LRA clamp (`lraSlack = 0.18`), per-substep `maxVel` & `maxStep` clamps, and NaN guard.
   - Fix `pushHair()` to shift **both** `j._currentTail` and `j._prevTail` by the same world-space delta (zero recoil).
   - Default `settle(seconds = 0.6, reset = true)` to `reset = true` and add `reset()`.
   - Add `updateCapsules`, `solveSubstep`, `writeBack`, `maxStretchRatio()`, and `hasNaN()` to the returned object.

2. **`src/loop/ui/body.js`**:
   - Export `disableCoatSkirtJoints(vrm)` to remove/deactivate `/CoatSkirt/` spring-bone joints from `vrm.springBoneManager` cleanly (idempotent).
   - Expose `runSubstep(h, firstInFrame = true)` and `hasNaN()` on the object returned by `createSpringStepper(vrm, opts)`.
   - Leave all existing exported functions and their signatures/behavior intact so existing `test_avatar_page.py` tests keep passing without modification.

3. **`src/loop/ui/physics.js`** (new file):
   - Implement `createPhysics(T, vrm, opts)` following the contract above.
   - Setup order:
     1. `springFrontStrands(T, vrm)`
     2. `addBodyColliders(T, vrm)`
     3. `disableCoatSkirtJoints(vrm)`
     4. `calmFrontStrands(vrm)`
     5. Measure shared full-radius `capsules` via `measureFullCapsules(T, vrm, coatMesh)` (find coat mesh or pass `capsules` into `createCoatCloth` after measuring excluding coat).
     6. `createSpringStepper(vrm, springOptions)`
     7. `createCoatCloth(T, vrm, { ...clothOptions, capsules })`
   - Own the single `1/120 s` accumulator, teleport guard (`lastHipsPos` vs `teleportThreshold = 0.15`), unified substep loop (`updateCapsules` -> `springs.runSubstep` -> `cloth.solveSubstep` -> `cloth.pushHair`), and single end-of-frame `cloth.writeBack()`.
   - Zero per-frame allocations (`tmpHipsPos` allocated once).

4. **`src/loop/ui/avatar.js`**:
   - Swap split setup (`springFrontStrands`, `addBodyColliders`, `addSkirtColliders`, `calmFrontStrands`, `createSpringStepper`, `createCoatCloth`) to `const physics = createPhysics(T, vrm);`.
   - Swap frame step to `physics.settle(0.8, true)` on first frame and `physics.step(d)` thereafter.
   - Verify `git diff src/loop/ui/avatar/coco.vrm` and `anims/` remain completely untouched.

## Verification Plan

For `qa` after `frontend` completes:

1. **Syntax check (all modified/new JS files)**:
   ```powershell
   node --check src/loop/ui/coat_cloth.js
   node --check src/loop/ui/body.js
   node --check src/loop/ui/physics.js
   node --check src/loop/ui/avatar.js
   ```
2. **Existing regression suites**:
   ```powershell
   python -m unittest src/loop/tests/test_avatar_page.py src/loop/tests/test_mascot_page.py
   ```
   All 64 existing tests must pass.
3. **New automated physics checks** (extend `test_avatar_page.py`):
   - **Jitter / hitch stability stress test**: run `physics.step(dt)` over a mixed sequence of `dt = 0`, `1/144`, `1/60`, `1/30`, `0.08`, and `0.5` spikes while rotating hips/legs/head. Assert:
     - `physics.hasNaN() === false`
     - `physics.maxStretchRatio() <= 1.20` (accounting for collision projection past rest length)
     - `physics.stats().substeps` never exceeds `maxSubsteps` (`8`) on spikes.
   - **Frame-rate independence**: compare final coat & hair positions after 1.0 s at `30 fps` vs `60 fps` under identical sinusoidal motion; assert tight agreement (`maxDiff < 0.01 m` for hair, bounded for cloth).
   - **Teleport / clip-switch guard**: translate `hips` by `0.5 m` in one frame, call `physics.step(1/60)`, assert `stats().teleportResets >= 1`, `hasNaN() === false`, and `maxStretchRatio() <= 1.20`.
   - **Velocity-neutral `pushHair()`**: place a hair tail inside the coat shell, call `cloth.pushHair()`, assert `pushed >= 1` and `|_currentTail - _prevTail|` before and after differ by `< 1e-5` (zero recoil injected).
   - **`CoatSkirt` deactivation**: assert `stats().deactivatedCoatJoints > 0` on `coco.vrm` and zero `/CoatSkirt/` joints remain in `vrm.springBoneManager.joints`.
   - **Sitting & walking clipping metrics** (when `coco.vrm` is present):
     - Standing: `countLegPenetrations() <= 3`, `maxStretchRatio() <= 1.16`.
     - Walking pose (upper legs swung +/-0.45 rad): `countLegPenetrations() <= 5`, `maxStretchRatio() <= 1.18`.
     - Sitting pose (upper legs pitched forward ~1.4 rad): `countLegPenetrations() <= 5`, `maxStretchRatio() <= 1.20`.
4. **Rendered visual checks** (Playwright screenshot inspection on `coco.vrm`):
   - Standing idle: coat hem hangs cleanly with no holes, seam tears, or ballooning.
   - Sitting: coat front panels drape smoothly over raised thighs without clipping or stretching spikes.
   - Hair/bust interaction: white front strands rest smoothly over bust without recoil popping after coat separation.

## Edge Cases & Risks

- **Teleport / clip-switch whips**: Instant idle-to-sit transitions or window jumps can move `hips` farther than `0.15 m` in one frame. The `TELEPORT_THRESHOLD` guard resets velocities and snaps cloth to hips-rest instead of dragging stale momentum.
- **`pushHair()` recoil**: Previously mutating only `j._currentTail` added `Δ / h` velocity on the next substep, making hair vibrate violently against the hem. Shifting both `_currentTail` and `_prevTail` by the same world-space delta eliminates recoil completely. Note: when `j.center` is non-null, both tails must be converted to world, shifted, and converted back via `j._getMatrixWorldToCenter()`.
- **`CoatSkirt` dead weight**: VRoid exports `CoatSkirt` bones with minimal vertex weight (~0.12%). Deactivating them via `disableCoatSkirtJoints(vrm)` saves per-substep work and eliminates competing skirt impulses. Existing `test_her_hair_and_coat_skirt_collide_with_her_body` calls `body.js` directly without `createPhysics`, so it continues passing unchanged.
- **NaN / degenerate edge lengths**: Very short edges (`len < 1e-6`), zero mass sums (`wSum <= 0`), or bad `dt` inputs (`NaN`, negative, `Infinity`) are explicitly guarded in both `solveSubstep` and `step`. Any non-finite particle reverts to `pRest` with zero velocity.
- **XPBD compliance vs stiffness stability**: Resetting `stretchLambda` and `bendLambda` every substep prevents unbounded multiplier drift across frames. With `stretchCompliance = 0.0001` and `h = 1/120`, `sAlpha = 0.0001 * 14400 = 1.44`, keeping the system well-conditioned while `maxStretchRatio = 1.15` prevents visible stretching under extreme leg bends.
- **Performance budget**: Running 2 substeps per 60 fps frame (~425 cloth particles × 6 iterations + ~65 hair joints) is well within a few milliseconds in JS using flat `Float32Array`/`Int32Array` buffers and zero heap allocations. Keeping `cloth.writeBack()` and `computeVertexNormals()` **outside** the substep loop (once per rendered frame) avoids redundant GPU uploads and normal recomputation.
- **Asset immutability**: All capsule measurements, seam welding, and `CoatSkirt` deactivation happen strictly at runtime; `src/loop/ui/avatar/coco.vrm` and `src/loop/ui/avatar/anims/` must remain untouched.
