"""Combine duplicate items on a list."""
from .items import Item


def merge_items(items: list[Item]) -> list[Item]:
    merged: dict[tuple[str, str], Item] = {}
    for item in items:
        k = item.key()
        if k in merged:
            existing = merged[k]
            existing.qty += item.qty
            existing.done = existing.done and item.done
        else:
            merged[k] = Item(item.name, item.qty, item.unit, item.done)
    return list(merged.values())
