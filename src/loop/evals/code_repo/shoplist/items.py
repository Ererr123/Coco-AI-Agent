from dataclasses import dataclass


@dataclass
class Item:
    name: str
    qty: float = 1
    unit: str = ""
    done: bool = False

    def key(self) -> tuple[str, str]:
        """Two items are the same thing when their names match (any case) and their units match."""
        return (self.name.lower(), self.unit)
