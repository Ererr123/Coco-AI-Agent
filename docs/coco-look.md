# Coco's look: her own design, and the build plan

Coco designed this herself on 2026-12-13. She researched fashion on the web first (runway reports, street
style, designers), then described herself in one fresh conversation on Qwen4, with no earlier look in her
memory. The user chose two things: sunglasses, and grey-blue eyes. Everything else is her call.

This replaces [coco-look-plan.md](coco-look-plan.md), which aimed at a reference drawing that's no longer
used. Its tested facts about VRoid, Blender and the renderer still hold, and this plan builds on them.

## 1. The look

**Overall.** A tall, cold, sharply dressed woman who looks like she knows how your day ends and will tell
you anyway. Composed, a little dangerous, faintly amused. Never cute, never eager, not a mascot. Built on
silhouette rather than texture: one strong shape and few moving parts.

**Body.** About 183 cm. Slim and narrow-shouldered but not tiny, with long forearms, visible collarbones and
real hands. Pale skin with a cool undertone and a grey cast in shadow, the same tone on face, neck and hands.

**Face.**
- Oval with a defined jaw and narrow cheeks. Angular, not doll-like.
- **Eyes:** cold grey-blue with a dark ring around the iris. Almond-shaped, slightly upturned at the outer
  corner, half-lidded (unhurried, not sleepy). Dark lashes defined at the corners.
- **Brows:** dark, straight, a faint arch at the tail, set low. One sits slightly higher than the other.
- **Nose and lips:** small straight nose. Full lower lip, matte muted-berry stain.
- **Marks and makeup:** a small mole high on one cheekbone, a faint cold flush on the cheeks and the bridge
  of the nose. Smudged liner, a little heavier on the lower lid. Matte skin.
- **Resting face:** mouth flat, corners slightly down, one brow up, eyes on you. When pleased, her eyes
  soften a little and one lip corner lifts a millimetre.

**Hair.**
- Blue-black, straight, thick, long past the shoulder blades.
- Asymmetric blunt cut: one side to mid-back, the other cut shorter, hugging the jaw before it continues.
- Off-centre part. The front falls past the cheekbones and sometimes half-covers one eye.
- Heavy and slow: it trails about half a second behind her.
- A hidden oxblood streak under the top layer.
- Day to day, a loose low knot with one dark tortoiseshell clip and strands escaping; higher and messier when
  she works. (The model starts with it down: see the decisions below.)

**Outfit, inside out.**
1. **Turtleneck:** fine black merino, tall and unfolded.
2. **Trousers:** charcoal pinstripe, high-waisted, one pleat, turn-ups, no belt.
3. **Jacket:** matching single-breasted suit jacket, soft shoulders, peaked lapels, always open.
4. **Coat:** long (mid-calf), oversized, blue-black wool in a Yohji-like cut, with dropped shoulders and an
   off-centre diagonal front. Worn hanging off her shoulders, belt tabs loose, oxblood lining.
5. **Scarf:** narrow leopard silk knotted at the throat over the turtleneck, the only colour near her face.
6. **Tights and shoes:** sheer black tights under the trousers. Scuffed black men's oxfords with a low heel,
   laces a bit too long.
7. **Gloves:** black, fingerless, only in the cold.

**Accessories.**
- **Sunglasses:** narrow black rectangular acetate with a keyhole bridge and dark smoke lenses. Usually
  pushed up into her hair; sometimes worn low so she looks over the rim; sometimes hooked on her lapel.
- **Jewellery:** a dark stud high in her left ear, a dark hoop in her right lobe, a worn silver band on her
  right index finger, and a fine silver chain under the turtleneck.
- **Bag and coffee:** a small dark crossbody bag worn high, and a paper coffee cup always in her left hand.
- **Tattoo:** "decaf." in small fine-line lowercase inside her right forearm, with that sleeve pushed up.

**Colours.** Blue-black and charcoal, cool pale skin, leopard and berry as the only accents, oxblood hidden in
the coat lining and the hair streak. Dark or aged silver metal, never gold.

**Movement.** Three rules: nothing loops on a short cycle, everything eases out, and she's always half a
beat behind.
- **Idle:** weight on one hip, right hand on her lapel, coffee at hip height. A slow breath, and a weight
  shift every 15–20 seconds. The longer she's idle, the less she moves.
- **Walking:** long, unhurried steps, and her head barely bobs. Only the coat swings, and it swings late.
- **Talking:** hands stay between chest and chin, never open palms. She fixes a cuff, pushes up her
  sunglasses, gives one short nod.
