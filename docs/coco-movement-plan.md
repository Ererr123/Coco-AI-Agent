# Coco's movement: poses, reactions, lip sync and the roaming mascot (plan, 2026-12-17)

Nothing here is built yet. Section 6 lists the decisions needed before stage 1 starts.

## 1. What's wrong now, and why

All of her movement is in `ui/avatar.js`, written by hand as sine waves on a few bones.

- **Stiff and odd.** She has a single pose: arms hanging, a sway, breathing and a slow weight shift. Every movement is a
  sine wave or a straight blend (`lerp`) towards a target, so motion starts and stops on the same curve and
  nothing overshoots or settles. Real bodies don't move in lockstep like this: the hips lead, the shoulders
  follow, the head comes next and the eyes move last.
- **Few gestures.** While she talks, her right forearm rises and wobbles on two fixed sine waves. Nothing else
  happens: no thinking pose, no reactions, no shrug, no nod on a stressed word.
- **Lip sync looks wrong.** Python measures how loud her voice is (RMS, the average loudness of the sound)
  30 times a second and sends one number to the page. The page opens the `aa` mouth shape by that amount and
  wobbles `oh` on a sine wave. So her mouth flaps with loudness alone:
  - every vowel gets the same shape;
  - her lips never close on p, b and m;
  - each update has to cross from Python to the page, which makes the timing uneven.
- **The mascot stands still.** It stays where it was put. Dragging it is the only way it moves.

Her look doc (`docs/coco-look.md`, "Movement" and "Desktop mascot") already says how she should move.
Nothing loops on a short cycle, everything eases out, she's always half a beat behind, and her eyes move last.
She talks with her hands between chest and chin, and never with open palms. Her thinking pose is held a beat
too long, and nothing bounces. This plan follows those rules. The ones that need props she doesn't have yet,
like the coffee cup and sunglasses, wait until the props exist.

## 2. Research: the options

### Body animation

| Option | What it is | Good | Bad |
|---|---|---|---|
| **Animation clips + a procedural layer** (recommended) | Real motion-capture clips for her body: several idles, walking, sitting, pointing, talking gestures, thinking. Our code keeps her gaze, head, breathing, blinking and face, layered on top | Looks human because it *is* human motion. One clip format works in the window and the mascot | Clips must be found, checked for licence and kept out of the repo |
| Procedural only (what we have, improved) | Better curves: springs that overshoot and settle, smooth random noise instead of sines, follow-through | No assets needed | Walking, sitting and pointing done by hand rarely look right. Hours of tuning per pose |
| Generated motion (text-to-motion AI models) | A model makes motion from a description | Unlimited variety | Needs the GPU, which her language model already fills. Could be used later *offline* to make clips, never live |

Where clips come from:
- **Mixamo (Adobe, free with an Adobe ID).** Thousands of clips: idles, talking, thinking, walking, sitting,
  pointing. Adobe's FAQ says they're royalty-free for personal and commercial projects. An Adobe staff post
  says the raw files themselves can't be redistributed. So **you** download them with your Adobe login, they
  live in a git-ignored folder like the Booth items, and the repo only holds the code that loads them.
  three-vrm users convert Mixamo FBX files to VRM bone motion when the page loads (`loadMixamoAnimation`, also
  packaged as `vrm-mixamo-retarget`). That means adding three.js's FBX loader to our bundle.
