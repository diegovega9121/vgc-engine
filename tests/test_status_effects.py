"""Status effects represented by public BattleContext state."""

from __future__ import annotations

import unittest

from vgc_engine.battle import BattleEngine
from vgc_engine.context import BattleContext
from vgc_engine.speed import effective_speed


class StatusEffectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = BattleEngine.for_regulation("REG_M_C")

    def test_burn_halves_physical_damage_and_is_auditable(self) -> None:
        attacker = self.engine.create_pokemon("Incineroar")
        defender = self.engine.create_pokemon("Blastoise")
        normal = self.engine.damage(attacker, defender, "Darkest Lariat")
        burned = self.engine.damage(
            attacker, defender, "Darkest Lariat", context=BattleContext(attacker_status="burn")
        )
        self.assertLess(burned["high"], normal["high"])
        self.assertIn("Burn", burned["status_damage_rules"])

    def test_guts_prevents_burn_penalty_and_boosts_physical_damage(self) -> None:
        attacker = self.engine.create_pokemon("Incineroar")
        defender = self.engine.create_pokemon("Blastoise")
        attacker.ability = "Guts"
        normal = self.engine.damage(attacker, defender, "Darkest Lariat")
        burned = self.engine.damage(
            attacker, defender, "Darkest Lariat", context=BattleContext(attacker_status="brn")
        )
        self.assertGreater(burned["high"], normal["high"])
        self.assertIn("Guts", burned["status_damage_rules"])

    def test_paralysis_status_normalizes_to_speed_penalty(self) -> None:
        pokemon = self.engine.create_pokemon("Blastoise")
        context = BattleContext(attacker_status="paralysis")
        self.assertTrue(context.attacker_paralyzed)
        self.assertLess(effective_speed(pokemon, paralyzed=context.attacker_paralyzed), effective_speed(pokemon))

    def test_conflicting_paralysis_state_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "conflicts"):
            BattleContext(attacker_paralyzed=True, attacker_status="burn")


if __name__ == "__main__":
    unittest.main()
