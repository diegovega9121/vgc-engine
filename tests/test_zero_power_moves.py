"""P0-3: damaging moves with power 0 have a rule (variable/fixed/weight) or an explicit engine_gap; never power-0 math."""

import math
from dataclasses import replace
import unittest

from vgc_engine.battle import BattleEngine
from vgc_engine.context import BattleContext


class ZeroPowerCoverageTests(unittest.TestCase):
    def test_every_legal_zero_power_damaging_move_is_classified(self):
        unclassified = {}
        for regulation in ("REG_M_B", "REG_M_C", "REG_M_D"):
            engine = BattleEngine.for_regulation(regulation)
            mechanics = engine.mechanics
            for species in engine.pokemon:
                for move, data in engine.legal_moves(species).items():
                    if mechanics.move(move).get("category") == "Status" or int(data["power"]) > 0:
                        continue
                    covered = any(mechanics._move_rule(family, move) for family in (
                        "variable_power_rules", "fixed_damage_rules", "weight_power_rules", "unmodeled_power_moves"))
                    if not covered:
                        unclassified.setdefault(move, regulation)
        self.assertEqual(unclassified, {})


class ZeroPowerMoveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.for_regulation("REG_M_D")

    def mon(self, name, **kwargs):
        return self.engine.create_pokemon(name, **kwargs)

    def test_level_damage_respects_immunity_and_scrappy(self):
        e = self.engine
        night_shade = e.damage(self.mon("Gengar"), self.mon("Dondozo"), "Night Shade")
        self.assertEqual((night_shade["low"], night_shade["high"]), (50, 50))
        self.assertEqual(e.damage(self.mon("Gengar"), self.mon("Kangaskhan"), "Night Shade")["high"], 0)
        self.assertEqual(e.damage(self.mon("Machamp"), self.mon("Gengar"), "Seismic Toss")["high"], 0)
        self.assertEqual(e.damage(replace(self.mon("Machamp"), ability="Scrappy"), self.mon("Gengar"), "Seismic Toss")["high"], 50)

    def test_final_gambit_uses_current_hp(self):
        e = self.engine
        lucario = self.mon("Lucario")
        self.assertEqual(e.damage(lucario, self.mon("Dondozo"), "Final Gambit")["high"], lucario.stat("hp"))
        self.assertEqual(e.damage(lucario, self.mon("Dondozo"), "Final Gambit", attacker_current_hp=40)["high"], 40)

    def test_flail_table_by_user_hp(self):
        e = self.engine
        blastoise, target = self.mon("Blastoise"), self.mon("Dondozo")
        hp = blastoise.stat("hp")
        cases = {hp: 20, 1: 200}
        for current, power in cases.items():
            self.assertEqual(e.damage(blastoise, target, "Flail", attacker_current_hp=current)["power"], power)
        half = e.damage(blastoise, target, "Flail", attacker_current_hp=hp // 2)
        self.assertEqual(half["power"], 40)   # floor(24) < 33
        self.assertIn("flail:user_hp_table", half["power_rules"])

    def test_speed_moves_use_effective_speed(self):
        e = self.engine
        jolteon, dondozo = self.mon("Jolteon"), self.mon("Dondozo")
        ratio = math.floor(jolteon.stat("spe") / dondozo.stat("spe"))
        self.assertEqual(e.damage(jolteon, dondozo, "Electro Ball")["power"], [40, 60, 80, 120, 150][min(ratio, 4)])
        blastoise = self.mon("Blastoise")
        jolteon_fast = jolteon.stat("spe")
        expected = min(150, math.floor(25 * jolteon_fast / blastoise.stat("spe")) + 1)
        self.assertEqual(e.damage(blastoise, jolteon, "Gyro Ball")["power"], expected)
        tailwind = e.damage(blastoise, jolteon, "Gyro Ball", context=BattleContext(defender_tailwind=True))
        self.assertGreater(tailwind["power"], expected)

    def test_unmodeled_power_moves_are_engine_gaps(self):
        result = self.engine.damage(self.mon("Machamp"), self.mon("Dondozo"), "Counter")
        self.assertEqual((result["low"], result["high"]), (0, 0))
        self.assertTrue(any(text.startswith("engine_gap: Counter") for text in result["limitations"]))


if __name__ == "__main__":
    unittest.main()


class UserHpRatioTests(unittest.TestCase):
    """P0-4: Eruption, Water Spout and Dragon Energy scale with the user's HP (max(1, floor(150 * hp / max)))."""

    def test_power_scales_with_user_hp(self):
        e = BattleEngine.for_regulation("REG_M_D")
        for user, move, target in (("Blastoise", "Water Spout", "Dondozo"), ("Regidrago", "Dragon Energy", "Dondozo")):
            attacker = e.create_pokemon(user)
            hp = attacker.stat("hp")
            self.assertEqual(e.damage(attacker, e.create_pokemon(target), move)["power"], 150)
            half = e.damage(attacker, e.create_pokemon(target), move, attacker_current_hp=hp / 2)
            self.assertEqual(half["power"], 75)
            self.assertTrue(any(rule.endswith(":user_hp_ratio") for rule in half["power_rules"]))
            self.assertEqual(e.damage(attacker, e.create_pokemon(target), move, attacker_current_hp=1)["power"], 1)
