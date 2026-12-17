# Making Coco look like the reference

> **Superseded (2026-12-13).** The reference drawing was dropped; Coco designed her own look. The look and
> the new build plan are in [coco-look.md](coco-look.md). The tested facts below still apply.

The first VRoid build of Coco looks generic. This plan is how we get her close to the reference picture: not a
1:1 copy, but someone who sees both should say "that's her". The plan is written from tests run on
2026-12-13 against her real model, not guesses. Where a test was run, it says so and shows the result.

The reference is kept, git-ignored, at `src/loop/ui/avatar/reference.jpg`. It's someone else's art, so it
never goes in the repo or in these docs.

**Short answer: we don't need to build our own MCP.** We get close by working in three layers:

1. **VRoid Studio**, through the MCP we already have, for her body, face and colours.
2. **A small script of ours** that edits textures inside the exported `.vrm`.
3. **Her window's renderer**, which handles shading, expression, pose and jewellery.

The one real risk is hair shape. The fallback there is a small extension to the plugin we already build from
source, not a new MCP.

## 1. What "close" means

What makes the reference recognisable, in order of how much it matters. Colours were measured from the
picture.

| # | Trait | In the reference | Keep or adapt |
|---|---|---|---|
| 1 | Hair | A big, long mane of loose waves; locks fall across the face and over the glasses; one side is tucked behind the ear. Shadows `#1f2b41`, mid `#3b4c7a`, highlights `#4e6295`, sheen `#656f88`. | Keep |
| 2 | Expression | A wide, sly, toothy grin, eyes squeezed half shut by it, head tilted. | Keep. It's her resting look, so it must still work with lip sync. |
| 3 | Shading | Cool, desaturated, high contrast. Light from upper left, near-black shadows, ink outlines. | Get as close as a 3D toon shader allows |
| 4 | Jewellery | A chunky chain choker with a big oval link, and about five layered chains of different lengths with pendants (safety pin, dagger, key/cross, small charms). Many ear piercings: helix cuffs, hoops, long dangling earrings. Stacked bracelets. | Keep. It's the most distinctive thing after the hair. |
| 5 | Glasses | Thin wire frames, oval/rounded, fairly large, sitting a little low. | Keep |
| 6 | Clothes | An oversized black jacket/shirt left open, with a tonal paisley/brocade pattern (black on charcoal, `#1c2026` / `#2d3139`). Under it, a loose grey V-neck top (`#424146` to `#726b6f`). Dark trousers. | Keep the look; any cut that reads as "open patterned jacket over grey top" |
| 7 | Tattoos | Ornamental, floral and filigree sleeve in grey ink on the forearm; a small star on the sternum. | Keep, as dark ink on brown skin |
| 8 | Face | A narrow, mature face with a pointed chin, long lashes and thin brows. | Keep, on brown skin |
| 9 | Pose | Slouched, one shoulder dropped, leaning towards the viewer. | Adapt: a relaxed standing version for the window, the tilt and lean for the bust view |

Changed on purpose: **brown skin** (your call) and **a woman**. The reference reads as androgynous.

## 2. Why the first version looks basic

![Now, next to the same model with only the renderer changes and a re-textured jacket](img/coco-look/01-renderer-test.jpg)

*Left: now. Right: the same VRoid model with only the renderer changes and the re-textured jacket from
section 4. Nothing in VRoid was changed.*

- **Hair (biggest gap):** a stock preset, shoulder length, too dark and too saturated a navy (`#1C2344`), and
  too tidy. The reference is longer, fuller and lighter, with visible highlights.
- **Clothes are the wrong garment:** a tuxedo with tails, a white shirt and a bow tie, picked from VRoid's stock
  tops. Stock clothes can't be recoloured through the MCP.
- **Jewellery is a token gesture:** two thin wires and a ball, three tiny hoops mostly hidden by hair, and
  round glasses where the reference has oval ones.
