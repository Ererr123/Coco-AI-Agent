"""Stage 4 roaming mascot brain (docs/coco-movement-plan.md, docs/coco-look.md).

Pure Python decision loop with zero GUI dependency so it's fully testable without Windows.
Win32 helpers (cursor and button, idle seconds, moving, showing and clipping her window) are isolated at the bottom
and return harmless defaults off Windows.
"""
from __future__ import annotations

import os
import random
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass

AWAY_SECONDS = 5 * 60.0       ## User idle this long: she settles in
try:
    BORED_SECONDS = max(1.0, float(os.environ.get("COCO_ROAM_S", "18.0")))   ## First roam after she appears
except ValueError:
    BORED_SECONDS = 18.0
BORED_HOLD_S = 8.0            ## Bored lasts this long, not one frame
## Composed Walk covers 0.61 m/step * 1.67 steps/s = 1.02 m/s. At timeScale 0.65 (~0.66 m/s) and ~323 px/m
## in the 260x580 mascot, 214 px/s keeps her feet planted against the desktop.
WALK_TIME_SCALE = 0.65
WALK_SPEED_PX_S = 214.0
MARGIN_PX = 24                ## Gap kept from the work-area edges
MASCOT_WIDTH = 320
MASCOT_HEIGHT = 580
MAX_SHAPE_RECTS = 5000        ## The most boxes her window's outline may have

## Seconds unless noted. Ranges are drawn fresh each time, so nothing repeats on a short cycle
ACTION_GAP = (30.0, 55.0)        ## Between unprompted actions
SIT_S = (25.0, 60.0)
PERCH_S = (30.0, 60.0)
COMMAND_SIT_S = (120.0, 240.0)   ## You asked, so she stays longer
SEAT_CHANGE = (60.0, 180.0)
ROAM_AFTER_SIT = (8.0, 20.0)
DROP_PAUSE = (1.0, 2.0)
ARRIVE_SETTLE = 2.0              ## The walk's stop clip finishes first
BUSY_GRACE = 4.0
STOP_HOLD_S = 60.0
RISE_DELAY = (0.8, 1.5)
GREET_AFTER_RISE = 0.6
GREET_GAP = 600.0
CURSOR_IDLE_S = 4.0
CURSOR_HOLD_S = 8.0
CURSOR_REST = (6.0, 14.0)
CURSOR_MOVE_PX = 4
GLANCE_DELAY = (0.5, 1.5)
GLANCE_HOLD_S = 1.5
GLANCE_GAP = 60.0
PERCH_NEAR_PX = 40               ## This close to a ledge she sits without walking over first

ACTIONS = ("fidget", "fidget", "fidget", "sit", "sit", "perch")
FIDGETS = ("cocky", "cuff", "glove", "glance")
SEATS = ("hands resting", "cross legged", "impatiently")

## Whole utterance only, so "how do I stand up a server" does nothing
_BODY_COMMANDS = {
    "sit_mode": r"(?:sitting|sit) mode",
    "idle_mode": r"(?:idle|roam|stand|standing) mode",
    "sit": r"sit(?: down)?|(?:have|take) a seat|sit on the taskbar",
    "stand": r"stand(?: up)?|get up",
    "stop": r"stop (?:walking|moving)|stay still",
    "perch": r"perch|(?:perch|sit) on (?:a |the )?window",
    "walk": r"(?:walk|roam) around|go for a walk",
    "left": r"walk left",
    "right": r"walk right",
    "front": r"walk (?:forward|outward|toward me)",
    "back": r"walk (?:back|backward|away|inward)",
    "point": r"point (?:at (?:this|that)|here|there)",
}
_NAME = "coco|cocoa|koko"   ## As the recognizer hears it (speech/session.py)
## One word per repeat, separator required: anything looser backtracks exponentially on "hey Coco, hey Coco, ..."
_POLITE = rf"(?:(?:hey|hi|ok|okay|please|{_NAME})[\s,.!]+)*"
_BODY_RE = re.compile(
    r"(?:so[\s,]+)?" + _POLITE + r"(?:(?:can you|could you|would you|go and|go)[\s,]+)?" + _POLITE
    + "(?:" + "|".join(f"(?P<{kind}>{phrases})" for kind, phrases in _BODY_COMMANDS.items()) + ")"
    + r"(?:\s+(?:for a (?:bit|while|minute|sec)|for me|now|there))?(?:[\s,.!]+(?:please|" + _NAME + "))*")


