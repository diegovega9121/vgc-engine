"""P2-7: patch 1.3.0 accuracy changes are regulation data (move_accuracy_overrides), applied where the engine uses accuracy."""

import unittest

from vgc_engine.battle import BattleEngine


class AccuracyOverrideTests(unittest.TestCase):
    def test_m_d_patch_accuracy_and_m_c_unchanged(self):
        d, c = BattleEngine.for_regulation("REG_M_D"), BattleEngine.for_regulation("REG_M_C")
        for move, value in {"Rock Slide": 95, "Screech": 100, "Steel Wing": 100, "Metal Sound": 100, "Frost Breath": 100}.items():
            self.assertEqual(d.mechanics.effective_accuracy(move, "", "", None), value, move)
        self.assertEqual(c.mechanics.effective_accuracy("Rock Slide", "", "", None), 90)

    def test_ko_probability_uses_override(self):
        e = BattleEngine.for_regulation("REG_M_D")
        result = e.damage(e.create_pokemon("Tyranitar", stat_points={"atk": 32}, nature="Adamant"),
                          e.create_pokemon("Volcarona"), "Rock Slide")
        self.assertEqual(result["accuracy"], 95.0)


if __name__ == "__main__":
    unittest.main()
