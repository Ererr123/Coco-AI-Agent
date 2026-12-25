# Design: Coco reactivity

Ticket: [coco-reactivity.md](../tickets/coco-reactivity.md). Branch `coco-movement`, built on the uncommitted work in the tree. Paths are relative to `src/loop/`. Nothing here has been run or rendered; items marked **[look]** need a visual check.

## 1. Design summary

Three owners, one job each. `MascotBrain` (Python) owns where she is, whether she stands or sits, and when she does something unprompted. The avatar page (JS) owns which reaction, talk or listen clip plays and all of their cooldowns. `Core` owns the conversation state. No budget is kept in two places.

There is one new file, `ui/moves.js`: small pure functions that make the JS timings testable without a model. Python needs no new module. Every Must item is in. Two Should items are cut: the sit transition clips (half of 21) and mid-walk turns (22).

## 2. Data flow

```
 typed text ---- Api.send -----+                          +-- mascot.html --+
 voiced sentence -- _mouth ----+-> Core.react(tag) -> outbox -> receive()   +-> avatar.react -> gate (moves.js)
 notice/approval/failed tool --+   (App.post adds these)  +-- app.js -------+   paused page: dropped
 wake word, Talk now ------------> Core.addressed() -> outbox -> receive() ---> avatar.listen -> 8 s gap

 typed or spoken command -> App.handle_body_command -> parse_body_command
      mascot up -> brain.command / perch_on_window     (under _body_lock)
      main up   -> main page only, as today

 OS polls -> Observation -> brain.step (under _body_lock) -> Decision -> _mascot_tick -> _js, only on a change
```

## 3. Who owns what

| Budget or state | Only owner |
|---|---|
| Position, standing/sitting/perched, seated clip, roams, autonomous actions, drop fidget | `MascotBrain` |
| Cursor gaze hold and rest, foreground glance, slow rise, 10 min return greet | `MascotBrain` |
| Reaction delay, 12 s gap, 60 s same-clip gap, clip choice | `avatar.js`, through `createReactGate` |
| Talk gesture spacing, listen 8 s gap | `avatar.js` |
| Idle fidgets in the main window | `avatar.js` schedule (`fidgets: true`, the default) |
| Idle fidgets on the mascot | `MascotBrain`; the page passes `fidgets: false` |
| Conversation state | `Core.last_state` |

**Locks.** `App._body_lock` (a plain `threading.Lock`) guards `App.brain` and `App._perch`. Hold it only around `brain.step/perch/command/reset`. Never hold it across `_js`, `move_window`, `show`/`hide` or window enumeration, and never take it twice on one thread. JS is single-threaded and needs no lock.

**Dropped, never replayed.** Exactly one page is unpaused at a time. `react`, `listen`, `fidget` and `pointAt` return `false` and store nothing while `paused || document.hidden`. `pause(true)` also clears a pending reaction. When fullscreen hides her, Python now also sends `coco.pause(true)`, and `coco.pause(false)` when she is shown again. That way dropping doesn't depend on whether `hide()` sets `document.hidden`, which I could not verify. It also stops any drawing behind a game.

**Accepted limit.** The reaction gate is per page, so switching windows within 12 s can allow one extra reaction.

## 4. Answers to the handoff questions

