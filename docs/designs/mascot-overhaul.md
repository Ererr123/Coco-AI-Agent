# Design: Make the small mascot window solid

Ticket: [mascot-overhaul.md](../tickets/mascot-overhaul.md). Branch `coco-movement`, built on the uncommitted work in the tree. Paths are relative to `src/loop/`. `pywebview:` means the installed library, version 6.2.1.

**Section 12 lists what changed during implementation and review. Where it differs from the text above it, section 12 is right.**

This design was made by reading the source. Nothing was run, rendered or measured. **[live]** marks an answer that only real hardware can confirm; each has a fallback.

## 1. Design summary

Three ideas fix most of the ticket:

1. **An empty window region means invisible.** She is placed and shown with an empty region. She appears only when the page has sent an outline of a fresh frame for that exact showing. First start, later minimizes and return from fullscreen all use this one path.
2. **One owner of the position at a time.** Python does the drag itself on a short-lived thread, from the real cursor and button state. The brain is blocked while that runs.
3. **The outline comes from the drawn frame.** It is read in the same task that drew the frame, sent in CSS pixels with a sequence number, and scaled once in Python against the window's real size.

No new files. Backend changes two files and frontend changes two.

## 2. Where the ticket is wrong or incomplete

Checked against the source:

| Ticket | Finding |
|---|---|
| R4a | There are two flashes, not one. pywebview's `create()` also does `Show(); Hide()` before navigation (`winforms.py:782-787`). `create_window` returns only after that, so our code cannot attach a `before_show` handler in time. Creating her off screen covers both. |
| R1 | Two more defects support a Python-owned drag. `onMouseMove` never checks that a button is down (`customize.js:44-48`), so a lost `mouseup` leaves her stuck to the cursor. `move` passes `SWP_SHOWWINDOW` (`winforms.py:624, 642`), so a late drag move can re-show a hidden mascot. |
| R2 | Two causes are missing. The bubble slides 6 px for 0.3 s on show, outside its region. Its bottom-right corner has radius 6, but the region rounds it at 18, so that corner is always cut. |
| R3 | "Visible only above 100%" is not quite right. A taskbar perch puts the window 120 px below the work area at **every** scale (`window.py:1042, 1071`; `window_edges.py:81`), so the toolbar is off the work area. Criterion 19 forbids this. |
| R9 | `gazeTo` does not fire nearly every tick. The cursor is sampled every 4th tick and gaze is `None` while walking, so it is about 8 calls a second at most. No change needed. |
| R4g, Q6 | `Event.set()` starts the handler threads before it marks the event as set (`event.py:53-61`). So `_js` called from a `loaded` handler can be dropped. Page calls must come from the tick. |
| R8 | Widening the canvas does not change her size. Height decides the framing (`avatar.js:143`), so the extra width is free room for her arms. |
| New | `evaluate_js` never removes its `_callbacks` entry when no callback is given (`window.py:450`; the only delete is `util.py:318`). Every API call from a page adds one, because its reply goes through `evaluate_js`. See section 9. |
| New, not fixed here | `WALK_SPEED_PX_S` assumes about 323 px per metre. That matches the 580 px window height, not the 350 px canvas she is drawn in, which gives roughly 200 px per metre for an adult-height model. Her feet may skate at 100% too. Changing the pace is a non-goal, so it is a question for the user (section 11). |

## 3. Decisions on the nine handoff questions

### Q1. Who owns the position during a drag?
**Python.** The grip's `mousedown` calls `api.mascot_drag()`. pywebview already runs each API call on its own thread, so that thread follows `GetCursorPos` until the button is up.
- *Why:* it survives a lost `mouseup`, because the button is polled and no event is needed. The cursor and the window use the same coordinates, so pywebview's `screenX` scaling is gone.
- *Rejected:* a press/release signal around pywebview's own drag (keeps the stuck listener, the scaling and `SWP_SHOWWINDOW`); dragging from the brain tick (about 30 Hz, visibly steppy, and criterion 1 forbids it).
- **[live]** Smoothness at 125 Hz. *Fallback:* tune `DRAG_TICK_S`.

### Q2. Where is the outline produced?
**In the render loop, right after `renderer.render`,** with one synchronous `gl.readPixels`, a 2 CSS px grid and one cell of padding on every side.
- *Why:* the outline goes out in the same task that drew the frame, so it normally lands at about the time the frame reaches the screen. Padding is always at least 2 and always under 4 CSS px per axis.
- *Cost control:* she is not sampled every frame while still (section 7).
- *Rejected:* a stable envelope per pose (its spare area shows the dark backdrop and takes clicks); an asynchronous pixel buffer read (no stall, but always a frame late); drawing to a hidden canvas and presenting after Python confirms (exact, but allocates an image per frame).
- **[live]** Limbs can move faster than the padding, about 4 to 8 px a frame while walking. If Python applies the region late, a thin sliver is cut for one frame. *Fallback:* plan B in Q3.