- **VRMA files (VRM's own animation format).** Pixiv's `@pixiv/three-vrm-animation` plays them straight from a
  three.js `AnimationMixer`. VRoid gives away 7 on Booth (greeting, peace sign, model pose and others), but
  they're photo poses rather than everyday motion, and I haven't read their terms yet. Paid Booth packs exist,
  each with its own terms.
- Either way, the clips play through `AnimationMixer`, which crossfades between them. Each frame our layer
  then sets the head, neck, eyes and face on top of the clip, so her gaze and expressions keep working.

### Lip sync

Her voice is made and played in Python (`speech/speaker.py`), not in the page. So browser lip-sync libraries
like wLipSync and HeadAudio, which listen to audio playing *inside* the page, don't fit as they are. Their
method does: they're based on uLipSync. uLipSync splits audio into ~20 ms frames, computes a short spectral
fingerprint for each (MFCCs), and compares it with a saved fingerprint for each vowel (A, I, U, E, O), made by
recording that voice. The closest matches set the mouth shapes. VRM models have exactly those five: `aa`,
`ih`, `ou`, `ee`, `oh`.

The plan:
- **Analyse in Python, when each sentence is made.** The speaker already has every sentence's full audio
  before playing it. A small numpy routine turns it into a mouth track: 60 values a second for each of the
  five vowels and for "closed", covering silence and lip closures on p, b and m. This costs about a
  millisecond per sentence.
- **Send the track once, when the sentence starts playing.** The page plays it on its own clock. That removes
  today's 30 messages a second and their uneven timing.
- **Tuned to her voice.** Her Pocket voice has its training clips with their transcripts (`tools/voice_dataset_*`).
  Those give each vowel's fingerprint for *her* voice, so no separate recording session is needed. Kokoro, the
  stand-in voice, gets its own set.
- **Shaping.** These rules make it read as a real mouth:
  - the jaw follows loudness with a fast attack and a slower release, and never opens all the way;
  - each vowel shape blends into the next instead of jumping (coarticulation);
  - the lips close briefly in short silences;
  - the corners of the mouth keep her current expression.

  Lip-sync tools all do roughly this.

Another route: Kokoro can report timings for each phoneme, as the timestamped ONNX model in HeadTTS does. Her
own voice can't, though, so the audio method above is the one that covers both voices.

### The desktop mascot moving around

There's no ready-made project to copy for this. Shimeji-ee (BSD) is the classic sprite pet that walks along
the taskbar and climbs and sits on windows. MateEngine (VRM, Unity, AGPL) has dragging and an experimental
walk-left/right. Ours stays as it is: a pywebview window cut to her shape. The parts:

- **Walking.** The window itself moves. Her walk clip plays on the spot while Python slides the window along
  the bottom of the screen, just above the taskbar, at the clip's own stride speed, so her feet don't skate.
  Windows' `SetWindowPos`, called through ctypes, moves a window from any thread. It still has to be checked
  for smoothness at 30–60 moves a second.
- **The cut-out shape while she moves.** Today the shape is redrawn 4 times a second, which is fine while she
  stands but too slow for swinging arms and legs. While she walks, the cut is a slightly larger outline of the
  whole walk cycle, updated less often; while she stands still, it goes back to the tight outline. Both the
  cost and the look get measured.
- **A wider window.** It needs room for an arm pointing sideways and for turning to walk. Up to about 420 px wide;
  the extra space is cut away anyway.
- **Seeing things and pointing.** The pieces already exist from phase 7. Windows OCR returns *where* each word is,
  UI Automation returns where buttons and fields are, and her vision model (Qwen3-VL) can return a box around
  "the chart". A new tool, `point_at(what)`, would:
  1. find the spot using the cheapest of those that works;
  2. walk her beside it, turned towards it;
  3. aim her arm at that exact screen point (two-joint arm IK, the same solve as a game character reaching for
     a door handle).
- **Reacting to what you're doing, cheaply.** Her eyes follow your mouse pointer; that's just its position.
  She also notices which app is in front (window title and app name, plain Win32 calls, no screenshot), when
  you've been idle for a while, and when you drag her. These drive the look doc's mascot behaviors:
  - bored: sits at the screen edge;
  - you're away: she gets comfortable;
  - you're busy: she stays in a far corner;
  - you stall: she steps closer;
  - dragged: she goes limp, then lands as if she chose the spot.

  Screenshots, OCR and the vision model still run only when you ask.

### Reacting properly

Today she reacts only to *what she's doing* (listening, thinking, a tool, speaking), not to *what's being said*.
Three ways to add that:
1. **A tiny emotion model on each sentence** (recommended). A small classifier on the CPU (for example a
   DistilRoBERTa emotion model, ~80 MB as ONNX, a few ms per sentence) reads each sentence she speaks and each
   message you send. It picks a reaction: amused, annoyed, pleased, curious, flat. Her replies are untouched,
   and it costs her model nothing.
2. Tags from her own model, like `[smirk]` in her reply. That's richer, but it changes her prompt, adds tokens,
   and risks her voice and tool honesty, which we've been careful about. Not recommended.
3. Rules only (questions get a head tilt, emphasis gets a nod). Cheap but shallow. These are used *as well as*
   option 1 for timing, not instead of it.

Gestures also get **timed to her voice**: the loud, stressed moments in each sentence's audio, found by the
same analysis as the lip sync, are when a nod or a hand beat lands. That timing does a lot to make her look alive.

## 3. How it fits together

```
speech/speaker.py ── each sentence ──► viseme track + stress beats ──► page: mouth, nods, hand beats
speech text ─────────► emotion model ──► reaction (amused, annoyed, pleased…)
window events ───────► state (listening, thinking, tool, speaking)
mascot brain (Python) ► where she is / walks to, what she's doing (idle, bored, away, point)
                                   │
avatar.js:  AnimationMixer (body clips, crossfaded, never the same idle twice in a row)
            + procedural layer: eyes last, head, breath, blink, springs, face, IK arm for pointing
```

- **One renderer for both views.** The main window shows her from the chest up; the mascot shows her whole body.
- **The mascot "brain"** is a small state machine in Python (`mascot.py`). It owns the window's position and
  picks what she does from the cheap signals above. The page only draws her.
- **The GPU budget stays as it is.** Her window must not slow her model by more than 5% (the hair gate).
  Clips cost almost nothing to play. Walking may need 30 fps in the mascot instead of 20; that gets measured.

## 4. Stages

Each stage ends with screenshots or a short recording for you to approve, and passing tests.

1. **The animation system.**
   - Add `three-vrm-animation` and the FBX loader to the bundle.
   - Build a clip loader for a git-ignored `ui/avatar/anims/` folder.
   - Build the layered mixer: idles that vary and never repeat back to back, crossfades, our layer on top.
   - Replace the sine-and-lerp movement with springs and noise, with eyes moving last.
   - She keeps today's procedural pose when there are no clips, so the repo still works without them.
2. **Lip sync.**
   - The Python analysis: vowel profiles taken from her voice clips, the mouth track, stress beats.
   - Track playback in the page, with the shaping rules.
   - Tests on synthetic and recorded vowels.
   - A side-by-side recording, old and new, for you to judge.
3. **Reactions and speaking gestures.**
   - The emotion model on each sentence.
   - Reaction clips and face poses, hand beats and nods on stressed words.
   - The thinking pose held too long.
   - Reactions to your message as it arrives.
4. **The mascot walks.**
   - The mascot brain, walking along the taskbar, the wider window and the moving cut-out.
   - Her eyes follow your mouse.
   - The look doc's behaviors (bored, away, busy, stalled, dragged).
   - Multiple monitors and display scaling.
   - Hiding when a fullscreen game is in front.
5. **Seeing and pointing.**
   - The `point_at` tool: OCR, then UI Automation, then a vision-model box.
   - Walk-to-target, then aim with the arm IK.
   - "Look, it's this one" moments when she answers about your screen.
6. **Later:** sitting on window title bars and the taskbar edge, climbing (Shimeji-style), and a seated idle.

### Stage 1 progress (2026-12-18)

**Built:**
- **The 3D bundle** gained the FBX loader and the animation mixer. Its entry file now lists every export
  the bundle actually had; the old entry had fallen behind the bundle.
- **`ui/anims.js`:**
  - converts a Mixamo FBX onto her VRM bones;
  - tells each clip's role from its file name;
  - skips a broken file without stopping her;
  - copies the hips' movement only from upright (Y-up) files.
- **`ui/avatar.js`:**
  - plays her clips by state, crossfaded, never the same clip of a kind twice in a row;
  - plays the thinking clip once and holds it;
  - slows her idles the longer she's idle.
  - Its own layer sits on top: springs instead of straight blends, smooth noise instead of sine waves, the
    head turning before the eyes, shoulders following slower, and a blink with big head turns.
  - With no clips she keeps the old hand-made pose, on the new springs.
- **`window.py`** lists `ui/avatar/anims/` for both pages (`animation_urls`).

**Tests:**
- clip naming, and the folder listing;
- a real FBX test clip that we made in Blender (`tests/fixtures/make_mixamo_test_clip.py`): after conversion her
  head turns exactly 30° and her forearm bends 60°;
- the state-to-clip switching.

**Real clips (2026-12-18).** 81 Mixamo clips were downloaded with a console script (`tools/mixamo/`). Each was
rendered on her model and sorted by eye. They live in `ui/avatar/anims/` with a role prefix
(`idle - Weight Shift Idle.fbx`); the ones that didn't suit her are in `anims/unused/`, which isn't loaded.

| Kind | Clips | How she uses them |
|---|---|---|
| idle | 5 | Her base, standing, every state except thinking (including while she runs a tool). Changes every 9–15 s; slows the longer she's idle. All made for her in Blender: settled on one hip (sixth pass), and four upright versions of her Mixamo idles (seventh pass) |
| fidget | 4 | A one-off every 25–50 s when idle: a cocky head turn (upright, eighth pass), and three made for her (sixth pass): an unimpressed glance, a cuff adjust, a glove check |
| think | 1 | Made for her in Blender (fifth pass). Played once and held at the moment her hand is nearest her chin |
| talk | 4 | A one-off gesture 0.4–1 s after she starts speaking, then every 1.5–3.5 s, over the idle. Upright versions of her Mixamo talk clips (eighth pass) |
| listen | 4 | A nod every 4–8 s, only while you're talking to her. Upright versions of her Mixamo nods, the nods half as deep (eighth pass) |
| react | 12 | Waiting for stage 3 (emotion model) |
| walk, sit, drag, lean, point, pose | 35 | Waiting for stages 4–5; not loaded yet, and not reviewed in detail |

- Talk and nod clips are 1–5 s long, too short to loop, so they're laid over a calm idle and blended in and
  out (0.35 s in, 0.5 s out) instead of replacing it.
- The first clip starts at full weight. Fading in from nothing showed her rest pose, a T-pose, for a moment.
- Loading the clips she uses (14 after the fourth and fifth passes) takes about 2 s in the window and 4 s in the mascot under software rendering.
- Checked on her model in both views through idle, listening, thinking and speaking: no twisted limbs, and she
  stays in frame. The hips move a little with the weight-shift idles; that reads as natural.

**Clipping fix (2026-12-18, `ui/body.js`).** On her model, every clip put her arms 6–13 cm inside her body, and
her hair passed through her shoulders and chest. Three causes:
- **Clips are made on Mixamo's slim mannequin.** The same joint angles on her, in a coat, put her hands inside it.
  - *Fix:* her body is measured from her own mesh when she loads: a cross-section every 4 cm along each spine and leg
    bone, coat included. The armpit and shoulder seams are left out.
  - *Fix:* after each clip frame, any arm that's inside her is turned out just enough: the shoulder clears the elbow,
    the elbow clears the wrist and hand. The correction is blended over all touching points and eased in time, so
    it doesn't jerk; her body's ends are rounded so a hand never hits an edge.
  - *Result:* every clip she uses is now 0–1.4 cm in, mostly 0–0.5. Idle and listening clips move exactly as
    smoothly as the originals; a fast gesture into her body stops at the coat.
- **VRoid gave her hair colliders only down to her waist, sized for her bare body.**
  - *Fix:* the measured sections become capsules her hair and coat tails collide with, and the hair strands keep
    2 cm of room.
- **Her hair from crown to shoulders is fixed rigidly to her head in the model.** Only the long strands below have
  spring bones, so every nod swung that curtain through her shoulders.
  - *Fix:* below her chin, the head's share of each hair vertex moves gradually onto her upper chest, so hair lying
    on her moves with her body.
  - *Result:* hair inside her body is down to about a fifth to a third, depending on the clip.

**Second pass (after trying it live):**
- **A held clip piled up.** three.js only writes a bone when the clip's value changes. While the thinking pose was
  held (also used while she runs tools and looks at the screen), the arm guard's correction stacked up frame after
  frame, pushing her arms out to about 48°, and her head lost the clip's pose. Now the clip's own pose is put back
  before the mixer runs each frame.
- **Hair when she looks down.** Her front strands are straight between their physics joints, so as her head tips
  forward they cut across the curve of her chest. Strands now keep 3.5 cm of room, and her head stops at 15° down
  from her chest, whatever the clip or her gaze asks.
- **Still there, from the model itself:** raising an arm high (hand to chin) folds the coat at the shoulder, and a
  bent elbow crumples the sleeve. That's how the VRoid coat bends. Fixing it means editing the outfit's weights in
  VRoid, or keeping clips away from high arm raises.

**Third pass (2026-12-18, root causes measured).** A test harness rendered each layer on its own from five
views and measured hair and arms against her real mesh. Several of the fixes above made things worse, so
they're gone:
- **Removed:** the arm guard (it held her arms 10–13° out, broke the thinking pose and doubled forearm
  jerk), the hair "settle" (more hair inside her in every clip, plus a crease), and the 15° head limit
  (front hair didn't improve).
- **One-off moves (talk, listen, fidget) now play on her upper body only.** Played full-body they slid her
  feet up to 35 cm and dropped her hips up to 6 cm during the fade, which whipped her hair. Now: 0.1 cm.
- **Fades always add up to full weight.** Interrupted crossfades used to dip to about half, so her T-pose
  leaked through.
- **A turned wrist is split half and half between forearm and hand.** Before, the whole turn sat on the
  wrist (up to 127°) and pinched it like a sweet wrapper.
- **Body capsules rebuilt as continuous 4 cm slices of her torso and legs, without the coat tails,** with
  2 cm of hair room. Her coat tails now collide with her hands and forearms.
- **Clips moved to `unused/`:** Asking A Question, Stretching Arms, Shoulder Shrug, Drinking, Female Standing
  Idle (it floats 5 cm). Then Cocky Lean Back and Asking A Question With One Hand: the lean comes from the hips,
  so on her upper body alone her head just dropped 28–31°. 21 clips are in use.
- **Upper arms are held further out (`ARM_OUT` in `ui/anims.js`), baked into every clip** so a held clip
  can't stack it up. Without it her hanging hands sat inside the coat's flare. It's a stopgap for this coat:
  lower it or remove it once the coat is narrowed in VRoid. (7° at first, 5° after the fourth pass.)
- **Still open:**
  - The thinking clip's chin hand stops at her collar, and its other hand touches the coat front. It needs
    a better-fitting clip.
  - Most hair that still passes through her shoulders and upper back is fixed to her head in the model
    itself. That needs edits in VRoid.

**Fourth pass (2026-12-18, after testing live).** Rendered in the window's own crop and measured:
- **Her long white front strands** (VRoid hair chains 03 and 04: four joints, no gravity, little drag) swung up
  to 29 cm across her chest with every head turn. Now drag 0.85 and gravity 0.4 (`calmFrontStrands` in
  `ui/body.js`): about half the swing in talking moves, a third less when idle. The stiff 0.046 strands are
  short ones by her cheeks, not these. Our capsules don't touch them, and frame rate wasn't the cause.
- **Hair flaring at her hips:** the hip and leg capsules, boxes with rounded sides, pushed the hair there 4–10 cm
  out and back. They're now 85% of her measured size for hair, at the cost of a little more of that hair
  sinking into her coat. Her widest side locks flare in the model itself.
- **Arms out 5°, not 7°:** 7 looked like a stiff A-pose; 5 still clears the coat in her calm idles.
- **Talking looks busier:** her first gesture comes 0.4–1 s after she starts speaking (was 1.2–2.5 s), then one
  every 1.5–3.5 s (was 3–6.5 s); her nod with her voice goes up to about 4.5° (was 3°).
- **Clips that didn't fit her moved to `unused/`:** Neck Rolling and Bored Idle (sporty stretches, a 61° arm
  swing), Weight Shift Idle and Neutral Idle (leaning back 11–12°), Breathing Idle and Unarmed Idle (arms 27–29° out,
  hips drifting 19 cm, a 52° look away) and Dismissing With Hand Forward (64° arm, 23° lean). 14 clips are in use:
  4 idles, 1 fidget, 4 talk, 4 listen, 1 think.
- **Still for VRoid:** her side locks flaring past her shoulders, the hair fixed to her head from crown to
  shoulders, the white strands' S-curve on only four joints, the open glove cuff, and the coat's flare at her hips.

**Fifth pass (2026-12-18, overnight).** Measured over all 14 clips in their states, against the start of the night:
- **White front strands:** they keep 5.5 cm of room from her body (`hitRadius` in `calmFrontStrands`). Their joints
  are 10 cm apart, and the straight line between two joints cut up to 2 cm into her chest and coat. Strand vertices
  inside her went from 6.4 to 0.5 on average (peak 98 to 24, deepest 2.2 to 1.3 cm), with no visible gap in the
  renders. More joints in the model wasn't needed.
- **A new thinking clip, `think - Thumb To Lip`:** thumbnail to her lower lip, fist under her chin, elbow down,
  her other arm relaxed.
  - Made by an optimizer on her own rig, then baked into a Mixamo FBX in Blender (scripts and notes in the
    git-ignored `ui/avatar/tools-think/`).
  - Compared with the Mixamo clip it replaces (now in `unused/`): arm contact with her body 217 to 22, sleeve deep
    in her coat 9.9 to 0, feet sliding 4.8 cm to 0.1 cm, hips dropping 1.1 cm to 0.
  - Her thumb rests 6 mm from her lip with her head turned as the page turns it for thinking.
- **She uses her idle while she runs a tool.** That state looks down at the screen, which put her face into the
  held thinking hand (her thumb was 1 cm inside her face).
- **Code fixes from an independent review:**
  - the body group is added to a hair chain's shared collider list once, not once per joint;
  - the wrist-twist split keeps forearm keys the hand track lacks, carries on past half a turn, and skips a hand
    with no length;
  - a model without hips or hands doesn't throw;
  - a one-off gesture fades within 0.5 s when her state changes;
  - no empty collider group is added when no body colliders were built.
  - without an idle clip she keeps the hand-made pose (before, she stood in a T-pose or stayed in the
    held thinking clip).
- **Checked and left alone:**
  - *The open glove cuff* is her gloved forearm seen up the sleeve. The coat is already double-sided.
  - *Narrowing the coat 3.5 cm at the hips* made no visible difference; her gloves already sit outside it.
    `ARM_OUT` stays 5°.
  - *The hair fixed to her head* that sits inside her collar and shoulders is hidden by them. Her spring-hair
    chains have no vertices inside her.
  - *Turning her side locks 5–8° inward* changed nothing measurable and almost nothing visible.

**Sixth pass (2026-12-18).** Two things seen in her real window:
- **Her long white front strands** (VRoid's freehand hair group 9: spring chains `J_Sec_Hair*_03`, her left, and
  `_04`, her right, in the `Hair001_(merged)_1` mesh):
  - **The problem:** only their lower third hung on springs. From her crown past her chin to mid-chest they were
    fixed to her head. That stiff part turned with her head, through her chest. A hand raised to her chin, as in
    thinking, went straight through it: nothing can push vertices fixed to a bone, and her model's own hand
    colliders are 2.8 cm balls at the wrist.
  - **The fix** is `springFrontStrands` in `body.js`, run each time she loads (the model file is unchanged).
    - Each strand gets three more joints from her chin down to its chain, and the vertices there are weighted
      along them.
    - Her forearms and hands get capsules the size of her sleeves and fist, which these strands collide with.
    - The joints near her chin keep 2.5 cm from her body, growing to 3.5 cm at her bust. A flat 3.5 cm cleared
      everything but held the strands 6 cm off her coat, a bow you could see from the side.
  - **Strand vertices inside her or her hand, before → after:**
    - idle 75 → 0;
    - talking 15 → 0;
    - listening 12 → 0;
    - her tool state 29 → 0;
    - thinking 25 → 4. All of the 4 is while her hand comes up (about 0.6 s); held, it's 0, against 25 inside her
      hand before.

    The strands hang about 4.7 cm off her coat (median), against 2.6–4.2 cm before, when they cut into it.
  - **Tried and left alone:**
    - other paths for the thinking hand (forward, or low and in front) made the raise worse;
    - fatter arm capsules gave a mixed result.
- **New clips, made for her in Blender** (scripts in `ui/avatar/tools-think/`). Each is built from planted frames
  of her Mixamo clips, with poses solved on her own rig.
  - **`idle - Settled On One Hip`:** an 18 s loop. Her weight is on her left hip; once a loop she half lets it go
    and settles back. Her head angle drifts and she breathes slowly.
  - **`fidget - Unimpressed Glance`:** half a beat of nothing, then a slow turn of the head to her right, a faint
    tilt and a small exhale through her shoulders, held, and back.
  - **`fidget - Cuff Adjust`:** her left cuff brought up; her right hand pinches it, tugs it straight once, and
    lets go.
  - **`fidget - Glove Check`:** her right hand comes up at her side, fingers curled toward her, and she looks down
    at it and turns it once.

  How they behave on the page:
  - The fidgets carry hints for her eyes (`ACCENT_EYES` in `avatar.js`): the clip turns her head, and her eyes
    get to the cuff, her hand or the side a beat later.
  - The idle and the three fidgets keep the strands off her (at most 4 vertices on average).
  - Her feet stay put (0.4 cm at most), and her hands touch her coat no more than in her other idles.
  - The lapel was left out: her white strands lie exactly where her hand would rest, so it would press them into
    her coat.

**Seventh pass (2026-12-19).** Two more things from clicking through every clip:
- **She slouched in her idles.** Measured over each loop against her rest pose (neck 7° forward of upright,
  shoulders 3 cm behind her upper chest), then checked in side renders with her hair hidden:
  - `Shifting Weight From Side To Side` craned her neck 15° and carried her shoulders 2 cm forward and 1.6 cm low.
    `Settled On One Hip`, built from it, inherited the same.
  - `Female Idle` leaned her head forward (neck 10°) over a rounded upper back.
  - `Standing Idle 2` dropped and rounded her shoulders; `Standing Idle` dropped her chin 3°, a downcast look.

  All four Mixamo idles are in `anims/unused/` now. In their place are four made for her in Blender: `Composed
  Still`, `Composed Easy Stand`, `Composed Weight Shift` and `Composed Look Ahead`. Each copies its Mixamo clip
  frame for frame (a key every 0.25 s). On top of that, a fixed correction fitted to that clip:
  - upper chest lifted 2–3°;
  - neck stacked over her chest (never pushed forward where it was already back);
  - chin level;
  - shoulders back 3–12° and up to 6° higher, with her upper arms turned back down by the same amount, so her
    arms still hang where they did.

  `Settled On One Hip` and her three Blender fidgets were rebaked with the same correction, so a fidget starts
  and ends in her new upright pose. A test now holds every idle to it: neck under 10°, shoulders at least 2.2 cm
  back, chin not down. Each of the four old idles fails it.

  The new idles put her arms into her coat less than the old ones: forearm and hand vertices inside it 765 → 86
  in the weight shift, 69 → 11 standing still. Her feet move no more than before.
- **Her white strands drifted through her brown hair.** Free to move since the sixth pass, they lay inside the
  brown lock beside them (VRoid chains `01` and `02`, from her temples) in 94% of moments, up to 1.2 cm in.
  - Hair in three-vrm only collides with collider shapes, never with other hair.
  - The upper strand is boxed in between her chest and that lock, with a few centimetres of room. Settings alone
    didn't help: stiffer springs, more drag, no gravity, less room from her body, a slimmer strand.
  - **The fix:** a 2.5 cm capsule along the first segment of each lock, which only that strand collides with.
    `addBodyColliders` puts her body ahead of it in the strand's list (the last collider wins): when she squeezes
    the strand, it ends up resting on her coat rather than inside the lock.
  - **Result:** white inside brown 15.3 → 2.2 vertices on average, in 4% of moments rather than 94%. The cost is
    a little more strand pressed on her forearm when her hand comes up (thinking 3.8 → 9.9 on average); her
    hand's peak is unchanged.
  - **Shortening them** (a build step on a copy, `coco.vrm` untouched) didn't help. Cut to her bust or her
    navel, the crossing was the same, since it happens in the top 30–50 cm. Cut at her collarbone or chin, with
    the strands fixed to her head again, the tips sat in her turtleneck collar. A bust-length preview is at
    `ui/avatar/coco-short-1.27.vrm`.
- **Still slouched:** her talk and listen clips (neck 15–16°, shoulders forward) and the cocky head-turn fidget
  (shoulders 1.5 cm forward). They play over her upright idles while she speaks or listens. Corrected in the
  eighth pass.

**Eighth pass (2026-12-19): hair physics.** Her model was re-exported with a smaller chest (front 14.6 → 13.5 cm
at chest height; nothing else changed), and her hair was rebuilt to move more naturally. The physics work was
split with Antigravity (two rounds, reviewed and measured here), then finished here.
- **What was wrong.** three-vrm steps her springs once per frame (30 fps, up to 0.1 s) and pushes a joint out of
  each collider in turn, so the last collider wins and a squeezed strand snaps. Only each segment's tail is
  tested. The strands' hit radius was padded and added to each collider's own radius. The springs started from
  her T-pose, so her hair jolted on load.
- **`createSpringStepper` (`ui/body.js`)** replaces `vrm.update`'s spring step in `avatar.js`:
  - fixed 1/90 s substeps, drag converted per substep, so hair moves the same at 30 and 60 fps;
  - a 1.2 cm cap per substep, so a clip switch or a hitch can't throw hair;
  - `settle(1 s)` on her first frame, from the pose she's in, before anything is drawn;
  - a soft collision pass for **all her hair**: each tail and segment midpoint is pushed out of every collider it
    touches at once (averaged by depth), a little per pass, with friction, so hair slides off her rather than
    snapping. A broad phase keeps each joint to the colliders it can reach (27 → 8 ms a frame in the test
    harness).
- **Her white strands** are re-rigged as one chain each, about 6.5 cm a segment, with radii measured from the
  strand mesh (0.8–1.5 cm), arm capsules and bust capsules measured from her mesh.
- **The guard along her brown lock** is now one-sided and soft: the strand is always pushed back to the side it
  rests on, never out the far side, and only gently (`GUARD_SOFTNESS`). It never pushes a strand into her body.
  The firm two-sided guard flicked a strand 7 cm in one frame when it got squeezed against her bust.
- **Her talk, listen and cocky clips** got the seventh pass's upright correction (neck 13–21° → 8°, shoulders
  back), and the nods were made half as deep. A 23° nod with the neck craned 15° read as a bow and threw her back
  hair into her coat. The Mixamo originals are in `anims/unused/`.