1. **Perch.** `perch_on_window` no longer moves the window. It picks a spot and calls `brain.perch(x, y, now)`. The next tick moves the window and records the position, so it can't look like a drag. The brain holds a `perched` state with its own x, y and expiry. If the window under her moves, minimizes or closes, its rectangle no longer matches, and she returns to the floor standing. She doesn't follow it: that would be more code for a rare case.
2. **Cooldowns.** Reactions live in JS. The page chooses the clip, so it is the only place that can enforce "same clip not twice in 60 s", and every source already ends at `react()`.
3. **D5.** Respecting `speaker.idle` is nearly enough. `Speaker.say()` clears `idle` when a sentence is queued, so the gap before first audio already counts as speaking. Stop and mute call `speaker.stop()`, which sets `idle`. One race remains: `turn()` can send `speaking` just after the watcher sent `idle`. The watcher corrects that on its next 0.2 s poll (5.2).
4. **D7.** Yes. `on_wake` fires for the wake word and for `listen_now()`. `VoiceSession._woken` gets a small `on_awake` hook. A cheap "user is speaking" signal exists (`listener.vad.is_speech_detected()`), but nothing here needs it.
5. **D12.** Slow the spring and keep the lag: eye omega 9 to 5, `EYES_LAG` stays 0.22 s. At 30 fps the head reaches 90% at about 0.93 s and the eyes at about 1.07 s (calculated). A longer lag would leave her eyes stuck on the old spot. While a fidget clip with eye hints plays, omega stays 9, so those authored windows don't change.
6. **Seated accents.** Blocked: no react, talk, listen or fidget clip over a seated or walking base. These clips carry standing spines and arms, and I can't render the mix to prove it looks fine. The face still changes. Pointing is allowed over a sit, because the user asked for it **[look]**.
7. **Sit transitions.** Cut. The seated loops keep their own hip offset, so lining up both transitions on the floor and on a perch needs visual tuning. The 0.7 s crossfade stays.
8. **Last state before the avatar loads.** It matters: the mascot window is created while she may already be speaking or sitting, and those calls are lost. `mascot.html` keeps the last state, seat and pause, and `hello()` returns the current state.
9. **"Walk around" in the main window.** Unchanged. It doesn't fall out of this design.

## 5. Backend contracts

### 5.1 `mascot_brain.py`

```python
@dataclass
class Observation:            ## existing fields, plus
    busy: bool = False        ## Core state is thinking, tool, speaking or waiting
    perch_ok: bool = True     ## the window under her is where it was
    foreground: int = 0       ## handle; 0: none, the shell, or one of her own windows
    fg_x: int = 0             ## centre of that window
    fg_y: int = 0

@dataclass
class Decision:               ## existing fields, with these changes
    state: str                ## idle, walk, bored, sit, perched, away, dragged, hidden
    gaze: tuple[float, float] | None     ## None: released, her own glances
    sit: str | None = None               ## seated clip hint; None: standing
    cue: tuple[str, str] | None = None   ## this tick only: ("fidget", hint), ("perch", ""), ("react", "greet")

class MascotBrain:            ## constructor unchanged
    def step(self, obs, dt) -> Decision: ...
    def perch(self, x: int, y: int, now: float) -> None: ...
    def command(self, kind: str, now: float) -> bool: ...   ## sit, stand, stop, walk, left, right
    def reset(self, x: int, now: float) -> None: ...        ## the mascot was just shown

class Bag:                    ## shuffle bag: all items before any repeat, no repeat across a refill
    def __init__(self, items, rng): ...
    def pop(self) -> str: ...

def parse_body_command(text: str) -> str | None: ...
    ## sit, stand, stop, walk, left, right, perch, point
def foreground_window() -> tuple[int, int, int]: ...        ## (handle, centre x, centre y) or (0, 0, 0)
```

`foreground_window` uses the module's private `_user32`. It returns zeros for this process's own windows (`GetWindowThreadProcessId` against `os.getpid()`) and for the shell classes `is_foreground_fullscreen` already skips. It never reads a title.

**Bags.** Actions: `fidget ×3, sit ×2, perch ×1`. Fidget hints: `cocky, cuff, glove, glance`. Seat hints: `hands resting, cross legged, impatiently`. Sits, perches and away share the seat bag, so a seated clip never repeats back to back.

**Order inside `step`:**
1. **Fullscreen.** End any perch or sit at once, except an away sit, which is kept for the slow return. Cancel a pending rise, greet or glance, and forget the foreground and cursor baselines. Return `hidden` with no gaze and no cue.
2. **Dragging.** As today, plus: end perch and sit, cancel pending events.
3. **Just dropped.** As today, plus: one fidget after `DROP_PAUSE`.
4. **Away.** End a perch. Sit with a clip from the seat bag, changed every `SEAT_CHANGE`. Gaze is `None`.
5. **First active tick after away.** State is `idle` but `sit` keeps its value, and `sit_until = now + RISE_DELAY`. When it passes, `sit` becomes `None`. The greet cue follows `GREET_AFTER_RISE` later if the last return greet is older than `GREET_GAP`. Because the away flag survives fullscreen, this also covers away, hidden, idle.
6. **Seated or perched.** Hold until `sit_until`, or until `perch_ok` is false. Then stand on the floor, set the next action to `now + ACTION_GAP`, and hold the next roam for at least `ROAM_AFTER_SIT`. No roam or action starts while seated. A sit that lasts long enough also changes clip every `SEAT_CHANGE`.
7. **Busy.** Start nothing; push the next action and roam to at least `now + BUSY_GRACE`, and cancel a pending drop fidget. A walk already under way finishes.
8. **Walking.** As today, with gaze `None` (the page ignores it while walking, and today it is sent on every step). On arrival, the next action is at least `ARRIVE_SETTLE` away, so the stop clip finishes first.
9. **Action due.** Pop the action bag. A fidget sets `bored_until = now + BORED_HOLD_S` (state `bored`), then schedules the next action from its end. A perch returns the cue and schedules the next action in case no perch follows; `perch()` overrides it.
10. **Roam due.** As today, except that a destination under 120 px just reschedules. It no longer means `bored`.