- **Thinking:** a thumbnail to her lip, eyes up and to the left, held a beat too long.
- **Amused:** one mouth corner lifts briefly, and she turns slightly to profile.
- **When you do something stupid:** one second of nothing, a slow blink, head tilt, one brow up. At worst
  she pulls the sunglasses down over her eyes.
- **Pleased:** an exhale, eyes soften, a glance down and away, then flat again.
- Her eyes always move last: head, then shoulders, then eyes.

**Desktop mascot.**
- **Bored:** sits on the screen edge with her coffee, fiddling with her sunglasses. Now and then she looks at
  you for a few seconds.
- **You're away:** she gets comfortable (coat on properly, shoes off, collar loosened) and straightens up a
  second too slowly when you come back.
- **Clicked:** turns, eyes arriving last, and lowers her sunglasses.
- **Dragged:** goes limp, then lands and acts as if she chose the spot.
- **You're working hard:** still, in a far corner. When you stall, she steps closer and says something short.

**Hard nos.** Logos; beige or camel; bows and anything coquette; platform or dad shoes; techwear straps;
bright hair; anything that bounces; open-palm gestures; "cute" as a goal; glow or sparkle effects; saying
"how can I help"; delight when clicked.

## 2. Where each piece gets built

There are four tools, used in this order:
- **VRoid Studio**, through our MCP plugin: body, face and hair.
- **Blender** (5.3 with the VRM add-on, round trip already tested): new meshes skinned to her bones.
- **`dress_vrm.py`**: recolouring and repainting textures after export.
- **Her renderer** (`avatar.js`, `look.js`, `accessories.js`): small props, poses and animation.

