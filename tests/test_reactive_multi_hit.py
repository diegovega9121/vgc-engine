"""Multi-hit damage must account for defensive state changes between hits."""

from __future__ import annotations

import unittest

from vgc_engine.battle import BattleEngine


class ReactiveMultiHitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = BattleEngine.for_regulation("REG_M_C")

    def test_stamina_reduces_each_later_physical_hit(self) -> None:
        attacker = self.engine.create_pokemon("Garganacl")
        defender = self.engine.create_pokemon("Blastoise")
        defender.ability = "Stamina"
        result = self.engine.damage(attacker, defender, "Rock Blast")
        highs = [hit["high"] for hit in result["per_hit"]]
        self.assertGreater(highs[0], highs[1])
        self.assertIn("Stamina", result["per_hit_state_rules"])
        self.assertEqual(5, result["defender_defense_stage_after"])

    def test_weak_armor_increases_later_physical_hits_and_exposes_final_speed_stage(self) -> None:
        attacker = self.engine.create_pokemon("Garganacl")
        defender = self.engine.create_pokemon("Blastoise")
        defender.ability = "Weak Armor"
        result = self.engine.damage(attacker, defender, "Rock Blast")
        highs = [hit["high"] for hit in result["per_hit"]]
        self.assertLess(highs[0], highs[1])
        self.assertIn("Weak Armor", result["per_hit_state_rules"])
        self.assertEqual(-5, result["defender_defense_stage_after"])
        self.assertEqual(6, result["defender_speed_stage_after"])

    def test_special_hits_do_not_trigger_weak_armor(self) -> None:
        attacker = self.engine.create_pokemon("Incineroar")
        defender = self.engine.create_pokemon("Blastoise")
        defender.ability = "Weak Armor"
        result = self.engine.damage(attacker, defender, "Snarl")
        self.assertEqual((), result["per_hit_state_rules"])
        self.assertEqual(0, result["defender_defense_stage_after"])


if __name__ == "__main__":
    unittest.main()