`bored_until`, `target_x`, `next_roam_at`, `BORED_SECONDS` and `BORED_HOLD_S` keep their names, because existing tests use them.

**Spacing.** The shortest gap is a fidget: 8 + 30 = 38 s. The longest is a 60 s sit, 55 s, a 22 s walk on a 5120 px desktop and 2 s: 139 s. Both are inside 30-150 s.

**Commands.** `sit` uses `COMMAND_SIT_S`. `left` and `right` walk to that edge. `walk` roams now, at least 120 px. `stop` cancels the walk and delays the next roam by `STOP_HOLD_S`. Any walk command ends a sit or perch first.

**Gaze.** Cursor movement counts once it is more than `CURSOR_MOVE_PX` from the last anchor, and the first observation counts as movement. After `CURSOR_HOLD_S` of continuous holding, she ignores the cursor for `CURSOR_REST`. A foreground change (handle comparison only) schedules one look at that window's centre after `GLANCE_DELAY`, lasting `GLANCE_HOLD_S`. The 60 s budget is spent when it is scheduled, and changes inside it are dropped. The first handle after a reset is only a baseline.

**`parse_body_command`** matches the whole utterance, ignoring case and trailing `.` or `!`. Optional extras: a leading "hey/ok", "Coco" or "please", and a trailing "please" or "Coco".

| Kind | Phrases |
|---|---|
| sit | sit, sit down, have a seat, take a seat, sit on the taskbar |
| stand | stand, stand up, get up |
| stop | stop walking, stop moving, stay still |
| perch | perch, perch on / sit on + a window, the window, window |
| walk, left, right | walk around, roam around, go for a walk; walk left; walk right |
| point | point at this, point at that, point here, point there |

Typed text now uses the same matcher. "How do I stand up a server" stops triggering it, but so does a loose phrase like "sit down for a bit".

### 5.2 `window.py`

```python
class Core:
    last_state: tuple[str, str]           ## set by state(); starts as ("idle", "")
    on_spoken = None                      ## (text) called for each spoken message, before the turn
    def speaking(self) -> bool: ...       ## voice exists and speaker.idle is not set
    def react(self, tag: str) -> None: ...   ## pushes {"type": "react", "emotion": tag} unless "neutral"
    def addressed(self) -> None: ...         ## pushes {"type": "listen"}

def tone(text: str) -> str: ...              ## emotion.classify; "neutral" on any error
def event_reaction(event: dict) -> str | None: ...
    ## notice -> "greet"; approval -> "curious"; tool_done with ok False -> "annoyed"; else None

class App:
    clock = time.monotonic                ## tests replace it (as a staticmethod or on the instance)
    brain: MascotBrain                    ## made in __init__; tests replace it with a seeded one
    def _mascot_tick(self, now: float) -> None: ...   ## one pass of the loop, without the sleep
    def point_at_cursor(self) -> bool: ...
```

