"""Golden checks for critical hits and Trick Room ordering (audit 2026-11-08).

A critical hit ignores the defender's screens and the attacker's negative
offensive stages (Showdown sim/battle.ts modifyDamage / getDamage). Trick Room
reverses Speed order within a priority bracket, also inside a session.
"""

from __future__ import annotations

import unittest
import warnings

def setUpModule():
    warnings.filterwarnings("ignore", message="Legacy damage field arguments are deprecated", category=DeprecationWarning)

from vgc_engine.battle import BattleEngine
from vgc_engine.context import BattleContext
from vgc_engine.session import BattleSession, MoveAction


class CriticalHitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = BattleEngine.for_regulation("REG_M_C")
        cls.attacker = cls.engine.create_pokemon("Garchomp", ability="Rough Skin", stat_points={"atk": 32})
        cls.defender = cls.engine.create_pokemon("Incineroar", ability="Intimidate", stat_points={"hp": 32})

    def test_critical_hit_ignores_screens(self) -> None:
        plain = self.engine.damage(self.attacker, self.defender, "Dragon Claw", critical=True)
        screened = self.engine.damage(self.attacker, self.defender, "Dragon Claw", critical=True, screen=True)
        self.assertEqual(plain["high"], screened["high"])

    def test_screen_still_applies_without_critical(self) -> None:
        plain = self.engine.damage(self.attacker, self.defender, "Dragon Claw")
        screened = self.engine.damage(self.attacker, self.defender, "Dragon Claw", screen=True)
        self.assertLess(screened["high"], plain["high"])

    def test_critical_hit_ignores_negative_attacker_stage(self) -> None:
        neutral = self.engine.damage(self.attacker, self.defender, "Dragon Claw", critical=True)
        dropped = self.engine.damage(self.attacker, self.defender, "Dragon Claw", critical=True,
                                     context=BattleContext(attacker_attack_stage=-1))
        self.assertEqual(neutral["high"], dropped["high"])
        self.assertEqual(-1, dropped["attacker_offensive_stage"])   # reported stage stays truthful
        self.assertIn("critical_ignores_attack_drop", dropped["field_damage_rules"])

    def test_critical_hit_keeps_positive_attacker_stage(self) -> None:
        neutral = self.engine.damage(self.attacker, self.defender, "Dragon Claw", critical=True)
        boosted = self.engine.damage(self.attacker, self.defender, "Dragon Claw", critical=True,
                                     context=BattleContext(attacker_attack_stage=1))
        self.assertGreater(boosted["high"], neutral["high"])


class SessionTrickRoomTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = BattleEngine.for_regulation("REG_M_C")

    def test_trick_room_reverses_speed_order_in_session(self) -> None:
        slow = self.engine.create_pokemon("Incineroar")   # base 60 Speed
        fast = self.engine.create_pokemon("Blastoise")    # base 78 Speed
        session = BattleSession.create([slow], [fast], context=BattleContext(trick_room=True))
        events = session.resolve_actions(self.engine, [
            MoveAction(0, 0, "Darkest Lariat", 1, 0),
            MoveAction(1, 0, "Hydro Pump", 0, 0),
        ])
        self.assertEqual(0, events[0]["side"])


if __name__ == "__main__":
    unittest.main()
