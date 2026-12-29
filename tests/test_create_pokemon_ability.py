"""Contract of BattleEngine.create_pokemon() for omitted Abilities (docs/BATTLE_MECHANICS.md)."""

import unittest

from vgc_engine.battle import BattleEngine


class CreatePokemonAbilityContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.for_regulation("REG_M_C")

    def test_form_with_several_abilities_and_no_ability_stays_unset(self):
        self.assertIsNone(self.engine.create_pokemon("Incineroar").ability)

    def test_form_with_a_single_ability_gets_it(self):
        self.assertEqual(self.engine.create_pokemon("Gengar").ability, "Cursed Body")

    def test_mega_with_a_single_ability_gets_it(self):
        self.assertEqual(self.engine.create_pokemon("Mega Gardevoir").ability, "Pixilate")

    def test_base_form_ability_is_accepted_on_the_mega(self):
        self.assertEqual(self.engine.create_pokemon("Mega Gardevoir", ability="Trace").ability, "Trace")

    def test_foreign_ability_is_rejected(self):
        with self.assertRaises(ValueError):
            self.engine.create_pokemon("Incineroar", ability="Pixilate")


if __name__ == "__main__":
    unittest.main()
