"""Consolidation and export — turns the running list into final artifacts.

The app's flow is: batch in -> review/prune in the app -> export. This
module does the work behind the second and third steps:

  * build_review_lines()  — consolidates raw items into a clean, reviewable
                            shopping list (duplicates merged, recipe
                            editorial stripped, sorted by store aisle)
  * build_text_list()     — renders the kept review lines as plain text
  * build_html_checklist()— renders them as a standalone HTML checklist

Consolidation is deliberately light: merging "1 onion" + "1/2 onion" is
about not double-buying, not recipe scaling, so quantities round up for a
small buffer and the math otherwise stays out of the way.
"""

from __future__ import annotations

import html
import re
from collections import defaultdict
from dataclasses import dataclass, field

from .categorizer import categorize, SECTION_ORDER, sort_key
from .models import GroceryList, Item, MANUAL_SOURCE
from .stores import StoreProfile
from . import APP_VERSION

# ---------------------------------------------------------------------------
# Consolidation
# ---------------------------------------------------------------------------

# Words that aren't part of the ingredient's identity — stripped before we
# compare two lines to see if they're "the same thing".
_PREP_WORDS = {
    "fresh", "finely", "roughly", "chopped", "diced", "minced", "sliced",
    "grated", "shredded", "crushed", "ground", "whole", "large", "medium",
    "small", "ripe", "peeled", "cored", "seeded", "halved", "quartered",
    "cubed", "julienned", "thinly", "thickly", "coarsely", "to", "taste",
    "for", "garnish", "optional", "divided", "softened", "melted", "room",
    "temperature", "cold", "warm", "drained", "rinsed", "packed", "loosely",
    "approximately", "about", "plus", "more", "extra", "and",
}

_UNIT_WORDS = {
    "cup", "cups", "tablespoon", "tablespoons", "tbsp", "teaspoon",
    "teaspoons", "tsp", "ounce", "ounces", "oz", "pound", "pounds", "lb",
    "lbs", "gram", "grams", "g", "kg", "kilogram", "ml", "milliliter",
    "liter", "l", "clove", "cloves", "can", "cans", "package", "packages",
    "pkg", "jar", "jars", "bunch", "bunches", "head", "heads", "stick",
    "sticks", "pinch", "dash", "handful", "slice", "slices", "piece",
    "pieces", "sprig", "sprigs", "stalk", "stalks",
}

# Maps unicode fraction glyphs to float values for quantity parsing.
_FRACTIONS = {
    "½": 0.5, "⅓": 1 / 3, "⅔": 2 / 3, "¼": 0.25, "¾": 0.75,
    "⅛": 0.125, "⅜": 0.375, "⅝": 0.625, "⅞": 0.875,
}


def _parse_leading_quantity(text: str) -> tuple[float, str]:
    """Pull a leading numeric quantity off an ingredient string.

    Handles integers, decimals, "1 1/2", bare "1/2", and unicode fractions.
    Returns (quantity, remainder_text). Quantity is 0.0 when none is found,
    which the caller treats as "unknown / don't try to sum".
    """
    s = text.strip()

    # Unicode fraction at the very start, optionally after a whole number.
    m = re.match(r"^(\d+)?\s*([½⅓⅔¼¾⅛⅜⅝⅞])\s*(.*)$", s)
    if m:
        whole = float(m.group(1)) if m.group(1) else 0.0
        return whole + _FRACTIONS[m.group(2)], m.group(3)

    # "1 1/2" mixed number.
    m = re.match(r"^(\d+)\s+(\d+)\s*/\s*(\d+)\s+(.*)$", s)
    if m:
        whole, num, den = float(m.group(1)), float(m.group(2)), float(m.group(3))
        return whole + (num / den if den else 0), m.group(4)

    # Plain "1/2" fraction.
    m = re.match(r"^(\d+)\s*/\s*(\d+)\s+(.*)$", s)
    if m:
        num, den = float(m.group(1)), float(m.group(2))
        return (num / den if den else 0), m.group(3)

    # Decimal or integer.
    m = re.match(r"^(\d+(?:\.\d+)?)\s+(.*)$", s)
    if m:
        return float(m.group(1)), m.group(2)

    return 0.0, s


def _identity_key(text: str) -> str:
    """Reduce an ingredient line to a comparable 'identity'.

    Strips the quantity, units, and prep words, leaving roughly the noun.
    "1/2 onion, finely diced" and "1 large onion" both reduce to "onion",
    so consolidation can recognise them as the same thing.
    """
    _, rest = _parse_leading_quantity(text)
    rest = rest.lower()
    rest = rest.split(",")[0]               # drop "...,  finely diced"
    rest = re.sub(r"\([^)]*\)", " ", rest)  # drop parenthetical notes
    rest = re.sub(r"[^a-z\s]", " ", rest)   # drop stray punctuation/digits
    words = [w for w in rest.split()
             if w not in _PREP_WORDS and w not in _UNIT_WORDS]
    return " ".join(words).strip()


