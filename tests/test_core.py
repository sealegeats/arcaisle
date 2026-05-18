"""Tests for the grocery list generator's core logic.

These cover the parts worth protecting against regressions — the
categorizer's keyword matching (which has several easy-to-break edge
cases), quantity parsing, consolidation, and the running-list model.
The GUI and the live network fetch are deliberately not unit-tested here;
they're exercised by hand.

Run with:  python -m pytest tests/
       or:  python -m unittest discover tests
"""

import unittest

from arcaisle.categorizer import categorize, DEFAULT_SECTION
from arcaisle.models import GroceryList, MANUAL_SOURCE
from arcaisle.exporters import (
    _parse_leading_quantity,
    _identity_key,
    consolidate,
    build_text_list,
    build_html_checklist,
)


class TestCategorizer(unittest.TestCase):
    """The categorizer is keyword-based; these lock in the tricky cases."""

    def test_basic_sections(self):
        self.assertEqual(categorize("chicken thighs"), "Meat")
        self.assertEqual(categorize("2 cups whole milk"), "Dairy")
        self.assertEqual(categorize("sourdough loaf"), "Bakery / Bread")
        self.assertEqual(categorize("frozen peas"), "Frozen")

    def test_substring_trap(self):
        # "diced" contains "ice" — must not be miscategorized as Frozen.
        self.assertEqual(categorize("1 onion, finely diced"), "Produce")
        # "grated" contains "rat" — not a keyword, but guards the principle.
        self.assertEqual(categorize("grated parmesan"), "Dairy")

    def test_plurals(self):
        self.assertEqual(categorize("2 lemons"), "Produce")
        self.assertEqual(categorize("3 large potatoes"), "Produce")
        self.assertEqual(categorize("cherry tomatoes"), "Produce")
        self.assertEqual(categorize("mixed berries"), "Produce")

    def test_compound_beats_part(self):
        # "chicken broth" should be Pantry, not Meat (the "chicken" word).
        self.assertEqual(categorize("2 cups chicken broth"), "Pantry / Dry Goods")
        self.assertEqual(categorize("beef stock"), "Pantry / Dry Goods")
        # "red pepper flakes" is a seasoning, not produce.
        self.assertEqual(categorize("1 tsp red pepper flakes"),
                         "Pantry / Dry Goods")

    def test_unknown_falls_back(self):
        self.assertEqual(categorize("dragonfruit foam"), DEFAULT_SECTION)


class TestQuantityParsing(unittest.TestCase):

    def test_integer(self):
        self.assertEqual(_parse_leading_quantity("2 eggs"), (2.0, "eggs"))

    def test_decimal(self):
        self.assertEqual(_parse_leading_quantity("3.5 oz cheese"),
                         (3.5, "oz cheese"))

    def test_simple_fraction(self):
        qty, rest = _parse_leading_quantity("1/4 tsp salt")
        self.assertAlmostEqual(qty, 0.25)
        self.assertEqual(rest, "tsp salt")

    def test_mixed_number(self):
        qty, rest = _parse_leading_quantity("1 1/2 cups flour")
        self.assertAlmostEqual(qty, 1.5)
        self.assertEqual(rest, "cups flour")

    def test_unicode_fraction(self):
        qty, rest = _parse_leading_quantity("\u00bd onion")
        self.assertAlmostEqual(qty, 0.5)
        self.assertEqual(rest, "onion")

    def test_no_quantity(self):
        self.assertEqual(_parse_leading_quantity("olive oil"), (0.0, "olive oil"))


class TestIdentityKey(unittest.TestCase):
    """_identity_key reduces an ingredient line to its comparable 'noun'."""

    def test_strips_quantity_and_prep(self):
        self.assertEqual(_identity_key("1/2 onion, finely diced"), "onion")
        self.assertEqual(_identity_key("1 large onion"), "onion")

    def test_same_thing_same_key(self):
        a = _identity_key("2 cups chicken broth")
        b = _identity_key("chicken broth")
        self.assertEqual(a, b)


class TestGroceryListModel(unittest.TestCase):

    def test_add_and_count(self):
        gl = GroceryList()
        gl.add("milk")
        gl.add("eggs")
        self.assertEqual(len(gl), 2)

    def test_blank_is_ignored(self):
        gl = GroceryList()
        self.assertIsNone(gl.add("   "))
        self.assertEqual(len(gl), 0)

    def test_duplicate_within_source_skipped(self):
        gl = GroceryList()
        gl.add("salt", source="Recipe A")
        self.assertIsNone(gl.add("salt", source="Recipe A"))
        self.assertEqual(len(gl), 1)

    def test_duplicate_across_sources_kept(self):
        # Same ingredient in two recipes is kept — consolidation merges later.
        gl = GroceryList()
        gl.add("salt", source="Recipe A")
        gl.add("salt", source="Recipe B")
        self.assertEqual(len(gl), 2)

    def test_manual_source_sorts_last(self):
        gl = GroceryList()
        gl.add("apples", source=MANUAL_SOURCE)
        gl.add("flour", source="Bread Recipe")
        self.assertEqual(gl.sources()[-1], MANUAL_SOURCE)

    def test_remaining_excludes_on_hand(self):
        gl = GroceryList()
        item = gl.add("milk")
        gl.add("eggs")
        item.on_hand = True
        self.assertEqual(len(gl.remaining()), 1)
        self.assertEqual(gl.on_hand_count(), 1)


