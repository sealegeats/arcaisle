"""Store profiles — named aisle layouts that persist between sessions.

Every grocery store walks differently. A "store profile" is just a name
plus an ordered list of sections, so ArcAisle can sort a shopping list to
match the actual path you take through *your* store rather than some
generic order.

Profiles are saved as JSON in the user's config directory, so they
survive between runs (and survive app updates / rebuilds of the .exe).
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field, asdict
from pathlib import Path

# The canonical section list. New profiles start as a copy of this, and
# it's also the fallback ordering when no profile is selected. Kept here
# (not in categorizer) because it's really a "store layout" concept, and
# the categorizer only needs to know section *names*, not their order.
DEFAULT_SECTIONS = [
    "Produce",
    "Meat",
    "Deli",
    "Dairy",
    "Bakery / Bread",
    "Pantry / Dry Goods",
    "Frozen",
    "Beverages",
    "Household / Other",
]


@dataclass
class StoreProfile:
    """One named store and the order its sections should be shopped in.

    `sections` is the full ordered list. It always contains exactly the
    same set of section names as DEFAULT_SECTIONS — only the *order*
    differs between profiles — so the exporter can rely on every section
    having a home regardless of which profile is active.
    """

    name: str
    sections: list[str] = field(default_factory=lambda: list(DEFAULT_SECTIONS))

    def normalized(self) -> "StoreProfile":
        """Return a copy with the section list repaired if it drifted.

        Defensive: if a saved profile is missing a section (e.g. because a
        future version added one) or has a stale/unknown name, we fix it
        rather than letting the exporter choke. Known sections keep their
        saved order; missing ones are appended in canonical order.
        """
        known = [s for s in self.sections if s in DEFAULT_SECTIONS]
        seen = set(known)
        for section in DEFAULT_SECTIONS:
            if section not in seen:
                known.append(section)
        # De-dupe while preserving order, just in case.
        deduped: list[str] = []
        for s in known:
            if s not in deduped:
                deduped.append(s)
        return StoreProfile(name=self.name, sections=deduped)

    def rank(self, section: str) -> int:
        """Sort index for a section under this profile's layout."""
        try:
            return self.sections.index(section)
        except ValueError:
            return len(self.sections)  # unknown sections sink to the bottom


def _config_dir() -> Path:
    """Where ArcAisle keeps its config — platform-appropriate, created lazily.

    Windows: %APPDATA%\\ArcAisle
    macOS:   ~/Library/Application Support/ArcAisle
    Linux:   ~/.config/ArcAisle  (or $XDG_CONFIG_HOME)
    """
    if os.name == "nt":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    elif sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Application Support")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    path = Path(base) / "ArcAisle"
    path.mkdir(parents=True, exist_ok=True)
    return path


_CONFIG_FILE = "stores.json"


class StoreLibrary:
    """The collection of saved store profiles, plus load/save to disk.

    Always contains at least one profile — if the config file is missing
    or unreadable, it falls back to a single default "Standard Layout"
    store so the rest of the app never has to handle an empty library.
    """

    def __init__(self) -> None:
        self.profiles: list[StoreProfile] = []
        self.active_name: str = ""
        self.load()

    # -- disk -------------------------------------------------------------

    @property
    def _path(self) -> Path:
        return _config_dir() / _CONFIG_FILE

    def load(self) -> None:
        """Read profiles from disk; fall back to a default on any problem."""
        try:
            with open(self._path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            profiles = [
                StoreProfile(name=p["name"], sections=p["sections"]).normalized()
                for p in data.get("profiles", [])
            ]
            active = data.get("active", "")
        except (FileNotFoundError, json.JSONDecodeError, KeyError, TypeError):
            profiles, active = [], ""

        if not profiles:
            profiles = [StoreProfile(name="Standard Layout")]
        self.profiles = profiles

        # Make sure the active pointer names a profile that actually exists.
        names = {p.name for p in profiles}
        self.active_name = active if active in names else profiles[0].name

    def save(self) -> None:
        """Write the current library to disk. Best-effort — never raises."""
        try:
            payload = {
                "active": self.active_name,
                "profiles": [asdict(p) for p in self.profiles],
            }
            with open(self._path, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2)
        except OSError:
            # Can't write config (permissions, read-only disk) — the app
            # still works for this session, profiles just won't persist.
            pass

    # -- accessors --------------------------------------------------------

    @property
    def active(self) -> StoreProfile:
        """The currently selected profile (guaranteed to exist)."""
        for p in self.profiles:
            if p.name == self.active_name:
                return p
        return self.profiles[0]

    def names(self) -> list[str]:
        return [p.name for p in self.profiles]

    def get(self, name: str) -> StoreProfile | None:
        for p in self.profiles:
            if p.name == name:
                return p
        return None

    def set_active(self, name: str) -> None:
        if self.get(name) is not None:
            self.active_name = name
            self.save()

    # -- mutations --------------------------------------------------------

    def add(self, name: str) -> StoreProfile | None:
        """Create a new profile (default section order). Returns it, or None.

        None means the name was blank or already taken — the UI should
        surface that rather than silently creating a duplicate.
        """
        name = name.strip()
        if not name or self.get(name) is not None:
            return None
        profile = StoreProfile(name=name)
        self.profiles.append(profile)
        self.save()
        return profile

    def rename(self, old: str, new: str) -> bool:
        new = new.strip()
        if not new or self.get(new) is not None:
            return False
        profile = self.get(old)
        if profile is None:
            return False
        profile.name = new
        if self.active_name == old:
            self.active_name = new
        self.save()
        return True

    def delete(self, name: str) -> bool:
        """Remove a profile. Refuses to delete the last one."""
        if len(self.profiles) <= 1:
            return False
        profile = self.get(name)
        if profile is None:
            return False
        self.profiles.remove(profile)
        if self.active_name == name:
            self.active_name = self.profiles[0].name
        self.save()
        return True

    def update_sections(self, name: str, sections: list[str]) -> bool:
        """Replace a profile's section ordering (used by the layout editor)."""
        profile = self.get(name)
        if profile is None:
            return False
        profile.sections = sections
        normalized = profile.normalized()
        profile.sections = normalized.sections
        self.save()
        return True