# Editorial phrases a shopping list never needs. Matched case-insensitively
# anywhere in the line. These are the "voice of the recipe writer" — taste
# notes, brand preferences, prep instructions — as opposed to the item
# itself. Kept as a list of regexes rather than words because most are
# multi-word and we want to nuke whole clauses.
_EDITORIAL_PATTERNS = [
    r"\bsuch as\b.*",            # "...seasoning (such as Montreal steak...)"
    r"\bi (?:use|like|prefer|recommend)\b.*",  # "(I use Jimmy Dean...)"
    r"\bor to taste\b.*",
    r"\bto taste\b.*",
    r"\bfor (?:garnish|serving|topping)\b.*",
    r"\bif (?:desired|needed|using|you (?:like|prefer|have))\b.*",
    r"\boptional\b.*",
    r"\bdivided\b.*",
    r"\bplus (?:more|extra)\b.*",
    r"\bat room temperature\b.*",
    r"\broom temperature\b.*",
    r"\babout \d.*",             # "...(about 1 cup)"
]
_EDITORIAL_RE = re.compile("|".join(_EDITORIAL_PATTERNS), re.IGNORECASE)

# Prep verbs that, when they appear after a comma, mark the start of prep
# instructions rather than part of the item name. "onion, finely chopped"
# -> the ", finely chopped" is prep; "cream cheese, softened" -> prep.
_PREP_TAIL_RE = re.compile(
    r",\s*(?:and\s+)?(?:" + "|".join(sorted(_PREP_WORDS, key=len,
                                            reverse=True)) + r")\b.*",
    re.IGNORECASE,
)


def clean_display(text: str) -> str:
    """Strip recipe editorial from an ingredient line for shopping-list use.

    Keeps the quantity and the item itself; removes prep instructions,
    brand asides, taste notes, and parenthetical commentary. This is what
    turns a recipe-sheet line into a shopping-list line:

        "1 small yellow onion (, chopped)"          -> "1 small yellow onion"
        "1 lb sausage (I use Jimmy Dean pork)"      -> "1 lb sausage"
        "cucumber, peeled, seeded and diced finely" -> "cucumber"
        "1 tsp seasoning (such as Montreal steak)"  -> "1 tsp seasoning"

    Distinct from _identity_key: that strips all the way down to the bare
    noun for *matching*; this keeps the human-readable shoppable text.
    """
    s = " ".join(text.split())

    # Drop parenthetical asides entirely — on a shopping list they're always
    # either prep ("(chopped)") or commentary ("(I like the green kind)").
    # Loop because parens can be nested: "(, chopped (about 1 cup))" needs
    # two passes, and a single regex pass would leave a mismatched ")".
    prev = None
    while prev != s:
        prev = s
        s = re.sub(r"\([^()]*\)", " ", s)
    # Whatever's left of a stray unmatched "(" — chop from there.
    s = re.sub(r"\(.*$", " ", s)
    # ...and drop any orphaned ")" the nesting left behind.
    s = s.replace(")", " ")

    # Cut editorial clauses (taste notes, brand preferences, etc.).
    s = _EDITORIAL_RE.sub("", s)

    # Cut a trailing prep clause introduced by a comma ("onion, chopped").
    s = _PREP_TAIL_RE.sub("", s)

    # Tidy: collapse whitespace, drop dangling commas/punctuation left behind.
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"[\s,;:/\-]+$", "", s).strip()
    s = re.sub(r"^[\s,;:/\-]+", "", s).strip()

    # If we somehow stripped everything (a line that was *all* editorial),
    # fall back to the original collapsed text rather than returning "".
    return s if s else " ".join(text.split())


