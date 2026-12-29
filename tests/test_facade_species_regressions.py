"""Regression checks for public calculator and Showdown-name entry points."""

import json
from pathlib import Path
import asyncio
import unittest
import warnings

def setUpModule():
    warnings.filterwarnings("ignore", message="Legacy damage field arguments are deprecated", category=DeprecationWarning)

from tools.champcalc import ENGINE, Mon, dmg
from tools import mcp_server
from tools.scrape_victory_road_teams import resolve_team_names as resolve_victory_names
from vgc_engine.battle import BattleEngine
from vgc_engine.context import BattleContext
from vgc_engine.replay_state import BattleState
from vgc_engine.team_rules import TeamSlot, validate_team


ROOT = Path(__file__).resolve().parents[1]


class FacadeAndSpeciesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.for_regulation("REG_M_C")

    def test_facade_automatic_spread_and_expanding_force(self):
        attacker = Mon("Mega Gardevoir", sp={"spa": 32}, nat={"spe": 1.1, "atk": 0.9})
        defender = Mon("Mega Garchomp Z")
        for move, kwargs in (("Hyper Voice", {}), ("Expanding Force", {"terrain": "psychic"})):
            with self.subTest(move=move):
                result = dmg(attacker, defender, move, **kwargs)
                expected = ENGINE.damage(attacker, defender, move, **kwargs)
                self.assertEqual(expected["high"], result["high"])
                self.assertEqual(expected["effective_power"], result["effective_power"])
                self.assertTrue(result["spread"])
                if move == "Hyper Voice":
                    self.assertEqual(224, result["high"])   # @smogon/calc@eb9c8c1: 188-224
                else:
                    self.assertEqual(117, result["effective_power"])

    def test_facade_automatic_grounding_and_context(self):
        attacker = Mon("Mega Metagross")
        defender = Mon("Mega Garchomp Z")
        self.assertEqual(0, dmg(attacker, defender, "Earthquake")["high"])
        context = BattleContext(terrain="psychic")
        self.assertEqual(
            ENGINE.damage(attacker, defender, "Earthquake", context=context)["high"],
            dmg(attacker, defender, "Earthquake", context=context)["high"],
        )
        self.assertEqual(
            ENGINE.damage(attacker, defender, "Earthquake", defender_grounded=True)["high"],
            dmg(attacker, defender, "Earthquake", defender_grounded=True)["high"],
        )

    def test_facade_forwards_targets_helping_hand_and_separate_stages(self):
        attacker = Mon("Mega Gardevoir", sp={"spa": 32})
        defender = Mon("Mega Garchomp Z")
        kwargs = {"targets_alive": 1, "helping_hand": True, "spd_stage": 1, "def_stage": 0}
        result = dmg(attacker, defender, "Expanding Force", terrain="psychic", **kwargs)
        expected = ENGINE.damage(
            attacker, defender, "Expanding Force", targets_alive=1, helping_hand=True,
            context=BattleContext(terrain="psychic", defender_special_defense_stage=1),
        )
        self.assertEqual(expected["high"], result["high"])
        self.assertFalse(result["spread"])
        self.assertIn("helping_hand", result["support_damage_rules"])

    def test_facade_keeps_physical_and_special_stages_separate(self):
        physical_attacker = Mon("Mega Metagross")
        physical_defender = Mon("Garchomp")
        physical = dmg(physical_attacker, physical_defender, "Earthquake", atk_stage=1, def_stage=1)
        expected_physical = ENGINE.damage(
            physical_attacker, physical_defender, "Earthquake",
            context=BattleContext(attacker_attack_stage=1, defender_defense_stage=1),
        )
        self.assertEqual(expected_physical["high"], physical["high"])
        special_attacker = Mon("Mega Gardevoir")
        special = dmg(special_attacker, physical_defender, "Moonblast", spa_stage=1, spd_stage=1)
        expected_special = ENGINE.damage(
            special_attacker, physical_defender, "Moonblast",
            context=BattleContext(attacker_special_attack_stage=1, defender_special_defense_stage=1),
        )
        self.assertEqual(expected_special["high"], special["high"])

    def test_unspecified_ability_is_neutral_and_traced(self):
        sylveon = self.engine.create_pokemon("Sylveon")
        defender = self.engine.create_pokemon("Garchomp")
        self.assertIsNone(sylveon.ability)
        result = self.engine.damage(sylveon, defender, "Hyper Voice")
        self.assertEqual("Normal", result["move_type"])
        self.assertEqual("unspecified", result["ability_source"])
        self.assertEqual("Pixilate", self.engine.create_pokemon("Mega Gardevoir").ability)
        explicit = self.engine.create_pokemon("Sylveon", ability="Pixilate")
        self.assertEqual("Fairy", self.engine.damage(explicit, defender, "Hyper Voice")["move_type"])

    def test_all_published_team_species_resolve(self):
        published = json.loads((ROOT / "tests/fixtures/external_species_labels.json").read_text(encoding="utf-8"))
        for label in published["labels"]:
            with self.subTest(label=label):
                self.assertIn(self.engine.resolve_species(label), self.engine.pokemon)
        for label, gender in published["with_gender"]:
            with self.subTest(label=label, gender=gender):
                self.assertIn(self.engine.resolve_species(label, gender=gender or None), self.engine.pokemon)

    def test_team_validation_and_mcp_use_shared_resolver(self):
        self.assertEqual([], validate_team(self.engine, [TeamSlot("Indeedee-F")]))
        self.assertEqual("Female Indeedee", mcp_server.MonSpec(name="Indeedee-F").build(self.engine).name)
        payload = json.loads(asyncio.run(mcp_server.vgc_calculate_damage(mcp_server.DamageInput(
            attacker=mcp_server.MonSpec(name="Sylveon"),
            defender=mcp_server.MonSpec(name="Garchomp"), move="Hyper Voice",
        ))))
        self.assertEqual("unspecified", payload["ability_source"])
        self.assertTrue(payload["warnings"])
        turn = json.loads(asyncio.run(mcp_server.vgc_turn_order(mcp_server.TurnOrderInput(
            attacker=mcp_server.MonSpec(name="Sylveon"),
            defender=mcp_server.MonSpec(name="Garchomp"),
        ))))
        self.assertTrue(turn["warnings"])

    def test_replay_state_can_resolve_showdown_species(self):
        state = BattleState.from_log(
            "|switch|p1a: Rose|Indeedee-F, L50, F|100/100\n"
            "|-mega|p1a: Rose|Meowstic-F-Mega|Meowsticite",
            engine=self.engine,
        )
        self.assertEqual("Mega Meowstic (Female)", state.active["p1a"].species)

    def test_scrapers_use_shared_species_resolution(self):
        victory = {"team_pokemon": ["Dragonite Mega"], "paste_details": {
            "teams": [{"species": "Floette-Eternal", "gender": "F"}]}}
        resolve_victory_names(victory, self.engine)
        self.assertEqual(["Mega Dragonite"], victory["resolved_pokemon"])
        self.assertEqual("Eternal Floette", victory["paste_details"]["teams"][0]["resolved_species"])


if __name__ == "__main__":
    unittest.main()
