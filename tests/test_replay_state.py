"""Regression coverage for Showdown protocol state reconstruction."""

from __future__ import annotations

import unittest

from tools.replay_report import Battle, report
from vgc_engine.replay_state import BattleState


LOG = """|player|p1|player|1|1200
|player|p2|rival|2|1300
|gametype|doubles
|switch|p1a: Ember|Charizard, L50, F|100/100
|switch|p1b: Spark|Gardevoir, L50, F|100/100
|switch|p2a: Rock|Tyranitar, L50, M|100/100
|switch|p2b: Leaf|Amoonguss, L50, M|100/100
|-weather|RainDance|[from] ability: Drizzle
|-fieldstart|move: Electric Terrain
|-fieldstart|move: Trick Room
|-sidestart|p1: player|move: Tailwind
|-sidestart|p2: rival|move: Reflect
|turn|1
|move|p1a: Ember|Heat Wave|p2a: Rock
|-damage|p2a: Rock|62/100 brn
|-damage|p1b: Spark|91/100|[from] item: Life Orb
|-boost|p1b: Spark|spa|1
|-terastallize|p1b: Spark|Steel
|-mega|p1a: Ember|Charizard-Mega-X|Charizardite X
|turn|2
|move|p1b: Spark|Moonblast|p2a: Rock
|-damage|p2a: Rock|0 fnt
|faint|p2a: Rock
|-fieldend|move: Electric Terrain
|-weather|none
|win|rival
|raw|rival's rating: 1300 → <strong>1312</strong><br />(+12 for winning)
|raw|player's rating: 1200 → <strong>1188</strong><br />(-12 for losing)
"""


class BattleStateTests(unittest.TestCase):
    def test_reconstructs_public_field_state_and_decision_snapshots(self) -> None:
        state = BattleState.from_log(LOG)

        self.assertEqual(2, state.turn)
        self.assertIsNone(state.weather)
        self.assertIsNone(state.terrain)
        self.assertIn("move: Tailwind", state.side_conditions["p1"])
        self.assertTrue(state.active["p1a"].mega)
        self.assertEqual("Charizard-Mega-X", state.active["p1a"].species)
        self.assertTrue(state.active["p1b"].terastallized)
        self.assertEqual("Steel", state.active["p1b"].tera_type)
        self.assertEqual(1, state.active["p1b"].boosts["spa"])
        self.assertIsNone(state.active["p1b"].status)
        self.assertTrue(state.active["p2a"].fainted)
        self.assertEqual(0, state.active["p2a"].hp)

        self.assertEqual(2, len(state.decision_points))
        first, second = state.decision_points
        self.assertEqual((1, "p1a", "Heat Wave", "RainDance", "Electric Terrain"),
                         (first.turn, first.actor, first.move, first.weather, first.terrain))
        self.assertEqual(("move: Trick Room",), first.field_conditions)
        self.assertEqual(
            (("p1", ("move: Tailwind",)), ("p2", ("move: Reflect",))),
            first.side_conditions,
        )
        self.assertIn("Tyranitar 100/100", " | ".join(first.active))
        self.assertEqual("p1b", second.actor)
        self.assertIn("Gardevoir 91/100 [spa+1] Tera-Steel", " | ".join(second.active))
        self.assertIn("Charizard-Mega-X 100/100 Mega", state.final_active_summary())
        self.assertNotIn("Tyranitar 0/100 brn", state.final_active_summary())

    def test_report_exposes_observed_state_only_for_losses(self) -> None:
        battle = Battle("synthetic.html", LOG, "player")
        rendered = report([battle], "player", -5)

        self.assertEqual(1188, battle.elo_after)
        self.assertIn("Estado observado antes de cada accion", rendered)
        self.assertIn(
            "T1 p1a usa Heat Wave -> p2a · clima=RainDance · terreno=Electric Terrain"
            " · campo=Trick Room · tu=Tailwind · rival=Reflect",
            rendered,
        )
        self.assertIn(
            "Estado final observado: campo=Trick Room · tu=Tailwind · rival=Reflect",
            rendered,
        )
        self.assertIn("Activos finales: Charizard-Mega-X 100/100 Mega", rendered)

    def test_parses_legacy_public_hp_color_suffixes(self) -> None:
        for suffix in ("g", "y", "r"):
            with self.subTest(suffix=suffix):
                state = BattleState.from_log(
                    "|switch|p1a: Bird|Staraptor, L50|50/100" + suffix
                )

                self.assertEqual(50, state.active["p1a"].hp)
                self.assertEqual(100, state.active["p1a"].max_hp)
                self.assertEqual(("Staraptor 50/100",), state.final_active_summary())

    def test_report_removes_hp_color_suffix_from_turn_log(self) -> None:
        log = LOG.replace("62/100 brn", "20/100y brn")
        rendered = report([Battle("synthetic.html", log, "player")], "player", -5)

        self.assertIn("Rock = 20/100", rendered)
        self.assertNotIn("20/100y", rendered)


if __name__ == "__main__":
    unittest.main()