def consolidate(items: list[Item],
                profile: StoreProfile | None = None) -> dict[str, list[str]]:
    """Merge duplicate ingredients and bucket the result by store section.

    Returns {section: [line, ...]} with lines display-ready and stripped of
    recipe editorial (prep notes, brand asides, parentheticals), sorted into
    the store's aisle order.

    When the same ingredient appears 2+ times with parseable counts, the
    counts are summed and rounded up (a little buffer never hurts). When the
    quantities can't be parsed cleanly, the distinct cleaned variants are
    listed so the shopper can eyeball them rather than trusting bad math.
    """
    # Group items by (section, identity). Section + identity are computed
    # from the *raw* text (more signal to match on); the *display* uses the
    # cleaned text.
    buckets: dict[tuple[str, str], list[Item]] = defaultdict(list)
    for item in items:
        section = categorize(item.display)
        key = _identity_key(item.display) or item.display.lower()
        buckets[(section, key)].append(item)

    by_section: dict[str, list[str]] = defaultdict(list)

    for (section, _key), group in buckets.items():
        if len(group) == 1:
            by_section[section].append(clean_display(group[0].display))
            continue

        # Multiple lines for the same thing — try to sum their quantities.
        total = 0.0
        all_parsed = True
        noun = ""
        for it in group:
            qty, _rest = _parse_leading_quantity(it.display)
            if qty <= 0:
                all_parsed = False
            total += qty
            if not noun:
                # Label the merged line with the cleaned item name, minus
                # its leading quantity (we're replacing that with the sum).
                cleaned = clean_display(it.display)
                _, noun_part = _parse_leading_quantity(cleaned)
                noun = noun_part.strip() or cleaned

        if all_parsed and total > 0 and noun:
            rounded = int(total) if total == int(total) else int(total) + 1
            qty_label = f"{rounded} " if rounded > 1 else ""
            by_section[section].append(f"{qty_label}{noun}".strip())
        else:
            # Can't trust the math — list the distinct cleaned variants.
            seen: list[str] = []
            for it in group:
                cleaned = clean_display(it.display)
                if cleaned and cleaned not in seen:
                    seen.append(cleaned)
            by_section[section].append("  /  ".join(seen))

    # Sort sections into this store's walk order; lines alphabetical within.
    ordered: dict[str, list[str]] = {}
    for section in sorted(by_section, key=lambda s: sort_key(s, profile)):
        ordered[section] = sorted(by_section[section], key=str.lower)
    return ordered


# ---------------------------------------------------------------------------
# Review lines — the canonical, reviewable shopping list
#
# The app's flow is: batch in -> review/prune -> export. The review step
# needs a list it can display two ways (by recipe, by aisle) and let the
# user prune. A ReviewLine is one consolidated, editorial-stripped shopping
# line carrying everything both views and both exporters need, so the
# heavy lifting (consolidation, cleaning, categorizing) happens exactly
# once — here — and everything downstream just reads these.
# ---------------------------------------------------------------------------


@dataclass
class ReviewLine:
    """One consolidated line on the reviewable shopping list.

    Attributes:
        text: The cleaned, shopping-ready text (quantity + item, no prep
            editorial). For merged items this is the summed total, e.g.
            "12 cloves garlic".
        section: Store section, for the by-aisle view and sorting.
        sources: The recipe name(s) this line came from — for the by-recipe
            view and so the user knows why an item is on the list. A line
            merged across recipes has multiple.
        kept: False once the user moves it to "Already Have". Only kept
            lines get exported.
    """

    text: str
    section: str
    sources: list[str] = field(default_factory=list)
    kept: bool = True

    @property
    def source_label(self) -> str:
        """Human-readable source attribution, e.g. 'Tacos + Stir Fry'."""
        return " + ".join(self.sources) if self.sources else MANUAL_SOURCE


def build_review_lines(items: list[Item],
                       profile: StoreProfile | None = None) -> list[ReviewLine]:
    """Build the canonical reviewable shopping list from raw items.

    Runs the same consolidation logic as the exporters, but instead of
    formatting straight to text/HTML it returns ReviewLine objects the
    review dialog can display, group, and prune. Lines come back already
    sorted into the store's aisle order.
    """
    # Re-group raw items the same way consolidate() does, but keep track of
    # which sources fed each bucket so the by-recipe view can group them.
    buckets: dict[tuple[str, str], list[Item]] = defaultdict(list)
    for item in items:
        section = categorize(item.display)
        key = _identity_key(item.display) or item.display.lower()
        buckets[(section, key)].append(item)

    lines: list[ReviewLine] = []
    for (section, _key), group in buckets.items():
        sources: list[str] = []
        for it in group:
            if it.source not in sources:
                sources.append(it.source)

        if len(group) == 1:
            text = clean_display(group[0].display)
        else:
            total = 0.0
            all_parsed = True
            noun = ""
            for it in group:
                qty, _rest = _parse_leading_quantity(it.display)
                if qty <= 0:
                    all_parsed = False
                total += qty
                if not noun:
                    cleaned = clean_display(it.display)
                    _, noun_part = _parse_leading_quantity(cleaned)
                    noun = noun_part.strip() or cleaned
            if all_parsed and total > 0 and noun:
                rounded = int(total) if total == int(total) else int(total) + 1
                qty_label = f"{rounded} " if rounded > 1 else ""
                text = f"{qty_label}{noun}".strip()
            else:
                seen: list[str] = []
                for it in group:
                    cleaned = clean_display(it.display)
                    if cleaned and cleaned not in seen:
                        seen.append(cleaned)
                text = "  /  ".join(seen)

        lines.append(ReviewLine(text=text, section=section, sources=sources))

    # Sort: aisle order first, then alphabetical within a section.
    lines.sort(key=lambda ln: (sort_key(ln.section, profile),
                               ln.text.lower()))
    return lines


