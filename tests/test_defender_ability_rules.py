"""Defensive Ability damage modifiers must be declarative and auditable."""

from __future__ import annotations

import unittest

from vgc_engine.context import BattleContext

from vgc_engine.battle import BattleEngine


class DefenderAbilityRuleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = BattleEngine.for_regulation("REG_M_C")

    def test_heatproof_halves_fire_damage(self) -> None:
        attacker = self.engine.create_pokemon("Mega Charizard Y")
        bare = self.engine.create_pokemon("Sinistcha (Masterpiece Form)", ability="Hospitality")
        heatproof = self.engine.create_pokemon("Sinistcha (Masterpiece Form)", ability="Heatproof")
        standard = self.engine.damage(attacker, bare, "Heat Wave")
        reduced = self.engine.damage(attacker, heatproof, "Heat Wave")
        # Heatproof halves the attacking stat (a 4096 attack modifier), not the final damage:
        # 144-170 -> 72-86, identical to @smogon/calc@eb9c8c1 (Champions).
        self.assertEqual(((standard["low"], standard["high"]), (reduced["low"], reduced["high"])), ((144, 170), (72, 86)))
        self.assertIn("Heatproof", reduced["defender_ability_rules"])

    def test_purifying_salt_only_halves_ghost_damage(self) -> None:
        attacker = self.engine.create_pokemon("Gengar")
        normal = self.engine.create_pokemon("Garganacl", ability="Purifying Salt")
        ghost = self.engine.damage(attacker, normal, "Shadow Ball")
        rock_attacker = self.engine.create_pokemon("Garganacl")
        rock = self.engine.damage(rock_attacker, normal, "Rock Slide")
        self.assertIn("Purifying Salt", ghost["defender_ability_rules"])
        self.assertEqual((), rock["defender_ability_rules"])

    def test_multiscale_requires_full_hp(self) -> None:
        attacker = self.engine.create_pokemon("Mega Charizard Y")
        defender = self.engine.create_pokemon("Dragonite", ability="Multiscale")
        full = self.engine.damage(attacker, defender, "Heat Wave")
        partial = self.engine.damage(attacker, defender, "Heat Wave", defender_current_hp=defender.stat("hp") - 1)
        self.assertEqual(partial["high"] // 2, full["high"])
        self.assertIn("Multiscale", full["defender_ability_rules"])
        self.assertEqual((), partial["defender_ability_rules"])

    def test_thermal_exchange_does_not_block_fire_and_raises_attack(self) -> None:
        # Champions: +1 Atk tras daño de Fuego; no anula el daño. Mismo set, solo cambia la habilidad.
        attacker = self.engine.create_pokemon("Charizard")
        def hit(ability, **kwargs):
            defender = self.engine.create_pokemon("Baxcalibur", ability=ability)
            return self.engine.damage(attacker, defender, "Heat Wave", **kwargs)
        te, ice = hit("Thermal Exchange"), hit("Ice Body")
        self.assertGreater(te["high"], 0)
        self.assertEqual((ice["low"], ice["high"]), (te["low"], te["high"]))   # regresión: ya no es 0-0
        self.assertIn("Thermal Exchange", te["defender_ability_rules"])
        self.assertEqual(1, te["defender_attack_stage_after"])
        self.assertEqual(0, ice["defender_attack_stage_after"])
        self.assertTrue(any("burn" in text for text in te["limitations"]))
        sun = BattleContext(weather="sun")
        te_sun, ice_sun = hit("Thermal Exchange", context=sun), hit("Ice Body", context=sun)
        self.assertEqual((ice_sun["low"], ice_sun["high"]), (te_sun["low"], te_sun["high"]))
        self.assertGreater(te_sun["high"], te["high"])
        # un golpe que no es de Fuego no cambia etapas
        water = self.engine.damage(attacker, self.engine.create_pokemon("Baxcalibur", ability="Thermal Exchange"), "Air Slash")
        self.assertEqual(0, water["defender_attack_stage_after"])


if __name__ == "__main__":
    unittest.main()
