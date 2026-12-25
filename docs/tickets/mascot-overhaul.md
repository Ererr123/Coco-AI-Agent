# Ticket: Make the small mascot window solid

Branch: `coco-movement`. Paths are relative to `src/loop/` unless stated. Line numbers are from the working tree on 2026-12-24, including uncommitted changes. `pywebview:` means the installed library's `webview/platforms/winforms.py` (or `edgechromium.py` where named).

## Goal
The small desktop form drags, shows, hides and clips cleanly, takes clicks only where she is, and stays in the right place on any display scale or monitor layout. No new features.

## User story
As Coco's user, I want the small form to behave like a solid object on my desktop, so that I never notice the window around her.

## Problem statement
Reported symptoms: window glitches, cutout tearing and flicker, clipping of the character, drag and move jitter, show/hide flash, click-through issues, DPI and multi-monitor bugs. Nothing below was run; this is a code audit. "Confirmed" means the mechanism follows from the code. It does not mean the severity was measured. "Suspected" needs a live check.

## Root causes, ranked by user impact

### R1. The brain and the drag fight over the window (confirmed). Drag jitter.
- The drag is pywebview's: each `mousemove` on the grip moves the window on the UI thread (`ui/mascot.html:85`; pywebview `js/customize.js:44-48`, `util.py:276-278`, winforms `620-643`).
- The brain thread only infers a drag from "the rectangle differs from where I put it" (`window.py:910-912, 923`).
- While dragged, the brain returns y = floor (`mascot_brain.py:370-384`), so the same tick moves her off the cursor to the floor (`window.py:951`). The next `mousemove` puts her back.
- If the mouse is held still for one tick (32 ms), `dragging` is False, the brain treats it as a drop and snaps to the floor (`mascot_brain.py:386-399`) while the button is still down.
- The rectangle is read at the start of the tick and written at the end, so a brain move can also rewind x over a newer drag move.
- Nothing knows whether the mouse button is down. Position has two owners.

### R2. The cutout trails the picture and has no vertical margin (confirmed; severity needs live check). Tearing, flicker, clipping.
- The page draws at 30 fps (`ui/mascot.html:205`), but the outline is sampled by a separate 150 ms timer (`ui/mascot.html:259`), then crosses to Python and is applied later (`window.py:679-682, 67-91`). The region always describes an older frame.
- `PAD` is added left and right only; rows get exactly `CELL` px with no padding above or below (`ui/mascot.html:233-235`). Head, hair, raised hands and feet are cut when they move.
- Where the stale or padded region has no pixel, the near-black form backdrop shows (`window.py:51, 55-64`), so she gets a dark rim up to `PAD` wide that lags her limbs.
- The outline is sampled at half resolution with an alpha cutoff of 64 (`ui/mascot.html:217-230`), so thin strands can drop in and out.
- The speech bubble is painted or removed at once, but its region follows up to 150 ms later (`ui/mascot.html:253, 259`): a clipped bubble on show, a dark bubble-shaped block on hide.

### R3. Logical and physical sizes are mixed (confirmed by code; visible only above 100% display scale). DPI, clipping.
- pywebview multiplies the requested 320x580 by the display scale (pywebview winforms `208-209`).
- The brain, perch and pointing code treat the window as 320x580 physical pixels (`window.py:722, 731, 1035, 1050-1061`; `mascot_brain.py:347, 184-187`).
- At 150% the window is 480x870, so `floor_y = taskbar_y - 580` puts its bottom 290 px below the work area: feet and toolbar are off screen or over the taskbar, and the right clamp lets her hang off the edge.
- The start position uses physical screen size and is then scaled again (`window.py:1189-1191`; pywebview winforms `214-220, 1082-1100`). It also assumes `screens[0]` and a 56 px taskbar.
- Walk speed and seat offset are fixed physical pixels (`mascot_brain.py:24`; `window.py:1042`), so feet skate and sits misalign at other scales (suspected).