def review_lines_by_section(lines: list[ReviewLine],
                            profile: StoreProfile | None = None,
                            kept_only: bool = True
                            ) -> dict[str, list[ReviewLine]]:
    """Group review lines by store section, in aisle order."""
    grouped: dict[str, list[ReviewLine]] = defaultdict(list)
    for ln in lines:
        if kept_only and not ln.kept:
            continue
        grouped[ln.section].append(ln)
    return {section: grouped[section]
            for section in sorted(grouped, key=lambda s: sort_key(s, profile))}


def review_lines_by_recipe(lines: list[ReviewLine],
                           kept_only: bool = True
                           ) -> dict[str, list[ReviewLine]]:
    """Group review lines by recipe source, Manual Items last.

    A line merged across recipes is filed under its combined source label
    ("Tacos + Stir Fry"), so each line appears exactly once.
    """
    grouped: dict[str, list[ReviewLine]] = defaultdict(list)
    for ln in lines:
        if kept_only and not ln.kept:
            continue
        grouped[ln.source_label].append(ln)
    # Manual-only lines sort last; everything else keeps insertion order.
    keys = list(grouped.keys())
    order = {k: i for i, k in enumerate(keys)}   # freeze order before sort
    keys.sort(key=lambda k: (k == MANUAL_SOURCE, order[k]))
    return {k: grouped[k] for k in keys}


# ---------------------------------------------------------------------------
# Exporters — turn the reviewed shopping list into final artifacts
#
# Both exporters consume the *kept* ReviewLines (post-review, post-prune)
# and both sort by store aisle: the text list for SMS/messaging, the HTML
# checklist for ticking off in the store. Neither needs the raw GroceryList
# any more — review is done in the app, so what arrives here is final.
# ---------------------------------------------------------------------------

def _kept(lines: list[ReviewLine]) -> list[ReviewLine]:
    """Filter to the lines the user actually wants to buy."""
    return [ln for ln in lines if ln.kept]


def build_text_list(lines: list[ReviewLine],
                    profile: StoreProfile | None = None,
                    header: str = "ARCAISLE GROCERY LIST") -> str:
    """Format reviewed lines as a plain-text shopping list, sorted by aisle.

    The SMS-friendly deliverable. Lines are already consolidated and
    editorial-stripped by build_review_lines(); this just groups them by
    section in the store's walk order and bullets them.
    """
    kept = _kept(lines)
    if not kept:
        return f"{header}\n\n(nothing to buy — everything's on hand!)"

    sections = review_lines_by_section(kept, profile)
    out: list[str] = [header]
    if profile is not None:
        out.append(f"sorted for: {profile.name}")
    out.append("=" * max(len(header), 12))
    out.append("")
    for section, section_lines in sections.items():
        out.append(section.upper())
        for ln in section_lines:
            out.append(f"  - {ln.text}")
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def build_html_checklist(lines: list[ReviewLine],
                         profile: StoreProfile | None = None) -> str:
    """Render reviewed lines as a standalone HTML shopping checklist.

    Grouped by store aisle, in the store's walk order. The checkboxes are
    for ticking items off *in the store* ("got it") — there's no data to
    send back, no JavaScript, no round-trip. It's a finished artifact: open
    it on a phone, walk the aisles, check things off.

    Self-contained except for the Google Fonts stylesheet (the ArcReact
    typefaces) — no other network dependency.
    """
    kept = _kept(lines)
    sections = review_lines_by_section(kept, profile)

    rows: list[str] = []
    for section, section_lines in sections.items():
        rows.append('<section class="aisle">')
        rows.append(f'  <h2>{html.escape(section)}</h2>')
        for ln in section_lines:
            # The source attribution rides along as a small dim note so the
            # shopper can see *why* something's on the list without it being
            # noise — purely informational, unlike the old xref.
            note = ""
            if ln.sources and ln.sources != [MANUAL_SOURCE]:
                note = (' <span class="src">'
                        + html.escape(ln.source_label) + '</span>')
            rows.append(
                '  <label class="item">'
                '<input type="checkbox">'
                f'<span class="text">{html.escape(ln.text)}{note}</span>'
                '</label>'
            )
        rows.append('</section>')

    body = "\n".join(rows) if rows else "<p>Nothing to buy.</p>"
    store_line = ("Sorted by aisle"
                  + (f" for {html.escape(profile.name)}."
                     if profile is not None else "."))
    return _HTML_TEMPLATE.format(total=len(kept), body=body,
                                 store_line=store_line, version=APP_VERSION)


