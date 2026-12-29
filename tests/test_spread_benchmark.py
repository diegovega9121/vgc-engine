"""Stat Point thresholds are checked against the public calculators."""

import asyncio
import json
import unittest

from tools import mcp_server
from vgc_engine.analysis.team import stat_requirement
from vgc_engine.battle import BattleEngine
from vgc_engine.context import BattleContext
from vgc_engine.speed import effective_speed


class SpreadBenchmarkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.for_regulation("REG_M_C")

    def test_outspeed_threshold_and_budget_limit(self):
        build = {"species": "Incineroar", "nature": None, "stat_points": {}, "item": None, "ability": None}
        target = self.engine.create_pokemon("Blastoise")
        result = stat_requirement(self.engine, build, "spe", {"kind": "outspeed", "target": target,
                                                                  "context": BattleContext()})
        n = result["required_points"]
        self.assertTrue(result["reachable"])
        self.assertIsNotNone(n)
        self.assertGreater(n, 0)
        at_n = self.engine.create_pokemon("Incineroar", stat_points={"spe": n})
        before = self.engine.create_pokemon("Incineroar", stat_points={"spe": n - 1})
        self.assertGreater(effective_speed(at_n), effective_speed(target))
        self.assertLessEqual(effective_speed(before), effective_speed(target))
        constrained = dict(build, stat_points={"hp": 32, "atk": 32})
        limited = stat_requirement(self.engine, constrained, "spe", {"kind": "outspeed", "target": target})
        self.assertFalse(limited["reachable"])
        self.assertIsNone(limited["required_points"])

    def test_survive_and_ko_match_damage(self):
        attacker = {"species": "Mega Garchomp Z", "nature": None, "stat_points": {},
                    "item": None, "ability": None}
        defender = {"species": "Blastoise", "nature": None, "stat_points": {},
                    "item": None, "ability": None}
        survive = stat_requirement(self.engine, defender, "hp", {"kind": "survive", "attacker": attacker,
                                                                         "move": "Earthquake", "roll": "high"})
        self.assertTrue(survive["reachable"])
        if survive["reachable"]:
            n = survive["required_points"]
            mon = self.engine.create_pokemon("Blastoise", stat_points={"hp": n})
            foe = self.engine.create_pokemon("Mega Garchomp Z")
            self.assertLess(self.engine.damage(foe, mon, "Earthquake")["high"], mon.stat("hp"))
            if n:
                prev = self.engine.create_pokemon("Blastoise", stat_points={"hp": n - 1})
                self.assertGreaterEqual(self.engine.damage(foe, prev, "Earthquake")["high"], prev.stat("hp"))
        candidates = [("Incineroar", "Darkest Lariat", "Gardevoir"),
                      ("Blastoise", "Hydro Pump", "Incineroar"),
                      ("Mega Garchomp Z", "Earthquake", "Incineroar")]
        found = None
        for species, move, target_name in candidates:
            attack_stat = "spa" if move == "Hydro Pump" else "atk"
            for hp in (0, 16, 32):
                target_build = dict(defender, species=target_name, stat_points={"hp": hp})
                attacker_build = dict(attacker, species=species)
                ko = stat_requirement(self.engine, attacker_build, attack_stat,
                                      {"kind": "ko", "target": target_build, "move": move,
                                       "hits": 2, "guaranteed": True})
                if ko["reachable"] and ko["required_points"] > 0:
                    found = (species, move, target_name, hp, attack_stat, ko["required_points"])
                    break
            if found:
                break
        self.assertIsNotNone(found)
        species, move, target_name, hp, attack_stat, n = found
        mon = self.engine.create_pokemon(species, stat_points={attack_stat: n})
        target = self.engine.create_pokemon(target_name, stat_points={"hp": hp})
        self.assertGreaterEqual(2 * self.engine.damage(mon, target, move)["low"], target.stat("hp"))
        prev = self.engine.create_pokemon(species, stat_points={attack_stat: n - 1})
        self.assertLess(2 * self.engine.damage(prev, target, move)["low"], target.stat("hp"))

    def test_mcp_contract(self):
        result = json.loads(asyncio.run(mcp_server.vgc_spread_benchmark(mcp_server.SpreadBenchmarkInput(
            build=mcp_server.BenchmarkBuildInput(name="Incineroar"), stat="spe", kind="outspeed",
            target=mcp_server.BenchmarkBuildInput(name="Blastoise"),
        ))))
        self.assertEqual("spe", result["stat"])
        self.assertIn("decisive_calculation", result)
        self.assertTrue(result["reachable"])
        survival = json.loads(asyncio.run(mcp_server.vgc_spread_benchmark(mcp_server.SpreadBenchmarkInput(
            build=mcp_server.BenchmarkBuildInput(name="Blastoise"), stat="hp", kind="survive",
            attacker=mcp_server.BenchmarkBuildInput(name="Mega Garchomp Z"),
            move="Earthquake", roll="high",
        ))))
        self.assertTrue(survival["reachable"])
        self.assertEqual("high", survival["decisive_calculation"]["at_threshold"]["roll"])


if __name__ == "__main__":
    unittest.main()