- **Measured** (old = before this pass, on the new chest):

  | | old | new |
  |---|---|---|
  | Hair jolt in her first second (brown, cm) | 5.3 | 0.4 |
  | Brown hair, worst frame-to-frame jerk (cm) | 2.5–3.6 | 0.2–2.8 |
  | White strand jerk while thinking (cm) | 5.8 | 1.9 |
  | Back hair inside her back, nod (avg / peak) | 45 / 125 | 34 / 120 (composed nod) |
  | Back hair inside her back, thinking | 51 | 32 |
  | White strand inside her, idle (avg / peak) | 2.2 / 27 | 5.9 / 42 |
  | White strand inside her, thinking | 9.9 | 38 (tucked between forearm and chest, hidden) |
  | White inside brown, idle | 2.0 | 11 (small spots near her shoulder) |
  | White strand off her chest (median, cm) | 3.9 | 5.3 |

- **Not as good as before:** a little more white hair crossing into her brown locks, and the white strands hang
  about 1.4 cm further off her chest. Her hand can pass through the strand tip in the weight-shift idle.

**Not fixed yet:** clips where her arms cross or wrap her (Standing Angrily) and the sit clips. Her measured hips
include the coat as it hangs while she stands, which is wrong once she sits. These are for stages 3 and 4.

