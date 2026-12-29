"""Four-active ordering and declared speed ties."""

import asyncio
import json
import unittest

from tools import mcp_server
from vgc_engine.battle import BattleEngine
from vgc_engine.context import BattleContext
from vgc_engine.speed import effective_speed, order_actions


class TurnOrderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.for_regulation("REG_M_C")

    def test_tailwind_trick_room_priority_and_ties(self):
        slow = self.engine.create_pokemon("Incineroar")
        fast = self.engine.create_pokemon("Blastoise")
        entries = [{"pokemon": slow, "side": 0, "slot": 0},
                   {"pokemon": fast, "side": 1, "slot": 0}]
        self.assertLess(effective_speed(slow), effective_speed(fast))
        self.assertGreater(effective_speed(slow, tailwind=True), effective_speed(fast))
        self.assertEqual(0, order_actions(self.engine, entries, BattleContext(attacker_tailwind=True))[0]["side"])
        self.assertEqual(0, order_actions(self.engine, entries, BattleContext(trick_room=True))[0]["side"])
        self.assertEqual(0, order_actions(self.engine, [entries[0], dict(entries[1], status="paralyzed")],
                                          BattleContext())[0]["side"])
        priority = [dict(entries[0], move="Fake Out"), dict(entries[1], move="Hydro Pump")]
        self.assertIn("Fake Out", self.engine.legal_moves(slow.name))
        self.assertEqual(0, order_actions(self.engine, priority, BattleContext(trick_room=True))[0]["side"])
        tied = [dict(entries[0]), {"pokemon": slow, "side": 1, "slot": 0}]
        result = order_actions(self.engine, tied, BattleContext())
        self.assertEqual([(0, 0), (1, 0)], [(r["side"], r["slot"]) for r in result])
        self.assertEqual(result[0]["tie_group"], result[1]["tie_group"])
        self.assertTrue(result[0]["speed_tie"])
        tuple_result = order_actions(self.engine, [(slow, 0, 0, None, False, slow.stat("hp")),
                                                    (fast, 1, 0, None, False, fast.stat("hp"))], BattleContext())
        self.assertEqual(1, tuple_result[0]["side"])

    def test_unburden_after_consumption_and_mcp_four_actives(self):
        sneasler = self.engine.create_pokemon("Sneasler", ability="Unburden")
        blastoise = self.engine.create_pokemon("Blastoise")
        entries = [{"pokemon": sneasler, "side": 0, "slot": 0, "speed_stage": -1},
                   {"pokemon": blastoise, "side": 1, "slot": 0}]
        self.assertEqual(1, order_actions(self.engine, entries, BattleContext())[0]["side"])
        entries[0]["item_consumed"] = True
        self.assertEqual(0, order_actions(self.engine, entries, BattleContext())[0]["side"])
        result = json.loads(asyncio.run(mcp_server.vgc_turn_order(mcp_server.TurnOrderInput(
            pokemon=[
                mcp_server.TurnActionInput(spec=mcp_server.MonSpec(name="Incineroar"), side=0, slot=0),
                mcp_server.TurnActionInput(spec=mcp_server.MonSpec(name="Blastoise"), side=1, slot=0),
                mcp_server.TurnActionInput(spec=mcp_server.MonSpec(name="Sneasler"), side=0, slot=1),
                mcp_server.TurnActionInput(spec=mcp_server.MonSpec(name="Archaludon"), side=1, slot=1),
            ], trick_room=True,
        ))))
        self.assertEqual(4, len(result["order"]))
        self.assertIn("priority", result["order"][0])
        self.assertIn("speed_ties", result)


if __name__ == "__main__":
    unittest.main()