def parse_body_command(text: str) -> str | None:
    """sit, stand, stop, walk, left, right, perch or point when the whole line asks for it, else None."""
    m = _BODY_RE.fullmatch(" ".join((text or "").lower().split()).rstrip(" .!?"))
    return m.lastgroup if m else None


class Bag:
    """Shuffle bag: every item before any repeat, and nothing twice in a row."""

    def __init__(self, items, rng: random.Random):
        self.items = tuple(items)
        self.rng = rng
        self._left: list[str] = []
        self._last = None

    def pop(self) -> str:
        if not self._left:
            for _ in range(500):   ## Bounded: a one-item bag has no order without a repeat
                order = self.rng.sample(self.items, len(self.items))
                if all(a != b for a, b in zip([self._last, *order], order, strict=False)):
                    break
            self._left = order[::-1]
        self._last = self._left.pop()
        return self._last


@dataclass
class Observation:
    screen_w: int = 1920
    screen_h: int = 1080
    taskbar_y: int = 1032
    work_left: int = 0
    work_top: int = 0
    mouse_x: int = 960
    mouse_y: int = 540
    idle_s: float = 0.0
    dragging: bool = False
    fullscreen: bool = False
    window_x: int | None = None   ## Real window X during/after a drag (the user moved it, not the brain)
    window_y: int | None = None   ## Real window Y during/after a drag (preserved instead of snapping to taskbar)
    now: float = 0.0
    busy: bool = False            ## She's thinking, using a tool, speaking or waiting on you
    perch_ok: bool = True         ## The window under her is where it was
    foreground: int = 0           ## Handle; 0: none, the shell, or one of her own windows
    fg_x: int = 0                 ## Centre of that window
    fg_y: int = 0


@dataclass
class Decision:
    state: str          ## "idle", "walk", "bored", "sit", "perched", "away", "dragged", "hidden"
    x: int
    y: int
    facing: str         ## "front", "left", "right"
    gaze: tuple[float, float] | None   ## (x, y) in -1..1 from her head, +y up. None: released, her own glances
    visible: bool
    sit: str | None = None             ## Seated clip hint; None: standing
    cue: tuple[str, str] | None = None  ## This tick only: ("fidget", hint), ("perch", ""), ("react", "greet")