**Adding clips.** Download from mixamo.com:
- format FBX Binary, **Without Skin**, 30 fps, no keyframe reduction;
- for walks, tick **In Place**;
- any Mixamo character works, since only the skeleton is used.

Put the files in `src/loop/ui/avatar/anims/`. Mixamo's own names usually say the role ("Breathing Idle",
"Thinking", "Talking", "Walking", "Pointing", "Sitting Idle"). Otherwise prefix the role:
`idle - Weight Shift.fbx`.

Roles: `idle`, `talk`, `think`, `listen`, `walk`, `point`, `sit`, `react`. For stage 1, pick clips that fit
her rules:
- **3–5 calm idles:** weight on one hip, no bounce, nothing cheerful;
- **1–2 thinking clips;**
- **2–4 talking clips:** hands low, no open palms;
- **1–2 nods or acknowledgements** for listening.

Walk, point and sit clips can come now too; they're used from stage 4.

## 5. Risks

- **Clip fit.** Mixamo clips are made on a different skeleton. Converting them can twist wrists or push arms
  through her coat and hair, so some clips will need small per-bone fixes or will be dropped.
- **Vowel detection on a made-up voice.** MFCC matching is proven on real voices. On her Pocket voice it's
  untested, so stage 2 starts with a measurement on her clips before building on it.
