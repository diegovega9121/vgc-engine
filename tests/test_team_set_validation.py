"""Regression tests for regulation-aware full set validation."""

from __future__ import annotations

import unittest

from vgc_engine.battle import BattleEngine
from vgc_engine.team_rules import TeamSlot, validate_slot, validate_team


class TeamSetValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = BattleEngine.for_regulation("REG_M_C")

    def test_legal_declared_set_is_accepted(self) -> None:
        moves = tuple(list(self.engine.moves["Incineroar"])[:4])
        slot = TeamSlot(
            "Incineroar", "Sitrus Berry", "Intimidate", moves,
            {"hp": 32, "atk": 32, "spe": 2}, "Adamant",
        )
        self.assertEqual([], validate_slot(self.engine, slot))
        self.assertEqual([], validate_team(self.engine, [slot]))

    def test_set_checks_ability_moves_stats_nature_and_tera_type(self) -> None:
        slot = TeamSlot(
            "Incineroar", ability="Levitate",
            moves=("Fake Out", "Fake Out", "Surf", "Protect", "Snarl"),
            stat_points={"hp": 33, "atk": -1, "focus": 34},
            nature="Brilliant", tera_type="Cosmic",
        )
        errors = validate_slot(self.engine, slot)
        self.assertIn("ability 'Levitate' is not available to Incineroar", errors)
        self.assertIn("Incineroar has 5 moves; a set may contain at most 4", errors)
        self.assertIn("Incineroar repeats move 'Fake Out'", errors)
        self.assertIn("Incineroar has unknown Stat Point keys: focus", errors)
        self.assertIn("Incineroar has negative Stat Points: {'atk': -1}", errors)
        self.assertIn("Incineroar has Stat Points over the 32 cap: {'hp': 33}", errors)
        self.assertIn("Incineroar has unknown nature 'Brilliant'", errors)
        self.assertIn("Incineroar has invalid Tera Type 'Cosmic'", errors)

    def test_regulation_banned_move_is_reported_even_when_removed_from_catalog(self) -> None:
        errors = validate_slot(self.engine, TeamSlot("Archaludon", moves=("Mirror Coat",)))
        self.assertEqual(["Mirror Coat is banned for Archaludon in REG_M_C"], errors)

    def test_mega_stone_target_comes_from_catalog_effect_text(self) -> None:
        self.assertEqual([], validate_slot(self.engine, TeamSlot("Lucario", "Lucarionite", mega=True)))
        self.assertEqual(
            ["Garchompite is a Mega Stone for Garchomp, not Lucario"],
            validate_slot(self.engine, TeamSlot("Lucario", "Garchompite", mega=True)),
        )
        self.assertEqual(
            ["Mega Lucario requires its matching Mega Stone when an item is declared"],
            validate_slot(self.engine, TeamSlot("Mega Lucario", "Life Orb")),
        )

    def test_battle_engine_rejects_an_ability_the_species_does_not_have(self) -> None:
        with self.assertRaisesRegex(ValueError, "Levitate is not an ability of Incineroar"):
            self.engine.create_pokemon("Incineroar", ability="Levitate")

    def test_partial_stat_points_still_require_full_budget_via_team_rules(self) -> None:
        errors = validate_slot(self.engine, TeamSlot("Incineroar", stat_points={"hp": 4}))
        self.assertEqual(["Incineroar has 4 Stat Points; expected 66"], errors)


if __name__ == "__main__":
    unittest.main()
