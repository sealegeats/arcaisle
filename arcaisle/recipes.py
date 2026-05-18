"""Fetches and parses recipe ingredient lists from URLs.

Thin wrapper over the `recipe-scrapers` library. The library does the heavy
lifting (it knows hundreds of food-blog layouts and has a wildcard fallback
for unknown sites); this module's job is just to give the rest of the app a
clean, exception-free interface and a tidy result object.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class RecipeResult:
    """Outcome of a single fetch attempt.

    `ok` tells the UI whether to trust `title`/`ingredients`. On failure,
    `error` holds a short human-readable reason and `ingredients` is empty,
    so callers can surface the message without special-casing.
    """

    url: str
    ok: bool
    title: str = ""
    ingredients: list[str] = None  # type: ignore[assignment]
    error: str = ""

    def __post_init__(self) -> None:
        if self.ingredients is None:
            self.ingredients = []


def fetch_recipe(url: str, timeout: int = 15) -> RecipeResult:
    """Fetch one recipe URL and return its title + ingredient list.

    Never raises — every failure mode (bad URL, network error, a page with
    no parseable recipe) comes back as a RecipeResult with ok=False. That
    keeps the GUI thread simple: one code path, check `.ok`.

    The page HTML is fetched here (rather than letting the library fetch it)
    so we control the timeout and send a normal-looking User-Agent — many
    food blogs return a stripped page or a 403 to the default urllib agent.
    The HTML is then handed to recipe-scrapers in wild_mode, which parses
    embedded recipe schema even on sites it has no dedicated scraper for.
    """
    url = url.strip()
    if not url:
        return RecipeResult(url=url, ok=False, error="Empty URL")
    if not (url.startswith("http://") or url.startswith("https://")):
        return RecipeResult(url=url, ok=False,
                            error="URL must start with http:// or https://")

    try:
        # Imported lazily so the app still launches with a friendly error
        # if the dependency is somehow missing, rather than dying on import.
        from recipe_scrapers import scrape_html
    except ImportError:
        return RecipeResult(
            url=url, ok=False,
            error="recipe-scrapers is not installed (pip install recipe-scrapers)",
        )

    # --- fetch the page ---------------------------------------------------
    import urllib.error
    import urllib.request

    request = urllib.request.Request(
        url,
        headers={
            # A real browser UA — the default Python-urllib UA gets blocked
            # or served degraded HTML by a lot of recipe sites.
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0 Safari/537.36"
            )
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            html_bytes = response.read()
        page_html = html_bytes.decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return RecipeResult(url=url, ok=False,
                            error=f"Page returned HTTP {exc.code}")
    except urllib.error.URLError as exc:
        return RecipeResult(url=url, ok=False,
                            error=f"Network error ({exc.reason})")
    except Exception as exc:
        return RecipeResult(url=url, ok=False,
                            error=f"Could not fetch page ({type(exc).__name__})")

    # --- parse it ---------------------------------------------------------
    try:
        scraper = scrape_html(page_html, org_url=url, wild_mode=True)
    except Exception as exc:
        # wild_mode still raises if the page has no recipe schema at all.
        return RecipeResult(
            url=url, ok=False,
            error="No recipe data found on that page",
        )

    try:
        ingredients = scraper.ingredients()
    except Exception:
        ingredients = []

    # Clean up: drop blanks, collapse whitespace.
    ingredients = [" ".join(i.split()) for i in ingredients if i and i.strip()]

    if not ingredients:
        return RecipeResult(
            url=url, ok=False,
            error="No ingredients found on that page",
        )

    try:
        title = scraper.title() or _title_from_url(url)
    except Exception:
        title = _title_from_url(url)

    return RecipeResult(url=url, ok=True, title=title.strip(),
                        ingredients=ingredients)


def _title_from_url(url: str) -> str:
    """Last-ditch recipe name: prettify the final path segment of the URL."""
    slug = url.rstrip("/").split("/")[-1]
    slug = slug.split("?")[0].replace("-", " ").replace("_", " ")
    return slug.title() if slug else "Untitled Recipe"
