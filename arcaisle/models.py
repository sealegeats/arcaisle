"""Core data structures for the grocery list generator.

A GroceryList holds Item objects grouped by source (a recipe name or the
"Manual Items" bucket). The list is the single source of truth that the UI
renders and that the exporters consume.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

MANUAL_SOURCE = "Manual Items"


@dataclass
class Item:
    """A single line on the grocery list.

    Attributes:
        raw: The ingredient text exactly as it came in (e.g. "1/2 onion,
            finely diced"). Kept so the prep detail isn't lost in the
            interactive checklist.
        source: Where it came from — a recipe title, or MANUAL_SOURCE.
        section: Store section, assigned by the categorizer (e.g. "Produce").
        on_hand: Whether the user has checked this off as already owned.
    """

    raw: str
    source: str = MANUAL_SOURCE
    section: str = "Pantry / Dry Goods"
    on_hand: bool = False

    @property
    def display(self) -> str:
        """Whitespace-collapsed version of the raw text for showing in the UI."""
        return " ".join(self.raw.split())


class GroceryList:
    """The master running list, grouped by source.

    This is intentionally a thin wrapper around a list of Items rather than a
    nested dict — grouping is a view concern, so it's computed on demand and
    the underlying storage stays simple to reason about.
    """

    def __init__(self) -> None:
        self._items: list[Item] = []

    def __len__(self) -> int:
        return len(self._items)

    def __iter__(self):
        return iter(self._items)

    @property
    def is_empty(self) -> bool:
        return not self._items

    def add(self, raw: str, source: str = MANUAL_SOURCE, section: str | None = None) -> Item | None:
        """Add one item. Returns the new Item, or None if it was blank/duplicate.

        Duplicates are skipped *within the same source* — the same recipe
        listing "salt" twice is noise, but "salt" appearing in two different
        recipes is kept, because the consolidation step downstream is what
        merges across recipes.
        """
        text = " ".join(raw.split())
        if not text:
            return None
        for existing in self._items:
            if existing.source == source and existing.display.lower() == text.lower():
                return None
        item = Item(raw=text, source=source)
        if section is not None:
            item.section = section
        self._items.append(item)
        return item

    def add_batch(self, raws: Iterable[str], source: str = MANUAL_SOURCE) -> list[Item]:
        """Add several items from one source; returns only the ones that stuck."""
        added: list[Item] = []
        for raw in raws:
            item = self.add(raw, source=source)
            if item is not None:
                added.append(item)
        return added

    def remove(self, item: Item) -> None:
        if item in self._items:
            self._items.remove(item)

    def clear(self) -> None:
        self._items.clear()

    def sources(self) -> list[str]:
        """Distinct sources in insertion order, with Manual Items pushed last."""
        seen: list[str] = []
        for item in self._items:
            if item.source not in seen:
                seen.append(item.source)
        # Capture insertion order *before* sorting, so the key can reference a
        # stable index instead of indexing into the list being mutated.
        order = {src: i for i, src in enumerate(seen)}
        seen.sort(key=lambda s: (s == MANUAL_SOURCE, order[s]))
        return seen

    def grouped_by_source(self) -> dict[str, list[Item]]:
        """Items bucketed by source — the shape the checklist UI wants."""
        groups: dict[str, list[Item]] = {src: [] for src in self.sources()}
        for item in self._items:
            groups[item.source].append(item)
        return groups

    def remaining(self) -> list[Item]:
        """Items NOT marked as on-hand — i.e. what still needs buying."""
        return [item for item in self._items if not item.on_hand]

    def on_hand_count(self) -> int:
        return sum(1 for item in self._items if item.on_hand)
