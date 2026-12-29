"""Stable MCP error envelope and domain error codes."""

import asyncio
from dataclasses import replace
import json
import unittest
from unittest.mock import patch

from tools import mcp_server
from vgc_engine.battle import BattleEngine
from vgc_engine.context import BattleContext
from vgc_engine.errors import (AbilityNotAvailable, ItemBanned, ItemNotFound,
                               MechanicNotAllowed, MoveBanned, MoveNotInMovepool,
                               PokemonBanned, PokemonNotFound, RegulationNotFound,
                               StateRequired, UnsupportedMechanic)
from vgc_engine.regulations import RegulationRepository


class MCPContractsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.for_regulation("REG_M_C")

    def assert_error(self, error, code):
        payload = json.loads(mcp_server._err(error))["error"]
        self.assertEqual(code, payload["code"])
        self.assertIn(str(error), payload["message"])
        self.assertIsInstance(payload["candidates"], list)

    def test_one_case_per_domain_code(self):
        engine = self.engine
        attacker = engine.create_pokemon("Incineroar")
        defender = engine.create_pokemon("Blastoise")
        actions = (
            ("pokemon_not_found", lambda: engine.resolve_species("Incineraor"), PokemonNotFound),
            ("pokemon_banned", lambda: BattleEngine(replace(engine.regulation,
                banned_pokemon=frozenset({"Incineroar"}))).create_pokemon("Incineroar"), PokemonBanned),
            ("move_not_in_movepool", lambda: engine.damage(attacker, defender, "Aura Sphere"), MoveNotInMovepool),
            ("move_banned", lambda: engine.damage(engine.create_pokemon("Archaludon"), defender,
                                                   "Mirror Coat"), MoveBanned),
            ("item_not_found", lambda: engine.create_pokemon("Incineroar", item="Imaginary Orb"), ItemNotFound),
            ("item_banned", lambda: BattleEngine(replace(engine.regulation,
                banned_items=frozenset({"Life Orb"}))).create_pokemon("Incineroar", item="Life Orb"), ItemBanned),
            ("ability_not_available", lambda: engine.create_pokemon("Incineroar", ability="Levitate"), AbilityNotAvailable),
            ("regulation_not_found", lambda: RegulationRepository().load("MISSING"), RegulationNotFound),
            ("mechanic_not_allowed", lambda: engine.damage(attacker, defender, "Flare Blitz",
                context=BattleContext(attacker_tera_type="Fire")), MechanicNotAllowed),
        )
        for code, action, exception in actions:
            with self.subTest(code=code), self.assertRaises(exception) as raised:
                action()
            self.assert_error(raised.exception, code)
        self.assert_error(UnsupportedMechanic("power unresolved"), "unsupported_mechanic")
        self.assert_error(StateRequired("state missing"), "state_required")

    def test_species_candidates_and_generic_fallbacks(self):
        with self.assertRaises(PokemonNotFound) as raised:
            self.engine.resolve_species("Incineraor")
        self.assertIn("Incineroar", json.loads(mcp_server._err(raised.exception))["error"]["candidates"])
        self.assert_error(ValueError("bad value"), "invalid_input")
        self.assert_error(RuntimeError("broken"), "internal_error")

    def test_handler_move_error_is_structured(self):
        result = json.loads(asyncio.run(mcp_server.vgc_calculate_damage(mcp_server.DamageInput(
            attacker=mcp_server.MonSpec(name="Incineroar"),
            defender=mcp_server.MonSpec(name="Blastoise"), move="Aura Sphere"))))
        self.assertEqual("move_not_in_movepool", result["error"]["code"])

    def test_team_validation_reports_skipped_item_whitelist(self):
        catalogs = {key: value for key, value in self.engine.regulation.catalogs.items() if key != "items"}
        engine = BattleEngine(replace(self.engine.regulation, catalogs=catalogs))
        with patch.object(mcp_server, "_engine", return_value=engine):
            result = json.loads(asyncio.run(mcp_server.vgc_validate_team(
                mcp_server.ValidateTeamInput(team=[{"pokemon": "Incineroar"}]))))
        self.assertTrue(result["checks_skipped"])
        self.assertIn("item whitelist validation skipped", result["checks_skipped"][0])


if __name__ == "__main__":
    unittest.main()
