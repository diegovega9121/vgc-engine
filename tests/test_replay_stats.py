"""Regression coverage for tools/replay_stats.py over real Showdown replays."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from tools.replay_stats import (PROFILE_KEYS, Resolver, infer_regulation, load_profile, load_team, main, mark, metrics,
                                propose_profile, render_md, repo_path, run, wl)
from vgc_engine.battle import BattleEngine

FIXTURES = Path(__file__).parent / "fixtures" / "replays"
SNAPSHOT = Path(__file__).parent / "fixtures" / "replays_m_c_snapshot"   # rival07: Trace
PREFIX = "Gen9ChampionsVGC2026RegMC-"
WIN_OPP_TERRAIN = PREFIX + "2026-09-09-rival04-player"        # p2, win by rival forfeit, rival Indeedee-F terrain
FORFEIT_LOSS = PREFIX + "2026-09-21-rival05-player"      # p2, my forfeit, my Mega Metagross, rival nickname
P1_MEGA = PREFIX + "2026-09-09-player-rival03"                   # p1, Mega Lucario
HTML_ONLY = PREFIX + "2026-09-28-player-rival06"           # only .html, no .log
REG_M_B_LOGS = {"Gen9ChampionsVGC2026RegMB-2026-09-04-player-rival01",   # other format, both wins
                "Gen9ChampionsVGC2026RegMB-2026-09-05-rival02-player"}
PROFILE = load_profile("REG_M_C")


def by_id(result: dict) -> dict[str, dict]:
    return {m["id"]: m for m in result["matches"]}


class ReplayStatsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = run("player", PROFILE, [str(FIXTURES)])
        cls.matches = by_id(cls.result)

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)

    def write_profile(self, **overrides) -> Path:
        profiles = self.tmp / "profiles"
        profiles.mkdir(exist_ok=True)
        profile = {**PROFILE, **overrides}
        (profiles / f"{profile['regulation_id']}.json").write_text(json.dumps(profile), encoding="utf-8")
        return profiles

    def test_side_win_and_forfeit(self):
        win, loss, p1 = self.matches[WIN_OPP_TERRAIN], self.matches[FORFEIT_LOSS], self.matches[P1_MEGA]
        self.assertEqual((win["my_side"], win["win"], win["forfeit"], win["forfeited_by"]), ("p2", True, True, "opp"))
        self.assertEqual((loss["my_side"], loss["win"], loss["forfeit"], loss["forfeited_by"]), ("p2", False, True, "me"))
        self.assertEqual((p1["my_side"], p1["win"]), ("p1", True))

    def test_entered_strips_mega_and_nicknames_and_detects_mega(self):
        loss = self.matches[FORFEIT_LOSS]
        self.assertEqual(loss["my_transformation"], "Metagross")
        self.assertIn("Metagross", loss["my_entered"])
        self.assertFalse(any("Mega" in sp for sp in loss["my_entered"] + loss["opp_entered"]))
        self.assertIn("Lucario", loss["opp_entered"])          # nicknamed "Carius" in the log
        self.assertNotIn("Carius", loss["opp_entered"])
        self.assertEqual(loss["opp_transformation"], "Lucario")
        self.assertIsNone(self.matches[WIN_OPP_TERRAIN]["my_transformation"])

    def test_tera_profile_reads_terastallize_instead_of_mega(self):
        log = (FIXTURES / f"{P1_MEGA}.log").read_text(encoding="utf-8")
        log = log.replace("|turn|1\n", "|turn|1\n|-terastallize|p1a: Anyone|Fairy\n", 1)
        (self.tmp / f"{P1_MEGA}.log").write_text(log, encoding="utf-8")
        m = run("player", {**PROFILE, "transformation": "tera"}, [str(self.tmp)])["matches"][0]
        self.assertTrue(m["my_transformation"].endswith("(Fairy)"))
        self.assertNotEqual(m["my_transformation"], "Lucario")   # the Mega is not a tera

    def test_rival_psychic_terrain_is_attributed_to_rival(self):
        m = self.matches[WIN_OPP_TERRAIN]
        self.assertGreater(m["terrain_turns"]["psychic"], 0)
        self.assertEqual(m["own_terrain_turns"], 0)
        self.assertEqual({(s["side"], s["kind"]) for s in m["terrain_setters"]}, {("opp", "psychic")})

    def test_html_and_log_count_as_one_match_and_html_only_is_read(self):
        self.assertEqual(len(self.result["matches"]), 4)
        self.assertTrue(self.matches[WIN_OPP_TERRAIN]["file"].endswith(".log"))
        self.assertTrue(self.matches[HTML_ONLY]["file"].endswith(".html"))
        self.assertEqual(self.matches[HTML_ONLY]["my_transformation"], "Gardevoir")

    def test_two_folders_are_combined(self):
        (self.tmp / "a").mkdir(); (self.tmp / "b").mkdir()
        shutil.copy(FIXTURES / f"{HTML_ONLY}.html", self.tmp / "a")
        shutil.copy(FIXTURES / f"{P1_MEGA}.log", self.tmp / "b")
        result = run("player", PROFILE, [str(self.tmp / "a"), str(self.tmp / "b")])
        self.assertEqual(set(by_id(result)), {HTML_ONLY, P1_MEGA})

    def test_other_regulation_profile_does_not_contaminate_reg_m_c(self):
        # Same folder holds 4 REG_M_C matches (1 loss) and 2 REG_M_B wins.
        self.assertEqual(self.result["totals"]["n"], 4)
        self.assertEqual((self.result["totals"]["w"], self.result["totals"]["l"]), (3, 1))
        self.assertIn("Excluidos 2 replay(s) de otro formato: gen9championsvgc2026regmb", self.result["warnings"])
        profiles = self.write_profile(regulation_id="REG_M_B", showdown_format="gen9championsvgc2026regmb",
                                      folder=str(self.tmp))
        other = run("player", load_profile("REG_M_B", profiles), [str(FIXTURES)])
        self.assertEqual(set(by_id(other)), REG_M_B_LOGS)
        self.assertEqual(self.result["totals"]["n"] + other["totals"]["n"], 6)

    def test_record_percentage_rounds_to_nearest(self):
        self.assertEqual(wl({"w": 7, "l": 1, "n": 8}), "7-1 (88 %)")
        self.assertEqual(wl({"w": 12, "l": 6, "n": 18}), "12-6 (67 %)")

    def test_profile_format_accepts_showdown_casing(self):
        profiles = self.write_profile(showdown_format="Gen9ChampionsVGC2026RegMC")
        result = run("player", load_profile("REG_M_C", profiles), [str(FIXTURES)])
        self.assertEqual(result["totals"]["n"], 4)

    def test_propose_profile_drafts_from_regulation_and_replays(self):
        folder = self.tmp / "reg-m-b" / "replays"
        folder.mkdir(parents=True)
        for name in REG_M_B_LOGS:
            shutil.copy(FIXTURES / f"{name}.log", folder)
        with mock.patch("tools.replay_stats.ROOT", self.tmp):
            draft, notes = propose_profile("REG_M_B")
        self.assertEqual((draft["folder"], draft["showdown_format"], draft["transformation"]),
                         ("reg-m-b", "gen9championsvgc2026regmb", "mega"))
        self.assertEqual(draft["game_type"], {"battle": "doubles", "brought": 6, "picked": 4})
        self.assertEqual(sorted(draft), sorted(["schema_version", *PROFILE_KEYS]))
        self.assertTrue(notes)

    def test_repo_path_is_absolute_when_drives_differ(self):
        with mock.patch("tools.replay_stats.os.path.relpath", side_effect=ValueError("different mounts")):
            self.assertEqual(repo_path(str(self.tmp)), self.tmp.as_posix())

    def test_regulation_is_inferred_from_most_common_prefix(self):
        profiles = self.write_profile(regulation_id="REG_M_B", showdown_format="gen9championsvgc2026regmb")
        self.write_profile()                                   # REG_M_C profile alongside
        regulation, note = infer_regulation([str(FIXTURES)], profiles)
        self.assertEqual(regulation, "REG_M_C")                # 4 REG_M_C ids vs 2 REG_M_B
        self.assertIn("inferida", note)

    def test_species_resolution_and_unknown_species_warning(self):
        self.assertIn("Female Indeedee", self.matches[WIN_OPP_TERRAIN]["opp_team"])
        log = (FIXTURES / f"{P1_MEGA}.log").read_text(encoding="utf-8").replace("Rillaboom", "Fakemonzz")
        (self.tmp / f"{P1_MEGA}.log").write_text(log, encoding="utf-8")
        result = run("player", PROFILE, [str(self.tmp)])
        self.assertIn("Fakemonzz", result["matches"][0]["opp_team"])
        self.assertTrue(any("Fakemonzz" in w for w in result["warnings"]))

    def test_showdown_form_aliases_resolve(self):
        res = Resolver(BattleEngine.for_regulation("REG_M_C"), warnings := set())
        self.assertEqual([res(n) for n in ("Rotom-Wash", "Lycanroc-Dusk", "Tauros-Paldea-Aqua")],
                         ["Wash Rotom", "Dusk Lycanroc", "Paldean Tauros (Aqua Breed)"])
        self.assertEqual(warnings, set())

    def test_small_sample_marks(self):
        self.assertEqual((mark(2), mark(3), mark(9), mark(10)), ("(n<3)", "(n<10)", "(n<10)", ""))
        rows = self.result["metrics"]["all"]["transformations"]
        self.assertTrue(rows and all(r["mark"] == "(n<3)" for r in rows))
        self.assertIn("(n<3)", render_md(self.result))

    def test_state_is_per_regulation_and_second_run_reports_no_new_matches(self):
        profiles = self.write_profile(folder=str(self.tmp / "reg"))
        (self.tmp / "reg" / "replays").mkdir(parents=True)
        state = self.tmp / "reg" / "replays" / ".replay_stats_state.json"
        out = ["--player", "player", "--regulation", "REG_M_C", "--profiles-dir", str(profiles), "--dirs", str(FIXTURES)]
        self.assertEqual(main(out), 0)
        self.assertFalse(state.exists())                      # dry run leaves the state untouched
        main(out + ["--commit-state"])
        self.assertEqual(json.loads(state.read_text(encoding="utf-8"))["n_total"], 4)
        main(out)
        stats = json.loads((self.tmp / "reg" / "replays" / "STATS.json").read_text(encoding="utf-8"))
        self.assertEqual(stats["totals"]["new"]["n"], 0)

    def test_output_is_deterministic(self):
        again = run("player", PROFILE, [str(FIXTURES)])
        strip = lambda r: json.dumps({k: v for k, v in r.items() if k != "generated_at"}, sort_keys=True)
        self.assertEqual(strip(self.result), strip(again))

    def test_team_paste_resolves_species(self):
        paste = self.tmp / "team.md"
        paste.write_text("```\nIndeedee-F (F) @ Psychic Seed\nAbility: Psychic Surge\n- Follow Me\n\n"
                         "Gardevoir-Mega @ Gardevoirite\nAbility: Pixilate\n- Hyper Voice\n```\n", encoding="utf-8")
        team = load_team(str(paste), Resolver(BattleEngine.for_regulation("REG_M_C"), set()))
        self.assertEqual(team, {"Female Indeedee": ["Follow Me"], "Gardevoir": ["Hyper Voice"]})

    def test_exit_code_nonzero_without_readable_replays(self):
        self.assertNotEqual(main(["--player", "player", "--regulation", "REG_M_C", "--dirs", str(self.tmp),
                                  "--state", str(self.tmp / "s.json")]), 0)

    def assert_structural_invariants(self, result: dict, trait: str) -> None:
        stats = result["metrics"]["all"]
        for lead in stats["leads"]:
            selected = [m for m in result["matches"] if " · ".join(sorted(m["my_lead"])) == lead["key"]]
            self.assertEqual((lead["n"], lead["w"]), (len(selected), sum(bool(m["win"]) for m in selected)))
            self.assertEqual(lead["n"], sum(row["n"] for row in lead["by_transformation"]))
        window = result["matches"][-result["params"]["opp_window"]:]
        for species, fields in stats["opponent_sets"].items():
            for item, count in fields["items"].items():
                self.assertEqual(count, sum(item in m["opp_sets"].get(species, {}).get("items", [])
                                            for m in window), (species, item))
        self.assertEqual(len(stats["meta_trend"]["windows"]), 2)
        self.assertIn(trait, stats["trait_cuts"])
        self.assertIsInstance(stats["own_forfeits"]["turn_distribution"], dict)

    def test_snapshot_invariants(self):
        result = run("player", PROFILE, [str(FIXTURES), str(SNAPSHOT)], traits=("Female Indeedee",))
        self.assert_structural_invariants(result, "Female Indeedee")
        stats = result["metrics"]["all"]
        self.assertEqual(stats["opponent_sets"]["Sneasler"]["items"], {"Psychic Seed": 1})
        self.assertEqual(stats["own_forfeits"]["turn_distribution"], {5: 1, 8: 1})
        self.assertEqual(stats["trait_cuts"]["Female Indeedee"]["with"], {"n": 3, "w": 2, "l": 1})
        trace_match = next(m for m in result["matches"] if "rival07-player" in m["id"])
        self.assertNotIn("Prankster", trace_match["opp_sets"].get("Gardevoir", {}).get("abilities", []))

    @unittest.skipUnless(os.environ.get("VGC_LIVE_DATA"), "VGC_LIVE_DATA=1 para leer el ladder real")
    def test_live_data_structure(self):
        # Solo estructura: los umbrales del meta cambian con cada partida nueva.
        self.assert_structural_invariants(run("player", PROFILE, traits=("Gholdengo",)), "Gholdengo")

    def test_opponent_lead_uses_the_first_two_rival_switches(self):
        self.assertEqual(self.matches[WIN_OPP_TERRAIN]["opp_lead"], ["Slowbro", "Female Indeedee"])
        self.assertEqual(self.matches[P1_MEGA]["opp_lead"], ["Sneasler", "Indeedee"])

    def test_record_against_rival_transformation(self):
        rows = {r["key"]: (r["n"], r["w"], r["l"]) for r in self.result["metrics"]["all"]["vs_opp_transformation"]}
        self.assertEqual(rows, {"Lucario": (1, 0, 1), "Metagross": (1, 1, 0), "Slowbro": (1, 1, 0)})

    def test_traits_accept_mega_and_rival_field_setters(self):
        result = run("player", PROFILE, [str(FIXTURES)],
                     traits=("Mega Slowbro", "terrain:psychic", "weather:sun", "weather:rain"))
        cuts = result["metrics"]["all"]["trait_cuts"]
        self.assertEqual(cuts["Mega Slowbro"]["with"], {"n": 1, "w": 1, "l": 0})
        self.assertEqual(cuts["terrain:psychic"]["with"], {"n": 2, "w": 2, "l": 0})
        self.assertEqual(cuts["weather:sun"]["with"]["n"], 1)
        self.assertEqual(cuts["weather:rain"]["with"]["n"], 0)        # la lluvia de rival06 es propia

    def test_team_breakdown_by_lead_and_mega(self):
        team = {sp: [] for sp in self.matches[P1_MEGA]["my_team"]}
        leads = metrics(self.result["matches"], team)["team"]["leads"]
        self.assertEqual([(r["key"], r["n"]) for r in leads], [("Grimmsnarl · Incineroar", 1)])
        self.assertEqual([r["key"] for r in leads[0]["by_transformation"]], ["Lucario"])

    def test_custom_windows_and_traits_are_recorded(self):
        result = run("player", PROFILE, [str(FIXTURES), str(SNAPSHOT)], opp_window=1, trend_window=2,
                     traits=("Gholdengo",))
        self.assertEqual(result["params"]["opp_window"], 1)
        self.assertEqual(len(result["metrics"]["all"]["meta_trend"]["windows"]),
                         (len(result["matches"]) + 1) // 2)
        self.assertIn("Gholdengo", result["metrics"]["all"]["trait_cuts"])


class CoreCutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        first = run("player", PROFILE, [str(FIXTURES)])["matches"][0]
        cls.pair = tuple(first["my_team"][:2])
        cls.arg = "+".join(cls.pair)
        cls.result = run("player", PROFILE, [str(FIXTURES)], cores=(cls.arg,))

    def test_parse_core_rejects_bad_input(self):
        from tools.replay_stats import parse_core
        self.assertEqual(("Indeedee", "Gardevoir"), parse_core("Indeedee + Gardevoir"))
        for bad in ("Indeedee", "Indeedee+Indeedee", "A+B+C", "+Gardevoir"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_core(bad)

    def test_core_counts_match_a_manual_count(self):
        ms = self.result["matches"]
        together = [m for m in ms if all(sp in m["my_team"] for sp in self.pair)]
        field = [m for m in together if all(sp in m["my_entered"] for sp in self.pair)]
        cut = self.result["metrics"]["all"]["core_cuts"][self.arg]
        self.assertEqual((len(together), sum(m["win"] for m in together)),
                         (cut["team"]["with"]["n"], cut["team"]["with"]["w"]))
        self.assertEqual(len(field), cut["entered"]["with"]["n"])
        self.assertLessEqual(cut["entered"]["with"]["n"], cut["team"]["with"]["n"])
        self.assertEqual(len(ms), cut["team"]["with"]["n"] + cut["team"]["without"]["n"])

    def test_without_core_argument_nothing_is_added(self):
        plain = run("player", PROFILE, [str(FIXTURES)])
        self.assertEqual({}, plain["metrics"]["all"]["core_cuts"])
        self.assertNotIn("Cortes por core", render_md(plain))
        self.assertIn("Cortes por core", render_md(self.result))

    def test_invalid_core_fails_early(self):
        with self.assertRaises(ValueError):
            run("player", PROFILE, [str(FIXTURES)], cores=("Solo",))


if __name__ == "__main__":
    unittest.main()