- **Window movement smoothness** and the cost of re-cutting her shape while she walks. Both are unknown on this
  PC until measured. The fallback is a looser outline of the walk cycle.
- **Her look isn't final.** The movement rules assume props (coffee cup, sunglasses) she doesn't have yet.
  Clips are chosen to work without them.

## 6. Decisions

Made by the user (2026-12-17):
- **Clips: Mixamo.** You download them with your Adobe login. They stay in the git-ignored
  `ui/avatar/anims/` folder and never go in the repo.
- **Reactions: the small local emotion model** on each sentence.
- **Noticing what you're doing: she asks once.** The first time the mascot would notice which app is in front or
  that you're idle, she asks. After a yes, she keeps noticing (titles and idle time only) until you turn it off
  in her window. A no is remembered too.
- **Roaming: two settings, "stays put" and "moves now and then".** "Now and then" is the default.
- **Pointing: also on her own** when she's answering about something on your screen, as well as when you ask.

The questions as they were put:

1. **Where her clips come from:**
   - Mixamo, downloaded with your Adobe login and kept out of the repo (recommended);
   - paid Booth VRMA packs;
   - procedural only, with no clips.
2. **How she knows what to react to:**
   - a small local emotion model on each sentence (recommended);
   - tags from her own model;
   - rules only.
