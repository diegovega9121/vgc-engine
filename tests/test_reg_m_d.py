"""Regulation M-D: catalog additions, Showdown names and the new Ability/move rules."""

import unittest

from vgc_engine.battle import BattleEngine
from vgc_engine.errors import PokemonNotFound


class RegMDTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.for_regulation("REG_M_D")

    def test_new_forms_resolve_from_showdown_names(self):
        resolve = self.engine.resolve_species
        self.assertEqual(resolve("Greninja-Bond"), "Greninja (Battle Bond)")
        self.assertEqual(resolve("Greninja"), "Greninja")
        self.assertEqual(resolve("Tatsugiri"), "Tatsugiri (Curly Form)")
        self.assertEqual(resolve("Tatsugiri-Droopy-Mega"), "Mega Tatsugiri (Droopy Form)")
        self.assertEqual(self.engine.base_form_for_mega("Mega Tatsugiri (Stretchy Form)"), "Tatsugiri (Stretchy Form)")
        for name in ("Regieleki", "Mega Heatran", "Mega Latios", "Dondozo"):
            self.assertIn(name, self.engine.pokemon)

    def test_new_ability_and_move_rules(self):
        engine, mechanics = self.engine, self.engine.mechanics
        self.assertEqual(mechanics.attacker_stat_multiplier("Transistor", "spa", "Electric")["multiplier"], 1.3)
        self.assertEqual(mechanics.attacker_stat_multiplier("Dragon’s Maw", "spa", "Dragon")["multiplier"], 1.5)
        dondozo = engine.create_pokemon("Dondozo")
        self.assertEqual(engine.damage(engine.create_pokemon("Regigigas"), dondozo, "Crush Grip")["power"], 120)
        drained = engine.damage(dondozo, engine.create_pokemon("Tatsugiri (Curly Form)", ability="Storm Drain"), "Liquidation")
        self.assertEqual(drained["high"], 0)


    def test_toxic_boost_doubles_physical_moves_while_poisoned(self):
        from dataclasses import replace
        from vgc_engine.context import BattleContext
        engine = self.engine
        dondozo = engine.create_pokemon("Dondozo")
        toxic = engine.create_pokemon("Zangoose", ability="Toxic Boost")
        plain = replace(toxic, ability=None)
        poisoned = BattleContext(attacker_status="tox")
        for move in ("Facade", "Close Combat"):
            boosted = engine.damage(toxic, dondozo, move, context=poisoned)
            base = engine.damage(plain, dondozo, move, context=poisoned)
            self.assertIn("Toxic Boost", boosted["applied_damage_rules"])
            self.assertTrue(1.95 <= boosted["high"] / base["high"] <= 2.05, (move, boosted["high"], base["high"]))
            self.assertEqual(boosted["limitations"], ())
        self.assertEqual(engine.damage(toxic, dondozo, "Facade", context=poisoned)["power"], 140)
        healthy = engine.damage(toxic, dondozo, "Close Combat")
        self.assertEqual(healthy["high"], engine.damage(plain, dondozo, "Close Combat")["high"])

    def test_new_megas_evolve_from_their_stones(self):
        engine = self.engine
        for form in ("Curly Form", "Droopy Form", "Stretchy Form"):
            holder = engine.create_pokemon(f"Tatsugiri ({form})", item="Tatsugirinite")
            self.assertEqual(engine.mega_evolve(holder).name, f"Mega Tatsugiri ({form})")
        for species in ("Heatran", "Latios", "Latias"):
            holder = engine.create_pokemon(species, item=f"{species}ite")
            self.assertEqual(engine.mega_evolve(holder).name, f"Mega {species}")

    def test_new_moves_warn_about_effects_outside_damage(self):
        engine, dondozo = self.engine, self.engine.create_pokemon("Dondozo")
        for user, move in (("Dondozo", "Order Up"), ("Heatran", "Magma Storm"), ("Regieleki", "Thunder Cage"),
                           ("Latias", "Mist Ball"), ("Latios", "Luster Purge")):
            with self.subTest(move=move):
                result = engine.damage(engine.create_pokemon(user), dondozo, move)
                self.assertTrue(any(text.startswith(move) for text in result["limitations"]), result["limitations"])


if __name__ == "__main__":
    unittest.main()


class CreatePokemonAliasTests(unittest.TestCase):
    """P2-5: create_pokemon resolves Showdown labels; unknown names still fail with near candidates."""

    def test_showdown_aliases(self):
        engine = BattleEngine.for_regulation("REG_M_D")
        self.assertEqual(engine.create_pokemon("Tatsugiri-Droopy").name, "Tatsugiri (Droopy Form)")
        self.assertEqual(engine.create_pokemon("Indeedee-F").name, "Female Indeedee")
        with self.assertRaises(PokemonNotFound) as raised:
            engine.create_pokemon("Garchmop")
        self.assertIn("Garchomp", str(raised.exception))
