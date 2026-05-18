"""Assigns grocery items to store sections via keyword matching.

This is deliberately a flat keyword table rather than anything clever. A
shopping list doesn't need ML — it needs "chicken" to land in Meat and
"milk" to land in Dairy, and to be easy to eyeball and tweak when it
guesses wrong.
"""

from __future__ import annotations

import re

from .stores import DEFAULT_SECTIONS, StoreProfile

# The set of section *names* the categorizer can assign. The canonical
# *order* now lives with store profiles (stores.py) — different stores
# walk differently — but the name list is shared, so we alias it here.
SECTION_ORDER = DEFAULT_SECTIONS

DEFAULT_SECTION = "Pantry / Dry Goods"

# Keyword -> section. Matched as substrings against the lowercased item text.
# Order within a section doesn't matter; order *across* sections does only
# for the rare ambiguous word, so more-specific tables are checked first via
# _PRIORITY below.
_KEYWORDS: dict[str, list[str]] = {
    "Produce": [
        "onion", "garlic", "tomato", "potato", "lettuce", "spinach", "kale",
        "carrot", "celery", "bell pepper", "cucumber", "zucchini", "squash",
        "broccoli", "cauliflower", "mushroom", "lemon", "lime", "apple",
        "banana", "berry", "berries", "grape", "avocado", "cilantro",
        "parsley", "basil", "mint", "ginger", "scallion", "shallot", "leek",
        "cabbage", "corn", "bean sprout", "herb", "arugula", "chard",
        "radish", "beet", "turnip", "eggplant", "fennel", "asparagus",
        "green bean", "snap pea", "jalapeno", "jalapeño", "chili pepper",
        "fresh dill", "fresh thyme", "fresh oregano", "romaine", "produce",
        "bell peppers", "red pepper", "green pepper", "yellow pepper",
    ],
    "Meat": [
        "chicken", "beef", "pork", "lamb", "turkey", "bacon", "sausage",
        "ground meat", "steak", "ribs", "chop", "tenderloin", "brisket",
        "veal", "ground beef", "ground turkey", "ground pork", "mince",
        "fish", "salmon", "tuna", "shrimp", "cod", "tilapia", "halibut",
        "crab", "lobster", "scallop", "seafood", "meat",
    ],
    "Deli": [
        "deli", "sliced ham", "sliced turkey", "salami", "prosciutto",
        "pepperoni", "hummus", "olives", "rotisserie",
    ],
    "Dairy": [
        "milk", "cream", "butter", "cheese", "yogurt", "yoghurt",
        "sour cream", "egg", "eggs", "half and half", "half-and-half",
        "cream cheese", "feta", "parmesan", "mozzarella", "cheddar",
        "ricotta", "cottage cheese", "buttermilk", "ghee", "creme fraiche",
        "crème fraîche",
    ],
    "Bakery / Bread": [
        "bread", "bun", "roll", "bagel", "tortilla", "pita", "naan",
        "baguette", "croissant", "english muffin", "pizza crust", "wrap",
        "flatbread", "brioche", "ciabatta", "sourdough loaf",
    ],
    "Pantry / Dry Goods": [
        "flour", "sugar", "salt", "pepper", "oil", "vinegar", "rice",
        "pasta", "noodle", "bean", "lentil", "chickpea", "broth", "stock",
        "chicken broth", "beef broth", "vegetable broth", "chicken stock",
        "beef stock", "vegetable stock", "bone broth",
        "sauce", "paste", "can", "canned", "spice", "seasoning", "cumin",
        "paprika", "oregano", "thyme", "basil leaves", "bay leaf",
        "bay leaves", "cinnamon", "nutmeg", "baking soda", "baking powder",
        "yeast", "honey", "syrup", "peanut butter", "jam", "jelly",
        "cereal", "oats", "cornstarch", "soy sauce", "ketchup", "mustard",
        "mayo", "mayonnaise", "salsa", "stock cube", "bouillon", "tahini",
        "coconut milk", "tomato sauce", "tomato paste", "diced tomatoes",
        "crushed tomatoes", "breadcrumb", "panko", "nut", "almond",
        "walnut", "cashew", "raisin", "dried", "extract", "vanilla",
        "chili flake", "chilli flake", "red pepper flake", "cocoa",
        "chocolate chip", "molasses", "powdered sugar", "brown sugar",
        "olive oil", "vegetable oil", "sesame oil", "wine", "couscous",
        "quinoa", "barley", "cracker", "chip", "granola",
    ],
    "Frozen": [
        "frozen", "ice cream", "popsicle", "frozen peas", "frozen corn",
        "frozen berries", "frozen pizza", "frozen fries", "ice cubes",
    ],
    "Beverages": [
        "water", "soda", "juice", "coffee", "tea", "beer", "wine bottle",
        "sparkling", "lemonade", "kombucha", "drink", "cola", "seltzer",
        "energy drink", "sports drink",
    ],
    "Household / Other": [
        "paper towel", "toilet paper", "napkin", "foil", "plastic wrap",
        "trash bag", "ziploc", "dish soap", "detergent", "sponge",
        "cleaner", "battery", "batteries", "light bulb", "shampoo",
        "soap", "toothpaste", "deodorant", "bag", "wrap", "parchment",
    ],
}

