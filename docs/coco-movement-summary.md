# Coco Movement, Physics, Lip-Sync, Mascot & Cleanup — Full Summary

**Branch:** `coco-movement` (pushed to `origin/coco-movement`)  
**Model invariant:** `coco.vrm` is untouched throughout.  
**Commit convention:** no `Co-Authored-By` tags.

---

## 1. Committed Milestones

| Commit | Summary |
|---|---|
| `f168ed2` | **Stage 1 — Avatar animation & physics:** FBX/mixer bundle, role-based clip loading, fixed-substep spring stepper (`1/120 s`), soft PBD hair/coat collisions, `Left Hand On Hip` idle, upright posture pass. |
| `1879f9a` | **Stage 2 — Lip sync:** pure-numpy 60 Hz MFCC analyzer (`speech/lipsync.py`), vowel profiles, plosive/silence closure, stress beats, wall-clock playback in `avatar.js`, non-blocking `SimpleQueue` in `window.py`. |
| `51b086c` | **Stage 3 — Reactions & expressions:** CPU emotion classifier (`speech/emotion.py`), stress nods, strengthened VRoid morphs (`look.js`, closed-mouth `grin`), upper-body reaction clips, 3 Blender replacements (`Dry Chuckle`, `Brief Nod Greet`, `Curious Tilt`). |
| `dc1993f` | **Stage 4 — Roaming mascot brain:** `mascot_brain.py` (`idle`, `walk`, `bored`, `away`, `dragged`, `hidden`), private `WinDLL("user32"/"kernel32")` handles (fixed pywebview grip-drag crash), real monitor work-area bounds, drag detection, mouse gaze (`gazeTo`). |
| `2682735` | **Stage 5 — Seeing & pointing:** `screen_point.py` (OCR → UIA → Qwen3-VL vision box with cross-source match ranking, `coord_mode`, off-screen rejection, walk-side clamping), replaced stiff procedural arm-IK with 3 real Blender pointing clips (`Casual Point Right`, `Casual Point Left`, `Subtle Side Point`). |
| `1c8fc04` | **Stage 6 — Sitting & window edges:** `window_edges.py` (isolated `WinDLL` enumeration skipping cloaked/tool/desktop windows, headroom matching `seat_offset_px`, overlap clamping, taskbar fallback), full-body `sit`/`stand` crossfade filtering out transition clips. |
| `d3f10e2` | **Stage 4 — Composed Walk & camera-orbit turning:** `inPlace` hip X/Z zeroing in `anims.js`, `walk - Composed Walk.fbx` (retired 6 off-brand Mixamo walk loops), switched from `vrm.scene.rotation.y` to **camera orbiting** so world-space hair/front strands/ahoge never whip or deform. |
| `ff07917` | **Stage 4 — 360° omni-directional walk:** 8-direction `walk(dir)`, `walkVec(vx, vy)`, shortest-arc yaw unwrapping (`shortestYaw`). |
| `2431a55` | **Desktop integration:** matched `WALK_SPEED_PX_S = 214.0` to `WALK_TIME_SCALE = 0.65`, added `is_foreground_fullscreen()` hiding, wired `away` (`sit`/`stand`) & `bored` reactions, added `App.point_at_screen()` and `App.perch_on_window()`. |
| `d114e98` | **Walk transitions wired:** `walkPhase` state machine (`start` → `loop`, `turn-left`/`turn-right` → `loop`, `stop` → `idle`) using the 4 cleaned transition clips. |
| `c783bb6` | **Project-wide cleanup:** `ruff` fixes, `code-simplifier` pass (Opus), and crisp `##` (Python) / `//` (JS) comments across 38 files (Batches A–D + movement/avatar/speech). |

---

## 2. Blender Asset & Clipping Audit (`src/loop/ui/avatar/anims/`, git-ignored)

### Pointing & Walking Clips Built/Cleaned in Blender 5.3
- **Pointing (3 active, 4 Mixamo retired to `unused/`):**
  - `point - Casual Point Right.fbx`, `point - Casual Point Left.fbx`, `point - Subtle Side Point.fbx` (bent elbow, index extended, curled fingers, tucked thumb, upright start/end).
- **Walk loop (1 active, 6 Mixamo retired to `unused/`):**
  - `walk - Composed Walk.fbx` (pelvis roll/yaw `13.2/12.9° → 7.9/7.7°`, arm-in-coat peak `170 → 4` verts, seamless `0.06°` loop).
- **Walk transitions (4 active, originals + duplicate `Female Turning Right In Place` retired to `unused/`):**
  - `walk - Composed Start Walking.fbx`: neck `11.0° → 7.9°`, gap `+2.7 cm`.
  - `walk - Composed Stop Walking.fbx`: neck `1.5°`, gap `+1.0 cm`.
  - `walk - Composed Turn Left.fbx`: neck `16.9° → 8.0°`, arm verts inside coat `1013 → 0` (`+1.6 cm` gap).
  - `walk - Composed Turn Right.fbx`: neck `16.1° → 8.0°`, arm verts inside coat `865 → 0` (`+2.0 cm` gap).

