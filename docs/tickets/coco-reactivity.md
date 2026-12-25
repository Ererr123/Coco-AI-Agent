# Ticket: Coco reactivity (varied, event-driven, in-character movement)

Branch: `coco-movement`. Paths are relative to `src/loop/` unless stated. Line numbers are from the working tree on 2026-12-24, including uncommitted changes.

## Goal
Coco stops repeating the same few behaviours, uses the clip roles she already loads, and reacts to desktop and conversation events. She stays composed, dry, unhurried, half a beat behind, eyes last (`docs/coco-look.md`, "Movement").

## User story
As Coco's user, I want her body to respond to what I and the desktop are doing, with varied and restrained movement, so that she feels present and not like a loop.

## Diagnosis
`qa` should reproduce D1 to D5 before they are fixed.

| # | Finding | Where |
|---|---|---|
| D1 | **Perch does not stick.** `perch_on_window` moves the window without telling the loop or brain. The next tick treats it as a drag, and the brain sets y to the floor while the sit clip keeps playing. | `window.py:831-839, 864, 979-980`; `mascot_brain.py:107-115, 125` |
| D2 | **Reaction clips cross emotions.** `pickFrom(matches, "react")` uses one bag key, and a non-empty bag is popped without looking at `list`. | `ui/avatar.js:196-209, 561` |
| D3 | **Bored actions and autonomous perch are rare.** "bored" needs a roam target within 120 px (about 15% of roams at 1920 px, by arithmetic). After a walk the next roam is 22-42 s away. `BORED_SECONDS` only schedules the first. Perch is 1 of 11 bag entries. | `mascot_brain.py:142-143, 153, 164-170`; `window.py:877-900` |
| D4 | **The bored bag has no fidgets.** 5 unprompted reactions, 4 sits, 2 `stand()` (invisible when already standing), PERCH. | `window.py:881-893` |
| D5 | **Talk gestures are cut off.** `turn()` calls `idle_state()` when generation ends, `end_reply` does not wait for audio, and `_speaking_watch` only reports changes. | `window.py:269-304, 721-731`; `speech/session.py:243-254` |
| D6 | **No talk or reply reactions without voice.** "speaking" only comes from `_speaking_watch`, and reply emotions only from voice tracks. | `window.py:281, 727, 758-763` |
| D7 | **Listen clips almost never play.** They need detail `"talk now"`, sent only by the Talk button. Wake word and conversation mode send `"wake"` or `""`. | `ui/avatar.js:272-275`; `window.py:225-229, 576-581` |
| D8 | **Point clips are never used.** `App.point_at_screen` has no caller. | `window.py:942-958` |
| D9 | **Sits repeat and don't end.** `sit()` defaults to "hands resting" (away, perch, typed command), and the sit base never rotates. A bored sit lasts until a walk or a `stand` pick. | `ui/avatar.js:390, 592-606`; `window.py:874, 926, 980` |
| D10 | **Return is abrupt or missed.** `stand()` is immediate with no greeting, and only fires for away to idle. Away to hidden to idle leaves her seated. | `window.py:873-876` |
| D11 | **Mascot gaze is locked to the cursor.** `customGaze` is never released, so idle glances never run. | `window.py:903-905`; `ui/avatar.js:344-347` |
| D12 | **Eyes arrive first.** They start 0.22 s after the head but use spring omega 9 against 4.5, settling at about 0.75 s against 1.05 s (calculated). | `ui/avatar.js:59, 349-352` |
| D13 | **Reactions have no restraint.** No delay or cooldown, and each tagged sentence cuts the current clip dead. Any typed line ending in "?" triggers the one Curious Tilt clip. | `ui/avatar.js:553-569`; `window.py:525-533`; `speech/emotion.py:40-41` |
| D14 | **Talk gestures are too dense.** 4 clips, 1.5-3.5 s apart. | `ui/avatar.js:53` |
| D15 | **Body commands can't reach the mascot.** Only typed text is routed. Typing needs the main window, where `_mascot_hwnd()` is 0, so "perch on" returns False. Speech is not routed. | `window.py:525, 773-780, 908-940` |
| D16 | **Desktop events are mostly ignored.** No foreground-change signal. Drop, fullscreen exit, notices, tool failures and approvals get no body reaction. | `mascot_brain.py:29-42`; `window.py:380-405, 841-853` |
| D17 | **Fidgets are not gated on posture.** Only `state` is checked, so a standing fidget can layer over walking or sitting. | `ui/avatar.js:272-275, 400-408` |
| D18 | **Turn clips are effectively unused.** The brain never changes direction mid-walk; only typed commands do. | `mascot_brain.py:145-175`; `ui/avatar.js:237-247` |