- **No tattoos.**
- **Face:** still VRoid's default cute proportions. The resting expression is VRoid's "relaxed" smile, not a
  smirk.
- **Look:** warm café lighting and VRoid's default shading, so she looks bright and plasticky. The reference is
  cool and inky.
- **Pose:** arms straight down, facing dead ahead. No attitude.

## 3. What the tools can do (tested)

### VRoid Studio 2.17.1 with the current MCP (drew-codes-things/vroidstudio-mcp)

| Need | Can we? | How / evidence |
|---|---|---|
| Face shape, eyes, brows, lips, nose | Yes | About 90 face sliders plus 30 per eye/brow tab. Already used: "Scornful Look", "Move Upper Eyelid Down". |
| Skin, hair, eye, brow and lip colour | Yes | Tested. |
| **Tattoos** | **Yes (tested)** | `skin_texture` imports PNG layers onto the body. VRoid multiplies layers by her skin colour, so black comes out as dark ink on brown skin, which is right for grey-ink tattoos. The layer only shows after save, reopen and export; the editor preview doesn't show it. See the image below. |
| Makeup (eyeshadow, lip shading, blush) | Yes | The same tool with `target: face`. |
| Custom iris and eyelash textures | Yes | `iris_texture`, `eyelid_texture`. |
| Hair texture (strand lines, gradient) | Yes | `hair_material` imports texture layers. |
| Hair from a preset file (`.vroidcustomitem`) | Yes | `import_custom_preset` for Hairstyle. |
| **Hair shape authoring** | **Barely** | Only 5 settings on procedural hair groups: count, length, width, position, interval. Her stock hair is all "brush" groups, which have none. There's no wave, curl, flow or strand drawing. |
| Clothes from a preset file | Yes | `import_custom_preset` for Outfit. |
| **Recolour or re-texture stock clothes** | **No** | Stock tops are preset-only (no colours, no sliders). Making a custom outfit item through the MCP failed in testing. |
| Glasses, earrings, VRoid's Accessories tab | No | Accessories and Look are out of the MCP's scope. We don't need them (see layer 3). |
| Editing VRoid's expressions | No | We don't need it (see layer 3). |
| Exporting the VRM | Yes | `export_vrm`. |

![Black pattern layer imported onto her body skin, shown after export](img/coco-look/03-tattoo-layer-test.jpg)

*Tattoo test: a black test pattern imported as a body skin layer, shown after export. Black becomes dark ink
on her skin. Arms, chest and stomach all take it.*

### What VRoid has inside (read from its own code, not yet exposed by the MCP)

From reading the plugin's interop assemblies:

- **Procedural hair has many more settings than the MCP offers:**
  - `TipsCurliness`
  - `FlowDirection`, `FlowConvergence`, `FlowCurvePointDiff`, `FlowCurvePointT`
  - `PartingLength`, `PartingAngle`, `PartingBias`
  - `GrowFrom`
  - `ThicknessJitterAmplitude`, `ThicknessJitterFrequency`, `ThicknessJitterShift`

  Each is a one-line addition to the plugin's `Writable` table in `HairGeometry.cs`.
- **Hair strands can be drawn by code:**
  - `CloneBrushHairStrandCommand`
  - `SetHairStrandCurveCommand(hairStrandPath, curve)`
  - `MoveBrushHairStrandControlPointCommand`
  - `SmoothBrushHairStrandsCommand`

  So the plugin could clone a strand and give it a wavy 3D curve we compute. That's how a mane gets drawn
  without a mouse.
- **Clothing textures** go through the same texture editor (`VRoid.Studio.TextureEditor.ViewModel`) that the
  MCP's skin/iris/eyelid tools already use. A `clothing_texture` tool would mostly copy `SkinTextures.cs`.
- **Expressions** can be edited (`SetBlendShapeSynthesisCommand`), but we don't need to.

