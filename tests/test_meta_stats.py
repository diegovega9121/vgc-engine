"""Regression coverage for tools/meta_stats.py over trimmed real scraper outputs."""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from tools.meta_stats import coherent, combos, dominant_sets, ladder_contrast, new_threats, render_md, run
from tools.replay_stats import load_profile

PROFILE = {**load_profile("REG_M_C"), "meta_dir": "tests/fixtures/meta", "folder": "tests/fixtures"}


def team(*species: str) -> dict:
    return {"members": [{"species": s} for s in species]}


def charizard(item: str, nature: str, points: dict | None) -> dict:
    return {"members": [{"species": "Charizard", "item": item, "nature": nature, "ability": "Blaze",
                         "moves": [], "stat_points": points}]}


MEGA_X = {"atk": 30, "hp": 4, "spe": 32}
MEGA_Y = {"spa": 32, "hp": 2, "spe": 32}


class MetaStatsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = run(PROFILE)
        cls.teams = {s["file"]: s for s in cls.result["sources"]}

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)

    def test_each_source_shape_is_normalized_and_other_regulations_are_skipped(self):
        kinds = {f: s["kind"] for f, s in self.teams.items()}
        self.assertEqual(kinds, {"metavgc-teams.json": "tournament", "regional-top-cut.json": "top_cut",
                                 "vgcpaste-teams.json": "paste", "victory-road-teams.json": "replica"})
        self.assertTrue(any("other-regulation.json" in w and "REG_M_B" in w for w in self.result["warnings"]))

    def test_pastes_are_not_counted_as_results(self):
        results = self.result["metrics"]["results"]["teams"]
        self.assertEqual(results, sum(s["teams"] for s in self.result["sources"] if s["kind"] != "paste"))

    def test_nicknames_and_gender_marks_are_cleaned(self):
        usage = {u["species"] for u in self.result["metrics"]["per_source"]["victory-road-teams.json"]["usage"]}
        self.assertIn("Female Indeedee", usage)                 # listed by nickname
        self.assertNotIn("Nick A", usage)
        paste = {u["species"] for u in self.result["metrics"]["per_source"]["vgcpaste-teams.json"]["usage"]}
        self.assertIn("Eternal Floette", paste)                  # "Floette-Eternal ( F )"
        self.assertIn("Basculegion (Male)", paste)               # "Basculegion ( M )"
        self.assertEqual([w for w in self.result["warnings"] if "no reconocida" in w], [])

    def test_mega_is_read_from_the_held_stone_and_validated_as_mega(self):
        paste = self.result["metrics"]["per_source"]["vgcpaste-teams.json"]["transformations"]
        self.assertIn("Charizard", {t["option"] for t in paste})   # "Charizard @ Charizardite Y", no Mega in name
        self.assertIn("Salamence", {t["option"] for t in paste})
        errors = " ".join(e["error"] for e in self.result["metrics"]["validation"]["top_errors"])
        self.assertNotIn("Aerilate", errors)                     # validated as Mega Salamence

    def test_dominant_spread_follows_dominant_nature_and_item(self):
        # Y es mayoritario en objeto y naturaleza, pero el reparto más repetido en bruto es el de X.
        teams = ([charizard("Charizardite Y", "Modest", None)] * 4
                 + [charizard("Charizardite Y", "Modest", MEGA_Y)] * 2
                 + [charizard("Charizardite X", "Adamant", MEGA_X)] * 3)
        warnings: set[str] = set()
        result = dominant_sets(teams, warnings)["Charizard"]
        self.assertEqual(result["nature"][0]["value"], "Modest")
        self.assertEqual(result["stat_points"], [{"value": MEGA_Y, "n": 2}])
        self.assertTrue(result["coherent"])
        self.assertEqual(result["n_with_spread"], 5)
        self.assertEqual(warnings, set())

    def test_dominant_spread_is_empty_without_matching_nature(self):
        teams = [charizard("Charizardite Y", "Modest", None)] * 3 + [charizard("Charizardite X", "Adamant", MEGA_X)]
        warnings: set[str] = set()
        result = dominant_sets(teams, warnings)["Charizard"]
        self.assertEqual(result["stat_points"], [])
        self.assertTrue(any("Charizard" in w and "Modest" in w for w in warnings))

    def test_tied_dominant_spread_is_warned(self):
        teams = [charizard("Charizardite Y", "Modest", MEGA_Y), charizard("Charizardite Y", "Modest", {"spa": 32})]
        warnings: set[str] = set()
        dominant_sets(teams, warnings)
        self.assertTrue(any("Charizard" in w and "empatado" in w for w in warnings))

    def test_coherence_flags_nature_against_invested_offense(self):
        self.assertFalse(coherent("Modest", MEGA_X))
        self.assertFalse(coherent("Jolly", {"spa": 16}))
        self.assertTrue(coherent("Adamant", MEGA_X))
        self.assertTrue(coherent("Timid", MEGA_Y))
        self.assertTrue(coherent(None, MEGA_X))

    def test_lift_counts_pairs_against_independence(self):
        teams = [team("A", "B"), team("A", "B"), team("A", "B"), team("C", "D"), team("C", "D"), team("C", "D")]
        pairs = {tuple(p["species"]): p for p in combos(teams, 2)}
        self.assertEqual(pairs[("A", "B")]["teams"], 3)
        self.assertEqual(pairs[("A", "B")]["lift"], 2.0)         # P(AB)=.5 vs P(A)P(B)=.25
        self.assertNotIn(("A", "C"), pairs)                      # below the minimum count

    def test_ladder_contrast_sign(self):
        stats = self.tmp / "STATS.json"
        stats.write_text(json.dumps({"totals": {"n": 10}, "metrics": {"all": {"opp_species": [
            {"species": "A", "n": 8}]}}}), encoding="utf-8")
        rows = {r["species"]: r for r in ladder_contrast([team("A"), team("B")], stats)}
        self.assertEqual((rows["A"]["ladder_pct"], rows["A"]["meta_pct"], rows["A"]["delta"]), (80.0, 50.0, 30.0))
        self.assertEqual(rows["B"]["delta"], -50.0)

    def test_new_species_against_previous_meta(self):
        self.assertIsNone(new_threats([team("A")], self.tmp / "missing.json"))
        previous = self.tmp / "META.json"
        previous.write_text(json.dumps({"metrics": {"results": {"usage": [{"species": "A"}]}}}), encoding="utf-8")
        self.assertEqual(new_threats([team("A", "B")], previous), ["B"])

    def test_dedup_is_by_result_identity_not_by_species(self):
        meta = self.tmp / "meta"
        meta.mkdir()
        # Two players with the same six species are two results.
        regional = json.loads(Path("tests/fixtures/meta/regional-top-cut.json").read_text(encoding="utf-8"))
        event = regional["events"][0]
        event["teams"].append({**event["teams"][0], "result_and_player": "Top 8 Player 99 (8-3)"})
        expected = sum(len(e["teams"]) for e in regional["events"])
        (meta / "regional-top-cut.json").write_text(json.dumps(regional), encoding="utf-8")
        paste = json.loads(Path("tests/fixtures/meta/vgcpaste-teams.json").read_text(encoding="utf-8"))
        paste["teams"].append(paste["teams"][0])                  # same URL twice -> counted once
        (meta / "vgcpaste-teams.json").write_text(json.dumps(paste), encoding="utf-8")
        result = run({**PROFILE, "meta_dir": str(meta)})
        counts = {s["file"]: s["teams"] for s in result["sources"]}
        self.assertEqual(counts["regional-top-cut.json"], expected)
        self.assertEqual(result["metrics"]["results"]["teams"], expected)
        self.assertEqual(counts["vgcpaste-teams.json"], 2)
        self.assertTrue(any("jugadores distintos comparten" in warning for warning in result["warnings"]))

    def test_output_is_deterministic(self):
        strip = lambda r: json.dumps({k: v for k, v in r.items() if k != "generated_at"}, sort_keys=True)
        self.assertEqual(strip(self.result), strip(run(PROFILE)))
        self.assertIn("## Set dominante por especie", render_md(self.result))


if __name__ == "__main__":
    unittest.main()
