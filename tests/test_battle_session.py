"""A battle session owns identity, teams, field context, turns, and event history."""

from __future__ import annotations

import unittest

from vgc_engine.battle import BattleEngine
from vgc_engine.context import BattleContext
from vgc_engine.mechanics import MechanicsCatalog
from vgc_engine.session import BattleSession, MoveAction


class BattleSessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = BattleEngine.for_regulation("REG_M_C")

    def test_create_initializes_active_reserve_context_and_snapshot(self) -> None:
        left = [self.engine.create_pokemon(name) for name in ("Incineroar", "Blastoise", "Garganacl")]
        right = [self.engine.create_pokemon(name) for name in ("Archaludon", "Dragonite")]
        session = BattleSession.create(left, right, context=BattleContext(weather="rain"))
        snapshot = session.snapshot()
        self.assertTrue(session.session_id)
        self.assertEqual(1, session.turn)
        self.assertEqual(["Incineroar", "Blastoise"], snapshot["sides"][0]["active"])
        self.assertEqual(["Garganacl"], snapshot["sides"][0]["reserve"])
        self.assertEqual("rain", snapshot["field"]["weather"])

    def test_session_switch_updates_state_and_appends_auditable_event(self) -> None:
        left = [self.engine.create_pokemon(name) for name in ("Blastoise", "Garganacl", "Incineroar")]
        left[2].ability = "Intimidate"
        right = [self.engine.create_pokemon("Archaludon")]
        session = BattleSession.create(left, right)
        events = session.switch_in(0, 0, 0)
        self.assertEqual("switch", session.events[-1]["kind"])
        self.assertEqual("Incineroar", session.state.sides[0].active[0].pokemon.name)
        self.assertEqual(events, session.events[-1]["effects"])

    def test_advance_turn_is_explicit_and_logged(self) -> None:
        session = BattleSession.create([self.engine.create_pokemon("Blastoise")], [self.engine.create_pokemon("Archaludon")])
        self.assertEqual(2, session.advance_turn())
        self.assertEqual({"kind": "turn", "turn": 2}, session.events[-1])

    def test_session_requires_nonempty_teams_and_at_most_two_initial_actives(self) -> None:
        mon = self.engine.create_pokemon("Blastoise")
        with self.assertRaisesRegex(ValueError, "at least one"):
            BattleSession.create([], [mon])
        with self.assertRaisesRegex(ValueError, "initial_active_count"):
            BattleSession.create([mon], [mon], initial_active_count=3)

    def test_resolve_action_applies_declared_damage_and_records_it(self) -> None:
        attacker = self.engine.create_pokemon("Incineroar")
        defender = self.engine.create_pokemon("Blastoise")
        session = BattleSession.create([attacker], [defender])
        hp_before = session.state.sides[1].active[0].current_hp
        events = session.resolve_actions(self.engine, [MoveAction(0, 0, "Darkest Lariat", 1, 0)])
        self.assertEqual("move", events[0]["kind"])
        self.assertLess(session.state.sides[1].active[0].current_hp, hp_before)
        self.assertEqual(events[0], session.events[-1])

    def test_priority_then_speed_orders_declared_actions(self) -> None:
        slow = self.engine.create_pokemon("Incineroar")
        fast = self.engine.create_pokemon("Blastoise")
        session = BattleSession.create([slow], [fast])
        events = session.resolve_actions(self.engine, [
            MoveAction(0, 0, "Darkest Lariat", 1, 0),
            MoveAction(1, 0, "Hydro Pump", 0, 0),
        ])
        self.assertEqual(1, events[0]["side"])

    def test_thermal_exchange_stage_change_is_persisted_in_session_state(self) -> None:
        def run(ability, move):
            attacker = self.engine.create_pokemon("Charizard")
            defender = self.engine.create_pokemon("Baxcalibur", ability=ability)
            session = BattleSession.create([attacker], [defender])
            events = session.resolve_actions(self.engine, [MoveAction(0, 0, move, 1, 0)])
            return events[0]["damage"], session.state.sides[1].active[0].attack_stage
        damage, stage = run("Thermal Exchange", "Heat Wave")
        self.assertGreater(damage, 0)
        self.assertEqual(1, stage)
        self.assertEqual(0, run("Ice Body", "Heat Wave")[1])
        self.assertEqual(0, run("Thermal Exchange", "Air Slash")[1])

    def test_entry_weather_replaces_field_weather_and_expires_after_five_turns(self) -> None:
        pelipper = self.engine.create_pokemon("Pelipper", ability="Drizzle")
        drought = self.engine.create_pokemon("Mega Charizard Y", ability="Drought")
        session = BattleSession.create(
            [self.engine.create_pokemon("Blastoise"), pelipper, drought],
            [self.engine.create_pokemon("Archaludon")],
            context=BattleContext(weather="snow"), initial_active_count=1,
        )
        session.switch_in(0, 0, 0)
        self.assertEqual(("rain", 5), (session.context.weather, session.weather_turns_remaining))
        session.switch_in(0, 0, 0)
        self.assertEqual(("sun", 5), (session.context.weather, session.weather_turns_remaining))
        for _ in range(5):
            session.advance_turn()
        self.assertIsNone(session.context.weather)
        self.assertIsNone(session.weather_turns_remaining)

    def test_damp_rock_weather_persists_for_eight_turns_after_its_user_leaves(self) -> None:
        pelipper = self.engine.create_pokemon("Pelipper", ability="Drizzle", item="Damp Rock")
        session = BattleSession.create(
            [self.engine.create_pokemon("Blastoise"), pelipper],
            [self.engine.create_pokemon("Archaludon")], initial_active_count=1,
        )
        session.switch_in(0, 0, 0)
        self.assertEqual(("rain", 8), (session.context.weather, session.weather_turns_remaining))
        session.switch_in(0, 0, 0)
        self.assertEqual("rain", session.context.weather)
        for _ in range(7):
            session.advance_turn()
        self.assertEqual(("rain", 1), (session.context.weather, session.weather_turns_remaining))
        session.advance_turn()
        self.assertIsNone(session.context.weather)

    def test_all_entry_weather_abilities_and_matching_rocks_are_declarative(self) -> None:
        catalog = MechanicsCatalog()
        cases = (
            ("Drizzle", "Damp Rock", "rain"),
            ("Drought", "Heat Rock", "sun"),
            ("Sand Stream", "Smooth Rock", "sand"),
            ("Snow Warning", "Icy Rock", "snow"),
        )
        for ability, item, weather in cases:
            with self.subTest(ability=ability):
                self.assertEqual(
                    {"weather": weather, "duration": 8, "ability": ability},
                    catalog.resolve_entry_weather(ability, item),
                )
                self.assertEqual(5, catalog.resolve_entry_weather(ability, None)["duration"])

    def test_electro_shot_boost_is_persisted_for_the_session_attacker(self) -> None:
        attacker = self.engine.create_pokemon("Archaludon")
        defender = self.engine.create_pokemon("Blastoise")
        session = BattleSession.create([attacker], [defender], context=BattleContext(weather="rain"))
        session.resolve_actions(self.engine, [MoveAction(0, 0, "Electro Shot", 1, 0)])
        self.assertEqual(1, session.state.sides[0].active[0].special_attack_stage)


if __name__ == "__main__":
    unittest.main()
