import argparse
import sys
from pathlib import Path

from .dates import parse_due
from .format import format_list
from .merge import merge_items
from .parse import parse_list


def main(argv: list[str] | None = None, out=None) -> int:
    out = out or sys.stdout
    p = argparse.ArgumentParser(prog="shoplist", description="Show a shopping list.")
    p.add_argument("file", help="the list, one item per line")
    p.add_argument("--merge", action="store_true", help="combine duplicate items")
    p.add_argument("--sort", action="store_true", help="sort by name")
    p.add_argument("--hide-done", action="store_true", help="leave out ticked items")
    args = p.parse_args(argv)

    path = Path(args.file)
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    items = parse_list(text)
    if args.merge:
        items = merge_items(items)
    if args.sort:
        items = sorted(items, key=lambda i: i.name.lower())

    due = parse_due(text)
    if due:
        print(f"Due {due.isoformat()}", file=out)
    print(format_list(items, hide_done=args.hide_done), file=out)
    return 0