- **`idle_state`**: if `speaking()`, send `speaking` instead. Otherwise as today.
- **`_speaking_watch`**: as today, plus this: when the voice is quiet, nothing changed since the last poll, and `last_state == ("speaking", "")`, call `idle_state()`. The poll stays at 0.2 s.
- **`turn`, no voice or muted**: `on_text` sends `state("speaking", "text")` when `last_state[0] != "speaking"`. After the reply, call `react(tone(response))` once. The detail `"text"` keeps the watcher from ending it early.
- **`handle`, spoken input**: call `on_spoken(text)` inside a `try`, then carry on. The agent always gets the message.
- **`App.post`**: put the event in the outbox, then a `react` event if `event_reaction` returns a tag. No other code sends app-event reactions.
- **`Api.send`**: submit, run the body command, then `core.react(tone(text))`. **`_mouth`**: replace the direct `coco.react` call with `core.react(tag)`.
- **`Api.talk_now`**: as today, plus `core.addressed()`. **`_load_voice`**: `voice.on_awake = self.core.addressed`. If both fire for one press, the page's 8 s gap drops the second.
- **`hello`**: add `"state": list(core.last_state)`.
- **`_mascot_loop`** keeps its 0.032 s and 0.25 s sleeps and calls `_mascot_tick(self.clock())`. What it last sent moves to a small dataclass on `App`. On entering mascot mode, call `brain.reset`. Keep the last seat, walk and gaze sent across mode switches, so a page left seated gets its `stand()`.
- **`_mascot_tick`** sends, in this order and only on a change: visibility and pause, window move, `sit`/`stand`, `walk`, `gazeTo`, then the cue. Seat and walk changes are sent even while hidden; gaze and cues are not. Recheck `mascot_mode` before `show()`. Foreground and perch rectangles are read in the existing every-4th-tick block.
- **`perch_on_window`**: return False if she is hidden or not the mascot. Go through the spots in order and skip any whose seat point is covered by a window earlier in Z-order. Today she can sit in mid-air over a maximized window, and perching is about to become more frequent. Keep the taskbar fallback. Store `(hwnd, rect)` in `_perch` together with `brain.perch`. The perch check compares that rectangle with a 4 px tolerance; handle 0 (taskbar) is always fine.
- **`handle_body_command`**: when the mascot is up and visible, use the brain. When the main window is up, make today's calls on the main page only. Sending them to the paused mascot page as well would leave it out of step with the brain.
- **`point_at_cursor`**: on the mascot, `brain.command("stop")` and then the existing `point_at_screen`. In the main window, aim from the right `MAIN_HER_SHARE` of the window's rectangle, where she stands.

### 5.3 `speech/session.py`

Add `on_awake = None` beside `on_status` and `on_heard`, both as a class default and in `__init__`. Call it at the end of `_woken()` if set. Nothing else changes in `speech/`.

## 6. Frontend contracts

### 6.1 New file `ui/moves.js`

Pure: no DOM, no three.js, no `Math.random` or clock inside. Times are seconds, and `rng` is `() => 0..1`.

```js
export const range = (rng, [a, b]) => a + rng() * (b - a);
export function createPicker(rng)        // { peek(list, key), take(list, key) }: one shuffle bag per key
export const REACT_HINTS                 // moved from avatar.js, plus annoyed: ["annoyed", "sighing in relief"]
export function reactClips(clips, emotion)         // clips whose name matches that emotion's hints
export function createReactGate(rng)     // { ask(emotion, clips, now) -> { clip, at } | null }
export function nextTalk(t, lastEnd, rng)          // max(t + TALK_FIRST, lastEnd + TALK_GAP)
export function seatedClips(clips)       // loops only: no transition, "talking" or "swinging" clips
export function seatedTalkClips(clips)   // names with "talking"
export function spring(s, goal, omega, dt)         // moved from avatar.js, unchanged
export function createGaze()             // { goal, head, eyes, changedAt, look(x, y, t), step(t, d, clipEyes, fast) }
```

- **Gate.** The bag key is `react:<emotion>`. `at = now + REACT_DELAY`. Refuse if `at` is under 12 s after the last accepted `at`, or if the peeked clip was accepted under 60 s ago. Only an accepted clip is taken from its bag. Track the 60 s by clip name, because `annoyed` shares clips with other tags.
- **Gaze.** `look` sets the goal. The first change over 0.02 starts the lag, and later changes don't restart it. Today each new cursor position restarts the lag, so her eyes freeze until the mouse stops. `step` updates head and eyes in place and allocates nothing. `clipEyes` is the fidget's eye target or null; `fast` uses omega 9.

### 6.2 `ui/avatar.js`

New `startAvatar` options: `fidgets = true`, `clock = () => performance.now()`, `rng = Math.random`. Every use of `performance.now` and `Math.random` in the file goes through them, including `mouthTrack`.

Reactions use `clock() / 1000`, so a paused page doesn't stretch their cooldowns. Everything else stays on `elapsed`.