### R4. She is shown before she is ready, and re-shown stale (mostly confirmed). Show/hide flash.
- a. First appearance: pywebview shows a transparent window as soon as navigation starts (pywebview edgechromium `346-349`), before any region exists. She is a 320x580 (times scale) near-black box until the page's first `reshape()` (`window.py:1192-1198`). If the page script fails, the box stays. Confirmed; how long it lasts needs a live check.
- b. The first shape can be the toolbar only (image or canvas not yet painted when the canvas is unhidden, `ui/mascot.html:211-212, 251`), so she blinks out. Suspected.
- c. Re-show: `show()` runs before the move and before `pause(false)` (`window.py:942-951, 1210-1215`), so the old frame, old region and old position flash first. Confirmed.
- d. Fullscreen detection is polled with no debounce (`window.py:900-903`), so a brief full-monitor window (shell overlays, snipping) blinks her. Confirmed no debounce; which overlays trigger it is suspected.
- e. A fullscreen app on **any** monitor hides her, even on a different one (`mascot_brain.py:615-643`). Confirmed.
- f. Returning to the mascot while a fullscreen app is up shows her, then hides her on the next poll (`window.py:1214-1215`). Confirmed.
- g. Switching back to the main window before the mascot page has loaded: navigation can show the mascot after `to_window` hid it (`window.py:1200-1203`; pywebview edgechromium `346-349`). Confirmed path, narrow.
- h. `show()` calls `Activate()` (pywebview winforms `494-502`, edgechromium `349`), which may take focus from the app in use despite `focus=False`. Suspected.

### R5. Shape delivery is unordered and unverified (confirmed). Flicker, stuck cutout.
- pywebview runs each `mascot_shape` call on a new thread (`util.py:335-336`), so an older outline can be applied after a newer one.
- `lastShape` is recorded before the call and its result is ignored (`ui/mascot.html:257`). A failed or overtaken shape is not resent until the outline changes; with the static placeholder and reduced motion it may never change.
- `set_shape` uses the shared `ctypes.windll` with no argtypes (`window.py:79`), against the private-DLL rule, and builds one GDI region per rect for up to hundreds of rects per update (`window.py:83-87`), plus fresh arrays and a JSON key on the page every 150 ms (`ui/mascot.html:250-256`).

### R6. Clicks are taken where she is not (confirmed). Click-through.
- The padded rim (up to 6 CSS px each side) and the stale region belong to the window, so they swallow desktop clicks and, over the figure box, open the main window (`ui/mascot.html:233-235, 260`).
- A bubble without buttons is in the region but has `pointer-events: none` (`ui/mascot.html:30, 253`): it blocks the desktop and does nothing. Low impact, since it covers visible content.
- No other click-through defect was found: outside the region, Windows passes clicks through.

### R7. Mixed-scale monitors (suspected, needs live check). Multi-monitor.
- The process is only system-DPI aware (pywebview winforms `819-820`), so on a monitor with another scale Windows virtualizes coordinates and may bitmap-stretch her.
- WebView2 may report that monitor's `devicePixelRatio` while the host's coordinates use the system scale, so the region would be scaled wrong (`ui/mascot.html:254-255`).
- Drag coordinates are multiplied by one window scale (pywebview winforms `626-630`), so she may jump when crossing monitors.
- Related, confirmed: a taskbar perch is never re-checked (`window.py:869-870`), so after a monitor or work-area change she can sit at stale coordinates until the sit ends.

### R8. The canvas may be too small for wide poses (suspected, needs live check). Clipping.
- The window is 320 wide "for walking stride" (`window.py:722`), but the canvas is 220x350 (`ui/mascot.html:51`), so the extra width gives the character nothing. Framing is fixed from the rest pose (`ui/avatar.js:135-148`); extended arms (point clips), hair tips or toes could hit the canvas edge.

