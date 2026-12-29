"""H3: create_pokemon acepta naturalezas por nombre; nombre inválido -> InvalidNature."""
import unittest

from vgc_engine.battle import BattleEngine
from vgc_engine.errors import InvalidNature


class NatureNameTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.eng = BattleEngine.for_regulation("REG_M_C")

    def make(self, nature):
        return self.eng.create_pokemon("Sableye", nature=nature, ability="Prankster")

    def test_calm_by_name_equals_dict_and_damage_runs(self):
        by_name, by_dict = self.make("Calm"), self.make({"spd": 1.1, "atk": 0.9})
        self.assertEqual(by_dict.stat("spd"), by_name.stat("spd"))
        base = self.make(None)
        self.assertEqual(int((base.base["spd"] + 20) * 1.1), by_name.stat("spd"))  # 0 puntos
        self.assertEqual(int((base.base["atk"] + 20) * 0.9), by_name.stat("atk"))
        attacker = self.eng.create_pokemon("Garchomp", nature="Adamant")
        self.eng.damage(attacker, by_name, "Bite")  # no debe lanzar

    def test_case_insensitive(self):
        ref = self.make("Calm").nature
        self.assertEqual(ref, self.make("calm").nature)
        self.assertEqual(ref, self.make("CALM").nature)

    def test_invalid_name_typed_error_lists_valid(self):
        with self.assertRaises(InvalidNature) as ctx:
            self.make("Foo")
        self.assertEqual("invalid_nature", ctx.exception.code)
        self.assertIn("Adamant", str(ctx.exception))
        self.assertEqual(25, len(ctx.exception.candidates))

    def test_neutral_natures_change_nothing(self):
        neutral = self.make(None)
        for name in ("Hardy", "Docile", "Serious", "Bashful", "Quirky"):
            mon = self.make(name)
            for stat in ("hp", "atk", "def", "spa", "spd", "spe"):
                self.assertEqual(neutral.stat(stat), mon.stat(stat), (name, stat))


if __name__ == "__main__":
    unittest.main()
