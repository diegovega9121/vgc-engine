"""P1-2: Slow Start halves Attack and Speed while slow_start_active (default true), with a session turn counter."""

import math
import unittest

from vgc_engine.battle import BattleEngine
from vgc_engine.context import BattleContext
from vgc_engine.session import BattleSession, MoveAction
from vgc_engine.speed import effective_speed


class SlowStartTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.for_regulation("REG_M_D")
        cls.regigigas = cls.engine.create_pokemon("Regigigas", ability="Slow Start")

    def test_speed_halved_by_default(self):
        full = effective_speed(self.regigigas, slow_start_active=False)
        self.assertEqual(effective_speed(self.regigigas), math.floor(full * 0.5))
        self.assertTrue(self.engine.mechanics.speed_notes(("Slow Start",)))

    def test_attack_halved_only_while_active(self):
        e, dondozo = self.engine, self.engine.create_pokemon("Dondozo")
        active = e.damage(self.regigigas, dondozo, "Crush Grip")
        after = e.damage(self.regigigas, dondozo, "Crush Grip", context=BattleContext(attacker_slow_start_active=False))
        self.assertTrue(0.45 <= active["high"] / after["high"] <= 0.55)
        self.assertIn("Slow Start", active["ability_rules"])
        self.assertNotIn("Slow Start", after["ability_rules"])
        self.assertEqual(active["limitations"], ())

    def test_session_counts_five_turns_from_entry(self):
        e = self.engine
        dondozo = e.create_pokemon("Dondozo")
        session = BattleSession.create([self.regigigas], [dondozo], initial_active_count=1)
        first = session.resolve_actions(e, [MoveAction(0, 0, "Crush Grip", 1, 0, roll="high")])[0]["damage"]
        for _ in range(5):
            session.advance_turn()
        target = session.state.sides[1].active[0]
        target.current_hp = dondozo.stat("hp")
        later = session.resolve_actions(e, [MoveAction(0, 0, "Crush Grip", 1, 0, roll="high")])[0]["damage"]
        self.assertGreater(later, first)


if __name__ == "__main__":
    unittest.main()