### R9. Fragility in the loop (confirmed; no trigger found)
- `_mascot_loop` has no exception handling (`window.py:859-863`): one error freezes her for the rest of the session.
- Page calls block the same thread that moves her, with no timeout (`window.py:1080-1085`; pywebview edgechromium `136-165`), and `gazeTo` can fire nearly every tick (`window.py:962-965`). This may cause walk stutter (suspected).

### Checked and not a defect
GDI regions are freed or handed to Windows correctly; negative monitor coordinates are handled and tested; `_body_lock` is not held across page or window calls; `mascot_brain` and `window_edges` use private DLLs.

## Acceptance criteria
**[T]** = automated test (`unittest` or Playwright, faked OS and page, no real window, no `coco.vrm` or `anims/`). **[L]** = live check by the user on real hardware. Numbers are PM proposals; keep them as named constants.

### Drag
1. [ ] [T] While a drag is in progress, including 2 s with the mouse held still, the brain thread issues no `move_window` and the state stays `dragged`. It ends only on button release.
2. [ ] [T] After release she keeps the drop x, lands once on the floor of the monitor she was dropped on, and does not move again for at least 1 s. A press and release with no movement moves nothing.
3. [ ] [L] Dragging in circles and pausing mid-air for 3 s: she stays under the cursor with no jumping, and never keeps following after release.

### Cutout and clipping
4. [ ] [T] For a stand-in figure moving in all four directions, every opaque pixel (alpha > 64) of each painted frame lies inside the region in force for that frame, or the delay is at most one frame (33 ms) with a margin that covers one frame of motion on all four sides.
5. [ ] [T] The region extends no more than 4 CSS px beyond opaque content, the toolbar and a visible bubble.
6. [ ] [T] Bubble show and hide update the region within one frame.
7. [ ] [T] Shapes are applied in the order produced; an older one never replaces a newer one. A failed apply is retried without waiting for the outline to change.
8. [ ] [T] An unchanged outline makes no call to Python. A paused or hidden page does no outline work.
9. [ ] [L] Through idle, walk both ways, turn, sit, perch, talk and all three point clips on a light and a dark desktop: no cut-off hair, hands or feet, no flashing blocks, no dark halo wider than a thin outline.
10. [ ] [L] The canvas edge never cuts her in any of those clips (R8).

### Show and hide
11. [ ] [T] The mascot is never visible without an applied region that includes the figure or placeholder. This covers first minimize, later minimizes and return from fullscreen. If the page never sends a shape, a documented fallback applies and no full dark box is left on screen.
12. [ ] [T] On re-show, position and a current frame and region are in place before she becomes visible.
13. [ ] [T] She hides only for a fullscreen app on her own monitor that has been fullscreen for at least 2 consecutive polls, and is never shown while one is up.
14. [ ] [T] A switch back to the main window at any point, including before the mascot page loads, leaves the mascot hidden.
15. [ ] [L] 20 minimize and restore cycles, opening and closing a fullscreen video, Win+Tab and a screen snip: no flash, no jump.
16. [ ] [L] Showing her does not take keyboard focus from the app in use (type continuously while a fullscreen app closes).

### Clicks
17. [ ] [T] A bubble without buttons is either excluded from hit testing or is deliberately documented as solid. No invisible area outside the margin in criterion 5 takes clicks.
18. [ ] [L] Clicking right beside her reaches the app underneath; clicking her opens the window; all toolbar and bubble buttons work, including just after she moves.

### Scale and monitors
19. [ ] [T] With faked scales of 100, 125, 150 and 200%, the figure and toolbar lie wholly inside the work area when standing, walking to either edge and perching; the start position is on screen; the region is in the same units as the window.
20. [ ] [T] With work areas at negative and stacked coordinates and different heights, a drop, a walk and a perch stay on that monitor's work area. A removed monitor or changed work area puts her back on a visible floor within 1 s.
21. [ ] [L] At the user's scale(s), and across two monitors with different scale if available: correct size, sharp, cutout aligned, feet on the taskbar, drag crosses without jumping.