class MascotBrain:
    """Drives Coco's desktop mascot position, state, facing, and eye tracking."""

    def __init__(
        self,
        start_x: int = 1480,
        start_y: int = 552,
        width: int = MASCOT_WIDTH,
        height: int = MASCOT_HEIGHT,
        rng: random.Random | None = None,
    ):
        self.x = float(start_x)
        self.y = float(start_y)
        self.width = width
        self.height = height
        self.rng = rng or random.Random()
        self.state = "idle"
        self.facing = "front"
        self.mode = "idle"       ## "idle" (autonomous roaming) or "sitting" (stays cross-legged with gestures)
        self._custom_y: float | None = None
        self._depth_walk_until = 0.0
        self.target_x: float | None = None
        self.next_roam_at = 0.0
        self.bored_until = 0.0
        self.next_action_at = 0.0
        self.sit: str | None = None
        self.perched: tuple[float, float] | None = None
        self._actions = Bag(ACTIONS, self.rng)
        self._fidgets = Bag(FIDGETS, self.rng)
        self._seats = Bag(SEATS, self.rng)   ## Shared by sits, perches and away: no clip twice running
        self._sit_until = 0.0
        self._seat_change_at = 0.0
        self._was_dragging = False
        self._was_away = False
        self._was_hidden = False
        self._ledge: tuple[float, float] | None = None   ## The perch she's walking over to
        self._approach_from = 0.0
        self._approach_s = 0.0
        self._rise_at: float | None = None
        self._greet_at: float | None = None
        self._drop_at: float | None = None
        self._greeted_at = -float("inf")
        self._attended_at = -float("inf")
        self._anchor: tuple[int, int] | None = None   ## Where the cursor last counted as moving
        self._moved_at = 0.0
        self._hold_since: float | None = None
        self._rest_until = 0.0
        self._fg: int | None = None
        self._glance: tuple[float, int, int] | None = None   ## (start, x, y)
        self._glanced_at = -float("inf")
        self._span = self._bounds_x(Observation())   ## Last seen walking range, for commands

    @property
    def scale(self) -> float:
        """Her window's screen pixels per page pixel: distances below are given at 1."""
        return self.width / MASCOT_WIDTH

    def resize(self, width: int, height: int) -> None:
        """Her window's real size, in screen pixels."""
        self.width, self.height = width, height

    def _bounds_x(self, obs: Observation) -> tuple[float, float]:
        margin = MARGIN_PX * self.scale
        lo = float(obs.work_left + margin)
        hi = max(lo, float(obs.work_left + obs.screen_w - self.width - margin))
        return lo, hi

    def _clamp_x(self, x: float, obs: Observation) -> float:
        lo, hi = self._bounds_x(obs)
        return max(lo, min(hi, x))

    def _toward(self, obs: Observation, px: float, py: float) -> tuple[float, float]:
        cx = self.x + self.width * 0.5
        cy = self.y + self.height * 0.25   ## Roughly her head
        dx = (px - cx) / max(1.0, obs.screen_w * 0.35)
        dy = -(py - cy) / max(1.0, obs.screen_h * 0.35)
        return (round(max(-1.0, min(1.0, dx)), 3), round(max(-1.0, min(1.0, dy)), 3))

    def _gaze(self, obs: Observation) -> tuple[float, float] | None:
        now = obs.now
        if (self._anchor is None or abs(obs.mouse_x - self._anchor[0]) > CURSOR_MOVE_PX
                or abs(obs.mouse_y - self._anchor[1]) > CURSOR_MOVE_PX):
            self._anchor = (obs.mouse_x, obs.mouse_y)
            self._moved_at = now
        held = now - self._moved_at < CURSOR_IDLE_S and now >= self._rest_until
        if not held:
            self._hold_since = None
        elif self._hold_since is None:
            self._hold_since = now
        elif now - self._hold_since >= CURSOR_HOLD_S:   ## Staring is enough: look away for a while
            self._rest_until = now + self.rng.uniform(*CURSOR_REST)
            self._hold_since = None
            held = False

        if obs.foreground and obs.foreground != self._fg:
            if self._fg is not None and now - self._glanced_at >= GLANCE_GAP:
                self._glanced_at = now
                self._glance = (now + self.rng.uniform(*GLANCE_DELAY), obs.fg_x, obs.fg_y)
            self._fg = obs.foreground
        if self._glance:
            start, gx, gy = self._glance
            if now >= start + GLANCE_HOLD_S:
                self._glance = None
            elif now >= start:
                return self._toward(obs, gx, gy)
        return self._toward(obs, obs.mouse_x, obs.mouse_y) if held else None

    def _decide(self, facing: str, gaze: tuple[float, float] | None, *, y: float | None = None,
                visible: bool = True, cue: tuple[str, str] | None = None) -> Decision:
        return Decision(self.state, int(round(self.x)), int(round(self.y if y is None else y)), facing, gaze, visible,
                        self.sit, cue)

    def _next_seat(self, now: float) -> None:
        self.sit = self._seats.pop()
        self._seat_change_at = now + self.rng.uniform(*SEAT_CHANGE)

    def _stand(self, now: float) -> None:
        self.sit = self.perched = self._rise_at = None
        ## The walk to a perch comes out of the gap after it, so actions stay as close together as before
        self.next_action_at = now + max(ACTION_GAP[0], self.rng.uniform(*ACTION_GAP) - self._approach_s)
        self._approach_s = 0.0
        self.next_roam_at = max(self.next_roam_at, now + self.rng.uniform(*ROAM_AFTER_SIT))

    def _fidget(self, now: float) -> tuple[str, str]:
        self.bored_until = now + BORED_HOLD_S
        self.next_action_at = self.bored_until + self.rng.uniform(*ACTION_GAP)
        return ("fidget", self._fidgets.pop())

    def attend(self, now: float) -> None:
        """You asked her for something. Spoken requests don't reset the OS idle time, so without this she'd
        count you as away and undo it."""
        self._attended_at = now

    def perch(self, x: int, y: int, now: float) -> None:
        """She takes the ledge at (x, y): at once if she's under it, else she walks there on the floor first."""
        self.sit = self.perched = self.target_x = self._rise_at = self._greet_at = self._drop_at = None
        self._was_away = False
        self.bored_until = 0.0
        self.next_action_at = now + self.rng.uniform(*ACTION_GAP)
        self._ledge = (float(x), float(y))
        self._approach_from = now
        if abs(x - self.x) <= PERCH_NEAR_PX * self.scale:
            self._settle(float(x), now)
        else:
            self.target_x = float(x)
            self.state = "walk"
            self.facing = "right" if x > self.x else "left"

    def _settle(self, x: float, now: float) -> None:
        """Up onto the ledge. The perch and seat timers start here, not when she set off."""
        self.x, self.y = self.perched = (x, self._ledge[1])
        self._ledge = self.target_x = None
        self._approach_s = now - self._approach_from
        self._next_seat(now)
        self._sit_until = now + self.rng.uniform(*PERCH_S)
        self.next_action_at = now + self.rng.uniform(*ACTION_GAP)
        self.state, self.facing = "perched", "front"

    def _cancel_approach(self, now: float) -> None:
        if not self._ledge:
            return
        self._ledge = self.target_x = None
        self.next_roam_at = max(self.next_roam_at, now + self.rng.uniform(*ROAM_AFTER_SIT))
        if self.state == "walk":
            self.state, self.facing = "idle", "front"

    def _clamp_y(self, y: float, obs: Observation) -> float:
        floor_y = float(max(obs.work_top, obs.taskbar_y - self.height))
        return max(float(obs.work_top), min(floor_y, y))

    def set_mode(self, mode: str, now: float) -> str:
        """Switch between 'idle' (normal roaming) and 'sitting' (crossed legs with gestures)."""
        want = "sitting" if str(mode).lower() in ("sitting", "sit") else "idle"
        self.mode = want
        self.attend(now)
        self._cancel_approach(now)
        self._drop_at = None
        self._rise_at = self._greet_at = None
        self.bored_until = 0.0
        if want == "sitting":
            self.target_x = self.perched = None
            self.sit = "cross legged"
            self._sit_until = float("inf")
            self._seat_change_at = float("inf")
            self.state, self.facing = "sit", "front"
        else:
            self.sit = None
            self._sit_until = 0.0
            self._seat_change_at = 0.0
            self.state, self.facing = "idle", "front"
            self.next_roam_at = now + self.rng.uniform(*ROAM_AFTER_SIT)
            self.next_action_at = now + self.rng.uniform(*ACTION_GAP)
        return self.mode

    def command(self, kind: str, now: float) -> bool:
        """sit_mode, idle_mode, sit, stand, stop, walk, left, right, front or back. False when she can't."""
        if kind == "sit_mode":
            self.set_mode("sitting", now)
            return True
        if kind == "idle_mode":
            self.set_mode("idle", now)
            return True
        if self.state in ("hidden", "dragged") or kind not in ("sit", "stand", "stop", "walk", "left", "right", "front", "back"):
            return False
        if kind in ("front", "back"):
            if self.mode == "sitting":
                self.mode = "idle"
            if self.sit:
                self._stand(now)
            self.attend(now)
            self._cancel_approach(now)
            self.target_x = None
            self._depth_walk_until = now + 3.0
            self.state, self.facing = "walk", kind
            return True
        lo, hi = self._span
        dest = lo if kind == "left" else hi
        if kind == "walk":
            near = 120.0 * self.scale
            spans = [(a, b) for a, b in ((lo, self.x - near), (self.x + near, hi)) if b >= a]
            if not spans:
                return False
            dest = self.rng.uniform(*self.rng.choice(spans))
        self.attend(now)
        self._cancel_approach(now)
        self._drop_at = None
        if kind == "stop":
            self.target_x = None
            self.next_roam_at = now + STOP_HOLD_S
            ## Pointing stops her first: a sit or perch coming due would cut the point short
            self.next_action_at = max(self.next_action_at, now + self.rng.uniform(*ACTION_GAP))
            if self.state == "walk":
                self.state, self.facing = "idle", "front"
            return True
        self._was_away = False
        self._rise_at = self._greet_at = None
        if kind == "stand":
            if self.sit:
                self._stand(now)
                self.state = "idle"
            return True
        self.bored_until = 0.0
        if kind == "sit":
            self.target_x = self.perched = None   ## The floor, wherever she was
            if self.sit is None:
                self._next_seat(now)
            self._sit_until = now + self.rng.uniform(*COMMAND_SIT_S)
            self.state, self.facing = "sit", "front"
            return True
        if self.sit:
            self._stand(now)
        self.target_x = dest
        self.state = "walk"
        self.facing = "right" if dest > self.x else "left"
        return True

    def reset(self, x: int, now: float) -> None:
        """The mascot was just shown: standing, a new schedule, new gaze baselines."""
        self.x = float(x)
        self.state, self.facing = "idle", "front"
        self.sit = self.perched = self.target_x = None
        self._rise_at = self._greet_at = self._drop_at = self._glance = None
        self._anchor = self._fg = self._hold_since = None
        self._was_dragging = self._was_away = self._was_hidden = False
        self._ledge = None
        self.bored_until = self._rest_until = self._approach_s = 0.0
        self.next_roam_at = now + BORED_SECONDS
        self.next_action_at = now + self.rng.uniform(*ACTION_GAP)

    def step(self, obs: Observation, dt: float) -> Decision:
        dt = max(0.0, min(float(dt), 0.25))   ## A stalled frame must not teleport her
        floor_y = float(max(obs.work_top, obs.taskbar_y - self.height))
        now = obs.now
        self._span = self._bounds_x(obs)

        if obs.fullscreen:
            if self._rise_at is not None:   ## Still in the away sit: do the slow rise afterwards
                self._rise_at = None
                self._was_away = True
            if self.sit and not self._was_away:
                self._stand(now)
            self._greet_at = self._drop_at = self._glance = None
            self._anchor = self._fg = self._hold_since = None
            self._cancel_approach(now)
            self.target_x = None
            self._was_hidden = True
            self.state = "hidden"
            return self._decide("front", None, y=floor_y, visible=False)

        if self._was_hidden:   ## The timers ran on while she was out of sight: don't act the moment she's back
            self._was_hidden = False
            self.next_action_at = max(self.next_action_at, now + self.rng.uniform(*ACTION_GAP))
            self.next_roam_at = max(self.next_roam_at, now + self.rng.uniform(*ROAM_AFTER_SIT))

        if obs.dragging:
            self._cancel_approach(now)
            if self.sit:
                self._stand(now)
            self._was_away = False
            self._rise_at = self._greet_at = self._drop_at = self._glance = None
            self._was_dragging = True
            self.state = "dragged"
            self.target_x = None
            self.bored_until = 0.0
            if obs.window_x is not None:
                self.x = float(obs.window_x)
            if obs.window_y is not None:
                self._custom_y = self._clamp_y(float(obs.window_y), obs)
                self.y = self._custom_y
            self.next_roam_at = now + self.rng.uniform(25.0, 45.0)
            return self._decide("front", (0.0, 0.0))

        if self._was_dragging:   ## Just dropped: keep both drop X and drop Y (clamped inside work area)
            self._was_dragging = False
            if obs.window_x is not None:
                self.x = float(obs.window_x)
            if obs.window_y is not None:
                self._custom_y = self._clamp_y(float(obs.window_y), obs)
            self.state = "sit" if self.mode == "sitting" else "idle"
            self.facing = "front"
            self.next_roam_at = now + self.rng.uniform(35.0, 65.0)
            self.next_action_at = now + self.rng.uniform(*ACTION_GAP)
            self._drop_at = None if self.mode == "sitting" else now + self.rng.uniform(*DROP_PAUSE)

        if self.perched:
            self.x, self.y = self.perched
        else:
            self.y = self._clamp_y(self._custom_y, obs) if self._custom_y is not None else floor_y
            self.x = self._clamp_x(self.x, obs)
        if self.target_x is not None:
            self.target_x = self._clamp_x(self.target_x, obs)

        if self.mode == "sitting":
            self.sit = "cross legged"
            self.target_x = self.perched = None
            self.state, self.facing = "sit", "front"
            cue = None
            if not obs.busy and now >= self.next_action_at:
                cue = self._fidget(now)
            return self._decide("front", self._gaze(obs), cue=cue)

        if obs.idle_s >= AWAY_SECONDS and now - self._attended_at >= AWAY_SECONDS:
            if self.perched:
                self.perched = None
                self.y = floor_y
                self.x = self._clamp_x(self.x, obs)
            if not self._was_away or self.sit is None:
                self._was_away = True
                if self.sit is None:
                    self._next_seat(now)
                else:
                    self._seat_change_at = now + self.rng.uniform(*SEAT_CHANGE)
            elif now >= self._seat_change_at:
                self._next_seat(now)
            self._cancel_approach(now)
            self.state = "away"
            self.target_x = self._rise_at = self._greet_at = self._drop_at = self._glance = None
            self.bored_until = 0.0
            self.facing = "front"
            return self._decide("front", None)

        if self._was_away:   ## Back: she takes a moment before getting up
            self._was_away = False
            self.next_roam_at = now + self.rng.uniform(35.0, 65.0)
            self.next_action_at = now + self.rng.uniform(*ACTION_GAP)
            self._rise_at = now + self.rng.uniform(*RISE_DELAY)

        if self.next_roam_at <= 0.0:   ## First step: schedule the first roam and action
            self.next_roam_at = now + BORED_SECONDS
        if self.next_action_at <= 0.0:
            self.next_action_at = now + self.rng.uniform(*ACTION_GAP)

        gaze = self._gaze(obs)
        if self._depth_walk_until > 0.0:
            if now < self._depth_walk_until:
                self.state = "walk"
                return self._decide(self.facing, None)
            self._depth_walk_until = 0.0
            self.state, self.facing = "idle", "front"
        if self._rise_at is not None:
            if now < self._rise_at:
                self.state, self.facing = "idle", "front"
                return self._decide("front", gaze)
            self.sit = self._rise_at = None
            if now - self._greeted_at >= GREET_GAP:
                self._greet_at = now + GREET_AFTER_RISE

        cue = None
        if self._greet_at is not None and now >= self._greet_at:
            cue = ("react", "greet")
            self._greeted_at = now
            self._greet_at = None

        if self.sit:
            if now >= self._sit_until or (self.perched and not obs.perch_ok):
                self._stand(now)
                self.y = floor_y
                self.x = self._clamp_x(self.x, obs)
            else:
                if now >= self._seat_change_at:
                    self._next_seat(now)
                self.state = "perched" if self.perched else "sit"
                self.facing = "front"
                return self._decide("front", gaze, cue=cue)

        if obs.busy:   ## Start nothing while she's working; a walk under way still finishes
            self.next_action_at = max(self.next_action_at, now + BUSY_GRACE)
            self.next_roam_at = max(self.next_roam_at, now + BUSY_GRACE)
            self._drop_at = None

        if not obs.perch_ok:   ## The window she was heading for moved or closed
            self._cancel_approach(now)

        if self.target_x is not None:
            diff = self.target_x - self.x
            step_dist = WALK_SPEED_PX_S * self.scale * dt
            if abs(diff) <= step_dist + 1.0:   ## Arrives this frame: land exactly, no overshoot jitter
                self.x = self._clamp_x(self.target_x, obs)
                self.target_x = None
                if self._ledge:
                    self._settle(self.x, now)
                    return self._decide("front", gaze, cue=cue)
                self.state = "idle"
                self.facing = "front"
                self.next_roam_at = max(self.next_roam_at, now + self.rng.uniform(22.0, 42.0))
                self.next_action_at = max(self.next_action_at, now + ARRIVE_SETTLE)
            else:
                direction = 1.0 if diff > 0 else -1.0
                self.x = self._clamp_x(self.x + direction * step_dist, obs)
                self.state = "walk"
                self.facing = "right" if direction > 0 else "left"
                return self._decide(self.facing, None, cue=cue)

        if self._drop_at is not None and now >= self._drop_at:
            self._drop_at = None
            cue = self._fidget(now)

        self.facing = "front"
        if now < self.bored_until:
            self.state = "bored"
        elif now >= self.next_action_at:
            kind = self._actions.pop()
            self.state = "idle"
            if kind == "fidget":
                cue = self._fidget(now)
                self.state = "bored"
            elif kind == "sit":
                self._next_seat(now)
                self._sit_until = now + self.rng.uniform(*SIT_S)
                self.state = "sit"
            else:   ## The caller finds a ledge and calls perch()
                cue = ("perch", "")
                self.next_action_at = now + self.rng.uniform(*ACTION_GAP)
        elif now >= self.next_roam_at:
            lo, hi = self._span
            dest = self.rng.uniform(lo, hi)
            if abs(dest - self.x) < 120.0 * self.scale:   ## Too short to be worth a walk: try again later
                self.state = "idle"
                self.next_roam_at = now + self.rng.uniform(16.0, 30.0)
            else:
                self.target_x = dest
                self.state = "walk"
                self.facing = "right" if dest > self.x else "left"
        else:
            self.state = "idle"

        return self._decide(self.facing, None if self.state == "walk" else gaze, cue=cue)


