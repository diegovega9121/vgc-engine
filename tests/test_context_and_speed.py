"""Public battle context, build validation, and turn-order regressions."""

from __future__ import annotations

import unittest
import warnings

def setUpModule():
    warnings.filterwarnings("ignore", message="Legacy damage field arguments are deprecated", category=DeprecationWarning)

from dataclasses import replace

from vgc_engine.battle import BattleEngine
from vgc_engine.context import BattleContext
from vgc_engine.speed import effective_speed, turn_order


class ContextAndSpeedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = BattleEngine.for_regulation("REG_M_C")

    def test_engine_rejects_impossible_stat_point_allocations(self) -> None:
        with self.assertRaisesRegex(ValueError, "cap"):
            self.engine.create_pokemon("Incineroar", stat_points={"atk": 33})
        with self.assertRaisesRegex(ValueError, "budget"):
            self.engine.create_pokemon("Incineroar", stat_points={"hp": 32, "atk": 32, "def": 3})
        with self.assertRaisesRegex(ValueError, "unknown"):
            self.engine.create_pokemon("Incineroar", stat_points={"focus": 1})

    def test_tera_same_type_increases_stab_and_defensive_tera_changes_matchup(self) -> None:
        # Tera math only runs for a regulation that declares allow_tera (see test_tera_policy).
        engine = BattleEngine(replace(self.engine.regulation, allow_tera=True))
        attacker = engine.create_pokemon("Incineroar")
        defender = engine.create_pokemon("Blastoise")
        normal = engine.damage(attacker, defender, "Darkest Lariat")
        tera_stab = engine.damage(
            attacker, defender, "Darkest Lariat", context=BattleContext(attacker_tera_type="Dark")
        )
        tera_defender = engine.damage(
            attacker, defender, "Darkest Lariat", context=BattleContext(defender_tera_type="Fairy")
        )
        self.assertGreater(tera_stab["high"], normal["high"])
        self.assertNotEqual(tera_defender["effectiveness"], normal["effectiveness"])

    def test_context_rejects_invalid_field_state_and_legacy_conflicts(self) -> None:
        with self.assertRaisesRegex(ValueError, "invalid weather"):
            BattleContext(weather="fog")
        with self.assertRaisesRegex(ValueError, "cannot both"):
            self.engine.damage(self.engine.create_pokemon("Incineroar"), self.engine.create_pokemon("Blastoise"),
                               "Darkest Lariat", rain=True, sun=True)

    def test_tailwind_and_trick_room_change_turn_order(self) -> None:
        slow = self.engine.create_pokemon("Incineroar")
        fast = self.engine.create_pokemon("Blastoise")
        normal = turn_order(self.engine, slow, fast, BattleContext())
        tailwind = turn_order(self.engine, slow, fast, BattleContext(attacker_tailwind=True))
        trick_room = turn_order(self.engine, slow, fast, BattleContext(trick_room=True))
        self.assertEqual("Blastoise", normal[0].pokemon)
        self.assertEqual("Incineroar", tailwind[0].pokemon)
        self.assertEqual("Incineroar", trick_room[0].pokemon)
        self.assertGreater(effective_speed(slow, tailwind=True), effective_speed(slow))


if __name__ == "__main__":
    unittest.main()
