"""Multi-hit output retains legacy totals and exposes an auditable breakdown."""

from __future__ import annotations

import unittest

from vgc_engine.battle import BattleEngine
from vgc_engine.mechanics import MechanicsCatalog


class MultiHitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = BattleEngine.for_regulation("REG_M_C")

    def test_dual_wingbeat_is_exactly_two_hits(self) -> None:
        result = self.engine.damage(
            self.engine.create_pokemon("Mega Pidgeot"), self.engine.create_pokemon("Blastoise"), "Dual Wingbeat"
        )
        self.assertEqual((2, 2), (result["min_hits"], result["max_hits"]))
        self.assertEqual(result["damage_per_hit"]["low"] * 2, result["low"])
        self.assertEqual(result["damage_per_hit"]["high"] * 2, result["high"])

    def test_rock_blast_exposes_real_two_to_five_distribution(self) -> None:
        result = self.engine.damage(
            self.engine.create_pokemon("Garganacl"), self.engine.create_pokemon("Blastoise"), "Rock Blast"
        )
        self.assertEqual((2, 5), (result["min_hits"], result["max_hits"]))
        self.assertEqual(3.1, result["expected_hits"])

    def test_single_hit_move_keeps_existing_meaning(self) -> None:
        result = self.engine.damage(
            self.engine.create_pokemon("Incineroar"), self.engine.create_pokemon("Blastoise"), "Darkest Lariat"
        )
        self.assertEqual((1, 1), (result["min_hits"], result["max_hits"]))
        self.assertEqual(result["damage_per_hit"]["low"], result["low"])
        self.assertEqual(result["damage_per_hit"]["high"], result["high"])

    def test_skill_link_forces_the_highest_number_of_hits(self) -> None:
        profile = MechanicsCatalog().multi_hit_profile("Rock Blast", 25, ability="Skill Link")
        self.assertEqual((5, 5), (profile["min_hits"], profile["max_hits"]))
        self.assertEqual({5: 1.0}, profile["probabilities"])
        self.assertEqual("Skill Link", profile["hit_count_rule"])

    def test_loaded_dice_turns_two_to_five_hits_into_an_even_four_to_five_roll(self) -> None:
        profile = MechanicsCatalog().multi_hit_profile("Rock Blast", 25, item="Loaded Dice")
        self.assertEqual((4, 5), (profile["min_hits"], profile["max_hits"]))
        self.assertEqual({4: 0.5, 5: 0.5}, profile["probabilities"])
        self.assertEqual("Loaded Dice", profile["hit_count_rule"])

    def test_skill_link_takes_priority_over_loaded_dice(self) -> None:
        profile = MechanicsCatalog().multi_hit_profile(
            "Rock Blast", 25, ability="Skill Link", item="Loaded Dice"
        )
        self.assertEqual((5, 5), (profile["min_hits"], profile["max_hits"]))
        self.assertEqual("Skill Link", profile["hit_count_rule"])

    def test_loaded_dice_expands_population_bomb_to_four_through_ten_hits(self) -> None:
        profile = MechanicsCatalog().multi_hit_profile("Population Bomb", 20, item="Loaded Dice")
        self.assertEqual((4, 10), (profile["min_hits"], profile["max_hits"]))
        self.assertEqual({hit: 1 / 7 for hit in range(4, 11)}, profile["probabilities"])


if __name__ == "__main__":
    unittest.main()