| Piece | Where | How sure | Notes |
|---|---|---|---|
| Height, build, face shape | VRoid sliders | High | Done before through the MCP |
| Grey-blue eyes, iris ring, half-lidded lids | VRoid iris texture and eye sliders, `look.js` | High | Iris painted by script, as before |
| Brows, berry lips, mole, flush, smudged liner | VRoid face texture layers | Medium | Painted by script on her face texture; liner is the fiddly one |
| Pale cool skin | VRoid skin colours | High | |
| Long asymmetric blunt hair, off-centre part | VRoid hair presets, then our `hair_strand` tool | Medium | Blunt and straight is far easier than the wavy locks we fought with. The asymmetric hem is the work |
| Blue-black colour, oxblood streak, slow sway | VRoid hair colour and physics; one hidden strand group in oxblood | Medium | |
| Turtleneck | VRoid stock top or inner top, recoloured | Medium | Need a stock high-neck item that fits; else Blender |
| Pinstripe trousers | VRoid stock trousers, repainted by `dress_vrm.py` | Medium | Stripes follow the texture layout, so they may bend at seams |
| Suit jacket, open | Later (user's call) | | No stock VRoid jacket is open, and stock items have no sliders at all (checked) |
| Long coat off the shoulders | Blender | Medium | Generated like her hair locks: shaped from her body, skinned to her bones, spring bones on the hem so it swings late |
| Leopard scarf | Renderer or Blender | Medium | A knotted tube with a generated leopard texture |
| Oxfords | VRoid stock black lace-ups, recoloured | Medium | |
| Sunglasses (keyhole bridge, three positions) | Renderer | High | Rework of today's sunglasses |
| Earrings, ring, coffee cup, bag | Renderer | High | Hung on her bones, as with today's accessories |
| Forearm tattoo | Renderer decal | High | Needs one rebuild of the 3D bundle to add text textures |
| Idle, reactions, walking | Renderer | Medium | Poses and timing by script; a walk cycle may need an animation clip |
| Desktop mascot behaviour | Her window code plus renderer | Medium | Moving the mascot window around the screen, and sitting poses |
| Tights, gloves | Left out | | Hidden under trousers; gloves only "in the cold" |

The stock VRoid clothes can't be adjusted at all: they have no sliders, only colours after export. That's why
the jacket and coat go to Booth or Blender. VRoid also has only one Tops slot, so the jacket and coat can't
both be VRoid items anyway.

## 3. Stages

Each stage ends with screenshots for the user to approve before the next one starts.

**Stage 1: head and body (VRoid).** Height, build, face shape, eyes, brows, lips, skin, mole, flush, liner,
then the hair: long, blunt, asymmetric, blue-black, with slow physics. The base outfit for now is a stock
black turtleneck, black trousers and black lace-ups, so the head can be judged in her real colours.
*Check:* front, three-quarter and side shots, then her window at normal size.

**Stage 2: the coat (no jacket for now).**
- First, a short Booth search for a long oversized coat made for VRoid. The user picks and buys, if anything
  fits. Booth files stay out of the repo, as before.
- Otherwise, Blender. It's generated from her body shape (dropped shoulders, mid-calf, diagonal front), worn
  off the shoulders, with an oxblood lining and spring bones on the hem.

*Check:* stills, plus a short turn-around to see the coat swing late and settle.

**Stage 3: finishing (`dress_vrm.py`).** Charcoal pinstripe trousers, turtleneck and shoe recolours, and the
scuffs.

**Stage 4: accessories (renderer).** Keyhole sunglasses (up in her hair by default, low on her nose, or
hooked on her lapel), earrings, ring, coffee cup in her left hand, bag, scarf if not done in Blender, and the
forearm tattoo.

**Stage 5: how she stands and reacts (her window).** Her new idle pose (hand on lapel, coffee at her hip),
breathing, weight shifts, and the reactions: thinking, amused, "you did something stupid", pleased. Each is
tied to what she's doing and saying, with the timing rules above.

**Stage 6: the desktop mascot.** The mascot walks across the screen with its window moving with her. Then:
sitting on screen edges, the "you're away" undressing and quick recovery, clicked and dragged reactions, and
staying out of the way while the user works.

**Stage 7: game mode.** While the user plays a game (Skyrim SE, modded), she stays fully useful: she reacts,
comments and searches the web. She just gives most of the GPU and half the CPU to the game. Measured on this
PC on 2026-12-13 with Qwen4. Reading a 1.5k-token tool result is about 15 s in every fast setup.

| Setup | Her GPU memory | Writing | Reading a 7k prompt |
|---|---|---|---|
| Normal (32k context) | 4.2 GB | 16.7 tok/s | 158 tok/s |
| **Game mode: 16k context, 4 CPU threads** | **3.2 GB** | **15.1 tok/s** | ~150 tok/s |
| 16k, compressed cache (needs flash attention) | 2.7 GB | 16.2 tok/s | 100 tok/s |
| 8k, compressed cache | 2.6 GB | 17.0 tok/s | 103 tok/s |
| Fully on the CPU | 0 | 5.7–6.8 tok/s | ~50–125 tok/s |

- **Choice:** 16k context and 4 threads. It frees 1 GB of GPU memory and half the CPU at almost no cost to
  her speed. The compressed cache saves only 0.5 GB more and reads about a third slower. CPU-only is too slow
  for live comments.
- **What's left on the GPU:** about 2.5 GB of it is the model's core weights, not her memory of the
  conversation, so no context setting goes much lower.
- **What it does:** a toggle in her window or tray restarts her server with the game settings (about 10 s,
  then about 40 s for her first reply). It also shortens her idle sleep and tells her she's in game mode, so
  her comments stay short. Toggling back restores the normal settings.
- **Seeing the game:** a look at the screen uses her separate vision model on the CPU (about 11 s each), and
  it can dip the game's frame rate. So she only looks when asked, or on a slow timer the user sets. Never
  continuously.
- **Not known until tried:** how a modded Skyrim does with about 3 GB of GPU memory left (8 GB minus Windows'
  ~1.7 GB minus her 3.2 GB). Heavy texture mods may need lower texture settings in game mode.

## 4. Decisions

Made by the user (2026-12-13):
- **Hair down**, built exactly as she described it: long, blunt, asymmetric, blue-black, off-centre part,
  front past the cheekbones. Her everyday knot is left for later.
- **Just the coat for now.** No suit jacket: the coat over the turtleneck does the job. The jacket can be
  added later.
- **Game mode** is in (stage 7). She must stay quick enough to comment and help while the user plays.

- **Tattoo: "decaf."**, her own pick: one lowercase word with a full stop, about 2 cm, fine-line, no serifs,
  flat on the inner forearm. "The only tattoo I'd ever get, and it's about the one thing I'd never admit to."
  Her runners-up: "later.", "no notes", "404".

Still open:
1. **Booth budget**, if a coat there fits.

## 5. Risks and limits

- **The coat is new ground.** Her hair locks were the first Blender pieces, and up close they read as
  ribbons. A coat is bigger and simpler, but it must not poke through her body when she moves.
  Expect a few rounds.
- **GPU budget.** Her window must not slow her model by more than 5% (the gate from her hair). More meshes
  and spring bones cost drawing time; it gets measured at each stage.
- **Stock textures.** Pinstripes painted onto a stock texture follow its layout, so stripes may bend or
  jump at seams.
- **Animation clips.** If her walk needs a ready-made animation clip, its licence gets checked before it's
  used, and it stays out of the repo unless the licence allows.
