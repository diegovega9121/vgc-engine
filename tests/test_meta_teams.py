"""Unit tests for public MetaVGC team normalization; no network access."""

from __future__ import annotations

import unittest

from tools.scrape_meta_teams import catalog_compatible, matches_regulation, parse_member, pokemon_aliases, resolve_catalog_name


class MetaTeamsParsingTests(unittest.TestCase):
    def test_member_description_is_structured(self) -> None:
        member = parse_member(
            "Mega Evolution | Ability: Drought | Item: Charizardite Y | Nature: Modest | "
            "Moves: Heat Wave, Weather Ball, Solar Beam, Protect",
            "Mega Charizard Mega Y",
        )
        self.assertTrue(member["mega"])
        self.assertEqual("Drought", member["ability"])
        self.assertEqual(["Heat Wave", "Weather Ball", "Solar Beam", "Protect"], member["moves"])

    def test_mega_alias_matches_source_order(self) -> None:
        self.assertIn("charizardmegay", pokemon_aliases("Mega Charizard Y"))

    def test_regulation_marker_accepts_provider_spelling(self) -> None:
        self.assertTrue(matches_regulation({"title": "Champions MB", "event": ""}, "M-B"))

    def test_form_regional_and_duplicate_mega_aliases_are_general(self) -> None:
        self.assertIn("basculegion", pokemon_aliases("Basculegion (Male)"))
        self.assertIn("maushold", pokemon_aliases("Maushold (Family of Three)"))
        self.assertIn("samurotthisui", pokemon_aliases("Hisuian Samurott"))
        self.assertIn("megafloette", pokemon_aliases("Mega Floette Mega"))

    def test_move_resolution_fixes_case_and_small_source_typo(self) -> None:
        catalog = {"Dual Wingbeat": {}, "Rock Slide": {}}
        self.assertEqual("Dual Wingbeat", resolve_catalog_name("Dual Wingbeast", catalog))
        self.assertEqual("Rock Slide", resolve_catalog_name("Rock slide", catalog))

    def test_catalog_evidence_rejects_unresolved_or_illegal_entries(self) -> None:
        self.assertTrue(catalog_compatible(["Gengar: ability not in roster data: Levitate"]))
        self.assertFalse(catalog_compatible(["Unresolved Pokémon name: Basculegion"]))
        self.assertFalse(catalog_compatible(["Kingambit: move absent from active catalog: Dual Wingbeast"]))


if __name__ == "__main__":
    unittest.main()
