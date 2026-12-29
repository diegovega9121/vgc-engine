"""P0-1: Choice Band / Choice Specs / Assault Vest are stat modifiers declared in engine_rules (item_stat_rules)."""

import unittest

from vgc_engine.battle import BattleEngine


class ChoiceAndVestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.for_regulation("REG_M_D")

    def ratio(self, attacker, defender, move, item, holder):
        e = self.engine
        plain = e.damage(e.create_pokemon(attacker), e.create_pokemon(defender), move)
        if holder == "attacker":
            held = e.damage(e.create_pokemon(attacker, item=item), e.create_pokemon(defender), move)
        else:
            held = e.damage(e.create_pokemon(attacker), e.create_pokemon(defender, item=item), move)
        return held["high"] / plain["high"], held

    def test_choice_band_boosts_physical_attack(self):
        ratio, result = self.ratio("Kingambit", "Dondozo", "Kowtow Cleave", "Choice Band", "attacker")
        self.assertTrue(1.45 <= ratio <= 1.55, ratio)
        self.assertIn("Choice Band", result["applied_damage_rules"])

    def test_choice_specs_boosts_special_attack(self):
        ratio, result = self.ratio("Regidrago", "Dondozo", "Dragon Energy", "Choice Specs", "attacker")
        self.assertTrue(1.45 <= ratio <= 1.55, ratio)
        self.assertIn("Choice Specs", result["applied_damage_rules"])

    def test_choice_band_does_not_touch_special_moves(self):
        ratio, _ = self.ratio("Regidrago", "Dondozo", "Dragon Energy", "Choice Band", "attacker")
        self.assertEqual(ratio, 1.0)

    def test_assault_vest_only_against_special_moves(self):
        ratio, result = self.ratio("Regidrago", "Archaludon", "Dragon Energy", "Assault Vest", "defender")
        self.assertTrue(0.64 <= ratio <= 0.69, ratio)
        self.assertIn("Assault Vest", result["applied_damage_rules"])
        ratio, result = self.ratio("Kingambit", "Archaludon", "Kowtow Cleave", "Assault Vest", "defender")
        self.assertEqual(ratio, 1.0)
        self.assertNotIn("Assault Vest", result["applied_damage_rules"])

    def test_klutz_ignores_choice_band(self):
        e = self.engine
        klutz = e.create_pokemon("Lopunny", ability="Klutz", item="Choice Band")
        plain = e.create_pokemon("Lopunny", ability="Klutz")
        target = e.create_pokemon("Dondozo")
        self.assertEqual(e.damage(klutz, target, "Close Combat")["high"], e.damage(plain, target, "Close Combat")["high"])


if __name__ == "__main__":
    unittest.main()


class NormalGemTests(unittest.TestCase):
    def test_normal_gem_boosts_normal_moves_once_held(self):
        e = BattleEngine.for_regulation("REG_M_C")
        target = e.create_pokemon("Salamence")
        plain = e.damage(e.create_pokemon("Metagross"), target, "Explosion")
        gem = e.damage(e.create_pokemon("Metagross", item="Normal Gem"), target, "Explosion")
        self.assertTrue(1.25 <= gem["high"] / plain["high"] <= 1.35, (gem["high"], plain["high"]))
        other = e.damage(e.create_pokemon("Metagross", item="Normal Gem"), target, "Meteor Mash")
        self.assertEqual(other["high"], e.damage(e.create_pokemon("Metagross"), target, "Meteor Mash")["high"])