| Page function | Arguments | Returns | Behaviour |
|---|---|---|---|
| `coco.react` | emotion | bool | Face at once. If standing, ask the gate; play at `at` if still standing, else drop |
| `coco.fidget` | hint or null | bool | Only standing, state idle or listening, no accent playing or pending |
| `coco.sit` | hint | bool | From `seatedClips` only; ends a playing accent |
| `coco.stand` | none | undefined | As today |
| `coco.walk` | direction or null | bool | As today; a new walk ends a playing accent |
| `coco.gazeTo` | x, y or null, null | undefined | null releases her gaze |
| `coco.pointAt` | dx, dy, dz, holdS | bool | As today, but gaze starts `POINT_GAZE_LAG` after the arm |
| `coco.pause` | bool | undefined | true also drops a pending reaction |

`avatar.listen() -> bool` is reached only through the `listen` event.

- **One accent rule.** `standing = !sitting && !walking && !walkPhase`. Every accent except a point needs it, both to start and when a pending one comes due.
- **Easing (20).** A new accent moves the current one to a single `leaving` slot and sets its end to at most `elapsed + ACCENT_OUT`. The existing ease-out and weight formula then crossfade the two. If the slot is taken, or both use the same action, stop the older one.
- **Talk.** Schedule with `nextTalk`. `lastEnd` is the gesture's planned end and survives state changes, so speaking, tool, speaking can't squeeze two together.
- **Listen.** Remove `listening` from `ACCENT`. Keep `listen` in the loaded and upper-body role lists. It plays once per event, after `REACT_DELAY`, with an 8 s gap.
- **Resting.** Treat `listening` with detail `wake` as idle for gaze only. With voice on that is her normal waiting state, and today it stares forward, so released gaze would do nothing. Accent eye hints apply in any state where the fidget plays.
- **Seated.** While `state === "speaking"`, a seated base uses one clip from `seatedTalkClips`, picked when speaking starts **[look]**. She also stays seated while thinking; today she stands up, which on a perch means standing in mid-air **[look]**.
- **`body` getter.** Add `seated: bool` and `pending: clip name or null` for tests.

### 6.3 `ui/mascot.html` and `ui/app.js`

- Both `receive` handlers: `react` calls `avatar?.react?.(ev.emotion)`, `listen` calls `avatar?.listen?.()`.
- `mascot.html`: pass `fidgets: false`; add `coco.fidget`; keep the last state (from `hello().state` and events), seat and pause, and apply them once the avatar has loaded.
- `app.js`: status label "Writing" for `speaking` with detail `text`. The stop button already covers that state.

## 7. Constants

`mascot_brain.py`, seconds unless noted:

| Name | Value | | Name | Value |
|---|---|---|---|---|
| `ACTION_GAP` | (30, 55) | | `RISE_DELAY` | (0.8, 1.5) |
| `SIT_S` | (25, 60) | | `GREET_AFTER_RISE` | 0.6 |
| `PERCH_S` | (30, 60) | | `GREET_GAP` | 600 |
| `COMMAND_SIT_S` | (120, 240) | | `CURSOR_IDLE_S` | 4 |
| `SEAT_CHANGE` | (60, 180) | | `CURSOR_HOLD_S` | 8 |
| `ROAM_AFTER_SIT` | (8, 20) | | `CURSOR_REST` | (6, 14) |
| `DROP_PAUSE` | (1, 2) | | `CURSOR_MOVE_PX` | 4 px |
| `ARRIVE_SETTLE` | 2 | | `GLANCE_DELAY` | (0.5, 1.5) |
| `BUSY_GRACE` | 4 | | `GLANCE_HOLD_S` | 1.5 |
| `STOP_HOLD_S` | 60 | | `GLANCE_GAP` | 60 |

`moves.js`: `REACT_DELAY [0.3, 0.8]`, `REACT_GAP 12`, `REACT_CLIP_GAP 60`, `TALK_FIRST [0.4, 1]`, `TALK_GAP [5, 9]`, `LISTEN_GAP 8`, `EYES_LAG 0.22`, `HEAD_OMEGA 4.5`, `EYE_OMEGA 5`, `EYE_CLIP_OMEGA 9`, `ACCENT_OUT 0.5`, `POINT_GAZE_LAG 0.3`.

`window.py`: `MAIN_HER_SHARE = 0.30`.

These follow the look doc: reactions land half a beat late, everything eases out, eyes arrive last, and no autonomous action repeats on a short cycle.

