"""P0-2: Cloud Nine / Air Lock on the field cancel weather in damage (weather_suppression_rules)."""

import unittest

from vgc_engine.speed import effective_speed, order_actions

from vgc_engine.battle import BattleEngine
from vgc_engine.context import BattleContext


class WeatherSuppressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.for_regulation("REG_M_C")

    def hit(self, attacker, defender, move, **context):
        return self.engine.damage(attacker, defender, move, context=BattleContext(**context))

    def test_cloud_nine_holder_on_either_side_or_field(self):
        e = self.engine
        drampa = e.create_pokemon("Drampa", ability="Cloud Nine")
        archaludon = e.create_pokemon("Archaludon")
        clear = self.hit(drampa, archaludon, "Flamethrower")
        rain = self.hit(drampa, archaludon, "Flamethrower", weather="rain")
        self.assertEqual((rain["low"], rain["high"]), (clear["low"], clear["high"]))
        self.assertIn("suppressed:Cloud Nine", rain["weather_rules"])
        charizard = e.create_pokemon("Charizard")
        plain = self.hit(charizard, archaludon, "Flamethrower")
        field = self.hit(charizard, archaludon, "Flamethrower", weather="rain", field_abilities=("Air Lock",))
        self.assertEqual(field["high"], plain["high"])
        self.assertIn("suppressed:Air Lock", field["weather_rules"])

    def test_speed_weather_suppression_includes_other_actives(self):
        e = self.engine
        swift = e.create_pokemon("Pelipper")
        swift.ability = "Swift Swim"
        drampa = e.create_pokemon("Drampa", ability="Cloud Nine")
        self.assertEqual(effective_speed(swift, weather="rain"), 2 * swift.stat("spe"))
        self.assertEqual(effective_speed(swift, weather="rain", field_abilities=("Air Lock",)), swift.stat("spe"))
        order = order_actions(e, [{"pokemon": swift, "side": 0, "slot": 0},
                                  {"pokemon": drampa, "side": 1, "slot": 0}], BattleContext(weather="rain"))
        self.assertEqual(next(row for row in order if row["side"] == 0)["effective_speed"], swift.stat("spe"))
        self.assertTrue(all(row["weather_rules"] == ("suppressed:Cloud Nine",) for row in order))

    def test_without_suppressor_rain_still_halves_fire(self):
        e = self.engine
        charizard, archaludon = e.create_pokemon("Charizard"), e.create_pokemon("Archaludon")
        self.assertLess(self.hit(charizard, archaludon, "Flamethrower", weather="rain")["high"],
                        self.hit(charizard, archaludon, "Flamethrower")["high"])


if __name__ == "__main__":
    unittest.main()
