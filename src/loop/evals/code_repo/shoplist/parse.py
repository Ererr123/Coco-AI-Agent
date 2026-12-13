"""Turn lines of text into Items: '2 kg flour', 'eggs x12', '[x] milk'."""
import re

from .items import Item

UNITS = {"g", "kg", "ml", "l", "pack", "packs", "can", "cans"}
QTY_FIRST = re.compile(r"^(\d+(?:\.\d+)?)\s+(.*)$")
QTY_LAST = re.compile(r"^(.*?)\s+x(\d+)$")


def normalize_unit(unit: str) -> str:
    unit = unit.lower()
    return {"packs": "pack", "cans": "can"}.get(unit, unit)


def parse_line(line: str) -> Item | None:
    """One line of a list, or None for blank lines, comments and the 'due:' line."""
    text = line.strip()
    if not text or text.startswith("#") or text.lower().startswith("due:"):
        return None

    done = False
    if text.startswith("[x]"):
        done = True
        text = text[3:].strip()
    elif text.startswith("[ ]"):
        text = text[3:].strip()

    qty, unit = 1.0, ""
    m = QTY_FIRST.match(text)
    if m:
        qty = float(m.group(1))
        text = m.group(2)
        first, _, rest = text.partition(" ")
        if first.lower() in UNITS and rest:
            unit = normalize_unit(first)
            text = rest
    else:
        m = QTY_LAST.match(text)
        if m:
            text, qty = m.group(1), float(m.group(2))

    return Item(name=text.strip(), qty=qty, unit=unit, done=done)


def parse_list(text: str) -> list[Item]:
    items = []
    for line in text.splitlines():
        item = parse_line(line)
        if item is not None:
            items.append(item)
    return items
