"""P1-3: M-D entry/reaction Abilities in the session (Commander, Costar, Download, Special Order,
Battle Bond, Water Compaction, Color Change), all declared in engine_rules.json."""

import unittest

from vgc_engine.battle import BattleEngine
from vgc_engine.session import BattleSession, MoveAction


class SessionNewAbilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.for_regulation("REG_M_D")

    def mon(self, name, **kwargs):
        return self.engine.create_pokemon(name, **kwargs)

    def stages(self, entry):
        return (entry.attack_stage, entry.defense_stage, entry.special_attack_stage,
                entry.special_defense_stage, entry.speed_stage)

    def test_commander_boosts_dondozo_and_benches_tatsugiri(self):
        session = BattleSession.create(
            [self.mon("Dondozo"), self.mon("Kingambit"), self.mon("Tatsugiri (Droopy Form)", ability="Commander")],
            [self.mon("Kingambit"), self.mon("Incineroar")])
        session.switch_in(0, 1, 0)   # Tatsugiri enters beside Dondozo
        dondozo, tatsugiri = session.state.sides[0].active
        self.assertEqual(self.stages(dondozo), (2, 2, 2, 2, 2))
        self.assertIn("commanding", tatsugiri.volatiles)
        events = session.resolve_actions(self.engine, [MoveAction(0, 1, "Draco Meteor", 1, 0),
                                                       MoveAction(1, 0, "Kowtow Cleave", 0, 1)])
        skipped = {event["skipped"] for event in events if "skipped" in event}
        self.assertEqual(skipped, {"commanding (Commander)", "target commanding (Commander)"})

    def test_costar_copies_ally_stages(self):
        session = BattleSession.create([self.mon("Kingambit"), self.mon("Dondozo"), self.mon("Flamigo", ability="Costar")],
                                       [self.mon("Incineroar")])
        session.state.sides[0].active[0].attack_stage = 2
        session.switch_in(0, 1, 0)
        self.assertEqual(session.state.sides[0].active[1].attack_stage, 2)

    def test_download_picks_the_weaker_defense(self):
        # Showdown: the foes' total Def >= total SpD raises Sp. Atk, otherwise Attack.
        session = BattleSession.create([self.mon("Kingambit"), self.mon("Porygon-Z", ability="Download")],
                                       [self.mon("Dondozo")], initial_active_count=1)
        session.switch_in(0, 0, 0)
        porygon = session.state.sides[0].active[0]
        dondozo = self.mon("Dondozo")
        expected_spa = dondozo.stat("def") >= dondozo.stat("spd")
        self.assertEqual((porygon.attack_stage, porygon.special_attack_stage), (0, 1) if expected_spa else (1, 0))

    def test_special_order_requires_entry_in_mega_form(self):
        session = BattleSession.create(
            [self.mon("Kingambit"), self.mon("Tatsugiri (Curly Form)", item="Tatsugirinite")],
            [self.mon("Dondozo")], initial_active_count=1)
        session.switch_in(0, 0, 0)
        tatsugiri = session.state.sides[0].active[0]
        self.assertEqual(tatsugiri.special_attack_stage, 0)   # Commander/Storm Drain form: no Special Order yet
        session.mega_evolve(self.engine, 0, 0)
        self.assertEqual(tatsugiri.special_attack_stage, 0)
        session.switch_in(0, 0, 0)
        session.switch_in(0, 0, 0)
        self.assertEqual(session.state.sides[0].active[0].special_attack_stage, 1)

    def test_water_compaction_and_color_change_after_damage(self):
        heatran = self.mon("Heatran", item="Heatranite")
        session = BattleSession.create([heatran], [self.mon("Blastoise")], initial_active_count=1)
        session.mega_evolve(self.engine, 0, 0)
        session.resolve_actions(self.engine, [MoveAction(1, 0, "Water Pulse", 0, 0)])
        self.assertEqual(session.state.sides[0].active[0].defense_stage, 2)
        kecleon = self.mon("Kecleon", ability="Color Change")
        session = BattleSession.create([kecleon], [self.mon("Kingambit")], initial_active_count=1)
        session.resolve_actions(self.engine, [MoveAction(1, 0, "Sucker Punch", 0, 0)])
        self.assertEqual(session.state.sides[0].active[0].pokemon.types, ("Dark",))

    def test_battle_bond_once_after_a_knockout(self):
        greninja = self.mon("Greninja (Battle Bond)")
        session = BattleSession.create([greninja], [self.mon("Pikachu"), self.mon("Pikachu")], initial_active_count=1)
        session.state.sides[1].active[0].current_hp = 1
        session.resolve_actions(self.engine, [MoveAction(0, 0, "Surf", 1, 0)])
        state = session.state.sides[0].active[0]
        self.assertEqual((state.attack_stage, state.special_attack_stage, state.speed_stage), (1, 1, 1))
        session.switch_in(1, 0, 0)
        session.state.sides[1].active[0].current_hp = 1
        session.advance_turn()
        session.resolve_actions(self.engine, [MoveAction(0, 0, "Surf", 1, 0)])
        self.assertEqual(state.attack_stage, 1)   # once per battle


if __name__ == "__main__":
    unittest.main()
