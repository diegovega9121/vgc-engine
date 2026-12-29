"""Focus Sash and Sturdy alter the KO verdict, never the displayed damage."""

from __future__ import annotations

import unittest

from vgc_engine.battle import BattleEngine


class OhkoSurvivalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = BattleEngine.for_regulation("REG_M_C")

    def test_focus_sash_makes_a_full_hp_ohko_conditional(self) -> None:
        attacker = self.engine.create_pokemon("Archaludon")
        bare = self.engine.create_pokemon("Pelipper")
        sash = self.engine.create_pokemon("Pelipper", item="Focus Sash")
        raw = self.engine.damage(attacker, bare, "Thunderbolt")
        protected = self.engine.damage(attacker, sash, "Thunderbolt")
        self.assertGreater(raw["pct_low"], 100)
        self.assertEqual((raw["low"], raw["high"]), (protected["low"], protected["high"]))
        self.assertFalse(protected["ohko"])
        self.assertEqual("Focus Sash", protected["survives_with"])

    def test_sturdy_requires_full_hp(self) -> None:
        attacker = self.engine.create_pokemon("Mega Charizard Y")
        defender = self.engine.create_pokemon("Forretress", ability="Sturdy")
        full = self.engine.damage(attacker, defender, "Heat Wave")
        partial = self.engine.damage(
            attacker, defender, "Heat Wave", defender_current_hp=defender.stat("hp") - 1
        )
        self.assertEqual("Sturdy", full["survives_with"])
        self.assertTrue(partial["possible_ohko"])
        self.assertIsNone(partial["survives_with"])


if __name__ == "__main__":
    unittest.main()