### Robustness and regression
22. [ ] [T] An exception in one mascot tick is logged once and the loop continues.
23. [ ] [T] All Win32 calls added or touched for the mascot use private `ctypes.WinDLL` handles with argtypes and restype set.
24. [ ] [L] Idle CPU and GPU in Task Manager, averaged over 2 minutes, are no higher than before the change (record the baseline first).
25. [ ] [T] `test_window`, `test_mascot_brain`, `test_window_edges`, `test_mascot_page`, `test_avatar_page`, `test_window_page` and `test_screen_point` pass. Tests that encode a changed behaviour are updated, not deleted. `test_mascot_page` uses the real window size (320x580, not 260x580).

## Dependencies / risks
- The working tree holds much uncommitted work in these files. It is the current truth; build on it.
- The user's display scale and monitor layout are unknown. They decide how urgent R3 and R7 are. Ask before the live pass, and have `qa` record them.
- Changing process DPI awareness affects the main window too, and pywebview's own coordinate math.
- pywebview internals (drag, show on navigation, `Activate`) may force a workaround. Do not edit the installed library.
- A tighter or faster outline costs CPU; criterion 24 bounds it.
- Faked tests cannot show tearing or flash. The [L] items are required before this is done.

## Non-goals
- No new behaviours, clips, gestures, gaze or cadence changes. `docs/tickets/coco-reactivity.md` is a separate ticket and is not re-scoped here.
- No redesign of the toolbar, bubble or look.
- No replacement of three.js, pywebview or WebView2, and no rewrite of the brain or renderer beyond what a root cause needs.
- No main-window changes, except where a shared path (mode switch, DPI) requires it.
- No physics, lip sync, voice, persona or LLM changes.
- No macOS or Linux work.

## Constraints
- Do not touch `ui/avatar/coco.vrm` or `ui/avatar/anims/`.
- Private `ctypes.WinDLL` instances, not the shared `ctypes.windll`.
- No per-frame allocations in hot loops.
- Python comments use `##`, JS comments use `//`.
- Idle GPU and CPU use must not go up.
- The repo is public: no personal information in docs, code or tests.
- No commit or push; no reverting uncommitted work.

## Handoff to `architect`
Design the smallest change that meets the criteria.
1. Who owns the window position during a drag? Options: a press/release signal from the page, polling the button state in the brain thread, or a Python-owned drag (which also removes pywebview's `screenX` math). Which survives a lost `mouseup`?
2. Should the outline be produced in the render loop, on the drawn frame, instead of a timer? What margin, at what cost? Is a region needed per frame, or can a stable padded envelope per pose do it without a visible backdrop?
3. Is there a better route than `SetWindowRgn` with a solid backdrop (per-pixel alpha or layered hosting) within pywebview? The comment at `window.py:46-50` says colour keying loses mouse input. State why any alternative is rejected.
4. How should shapes be ordered and acknowledged (sequence number, one in flight)? `ExtCreateRegion` for a single allocation-free apply?
5. Which unit does the brain use, and where is the one conversion (window size, walk speed, seat offset, start position)? Is per-monitor-v2 awareness worth it, given what pywebview and WinForms then do?
6. How to keep her invisible until the first shape, given pywebview shows on navigation and `_js` needs a loaded page? Consider opacity or an empty region (`set_shape` currently refuses empty, `window.py:75-76`).
7. Can `show` be made non-activating without editing the library (`ShowWindow` with `SW_SHOWNOACTIVATE`)?
8. Is it enough to check the fullscreen window's monitor against hers?
9. Should the canvas fill the window width (R8), and what does that do to outline cost?

## Open questions for the user
- What display scale and monitors do you use?
- Which symptom bothers you most, so it can be fixed and checked first?