## 8. File ownership

| Owner | Files |
|---|---|
| `backend` | `mascot_brain.py`, `window.py`, `speech/session.py`, `tests/test_mascot_brain.py`, `tests/test_window.py` |
| `frontend` | `ui/moves.js` (new), `ui/avatar.js`, `ui/mascot.html`, `ui/app.js`, `tests/test_avatar_page.py`, `tests/test_mascot_page.py`, `tests/test_window_page.py` |
| Nobody | `coco.vrm`, `anims/`, `ui/anims.js`, `ui/body.js`, `window_edges.py`, `screen_point.py`, `speech/emotion.py`, `speech/listen.py`, `speech/speaker.py`, prompts, `memory.md` |

Sections 5 and 6 are the whole interface between the two, so they can work in parallel. Comments are `##` in Python and `//` in JS.

### Performance limits
- 30 fps cap, `pixelRatio` and every poll interval stay as they are.
- `tick()` gets no new per-frame arrays, objects or closures. Filtering and picking happen only when something starts.
- `_mascot_tick` makes no `evaluate_js` call when seat, walk, gaze and visibility are unchanged and there is no cue.

## 9. Should items

| # | Decision | Why |
|---|---|---|
| 15 Listen when addressed | In | One hook and one gap |
| 16 Text and muted replies | In | Uses the existing speaking state |
| 17 Foreground glance | In | Small, and the only sign she notices window changes. Q3 may remove it |
| 18 App events | In | One mapping function |
| 19 Drop | In | One scheduled fidget |
| 20 Eased reactions | In | One extra slot |
| 21 Seated clips | **Half in** | Talking clip in. Transitions cut: hip alignment needs visual tuning for under 2 s of motion |
| 22 Turn clips | **Cut** | She would skate unless the window also paused during the turn; rarely seen |

## 10. Criteria, owners and tests

B is backend, F is frontend. "Brain" tests are in `test_mascot_brain`, "tick" tests are in `test_window` through `_mascot_tick`, "moves" and "avatar" tests are in `test_avatar_page`.

| # | Owner | Where | Test |
|---|---|---|---|
| 1 | B | `perch`, `_mascot_tick` | Tick: perch, 5 s of ticks, one position, never `dragged` |
| 2 | B | `step` 1, 2, 4, 6 | Brain: expires in 30-90 s, back on the floor with `sit` None; drag, fullscreen, away and `perch_ok=False` each end it |
| 3 | F | `createReactGate`, `reactClips` | Moves: 200 seeded asks over six tags, 61 s apart |
| 4 | F | gate, `react` | Moves: dense asks, check 0.3-0.8, 12 and 60 s. Avatar: nothing starts before the delay |
| 5 | B | `idle_state`, watcher | `test_window`: fake voice busy at the end of `turn()`, then idle; also the stuck `speaking` case |
| 6 | F | `nextTalk`, picker | Moves: 60 simulated seconds with 3 s clips, including a state change midway |
| 7 | B | `step` 9 | Brain: 30 simulated minutes, several seeds and widths; the harness answers the perch cue. No `react` cue; `sit` never goes None to None as a send |
| 8 | B, F | `step` 4, 6; `seatedClips` | Brain: durations and rotation. Moves: Little Girl never returned |
| 9 | F | accent rule | Avatar: `fidget()` is false while seated and while walking |
| 10 | B | `step` 5 | Brain: away to idle, and away to hidden to idle; second return within 10 min has no greet |
| 11 | B, F | `_gaze`, resting rule | Brain: 4 s and 8 s limits. Tick: one `gazeTo(null, null)` |
| 12 | F | `createGaze` | Moves: step change at 30 and 10 fps; fidget eyes at omega 9 |
| 13 | B, F | `point_at_cursor`, `pointAt` | `test_window`: left and right give opposite dx, typed and spoken. Avatar: different clips, gaze after the arm |
| 14 | B | parser, `on_spoken` | Brain: phrase table and the server sentence. `test_window`: the command runs and the turn still gets the text |
| 15 | B, F | `addressed`, `listen` | `test_window`: events from Talk and `on_awake`. Avatar: second call within 8 s is false; no nod from state alone |
| 16 | B | `turn` | `test_window`: `speaking`/`text` once, one react event, ends idle |
| 17 | B | `_gaze` | Brain: ten changes in 5 s give one glance |
| 18 | B | `event_reaction` | `test_window`: mapping; a successful tool gives none |
| 19 | B | `step` 3 | Brain: nothing for 1 s, then one fidget |
| 20 | F | `leaving` slot | Avatar: old action's weight falls over at least 0.25 s |
| 21 | F | seated talk clip | Avatar: seated and speaking uses a talking clip |
| 23 | B, F | all | Section 11 |

