"""Regression cases for the requested terrain, damage, item and public API changes."""

import asyncio
import json
import unittest
import warnings

def setUpModule():
    warnings.filterwarnings("ignore", message="Legacy damage field arguments are deprecated", category=DeprecationWarning)

from vgc_engine.battle import BattleEngine
from vgc_engine.context import BattleContext
from vgc_engine.session import BattleSession, MoveAction
from vgc_engine.speed import effective_speed
from vgc_engine.team_rules import TeamSlot, validate_team
from tools import mcp_server


class RequestedFeatureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.for_regulation("REG_M_C")

    def test_expanding_force_power_and_spread_follow_live_target_count(self):
        user = self.engine.create_pokemon("Mega Gardevoir", stat_points={"spa": 32},
                                          nature={"spe": 1.1, "atk": 0.9})
        foe = self.engine.create_pokemon("Blastoise")
        two = self.engine.damage(user, foe, "Expanding Force", terrain="psychic", targets_alive=2)
        one = self.engine.damage(user, foe, "Expanding Force", terrain="psychic", targets_alive=1)
        self.assertEqual((117, 156), (two["effective_power"], one["effective_power"]))
        self.assertEqual(("allAdjacentFoes", True), (two["target"], two["spread"]))
        self.assertFalse(one["spread"])
        self.assertIn("expanding_force_terrain", one["terrain_move_rules"])
        levitate = self.engine.create_pokemon("Mega Delphox")
        no_boost = self.engine.damage(levitate, foe, "Expanding Force", terrain="psychic", targets_alive=2)
        self.assertFalse(no_boost["spread"])
        self.assertEqual((), no_boost["terrain_move_rules"])

    def test_spread_target_metadata_and_explicit_override(self):
        user = self.engine.create_pokemon("Mega Charizard Y")
        foe = self.engine.create_pokemon("Blastoise")
        automatic = self.engine.damage(user, foe, "Heat Wave", targets_alive=2)
        single = self.engine.damage(user, foe, "Heat Wave", targets_alive=1)
        override = self.engine.damage(user, foe, "Heat Wave", targets_alive=2, spread=False)
        self.assertTrue(automatic["spread"])
        self.assertFalse(single["spread"])
        self.assertFalse(override["spread"])
        self.assertEqual(single["high"], override["high"])

    def test_psychic_seed_only_raises_special_defense(self):
        seeded = self.engine.create_pokemon("Sneasler", item="Psychic Seed", ability="Unburden")
        attacker = self.engine.create_pokemon("Incineroar")
        session = BattleSession.create([seeded], [attacker], context=BattleContext(terrain="psychic"))
        target = session.state.sides[0].active[0]
        self.assertEqual((0, 1), (target.defense_stage, target.special_defense_stage))
        self.assertTrue(target.item_consumed)
        plain = self.engine.damage(attacker, self.engine.create_pokemon("Sneasler"), "Darkest Lariat")
        physical = self.engine.damage(attacker, target.pokemon, "Darkest Lariat",
                                      context=BattleContext(defender_special_defense_stage=1))
        self.assertEqual(plain["high"], physical["high"])
        stamina = self.engine.create_pokemon("Archaludon", ability="Stamina")
        special_hit = self.engine.damage(self.engine.create_pokemon("Blastoise"), stamina, "Hydro Pump",
                                         context=BattleContext(defender_special_defense_stage=1))
        self.assertEqual(1, special_hit["defender_defense_stage_after"])
        self.assertEqual(1, special_hit["defender_special_defense_stage_after"])

    def test_helping_hand_is_explicit_and_traced(self):
        user = self.engine.create_pokemon("Archaludon")
        foe = self.engine.create_pokemon("Blastoise")
        plain = self.engine.damage(user, foe, "Dragon Pulse")
        helped = self.engine.damage(user, foe, "Dragon Pulse", helping_hand=True)
        self.assertGreater(helped["high"], plain["high"])
        self.assertEqual(("helping_hand",), helped["support_damage_rules"])

    def test_resist_berry_is_consumed_after_first_super_effective_hit(self):
        user = self.engine.create_pokemon("Incineroar")
        foe = self.engine.create_pokemon("Gholdengo", item="Colbur Berry")
        session = BattleSession.create([user], [foe])
        first = session.resolve_actions(self.engine, [MoveAction(0, 0, "Darkest Lariat", 1, 0)])[0]
        self.assertEqual("Colbur Berry", first["consumed_item"])
        self.assertIsNone(session.state.sides[1].active[0].pokemon.item)
        if session.state.sides[1].active[0].current_hp:
            second = session.resolve_actions(self.engine, [MoveAction(0, 0, "Darkest Lariat", 1, 0)])[0]
            self.assertGreater(second["damage"], first["damage"])

    def test_requested_resist_berry_types_consume_once(self):
        cases = (
            ("Chople Berry", "Archaludon", "Kingambit", "Aura Sphere"),
            ("Occa Berry", "Mega Charizard Y", "Metagross", "Heat Wave"),
            ("Passho Berry", "Blastoise", "Incineroar", "Hydro Pump"),
        )
        for item, attacker, defender, move in cases:
            with self.subTest(item=item):
                session = BattleSession.create(
                    [self.engine.create_pokemon(attacker)],
                    [self.engine.create_pokemon(defender, item=item)],
                )
                event = session.resolve_actions(self.engine, [MoveAction(0, 0, move, 1, 0)])[0]
                self.assertEqual(item, event["consumed_item"])
                self.assertIsNone(session.state.sides[1].active[0].pokemon.item)

    def test_sitrus_berry_heals_once(self):
        user = self.engine.create_pokemon("Incineroar")
        foe = self.engine.create_pokemon("Blastoise", item="Sitrus Berry")
        session = BattleSession.create([user], [foe])
        target = session.state.sides[1].active[0]
        target.current_hp = target.pokemon.stat("hp") // 2 + 1
        result = session.resolve_actions(self.engine, [MoveAction(0, 0, "Darkest Lariat", 1, 0)])[0]
        self.assertEqual("Sitrus Berry", result["consumed_item"])
        self.assertIsNone(target.pokemon.item)

    def test_air_balloon_pops_on_damage_and_grounding_updates(self):
        attacker = self.engine.create_pokemon("Incineroar")
        defender = self.engine.create_pokemon("Blastoise", item="Air Balloon")
        session = BattleSession.create([attacker], [defender])
        self.assertFalse(self.engine.mechanics.is_grounded(defender))
        result = session.resolve_actions(self.engine, [MoveAction(0, 0, "Darkest Lariat", 1, 0)])[0]
        self.assertEqual("Air Balloon", result["consumed_item"])
        self.assertTrue(self.engine.mechanics.is_grounded(defender))

    def test_white_herb_and_icy_wind_update_unburden_speed(self):
        sneasler = self.engine.create_pokemon("Sneasler", item="White Herb", ability="Unburden")
        pelipper = self.engine.create_pokemon("Pelipper")
        session = BattleSession.create([pelipper], [sneasler])
        target = session.state.sides[1].active[0]
        original = effective_speed(target.pokemon)
        result = session.resolve_actions(self.engine, [MoveAction(0, 0, "Icy Wind", 1, 0)])[0]
        self.assertGreater(result["damage"], 0)
        self.assertEqual(0, target.speed_stage)
        self.assertTrue(target.item_consumed)
        self.assertEqual(original * 2, effective_speed(target.pokemon, item_consumed=target.item_consumed))

    def test_focus_sash_consumption_activates_unburden(self):
        attacker = self.engine.create_pokemon("Mega Garchomp Z", stat_points={"atk": 32},
                                              nature={"atk": 1.1})
        sneasler = self.engine.create_pokemon("Sneasler", item="Focus Sash", ability="Unburden")
        session = BattleSession.create([attacker], [sneasler])
        target = session.state.sides[1].active[0]
        original_speed = effective_speed(target.pokemon)
        result = session.resolve_actions(self.engine, [MoveAction(0, 0, "Earthquake", 1, 0)])[0]
        self.assertEqual(1, result["target_hp"])
        self.assertEqual("Focus Sash", result["consumed_item"])
        self.assertEqual(original_speed * 2, effective_speed(target.pokemon, item_consumed=target.item_consumed))

    def test_base_ability_is_valid_on_mega_slot_and_resolves_on_evolution(self):
        pokemon = self.engine.create_pokemon("Mega Gardevoir", item="Gardevoirite", ability="Trace")
        self.assertEqual("Trace", pokemon.ability)
        self.assertEqual([], validate_team(self.engine, [TeamSlot("Mega Gardevoir", "Gardevoirite", "Trace")]))
        evolved = self.engine.mega_evolve(pokemon)
        self.assertEqual("Pixilate", evolved.ability)
        base = self.engine.create_pokemon("Gardevoir", item="Gardevoirite", ability="Trace")
        self.assertEqual("Mega Gardevoir", self.engine.mega_evolve(base).name)
        session = BattleSession.create([pokemon], [self.engine.create_pokemon("Blastoise")])
        self.assertEqual("Pixilate", session.mega_evolve(self.engine, 0, 0)["ability"])

    def test_legal_moves_public_api(self):
        pool = self.engine.legal_moves("Mega Gardevoir")
        self.assertIn("Expanding Force", pool)
        self.assertNotIn("Exploding Force", pool)

    def test_mcp_exposes_legal_moves_and_damage_traces(self):
        moves = json.loads(asyncio.run(mcp_server.vgc_get_movepool(
            mcp_server.MovepoolInput(name="Mega Gardevoir"))))
        self.assertIn("Expanding Force", {row["move"] for row in moves["moves"]})
        result = json.loads(asyncio.run(mcp_server.vgc_calculate_damage(mcp_server.DamageInput(
            attacker=mcp_server.MonSpec(name="Mega Gardevoir"),
            defender=mcp_server.MonSpec(name="Blastoise"),
            move="Expanding Force", terrain="psychic", targets_alive=1,
            helping_hand=True,
        ))))
        self.assertEqual(156, result["effective_power"])
        self.assertEqual(["expanding_force_terrain"], result["terrain_move_rules"])
        self.assertEqual(["helping_hand"], result["support_damage_rules"])
        self.assertEqual(100, result["accuracy"])


if __name__ == "__main__":
    unittest.main()
