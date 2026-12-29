"""P2-4: a regulation without STATS.json fails clearly (exit 2); team_report runs without META.json, with a warning."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from tools import findings_audit, team_report
from vgc_engine.battle import BattleEngine

PASTE = '```\nIncineroar @ Sitrus Berry\nAbility: Intimidate\nLevel: 50\nEVs: 32 HP / 32 Atk / 2 Spe\nAdamant Nature\n- Fake Out\n- Flare Blitz\n- Parting Shot\n- Protect\n\nArchaludon @ Leftovers\nAbility: Stamina\nLevel: 50\nEVs: 32 HP / 32 Atk / 2 Spe\nModest Nature\n- Electro Shot\n- Dragon Pulse\n- Flash Cannon\n- Protect\n\nPelipper @ Focus Sash\nAbility: Drizzle\nLevel: 50\nEVs: 32 HP / 32 Atk / 2 Spe\nModest Nature\n- Hurricane\n- Weather Ball\n- Tailwind\n- Protect\n\nKingambit @ Black Glasses\nAbility: Defiant\nLevel: 50\nEVs: 32 HP / 32 Atk / 2 Spe\nAdamant Nature\n- Kowtow Cleave\n- Sucker Punch\n- Iron Head\n- Protect\n\nFarigiraf @ Mental Herb\nAbility: Armor Tail\nLevel: 50\nEVs: 32 HP / 32 Atk / 2 Spe\nQuiet Nature\n- Hyper Voice\n- Psychic\n- Trick Room\n- Protect\n\nRillaboom @ Miracle Seed\nAbility: Grassy Surge\nLevel: 50\nEVs: 32 HP / 32 Atk / 2 Spe\nAdamant Nature\n- Fake Out\n- Grassy Glide\n- Wood Hammer\n- Protect\n```\n'


class MissingReportsTests(unittest.TestCase):
    def _exit_code(self, main, argv):
        with contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit) as raised:
            main(argv)
        return raised.exception.code, err.getvalue()

    def test_findings_audit_without_stats(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = {**team_report.load_profile("REG_M_D"), "folder": tmp}   # no replays/STATS.json there
            (Path(tmp) / "REG_M_D.json").write_text(json.dumps(profile), encoding="utf-8")
            code, err = self._exit_code(findings_audit.main, ["--regulation", "REG_M_D", "--profiles-dir", tmp,
                                                              "--json", str(Path(tmp) / "a.json")])
        self.assertEqual(code, 2)
        self.assertIn("replay_stats.py", err)

    def test_team_report_without_meta_warns(self):
        profile = dict(team_report.load_profile("REG_M_C"))
        with tempfile.TemporaryDirectory() as tmp:
            profile["meta_dir"] = tmp   # no META.json there
            team = Path(tmp) / "team.md"
            team.write_text(PASTE, encoding="utf-8")
            result = team_report.build_report(BattleEngine.for_regulation("REG_M_C"), profile, team,
                                              threat_count=3, stats={})
        self.assertEqual(result["team"]["validation_errors"], [])
        self.assertTrue(any("Sin META.json" in w for w in result["warnings"]))


if __name__ == "__main__":
    unittest.main()