## ---------- Win32 helpers: harmless defaults off Windows ----------

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    class _POINT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    class _RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

    class _MONITORINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", ctypes.c_uint32),
            ("rcMonitor", _RECT),
            ("rcWork", _RECT),
            ("dwFlags", ctypes.c_uint32),
        ]

    class _LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint32)]

    ## RGNDATA: a 32-byte header, then one RECT per box. Reused for every shape
    _region_data = (ctypes.c_long * (8 + 4 * MAX_SHAPE_RECTS))()

    ## Private WinDLL handles: setting argtypes on the shared ctypes.windll would change them for pywebview too
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    _kernel32.GetTickCount.argtypes = []
    _kernel32.GetTickCount.restype = ctypes.c_uint32
    _user32.GetCursorPos.argtypes = [ctypes.POINTER(_POINT)]
    _user32.GetCursorPos.restype = wintypes.BOOL
    _user32.GetLastInputInfo.argtypes = [ctypes.POINTER(_LASTINPUTINFO)]
    _user32.GetLastInputInfo.restype = wintypes.BOOL
    _user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.ShowWindow.restype = wintypes.BOOL
    _user32.SetWindowRgn.argtypes = [wintypes.HWND, wintypes.HRGN, wintypes.BOOL]
    _user32.SetWindowRgn.restype = ctypes.c_int
    _user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    _user32.GetAsyncKeyState.restype = ctypes.c_short
    _user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    _user32.GetSystemMetrics.restype = ctypes.c_int
    _gdi32.CreateRectRgn.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
    _gdi32.CreateRectRgn.restype = wintypes.HRGN
    _gdi32.ExtCreateRegion.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p]
    _gdi32.ExtCreateRegion.restype = wintypes.HRGN
    _gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    _gdi32.DeleteObject.restype = wintypes.BOOL
    _user32.SetWindowPos.argtypes = [
        wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint
    ]
    _user32.SetWindowPos.restype = wintypes.BOOL
    _user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(_RECT)]
    _user32.GetWindowRect.restype = wintypes.BOOL
    _user32.GetForegroundWindow.argtypes = []
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetClassNameW.restype = ctypes.c_int
    _user32.MonitorFromWindow.argtypes = [wintypes.HWND, ctypes.c_uint32]
    _user32.MonitorFromWindow.restype = wintypes.HMONITOR
    _user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MONITORINFO)]
    _user32.GetMonitorInfoW.restype = wintypes.BOOL
    _user32.SystemParametersInfoW.argtypes = [ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
    _user32.SystemParametersInfoW.restype = wintypes.BOOL
    _user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD
else:
    _user32 = None
    _kernel32 = None
    _gdi32 = None

_MONITOR_DEFAULTTONEAREST = 2
_WORK_AREA_FALLBACK = (0, 0, 1920, 1032)
_SHELL_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd",
                  "XamlExplorerHostIslandWindow", "MultitaskingViewFrame", "ForegroundStaging"}   ## Win+Tab, Alt+Tab