### The other VRoid MCP (froz3ncore/VRoid-Character-MCP)

It already has what drew's lacks:
- clothing texture canvases for Tops, InnerTop, Bottoms and Shoes
- body decals
- `draw_hair_strand` with 3D points
- accessories and expressions
- Dress-up (`.xwear`) import

But it only runs on **VRoid 2.14.0 or 2.16.0** (checked by file hash), not our 2.17.1. It drives a separate
"lab" copy of VRoid through Frida injection, calls itself experimental, and has 12 stars. The 2.14.0
installer is still on VRoid's own download server, and its lab mode would leave our 2.17.1 install alone. A
2.17.1 `.vroid` probably won't open in 2.14.0, so she'd be rebuilt there from a script. This is the backup
plan for hair, not the main one.

### Blender

Blender 5.3 is installed. The VRM add-on for Blender (MIT, v4.10.5) supports Blender 4.2–5.4. It can import
her VRM, add real meshes on her bones and re-export. It's a strong option for anything the renderer can't
fake, but so far nothing needs it.

### Our own layers (tested)

- **Re-texturing clothes after export works.** A `.vrm` is a glTF file: her jacket is the image used by the
  `N00_007_01_Tops_01_CLOTH_*` materials. A short script swapped in a near-black jacket with a tonal paisley
  and a grey shirt, and the model loaded and rendered normally. This gets around VRoid's missing clothing
  texture tool completely, and it re-runs after every VRoid export.

  ![The jacket re-textured near-black with a tonal paisley, and the shirt grey](img/coco-look/04-clothing-retexture-test.jpg)

  *Clothing test. The paisley here is a crude placeholder, and too big. The real pattern comes from section 4.*
- **Custom expressions work.** Her VRM keeps all 57 of VRoid's face shapes (`Fcl_*`). They include one-sided
  eye squints (`Fcl_EYE_Joy_L/R`), teeth-showing mouth shapes (`Fcl_MTH_E/I`), `Fcl_MTH_Fun` and a one-sided
  fang. Blending them in the renderer gives a real smirk:

  ![Two custom smirk blends: A sly and closed, B a grin showing teeth](img/coco-look/02-smirk-test.jpg)
- **Shading, light and pose in the renderer work.** The comparison in section 2 is just these changes:
  - a cool key light from upper left
  - darker, bluer shade colours
  - thicker dark outlines and a faint blue rim
  - the head tilted, the camera a little above and to the side

## 4. The plan

### Layer 1: VRoid, through the current MCP

**Face and body (sliders only, no new tools):**

- **Face:**
  - narrower and longer, with a pointed chin and a slightly longer neck
  - adult eyes: smaller iris, upper lid lower, slight outer tilt up
  - long dark lashes, thin dark brows
  - a narrow nose bridge with a nose line
- **Body:** slimmer and taller. A slightly smaller head, so she stops reading as a chibi-proportioned teen.
- **Check:** front and three-quarter screenshots next to the reference face, at the same crop.

**Colours:**
- **Hair:** main about `#34446C`, highlight about `#5A6E9E` (now `#1C2344` / `#3B4F8F`).
- **Eyes:** keep the amber; it's a warm accent against all the blue-grey.

**Hair texture:** export her hair texture with `hair_material`, then paint in strand lines, a darker root and a
lighter sheen band in the measured colours, and import it back. VRoid hair with a good texture looks far less
plasticky.

**Makeup** (face skin layer): soft dark eyeshadow, a darker lash line, a slight shadow under the cheekbones,
and a darker lip line. Matching the reference's inked eyes matters more than "pretty".

**Tattoos** (body skin layer):
- **Map her arms once:** import a numbered grid, export and render, then note which texture area is which
  part of the arm. The first part of this test is already done (section 3).