Already in place, not to be redone: per-role shuffle bags, the bored bag, `BORED_SECONDS = 18`, the walk start/stop/turn state machine.

## Inventory
Clips at the top level of `ui/avatar/anims/` (`unused/` is not loaded).

| Role | Clips on disk | Trigger today | Gap |
|---|---|---|---|
| idle (6) | Composed Easy Stand, Look Ahead, Still, Weight Shift, Left Hand On Hip, Settled On One Hip | Base for most states, rotates | None significant |
| fidget (4) | Cocky Head Turn, Cuff Adjust, Glove Check, Unimpressed Glance | idle: first 15-30 s, then 25-50 s or longer | D4, D17 |
| talk (4) | Composed Dismiss, Head Shake, Side To Side, Thoughtful Nod | speaking | D5, D6, D14 |
| listen (4) | Composed Acknowledge, Agree, Nod, Unhurried Nod | listening + "talk now" | D7 |
| react (9) | Brief Nod Greet, Curious Tilt, Dry Chuckle, Sarcastically Looking Away, Sarcastically Nodding Yes, Head No Annoyed, Head No Dismissively, Sighing In Relief, Whatever | Typed text, voiced sentences, bored bag | D2, D13, D16 |
| point (3) | Casual Point Left, Right, Subtle Side Point | Nothing | D8 |
| sit (8) | Hands Resting, Cross Legged, Impatiently Waiting, Talking, Talking 2, Standing To Sitting, Sitting To Standing, Little Girl Swinging Her Legs | away, bored bag, perch, command | D9. Talking clips and transitions never play. Little Girl is off-brand and should stay unused |
| walk (5) | Composed Walk, Start, Stop, Turn Left, Turn Right | Roam, command | D18 |
| think (1) | Thumb To Lip | thinking | Matches the look doc; no change |
| perch_on_window | uses sit | bored bag, command | D1, D3, D15 |
| gaze | n/a | state targets, cursor, fidget eye hints | D11, D12 |
| pose (5), drag (6), lean (1) | present | Never loaded (`ui/avatar.js:58`) | Not in the user's list (Q1) |

## Acceptance criteria
"Test" means Python `unittest` or Playwright with injected or faked clock and RNG, no real window or mic. Tests must run without the git-ignored `coco.vrm` and `anims/` (synthetic VRM and stand-in clips, or exported pure functions); real-asset checks may skip. Numbers are PM proposals, kept as named constants.

### Must
1. [ ] **Perch holds.** After `perch_on_window`, with faked OS helpers and 5 s of ticks, the window stays put and the brain never reports `dragged`. (D1)
2. [ ] **Perch ends cleanly.** It lasts 30-90 s, then she returns to the floor standing. A real drag, fullscreen or away ends it at once. (D1, D9)
3. [ ] **Reaction matches emotion.** Over 200 seeded reactions across all six tags, every clip is in that tag's hint list, and a multi-clip tag plays all before repeating. (D2)
4. [ ] **Reaction restraint.** A reaction clip starts 0.3-0.8 s after its event, at most one per 12 s, the same clip not twice within 60 s. Suppressed ones are dropped, not queued (the face may still change). (D13)
5. [ ] **Speaking survives end of generation.** With a fake voice still busy when `turn()` ends, the last state sent is `speaking`; once idle it becomes idle or listening. (D5)
6. [ ] **Talk restraint.** Over 60 simulated seconds of speaking, gaps between gestures are at least 5 s, at least one plays, and none repeats back to back. (D14)
7. [ ] **Autonomous cadence.** Over 30 simulated minutes, user active but not interacting: autonomous actions (fidget, sit, perch) are 30-150 s apart; fidget, two or more seated clips and perch each occur; no back-to-back repeats; no reaction clip without an event; no `stand` while standing. (D3, D4)
8. [ ] **Sits end and vary.** An autonomous sit ends itself after 20-90 s. While away, the seated clip changes every 60-180 s among Hands Resting, Cross Legged and Impatiently Waiting. Little Girl is never selected. (D9)
9. [ ] **No fidgets while walking or seated.** (D17)
10. [ ] **Slow return.** `stand` is sent 0.8-1.5 s after first activity, then at most one greet nod (one greet per 10 min), even if fullscreen came between. (D10)
11. [ ] **Gaze releases.** The cursor holds her gaze only while it moved in the last 4 s, for at most 8 s at a stretch; then `gazeTo(null)` is sent once and her own glances resume. (D11)
12. [ ] **Eyes arrive last.** For a step change in gaze goal, eyes reach 90% later than the head. Fidget eye hints still work. (D12)
13. [ ] **Point has a trigger.** "point at this", "point at that" or "point here" (typed or spoken) aims a point clip at the cursor; left and right pick different clips; gaze arrives after the arm starts. (D8)
14. [ ] **Spoken body commands work on the mascot.** Spoken "sit down", "stand up", "perch on a window" or "stop walking" performs the action. Matching is the whole utterance (optionally with "Coco" or "please"), so "how do I stand up a server" does nothing. The agent still receives the message. (D15)