# Module-level template. {total}, {body}, {store_line} and {version} are
# filled by build_html_checklist; literal CSS braces are doubled so
# str.format leaves them alone.
#
# Styled to the ArcReact design system: Barlow Condensed display + DM Sans
# body (from Google Fonts), navy #0A1628 base, orange #FF6B1A accent. No
# JavaScript — the checkboxes are plain HTML, ticked in the store, with no
# data needing to go anywhere.
_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ArcAisle Shopping List</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Barlow+Condensed:wght@500;600;700&family=DM+Sans:wght@400;500;700&display=swap" rel="stylesheet">
<style>
  :root {{
    --navy: #0A1628;
    --navy-panel: #11203a;
    --navy-line: #1f3357;
    --orange: #FF6B1A;
    --teal: #0E8A6E;
    --blue: #2A7FD4;
    --ink: #eef3fb;
    --muted: #8497b5;
    --done: #4a5e80;
  }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    background: var(--navy);
    color: var(--ink);
    font-family: "DM Sans", -apple-system, system-ui, sans-serif;
    line-height: 1.5;
    padding: 2.5rem 1.25rem 3rem;
  }}
  .wrap {{ max-width: 620px; margin: 0 auto; }}
  header {{
    border-bottom: 3px solid var(--orange);
    padding-bottom: 1rem;
    margin-bottom: 1.75rem;
  }}
  .eyebrow {{
    font-family: "Barlow Condensed", sans-serif;
    text-transform: uppercase;
    letter-spacing: 0.14em;
    font-size: 0.82rem;
    font-weight: 600;
    color: var(--orange);
  }}
  h1 {{
    font-family: "Barlow Condensed", sans-serif;
    font-size: 2.6rem;
    font-weight: 700;
    line-height: 1.05;
    text-transform: uppercase;
    letter-spacing: 0.01em;
  }}
  .sub {{ color: var(--muted); font-size: 0.95rem; margin-top: 0.15rem; }}
  .counter {{
    display: inline-block;
    margin-top: 0.85rem;
    background: var(--navy-panel);
    border: 1px solid var(--navy-line);
    color: var(--ink);
    padding: 0.32rem 0.85rem;
    border-radius: 6px;
    font-size: 0.88rem;
    font-weight: 500;
  }}
  .counter b {{ color: var(--orange); }}
  .aisle {{
    background: var(--navy-panel);
    border: 1px solid var(--navy-line);
    border-radius: 10px;
    padding: 1.1rem 1.25rem;
    margin-bottom: 1.1rem;
  }}
  .aisle h2 {{
    font-family: "Barlow Condensed", sans-serif;
    font-size: 1.5rem;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.02em;
    color: var(--orange);
    margin-bottom: 0.55rem;
  }}
  .item {{
    display: flex;
    align-items: flex-start;
    gap: 0.7rem;
    padding: 0.5rem 0;
    cursor: pointer;
    border-top: 1px solid var(--navy-line);
  }}
  .item:first-of-type {{ border-top: none; }}
  .item input {{
    width: 1.25rem;
    height: 1.25rem;
    margin-top: 0.1rem;
    accent-color: var(--teal);
    cursor: pointer;
    flex-shrink: 0;
  }}
  .item .text {{ transition: color 0.15s, opacity 0.15s; }}
  .item input:checked + .text {{
    color: var(--done);
    text-decoration: line-through;
    opacity: 0.7;
  }}
  .src {{
    display: inline-block;
    font-size: 0.78rem;
    color: var(--blue);
    margin-left: 0.4rem;
  }}
  footer {{
    margin-top: 2rem;
    text-align: center;
    color: var(--muted);
    font-size: 0.78rem;
  }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div class="eyebrow">ArcAisle &middot; an ArcReact Tools project</div>
    <h1>Shopping List</h1>
    <div class="sub">{store_line} Check items off as you go.</div>
    <div class="counter"><b>{total}</b> items to buy</div>
  </header>
  {body}
  <footer>
    ArcAisle {version} &nbsp;|&nbsp; &copy; 2026 ArcReact. All rights reserved.
  </footer>
</div>
</body>
</html>
"""