3. **Noticing what you're doing:** is it OK for the mascot to keep track of which app is in front (window title
   and app name only, never logged, no screenshots) and of whether you're idle? That relaxes phase 7's
   "she only looks when asked" for titles. Screenshots, OCR and vision would still need you to ask.
4. **How much she roams:** a setting for "stays put", "moves now and then" (default) or "roams freely". In every
   setting she keeps away from where you're typing or clicking.
5. **Pointing:** should she only point when you ask ("show me where"), or also on her own when she answers
   about something on screen?

## Sources

- [three-vrm](https://github.com/pixiv/three-vrm/) and [VRM Animation (VRMA)](https://vrm.dev/en/vrma/);
  [VRMA tutorial with three-vrm-animation](https://note.com/npaka/n/nf632f283f89a)
- [VRoid's free VRMA set](https://vroid.com/en/news/6HozzBIV0KkcKf9dc1fZGW)
- [vrm-mixamo-retarget](https://unpkg.com/vrm-mixamo-retarget@1.0.3/README.md);
  [loadMixamoAnimation example](https://huggingface.co/spaces/VAST-AI/CharacterGen/blob/ff0340ed80051b813afa36537e2ced13e2709d6b/render_script/three-js/src/loadMixamoAnimation.js)
- [Mixamo FAQ](https://helpx.adobe.com/au/creative-cloud/faq/mixamo-faq.html);
  [Adobe staff post on redistribution](https://community.adobe.com/t5/mixamo-discussions/mixamo-faq-licensing-royalties-ownership-eula-and-tos/td-p/13234775)
- [uLipSync](https://github.com/hecomi/uLipSync), [wLipSync](https://github.com/mrxz/wLipSync),
  [HeadAudio](https://github.com/kyr0/HeadAudio),
  [Meta's viseme set](https://developers.meta.com/vr/documentation/unreal/audio-ovrlipsync/)
- [HeadTTS (Kokoro with phoneme timestamps)](https://unpkg.com/@met4citizen/headtts@1.0.0/README.md)
- [Shimeji-ee](https://github.com/gil/shimeji-ee), [MateEngine](https://github.com/shinyflvre/Mate-Engine/releases)
