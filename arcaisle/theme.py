"""ArcReact design-system constants for the Tkinter UI.

Centralizes the palette and font choices so the rest of the GUI never
hardcodes a hex value. Colors are straight from the ArcReact brand
standard; fonts resolve at runtime because Tkinter can only use fonts
actually installed on the machine.
"""

from __future__ import annotations

import tkinter.font as tkfont

# --- ArcReact palette ----------------------------------------------------
NAVY = "#0A1628"          # base background
NAVY_PANEL = "#11203a"    # raised panels / cards
NAVY_INPUT = "#0d1d35"    # text input wells
NAVY_LINE = "#1f3357"     # borders / separators
ORANGE = "#FF6B1A"        # primary accent
ORANGE_HOVER = "#ff7d36"
TEAL = "#0E8A6E"          # success / "ok" states
BLUE = "#2A7FD4"          # info / cross-references
GOLD = "#C8860A"          # warnings
INK = "#eef3fb"           # primary text
MUTED = "#8497b5"         # secondary text
ERR = "#e0533a"           # error text

# --- fonts ---------------------------------------------------------------
# ArcReact uses Barlow Condensed for display and DM Sans for body. Neither
# is a system font, so we check what's actually installed and fall back to
# the closest stock option. _resolve() must run after a Tk root exists.

_DISPLAY_CANDIDATES = ["Barlow Condensed", "Oswald", "Bebas Neue",
                       "Arial Narrow", "Segoe UI Semibold"]
_BODY_CANDIDATES = ["DM Sans", "Segoe UI", "Helvetica Neue", "Arial"]

# Filled in by init_fonts(); the rest of the GUI imports these names.
DISPLAY_FAMILY = "Arial"
BODY_FAMILY = "Arial"


def _first_available(candidates: list[str], fallback: str) -> str:
    """Return the first font family that's actually installed."""
    available = {f.lower() for f in tkfont.families()}
    for name in candidates:
        if name.lower() in available:
            return name
    return fallback


def init_fonts() -> tuple[str, str]:
    """Resolve the display/body font families. Call once, after Tk() exists.

    Returns (display_family, body_family) and also stores them on the
    module so `from theme import DISPLAY_FAMILY` works everywhere else.
    """
    global DISPLAY_FAMILY, BODY_FAMILY
    DISPLAY_FAMILY = _first_available(_DISPLAY_CANDIDATES, "Arial")
    BODY_FAMILY = _first_available(_BODY_CANDIDATES, "Arial")
    return DISPLAY_FAMILY, BODY_FAMILY


# Font tuples are built lazily via these helpers so they pick up whatever
# init_fonts() resolved, rather than freezing the fallback at import time.
def display(size: int, weight: str = "bold") -> tuple:
    return (DISPLAY_FAMILY, size, weight)


def body(size: int, weight: str = "normal") -> tuple:
    return (BODY_FAMILY, size, weight)
