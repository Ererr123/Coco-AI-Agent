"""Stage 5 screen targeting helpers (docs/coco-movement-plan.md).

Finds a screen target using the cheapest source that works:
  1. Windows OCR word/line boxes
  2. UI Automation elements
  3. Vision model (Qwen3-VL) bounding box reply

Pure Python core with zero GUI dependency so it's fully testable off Windows.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class PointTarget:
    x: int          ## Box centre, physical screen pixels
    y: int
    w: int
    h: int
    source: str     ## "ocr", "uia", or "vision"
    label: str      ## Matched text, or the query for vision


def _norm(s: str) -> str:
    return " ".join(s.lower().strip().split())


def _rank_match(q: str, nl: str) -> int | None:
    ## Lower is better: 0 exact, 1 whole word, 2 substring, 3 label inside the query (4+ chars, so "a" can't match)
    if not nl:
        return None
    if nl == q:
        return 0
    if re.search(rf"\b{re.escape(q)}\b", nl):
        return 1
    if q in nl:
        return 2
    if len(nl) >= 4 and re.search(rf"\b{re.escape(nl)}\b", q):
        return 3
    return None


def _best_in_boxes(query: str, boxes: list[dict] | None, source: str) -> tuple[int, int, PointTarget] | None:
    q = _norm(query)
    if not q or not boxes:
        return None
    best: tuple[int, int, PointTarget] | None = None
    for b in boxes:
        label = str(b.get("text") or b.get("name") or "")
        nl = _norm(label)
        rank = _rank_match(q, nl)
        if rank is None:
            continue
        bx, by, bw, bh = b.get("x"), b.get("y"), b.get("w"), b.get("h")
        if bx is None or by is None:
            continue
        try:
            fx, fy = float(bx), float(by)
            fw = float(1 if bw is None else bw)
            fh = float(1 if bh is None else bh)
        except (TypeError, ValueError):
            continue
        if not all(map(math.isfinite, (fx, fy, fw, fh))):
            continue
        score = (rank, abs(len(nl) - len(q)))   ## Same rank: the label closest in length to the query wins
        if best is None or score < best[:2]:
            w = max(1, int(round(fw)))
            h = max(1, int(round(fh)))
            pt = PointTarget(x=int(round(fx)) + w // 2, y=int(round(fy)) + h // 2, w=w, h=h, source=source, label=label)
            best = (*score, pt)
    return best


def find_in_boxes(query: str, boxes: list[dict] | None, source: str) -> PointTarget | None:
    """Match query against boxes containing {text|name, x, y, w, h}. Exact/whole-word beats substring."""
    best = _best_in_boxes(query, boxes, source)
    return best[2] if best else None


def parse_vision_box(
    reply: str | None,
    screen_w: int,
    screen_h: int,
    query: str = "",
    coord_mode: str = "auto",
) -> PointTarget | None:
    """Parse a vision-model bounding box ([x1, y1, x2, y2]) in norm (0..1), qwen (0..1000), pixels, or auto."""
    if not reply or screen_w <= 0 or screen_h <= 0:
        return None
    nums: list[float] | None = None
    try:
        data = json.loads(reply)
        if isinstance(data, dict):
            for key in ("box", "bbox", "bbox_2d", "rect"):
                if isinstance(data.get(key), list) and len(data[key]) == 4:
                    nums = [float(v) for v in data[key]]
                    break
        elif isinstance(data, list) and len(data) == 4:
            nums = [float(v) for v in data]
    except Exception:
        pass
    if nums is None:
        m = re.search(r"\[\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*\]", reply)
        if not m:
            return None
        nums = [float(m.group(i)) for i in range(1, 5)]

    x1, y1, x2, y2 = nums
    if not all(math.isfinite(v) for v in (x1, y1, x2, y2)):
        return None
    max_v = max(abs(x1), abs(y1), abs(x2), abs(y2))
    mode = coord_mode.lower()
    if mode == "norm" or (mode == "auto" and max_v <= 1.0):
        x1, x2 = x1 * screen_w, x2 * screen_w
        y1, y2 = y1 * screen_h, y2 * screen_h
    ## Auto only assumes Qwen's 0..1000 grid on screens bigger than that, where it can't be ambiguous with pixels
    elif mode == "qwen" or (mode == "auto" and max_v <= 1000.0 and (screen_w > 1000 or screen_h > 1000)):
        x1, x2 = (x1 / 1000.0) * screen_w, (x2 / 1000.0) * screen_w
        y1, y2 = (y1 / 1000.0) * screen_h, (y2 / 1000.0) * screen_h

    lx, rx = min(x1, x2), max(x1, x2)
    ty, by = min(y1, y2), max(y1, y2)
    if rx <= 0 or lx >= screen_w or by <= 0 or ty >= screen_h:
        return None
    lx = max(0.0, min(float(screen_w), lx))
    rx = max(0.0, min(float(screen_w), rx))
    ty = max(0.0, min(float(screen_h), ty))
    by = max(0.0, min(float(screen_h), by))
    w = max(1, int(round(rx - lx)))
    h = max(1, int(round(by - ty)))
    return PointTarget(
        x=int(round((lx + rx) * 0.5)),
        y=int(round((ty + by) * 0.5)),
        w=w,
        h=h,
        source="vision",
        label=query.strip(),
    )


def locate_target(
    query: str,
    *,
    ocr_boxes: list[dict] | None = None,
    uia_elements: list[dict] | None = None,
    vision_reply: str | None = None,
    screen_w: int = 1920,
    screen_h: int = 1080,
    coord_mode: str = "auto",
) -> PointTarget | None:
    """Locate query across OCR & UIA by match quality (cheaper OCR breaks ties), then vision box."""
    ocr_hit = _best_in_boxes(query, ocr_boxes, "ocr")
    uia_hit = _best_in_boxes(query, uia_elements, "uia")
    if ocr_hit and uia_hit:
        ## Better rank wins; a tie goes to OCR
        return ocr_hit[2] if ocr_hit[0] <= uia_hit[0] else uia_hit[2]
    if ocr_hit:
        return ocr_hit[2]
    if uia_hit:
        return uia_hit[2]
    return parse_vision_box(vision_reply, screen_w, screen_h, query=query, coord_mode=coord_mode)


def walk_side_for_target(
    target_x: int,
    *,
    work_left: int = 0,
    work_w: int = 1920,
    mascot_w: int = 260,
    margin_px: int = 24,
    gap_px: int = 28,
) -> tuple[int, str]:
    """Return (mascot_x, facing) so she stands cleanly beside target_x without covering it."""
    lo = work_left + margin_px
    hi = max(lo, work_left + work_w - mascot_w - margin_px)
    stand_right = target_x + gap_px
    stand_left = target_x - mascot_w - gap_px
    if stand_right <= hi:   ## Prefer her right of the target, facing back toward it
        return (int(max(lo, stand_right)), "left")
    return (int(max(lo, min(hi, stand_left))), "right")


def aim_vector_from_screen(
    target_x: int,
    target_y: int,
    mascot_x: int,
    mascot_y: int,
    mascot_w: int = 260,
    mascot_h: int = 580,
    screen_w: int = 1920,
    screen_h: int = 1080,
) -> tuple[float, float, float]:
    """Convert a screen pixel point to normalized mascot-relative (dx, dy, dz).

    dx > 0 is screen-right (her left); dy > 0 is up; dz is forward reach.
    """
    sx = mascot_x + mascot_w * 0.5
    sy = mascot_y + mascot_h * 0.34   ## Roughly her shoulder
    dx = (target_x - sx) / max(1.0, screen_w * 0.35)
    dy = -(target_y - sy) / max(1.0, screen_h * 0.35)
    dx = round(max(-1.0, min(1.0, dx)), 3)
    dy = round(max(-1.0, min(1.0, dy)), 3)
    return (dx, dy, 0.75)