### Q3. Is there a better route than `SetWindowRgn`?
**No. Keep it.** Click-through needs the region in any case.
- *Rejected:* `TransparencyKey` (loses mouse input, as the comment at `window.py:46-50` records); `UpdateLayeredWindow` (cannot show a child window such as WebView2); WebView2 composition hosting (means replacing pywebview's host, a non-goal).
- **Plan B [live], only if criterion 9 fails:** make the backdrop itself transparent. In `mascot_backdrop`, set `BackColor` to black and call `DwmEnableBlurBehindWindow` with an empty blur region (`CreateRectRgn(0, 0, -1, -1)`). If the form's black paint keeps alpha 0, the dark rim disappears. I could not verify that under WebView2. It touches only `mascot_backdrop`.

### Q4. Ordering and acknowledgement
**One call in flight, plus a show id and a sequence number.** Python refuses a shape from an older showing or with an older sequence number. The page records an outline as sent, and forgets that if the reply is not `true`.
- `ExtCreateRegion` builds the region in one call from one reused buffer.
- *Rejected:* a queue in Python (applies stale shapes); fire and forget (that is today's bug).

### Q5. Which unit, and where is the conversion?
**The brain uses the window's own screen pixels, as `GetWindowRect` reports them.** The single conversion is `scale = real window width / 320`. It is read from the window, not from a DPI call.
- The same idea scales the region: CSS px times `window width / page width`. `devicePixelRatio` is no longer used for the region.
- **Per-monitor-v2 awareness: rejected.** It is process-wide, so it changes the main window. Nothing in pywebview resizes a window when its DPI changes.
- *Accepted limit [live]:* on a second monitor with a different scale, Windows stretches her. Size, position and cutout should be right, but she may look soft. *Fallback:* if the user needs her sharp there, that is a separate ticket.

### Q6. How does she stay invisible until the first shape?
**Create her off screen, set an empty region, then move her into place.** No race is left: she is off screen until the region is empty.
- *Rejected:* opacity (as I understand WinForms, changing it rewrites the extended window style and drops the no-activate flag); hiding the window (WebView2 does not draw while hidden, so there would be no first frame).
- **[live]** WebView2 must draw while the region is empty. *Fallback, built in:* if no fresh frame arrives in 500 ms, the page sends the outline it has.

### Q7. Can showing be non-activating?
**Yes: `ShowWindow(hwnd, SW_SHOWNOACTIVATE)`,** and `SW_HIDE` to hide. `window.show()` always calls `Activate()`, so the mascot stops using it.
- pywebview also activates her when navigation starts, if `window.transparent` is set (`edgechromium.py:347`). After construction that is the only place the flag is read, so we clear it right after `create_window` returns.
- **[live]** WinForms must notice the raw `ShowWindow` so WebView2 resumes drawing. *Fallback:* `form.Invoke` of `form.Show()` in `mb.show_window`'s place, and accept the activation.
- **[live]** pywebview calls its show-on-navigation a hack that makes transparency work. *Fallback:* delete the `transparent = False` line. She is still invisible until ready; only the first minimize may take focus.

### Q8. Is checking the fullscreen window's monitor enough?
**Yes, with a debounce and a few shell classes.** Compare `MonitorFromWindow` for both windows. Two polls in a row hide her; one is enough to keep her hidden.
- **[live]** The class name of the screen-snip overlay is unknown to me. *Fallback:* add it to `_SHELL_CLASSES`.

### Q9. Should the canvas fill the window width?
**Yes: 320 x 350 CSS px instead of 220 x 350.** Her size does not change (section 2). There are 45% more pixels to read, which section 7 pays for.
- Height stays 350, because a five-line bubble with buttons needs the space above.
- **[live]** Raised hands, hair or toes at the top or bottom edge. *Fallback:* raise the 1.04 framing factor in `avatar.js` to 1.08 for `view: "full"`; she gets about 4% smaller.

## 4. Data flow

```
 mousedown on grip -> api.mascot_drag() -> drag thread -> move_window   (until the button is up)
                                              | _drag: "" | press | move | drop
 OS polls -> _mascot_tick -> brain.step -> move_window                  (only while _drag is "")
                 |
                 +-- show: empty region, move, SW_SHOWNOACTIVATE, pose calls, coco.pause(false, showId)
                                                                                    |
 avatar tick -> render -> onFrame(gl, shift) -> sample -> compose -> flush          v
                                                            |  2nd frame after pause(false, id)
      api.mascot_shape(showId, seq, viewW, viewH, rects) <--+
                 |
 Python: right show? newer? -> scale -> SetWindowRgn -> she is visible -> true
```

## 5. Backend contracts

### 5.1 State and threads

| State | Owner | Guard |
|---|---|---|
| Brain, `_perch` | as today | `_body_lock` |
| `mascot_mode`, `_show_id`, `_shape_seq`, `_revealed`, `_drag`, and every region, move, show or hide of the mascot | `App` | `_view_lock` (new, plain `threading.Lock`) |
| `_sent` | mascot loop thread only | none |

Rules:
- Never hold `_view_lock` across `_js`, `evaluate_js`, `create_window`, `main.show`, or `main.hide`. Never take it while holding `_body_lock`, or the other way round.
- Win32 calls under `_view_lock` send messages to the UI thread. That is safe because no code of ours runs on the UI thread and waits for this lock. Keep it that way: do not subscribe to `closing`, `before_show`, `before_load` or `initialized`, which run in place.
- `mascot_mode` may be read without the lock, but a decision to show or move must re-read it under the lock.

### 5.2 `mascot_brain.py`

New Win32 helpers, next to the existing ones, with private `ctypes.WinDLL` handles (add `gdi32`) and `argtypes`/`restype` for each function used, including the existing `GetCursorPos` and `GetLastInputInfo`:

```python
def set_window_region(hwnd: int, boxes: Sequence[int] = ()) -> bool:
    """Clips hwnd to boxes: flat [left, top, right, bottom, ...] in window pixels, in rows from the top, left to
    right, not overlapping. Empty: an empty region (nothing visible, no clicks). False: nothing changed."""
    ## Empty: CreateRectRgn(0, 0, 0, 0). Else ExtCreateRegion from one module-level buffer for MAX_SHAPE_RECTS.
    ## Not thread-safe: the caller holds App._view_lock. DeleteObject only if SetWindowRgn fails.

def show_window(hwnd: int, visible: bool) -> bool:
    """SW_SHOWNOACTIVATE (4) or SW_HIDE (0). False only if the call could not be made: ShowWindow returns the
    previous state, not success."""

def primary_button_down() -> bool:
    """GetAsyncKeyState & 0x8000 on VK_LBUTTON, or VK_RBUTTON when GetSystemMetrics(SM_SWAPBUTTON) is set."""

def is_foreground_fullscreen(hwnd: int = 0) -> bool:
    """As today, but False when the window is on another monitor than hwnd. 0: any monitor."""
```

All return harmless defaults off Windows (`False`). Add `"XamlExplorerHostIslandWindow"`, `"MultitaskingViewFrame"` and `"ForegroundStaging"` to `_SHELL_CLASSES` (Win+Tab and Alt+Tab).

`MascotBrain`:

```python
@property
def scale(self) -> float: ...                      ## width / MASCOT_WIDTH
def resize(self, width: int, height: int) -> None: ...   ## the window's real size, in screen pixels
```

Multiply by `self.scale`: `WALK_SPEED_PX_S`, `MARGIN_PX`, `PERCH_NEAR_PX`, and both literal `120.0` walk distances. `CURSOR_MOVE_PX` stays. The constants, `Observation`, `Decision`, the drag branch and every timer are unchanged, and at scale 1 so are all results.

### 5.3 `window.py`: constants

```python
OFFSCREEN_PX = -10000        ## Where she's created: nothing pywebview does before her region is set can be seen
MAX_SHAPE_RECTS = 5000       ## Moves to mascot_brain, which owns the buffer
SHAPE_WAIT_S = 15.0          ## Wanted on screen this long without a shape: the main window comes back
FULLSCREEN_POLLS = 2         ## In a row before she hides; one poll is enough to keep her hidden
DRAG_TICK_S = 0.008
DRAG_SLOP_PX = 3             ## Less than this is a click on the grip, not a drag
SEAT_OFFSET_PX = 120         ## At scale 1
```

### 5.4 `window.py`: functions

`set_shape` is removed and replaced by:

```python
def scale_shape(rects: str, view_w: int, view_h: int, win_w: int, win_h: int) -> list[int] | None:
    """The page's outline ("x,y,w,h,x,y,w,h,...", whole CSS px) as flat window-pixel edges for set_window_region.
    None if empty, malformed or over MAX_SHAPE_RECTS."""
    ## Edge = floor(v * win / view + 0.5), for x and x + w alike: neighbours share an edge, so no gaps or overlaps
```

`Api`:

```python
def mascot_shape(self, show_id, seq, view_w, view_h, rects) -> bool    ## App.apply_shape
def mascot_drag(self) -> bool                                          ## App.drag_mascot; returns when the drag ends
```

`App`, new fields: `_view_lock`, `_mascot_handle = 0`, `_show_id = 0`, `_shape_seq = -1`, `_revealed = False`, `_drag = ""`, `_wake = threading.Event()`.

`_Sent`: replace `visible` with `show_id: int = -1`. She counts as **shown** when `sent.show_id == self._show_id`. Any hide from another thread bumps `_show_id`, so the tick sees it. Add `fs_polls: int = 0`, `waiting: float | None = None` and `dragging: bool = False`.

```python
def apply_shape(self, show_id, seq, view_w, view_h, rects) -> bool:
    ## Under _view_lock. False if not mascot_mode, show_id != _show_id, seq <= _shape_seq, there is no window
    ## rectangle, scale_shape gives None, or set_window_region fails. Else record seq, set _revealed, return True.

def _present(self, hwnd: int, x: int, y: int) -> int:
    ## Under _view_lock. 0 if not mascot_mode. Else: _show_id += 1, _shape_seq = -1, _revealed = False;
    ## empty region, move_window, show_window(True), in that order. Returns _show_id. Called only by the tick.

def _conceal(self) -> None:
    ## Under _view_lock. _show_id += 1, _shape_seq = -1, _revealed = False; empty region, then show_window(False).
    ## Any thread. Makes no page call.

def drag_mascot(self) -> bool:
    """Follows the cursor until the button is up. True if she moved."""
```

`drag_mascot`, exactly:
1. Under the lock: return `False` if `_drag` is `press` or `move`, if she is not revealed, or if there is no rectangle. Set `moved = (_drag == "drop")`, then `_drag = "move" if moved else "press"`.
2. Record the cursor and the window's left and top.
3. While `primary_button_down()` and not stopping: read the cursor. If not `moved` and it is within `DRAG_SLOP_PX` on both axes, only sleep. Otherwise, under the lock: stop if `_revealed` is False; set `moved` and `_drag = "move"`; if the cursor changed, move to `start + cursor - cursor start`. Sleep `DRAG_TICK_S`.
4. In `finally`, under the lock: `_drag = "drop" if moved else ""`.

### 5.5 Sequences

**First minimize** (`to_mascot`, on pywebview's event thread or an API thread):
1. Under the lock: return if already `mascot_mode`; set it.
2. `_js(main, "coco.pause(true)")`, then `main.hide()`.
3. If there is no mascot, `_make_mascot()`:
   1. `create_window(...)` as today, but with `x = y = OFFSCREEN_PX`, into a local variable.
   2. `mascot.transparent = False`. See Q7.
   3. Read the handle. Under the lock: store `_mascot_handle`, set the empty region, move her to the bottom right of `get_work_area()` (the primary monitor), using her real size and `MARGIN_PX * scale`.
   4. `mascot_backdrop(mascot)`. Drop the `shown` handler.
   5. Attach `loaded` and `closed`, append to `windows`, and assign `self.mascot` last, so the tick never sees a half-made window.
4. `_wake.set()`.

`_mascot_loaded`: if not `mascot_mode`, `_conceal()`. Nothing else.

**Tick, in this order:**
1. Not `mascot_mode` or no mascot: `sent.hwnd = 0`, `sent.waiting = None`, return.
2. If `sent.waiting` is None and she is not shown, set it to `now`. Clear it when `_revealed`, or when she is meant to be hidden. If `now - sent.waiting > SHAPE_WAIT_S`: log one warning, `to_window()`, return. This runs before the `loaded` check, so a page that never loads is covered.
3. Page not loaded: return.
4. Read the rectangle. None: return. If its size differs from the brain's, `brain.resize`.
5. If entering: `brain.reset(rect[0], now)` and clear `_perch`, as today. Also `fs_polls = 0`, and clear `_drag` if it is `drop`.
6. Under the lock, read `_drag`; if it is `drop`, set it to `""`. `press`: set `sent.last_t = now` and return, so the brain is frozen. `dragging` is true for `move` and `drop`.
7. Poll every 4th tick, as today. `fs_polls` counts consecutive fullscreen polls. Also set `displaced`: her rectangle is more than 2 px from `sent.pos`.
8. `obs.fullscreen = fs_polls >= (FULLSCREEN_POLLS if shown else 1)`. `obs.dragging = dragging`. `obs.window_x = rect[0]` while dragging and on the first tick after, else None. The old "rectangle differs from where I put it" test is removed.
9. `brain.step`.
10. Visibility and position:
    - Meant to be visible and not shown: `id = _present(hwnd, dec.x, dec.y)`. 0: return. Record `sent.show_id` and `sent.pos`.
    - Meant to be hidden and shown: `_conceal()`, then `coco.pause(true)`.
    - Otherwise, if not dragging and the position changed or `displaced`: under the lock, and only if `_drag` is `""`, `move_window`.
11. Seat and walk calls, as today. Then, if she was presented in this tick, `coco.pause(false, id)`, so her first fresh frame already has the right pose. Then gaze and cue, as today.

**Fullscreen** is steps 7 to 10. She hides about 0.13 to 0.26 s after a fullscreen app takes her monitor. She comes back through `_present` on the first poll without one.

**Restore** (`to_window`, any thread):
1. Under the lock: return if not `mascot_mode`; clear it.
2. `_conceal()`. From here a late shape, a late drag move and a late show are all refused.
3. `main.show()`, `main.restore()`, `_js(main, "coco.pause(false)")`.
4. `_js(mascot, "coco.pause(true)")` last, so a stuck mascot page cannot block the main window.

**Loop.** Wrap the tick in `try/except Exception`. Log with `logging.getLogger("coco.mascot").exception(...)`, once per exception type and line, and carry on. Keep `time.sleep(0.032)` while active, because `Event.wait` is too coarse on Windows. While inactive, use `_wake.wait(0.25)` and clear it.

### 5.6 Perch and pointing
- `perch_on_window(seat_offset_px=SEAT_OFFSET_PX)`: the argument is at scale 1. Pass `brain.width`, `brain.height`, the scaled offset and `margin_px=round(MARGIN_PX * scale)`.
- Skip a window ledge when `py + height` is below the work area. For the taskbar, clamp `py` to the floor. She then sits on the taskbar's edge at floor height, with her toolbar reachable, instead of hanging 120 px below it.
- `_perch` becomes `(hwnd, rect, work_area)`. `_perch_lost` reports it when the current work area differs, for the taskbar too.
- `point_at_screen` uses the real rectangle's width and height.

## 6. Frontend contracts

### 6.1 `ui/avatar.js`

`startAvatar(canvas, url, options)`:
- Remove `keepFrame` and `preserveDrawingBuffer`. Pixels are now read in the task that drew them.
- Add `onFrame = null`. After each `renderer.render`, call `onFrame(gl, shift)` synchronously. `gl` is `renderer.getContext()`. `shift` is the largest movement in CSS px of her tracked points since the last drawn frame, or `Infinity` on the first frame and after a resize. It is never called while paused or `document.hidden`. Skip the `shift` work when `onFrame` is null, so the main window pays nothing.
- **Tracked points:** raw bones `head`, both `LowerArm`, `Hand`, `MiddleDistal`, `Foot` and `Toes`, where present, plus one point 0.25 m above the head bone. Use one scratch `Vector3`, `applyMatrix4`, `project(camera)`, and a `Float32Array` for the last positions.
- `frame()` returns early if the canvas size has not changed. Its first `ResizeObserver` call otherwise clears a canvas that has just been shown.

The returned object, `app.js` and `moves.js` do not change.

### 6.2 `ui/mascot.html`: layout
- `.figure` is always 320 x 350. `#avatar3d` fills it, is `visibility: hidden` until `.figure.ready`, and loses its `hidden` attribute. `#placeholder` stays 180 px wide, bottom centre, and is hidden once `.ready`. The canvas then has its real size from the start.
- Remove the bubble's `transform` and transition, and the placeholder's `breathe` animation. A cut window cannot follow a CSS animation without a loop. Both are small visible changes, and the user should be told.
- Remove `pywebview-drag-region` from the grip. On `mousedown` with `button === 0`: `preventDefault()` and `api().mascot_drag()`. Ignore the result.
- Bubble hit-testing stays as it is. Add a comment that a bubble without buttons is solid on purpose, because it covers visible content (criterion 17).

### 6.3 `ui/mascot.html`: outline

```js
const CELL = 2;               // CSS px per grid cell
const ALPHA_MIN = 64;         // More opaque than this counts as her
const BOX_PAD = 1;            // CSS px around the toolbar and bubble (offsetLeft is rounded)
const MAX_RUNS = 8;           // Per row; the last one runs to the end of the rest, so nothing is lost
const SAMPLE_EVERY = 7;       // Drawn frames between samples while she's still
const TRAVEL_PX = 1;          // Movement since the last sample that calls for a new one
const FAST_PX = 1, HOT_FRAMES = 20;   // Movement in one frame that means every frame, and for how long (hair settles)
const FRESH_FRAMES = 2;       // Drawn after a show before its first shape: the first is on screen by then
const FRESH_WAIT_MS = 500;    // No frames by then: send the outline we have
const CHECK_MS = 500, ACK_WAIT_MS = 1000;
```

**Buffers.** Allocated in `layout()`, which runs at start and on `resize`, and again only if the drawing buffer's size changes: RGBA bytes with a `Uint32Array` view; `Int16Array` lookups from source column and row to grid cell; `Uint8Array` grids `raw`, `canvasCells`, `placeholderCells` and `cells`; `Int16Array` run lists `next` and `sent`.

**Steps.**
- `sample(gl)`: `readPixels` the whole buffer (rows come bottom up). Mark each cell holding a pixel with alpha above `ALPHA_MIN`, then grow the marks by one cell in all 8 directions into `canvasCells`. Nothing marked: remove `.ready`, so the placeholder and its cells are used again. Anything marked: add `.ready`. Do this in the same task.
- **Placeholder:** trace it once through a 2D canvas when it has loaded and on `layout()`. If its pixels cannot be read (`file://`), use its box.
- `compose()`: copy the figure's cells, stamp the toolbar, and stamp the bubble if shown. Measure with `offsetLeft/Top/Width/Height`, not `getBoundingClientRect`. For each grid row use the **least** inset of the rounded corner in that row. The bubble's radii are 18, 18, 6, 18. Then write `next` as `x, y, w, h` in CSS px, top to bottom, left to right. Merge neighbouring rows only when their runs are identical.
- `flush()`: return if paused, no show id yet, still waiting for fresh frames, a call is in flight, `next` is empty, or `next` equals `sent`. Otherwise copy `next` to `sent` and call.

**Triggers.**
- `onFrame`: count travel, `hot` and skipped frames; sample when a rule above says so; then `compose` and `flush`.
- Bubble, voice buttons, fonts ready, placeholder loaded: `compose` and `flush` at once, in the same task, from the cells already held. While paused or `document.hidden`, only mark the boxes stale.
- One `setInterval(CHECK_MS)` replaces the 150 ms timer. If paused it returns. A call unanswered for `ACK_WAIT_MS` counts as failed. Then `flush`.

### 6.4 Page to Python

| Call | Arguments | Returns | Failure |
|---|---|---|---|
| `mascot_shape` | `showId` int from `pause`; `seq` int, +1 per call; `viewW`, `viewH` = `innerWidth`, `innerHeight`; `rects` string `"x,y,w,h,..."`, whole CSS px | `true`: in force now | `false` or rejected: forget `sent`, retry on the next frame or within 500 ms |
| `mascot_drag` | none | `true` if she moved, when the drag ends | `false`: nothing to do |
| `to_window`, `talk_now`, `set_muted`, `hello`, `avatar` | unchanged | unchanged | unchanged |

`rects` is a string because pywebview's `stringify` makes a bound function per array element. A string costs one.

### 6.5 Python to page

| Call | Order | Effect |
|---|---|---|
| `coco.pause(false, showId)` | After the window is shown and the pose calls are sent | Unpause; store `showId`; forget `sent`; wait for `FRESH_FRAMES` drawn frames, or `FRESH_WAIT_MS`, then sample and send. With no avatar yet, send the placeholder at once |
| `coco.pause(true)` | After the window is hidden | No drawing, sampling or sending |
| `sit`, `stand`, `walk`, `gazeTo`, `fidget`, `react`, `pointAt`, `receive`, `mouth`, `mouthTrack` | unchanged | unchanged |

`avatar.pause(p)` still gets one argument. The main page's `coco.pause(p)` does not change.

**Both halves must land together.** The new Python never reveals her with the old page.

## 7. GPU and CPU limits

**Hot loops with no allocation per pass**, apart from what is listed:
- `avatar.js` `tick` and the new shift measurement.
- `mascot.html` `onFrame`, `sample`, `compose` and `flush`. A **sent** shape allocates one string and one promise. An unsent one allocates nothing.
- Python: `apply_shape` builds one short list per applied shape. The region buffer is reused.

**Readback.** Today: 330 x 525 px at pixel ratio 1.5, 6.7 times a second, about 4.6 MB/s. New: 480 x 525 px, about 1.0 MB a read.

| State | Reads a second | About |
|---|---|---|
| Standing still | 4.3, plus one per 1 px of travel | 4.3 MB/s |
| Moving | at most 30, one per drawn frame | 30 MB/s |
| Paused, hidden, main window | 0 | 0 |

Two savings pay for it: no `preserveDrawingBuffer` copy per frame, and no software down-scaling. The pixel ratio cap (1.5) and 30 fps stay. A read waits for the GPU, so it can be slow while the language model is generating; that is already true today. **[live]** If criterion 24 fails, raise `SAMPLE_EVERY` first.

**Calls per second**

| Call | Limit |
|---|---|
| `mascot_shape` | 30 moving, about 4 to 6 still, 0 when unchanged or hidden |
| `gazeTo` | about 8 (as today) |
| Window moves | 30 from the brain, or 125 from a drag, never both |
| Show, hide, pause, seat, walk | only on a change |

## 8. File ownership

| Agent | Files |
|---|---|
| `backend` | `src/loop/window.py`, `src/loop/mascot_brain.py` |
| `frontend` | `src/loop/ui/mascot.html`, `src/loop/ui/avatar.js` |
| `qa` | `src/loop/tests/**` only |

Not touched by anyone: `window_edges.py`, `screen_point.py`, `ui/app.js`, `ui/moves.js`, `ui/index.html`, `ui/avatar/coco.vrm`, `ui/avatar/anims/`, the installed pywebview.

**Existing tests `qa` must update** (update, do not delete):

| Test | Why |
|---|---|
| `test_window`: `test_mascot_shape_is_harmless_without_a_windows_form_or_a_shape` | `set_shape` is gone. Same cases through `scale_shape` and `mb.set_window_region(0, ...)` |
| `test_window`: `World` | Patch `set_window_region`, `show_window` and `primary_button_down`; set `_mascot_handle = 1`; make `rect` use a window size that can be scaled. When the fake `_js` sees `coco.pause(false, id)`, it must call `app.apply_shape(id, 1, 320, 580, "0,0,320,580")`. Without that, long runs hit `SHAPE_WAIT_S`. Also assert `_view_lock` is free in `js` |
| `test_window`: `test_c2_dragging_her_off_a_perch_ends_it_at_once` | Moving the fake window no longer means a drag. Use `drag_mascot` |
| `test_window`: `test_fullscreen_during_perch_and_away_pauses_and_sends_no_gaze_or_cue` | Hiding is region and `show_window`, then pause; showing sends `pause(false, id)` after the pose; `Page.show/hide` is no longer used for her |
| `test_window`: `test_a_mode_switch_while_seated_stands_the_page_up_on_return` | Check its call order against section 5.5 |
| `test_mascot_page`: viewport, `test_reshape_and_toolbar_fit_window` | 320 x 580. Shapes start only after `coco.pause(false, 1)`, and the arguments changed |
| `test_mascot_page`: stand-in `avatar.js` | Must accept `onFrame`. The expected call lists should still hold |

`test_mascot_brain`, `test_window_edges`, `test_screen_point`, `test_avatar_page` and `test_window_page` should pass unchanged. A failure there is a bug or a wrong assumption here, not a reason to edit the test.

## 9. Verification for `qa`

Take a baseline **before** backend and frontend start. I have not run these. Never stash, reset or check out files. From the repo root in PowerShell:

```powershell
cd src\loop
python -m py_compile window.py mascot_brain.py
python -m unittest tests.test_mascot_brain -v
python -m unittest tests.test_window -v
python -m unittest tests.test_window_edges -v
python -m unittest tests.test_screen_point -v
python -m unittest tests.test_mascot_page -v
python -m unittest tests.test_avatar_page -v
python -m unittest tests.test_window_page -v
```

- Use `python -m unittest`, not pytest. `python` is the one on PATH (3.14 on this machine, where pywebview 6.2.1 is installed).
- The page tests need Playwright's Chromium and are **skipped** without it. A skip is not a pass. Some `test_avatar_page` tests also skip when the git-ignored model is missing.
- At the end, once: `python -m unittest discover -s tests`.

**How to test the outline (4 to 8).** Serve `ui/` over HTTP as `_unloaded_page` does. Route `**/avatar.js` to a stand-in that makes a WebGL canvas and draws an opaque box with `scissor` and `clear` in its own `requestAnimationFrame`. It then calls `opts.onFrame(gl, shift)` and records the box for that frame. The fake `mascot_shape` records its arguments and lets the test choose when and how it resolves. Move the box 2 CSS px a frame, which is the guaranteed padding.

**Live checks.** Record the display scale(s) and monitor layout, and the 2-minute idle CPU, GPU and memory baseline, before the change. Then go in this order, because the first two decide whether the rest is meaningful:
1. First minimize: does she appear within about a second of the page loading, with a transparent surround? If only after about 0.5 s every time, WebView2 is not drawing behind an empty region (Q6). If there is a solid background, use the Q7 fallback.
2. Return from a fullscreen video while typing in another window: focus stays there (16).
3. Drag (3), then clicks (18), clips and edges (9, 10), show and hide (15), scales (21), idle load (24).
4. Memory over the same 2 minutes. My estimate for the pywebview `_callbacks` growth is about 0.25 KB a call, or a few MB an hour while she stands. If it is worse, clear `mascot._callbacks` once a minute in the tick; we never pass callbacks.

## 10. Acceptance criteria map

B is backend, F is frontend. Live items are done by the user, with `qa` recording.

| # | Owner | Covered by |
|---|---|---|
| 1 | B | `test_window`: drag on a thread with a faked cursor and button; 2 s still; every move comes from the drag thread; state stays `dragged` |
| 2 | B | `test_window`: drop at x, one move to that monitor's floor, none for 1 s; press and release moves nothing, also while perched |
| 3 | B, F | Live |
| 4 | F | `test_mascot_page`: moving box in four directions, each frame inside its region or the one before |
| 5 | F | `test_mascot_page`: still box, toolbar, bubble; at most 4 CSS px on each axis |
| 6 | F | `test_mascot_page`: `mascot_shape` called in the same task as show and hide |
| 7 | B, F | `test_window`: old `seq` and old show id refused. `test_mascot_page`: one in flight; `false`, a rejection and no answer are each retried with an unchanged outline |
| 8 | F | `test_mascot_page`: no calls in 2 s of an unchanged outline; no `readPixels` or calls while paused |
| 9 | F, B | Live |
| 10 | F | Live. `test_avatar_page`: `shift` is above 0 when a hand moves, near 0 when still, `Infinity` first |
| 11 | B, F | `test_window`: no `show_window(True)` without an empty region first; `_revealed` only after a shape; after `SHAPE_WAIT_S` the main window is back and she is hidden. `test_mascot_page`: every shape covers the placeholder or figure |
| 12 | B, F | `test_window`: order is region, move, show, pose, `pause(false, id)`. `test_mascot_page`: the first shape comes after two new frames |
| 13 | B | `test_window`: one fullscreen poll does not hide her, two do; entering with one up never shows her. `is_foreground_fullscreen` with a faked `_user32`: another monitor is False |
| 14 | B | `test_window`: `to_window` before `loaded`, during `_make_mascot`, and between `_present` and the shape; late shape refused; she stays hidden |
| 15, 16 | B | Live. `test_window`: the mascot never calls `Page.show` |
| 17 | F | `test_mascot_page`: as 5, plus the comment |
| 18 | F, B | Live |
| 19 | B, F | `test_window`: `World` at 1, 1.25, 1.5 and 2: standing, both edges, both kinds of perch, start position. `scale_shape`: shared edges, no gaps |
| 20 | B | `test_window`: negative and stacked work areas; the work area changes while standing, perched on the taskbar and on a window; on the floor within 1 s |
| 21 | B, F | Live |
| 22 | B | `test_window`: `_mascot_loop` with a tick that raises, one log record, later ticks run |
| 23 | B | `test_mascot_brain`: `argtypes` set on the private handles; shared `ctypes.windll` untouched; no `windll` in the mascot code |
| 24 | F, B | Live, against the recorded baseline |
| 25 | qa | Section 9 |

## 11. Edge cases and risks

| Case | Expected |
|---|---|
| `mouseup` lost: Win+L, a UAC prompt, Alt+Tab mid-drag | The button reads as up; she drops |
| Whole drag happens while the tick is blocked in a page call | `drop` is still there for the next tick; she keeps the drop x |
| Second press before the drop is handled | Treated as the same drag; the drop x is kept |
| `to_window` or fullscreen during a drag | `_revealed` is False, so the drag ends; no late move |
| Mouse buttons swapped | `SM_SWAPBUTTON` is respected |
| Touch on the grip | No drag, as today |
| Model fails to load, or there is none | Placeholder and its outline |
| WebGL context lost | Empty sample, so the placeholder comes back until she draws again |
| Page script fails, or the page never loads | Main window back after 15 s, one warning |
| Reply to a shape is lost | Retried after 1 to 1.5 s |
| Bubble text grows while streaming | One shape per text batch, one in flight |
| Work area shorter than she is | Top edge wins, as today |
| Window rectangle off by 1 or 2 px on a mixed-scale monitor | Ignored (2 px tolerance), so no move every tick |
| Fractional scales such as 125% and 175% | Shared rounded edges: no 1 px lines in the cutout |

**Unresolved, for the user or a live run**
1. Display scale and monitors are unknown. At 100% on one monitor, most of R3 and R7 never shows.
2. Four behaviours rest on live checks: drawing behind an empty region (Q6), WinForms following a raw `ShowWindow` (Q7), transparency without pywebview's show on navigation (Q7), and region timing against fast limbs (Q2).
3. Walk speed may not match her drawn size, even at 100%. Should her pace change so her feet stay planted?
4. A maximized window with an auto-hiding taskbar may count as fullscreen, so she hides. That is today's behaviour and is left alone.
5. Three small visible changes: no bubble slide, no placeholder bobbing, and a taskbar perch at floor height.

## 12. Changes made during implementation and review

| Section | Now |
|---|---|
| 5.4, 5.5 (creation) | `size_mascot` sets the form's `ClientSize` to 320 x 580 times its scale, on the UI thread, while she is off screen. Without it pywebview's window came out as 304 x 541 at 100%, because the border is removed after the size is set. |
| 5.4, 5.5 (tick step 2) | The 15 s fallback is no longer in the tick, which a dead page blocks for good. A daemon thread, `_shape_watch`, calls `_check_shape` every `SHAPE_CHECK_S`. `to_window(unanswered=(switches, show_id))` rechecks under the lock, and `_pause_apart` pauses the page on its own thread. `_Sent.waiting` is gone. The wait includes creating the window. |
| 5.5 (minimize, restore) | Both use `_sync_main`, which shows or hides the main window to match `mascot_mode` and repeats if another switch landed meanwhile (`_switches`). `_making` allows only one mascot. A failed creation brings the main window back. |
| 5.5 (quit) | `quit` and `_set_up_mascot` exchange the window list under `_view_lock`, so a mascot finished after quit is destroyed. |
| 5.5 (tick step 11) | `coco.pause(false, id)` is skipped if that id is no longer current. |
| 6.1, 6.2 | The canvas is 320 x 430 at `top: -40px`; `.figure` stays 320 x 350. `startAvatar` takes `boxHeight: 350` and widens the vertical field of view to match, so her size and place are the same but no pose the app uses reaches the canvas edge. This replaces the 1.08 fallback in Q9. |
| 6.2 | A bubble without buttons takes its own click and does nothing. |
| 7 | A readback is about 1.24 MB at pixel ratio 1.5: about 5.3 MB/s standing still, at most about 37 MB/s moving. |
