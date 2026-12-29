"""Phase 1: Champions move data and stat-source fixes."""
import unittest
import warnings

from vgc_engine.battle import BattleEngine
from vgc_engine.context import BattleContext

warnings.simplefilter("ignore", DeprecationWarning)
C, D = BattleEngine.for_regulation("REG_M_C"), BattleEngine.for_regulation("REG_M_D")


class ChampionsOverlayTests(unittest.TestCase):
    def test_champions_slicing_and_punch_flags(self):
        for engine in (C, D):
            for move in ("Crush Claw", "Dire Claw", "Dragon Claw", "Shadow Claw"):
                self.assertIn("slicing", engine.mechanics.move_flags(move), move)
            self.assertIn("punch", engine.mechanics.move_flags("Double Shock"))

    def test_sharpness_boosts_shadow_claw(self):
        e = C
        attacker = e.create_pokemon("Mega Absol Z", stat_points={"atk": 32}, nature="Adamant")
        result = e.damage(attacker, e.create_pokemon("Archaludon"), "Shadow Claw")
        self.assertIn("Sharpness", result["applied_damage_rules"])

    def test_accuracy_follows_regulation_catalog(self):
        for engine in (C, D):
            accuracy = lambda move: engine.mechanics.effective_accuracy(move, "", "", None)
            self.assertEqual((accuracy("Crabhammer"), accuracy("Make It Rain"), accuracy("Syrup Bomb")), (95, 95, 90))
        self.assertEqual(C.mechanics.effective_accuracy("Rock Slide", "", "", None), 90)
        self.assertEqual(D.mechanics.effective_accuracy("Rock Slide", "", "", None), 95)

    def test_secondary_chances(self):
        self.assertEqual(C.mechanics.secondary_chance("Rock Slide"), 30)   # pre-patch, championsregmb
        self.assertEqual(D.mechanics.secondary_chance("Rock Slide"), 20)   # patch 1.3.0
        for engine in (C, D):
            self.assertEqual([engine.mechanics.secondary_chance(m) for m in ("Iron Head", "Moonblast", "Dire Claw")],
                             [20, 10, 30])


class StatSourceTests(unittest.TestCase):
    def test_psyshock_hits_defense(self):
        e = C
        attacker = e.create_pokemon("Alakazam", stat_points={"spa": 32}, nature="Modest")
        bulky_spd = e.create_pokemon("Snorlax", stat_points={"spd": 32}, nature="Calm")
        bulky_def = e.create_pokemon("Snorlax", stat_points={"def": 32}, nature="Bold")
        self.assertLess(e.damage(attacker, bulky_def, "Psyshock")["low"], e.damage(attacker, bulky_spd, "Psyshock")["low"])
        boosted = e.damage(attacker, bulky_spd, "Psyshock", context=BattleContext(defender_defense_stage=2))
        self.assertLess(boosted["low"], e.damage(attacker, bulky_spd, "Psyshock")["low"])

    def test_foul_play_uses_target_attack_and_stages(self):
        e = C
        user = e.create_pokemon("Squawkabilly (Yellow Plumage)", nature="Bold")
        weak, strong = e.create_pokemon("Clefable", nature="Bold"), e.create_pokemon("Clefable", nature="Adamant",
                                                                                     stat_points={"atk": 32})
        self.assertLess(e.damage(user, weak, "Foul Play")["low"], e.damage(user, strong, "Foul Play")["low"])
        boosted = e.damage(user, weak, "Foul Play", context=BattleContext(defender_attack_stage=2))
        own_boost = e.damage(user, weak, "Foul Play", context=BattleContext(attacker_attack_stage=2))
        self.assertGreater(boosted["low"], e.damage(user, weak, "Foul Play")["low"])
        self.assertEqual(own_boost["low"], e.damage(user, weak, "Foul Play")["low"])


def test_guaranteed_critical_is_reflected_in_damage_rolls():
    engine = BattleEngine.for_regulation("REG_M_D")
    attacker = engine.create_pokemon("Meowscarada")
    defender = engine.create_pokemon("Perrserker")
    move = "Flower Trick"
    implicit = engine.damage(attacker, defender, move, include_critical=False)
    explicit = engine.damage(attacker, defender, move, critical=True)
    assert implicit["critical_chance"] == "1"
    assert implicit["rolls"] == explicit["rolls"]


if __name__ == "__main__":
    unittest.main()
