"""tools/damage_audit.py: profile-driven run, team choice, determinism and report rendering."""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from tools.damage_audit import TeamPaste, choose_team, main, render_md, run, stone_fits
from tools.replay_stats import load_profile
from vgc_engine.battle import BattleEngine
from vgc_engine.damage_reconcile import OwnSet

FIXTURES = Path(__file__).parent / "fixtures" / "damage_audit"
PROFILE = load_profile("REG_M_C")


def own(species: str, *moves: str) -> OwnSet:
    return OwnSet(species, None, None, None, {}, False, tuple(moves))


class DamageAuditRunTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp())
        cls.addClassCleanup(shutil.rmtree, cls.tmp)
        profiles = cls.tmp / "profiles"
        profiles.mkdir()
        profile = {**PROFILE, "folder": str(cls.tmp), "replay_dirs": [str(FIXTURES)],
                   "teams_dir": str(FIXTURES / "equipos"), "meta_dir": str(cls.tmp / "no-meta")}
        (profiles / "REG_M_C.json").write_text(json.dumps(profile), encoding="utf-8")
        cls.profiles = profiles
        cls.result = run("REG_M_C", "player", None, None, None, None, "any", False, profiles)

    def test_every_fixture_match_is_audited_without_uncaught_errors(self) -> None:
        self.assertEqual((self.result["totals"]["matches"], self.result["totals"]["errors"]), (5, 0))
        self.assertEqual(self.result["errors"], [])
        statuses = self.result["totals"]["by_status"]
        self.assertEqual(sum(statuses.values()), self.result["totals"]["hits"])
        for status in ("within", "lower_bound_only", "excluded"):
            self.assertGreater(statuses[status], 0, status)

    def test_team_is_chosen_per_match_and_flagged_when_it_does_not_fit(self) -> None:
        by_id = {m["id"].split("-player")[0].split("-", 2)[-1]: m for m in self.result["matches"]}
        boto = next(m for m in self.result["matches"] if "rival12" in m["id"])
        self.assertTrue(boto["own_team"]["paste"].startswith("team-3"))
        self.assertEqual(boto["own_team"]["own_set_uncertain"], [])
        rival10 = next(m for m in self.result["matches"] if "rival10" in m["id"])
        self.assertTrue(rival10["own_team"]["paste"].startswith("team-1"))   # the one that fits that day
        self.assertEqual(rival10["own_team"]["own_set_uncertain"], [])
        forced = run("REG_M_C", "player", None, "team-3.md", None, "rival10", "any", False, self.profiles)["matches"][0]
        self.assertTrue(forced["own_team"]["own_set_uncertain"])        # that paste was created after the match
        self.assertEqual(len(by_id), 5)

    def test_species_summary_covers_the_raichu_games(self) -> None:
        summary = self.result["species_summary"]["Mega Raichu Y|defender"]
        self.assertEqual(summary["n_matches"], 3)
        self.assertGreaterEqual(summary["n_hits"], 3)
        self.assertEqual(summary["no_legal_solution"], [])

    def test_output_is_deterministic_except_generated_at(self) -> None:
        again = run("REG_M_C", "player", None, None, None, None, "any", False, self.profiles)
        first, second = ({k: v for k, v in r.items() if k != "generated_at"} for r in (self.result, again))
        self.assertEqual(json.dumps(first, sort_keys=True), json.dumps(second, sort_keys=True))

    def test_filters_by_match_and_species(self) -> None:
        one = run("REG_M_C", "player", None, None, None, "rival11", "any", False, self.profiles)
        self.assertEqual([m["id"][-18:] for m in one["matches"]], ["-01-rival11-player"])
        filtered = run("REG_M_C", "player", None, None, "Mega Raichu Y", "rival11", "any", False, self.profiles)
        for hit in filtered["matches"][0]["hits"]:
            self.assertIn("Mega Raichu Y", {hit["actor"]["species"], hit["target"]["species"]})

    def test_other_players_games_are_not_counted(self) -> None:
        result = run("REG_M_C", "nobody", None, None, None, None, "any", False, self.profiles)
        self.assertEqual(result["totals"]["by_status"]["within"], 0)

    def test_public_replays_only_with_the_flag(self) -> None:
        public = self.tmp / "replays" / "json"
        public.mkdir(parents=True, exist_ok=True)
        (public / "gen9championsvgc2026regmc-1.json").write_text(json.dumps({"log": "|turn|1"}), encoding="utf-8")
        self.assertFalse(any(m.get("public") for m in self.result["matches"]))
        flagged = run("REG_M_C", "player", None, None, None, None, "any", True, self.profiles)
        self.assertEqual(sum(1 for m in flagged["matches"] if m.get("public")), 1)

    def test_markdown_lists_species_volume_and_out_of_range_hits(self) -> None:
        text = render_md(self.result)
        self.assertIn("Mega Raichu Y", text)
        self.assertIn("Golpes fuera de rango", text)

    def test_cli_writes_json_and_markdown(self) -> None:
        out_json, out_md = self.tmp / "out.json", self.tmp / "out.md"
        code = main(["--player", "player", "--regulation", "REG_M_C", "--profiles-dir", str(self.profiles), "--match", "rival08",
                     "--out-json", str(out_json), "--out-md", str(out_md)])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out_json.read_text(encoding="utf-8"))["totals"]["matches"], 1)
        self.assertTrue(out_md.read_text(encoding="utf-8").startswith("# Auditoría de daño"))

    def test_rounding_method_is_recorded_and_changes_nothing_else_about_the_hit_list(self) -> None:
        sd = run("REG_M_C", "player", None, None, None, "rival08", "showdown", False, self.profiles)
        any_ = run("REG_M_C", "player", None, None, None, "rival08", "any", False, self.profiles)
        self.assertEqual(sd["params"]["rounding"], "showdown")
        self.assertEqual(len(sd["matches"][0]["hits"]), len(any_["matches"][0]["hits"]))


