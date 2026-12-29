"""The regulation's legal two-turn moves share one declared charge contract."""

from __future__ import annotations

from dataclasses import replace
import unittest
import warnings

def setUpModule():
    warnings.filterwarnings("ignore", message="Legacy damage field arguments are deprecated", category=DeprecationWarning)

from tools import champcalc
from vgc_engine.battle import BattleEngine
from vgc_engine.context import BattleContext
from vgc_engine.session import BattleSession, MoveAction


class ChargeMoveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = BattleEngine.for_regulation("REG_M_C")
        cls.defender = cls.engine.create_pokemon("Gholdengo", ability="Good as Gold")

    def test_every_legal_charge_move_has_a_declared_rule(self) -> None:
        expected = {"Bounce", "Dig", "Dive", "Electro Shot", "Fly", "Meteor Beam",
                    "Phantom Force", "Sky Attack", "Solar Beam", "Solar Blade"}
        for regulation in ("REG_M_B", "REG_M_C"):
            engine = BattleEngine.for_regulation(regulation)
            legal = {name for moves in engine.moves.values() for name in moves
                     if "charge" in engine.mechanics.move_flags(name)}
            self.assertEqual(expected, legal)
            for name in legal:
                with self.subTest(regulation=regulation, move=name):
                    self.assertIsNotNone(engine.mechanics.charge_move_rule(name))
        with self.assertRaisesRegex(ValueError, "not declared"):
            self.engine.mechanics.charge_move_rule("Sky Drop")

    def test_other_legal_charge_attacks_take_two_turns_or_use_power_herb(self) -> None:
        users = {"Bounce": "Gyarados", "Dig": "Garchomp", "Dive": "Blastoise",
                 "Fly": "Charizard", "Phantom Force": "Gengar", "Sky Attack": "Pidgeot"}
        for move, species in users.items():
            with self.subTest(move=move):
                user = self.engine.create_pokemon(species)
                first = self.engine.damage(user, self.defender, move)
                released = self.engine.damage(user, self.defender, move, charge_state="charged")
                immediate = self.engine.damage(replace(user, item="Power Herb"), self.defender, move)
                self.assertTrue(first["charging"])
                self.assertEqual((0, 0), (first["low"], first["high"]))
                self.assertFalse(released["charging"])
                self.assertGreater(released["high"], 0)
                self.assertEqual((released["low"], released["high"]),
                                 (immediate["low"], immediate["high"]))
                self.assertEqual("Power Herb", immediate["consumed_item"])

    def test_solar_moves_use_effective_weather_for_charge_and_power(self) -> None:
        for move, species, base_power in (("Solar Beam", "Venusaur", 120),
                                          ("Solar Blade", "Vileplume", 125)):
            user = self.engine.create_pokemon(species)
            normal = self.engine.damage(user, self.defender, move, charge_state="charged")
            self.assertEqual(base_power, normal["power"])
            sunny = self.engine.damage(user, self.defender, move, context=BattleContext(weather="sun"))
            self.assertFalse(sunny["charging"])
            self.assertIn("solar_move_charge:skip_charge:sun", sunny["weather_rules"])
            for weather in ("rain", "primordialsea", "sand", "snow"):
                with self.subTest(move=move, weather=weather):
                    first = self.engine.damage(user, self.defender, move,
                                               context=BattleContext(weather=weather))
                    released = self.engine.damage(user, self.defender, move, charge_state="charged",
                                                  context=BattleContext(weather=weather))
                    self.assertTrue(first["charging"])
                    self.assertEqual(base_power // 2, released["power"])
                    self.assertIn(f"solar_move_charge:power:{weather}:0.5", released["weather_rules"])
            umbrella = replace(user, item="Utility Umbrella")
            self.assertTrue(self.engine.damage(umbrella, self.defender, move,
                                               context=BattleContext(weather="sun"))["charging"])
            covered = self.engine.damage(umbrella, self.defender, move, charge_state="charged",
                                         context=BattleContext(weather="rain"))
            self.assertEqual(base_power, covered["power"])
            suppressed = self.engine.damage(user, self.defender, move, charge_state="charged",
                                            context=BattleContext(weather="rain", field_abilities=("Cloud Nine",)))
            self.assertEqual(base_power, suppressed["power"])

    def test_charge_boost_is_applied_once(self) -> None:
        user = self.engine.create_pokemon("Clefable")
        first = self.engine.damage(user, self.defender, "Meteor Beam")
        released = self.engine.damage(user, self.defender, "Meteor Beam",
                                      charge_state="charged", attack_boost=1)
        immediate = self.engine.damage(replace(user, item="Power Herb"), self.defender,
                                       "Meteor Beam")
        self.assertEqual({"spa": 1}, first["charge_boost"])
        self.assertEqual({}, released["charge_boost"])
        self.assertEqual((released["low"], released["high"]),
                         (immediate["low"], immediate["high"]))

    def test_session_releases_remaining_charge_attacks(self) -> None:
        users = {"Bounce": "Gyarados", "Meteor Beam": "Clefable",
                 "Sky Attack": "Pidgeot", "Solar Beam": "Venusaur",
                 "Solar Blade": "Vileplume"}
        for move, species in users.items():
            with self.subTest(move=move):
                user = self.engine.create_pokemon(species)
                session = BattleSession.create([user], [self.defender], initial_active_count=1)
                first = session.resolve_actions(self.engine, [MoveAction(0, 0, move, 1, 0)])[0]
                self.assertTrue(first["charging"])
                session.advance_turn()
                second = session.resolve_actions(self.engine, [])[0]
                self.assertTrue(second["charge_released"])
                self.assertGreater(second["damage"], 0)
                self.assertIsNone(session.state.sides[0].active[0].charge_move)
                if move == "Meteor Beam":
                    self.assertEqual(1, session.state.sides[0].active[0].special_attack_stage)

    def test_champcalc_warns_for_any_charging_move(self) -> None:
        user = self.engine.create_pokemon("Garchomp")
        result = champcalc.dmg(user, self.defender, "Dig")
        self.assertTrue(result["charging"])
        self.assertIn("Dig", result["charge_warning"])

    def test_dig_blocks_ordinary_moves_but_earthquake_hits_for_double(self) -> None:
        digger = self.engine.create_pokemon("Garchomp")
        pikachu = self.engine.create_pokemon("Pikachu")
        session = BattleSession.create([digger], [pikachu], initial_active_count=1)
        events = session.resolve_actions(self.engine, [MoveAction(0, 0, "Dig", 1, 0),
                                                       MoveAction(1, 0, "Thunderbolt", 0, 0)])
        self.assertTrue(events[0]["charging"])
        self.assertEqual("target semi-invulnerable", events[1]["skipped"])
        self.assertEqual("dig_charge:invulnerable:underground", events[1]["target_charge_rule"])

        session = BattleSession.create([digger], [digger], initial_active_count=1)
        events = session.resolve_actions(self.engine, [MoveAction(0, 0, "Dig", 1, 0),
                                                       MoveAction(1, 0, "Earthquake", 0, 0)])
        expected = self.engine.damage(digger, digger, "Earthquake", targets_alive=1,
                                      base_power_multiplier=2)["low"]
        self.assertEqual(min(digger.stat("hp"), expected), events[1]["damage"])
        self.assertEqual(2.0, events[1]["target_charge_multiplier"])
        doubled = self.engine.damage(digger, digger, "Earthquake", base_power_multiplier=2)
        self.assertEqual(200, doubled["power"])
        self.assertIn("base_power_multiplier:2", doubled["power_rules"])

    def test_air_and_underwater_exceptions_and_no_guard(self) -> None:
        charizard = self.engine.create_pokemon("Charizard")
        pelipper = self.engine.create_pokemon("Pelipper")
        session = BattleSession.create([charizard], [pelipper], initial_active_count=1)
        events = session.resolve_actions(self.engine, [MoveAction(0, 0, "Fly", 1, 0),
                                                       MoveAction(1, 0, "Hurricane", 0, 0)])
        self.assertGreater(events[1]["damage"], 0)
        self.assertEqual(1.0, events[1]["target_charge_multiplier"])

        blastoise = self.engine.create_pokemon("Blastoise")
        session = BattleSession.create([blastoise], [blastoise], initial_active_count=1)
        events = session.resolve_actions(self.engine, [MoveAction(0, 0, "Dive", 1, 0),
                                                       MoveAction(1, 0, "Surf", 0, 0)])
        self.assertEqual(2.0, events[1]["target_charge_multiplier"])

        no_guard = replace(pelipper, ability="No Guard")
        session = BattleSession.create([charizard], [no_guard], initial_active_count=1)
        events = session.resolve_actions(self.engine, [MoveAction(0, 0, "Fly", 1, 0),
                                                       MoveAction(1, 0, "Hurricane", 0, 0)])
        self.assertEqual("No Guard:charge_invulnerability", events[1]["target_charge_rule"])

    def test_phantom_force_releases_through_protect(self) -> None:
        gengar = self.engine.create_pokemon("Gengar")
        session = BattleSession.create([gengar], [self.defender], initial_active_count=1)
        first = session.resolve_actions(self.engine, [MoveAction(0, 0, "Phantom Force", 1, 0)])[0]
        self.assertTrue(first["charging"])
        session.advance_turn()
        events = session.resolve_actions(self.engine, [MoveAction(1, 0, "Protect", 1, 0)])
        released = next(event for event in events if event["move"] == "Phantom Force")
        self.assertTrue(released["broke_protect"])
        self.assertGreater(released["damage"], 0)
        self.assertIn("breaks_protect", released["charge_rules"])
        self.assertIsNone(session.state.sides[0].active[0].charge_move)

    def test_smack_down_interrupts_air_charge_even_on_release_turn(self) -> None:
        charizard = self.engine.create_pokemon("Charizard")
        blastoise = self.engine.create_pokemon("Blastoise")
        session = BattleSession.create([charizard], [blastoise], initial_active_count=1)
        session.resolve_actions(self.engine, [MoveAction(0, 0, "Fly", 1, 0)])
        session.advance_turn()
        session.state.sides[1].active[0].speed_stage = 6
        events = session.resolve_actions(self.engine, [MoveAction(1, 0, "Smack Down", 0, 0)])
        self.assertEqual("Fly", events[0]["interrupted_charge"])
        self.assertEqual("charge interrupted", events[1]["skipped"])
        self.assertIsNone(session.state.sides[0].active[0].charge_move)


if __name__ == "__main__":
    unittest.main()
