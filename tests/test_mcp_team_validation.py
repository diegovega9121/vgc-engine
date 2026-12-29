"""MCP team-validation field naming and damage-error formatting."""

from __future__ import annotations

import asyncio
import json
import unittest

from pydantic import ValidationError

from tools import mcp_server


class TeamSlotInputAliasTests(unittest.TestCase):
    def test_pokemon_alias_and_name_field_both_populate_slot(self) -> None:
        self.assertEqual("Incineroar", mcp_server.TeamSlotInput(pokemon="Incineroar").name)
        self.assertEqual("Incineroar", mcp_server.TeamSlotInput(name="Incineroar").name)

    def test_json_schema_still_advertises_legacy_pokemon_field(self) -> None:
        schema = mcp_server.TeamSlotInput.model_json_schema()
        self.assertIn("pokemon", schema["properties"])
        self.assertNotIn("name", schema["properties"])

    def test_vgc_validate_team_accepts_legacy_pokemon_key(self) -> None:
        result = json.loads(asyncio.run(mcp_server.vgc_validate_team(
            mcp_server.ValidateTeamInput(team=[{"pokemon": "Incineroar"}])
        )))
        self.assertEqual("Incineroar", result["slots"][0]["pokemon"])


class StatPointLimitsAreNotCallerInputTests(unittest.TestCase):
    """66 total / 32 per stat are game rules; an agent must not be able to relax them."""

    def test_budget_and_cap_overrides_are_rejected(self) -> None:
        for field, value in (("stat_point_budget", 100), ("stat_point_cap", 252)):
            with self.assertRaises(ValidationError):
                mcp_server.ValidateTeamInput(team=[{"pokemon": "Incineroar"}], **{field: value})

    def test_over_budget_spread_is_illegal(self) -> None:
        result = json.loads(asyncio.run(mcp_server.vgc_validate_team(mcp_server.ValidateTeamInput(
            team=[{"pokemon": "Incineroar", "stat_points": {"hp": 32, "atk": 32, "def": 32}}]))))
        self.assertFalse(result["legal"])


class CalculateDamageErrorFormatTests(unittest.TestCase):
    def test_unknown_move_uses_the_shared_error_helper_format(self) -> None:
        out = asyncio.run(mcp_server.vgc_calculate_damage(mcp_server.DamageInput(
            attacker=mcp_server.MonSpec(name="Incineroar"), defender=mcp_server.MonSpec(name="Incineroar"),
            move="Not A Real Move",
        )))
        error = json.loads(out)["error"]
        self.assertEqual("move_not_in_movepool", error["code"])
        self.assertTrue(error["message"].startswith("'Not A Real Move' is not in Incineroar's movepool"))

    def test_banned_move_uses_the_shared_error_helper_format(self) -> None:
        # Regulation-banned moves are stripped from their species' movepool at
        # BattleEngine load time, so this check must run on the caller's original
        # move name (not the pool lookup result, which is always None here) to
        # report "banned" instead of a generic "not in movepool" message.
        out = asyncio.run(mcp_server.vgc_calculate_damage(mcp_server.DamageInput(
            attacker=mcp_server.MonSpec(name="Archaludon"), defender=mcp_server.MonSpec(name="Incineroar"),
            move="Mirror Coat",
        )))
        error = json.loads(out)["error"]
        self.assertEqual("move_banned", error["code"])
        self.assertTrue(error["message"].startswith("'Mirror Coat' is banned on Archaludon"))


if __name__ == "__main__":
    unittest.main()


class ValidateTeamNatureTests(unittest.TestCase):
    """A5 (huecos 2026-10-28): computed respeta la naturaleza. Fórmula Champions en CLAUDE.md:
    floor((base + 20 + points) * nature); Mega Gardevoir spe base 100 → floor(152 * 1.1) = 167."""

    def test_computed_matches_get_pokemon_with_nature(self) -> None:
        points = {"hp": 2, "spa": 32, "spe": 32}
        team = json.loads(asyncio.run(mcp_server.vgc_validate_team(mcp_server.ValidateTeamInput(
            team=[{"pokemon": "Mega Gardevoir", "nature": "Timid", "stat_points": points}]))))
        single = json.loads(asyncio.run(mcp_server.vgc_get_pokemon(mcp_server.GetPokemonInput(
            name="Mega Gardevoir", nature="Timid", stat_points=points))))
        self.assertEqual(team["slots"][0]["computed"]["spe"], 167)
        self.assertEqual(team["slots"][0]["computed"], single["computed"])


class CalculateDamageMoveStateTests(unittest.TestCase):
    """Huecos 2026-10-28 C: parámetros explícitos de estado expuestos en vgc_calculate_damage."""

    def test_last_respects_counts_fainted_allies(self) -> None:
        out = json.loads(asyncio.run(mcp_server.vgc_calculate_damage(mcp_server.DamageInput(
            attacker=mcp_server.MonSpec(name="Basculegion (Male)"), defender=mcp_server.MonSpec(name="Incineroar"),
            move="Last Respects", allies_fainted=2))))
        self.assertEqual(out["power"], 150)
        self.assertIn("lastrespects:allies_fainted", out["power_rules"])