- **Art:** ornamental, floral and filigree line art from the public domain. Owen Jones's *The Grammar of
  Ornament* (1856) and similar scans on Wikimedia Commons are high quality and free to use. I would trace it
  into clean line art, lay it out on the arm area, darken it, and import it. Design generated by code would
  look generic, so that's the last option. If you'd rather pick or supply a design, it drops straight into the
  same step.
- **Placement:** one full sleeve (her left forearm and upper arm, like the reference) and the small star on
  her sternum.

**Clothes** (structure first, colour in layer 2): the tuxedo has to go. In order:
1. Look through all 83 stock tops and the inner tops for "open jacket or shirt over a top". The texture can be
   anything, since layer 2 repaints it; only the cut matters. Candidates to preview:
   - "Black Gold Button Jacket"
   - "Gray Buttoned Cardigan"
   - "Black Off-Center Button Top"
   - "Purple Wrap Jacket"
   - "Dark Gray Button Shirt"
   - the track jackets (shape only)
2. If no stock cut works, buy or download a jacket item from Booth (`.vroidcustomitem`), such as the free
   "VMP Jacket" items, and import it with `import_custom_preset`. That needs you (section 6).
3. Trousers: plain black straight ones. They're mostly out of the bust view anyway.

### Layer 2: our VRM post-processing script (new, small)

A script `src/loop/dress_vrm.py` runs after each VRoid export. It writes her final `coco.vrm` and keeps
the VRoid export as the source.

- **Jacket:** a tonal brocade/paisley. A real damask or paisley motif from the public domain (Grammar of
  Ornament again), tiled at a believable scale and coloured `#1c2026` on `#2d3139`. It keeps the garment's own
  folds and seams by multiplying with the original texture's brightness, as in the test.
- **Top:** recoloured to the reference's warm grey.
- **Trousers and shoes:** near-black.
- It finds materials by their VRoid names (`Tops_01_CLOTH_*` and so on) and refuses to run if they aren't
  there, so a changed outfit can't get painted wrong without anyone noticing.
- Unit tests on a tiny generated glTF: the image gets swapped, and every other buffer survives byte for byte.

### Layer 3: her window's renderer (`avatar.js`, `accessories.js`, `look.js`)

**Look (new `look.js`, applied when she loads):**
- **Shade colours:** pulled darker and bluer. Shading is sharper (`shadingToonyFactor` about 0.97).
- **Outlines:** about three times thicker, near-black blue (`outlineWidthFactor` about 0.0022, world units).
- **Rim:** a faint cool rim (`parametricRimColorFactor` about `#40507f`, fresnel 4).
- **Lights:**
  - key light: cool white, from upper left
  - ambient: blue-grey, lower than now
- The window's café background stays as it is: the avatar is lit cool, the page around it warm.
- Optional, as an experiment only: a cheap edge-detection "ink" pass. It adds the illustration's line work, but
  costs GPU, so it has to pass the gate (below) or it goes.

**Expression:**
- Replace the "relaxed" resting smile with a smirk built from the face shapes, roughly:
  `Fcl_MTH_Fun` 0.55, `Fcl_MTH_I` 0.35, `Fcl_MTH_E` 0.15, `Fcl_EYE_Joy_L` 0.55, `Fcl_EYE_Joy_R` 0.35,
  `Fcl_BRW_Fun` 0.35, `Fcl_MTH_SkinFung_L` 0.6. That's test blend A.
- Lip sync stays on top: the smirk eases off while she talks and comes back after.
- States vary it:
  - waiting: a wider grin (blend B)
  - thinking: a smaller smirk
  - listening: a raised brow
- Tuned by eye against the reference, not by numbers.

**Pose and framing:**
- **Resting pose:** one shoulder dropped, head tilted 10–15°, a slight lean. Her left arm bent across her
  waist, so the tattooed forearm and stacked bracelets show in the bust view (like the reference). Her right arm
  relaxed.
- **Movement:** the breathing, glances and blinks stay, layered on top of this pose.
- **Window camera:** a little above eye level and a few degrees to her right.
- **Mascot:** full figure, same pose.

