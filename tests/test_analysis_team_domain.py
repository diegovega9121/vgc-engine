import unittest

from vgc_engine.analysis import team
from tools import team_report
from vgc_engine.battle import BattleEngine
from vgc_engine.context import BattleContext


class TeamAnalysisDomainTests(unittest.TestCase):
    def test_adapter_reexports_pure_analysis(self):
        for name in ("team_stats", "type_matrix", "damage_matrix", "speed_matrix",
                     "_single_stat_requirement", "spread_derivation", "select_threats",
                     "_dominant", "_threat_mon"):
            self.assertIs(getattr(team_report, name), getattr(team, name))

    def test_answer_counts_come_from_distinct_member_cells(self):
        engine = BattleEngine.for_regulation("REG_M_C")
        sets = [{"species": species, "stat_points": {}, "nature": None, "item": None,
                 "ability": None, "moves": moves, "mega_stone": False}
                for species, moves in (("Blastoise", ["Surf", "Aura Sphere"]),
                                       ("Garchomp", ["Earthquake", "Dragon Claw"]))]
        threat = {"species": "Incineroar", "dominant_set": None, "ladder_seen": {}}
        matrix, _ = team.damage_matrix(engine, sets, [threat])
        enemy = team._threat_mon(engine, threat)
        all_results = [[engine.damage(engine.create_pokemon(entry["species"]), enemy, move,
                                      context=BattleContext(), targets_alive=2)
                        for move in entry["moves"]] for entry in sets]
        self.assertEqual({"possible_2hko": sum(any(2 * row["high"] >= enemy.stat("hp") for row in results)
                                                   for results in all_results),
                          "possible_ohko": sum(any(row["possible_ohko"] for row in results)
                                               for results in all_results)},
                         matrix["answers_per_threat"]["Incineroar"])


if __name__ == "__main__":
    unittest.main()
