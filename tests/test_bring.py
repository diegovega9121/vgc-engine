"""Bring and lead facts are derived from the declared regulation and engine."""

import asyncio
from dataclasses import replace
import json
import unittest

from tools import mcp_server
from vgc_engine.analysis.bring import BringMember, analyze_bring
from vgc_engine.battle import BattleEngine
from vgc_engine.context import BattleContext
from vgc_engine.regulations import RegulationRepository
from vgc_engine.speed import effective_speed
from vgc_engine.team_rules import TeamSlot, validate_team


SETS = (
    ("Incineroar", "Flare Blitz"), ("Rillaboom", "Wood Hammer"),
    ("Gardevoir", "Psychic"), ("Garchomp", "Earthquake"),
    ("Archaludon", "Flash Cannon"), ("Sneasler", "Close Combat"),
)


class BringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.for_regulation("REG_M_C")
        cls.members = []
        for name, move in SETS:
            assert move in cls.engine.legal_moves(name), (name, move)
            cls.members.append(BringMember(cls.engine.create_pokemon(name), (move,)))

    def test_regulation_defaults_and_parser_validation(self):
        reg = self.engine.regulation
        self.assertEqual((reg.team_size, reg.select_count), (6, 4))
        from pathlib import Path
        raw = json.loads((Path(__file__).resolve().parents[1] / "data/regulations/reg_m_c.json").read_text(encoding="utf-8"))
        for size, count in ((0, 1), (6, 7), (True, 1), (6, 2.5)):
            with self.subTest(size=size, count=count), self.assertRaises(ValueError):
                RegulationRepository._parse({**raw, "team_size": size, "select_count": count}, Path("sample.json"))

    def test_combinations_leads_and_select_count(self):
        result = analyze_bring(self.engine, self.members, self.members, include_leads=True)
        self.assertEqual(len(result["combinations"]), 15)
        self.assertTrue(all(len(row["leads"]) == 6 for row in result["combinations"]))
        self.assertIn("ordering", result)
        self.assertIn("assumptions", result)
        self.assertIn("limitations", result)
        three = BattleEngine(replace(self.engine.regulation, select_count=3))
        self.assertEqual(len(analyze_bring(three, self.members, self.members)["combinations"]), 20)

    def test_distinct_ko_counts_match_direct_damage(self):
        result = analyze_bring(self.engine, self.members, self.members)
        selection = result["combinations"][0]
        threat = self.members[0]
        expected = sum(self.engine.damage(member.pokemon, threat.pokemon, member.moves[0])["high"] * 2
                       >= threat.pokemon.stat("hp") for member in self.members
                       if member.pokemon.name in selection["members"])
        self.assertEqual(selection["threats"][threat.pokemon.name]["possible_2hko"], expected)

    def test_mega_conflict_and_team_size(self):
        mega_members = list(self.members)
        mega_members[2] = BringMember(self.engine.create_pokemon("Gardevoir", item="Gardevoirite"),
                                      ("Psychic",), "Mega Gardevoir")
        mega_members[3] = BringMember(self.engine.create_pokemon("Garchomp", item="Garchompite Z"),
                                      ("Earthquake",), "Mega Garchomp Z")
        result = analyze_bring(self.engine, mega_members, self.members)
        selected = next(row for row in result["combinations"] if
                        {"Gardevoir", "Garchomp"}.issubset(row["members"]))
        self.assertTrue(selected["mega_conflict"])
        self.assertEqual(len(selected["mega_candidates"]), 2)
        # A selection that cannot evolve all its Megas never outranks one that can.
        flags = [row["mega_conflict"] for row in result["combinations"]]
        self.assertEqual(flags, sorted(flags))
        smaller = BattleEngine(replace(self.engine.regulation, team_size=3, select_count=3))
        errors = validate_team(smaller, [TeamSlot(name) for name, _ in SETS[:4]])
        self.assertTrue(any("3" in error and "more than" in error for error in errors))

    def test_speed_context_and_modes_use_declared_builds(self):
        self.assertIn("Fake Out", self.engine.legal_moves("Incineroar"))
        members = list(self.members)
        members[0] = BringMember(self.engine.create_pokemon("Incineroar", ability="Intimidate"),
                                 ("Flare Blitz", "Fake Out"))
        context = BattleContext(attacker_tailwind=True, trick_room=True)
        result = analyze_bring(self.engine, members, [self.members[1]], context=context)
        selection = next(row for row in result["combinations"] if "Incineroar" in row["members"])
        foe_speed = effective_speed(self.members[1].pokemon)
        expected = sum(effective_speed(member.pokemon, tailwind=True) < foe_speed
                       for member in members if member.pokemon.name in selection["members"])
        self.assertEqual(selection["threats"]["Rillaboom"]["outspeeds"], expected)
        self.assertIn("Intimidate", selection["modes"])
        self.assertIn("Fake Out", selection["modes"])

    def test_mcp_contract(self):
        team = [{"name": name, "moves": [move]} for name, move in SETS]
        params = mcp_server.BringInput(team=team, opponents=team, include_leads=True, limit=2)
        result = json.loads(asyncio.run(mcp_server.vgc_bring4(params)))
        self.assertEqual(result["total_combinations"], 15)
        self.assertEqual(len(result["combinations"]), 2)
        self.assertEqual(len(result["combinations"][0]["leads"]), 6)


class ReverseContextTests(unittest.TestCase):
    def test_opponent_screen_does_not_protect_own_side_on_incoming_hits(self) -> None:
        from vgc_engine.analysis.bring import _reverse
        reversed_context = _reverse(BattleContext(defender_screen=True, attacker_tailwind=True))
        self.assertFalse(reversed_context.defender_screen)
        self.assertTrue(reversed_context.defender_tailwind)

    def test_mcp_accepts_opponent_tailwind(self) -> None:
        self.assertIn("opponent_tailwind", mcp_server.BringInput.model_fields)


if __name__ == "__main__":
    unittest.main()