### Full 45-Clip Opus Clipping Fix Pass (30 clips fixed & installed)
- **All 6 `idle` clips:** `23–512` verts → **`0` verts (`0.0 cm`)**.
- **`think - Thumb To Lip`:** `144` verts → **`0` verts (`0.0 cm`)**.
- **3 `fidget` clips** (`Cuff Adjust`, `Glove Check`, `Unimpressed Glance`): `18–51` verts → **`0` verts (`0.0 cm`)**.
- **3 `point` clips:** `17–41` verts → **`0` verts (`0.0 cm`)**.
- **All 9 `react` clips:** `19–1007` verts → **`0` verts (`0.0 cm`)**.
- **All 7 `sit` clips:** `648–1230` verts (`3.2–4.5 cm`) → **`0` verts (`0.0 cm`)** (`Sitting Cross Legged`: `934 → 2` verts, `0.5 cm`).

Contact sheets were saved in the local session scratch directory:
- `point_clips_sheet.png`, `walk_clips_sheet.png`, `walk_transitions_sheet.png`
- `audit_opus/after_idle.png`, `audit_opus/after_react.png`, `audit_opus/after_sit.png`, `audit_opus/after_fidget_think_point_walk.png`

---

## 3. Uncommitted Latest Fixes (Ready to Commit)

| Issue | Fix | File(s) |
|---|---|---|
| High GPU use / blur / stutter | Dropped mascot `pixelRatio` from `3×` supersampling to `Math.min(1.5, devicePixelRatio \|\| 1)`, bumped mascot to `30 fps`, capped main window to `30 fps`. | `ui/mascot.html`, `ui/app.js` |
| Parts disappearing while walking | Cutout now uses `PAD = 6 px`, `alpha > 64`, `CELL = 2`, `150 ms` refresh; widened `_mascot_size` to `(320, 580)` and full-body `halfWidth` to `0.42`. | `ui/mascot.html`, `ui/avatar.js`, `window.py` |
| Gliding instead of walking | Removed redundant `elif dec.state == "walk": coco.stand()` that immediately cancelled `coco.walk()` on the same tick. | `window.py` |
| Stuttering window motion | Lowered `_mascot_loop` sleep from `0.08 s` (12.5 Hz) to `0.032 s` (~30 Hz); throttled slower OS polls to every 4th tick (~128 ms). | `window.py` |
| Walking toward/away depth | Added cosine `camDepth` spring (`0.86×` closer/forward, `1.22×` farther/away, `1.0×` sideways/stopped). | `ui/avatar.js` |
| Repeating animations / rarely active | Added per-role **shuffle-bags** (`pickFrom`) in `avatar.js` and `bored_bag` in `window.py`; lowered `BORED_SECONDS` from `90 s → 18 s`. | `ui/avatar.js`, `window.py`, `mascot_brain.py` |
| Saying she can't walk/sit | Added mascot capability bullet to `memory.md` and instant `App.handle_body_command()` routing in `Api.send()`. | `memory.md`, `window.py` |
| Loading icon look & stutter | Replaced beret stand-in SVG with a static espresso/cream/gold `"co"` emblem (no SMIL `<animateTransform>` main-thread stutter). | `ui/coco-placeholder.svg` |

---

## 4. Cleanup & Tooling Installed
- Installed **`code-simplifier@claude-plugins-official`** (Claude Code plugin), **`ruff`**, and **`vulture`**.
- **Ruff reductions (`--ignore SIM105`):** Movement/Speech clean; Batch A `82 → 38`; Batch B `82 → 32`; Batch C `36 → 14`.
- **`body.js` verified bit-identical** in headless Chromium after hot-path allocation cleanup.

---

## 5. Verification Status
- `test_mascot_brain`, `test_window`, `test_window_edges`, `test_screen_point`, `test_emotion`, `test_lipsync`, `test_speech`: all passing.
- `test_avatar_page`: **24/24 OK**
- `test_mascot_page`: **7/7 OK**
- Headless Chromium live walk trace verified: `Composed Start Walking` → `Composed Walk` (orbiting to full side profile) → `Composed Stop Walking`.
- `coco.exe` note: desktop shortcut runs `pythonw src\loop\desktop_app.py` directly from this repo, so all changes take effect on next launch with no rebuild.

---

## 6. Known Notes / Left Untouched
- `src/loop/job_answers.py:153`: pronoun regex starts with a literal backspace (`\x08`) instead of `\b` (intentionally left unfixed to preserve behavior during cleanup).
- Earlier unrelated branch files remain unstaged (`coco.bat`, `docs/mcp-setup.md`, `docs/phase-4-speed.md`, `mcp_servers.json`, `chat_templates/`, `page_focus.py`, and earlier `test_*` edits).