def get_work_area(hwnd: int | None = None) -> tuple[int, int, int, int]:
    """Return (work_left, work_top, work_width, work_height) for hwnd's monitor, or primary screen."""
    if not _user32:
        return _WORK_AREA_FALLBACK
    try:
        if hwnd:
            hmon = _user32.MonitorFromWindow(hwnd, _MONITOR_DEFAULTTONEAREST)
            if hmon:
                mi = _MONITORINFO()
                mi.cbSize = ctypes.sizeof(_MONITORINFO)
                if _user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                    r = mi.rcWork
                    return (int(r.left), int(r.top), int(r.right - r.left), int(r.bottom - r.top))
        SPI_GETWORKAREA = 0x0030
        r = _RECT()
        if _user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(r), 0):
            return (int(r.left), int(r.top), int(r.right - r.left), int(r.bottom - r.top))
    except Exception:
        pass
    return _WORK_AREA_FALLBACK


def get_window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    """Return (left, top, right, bottom) of hwnd in physical screen pixels, or None."""
    if not _user32 or not hwnd:
        return None
    try:
        r = _RECT()
        if _user32.GetWindowRect(hwnd, ctypes.byref(r)):
            return (int(r.left), int(r.top), int(r.right), int(r.bottom))
    except Exception:
        pass
    return None