### Test seam
- **Brain:** pass `rng=random.Random(seed)` and step `Observation.now` by hand.
- **App:** patch the `mascot_brain` OS helpers, `window_edges.enumerate_windows_win32`, `App._mascot_hwnd` and `App._js`, then call `_mascot_tick(now)`. No window, sleep or thread is needed.
- **`moves.js`:** import it in the page and pass a seeded `rng`.
- **`avatar.js` without `coco.vrm` or `anims/`:** reuse the synthetic VRM already built in `test_start_avatar_runs_with_synthetic_vrm...` and move it to a helper. Route `**/anims/**` to `fixtures/mixamo-style-test.fbx` with `serve_clips()`, using the real clip names in the URLs. A fake `clock` that advances 100 ms per call runs faster than real time.

## 11. Verification for `qa`

First reproduce D1 to D5 on the current code, before the other two start. The tree holds uncommitted user work, so never stash, reset or check out files. If work has already started, say so instead of reverting anything.

From `src/loop`. The commands are independent and can run in parallel:

```
python -m unittest tests.test_mascot_brain
python -m unittest tests.test_window
python -m unittest tests.test_window_edges
python -m unittest tests.test_screen_point
python -m unittest tests.test_emotion
python -m unittest tests.test_lipsync
python -m unittest tests.test_avatar_page
python -m unittest tests.test_mascot_page
python -m unittest tests.test_window_page
```

The first eight are reported passing at baseline. Take a baseline of `test_window_page` before any change. `speech/session.py` changes too, so also compare `python -m unittest tests.test_speech` before and after; its baseline is unknown.

**Visual checks [look]**, with the real model:
1. Seated: thinking, speaking (the talking clips) and pointing. Do the hands, spine or seat jump?
2. Perch on a window and on the taskbar: do her hips meet the edge? On the taskbar her lower 120 px, including the toolbar, may sit below the work area. That is today's offset.
3. A reaction landing on a talk gesture: is the crossfade smooth?
4. A gaze change: head first, eyes last, and no stuck eyes while the mouse keeps moving.
5. Pointing in the main window: is the arm in frame?
6. Return from away, and from a fullscreen app.
7. The user watches her for a few minutes before this is called done.

## 12. Edge cases and risks

| Case | Behaviour |
|---|---|
| Window under her moves, minimizes or closes | Its rectangle changes or is gone; she stands on the floor within about 0.2 s |
| It is covered by another window, or on another virtual desktop | Not detected; the perch ends by its own timer |
| Drag during a perch or sit | Ends at once, then the drop rules apply |
| Fullscreen during a perch or sit | Hidden, paused, and standing on the floor when back |
| Fullscreen during away | Stays seated, then the slow rise |
| Mute mid-reply | Voice stops; the next streamed text continues as `speaking`/`text` |
| Stop button | `speaker.stop()` sets idle, so `turn()` ends in idle or listening |
| Reply with nothing to say aloud | The speaker never gets busy; `turn()` ends in idle or listening |
| Main window open | Mascot loop idle, its page paused, events dropped |
| Mascot shown again | `reset`: standing, new schedule, new baselines |
| Several monitors, negative coordinates | Positions use her monitor's work area. Keep `work_left` and `work_top` in every sum and never treat 0 or a negative as "unset" |

Risks:
- **Held drag.** The loop calls it a drop whenever the window stops moving, even with the button still down. This is today's behaviour. The 1-2 s pause restarts with each move, so a fidget mid-carry needs a long hold. Not fixed here.
- **Stricter typed commands.** Loose phrases that used to work no longer do.
- **`idle_state` callers.** Every caller now gets `speaking` while audio plays. Check that nothing relied on it forcing idle.
- **Moved code.** `spring` and the gaze logic move to `moves.js`. `reviewer` should confirm the head motion is unchanged and only the eyes differ.
- **Passing tests don't show it looks right.** The visual checks are part of done.
