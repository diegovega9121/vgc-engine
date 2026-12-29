"""Terastallization is regulation policy (`allow_tera`), not an engine assumption.

Pokémon Champions has no Tera yet (2026-11); it is planned. Until a regulation
declares `allow_tera: true`, Tera input is rejected instead of yielding a number
for a mechanic that does not exist in the game.
"""

from __future__ import annotations

from dataclasses import replace
import unittest

from vgc_engine.battle import BattleEngine
from vgc_engine.context import BattleContext
from vgc_engine.regulations import RegulationRepository
from vgc_engine.team_rules import TeamSlot, validate_slot


class TeraPolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = BattleEngine.for_regulation("REG_M_C")
        cls.attacker = cls.engine.create_pokemon("Incineroar", ability="Intimidate")
        cls.defender = cls.engine.create_pokemon("Garchomp", ability="Rough Skin")

    def test_declared_regulations_do_not_allow_tera(self) -> None:
        repo = RegulationRepository()
        for regulation_id in repo.available():
            self.assertFalse(repo.load(regulation_id).allow_tera, regulation_id)

    def test_damage_rejects_tera_when_regulation_disallows_it(self) -> None:
        for context in (BattleContext(attacker_tera_type="Dark"), BattleContext(defender_tera_type="Fairy")):
            with self.assertRaisesRegex(ValueError, "Terastallization is not allowed"):
                self.engine.damage(self.attacker, self.defender, "Darkest Lariat", context=context)

    def test_damage_applies_tera_when_regulation_allows_it(self) -> None:
        engine = BattleEngine(replace(self.engine.regulation, allow_tera=True))
        normal = engine.damage(self.attacker, self.defender, "Darkest Lariat")
        tera = engine.damage(self.attacker, self.defender, "Darkest Lariat",
                             context=BattleContext(attacker_tera_type="Dark"))
        self.assertGreater(tera["high"], normal["high"])

    def test_team_slot_with_tera_type_is_illegal_when_disallowed(self) -> None:
        slot = TeamSlot("Incineroar", tera_type="Steel")
        self.assertTrue(any("Terastallization is not allowed" in error
                            for error in validate_slot(self.engine, slot)))


if __name__ == "__main__":
    unittest.main()
