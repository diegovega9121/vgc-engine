"""P1-1: Flash Fire's Fire Boost as declared state; the session keeps it through Mega Evolution (patch 1.3.0)."""

import unittest

from vgc_engine.battle import BattleEngine
from vgc_engine.context import BattleContext
from vgc_engine.session import BattleSession, MoveAction


class FlashFireStateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.for_regulation("REG_M_D")

    def test_declared_flash_fire_boosts_fire_moves_only(self):
        e = self.engine
        heatran, dondozo = e.create_pokemon("Heatran", ability="Flash Fire"), e.create_pokemon("Dondozo")
        plain = e.damage(heatran, dondozo, "Heat Wave", spread=False)
        boosted = e.damage(heatran, dondozo, "Heat Wave", spread=False,
                           context=BattleContext(attacker_flash_fire=True))
        self.assertTrue(1.45 <= boosted["high"] / plain["high"] <= 1.55)
        self.assertIn("Flash Fire (active)", boosted["ability_rules"])
        earth = e.damage(heatran, dondozo, "Earth Power", context=BattleContext(attacker_flash_fire=True))
        self.assertEqual(earth["high"], e.damage(heatran, dondozo, "Earth Power")["high"])

    def test_session_absorbs_then_keeps_boost_after_mega(self):
        e = self.engine
        heatran = e.create_pokemon("Heatran", ability="Flash Fire", item="Heatranite")
        charizard = e.create_pokemon("Charizard")
        dondozo = e.create_pokemon("Dondozo")
        session = BattleSession.create([heatran], [charizard, dondozo], regulation_id="REG_M_D", initial_active_count=1)
        session.resolve_actions(e, [MoveAction(1, 0, "Flamethrower", 0, 0)])
        self.assertIn("flash_fire", session.state.sides[0].active[0].volatiles)
        self.assertEqual(session.state.sides[0].active[0].current_hp, heatran.stat("hp"))
        session.mega_evolve(e, 0, 0)
        mega = session.state.sides[0].active[0]
        self.assertEqual(mega.pokemon.name, "Mega Heatran")
        self.assertIn("flash_fire", mega.volatiles)
        session.advance_turn()
        event = session.resolve_actions(e, [MoveAction(0, 0, "Flamethrower", 1, 0, roll="high")])[0]
        expected = e.damage(mega.pokemon, charizard, "Flamethrower", context=BattleContext(attacker_flash_fire=True))
        self.assertEqual(event["damage"], min(expected["high"], charizard.stat("hp")))


if __name__ == "__main__":
    unittest.main()
