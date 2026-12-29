"""Regression cases for declarative field and stat-drop rules."""

import asyncio
import json
import unittest

from vgc_engine import BattleEngine, effectiveness
from vgc_engine.context import BattleContext
from vgc_engine.builds import nature_modifiers
from vgc_engine.session import BattleSession, MoveAction
from vgc_engine.turn_state import DoublesState, SideState
from tools.mcp_server import TypeEffectivenessInput, vgc_type_effectiveness


class PendingCorrectionsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.for_regulation("REG_M_C")

    def test_sand_and_snow_defensive_stats_are_traced(self):
        engine = self.engine
        gardevoir = engine.create_pokemon("Mega Gardevoir", ability="Pixilate",
                                          nature=nature_modifiers("Timid"),
                                          stat_points={"hp": 2, "spa": 32, "spe": 32})
        tyranitar = engine.create_pokemon("Mega Tyranitar", ability="Sand Stream",
                                          nature=nature_modifiers("Adamant"),
                                          stat_points={"hp": 17, "atk": 17, "spe": 32})
        clear = engine.damage(gardevoir, tyranitar, "Hyper Voice")
        sand = engine.damage(gardevoir, tyranitar, "Hyper Voice",
                             context=BattleContext(weather="sand"))
        self.assertLess(sand["high"], clear["high"] * 0.75)
        self.assertTrue(45 <= sand["pct_low"] <= 60, sand["pct_low"])
        self.assertTrue(50 <= sand["pct_high"] <= 65, sand["pct_high"])
        self.assertIn("sand_rock_special_defense", sand["weather_rules"])
        metagross = engine.create_pokemon("Mega Metagross")
        physical = engine.damage(metagross, tyranitar, "Meteor Mash", spread=False)
        physical_sand = engine.damage(metagross, tyranitar, "Meteor Mash", spread=False,
                                      context=BattleContext(weather="sand"))
        self.assertEqual((physical["low"], physical["high"]),
                         (physical_sand["low"], physical_sand["high"]))
        ice = engine.create_pokemon("Glaceon", ability="Ice Body")
        fire = engine.create_pokemon("Incineroar")
        normal = engine.damage(fire, ice, "Flare Blitz", spread=False)
        snow = engine.damage(fire, ice, "Flare Blitz", spread=False,
                             context=BattleContext(weather="snow"))
        self.assertLess(snow["high"], normal["high"] * 0.75)
        self.assertIn("snow_ice_defense", snow["weather_rules"])
        special = engine.damage(fire, ice, "Dark Pulse", spread=False)
        special_snow = engine.damage(fire, ice, "Dark Pulse", spread=False,
                                     context=BattleContext(weather="snow"))
        self.assertEqual((special["low"], special["high"]),
                         (special_snow["low"], special_snow["high"]))

    def test_rising_voltage_and_misty_explosion(self):
        engine = self.engine
        user_name = next(name for name, pool in engine.moves.items()
                         if name in engine.pokemon and "Rising Voltage" in pool)
        user = engine.create_pokemon(user_name)
        grounded = engine.create_pokemon("Blastoise")
        flying = engine.create_pokemon("Pelipper")
        field = BattleContext(terrain="electric")
        result = engine.damage(user, grounded, "Rising Voltage", spread=False, context=field)
        self.assertEqual((result["power"], result["effective_power"]), (140, 182))
        self.assertIn("rising_voltage_grounded_target", result["terrain_move_rules"])
        self.assertEqual(engine.damage(user, flying, "Rising Voltage", spread=False,
                                       context=field)["power"], 70)
        levitate = engine.create_pokemon("Wash Rotom", ability="Levitate")
        self.assertEqual(engine.damage(user, levitate, "Rising Voltage", spread=False,
                                       context=field)["power"], 70)
        self.assertEqual(engine.damage(user, grounded, "Rising Voltage", spread=False)["power"], 70)
        misty_name = next(name for name, pool in engine.moves.items()
                          if name in engine.pokemon and "Misty Explosion" in pool)
        misty = engine.damage(engine.create_pokemon(misty_name), grounded, "Misty Explosion",
                              spread=False, context=BattleContext(terrain="misty"))
        self.assertEqual(misty["power"], 150)
        self.assertIn("misty_explosion_grounded_user", misty["terrain_move_rules"])

    def test_intimidate_and_reactive_abilities(self):
        engine = self.engine
        source = engine.create_pokemon("Incineroar", ability="Intimidate")
        cases = (("Kingambit", "Defiant", (1, 0)),
                 ("Milotic", "Competitive", (-1, 2)),
                 ("Corviknight", "Mirror Armor", (0, 0)),
                 ("Indeedee", "Inner Focus", (0, 0)),
                 ("Slowbro", "Own Tempo", (0, 0)),
                 ("Mamoswine", "Oblivious", (0, 0)),
                 ("Kangaskhan", "Scrappy", (0, 0)),
                 ("Mabosstiff", "Guard Dog", (1, 0)))
        for species, ability, expected in cases:
            with self.subTest(species=species):
                target = engine.create_pokemon(species, ability=ability)
                state = DoublesState((SideState(active=[source]), SideState(active=[target])))
                events = state.apply_switch_in_ability(0, 0)
                actual = state.sides[1].active[0]
                self.assertEqual((actual.attack_stage, actual.special_attack_stage), expected)
                self.assertEqual(state.sides[0].active[0].attack_stage,
                                 -1 if ability == "Mirror Armor" else 0)
                if ability in {"Defiant", "Competitive", "Mirror Armor", "Guard Dog"}:
                    self.assertTrue(any(event[0] == ability for event in events))

    def test_opponent_and_self_stat_drops_use_same_resolution(self):
        engine = self.engine
        milotic = engine.create_pokemon("Milotic", ability="Competitive")
        icy_user_name = next(name for name, pool in engine.moves.items()
                             if name in engine.pokemon and "Icy Wind" in pool)
        session = BattleSession.create([engine.create_pokemon(icy_user_name)], [milotic])
        event = session.resolve_actions(engine, [MoveAction(0, 0, "Icy Wind", 1, 0)])[0]
        target = session.state.sides[1].active[0]
        self.assertEqual((target.speed_stage, target.special_attack_stage), (-1, 2))
        self.assertIn(("Competitive", "Milotic", 2), event["stage_events"])
        own = DoublesState((SideState(active=[engine.create_pokemon("Milotic", ability="Competitive")]),
                            SideState(active=[])))
        milotic_state = own.sides[0].active[0]
        own_events = own.apply_stat_drop(milotic_state, "spa", 2, 0, target_side=0,
                                         source_state=milotic_state, cause="Draco Meteor")
        self.assertEqual(milotic_state.special_attack_stage, -2)
        self.assertFalse(any(event[0] == "Competitive" for event in own_events))
        parting = BattleSession.create([engine.create_pokemon("Incineroar")],
                                       [engine.create_pokemon("Milotic", ability="Competitive")])
        parting_event = parting.resolve_actions(engine, [MoveAction(0, 0, "Parting Shot", 1, 0)])[0]
        self.assertFalse(parting_event["pivot_pending"])
        self.assertEqual(parting.state.sides[1].active[0].special_attack_stage, 3)

    def test_parting_shot_pivots_to_declared_reserve_and_preserves_hp(self):
        engine = self.engine
        session = BattleSession.create(
            [engine.create_pokemon("Incineroar"), engine.create_pokemon("Pelipper")],
            [engine.create_pokemon("Milotic", ability="Competitive")], initial_active_count=1)
        source = session.state.sides[0].active[0]
        source.current_hp -= 20
        event = session.resolve_actions(engine, [MoveAction(0, 0, "Parting Shot", 1, 0,
                                                            pivot_reserve_index=0)])[0]
        self.assertTrue(event["pivot_resolved"])
        self.assertIn("parting_shot_pivot", event["action_rules"])
        self.assertEqual(session.state.sides[0].active[0].name, "Pelipper")
        self.assertEqual(session.state.sides[1].active[0].special_attack_stage, 3)
        session.switch_in(0, 0, 0)
        self.assertEqual(session.state.sides[0].active[0].name, "Incineroar")
        self.assertEqual(session.state.sides[0].active[0].current_hp,
                         source.pokemon.stat("hp") - 20)

    def test_misty_explosion_self_faints_and_damp_blocks(self):
        engine = self.engine
        user_name = next(name for name, pool in engine.moves.items()
                         if name in engine.pokemon and "Misty Explosion" in pool)
        user = engine.create_pokemon(user_name)
        target = engine.create_pokemon("Blastoise")
        session = BattleSession.create([user], [target])
        event = session.resolve_actions(engine, [MoveAction(0, 0, "Misty Explosion", 1, 0)])[0]
        self.assertTrue(event["self_fainted"])
        self.assertEqual(session.state.sides[0].active[0].current_hp, 0)
        self.assertIn("misty_explosion_self_faint", event["action_rules"])
        no_target = BattleSession.create([user], [target])
        no_target.state.sides[1].active[0].current_hp = 0
        event = no_target.resolve_actions(engine, [MoveAction(0, 0, "Misty Explosion", 1, 0)])[0]
        self.assertTrue(event["self_fainted"])
        damp_target = engine.create_pokemon("Blastoise")
        damp_target.ability = "Damp"  # Isolate the field rule even if the regulation has no Damp user.
        damp = BattleSession.create([user], [damp_target])
        event = damp.resolve_actions(engine, [MoveAction(0, 0, "Misty Explosion", 1, 0)])[0]
        self.assertEqual(event["skipped"], "Damp")
        self.assertFalse(damp.state.sides[0].active[0].fainted)

    def test_public_type_effectiveness_and_mcp(self):
        engine = self.engine
        self.assertEqual(effectiveness("Fairy", ("Fire", "Dark")), 1)
        for species, value in (("Incineroar", 1), ("Kingambit", 1),
                               ("Gholdengo", 0.5), ("Hisuian Arcanine", 0.5)):
            self.assertEqual(engine.type_effectiveness("Fairy", species), value)
        self.assertEqual(engine.type_effectiveness("Ground", "Mega Garchomp Z", "Levitate"), 0)
        output = asyncio.run(vgc_type_effectiveness(TypeEffectivenessInput(
            species="Mega Garchomp Z", move_type="Ground", ability="Levitate")))
        self.assertEqual(json.loads(output)["effectiveness"], 0)


if __name__ == "__main__":
    unittest.main()
