from .items import Item


def format_qty(qty: float) -> str:
    return str(int(qty)) if qty == int(qty) else f"{qty:g}"


def format_item(item: Item) -> str:
    box = "[x]" if item.done else "[ ]"
    if item.qty == 1 and not item.unit:
        return f"{box} {item.name}"
    amount = format_qty(item.qty) + (f" {item.unit}" if item.unit else "")
    return f"{box} {amount} {item.name}"


def format_list(items: list[Item], hide_done: bool = False) -> str:
    return "\n".join(format_item(i) for i in items if not (hide_done and i.done))
