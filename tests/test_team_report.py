"""The report calculator and marked-block contract use no network access."""

import copy
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from tools.team_report import (END, START, build_report, check_report, interactions,
                               parse_paste, replace_report_block)
from vgc_engine.battle import BattleEngine


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "team_report"
SOURCE_TEAM = FIXTURE / "team.md"


class TeamReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.for_regulation("REG_M_C")
        cls.meta = json.loads((FIXTURE / "META.json").read_text(encoding="utf-8"))
        cls.stats = json.loads((FIXTURE / "STATS.json").read_text(encoding="utf-8"))

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.team = Path(self.temporary.name) / SOURCE_TEAM.name
        shutil.copyfile(SOURCE_TEAM, self.team)
        self.profile = {"regulation_id": "REG_M_C", "folder": "reg-m-c",
                        "meta_dir": str(FIXTURE), "teams_dir": str(self.team.parent)}

    def test_fixture_calculates_team_types_flags_spreads_and_record(self):
        report = build_report(self.engine, self.profile, self.team, meta=self.meta, stats=self.stats,
                              threat_count=2)
        self.assertEqual(report["team"]["validation_errors"], [])
        defending = report["type_matrix"]["defending"]
        self.assertEqual(defending["Ground"]["Garchomp"], 0)
        for kind in ("Fairy", "Ice", "Dragon"):
            self.assertGreater(defending[kind]["Garchomp"], 1)
        self.assertIn("two_mega_stones", {row["code"] for row in report["interactions"]})
        seed_speed = report["speed_matrix"]["Garchomp"]["Sneasler"]["psychic_seed_consumed"]
        self.assertGreater(seed_speed["threat_speed"], report["stats"]["Garchomp"]["speed"]["normal"])
        self.assertIsNotNone(report["damage_matrix"]["own_to_threat"]["Gardevoir"]["Sneasler"]
                                 ["psychic_seed_variant"])
        electro_release = (report["damage_matrix"]["own_to_threat"]["Archaludon"]["Sneasler"]
                           ["charge_release_variants"]["Electro Shot"])
        self.assertEqual("charged", electro_release["charge_state"])
        self.assertGreater(electro_release["high_hp"], 0)
        self.assertEqual(report["record"]["total"]["n"], 1)
        for row in report["spread_derivation"].values():
            self.assertIn("thresholds", row)
            self.assertIn("spare_points_by_stat", row)
            for alternative in row["alternatives"]:
                self.assertLessEqual(sum(alternative["stat_points"].values()), 66)
                self.assertTrue(all(value <= 32 for value in alternative["stat_points"].values()))
        recommended = {candidate["candidate"] for row in report["alternatives"].values()
                       for candidate in row["candidates"]}
        self.assertFalse({"Future Sight", "Hyper Beam", "Burn Up"} & recommended)

    def test_priority_and_defiant_flags_follow_inputs(self):
        sets, _, errors = parse_paste(self.team.read_text(encoding="utf-8"), self.engine)
        self.assertFalse(errors)
        modified = copy.deepcopy(sets)
        modified[0]["moves"].append("Fake Out")
        modified.append({"species": "Scrafty", "ability": "Intimidate", "item": "Sitrus Berry",
                         "moves": [], "mega_stone": False})
        threats = [{"species": "Kingambit", "dominant_set": {"ability": "Defiant", "item": None},
                    "ladder_seen": {}}]
        flags = {row["code"] for row in interactions(self.engine, modified, threats,
                                                      self.meta, self.stats, FIXTURE)}
        self.assertIn("terrain_priority", flags)
        self.assertIn("intimidate_reaction", flags)

    def test_marked_block_replaces_idempotently_without_touching_surroundings(self):
        original = self.team.read_text(encoding="utf-8")
        first = replace_report_block(original, "## Resumen\nPrimera versión.")
        marker = START.search(first)
        self.assertIsNotNone(marker)
        old_marker = START.search(original)
        expected_prefix = original[:old_marker.start()] if old_marker else original
        self.assertEqual(first[:marker.start()].rstrip(), expected_prefix.rstrip())
        second = replace_report_block(first, "## Resumen\nSegunda versión.")
        self.assertEqual(second.count("team-report:start"), 1)
        self.assertEqual(second.count(END), 1)
        self.assertEqual(second[:START.search(second).start()], first[:marker.start()])
        self.assertEqual(second.split(END, 1)[1], first.split(END, 1)[1])

    def test_check_rejects_missing_section_and_invented_damage(self):
        evidence = build_report(self.engine, self.profile, self.team, meta=self.meta, stats=self.stats,
                                threat_count=2)
        document = replace_report_block(self.team.read_text(encoding="utf-8"),
                                        "## Resumen\n- Ofensivo: Gardevoir Hyper Voice vs. Kingambit: "
                                        "999–999 PS (999–999 %) [asumido: fixture]")
        issues = check_report(document, evidence)
        self.assertTrue(any("13 secciones" in item for item in issues))
        self.assertTrue(any("Cifra o escenario de daño ausente" in item for item in issues))
        orphan = replace_report_block(self.team.read_text(encoding="utf-8"),
                                      "## Resumen\n999–999 PS (999–999 %) [asumido: fixture]")
        self.assertTrue(any("notación obligatoria" in item for item in check_report(orphan, evidence)))
        actual = evidence["damage_matrix"]["own_to_threat"]["Gardevoir"]["Sneasler"]["best"]
        swapped_move = replace_report_block(
            self.team.read_text(encoding="utf-8"),
            f"## Resumen\nMega Gardevoir Hyper Voice vs. Sneasler: "
            f"{actual['low_hp']}–{actual['high_hp']} PS "
            f"({actual['pct_low']}–{actual['pct_high']} %) [asumido: fixture]")
        self.assertTrue(any("Cifra o escenario" in item for item in check_report(swapped_move, evidence)))

    def test_check_accepts_nested_context_variant_from_json(self):
        variant = {"attacker": "Archaludon", "defender": "Sneasler", "move": "Electro Shot",
                   "low_hp": 120, "high_hp": 140, "pct_low": 60.0, "pct_high": 70.0}
        evidence = {"damage_matrix": {"rain_charge_variants": {"Sneasler": variant}}}
        document = replace_report_block(
            self.team.read_text(encoding="utf-8"),
            "## Resumen\nArchaludon Electro Shot vs. Sneasler: "
            "120–140 PS (60–70 %) [asumido: fixture]")
        issues = check_report(document, evidence)
        self.assertFalse(any("Cifra o escenario de daño ausente" in item for item in issues))

    def test_insertion_before_revisions_preserves_all_surrounding_bytes(self):
        original = self.team.read_text(encoding="utf-8")
        original = START.sub("", original)
        original = original.split("<!-- team-report:end -->", 1)[0]
        original += "\n## Revisión 2026-10-04\nNota exacta.\n"
        updated = replace_report_block(original, "## Resumen\nTexto.")
        start = START.search(updated)
        end = updated.index(END) + len(END)
        self.assertEqual(updated[:start.start()].rstrip(), original.split("## Revisión", 1)[0].rstrip())
        self.assertTrue(updated[end:].endswith(original[original.index("## Revisión"):]))

    def test_invalid_67_points_returns_errors_and_preserves_file(self):
        original = self.team.read_bytes()
        changed = original.replace(b"EVs: 2 HP / 32 SpA / 32 Spe", b"EVs: 3 HP / 32 SpA / 32 Spe", 1)
        self.team.write_bytes(changed)
        report = build_report(self.engine, self.profile, self.team, meta=self.meta, stats=self.stats,
                              threat_count=2)
        self.assertTrue(report["team"]["validation_errors"])
        self.assertNotIn("damage_matrix", report)
        self.assertEqual(self.team.read_bytes(), changed)


if __name__ == "__main__":
    unittest.main()


class ParsePasteItemlessHeaderTests(unittest.TestCase):
    """D5 (huecos 2026-10-28): Showdown exporta «Species» sin «@ Item» cuando el set no lleva objeto."""

    PASTE = "```\nIncineroar @ Sitrus Berry\nAbility: Intimidate\nEVs: 32 HP / 32 Atk / 2 Spe\nAdamant Nature\n- Fake Out\n\n" \
            "Hawlucha\nAbility: Unburden\nEVs: 32 Atk / 32 Spe / 2 HP\nJolly Nature\n- Acrobatics\n```\n"

    def test_set_without_item_parses_with_item_none(self):
        engine = BattleEngine.for_regulation("REG_M_C")
        sets, slots, errors = parse_paste(self.PASTE, engine)
        self.assertFalse([e for e in errors if "Cabecera" in e])
        self.assertEqual([s["species"] for s in sets], ["Incineroar", "Hawlucha"])
        self.assertIsNone(sets[1]["item"])
        self.assertIsNone(slots[1].item)
        _, _, bad = parse_paste(self.PASTE.replace("Hawlucha\n", "Ability: Unburden\n", 1), engine)
        self.assertTrue(any("Cabecera de set inválida" in e for e in bad))
