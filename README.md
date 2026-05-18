# ArcAisle

*An ArcReact Tools project.*

A standalone desktop app that builds a grocery list from a mix of recipe
URLs and manually typed items — then sorts it to match the way you
actually walk *your* store.

It produces two things you can use at the shop:

1. **An interactive HTML checklist** — open it in any browser, check off
   what you already have in the pantry, and hit one button to get back the
   list of what's still missing.
2. **A section-sorted text list** — a plain-text shopping list grouped by
   store aisle, ordered to match a saved store layout, ready to text to
   yourself.

It's a single window. No install, no account, no cloud.

![placeholder for screenshot — drop a screenshot.png in the repo root]

---

## Features

- **Recipe URL parsing** — paste a link to almost any food blog and it
  pulls the ingredient list automatically (powered by
  [`recipe-scrapers`](https://github.com/hhursev/recipe-scrapers), which
  supports hundreds of sites and falls back to generic schema parsing for
  the rest).
- **Mixed batches** — one input box takes recipe URLs *and* hand-typed
  items together; the app sorts out which is which.
- **Saved store layouts** — create a profile for each store you shop at
  ("My Publix," "Costco off Pace Blvd") and reorder its aisles to match
  the store's physical layout. Your shopping lists sort to match. Layouts
  persist between sessions.
- **Smart aisle sorting** — ingredients are categorized into store
  sections by a keyword matcher that handles the annoying edge cases
  (plurals, multi-word ingredients, and substring traps like "diced"
  containing "ice").
- **Duplicate consolidation** — the same ingredient across two recipes
  gets merged, with quantities summed and rounded up for a small buffer.
- **Cross-reference notes** — the checklist flags ingredients shared
  between recipes ("also in Beef Tacos") so you don't double-buy.
- **Responsive layout** — the window stays usable at half- or
  quarter-screen; the two panels stack vertically when it gets narrow.
- **Non-blocking fetches** — recipe downloads run on background threads,
  so the window never freezes mid-fetch.

---

## Running from source

Requires **Python 3.10+**.

```bash
git clone https://github.com/sealegeats/arcaisle.git
cd arcaisle
pip install -r requirements.txt
python main.py
```

> **Linux note:** Tkinter ships with Python on Windows and macOS, but on
> some Linux distros it's a separate package. If you get
> `ModuleNotFoundError: No module named 'tkinter'`, install it with
> `sudo apt install python3-tk` (Debian/Ubuntu) or the equivalent.

### Fonts

ArcAisle follows the ArcReact design system, which uses **Barlow
Condensed** and **DM Sans**. These are Google Fonts, not system fonts.

- The **HTML checklist** pulls them from Google Fonts automatically — it
  always looks right.
- The **desktop app** can only use fonts installed on the machine. If
  Barlow Condensed and DM Sans are installed, it uses them; otherwise it
  falls back gracefully to the closest available fonts (the layout and
  colors are unaffected — only the typefaces change). For the exact
  ArcReact look in the app, install the two fonts from
  [Google Fonts](https://fonts.google.com/).

---

## Building a standalone `.exe`

The app is designed to be packaged into a single executable with
[PyInstaller](https://pyinstaller.org/). A `.spec` file is included so the
build is reproducible:

```bash
pip install -r requirements.txt   # includes pyinstaller
pyinstaller arcaisle.spec
```

The result lands in `dist/`:

- **Windows:** `dist/ArcAisle.exe`
- **macOS / Linux:** `dist/ArcAisle`

Build on the platform you want to target — PyInstaller does not
cross-compile. To give the `.exe` a custom icon, drop an `icon.ico` in the
project root and uncomment the `icon=` line in `arcaisle.spec`.

> The `.spec` file uses `collect_submodules("recipe_scrapers")` because
> that library imports a separate scraper module per supported website at
> runtime — PyInstaller's static analysis can't see those, so they have to
> be pulled in explicitly. A plain `pyinstaller main.py` would build, but
> recipe parsing would break in the bundled app.

---

## How to use it

1. **Pick your store** (top toolbar). The dropdown lists your saved store
   layouts. Click **Edit Layouts…** to create a new one or reorder its
   aisles to match how the store is physically laid out.
2. **Add a batch.** Paste recipe URLs and/or typed items into the left
   panel — one per line, mixed freely — and click **Add Batch**. Recipe
   URLs are fetched and parsed; everything else is added as a manual item.
3. **Repeat.** Keep adding batches. The right panel shows the running
   list grouped by recipe, with a per-item ✕ to remove mistakes.
4. **Build the checklist.** Click **Build Checklist** to save an HTML
   file. Open it, check off pantry items you already have, and click
   **Done** to copy out the remaining items.
5. **Build the text list.** Click **Build Text List** to save the
   aisle-sorted plain-text version — ordered for the store you selected —
   for your phone.

The status bar along the bottom shows the most recent action. Click
**LOG** to expand it into a full scrollable history (useful for seeing
whether a recipe fetch succeeded or failed).

---

## Where your data lives

Store layouts are saved as JSON in a per-user config directory, so they
survive between runs and app updates:

- **Windows:** `%APPDATA%\ArcAisle\stores.json`
- **macOS:** `~/Library/Application Support/ArcAisle/stores.json`
- **Linux:** `~/.config/ArcAisle/stores.json`

Nothing else is stored, and nothing leaves your machine except the recipe
page fetches.

---

## Project layout

```
arcaisle/
├── main.py                  # entry point (also the PyInstaller target)
├── arcaisle/
│   ├── __init__.py          # version + branding constants
│   ├── app.py               # Tkinter main window
│   ├── theme.py             # ArcReact design-system constants
│   ├── store_editor.py      # the store-layout editor dialog
│   ├── stores.py            # store profiles + JSON persistence
│   ├── models.py            # GroceryList / Item data model
│   ├── categorizer.py       # ingredient → store section
│   ├── recipes.py           # recipe URL fetching & parsing
│   └── exporters.py         # builds the HTML checklist + text list
├── tests/
│   └── test_core.py         # unit tests for the non-GUI logic
├── arcaisle.spec            # PyInstaller build recipe
├── requirements.txt
└── .gitignore
```

The GUI lives in `app.py`, `theme.py`, and `store_editor.py`; everything
else is plain, testable Python with no Tkinter dependency. That separation
is why the test suite can cover the real logic without needing a display.

---

## Running the tests

```bash
python -m unittest discover tests -v
```

The suite covers the categorizer's edge cases, quantity parsing,
consolidation, store profiles, and the list model. The GUI and live
network fetches are tested by hand rather than mocked.

---

## How it works

**Recipe parsing** (`recipes.py`) fetches the page HTML with a
browser-like User-Agent (many food sites block the default Python agent),
then hands it to `recipe-scrapers` in wild mode. Every failure path —
bad URL, network error, a page with no recipe — comes back as a structured
result object rather than an exception, so the GUI has one simple code
path.

**Categorization** (`categorizer.py`) is a deliberately flat keyword
table, not machine learning — a shopping list just needs "chicken" in Meat
and "milk" in Dairy. The matching does two passes: multi-word phrases
first (longest wins, so "chicken broth" beats the bare word "chicken"),
then single words. Keywords are matched on word boundaries to avoid
substring traps, with light singular/plural normalization.

**Store profiles** (`stores.py`) are just a name plus an ordered list of
section names. The categorizer decides *which* section an item belongs to;
the active store profile decides what *order* the sections come out in.
Profiles are loaded and saved as JSON, and defensively normalized on load
so a hand-edited or out-of-date config file can't crash the app.

**Consolidation** (`exporters.py`) reduces each ingredient line to an
"identity" by stripping quantities, units, and prep words, then groups by
identity. When duplicates have parseable quantities, they're summed and
rounded up; when they don't, the variants are just listed so the shopper
can eyeball them.

---

## Roadmap

- **Manual price tracking** — let the user record prices they've seen,
  tied to each store profile, building a personal price history over time.

---

## License

MIT — see `LICENSE`.

ArcAisle v1.0 | © 2026 ArcReact. All rights reserved.