class TeamChoiceTests(unittest.TestCase):
    TEAMS = [TeamPaste("old.md", "2026-09-01", {"A": own("A", "Tackle"), "B": own("B", "Growl")}),
             TeamPaste("new.md", "2026-10-05", {"A": own("A", "Tackle"), "B": own("B", "Growl")}),
             TeamPaste("other.md", "2026-09-01", {"A": own("A", "Tackle"), "C": own("C", "Growl")})]

    def test_latest_paste_created_before_the_match_wins(self) -> None:
        team, reasons = choose_team(self.TEAMS, "2026-10-06", {"A", "B"}, {"A": {"Tackle"}})
        self.assertEqual((team.name, reasons), ("new.md", []))
        team, reasons = choose_team(self.TEAMS, "2026-09-15", {"A", "B"}, {"A": {"Tackle"}})
        self.assertEqual((team.name, reasons), ("old.md", []))

    def test_paste_created_after_the_match_is_flagged(self) -> None:
        team, reasons = choose_team(self.TEAMS[1:2], "2026-09-30", {"A", "B"}, {})
        self.assertEqual(team.name, "new.md")
        self.assertTrue(any("posterior a la partida" in reason for reason in reasons))

    def test_species_and_move_mismatches_are_reasons(self) -> None:
        _, reasons = choose_team(self.TEAMS[:1], "2026-10-06", {"A", "Z"}, {"A": {"Tackle", "Surf"}})
        self.assertTrue(any("especies del paste" in reason for reason in reasons))
        self.assertTrue(any("Surf" in reason for reason in reasons))

    def test_no_paste_means_no_team(self) -> None:
        self.assertIsNone(choose_team([], "2026-10-06", {"A"}, {})[0])


class StoneTests(unittest.TestCase):
    def test_meta_set_with_another_mega_stone_is_not_applied_to_the_other_mega(self) -> None:
        engine = BattleEngine.for_regulation("REG_M_C")
        self.assertFalse(stone_fits(engine, "Mega Raichu X", "Raichu", "Raichunite Y"))
        self.assertTrue(stone_fits(engine, "Mega Raichu Y", "Raichu", "Raichunite Y"))
        self.assertTrue(stone_fits(engine, "Raichu", "Raichu", "Raichunite Y"))
        self.assertTrue(stone_fits(engine, "Mega Raichu X", "Raichu", None))


if __name__ == "__main__":
    unittest.main()
