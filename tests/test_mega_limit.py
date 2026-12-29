"""Mega candidates are a team choice; Mega Evolution is limited per battle."""

from __future__ import annotations

from dataclasses import replace
import unittest

from vgc_engine.battle import BattleEngine
from vgc_engine.session import BattleSession
from vgc_engine.team_rules import TeamSlot, validate_team


class MegaLimitTests(unittest.TestCase):
    def test_mega_floette_form_is_resolved_from_its_stone(self) -> None:
        engine = BattleEngine.for_regulation("REG_M_C")
        floette = engine.create_pokemon("Eternal Floette", item="Floettite", ability="Flower Veil")
        mega = engine.mega_evolve(floette)
        self.assertEqual("Mega Floette (Eternal Flower)", mega.name)
        self.assertEqual("Fairy Aura", mega.ability)

    def test_current_regulation_allows_multiple_mega_candidates_on_team(self) -> None:
        engine = BattleEngine.for_regulation("REG_M_C")
        self.assertEqual(1, engine.regulation.max_mega_count)
        self.assertEqual(
            [],
            validate_team(engine, [
                TeamSlot("Gardevoir", "Gardevoirite", "Trace", mega=True),
                TeamSlot("Metagross", "Metagrossite", "Clear Body", mega=True),
            ]),
        )

    def test_three_mega_candidates_do_not_consume_battle_limit_in_team_validation(self) -> None:
        engine = BattleEngine.for_regulation("REG_M_C")
        engine.regulation = replace(engine.regulation, max_mega_count=1)
        self.assertEqual([], validate_team(engine, [
            TeamSlot("Mega Clefable", "Clefablite"),
            TeamSlot("Mega Slowbro", "Slowbronite"),
            TeamSlot("Mega Charizard Y", "Charizardite Y"),
        ]))

    def test_only_one_mega_evolution_per_side_per_battle(self) -> None:
        engine = BattleEngine.for_regulation("REG_M_C")
        gardevoir = engine.create_pokemon("Gardevoir", item="Gardevoirite", ability="Trace")
        metagross = engine.create_pokemon("Metagross", item="Metagrossite", ability="Clear Body")
        session = BattleSession.create([gardevoir, metagross], [gardevoir], initial_active_count=1)

        self.assertEqual("Mega Gardevoir", session.mega_evolve(engine, 0, 0)["to"])
        session.advance_turn()
        session.switch_in(0, 0, 0)
        with self.assertRaisesRegex(ValueError, "Mega Evolution limit exceeded"):
            session.mega_evolve(engine, 0, 0)
        self.assertEqual("Metagross", session.state.sides[0].active[0].pokemon.name)
        self.assertEqual("Mega Gardevoir", session.mega_evolve(engine, 1, 0)["to"])

    def test_disabled_mega_policy_is_rejected_during_battle(self) -> None:
        engine = BattleEngine.for_regulation("REG_M_C")
        engine.regulation = replace(engine.regulation, allow_megas=False)
        gardevoir = engine.create_pokemon("Gardevoir", item="Gardevoirite", ability="Trace")
        session = BattleSession.create([gardevoir], [gardevoir])

        with self.assertRaisesRegex(ValueError, "Mega Evolution is disabled"):
            session.mega_evolve(engine, 0, 0)
        self.assertEqual({}, session.mega_evolution_counts)


if __name__ == "__main__":
    unittest.main()
