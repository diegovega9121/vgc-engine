"""Effects that used to be only reported in ``limitations`` and are now applied from explicit inputs."""

import unittest
import warnings

from vgc_engine.battle import BattleEngine
from vgc_engine.context import BattleContext


class ClosedLimitationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        warnings.simplefilter("ignore", DeprecationWarning)
        cls.engine = BattleEngine.for_regulation("REG_M_C")
        cls.target = cls.engine.create_pokemon("Incineroar")

    def calc(self, attacker, move, defender=None, **kwargs):
        return self.engine.damage(attacker, defender or self.target, move, **kwargs)

    def assertNotLimited(self, result, name):
        self.assertFalse([text for text in result["limitations"] if text.startswith(name)])

    def test_sniper_boosts_only_critical_hits(self):
        sniper = self.engine.create_pokemon("Inteleon", ability="Sniper")
        torrent = self.engine.create_pokemon("Inteleon", ability="Torrent")
        crit = self.calc(sniper, "Snipe Shot", critical=True)
        self.assertIn("Sniper", crit["applied_damage_rules"])
        self.assertNotLimited(crit, "Sniper")
        self.assertNotIn("Sniper", self.calc(sniper, "Snipe Shot")["applied_damage_rules"])
        plain = self.calc(torrent, "Snipe Shot", critical=True)
        self.assertAlmostEqual(crit["high"] / plain["high"], 1.5, delta=0.02)

    def test_infiltrator_ignores_screen(self):
        infiltrator = self.engine.create_pokemon("Chandelure", ability="Infiltrator")
        flash_fire = self.engine.create_pokemon("Chandelure", ability="Flash Fire")
        screen = BattleContext(defender_screen=True)
        bypass = self.calc(infiltrator, "Shadow Ball", context=screen)
        self.assertEqual(bypass["high"], self.calc(infiltrator, "Shadow Ball")["high"])
        self.assertIn("infiltrator_ignores_screen", bypass["field_damage_rules"])
        self.assertNotLimited(bypass, "Infiltrator")
        self.assertLess(self.calc(flash_fire, "Shadow Ball", context=screen)["high"], bypass["high"])

    def test_facade_doubles_with_status_and_ignores_burn(self):
        garchomp = self.engine.create_pokemon("Garchomp")
        healthy = self.calc(garchomp, "Facade")
        paralyzed = self.calc(garchomp, "Facade", context=BattleContext(attacker_status="par"))
        burned = self.calc(garchomp, "Facade", context=BattleContext(attacker_status="brn"))
        self.assertEqual((healthy["power"], paralyzed["power"]), (70, 140))
        self.assertEqual(burned["high"], paralyzed["high"])
        self.assertNotLimited(paralyzed, "Facade")

    def test_hex_doubles_against_status(self):
        gengar = self.engine.create_pokemon("Gengar")
        self.assertEqual(self.calc(gengar, "Hex")["power"], 65)
        asleep = self.calc(gengar, "Hex", context=BattleContext(defender_status="slp"))
        self.assertEqual(asleep["power"], 130)
        self.assertNotLimited(asleep, "Hex")

    def test_friend_guard_from_defender_ally(self):
        garchomp = self.engine.create_pokemon("Garchomp")
        plain = self.calc(garchomp, "Earthquake")
        guarded = self.calc(garchomp, "Earthquake", defender_ally_abilities=("Friend Guard",))
        self.assertIn("Friend Guard", guarded["applied_damage_rules"])
        self.assertAlmostEqual(guarded["high"] / plain["high"], 0.75, delta=0.02)
        self.assertNotLimited(guarded, "Friend Guard")
        # Without a side, a Friend Guard on the field stays a limitation, not a guess.
        ambiguous = self.calc(garchomp, "Earthquake", context=BattleContext(field_abilities=("Friend Guard",)))
        self.assertEqual(ambiguous["high"], plain["high"])
        self.assertTrue(any(text.startswith("Friend Guard") for text in ambiguous["limitations"]))

    def test_ohko_moves(self):
        steelix = self.engine.create_pokemon("Steelix")
        hit = self.calc(steelix, "Fissure")
        hp = self.target.stat("hp")
        self.assertEqual((hit["low"], hit["high"], hit["ohko"], hit["accuracy"]), (hp, hp, True, 30.0))
        self.assertEqual(hit["fixed_damage_rule"], "fissure:ohko")
        boosted = self.calc(steelix, "Fissure", context=BattleContext(attacker_accuracy_stage=2))
        self.assertEqual(boosted["accuracy"], 30.0)
        sturdy = self.calc(steelix, "Fissure", self.engine.create_pokemon("Aggron", ability="Sturdy"))
        self.assertEqual((sturdy["high"], sturdy["ohko"]), (0, False))
        glalie = self.engine.create_pokemon("Glalie")
        self.assertEqual(self.calc(glalie, "Sheer Cold", self.engine.create_pokemon("Garchomp"))["ohko"], True)
        self.assertEqual(self.calc(glalie, "Sheer Cold", self.engine.create_pokemon("Abomasnow"))["high"], 0)
        self.assertEqual(self.engine.mechanics.effective_accuracy("Fissure", "No Guard", "Intimidate", None), 100.0)


if __name__ == "__main__":
    unittest.main()