**Jewellery and glasses (rebuild `accessories.js`):** what we have now is too thin to read.
- **Glasses:** oval, slightly larger, a touch lower on the nose, thinner rims, a faint lens tint.
- **Real chains:** small interlocking links (one instanced mesh per chain, so it stays cheap), not plain wires.
  Five of them:
  1. a chunky choker with one big oval link
  2. a short rope chain with the safety-pin pendant
  3. a medium chain with the dagger pendant
  4. a long thin chain with the key/cross pendant
  5. a long double chain to mid-chest

  Pendants are modelled in code from simple outlines (extruded shapes).
- **Ears:**
  - her left: three helix cuffs, a hoop, and a long chain-tassel earring
  - her right: a hoop and a charm drop

  The hair on her right is tucked behind the ear (see the hair section), so that ear shows, like the
  reference.
- **Stacked bracelets** on the posed wrist: four or five thin bangles and chains, slightly varied.
- **Movement:** earrings and pendants swing a little with her head and body (simple damped pendulums, nothing
  heavy).
- **Hair in front:** locks pass in front of the glasses and chains because they're real geometry; nothing
  extra needed.

**GPU gate (B.5):** outlines, chain links and any ink pass all cost something. Re-run `gpu_gate.py` after this
layer. The rule stays the same: under 5% slower on the language model, or it gets cut back.

### Hair: the hard part, in tiers

We only climb a tier if the one below isn't close enough.

**Tier A: a hair preset from Booth, recoloured.**
- Good VRoid hair is hand-drawn, and a few hundred-yen presets have long loose waves much closer than
  anything stock. Examples:
  - "Long Wavy Hair (VRoid Hair Preset)", about 100 yen
  - "Wavy Long Hair" by Silken Rose Gold, about 150 yen
  - some free long presets (check the licence on each)
- You download it (Booth needs your pixiv login). I import it, recolour it, re-texture it, and add one lock
  falling over the glasses and one side tucked behind the ear from the presets' own pieces.
- **Check:** side by side with the reference at the same crop. If the silhouette and flow read as hers, stop
  here.

**Tier B: extend the plugin we already build (preferred over a new MCP).**
- drew's plugin is MIT, and we build it from source.
- **Add the hidden procedural keys** above (curliness, flow, parting, jitter) to the `Writable` table: a few
  lines, no new risk.
- **Add a `hair_strand` tool:** list a group's strands with their control points, clone a strand, set a
  strand's curve, smooth, delete.
- I then write a small generator for wavy strands around her head: each lock a 3D curve with a sine wave
  that grows towards the tips, starting from her scalp guide. It draws the mane into VRoid in batches, checking
  screenshots as it goes. VRoid then does what it's good at: hair shading, spring bones and export.
- Roughly 300–500 lines of C#, following the plugin's existing patterns. The work stays local. It could go
  upstream as a pull request if you want.

**Tier C: froz3ncore's MCP on a VRoid 2.14.0 lab copy.**
- `draw_hair_strand` already exists there.
- We'd only go this way if tier B hits a wall in VRoid's internals. It means a second VRoid install, Frida, and
  rebuilding her in 2.14.0.
- Note: it might also help with clothing textures, but layer 2 already covers those.

**Not recommended:** hand-modelling hair in Blender by script. It's the hardest to get looking right, and it
loses VRoid's hair shading and physics.

**What "building our own MCP" would mean:** only if tiers A to C all fail, which nothing so far suggests.
Even then it would be tier B grown larger, not a fresh MCP.

## 5. Order of work

Each step ends with a side-by-side render next to the reference at the same crop. You're the judge; I don't
tune against a score.

