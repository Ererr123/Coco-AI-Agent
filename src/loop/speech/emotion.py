"""Stage 3 emotion/tone classifier (docs/coco-movement-plan.md).

Zero-GPU, deterministic keyword/punctuation scorer so it never competes with the local LLM on the GPU.
Most replies stay "neutral" (matching src/loop/persona.md: reactions are seasoning, not every line).
Face and clip mappings live in src/loop/ui/avatar.js (REACT_FACE, REACT_HINTS).
"""
from __future__ import annotations

import re

## First match wins, so order is priority. Kept narrow: a false reaction is worse than a neutral one.
_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("greet", re.compile(
        r"^\s*(?:hey|hi|hello|yo|sup|good\s+(?:morning|evening|afternoon)|welcome\s+back)"
        r"(?:\s+(?:there|coco|you|again))?[!.,]?\s*$", re.I)),
    ("sarcastic", re.compile(
        r"\b(?:let\s+me\s+guess|oh\s+sure|sure\s+thing|shocking|bold\s+strategy|"
        r"what\s+a\s+surprise|good\s+luck\s+with\s+that|brilliant\s+idea)\b", re.I)),
    ("dismissive", re.compile(
        r"\b(?:nope|nah|hard\s+pass|not\s+happening|doubt\s+it|forget\s+it|don't\s+bother|"
        r"no\s+chance|(?<!not\s)(?<!not\sa\s)terrible\s+idea|(?<!not\sa\s)bad\s+idea)\b", re.I)),
    ("amused", re.compile(
        r"\b(?:haha+|heh+|lol|lmao|hilarious|nice\s+try|oh\s+please|love\s+that\s+for\s+you)\b", re.I)),
    ("relieved", re.compile(
        r"\b(?:phew|thank\s+god|all\s+set|fixed\s+it|that\s+worked|crisis\s+averted)\b", re.I)),
)
_CURIOUS_START = re.compile(r"^(?:wait|huh|why|how|what\s+if)\b", re.I)


def classify(text: str | None) -> str:
    """Return a reaction emotion tag for one sentence of speech or a user message."""
    if not text or not isinstance(text, str):
        return "neutral"
    cleaned = text.replace("\u2019", "'").strip()   ## Curly apostrophe, so "don't" patterns match model output
    if not cleaned:
        return "neutral"
    for emotion, pattern in _RULES:
        if pattern.search(cleaned):
            return emotion
    if cleaned.endswith("?") or _CURIOUS_START.match(cleaned):
        return "curious"
    return "neutral"
