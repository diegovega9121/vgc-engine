"""Declared gaps in stateless damage calculations remain visible to callers."""

import asyncio
import json
import unittest

from tools.mcp_server import DamageInput, vgc_calculate_damage
from vgc_engine.battle import BattleEngine
from vgc_engine.context import BattleContext


class LimitationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.for_regulation("REG_M_C")

    def test_field_ability_and_variable_power_move_are_traced(self):
        engine = self.engine
        self.assertIn("Facade", engine.legal_moves("Incineroar"))
        attacker = engine.create_pokemon("Incineroar", ability="Intimidate")
        defender = engine.create_pokemon("Garchomp")
        result = engine.damage(attacker, defender, "Facade",
                               context=BattleContext(field_abilities=("Friend Guard",)))
        self.assertIsInstance(result["limitations"], tuple)
        self.assertTrue(any("Friend Guard" in text and "not applied" in text for text in result["limitations"]))
        # Facade is applied from attacker_status now, so it is no longer a limitation.
        self.assertFalse(any("Facade" in text for text in result["limitations"]))

    def test_empty_and_charging_results_have_limitations(self):
        engine = self.engine
        attacker = engine.create_pokemon("Archaludon")
        defender = engine.create_pokemon("Garchomp")
        self.assertIn("Flash Cannon", engine.legal_moves("Archaludon"))
        self.assertIn("Electro Shot", engine.legal_moves("Archaludon"))
        self.assertEqual(engine.damage(attacker, defender, "Flash Cannon")["limitations"], ())
        charging = engine.damage(attacker, defender, "Electro Shot",
                                 context=BattleContext(field_abilities=("Friend Guard",)))
        self.assertTrue(charging["charging"])
        self.assertTrue(any("Friend Guard" in text for text in charging["limitations"]))

    def test_mcp_passes_limitations_through(self):
        params = DamageInput(attacker={"name": "Incineroar"}, defender={"name": "Garchomp"},
                             move="Facade", field_abilities=["Friend Guard"])
        result = json.loads(asyncio.run(vgc_calculate_damage(params)))
        self.assertTrue(any("Friend Guard" in text for text in result["limitations"]))

    def test_catalog_matches_each_declared_side(self):
        lookup = self.engine.mechanics.unmodeled_effects
        attacker = lookup("Protosynthesis", None, (), None, None, "Tackle")
        defender = lookup(None, "Wonder Guard", (), None, None, "Brine")
        both = lookup("Protosynthesis", "Quark Drive", ("Friend Guard",), None, None, "Facade")
        applied = lookup("Infiltrator", None, (), None, None, "Hex") + lookup("Sniper", None, (), None, None, "Facade")
        self.assertEqual(applied, ())
        for name, messages in (("Protosynthesis", attacker),
                               ("Wonder Guard", defender), ("Brine", defender),
                               ("Protosynthesis", both), ("Quark Drive", both),
                               ("Friend Guard", both)):
            with self.subTest(name=name):
                self.assertTrue(any(name in message for message in messages))
