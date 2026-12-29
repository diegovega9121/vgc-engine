"""Reconciliation of observed hits with the engine (vgc_engine/damage_reconcile.py + tools/damage_audit.py)."""

from __future__ import annotations

import dataclasses
import math
import unittest
from pathlib import Path

from tools.damage_audit import audit_match, load_teams, summarize_species
from tools.replay_stats import discover
from vgc_engine.battle import BattleEngine
from vgc_engine.damage_observation import declared_hit, extract_hits, find_my_side
from vgc_engine.damage_reconcile import (EXACT_TOLERANCE_HP, Observed, OwnSet, calc_hit, classify, hit_context,
                                         observed_damage, own_pokemon, reading_interval, reconcile_match,
                                         rival_probe)

FIXTURES = Path(__file__).parent / "fixtures" / "damage_audit"
PREFIX = "Gen9ChampionsVGC2026RegMC-"
RIVAL12 = PREFIX + "2026-10-06-player-rival12"
RAICHU_GAMES = {"72": PREFIX + "2026-09-28-player-rival08", "75": PREFIX + "2026-09-30-rival09-player",
                "69": PREFIX + "2026-10-01-rival11-player"}
RIVAL10 = PREFIX + "2026-09-30-player-rival10"
CURRENT_TEAM = "team-3.md"
DEFENSIVE = {"name": "defensivo", "nature": "Timid", "stat_points": {"hp": 32, "def": 11, "spe": 23}}
OFFENSIVE = {"name": "ofensivo", "nature": "Timid", "stat_points": {"hp": 2, "spa": 32, "spe": 32}}


class RoundingTests(unittest.TestCase):
    def test_any_method_is_the_union_of_floor_nearest_and_ceil(self) -> None:
        self.assertEqual(reading_interval(28), (0.27, 0.29))
        self.assertEqual(reading_interval(100), (0.995, 1.0))
        self.assertEqual(reading_interval(0), (0.0, 0.0))
        self.assertEqual(reading_interval(1), (0.0, 0.02))
        for floor_reading in (0.28, 0.2899):      # floor(100*r) = 28
            self.assertTrue(reading_interval(28)[0] <= floor_reading <= reading_interval(28)[1])
        for ceil_reading in (0.271, 0.28):         # ceil(100*r) = 28
            self.assertTrue(reading_interval(28)[0] <= ceil_reading <= reading_interval(28)[1])

    def test_showdown_method_is_ceil_with_99_below_full_hp(self) -> None:
        self.assertEqual(reading_interval(28, "showdown"), (0.27, 0.28))
        self.assertEqual(reading_interval(99, "showdown"), (0.98, 1.0))
        self.assertEqual(reading_interval(100, "showdown"), (1.0, 1.0))

    def test_unknown_method_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            reading_interval(50, "floor")

    def test_showdown_interval_is_narrower_than_any(self) -> None:
        for percent in range(1, 100):
            lo_any, hi_any = reading_interval(percent)
            lo_sd, hi_sd = reading_interval(percent, "showdown")
            self.assertTrue(lo_any <= lo_sd and hi_sd <= hi_any, percent)


class ClassificationTests(unittest.TestCase):
    def test_exact_hp_uses_the_hp_tolerance(self) -> None:
        exact = Observed("hp", 100.0, 100.0, False)
        self.assertEqual(classify(exact, 80, 99, 200), ("within", 0.0))          # 99 + 1 tolerance
        self.assertEqual(classify(exact, 80, 98, 200)[0], "above" if EXACT_TOLERANCE_HP < 2 else "within")
        status, gap = classify(Observed("hp", 50.0, 50.0, False), 80, 99, 200)
        self.assertEqual(status, "below")
        self.assertAlmostEqual(gap, -14.5)                                          # (50 - 79) / 200 pp

    def test_percentage_reading_and_lower_bound(self) -> None:
        status, gap = classify(Observed("fraction", 0.75, 0.77, False), 100, 118, 167)
        self.assertEqual((status, round(gap, 1)), ("above", 3.7))
        self.assertEqual(classify(Observed("fraction", 0.5, math.inf, True), 100, 118, 167)[0], "lower_bound_only")
        self.assertEqual(classify(Observed("fraction", 0.9, math.inf, True), 100, 118, 167)[0], "above")


class AcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = BattleEngine.for_regulation("REG_M_C")
        cls.teams = load_teams(sorted((FIXTURES / "equipos").glob("*.md")), cls.engine)
        cls.discovered = discover([str(FIXTURES)])

    def audit(self, match_id: str, *, method: str = "any", named=None, team: str | None = None) -> dict:
        teams = [t for t in self.teams if team is None or t.name == team]
        return audit_match(self.engine, match_id, self.discovered[match_id], "player", teams, method=method,
                           known={}, named=named or {}, species=None)

    def hit(self, audit: dict, turn: int, move: str, target: str | None = None) -> dict:
        return next(h for h in audit["hits"] if h["turn"] == turn and h["move"] == move
                    and (target is None or h["target"]["species"] == target))

    def test_rival12_range_uses_the_plus_one_special_attack(self) -> None:
        log = (FIXTURES / f"{RIVAL12}.log").read_text(encoding="utf-8")
        obs = extract_hits(log, engine=self.engine, my_side=find_my_side(log, "player"))
        hit = next(h for h in obs.hits if h.turn == 7 and h.move == "Flash Cannon")
        team = next(t for t in self.teams if t.name == CURRENT_TEAM)
        attacker = own_pokemon(self.engine, team.sets["Archaludon"], hit, "attacker")
        defender = rival_probe(self.engine, "Mega Charizard Y", None, "Drought")
        self.assertEqual(hit_context(hit, "Special").attacker_special_attack_stage, 1)
        plus_one = calc_hit(self.engine, hit, attacker, defender)
        plus_zero = calc_hit(self.engine, dataclasses.replace(hit, attacker_boosts={}, _contexts={}), attacker, defender)
        self.assertGreater(plus_one["high"], plus_zero["high"])
        self.assertEqual(hit.field_state["weather"], "sun")

    def test_rival12_mimikyu_exclusion_and_lower_bound(self) -> None:
        audit = self.audit(RIVAL12, team=CURRENT_TEAM)
        disguise = self.hit(audit, 5, "Expanding Force", "Mimikyu")
        self.assertEqual((disguise["status"], disguise["reason"]), ("excluded", "disguise"))
        self.assertEqual(self.hit(audit, 5, "Flash Cannon", "Mimikyu")["status"], "lower_bound_only")
        self.assertEqual(self.hit(audit, 7, "Flash Cannon")["status"], "within")

    def raichu_hit(self, game: str, method: str = "any") -> dict:
        audit = self.audit(RAICHU_GAMES[game], method=method, named={"Raichu": [DEFENSIVE, OFFENSIVE]})
        hit = self.hit(audit, next(h["turn"] for h in audit["hits"] if h["move"] == "Hyper Voice"
                                   and h["target"]["species"] == "Mega Raichu Y" and h["hp_before"] == "100/100"
                                   and h["hp_after"] == f"{100 - int(game)}/100"), "Hyper Voice", "Mega Raichu Y")
        self.assertEqual(hit["actor"]["species"], "Mega Gardevoir")        # the Mega was already active
        self.assertTrue(hit["actor"]["mega"])
        self.assertTrue(hit["spread"])
        return {h["name"]: h for h in hit["hypotheses"]} | {"_hit": hit}

    def test_raichu_defensive_set_is_out_at_75_and_offensive_set_is_out_at_69(self) -> None:
        for method in ("any", "showdown"):
            at_75 = self.raichu_hit("75", method)
            self.assertEqual(at_75["defensivo"]["status"], "above", method)
            self.assertEqual(at_75["ofensivo"]["status"], "within", method)
            at_69 = self.raichu_hit("69", method)
            self.assertEqual(at_69["ofensivo"]["status"], "below", method)
            self.assertEqual(at_69["defensivo"]["status"], "within", method)

    def test_raichu_72_needs_the_verified_showdown_reading_to_exclude_the_defensive_set(self) -> None:
        self.assertEqual(self.raichu_hit("72", "any")["defensivo"]["status"], "within")      # +-1 point: not excluded
        sd = self.raichu_hit("72", "showdown")
        self.assertEqual(sd["defensivo"]["status"], "above")
        self.assertGreater(sd["defensivo"]["diff_pp"], 0)
        self.assertEqual(sd["defensivo"]["range_pct"], [59.88, 70.66])

    def test_raichu_summary_shows_a_per_match_volume_and_one_spread_that_fits_all(self) -> None:
        audits = [self.audit(mid) for mid in RAICHU_GAMES.values()]
        volume = summarize_species(audits)["Mega Raichu Y|defender"]["volume_index"]["spd"]
        spans = {row["match"]: (row["min"], row["max"]) for row in volume["per_match"]}
        self.assertEqual(len(spans), 3)
        self.assertEqual(len(set(spans.values())), 3)                   # each match constrains differently
        self.assertTrue(volume["consistent_across_matches"])            # but one build explains the three
        self.assertEqual(volume["overall_min"], min(low for low, _ in spans.values()))

    def test_protected_target_still_counts_for_the_spread_reduction(self) -> None:
        # Hyper Voice 100->33 (spread, one target protected, Helping Hand) and 58->10 (spread): the same
        # Incineroar is only compatible with both once the reduction is applied to the protected case.
        entry = self.audit(RAICHU_GAMES["72"])["species"]["Incineroar|defender"]
        self.assertEqual((entry["status"], entry["n_hits"]), ("solutions", 2))

    def test_rival10_electro_shot_lists_causes_and_flags_the_uncertain_paste(self) -> None:
        audit = self.audit(RIVAL10, team=CURRENT_TEAM,
                           named={"Raichu": [{**DEFENSIVE, "name": "meta_dominant"}]})
        hit = self.hit(audit, 7, "Electro Shot", "Mega Raichu X")     # the log says Mega Raichu X, not Y
        self.assertEqual(hit["attacker_boosts"], {"atk": -2, "def": 1, "spa": 2})
        self.assertEqual(hit["hypotheses"][0]["status"], "above")
        self.assertTrue(hit["own_set_uncertain"])
        causes = {c["cause"]: c for c in hit["possible_causes"]}
        self.assertTrue(causes["own_set_uncertain"]["evidence"])
        self.assertIn("helping_hand_unrecorded", causes)
        self.assertTrue(audit["own_team"]["own_set_uncertain"])

    def test_uncertain_own_set_is_kept_out_of_the_deduction(self) -> None:
        audit = self.audit(RIVAL10, team=CURRENT_TEAM)
        self.assertEqual(audit["species"], {})


class SyntheticReconcileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = BattleEngine.for_regulation("REG_M_C")
        teams = load_teams([FIXTURES / "equipos" / CURRENT_TEAM], cls.engine)
        cls.own = teams[0].sets

    def match(self, *lines: str, **kwargs) -> dict:
        header = ["|player|p1|player|x|1000", "|player|p2|rival|y|1000",
                  "|switch|p1a: Pelipper|Pelipper, L50, F|137/137",
                  "|switch|p1b: Gardevoir|Gardevoir, L50, F|145/145",
                  "|switch|p2a: Maushold|Maushold, L50|100/100", "|switch|p2b: Rillaboom|Rillaboom, L50, M|100/100",
                  "|turn|1"]
        obs = extract_hits("\n".join([*header, *lines, "|upkeep"]), engine=self.engine, my_side="p1")
        return reconcile_match(self.engine, obs, self.own, **kwargs)

    def test_move_without_a_power_rule_is_an_engine_gap_and_not_estimated(self) -> None:
        # Beat Up depends on the party; Super Fang moved to fixed_damage_rules (huecos 2026-10-28, C).
        result = self.match("|move|p2a: Maushold|Beat Up|p1a: Pelipper", "|-damage|p1a: Pelipper|69/137")
        (hit,) = result["hits"]
        self.assertEqual(hit["status"], "engine_gap")
        self.assertIn("Beat Up", hit["message"])
        self.assertNotIn("diff_pp", hit)
        self.assertEqual(result["species"], {})

    def test_super_fang_is_fixed_damage_half_of_current_hp(self) -> None:
        result = self.match("|move|p2a: Maushold|Super Fang|p1a: Pelipper", "|-damage|p1a: Pelipper|69/137")
        (hit,) = result["hits"]
        self.assertEqual(hit["status"], "within")

    def test_contradictory_hits_give_no_legal_solution_and_name_the_conflict(self) -> None:
        engine = self.engine
        hits = [dataclasses.replace(declared_hit(
            known_species="Mega Gardevoir", known_base="Gardevoir", known_mega=True, rival_species="Mega Raichu Y",
            known_role="attacker", move="Hyper Voice", hp_before=100, hp_after=after, spread=True), index=index)
            for index, after in enumerate((28, 60))]
        from vgc_engine.damage_observation import MatchObservation
        gardevoir = dataclasses.replace(self.own["Gardevoir"], ability=None, mega_stone=True)
        result = reconcile_match(engine, MatchObservation("x", "p1", hits, [], {}), {"Gardevoir": gardevoir})
        entry = result["species"]["Mega Raichu Y|defender"]
        self.assertEqual(entry["status"], "no_legal_solution")
        self.assertEqual(entry["solutions"], 0)
        self.assertEqual(sorted(entry["conflicting_hits"]), [0, 1])
        self.assertIn("gap_pp", entry["nearest_miss"])

    def test_reducing_berry_revealed_in_the_move_is_applied_by_the_engine(self) -> None:
        spec = {"name": "set", "nature": "Adamant", "stat_points": {"hp": 32, "atk": 32}, "ability": "Grassy Surge"}
        with_berry = self.match(
            "|move|p1a: Pelipper|Hurricane|p2b: Rillaboom", "|-supereffective|p2b: Rillaboom|1",
            "|-enditem|p2b: Rillaboom|Coba Berry|[eat]", "|-enditem|p2b: Rillaboom|Coba Berry|[weaken]",
            "|-damage|p2b: Rillaboom|60/100", named={"Rillaboom": [spec]})["hits"][0]
        without = self.match("|move|p1a: Pelipper|Hurricane|p2b: Rillaboom", "|-supereffective|p2b: Rillaboom|1",
                             "|-damage|p2b: Rillaboom|60/100", named={"Rillaboom": [spec]})["hits"][0]
        self.assertEqual(with_berry["defender_item"]["value"], "Coba Berry")
        self.assertLess(with_berry["hypotheses"][0]["range_pct"][1], without["hypotheses"][0]["range_pct"][1])

    def test_own_set_unavailable_is_excluded_not_guessed(self) -> None:
        obs = extract_hits("\n".join(["|player|p1|player|x|1000", "|player|p2|r|y|1000",
                                      "|switch|p1a: Pelipper|Pelipper, L50, F|137/137",
                                      "|switch|p2a: Maushold|Maushold, L50|100/100", "|turn|1",
                                      "|move|p1a: Pelipper|Hurricane|p2a: Maushold", "|-damage|p2a: Maushold|40/100"]),
                           engine=self.engine, my_side="p1")
        (hit,) = reconcile_match(self.engine, obs, {})["hits"]
        self.assertEqual((hit["status"], hit["reason"]), ("excluded", "own_set_unavailable"))


if __name__ == "__main__":
    unittest.main()
