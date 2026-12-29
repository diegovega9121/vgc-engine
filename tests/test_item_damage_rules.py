"""Damage-reducing berry behaviour comes from declarative engine rules."""

from __future__ import annotations

import unittest

from vgc_engine.battle import BattleEngine


class ItemDamageRuleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = BattleEngine.for_regulation("REG_M_C")

    def test_chople_halves_super_effective_aura_sphere(self) -> None:
        lucario = self.engine.create_pokemon("Mega Lucario Z")
        bare = self.engine.create_pokemon("Kingambit")
        chople = self.engine.create_pokemon("Kingambit", item="Chople Berry")
        unprotected = self.engine.damage(lucario, bare, "Aura Sphere")
        protected = self.engine.damage(lucario, chople, "Aura Sphere")
        self.assertEqual(unprotected["low"] // 2, protected["low"])
        self.assertEqual(unprotected["high"] // 2, protected["high"])
        self.assertIn("Chople Berry", protected["item_damage_rules"])

    def test_occa_requires_super_effectiveness(self) -> None:
        attacker = self.engine.create_pokemon("Mega Charizard Y")
        bare = self.engine.create_pokemon("Mega Abomasnow")
        occa = self.engine.create_pokemon("Mega Abomasnow", item="Occa Berry")
        unprotected = self.engine.damage(attacker, bare, "Heat Wave")
        protected = self.engine.damage(attacker, occa, "Heat Wave")
        self.assertEqual(unprotected["high"] // 2, protected["high"])
        fire_target = self.engine.create_pokemon("Incineroar", item="Occa Berry")
        neutral = self.engine.damage(attacker, fire_target, "Heat Wave")
        self.assertEqual((), neutral["item_damage_rules"])

    def test_chilan_halves_neutral_normal_damage(self) -> None:
        attacker = self.engine.create_pokemon("Incineroar")
        bare = self.engine.create_pokemon("Blastoise")
        chilan = self.engine.create_pokemon("Blastoise", item="Chilan Berry")
        unprotected = self.engine.damage(attacker, bare, "Body Slam")
        protected = self.engine.damage(attacker, chilan, "Body Slam")
        self.assertEqual(unprotected["high"] // 2, protected["high"])
        self.assertIn("Chilan Berry", protected["item_damage_rules"])


if __name__ == "__main__":
    unittest.main()
