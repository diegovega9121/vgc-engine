"""Item whitelist and identity regression tests."""

from __future__ import annotations

import unittest
from dataclasses import replace

from vgc_engine.scrapers.gamewith_regulation_delta import stone_effect
from vgc_engine.battle import BattleEngine
from vgc_engine.team_rules import TeamSlot, validate_team, validation_notes


class ItemCatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = BattleEngine.for_regulation("REG_M_C")

    def test_m_c_catalog_has_all_declared_items(self) -> None:
        self.assertEqual(166, len(self.engine.items))

    def test_unknown_items_are_rejected_by_team_validation(self) -> None:
        for item in ("Assault Vest", "Objeto Inventado"):
            with self.subTest(item=item):
                self.assertEqual(
                    [f"{item} does not exist in REG_M_C"],
                    validate_team(self.engine, [TeamSlot("Incineroar", item)]),
                )

    def test_catalog_items_and_apostrophe_variants_are_accepted(self) -> None:
        for item in ("Sitrus Berry", "Life Orb", "Chople Berry", "Lucarionite Z", "King's Rock"):
            with self.subTest(item=item):
                self.assertEqual([], validate_team(self.engine, [TeamSlot("Incineroar", item)]))
        pokemon = self.engine.create_pokemon("Incineroar", item="King's Rock")
        self.assertEqual("King’s Rock", pokemon.item)

    def test_create_pokemon_rejects_unknown_item(self) -> None:
        with self.assertRaisesRegex(ValueError, "Assault Vest does not exist in REG_M_C"):
            self.engine.create_pokemon("Incineroar", item="Assault Vest")

    def test_absent_item_catalog_is_a_non_failing_validation_note(self) -> None:
        engine = BattleEngine.for_regulation("REG_M_C")
        engine.regulation = replace(engine.regulation, catalogs={
            key: value for key, value in engine.regulation.catalogs.items() if key != "items"
        })
        engine.items = {}
        self.assertEqual([], validate_team(engine, [TeamSlot("Incineroar", "Objeto Inventado")]))
        self.assertEqual(
            ["REG_M_C does not declare catalogs.items; item whitelist validation skipped"],
            validation_notes(engine),
        )


class ItemEffectTextTests(unittest.TestCase):
    def test_catalogs_keep_only_the_stone_holder_fact(self) -> None:
        for regulation in ("REG_M_B", "REG_M_C", "REG_M_D"):
            for item in BattleEngine.for_regulation(regulation).items.values():
                self.assertEqual(stone_effect({**item, "effect": item["effect"]}), item["effect"], item["name"])

    def test_generator_drops_source_prose(self) -> None:
        self.assertEqual("", stone_effect({"name": "Leftovers", "category": "Item", "effect": "Restores HP."}))
        self.assertEqual("Allows Raichu to Mega Evolve into Mega Raichu X.", stone_effect({
            "name": "Raichunite X", "category": "Mega Stone",
            "effect": "A held item that allows Raichu to Mega Evolve into Mega Raichu X. It has no effect on Alolan Raichu."}))


if __name__ == "__main__":
    unittest.main()
