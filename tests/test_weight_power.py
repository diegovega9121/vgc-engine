"""Weight-dependent moves require data-backed power rather than a zero-power fallback."""

from __future__ import annotations

import unittest

from vgc_engine.battle import BattleEngine


class WeightPowerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = BattleEngine.for_regulation("REG_M_C")

    def test_low_kick_uses_target_weight_threshold(self) -> None:
        result = self.engine.damage(
            self.engine.create_pokemon("Kingambit"), self.engine.create_pokemon("Archaludon"), "Low Kick"
        )
        self.assertEqual(80, result["power"])
        self.assertEqual("lowkick", result["weight_power_rule"])

    def test_heavy_slam_uses_attacker_to_target_ratio(self) -> None:
        result = self.engine.damage(
            self.engine.create_pokemon("Snorlax"), self.engine.create_pokemon("Archaludon"), "Heavy Slam"
        )
        self.assertEqual(120, result["power"])
        self.assertEqual("heavyslam", result["weight_power_rule"])

    def test_missing_weight_is_explicitly_unresolved(self) -> None:
        attacker = self.engine.create_pokemon("Mega Lucario Z")
        defender = self.engine.create_pokemon("Archaludon")
        defender.weightkg = None
        with self.assertRaisesRegex(ValueError, "Low Kick power unresolved"):
            self.engine.damage(attacker, defender, "Low Kick")


if __name__ == "__main__":
    unittest.main()