def is_foreground_fullscreen(hwnd: int = 0) -> bool:
    """Return True if a non-desktop foreground window other than hwnd covers its entire monitor, and that monitor is
    the one hwnd is on. 0: any monitor."""
    if not _user32:
        return False
    try:
        fg = _user32.GetForegroundWindow()
        if not fg or (hwnd and int(fg) == hwnd):
            return False
        cls_buf = ctypes.create_unicode_buffer(64)
        if (
            _user32.GetClassNameW(fg, cls_buf, 64)
            and cls_buf.value in _SHELL_CLASSES
        ):   ## The desktop and taskbar span the monitor too, but aren't fullscreen apps
            return False
        r = _RECT()
        if not _user32.GetWindowRect(fg, ctypes.byref(r)):
            return False
        hmon = _user32.MonitorFromWindow(fg, _MONITOR_DEFAULTTONEAREST)
        if not hmon or (hwnd and _user32.MonitorFromWindow(hwnd, _MONITOR_DEFAULTTONEAREST) != hmon):
            return False   ## A fullscreen app on another monitor doesn't cover her
        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(_MONITORINFO)
        if not _user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            return False
        m = mi.rcMonitor
        return (
            r.left <= m.left and r.top <= m.top
            and r.right >= m.right and r.bottom >= m.bottom
        )
    except Exception:
        return False