# Sections checked first when a word could match more than one table.
# Produce before Pantry so "fresh basil" beats "basil leaves"; Frozen before
# everything so "frozen peas" doesn't get grabbed by Produce's "pea".
_PRIORITY = ["Frozen", "Household / Other", "Deli", "Produce", "Meat",
             "Dairy", "Bakery / Bread", "Beverages", "Pantry / Dry Goods"]


def _singular_forms(word: str) -> set[str]:
    """Return `word` plus plausible singular forms of it.

    Instead of trying to pluralize keywords (which needs every irregular
    rule), we singularize the *text* and check membership. We return a set
    of candidates because we can't know which rule applied: "berries" could
    singularize to "berrie" or "berry", "boxes" to "boxe" or "box", so we
    generate all reasonable options and let the keyword lookup decide.
    """
    forms = {word}
    if word.endswith("ies") and len(word) > 3:
        forms.add(word[:-3] + "y")
    if word.endswith("es") and len(word) > 2:
        forms.add(word[:-2])      # boxes -> box, tomatoes -> tomato
        forms.add(word[:-1])      # ...also handle the plain -s-on-an-e case
    if word.endswith("s") and len(word) > 1:
        forms.add(word[:-1])      # lemons -> lemon, avocados -> avocado
    return forms


# Keyword lookup is built once: every keyword, plus a flat set of all the
# single tokens that appear in single-word keywords, for fast membership.
def _build_index() -> tuple[dict[str, str], list[tuple[str, str]]]:
    """Precompute (single_word_keyword -> section) and the phrase list.

    Done once at import time so categorize() is just dict lookups and a
    short phrase scan rather than rebuilding structures per call.
    """
    single: dict[str, str] = {}
    phrases: list[tuple[str, str]] = []
    for section in _PRIORITY:
        for keyword in _KEYWORDS[section]:
            if " " in keyword:
                phrases.append((keyword, section))
            else:
                # First section in _PRIORITY order wins ties.
                single.setdefault(keyword, section)
    # Longest phrase first so specific phrases beat general ones.
    phrases.sort(key=lambda kv: len(kv[0]), reverse=True)
    return single, phrases


_SINGLE_INDEX: dict[str, str]
_PHRASE_INDEX: list[tuple[str, str]]
_SINGLE_INDEX, _PHRASE_INDEX = _build_index()


def categorize(text: str) -> str:
    """Return the best-guess store section for an ingredient string.

    Two passes:
      1. Phrase keywords ("chicken broth", "red pepper flakes"), longest
         first, matched as substrings on word boundaries. Longest-first so
         a specific phrase beats a more general one regardless of section.
      2. Single-word keywords. Each word of the input is checked directly
         and via _singular_forms(), so "lemons"/"tomatoes"/"berries" all
         resolve. Section priority (_PRIORITY order, baked into the index)
         breaks ties.

    Falls back to DEFAULT_SECTION ("Pantry / Dry Goods") — the safest
    bucket for an unidentified dry good.
    """
    lowered = text.lower()

    # Pass 1: phrase keywords, already sorted longest-first. We check the
    # text as-is and a lightly singularized variant so "red pepper flakes"
    # still matches the keyword "red pepper flake" without spelling out
    # every plural. Singularization rule: strip "es" only after a sibilant
    # (boxes->box, peaches->peach), otherwise strip a trailing "s"
    # (flakes->flake, lemons->lemon). This is the same logic _pluralize
    # would invert, just applied to the text instead of the keywords.
    def _sing_word(m: re.Match) -> str:
        w = m.group(0)
        if re.search(r"(s|x|z|ch|sh)es$", w):
            return w[:-2]
        if w.endswith("s") and not w.endswith("ss"):
            return w[:-1]
        return w

    singularized = re.sub(r"\b[a-zà-ÿ]+\b", _sing_word, lowered)
    for phrase, section in _PHRASE_INDEX:
        pattern = r"\b" + re.escape(phrase) + r"\b"
        if re.search(pattern, lowered) or re.search(pattern, singularized):
            return section

    # Pass 2: single-word keywords. Walk the input tokens in order; the
    # first token that resolves to a section wins. Within a token we try
    # its singular forms too. Ties across sections were already resolved
    # when _SINGLE_INDEX was built (earlier _PRIORITY section wins).
    best_section: str | None = None
    best_rank = len(_PRIORITY)
    for token in re.findall(r"[a-zà-ÿ]+", lowered):
        for form in _singular_forms(token):
            section = _SINGLE_INDEX.get(form)
            if section is not None:
                rank = _PRIORITY.index(section)
                if rank < best_rank:
                    best_section, best_rank = section, rank
    if best_section is not None:
        return best_section

    return DEFAULT_SECTION


def sort_key(section: str, profile: StoreProfile | None = None) -> int:
    """Sort index for a section.

    With a store profile, sections come out in that store's walk order.
    Without one, falls back to the canonical DEFAULT_SECTIONS order.
    Unknown sections sink to the bottom either way.
    """
    if profile is not None:
        return profile.rank(section)
    try:
        return SECTION_ORDER.index(section)
    except ValueError:
        return len(SECTION_ORDER)
