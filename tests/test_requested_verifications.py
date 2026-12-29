"""Tests written before changing the five requested VERIFICAR behaviors."""

import unittest
import warnings

def setUpModule():
    warnings.filterwarnings("ignore", message="Legacy damage field arguments are deprecated", category=DeprecationWarning)

from vgc_engine.battle import BattleEngine
from vgc_engine.context import BattleContext
from vgc_engine.session import BattleSession, MoveAction
from vgc_engine.speed import effective_speed


class RequestedVerificationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.for_regulation("REG_M_C")

    def test_psychic_terrain_blocks_priority_only_against_grounded_targets(self):
        kingambit = self.engine.create_pokemon("Kingambit")
        gardevoir = self.engine.create_pokemon("Mega Gardevoir")
        salamence = self.engine.create_pokemon("Salamence")
        session = BattleSession.create([kingambit], [gardevoir], context=BattleContext(terrain="psychic"))
        result = session.resolve_actions(self.engine, [MoveAction(0, 0, "Sucker Punch", 1, 0)])[0]
        self.assertEqual("psychic terrain", result.get("skipped"))
        session = BattleSession.create([kingambit], [salamence], context=BattleContext(terrain="psychic"))
        result = session.resolve_actions(self.engine, [MoveAction(0, 0, "Sucker Punch", 1, 0)])[0]
        self.assertGreater(result["damage"], 0)
        ally = self.engine.create_pokemon("Incineroar")
        session = BattleSession.create([kingambit, ally], [salamence], context=BattleContext(terrain="psychic"))
        result = session.resolve_actions(self.engine, [MoveAction(0, 1, "Fake Out", 0, 0)])[0]
        self.assertGreater(result["damage"], 0)

    def test_grounded_is_derived_for_levitate_flying_and_air_balloon(self):
        attacker = self.engine.create_pokemon("Mega Delphox")
        target = self.engine.create_pokemon("Blastoise")
        boosted = self.engine.damage(attacker, target, "Expanding Force", terrain="psychic")
        plain = self.engine.damage(attacker, target, "Expanding Force")
        self.assertEqual(plain["high"], boosted["high"])
        grounded = self.engine.create_pokemon("Mega Gardevoir")
        self.assertGreater(self.engine.damage(grounded, target, "Expanding Force", terrain="psychic")["high"],
                           self.engine.damage(grounded, target, "Expanding Force")["high"])
        balloon = self.engine.create_pokemon("Blastoise", item="Air Balloon")
        physical = self.engine.create_pokemon("Garchomp")
        self.assertEqual(self.engine.damage(physical, balloon, "Earthquake")["high"],
                         self.engine.damage(physical, balloon, "Earthquake", terrain="grassy")["high"])
        self.assertFalse(self.engine.damage(physical, balloon, "Earthquake")["defender_grounded"])
        self.assertFalse(self.engine.mechanics.is_grounded(self.engine.create_pokemon("Mega Garchomp Z")))

    def test_terrain_switch_replacement_and_duration(self):
        psychic = self.engine.create_pokemon("Female Indeedee", ability="Psychic Surge", item="Terrain Extender")
        grassy = self.engine.create_pokemon("Rillaboom", ability="Grassy Surge")
        session = BattleSession.create([self.engine.create_pokemon("Blastoise"), psychic, grassy],
                                       [self.engine.create_pokemon("Archaludon")], initial_active_count=1)
        session.switch_in(0, 0, 0)
        self.assertEqual(("psychic", 8), (session.context.terrain, session.terrain_turns_remaining))
        session.switch_in(0, 0, 0)
        self.assertEqual(("grassy", 5), (session.context.terrain, session.terrain_turns_remaining))
        for _ in range(5):
            session.advance_turn()
        self.assertIsNone(session.context.terrain)

    def test_damage_reports_accuracy_and_accuracy_adjusted_ko_probability(self):
        raichu = self.engine.create_pokemon("Mega Raichu Y")
        target = self.engine.create_pokemon("Pelipper")
        no_guard = self.engine.damage(raichu, target, "Zap Cannon")
        self.assertEqual(100, no_guard["accuracy"])
        self.assertIn("ko_probability", no_guard)
        attacker = self.engine.create_pokemon("Pelipper")
        hurricane = self.engine.damage(attacker, target, "Hurricane", rain=True)
        self.assertEqual(100, hurricane["accuracy"])
        self.assertGreaterEqual(hurricane["ko_probability"], 0)
        dry = self.engine.damage(attacker, target, "Hurricane", defender_current_hp=1)
        wet = self.engine.damage(attacker, target, "Hurricane", rain=True, defender_current_hp=1)
        self.assertEqual((0.7, 1.0), (dry["ko_probability"], wet["ko_probability"]))
        self.assertEqual(50, self.engine.damage(attacker, target, "Hurricane", sun=True)["accuracy"])
        self.assertEqual(100, self.engine.mechanics.effective_accuracy("Thunder", "", "", "rain"))
        self.assertEqual(100, self.engine.mechanics.effective_accuracy("Blizzard", "", "", "snow"))
        self.assertEqual(100, self.engine.mechanics.effective_accuracy("Zap Cannon", "", "No Guard", None))
        eyes = self.engine.create_pokemon("Vivillon", ability="Compound Eyes")
        self.assertEqual(91, self.engine.mechanics.effective_accuracy("Hurricane", eyes.ability, "", None))
        self.assertAlmostEqual(70 * 4 / 3, self.engine.mechanics.effective_accuracy(
            "Hurricane", "", "", None, accuracy_stage=1, evasion_stage=0))

    def test_speed_modifiers_and_swift_swim_reference(self):
        swampert = self.engine.create_pokemon("Mega Swampert", stat_points={"spe": 32},
                                             nature={"atk": 1.1, "spa": 0.9})
        self.assertEqual(244, effective_speed(swampert, weather="rain"))
        self.assertEqual(122, effective_speed(swampert))
        self.assertEqual(244, effective_speed(swampert, tailwind=True))
        self.assertEqual(61, effective_speed(swampert, paralyzed=True))
        self.assertEqual(81, effective_speed(swampert, speed_stage=-1))
        sneasler = self.engine.create_pokemon("Sneasler", item="Psychic Seed", ability="Unburden")
        self.assertEqual(2 * effective_speed(sneasler), effective_speed(sneasler, item_consumed=True))
        for species, ability, weather in (
            ("Venusaur", "Chlorophyll", "sun"),
            ("Excadrill", "Sand Rush", "sand"),
            ("Beartic", "Slush Rush", "snow"),
        ):
            with self.subTest(ability=ability):
                pokemon = self.engine.create_pokemon(species, ability=ability)
                self.assertEqual(2 * effective_speed(pokemon), effective_speed(pokemon, weather=weather))
        scarf = self.engine.create_pokemon("Venusaur", item="Choice Scarf")
        self.assertEqual(150, effective_speed(scarf, weather="rain"))


if __name__ == "__main__":
    unittest.main()