| Step | What | Needs you? | Biggest win |
|---|---|---|---|
| 1 | Renderer look, smirk, pose and framing (layer 3, minus jewellery) | No | Mood and attitude |
| 2 | Clothing cut: stock search, then the post-processing script with the brocade and grey top (layers 1–2) | Only if a Booth jacket is needed | Right garment, right pattern |
| 3 | Jewellery and glasses rebuild (layer 3) | No | The most recognisable detail |
| 4 | Face, body and makeup sliders and layers (layer 1) | No | Mature face |
| 5 | Hair tier A | Yes: download 1–3 presets | The biggest single gap |
| 6 | Tattoo sleeve (layer 1) | Optional: pick a design | Detail |
| 7 | Hair tier B, only if tier A isn't close | Yes: OK the plugin extension | Hair |
| 8 | GPU gate, lip sync check by eye, tests, commit | Final look | |

Steps 1–4 need nothing from you, and should already take her most of the way.

## 6. What I need from you

- **Booth downloads** (hair, maybe a jacket). You sign in and download, then drop the files in
  `<VRoid Studio folder>\VRoidStudioMcp\`. Keep each item's licence page. Most allow personal use but not
  redistributing, which is fine because her model never leaves this PC and isn't in git.
- **An OK before tier B.** It means building and installing our own modified plugin DLL.
- **A tattoo design**, if you have one in mind. Otherwise I'll use public-domain ornament.
- **Reviews:** a quick look at each step's comparison image.

## 7. Risks and limits

- **She'll never look hand-drawn.** A toon-shaded 3D model can't reproduce the illustration's hatching. The
  goal is the same character, not the same rendering.
- **Small window:** her stage is about 340 px wide, so piercings and pendants are tiny there. Silhouette,
  colour, hair, expression and the chain mass carry the likeness. The fine detail is for the mascot and close
  views.
- **VRoid updates break the plugin**, which is pinned to 2.17.1. Don't update VRoid until the plugin supports
  the new version. Booth items might also need a recent VRoid.
- **Licences:** Booth items are private-use assets; they stay on this PC like the model. Public-domain ornament
  is free to use.
- **GPU budget:** checked after step 3 and again at the end (section 4).
- **The editor preview doesn't show imported skin layers** until a save and reopen (found in testing). Judge
  tattoos from exports, not VRoid's viewport.

## Tested on 2026-12-13

- **Tattoos:** imported a black test pattern as a body skin layer, saved and exported, then rendered it in her
  renderer. Image 03.
- **Clothes:** swapped her jacket and shirt textures inside the exported `.vrm` and rendered it. Image 04.
- **Renderer:** shade, outline, rim, light, head tilt and camera changes. Image 01.
- **Expressions:** custom smirks from her 57 VRoid face shapes. Image 02.
- **MCP limits:**
  - hair groups: 40 brush groups, nothing settable
  - stock top: preset-only, 0 sliders
  - `create_custom_preset` for Outfit fails
- **VRoid internals:** read type and property names from the plugin's interop assemblies; no VRoid code was
  run or loaded.
- **Measured** the reference's hair, jacket, shirt and tattoo colours.
- **Checked:** froz3ncore's tool list and version pins, VRoid 2.14.0's availability, Blender 5.3 and the VRM
  add-on's supported versions.

## Steps 1–4 done (2026-12-13)

Image 05 shows her in the window, her face, and her wrist.

**Step 4: face, body, makeup (in VRoid, saved in `coco.vroid`)**
- Narrower, heavy-lidded eyes, slanted out, with a scornful set.
- A longer nose bridge, a wider mouth with thinner lips, a longer chin, and sunken cheeks with a sharper jaw.
- A taller, longer-necked body with a smaller head.
- A sharp cat-eye liner and thin straight brows in near-black.
- A makeup layer: an eyeshadow wing, the lower lash line and cheek contour.
- Hair recoloured to the reference's navy (`#34446C`, highlight `#5A6E9E`).

