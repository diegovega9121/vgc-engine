"""Regression tests for declarative type-changing ability rules."""

from __future__ import annotations

import unittest
import warnings

def setUpModule():
    warnings.filterwarnings("ignore", message="Legacy damage field arguments are deprecated", category=DeprecationWarning)

from vgc_engine.battle import BattleEngine
from vgc_engine.context import BattleContext
from vgc_engine.mechanics import MechanicsCatalog


class AbilityMoveRuleTests(unittest.TestCase):
    def test_type_changers_use_the_expected_metadata(self) -> None:
        catalog = MechanicsCatalog()
        cases = {
            "Aerilate": "Flying",
            "Pixilate": "Fairy",
            "Refrigerate": "Ice",
            "Galvanize": "Electric",
        }
        for ability, expected_type in cases.items():
            with self.subTest(ability=ability):
                resolved = catalog.resolve_move(
                    "Hyper Voice", ability, base_type="Normal", power=90, category="Special"
                )
                self.assertEqual(expected_type, resolved["type"])
                self.assertEqual(1.2, resolved["power_multiplier"])

    def test_normalize_and_liquid_voice_have_distinct_conditions(self) -> None:
        catalog = MechanicsCatalog()
        normalize = catalog.resolve_move("Thunderbolt", "Normalize", base_type="Electric", power=90, category="Special")
        liquid_voice = catalog.resolve_move("Hyper Voice", "Liquid Voice", base_type="Normal", power=90, category="Special")
        self.assertEqual(("Normal", 1.2), (normalize["type"], normalize["power_multiplier"]))
        self.assertEqual(("Water", 1.0), (liquid_voice["type"], liquid_voice["power_multiplier"]))

    def test_weather_ball_is_not_retyped_by_ate_abilities(self) -> None:
        catalog = MechanicsCatalog()
        resolved = catalog.resolve_move("Weather Ball", "Pixilate", base_type="Normal", power=50, category="Special")
        self.assertEqual(("Normal", 1.0), (resolved["type"], resolved["power_multiplier"]))

    def test_pixilate_changes_the_real_m_c_damage_path(self) -> None:
        engine = BattleEngine.for_regulation("REG_M_C")
        attacker = engine.create_pokemon("Mega Gardevoir")
        defender = engine.create_pokemon("Archaludon")
        result = engine.damage(attacker, defender, "Hyper Voice")
        self.assertEqual("Fairy", result["move_type"])
        self.assertEqual(108, result["power"])
        self.assertEqual(1.0, result["effectiveness"])
        self.assertIn("Pixilate", result["ability_rules"])

    def test_body_press_uses_defense_and_its_stage_as_the_offensive_stat(self) -> None:
        engine = BattleEngine.for_regulation("REG_M_C")
        attacker = engine.create_pokemon("Mega Slowbro")
        defender = engine.create_pokemon("Kingambit")
        baseline = engine.damage(attacker, defender, "Body Press", attack_boost=-6)
        boosted_defense = engine.damage(
            attacker, defender, "Body Press", attack_boost=-6,
            context=BattleContext(attacker_defense_stage=1),
        )
        self.assertEqual("def", baseline["offensive_stat"])
        self.assertEqual(baseline["high"], engine.damage(attacker, defender, "Body Press")["high"])
        self.assertGreater(boosted_defense["high"], baseline["high"])

    def test_mega_sol_applies_sun_to_its_own_weather_ball(self) -> None:
        engine = BattleEngine.for_regulation("REG_M_C")
        attacker = engine.create_pokemon("Mega Meganium")
        defender = engine.create_pokemon("Blastoise")
        result = engine.damage(attacker, defender, "Weather Ball")
        self.assertEqual("Fire", result["move_type"])
        self.assertEqual(100, result["power"])
        self.assertIn("Mega Sol", result["weather_rules"])

    def test_electro_shot_applies_its_special_attack_boost_before_damage(self) -> None:
        engine = BattleEngine.for_regulation("REG_M_C")
        attacker = engine.create_pokemon("Archaludon")
        defender = engine.create_pokemon("Blastoise")
        result = engine.damage(attacker, defender, "Electro Shot", rain=True)
        reduced_stage = engine.damage(attacker, defender, "Electro Shot", rain=True, attack_boost=-1)
        self.assertEqual(1, result["attacker_offensive_stage"])
        self.assertEqual(0, reduced_stage["attacker_offensive_stage"])
        self.assertGreater(result["high"], reduced_stage["high"])
        self.assertIn("Electro Shot", result["self_boost_rules"])

    def test_damage_exposes_the_effective_abilities_for_auditing_defaults(self) -> None:
        engine = BattleEngine.for_regulation("REG_M_C")
        default_sylveon = engine.create_pokemon("Sylveon")
        pixilate_sylveon = engine.create_pokemon("Sylveon", ability="Pixilate")
        defender = engine.create_pokemon("Blastoise")
        default = engine.damage(default_sylveon, defender, "Hyper Voice")
        explicit = engine.damage(pixilate_sylveon, defender, "Hyper Voice")
        self.assertIsNone(default["attacker_ability"])
        self.assertEqual("unspecified", default["ability_source"])
        self.assertEqual("Pixilate", explicit["attacker_ability"])
        self.assertEqual("Fairy", explicit["move_type"])


if __name__ == "__main__":
    unittest.main()