def foreground_window() -> tuple[int, int, int]:
    """(handle, centre x, centre y) of the window you're using; (0, 0, 0) for the shell or one of hers.
    Never reads its title."""
    if not _user32:
        return (0, 0, 0)
    try:
        fg = _user32.GetForegroundWindow()
        if not fg:
            return (0, 0, 0)
        pid = wintypes.DWORD()
        _user32.GetWindowThreadProcessId(fg, ctypes.byref(pid))
        cls_buf = ctypes.create_unicode_buffer(64)
        if pid.value == os.getpid() or (
                _user32.GetClassNameW(fg, cls_buf, 64) and cls_buf.value in _SHELL_CLASSES):
            return (0, 0, 0)
        r = _RECT()
        if not _user32.GetWindowRect(fg, ctypes.byref(r)):
            return (0, 0, 0)
        return (int(fg), (r.left + r.right) // 2, (r.top + r.bottom) // 2)
    except Exception:
        return (0, 0, 0)


def get_cursor_pos() -> tuple[int, int]:
    if not _user32:
        return (0, 0)
    try:
        pt = _POINT()
        _user32.GetCursorPos(ctypes.byref(pt))
        return (int(pt.x), int(pt.y))
    except Exception:
        return (0, 0)


def get_idle_seconds() -> float:
    if not _user32 or not _kernel32:
        return 0.0
    try:
        lii = _LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(_LASTINPUTINFO)
        if not _user32.GetLastInputInfo(ctypes.byref(lii)):
            return 0.0
        millis = (_kernel32.GetTickCount() - lii.dwTime) & 0xFFFFFFFF   ## Both wrap at 2^32 ms (~49.7 days)
        return max(0.0, millis / 1000.0)
    except Exception:
        return 0.0


def move_window(hwnd: int, x: int, y: int) -> bool:
    """Move a top-level window without resizing or activating it (SetWindowPos)."""
    if not _user32:
        return False
    try:
        SWP_NOSIZE = 0x0001
        SWP_NOZORDER = 0x0004
        SWP_NOACTIVATE = 0x0010
        return bool(_user32.SetWindowPos(
            hwnd, None, int(x), int(y), 0, 0,
            SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE,
        ))
    except Exception:
        return False


def set_window_region(hwnd: int, boxes: Sequence[int] = ()) -> bool:
    """Clips hwnd to boxes: flat [left, top, right, bottom, ...] in window pixels, in rows from the top, left to
    right, not overlapping. Empty: an empty region (nothing visible, no clicks). False: nothing changed."""
    ## Not thread-safe (one shared buffer): the caller holds App._view_lock
    size = len(boxes)
    if not _user32 or not hwnd or size % 4 or size > 4 * MAX_SHAPE_RECTS:
        return False
    try:
        if not size:
            region = _gdi32.CreateRectRgn(0, 0, 0, 0)
        else:
            left, top, right, bottom = boxes[0], boxes[1], boxes[2], boxes[3]
            for i in range(4, size, 4):
                left, top = min(left, boxes[i]), min(top, boxes[i + 1])
                right, bottom = max(right, boxes[i + 2]), max(bottom, boxes[i + 3])
            data = _region_data
            data[0], data[1], data[2], data[3] = 32, 1, size // 4, size * 4   ## Header size, RDH_RECTANGLES, count, bytes
            data[4], data[5], data[6], data[7] = left, top, right, bottom
            data[8:8 + size] = boxes
            region = _gdi32.ExtCreateRegion(None, 32 + size * 4, data)
        if not region:
            return False
        if _user32.SetWindowRgn(hwnd, region, True):
            return True   ## Windows owns the region now
        _gdi32.DeleteObject(region)
    except Exception:
        pass
    return False


def show_window(hwnd: int, visible: bool) -> bool:
    """Shows hwnd without activating it, or hides it. False only if the call could not be made: ShowWindow returns
    the previous state, not success."""
    if not _user32 or not hwnd:
        return False
    try:
        _user32.ShowWindow(hwnd, 4 if visible else 0)   ## SW_SHOWNOACTIVATE, SW_HIDE
        return True
    except Exception:
        return False


def primary_button_down() -> bool:
    """Is the main mouse button held right now? Polled, so a mouseup the page never got can't strand a drag."""
    if not _user32:
        return False
    try:
        ## GetAsyncKeyState reads the physical button; SM_SWAPBUTTON: the right one is the main one
        key = 0x02 if _user32.GetSystemMetrics(23) else 0x01
        return bool(_user32.GetAsyncKeyState(key) & 0x8000)
    except Exception:
        return False