**Step 2: clothing**
- She wears VRoid's "Black Tactical Coat": an open coat over a top.
- `python src/loop/dress_vrm.py <VRoid export>.vrm` writes `ui/avatar/coco.vrm`:
  - coat: tonal paisley brocade
  - top: warm grey, with the harness and choker taken off and a V-neck cut in
  - trousers: near-black
- It refuses a model whose outfit has changed. Its tests are in `tests/test_dress_vrm.py`.

**Step 1: look, face, pose (`ui/look.js`, `ui/avatar.js`)**
- Shading:
  - shadows are darker and bluer, with a hard edge
  - ink outlines
  - the rim light is barely there (the test's blue haze was too much)
  - a cool key light from above on her right
- Her resting face is a smirk built from the face shapes, registered as her own expressions (`smirk`, `grin`).
  Mouth and eyes are separate, so:
  - a blink closes the squint too
  - talking loosens the smirk, and lip sync still works
- Expression by state:
  - idle and listening: the smirk
  - waiting: the grin
  - thinking and working: a faint smirk
- Pose:
  - head tilted about 9°, right shoulder dropped, a slight lean
  - left forearm across her waist, right arm hanging loose
  - the window camera sits a little above her and off to her right
  - the mascot uses the same pose
- Not done: a raised brow for listening, and the optional ink pass.

**Step 3: jewellery (`ui/accessories.js`)**
- Everything is placed from her own mesh: eyes, head width, ears, neck, chest surface and wrist, measured once
  at load. A remade model still fits.
  - Her eye bones sit 3 cm apart, but her eyes are 7.8 cm apart, which is why the old glasses drifted.
- Glasses: oval rims with a faint tint, wrapping back slightly at the sides.
- Choker and chains:
  - a snake-chain choker with a big oval ring
  - a chain with a safety pin and a key
  - a chain with a dagger and a disc
  - a long fine lariat
  - The chains are instanced links (one draw call per chain). They rest on whatever is in front of her and bridge
    the dips.
  - The pendants are built from simple shapes. They lie along the slope of her chest and lag a little when she
    moves.
- Ears:
  - her right: three rings, a hoop and a three-bar tassel
  - her left: a stud and a bar drop
  - Earrings mostly hang straight down.
- Wrist: bangles, a bead strand and a chain on her left wrist, each sized to her arm where it sits. The coat
  sleeves are pushed up at load so the wrist shows.
- Tests: `tests/test_avatar_page.py`.

**Found: VRoid deletes the skin under clothes on export.**
- Her forearm under the coat sleeve only exists for the last few centimetres, so the sleeves can only be pushed
  up about 2.5 cm before a hole shows.
- This matters for step 6: a forearm tattoo needs bare forearm. Either VRoid's export has to keep the hidden
  skin (a setting in its export screen; the MCP doesn't pass one), or she needs a top with shorter or rolled
  sleeves.

**Also fixed:** a pale triangle at her trousers' fly was the inner top poking through. The part of the top
below her trousers' waist is now cut away in `dress_vrm.py`; it was hidden anyway.

**GPU gate, after all of it:** with her drawing at 28 fps, the language model slowed by 2.1% on prompts and
2.9% on generation. The limit is 5%.

**Still open:** the hair is the biggest gap, as expected. That's step 5.


## Jacket and hair (2026-12-13)

![Her window, her face and her profile with the new hair, and the desktop mascot](img/coco-look/06-jacket-and-hair.png)

**Jacket: "VMP Jacket GEN2 Black" (type A, for the female body) by Pseudonynymity, free on Booth.**
- It's an open, oversized, off-shoulder jacket with its own cropped tee, closer to the reference's cut than the
  tactical coat. It also fixed the coat's clipping: the ragged sleeve cuff on her crossed arm, and the inner top
  poking through at her waist.
- Licence: we may edit its design and use it on her model, but we must not pass the item on, in any format.
  It lives only in VRoid's own folders and inside her git-ignored `coco.vrm`. Credit is optional unless we sell
  something made with it.
- `dress_vrm.py` now finishes this outfit:
  - jacket: the tonal brocade, its printed logos and neon trims painted out. Its see-through graphics (which
    showed the neon lining) are closed.
  - straps near-black, the shop's name off; lining dark charcoal
  - the tee plain warm grey, prints and straps painted out
  - the jacket's own tag necklace taken off (made see-through), because her chains replace it
- The old coat version is kept as `coco-coat.vroid` and `coco-base-coat.vrm` in the `VRoidStudioMcp` folder.

**Hair: tier A, done.**
- The Booth set (`WavyBack`, `WavyFront`, `InnerHair`) gave the long back. Its own front was slicked back with a
  centre parting, so the front is VRoid's stock "Side-Swept Fringe" (Front preset 36). Its locks fall across
  the glasses but leave both eyes visible, so the smirk still reads.
- VRoid's stock "Long Curved Sidelocks" frame her face.
- The set's base hair (the painted layer on her head) is meant to be the visible hair at her sides. Coloured as
  a dark scalp, it read as a bald patch above her ears, so it's now coloured as hair, a shade darker. In
  profile her hair now reads as tucked behind her ear, though it's flatter there than the strands.
- Colour: the Booth hair carries its own rose-gold pictures, which VRoid's colour dials don't reach. So
  `dress_vrm.py` recolours every hair picture to the reference's navy by name pattern. The hair under the hair
  is a shade darker, and VRoid's red highlight glow becomes a dim cool sheen.
- VRoid's own editor shows none of this: there she still has the rose-gold base hair, the neon jacket and no
  jewellery. The colours go on after export, and the jewellery is drawn by her window.

**Chains:** they used to stick straight out from her neck before dropping. Each chain now lies along the least
bulging line over her body: on her collarbones, then taut down to her bust, bridging the dip between.

**Tattoos (step 6):** the jacket's sleeves still cover her forearms, so the "skin deleted under clothes" limit
above still applies.

**GPU gate with the new model:** with her drawing at 23.5 fps, the language model slowed by 2.8% on prompts and
3.4% on generation. The limit is 5%.

## Hair: her long wavy locks, built in Blender (2026-12-13)

The VRoid presets couldn't get close: the stock fringes left bald-looking patches at her sides, and nothing in
VRoid makes long, thin, wavy locks. So, past tier A, her locks are generated:

- **Base, from VRoid:** the Booth set's front (pushed back off her face, as in the reference) and long back.
  No stock fringe or side locks.
- **Locks, from `hair_locks.py` (geometry) and `blender_hair.py` (Blender with the VRM add-on, saturday06,
  MIT/GPL, from Blender's extensions site; reviewed before installing: file access only, no network):**
  - 4 thin locks from the front of her parting falling across her glasses, mostly over her left eye
  - 30 locks from her temples and behind her ears, over her shoulders and down her chest, most of them down
    her right side as drawn, with her right ear tucked and showing
  - 20 broad locks waving down her back over the VRoid hair
  - Each lock is a flattened, tapering tube that rests on her body and hair as measured from her mesh. It is
    straight near her head and waves lower down, in long S-waves that move together in clumps.
  - They share her VRoid hair's material, so `dress_vrm.py` colours them with the rest. They're skinned to
    her head at the roots and her upper chest lower down, so they follow her when she moves (no sway yet).
- **Round trip checked:** importing and re-exporting her model through Blender keeps her spring bones,
  colliders, expressions, materials and lip sync.
- Up close the locks still read as separate ribbons more than drawn hair, but at her window's size it's the
  reference's mane.

![Her window, her face and side with the Blender locks, and the desktop mascot](img/coco-look/07-blender-hair.png)

**GPU gate with the Blender hair:** with her drawing at about 23 fps, the language model slowed by 1.4% on
prompts and 2.7% on generation. The limit is 5%.