class TestConsolidation(unittest.TestCase):

    def test_merges_quantities_across_recipes(self):
        gl = GroceryList()
        gl.add("1 onion", source="Recipe A")
        gl.add("1 onion", source="Recipe B")
        sections = consolidate(list(gl))
        produce = sections.get("Produce", [])
        self.assertEqual(len(produce), 1)
        self.assertIn("combined", produce[0])

    def test_distinct_items_not_merged(self):
        gl = GroceryList()
        gl.add("carrots", source="Recipe A")
        gl.add("celery", source="Recipe A")
        sections = consolidate(list(gl))
        self.assertEqual(len(sections.get("Produce", [])), 2)


class TestExporters(unittest.TestCase):

    def _sample_list(self):
        gl = GroceryList()
        gl.add_batch(["2 chicken breasts", "1 onion"], source="Soup")
        gl.add_batch(["paper towels"], source=MANUAL_SOURCE)
        return gl

    def test_text_list_has_sections(self):
        text = build_text_list(list(self._sample_list()))
        self.assertIn("MEAT", text)
        self.assertIn("PRODUCE", text)

    def test_text_list_empty(self):
        text = build_text_list([])
        self.assertIn("nothing to buy", text.lower())

    def test_html_is_self_contained(self):
        html = build_html_checklist(self._sample_list())
        self.assertTrue(html.startswith("<!DOCTYPE"))
        self.assertIn("<script>", html)       # JS is inline
        self.assertIn("checkbox", html)
        # The only external resource is the Google Fonts stylesheet for the
        # ArcReact typefaces; there should be no other network dependencies
        # (no external scripts, no image hosts).
        self.assertNotIn("<script src", html)

    def test_html_has_reset_and_send_buttons(self):
        html = build_html_checklist(self._sample_list())
        self.assertIn("resetAll", html)
        self.assertIn("sendRemaining", html)

    def test_html_is_branded(self):
        html = build_html_checklist(self._sample_list())
        self.assertIn("ArcAisle", html)
        self.assertIn("ArcReact", html)

    def test_text_list_respects_store_order(self):
        # A store whose layout puts Pantry before Produce should emit the
        # text list in that order.
        from arcaisle.stores import StoreProfile
        gl = GroceryList()
        gl.add("1 onion", source="R")        # Produce
        gl.add("1 cup flour", source="R")    # Pantry / Dry Goods
        reordered = ["Pantry / Dry Goods", "Produce", "Meat", "Deli",
                     "Dairy", "Bakery / Bread", "Frozen", "Beverages",
                     "Household / Other"]
        profile = StoreProfile(name="Weird Store", sections=reordered)
        text = build_text_list(list(gl), profile)
        self.assertLess(text.index("PANTRY"), text.index("PRODUCE"))
        self.assertIn("Weird Store", text)


class TestStoreProfiles(unittest.TestCase):
    """Store profiles — the saved per-store aisle layouts."""

    def test_new_profile_has_all_sections(self):
        from arcaisle.stores import StoreProfile, DEFAULT_SECTIONS
        p = StoreProfile(name="Test")
        self.assertEqual(sorted(p.sections), sorted(DEFAULT_SECTIONS))

    def test_normalized_repairs_missing_sections(self):
        # A profile that's somehow lost a section gets it back.
        from arcaisle.stores import StoreProfile, DEFAULT_SECTIONS
        broken = StoreProfile(name="Broken", sections=["Produce", "Meat"])
        fixed = broken.normalized()
        self.assertEqual(sorted(fixed.sections), sorted(DEFAULT_SECTIONS))
        # Existing order is preserved at the front.
        self.assertEqual(fixed.sections[:2], ["Produce", "Meat"])

    def test_normalized_drops_unknown_sections(self):
        from arcaisle.stores import StoreProfile
        weird = StoreProfile(name="W",
                             sections=["Produce", "Nonexistent Aisle"])
        fixed = weird.normalized()
        self.assertNotIn("Nonexistent Aisle", fixed.sections)

    def test_rank_orders_sections(self):
        from arcaisle.stores import StoreProfile
        p = StoreProfile(name="P", sections=["Dairy", "Produce", "Meat"])
        self.assertLess(p.rank("Dairy"), p.rank("Produce"))
        self.assertLess(p.rank("Produce"), p.rank("Meat"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