### Should
15. [ ] **Listen when addressed.** A listen clip plays on wake word and Talk now, at most one per 8 s, never while merely waiting or in a silent open conversation. (D7)
16. [ ] **Text and muted replies move.** While a reply streams without voice, talk gestures follow criterion 6, with at most one reply-emotion reaction under criterion 4. (D6)
17. [ ] **Foreground change.** On a change (handle comparison only, her windows excluded) she glances after 0.5-1.5 s, eyes and head only, at most once per 60 s. Ten changes in 5 s give at most one glance. (D16)
18. [ ] **App events.** A notice gets a greet nod, an approval request a curious tilt, a failed tool a sigh or annoyed shake, all under criterion 4. A successful tool gets nothing. (D16)
19. [ ] **Drop.** After a drag, nothing for 1-2 s, then at most one fidget and no reaction clip. (D16)
20. [ ] **Reactions ease.** A reaction interrupting an accent crossfades it out over at least 0.25 s. (D13)
21. [ ] **Seated clips.** Sitting and standing play the transition clips (except on walk or drag interrupt), and a Sitting And Talking clip is used when she speaks seated. (D9)
22. [ ] **Turn clips.** Roaming reverses mid-walk on at most 1 roam in 5, with the matching turn clip. (D18)

### Regression
23. [ ] `test_mascot_brain`, `test_window`, `test_window_edges`, `test_screen_point`, `test_emotion`, `test_avatar_page`, `test_mascot_page` and `test_window_page` pass. Fullscreen still hides her, away still starts at 5 min, fps caps are unchanged.

## Dependencies / risks
- Much uncommitted work is in the same files. Build on it.
- `avatar.js` uses `Math.random` and `performance.now` inline, so it needs a small test seam.
- The GPU belongs to the language model: no new per-frame work of note, no faster polling.
- Body calls come from several threads. Shared cooldown and posture state needs one owner and a lock.
- Cooldowns split between Python and JS can drift.
- The mascot is paused while the main window is up; events then must not replay later.
- Passing tests don't show it looks right. The user should watch her for a few minutes before this is called done.

## Privacy
- Triggers may use only coarse local signals: foreground handle changed, idle seconds, fullscreen, cursor position, window rectangles.
- No new reading, storing or logging of window titles or content. `window_edges.py:166-174` already reads titles in memory; do not log or pass them on.
- Desktop events are never sent to the model or added to the Activity panel.

## Out of scope
- No change to `coco.vrm` or anything in `anims/` (no new, renamed or edited clips).
- No new models, dependencies or LLM tools.
- No persona, prompt or `memory.md` changes.
- No commit or push. No reverting uncommitted work.
- No rewrite of the brain, mixer, physics, lip sync or window shaping.
- No pointing at named things on screen, and no agent-driven pointing.
- No loading of `pose`, `drag` or `lean` clips (pending Q1).
- No click-through, props or other look-doc behaviours.
- No new emotion classifier and no tuning `emotion.py` to satisfy tests.

## Handoff to `architect`
Design the smallest change that meets the criteria. One small pure "director" (clock and RNG injected) owning posture, cooldowns and event-to-action choice is an option, not a requirement.

1. D1: how does the brain learn about a perch (a `perched` state with its own x, y and expiry)? What if the window under her moves, minimizes or closes?
2. Where do cooldowns live, Python or `avatar.js`? Voiced, typed and app events must share one budget.
3. D5: is it enough for `idle_state()` to respect `speaker.idle`? Check the stop button, mute mid-reply, and the gap before first audio.
4. D7: does `on_wake` in `speech/listen.py` serve as the wake signal? Is there a cheap "user is speaking" signal?
5. D12: slow the eye spring, lengthen the lag, or both? Keep fidget eye windows and the big-turn blink correct.
6. Check in a render whether react and talk clips look wrong over a seated base; if so, block them too.
7. Check that sit transitions line up with the seated loops and window position, both perched and on the floor.
8. `mascot.html` does not keep the last state before the avatar loads, unlike `app.js`. Does it matter?
9. Typed "walk around" leaves the main-window bust walking until "stop walking". Fix only if it falls out of the design.

## Open questions for the user (none block Must items)
- **Q1.** Should a follow-up use the `drag`, `pose` and `lean` clips, for example drag clips while you carry her?
- **Q2.** Is pointing at the cursor enough for now, or should she later point at named things?
- **Q3.** Is at most one glance per minute on window switching about right, or should she ignore it?
