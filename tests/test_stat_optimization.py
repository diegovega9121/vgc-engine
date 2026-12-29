"""Phase 5: probabilistic Stat Point optimization."""
import asyncio
import json
import unittest
import warnings
from fractions import Fraction
from itertools import product

from tools import mcp_server
from vgc_engine.analysis.team import optimize_stat_points, stat_requirement
from vgc_engine.battle import BattleEngine
from vgc_engine.context import BattleContext

warnings.simplefilter("ignore", DeprecationWarning)
E = BattleEngine.for_regulation("REG_M_C")
GARCHOMP = {"species": "Garchomp", "nature": "Adamant", "stat_points": {"atk": 32}, "item": "Life Orb"}
SURVIVE = [{"kind": "survive", "attacker": GARCHOMP, "move": "Rock Slide", "critical": True, "min_probability": 0.95},
           {"kind": "survive", "attacker": GARCHOMP, "move": "Earthquake", "critical": True, "min_probability": 1}]


def survives(nature, hp, defense):
    mon = E.create_pokemon("Farigiraf", nature=nature, stat_points={"hp": hp, "def": defense})
    attacker = E.create_pokemon("Garchomp", nature="Adamant", stat_points={"atk": 32}, item="Life Orb")
    return all(1 - Fraction(E.damage(attacker, mon, c["move"], critical=True)["ko_probability_exact"])
               >= Fraction(str(c["min_probability"])) for c in SURVIVE)


class StatOptimizationTests(unittest.TestCase):
    def test_foul_play_can_make_more_attack_worse(self):
        engine = BattleEngine.for_regulation("REG_M_D")
        goal = {"kind": "survive", "attacker": {"species": "Sableye"}, "move": "Foul Play", "min_probability": 0.5}
        result = optimize_stat_points(engine, {"species": "Gengar"}, ["atk"], [goal], ["Hardy"])
        self.assertTrue(result["reachable"])
        self.assertEqual(result["best"]["stat_points"], {"atk": 0})
        self.assertEqual(result["best"]["constraints"][0]["probability"], "115/128")

    def test_nature_can_affect_a_stat_not_being_optimized(self):
        engine = BattleEngine.for_regulation("REG_M_D")
        goal = {"kind": "survive", "attacker": {"species": "Sableye"}, "move": "Foul Play", "min_probability": 0.95}
        result = optimize_stat_points(engine, {"species": "Gengar"}, ["hp"], [goal], ["Hardy", "Timid"])
        self.assertEqual(result["best"]["nature"], "Timid")
        self.assertEqual(result["best"]["total"], 0)

    def test_gyro_ball_can_make_more_speed_worse(self):
        engine = BattleEngine.for_regulation("REG_M_D")
        goal = {"kind": "ko", "target": {"species": "Alakazam", "stat_points": {"spe": 32}},
                "move": "Gyro Ball", "min_probability": "1/48"}
        result = optimize_stat_points(engine, {"species": "Steelix"}, ["spe"], [goal], ["Hardy"])
        self.assertEqual(result["best"]["stat_points"], {"spe": 0})
        self.assertEqual(result["best"]["constraints"][0]["probability"], "1/48")

    def test_pareto_front_matches_brute_force_for_competing_goals(self):
        engine = BattleEngine.for_regulation("REG_M_D")
        attacker = engine.create_pokemon("Sableye")
        target = engine.create_pokemon("Alakazam")
        fixed = {"spa": 32, "spd": 24}
        damage_goals = [
            {"kind": "survive", "attacker": {"species": "Sableye"}, "move": "Foul Play", "min_probability": 0.5},
            {"kind": "ko", "target": {"species": "Alakazam"}, "move": "Shadow Claw", "min_probability": 0.25},
        ]
        for stats in (["atk"], ["hp", "atk"], ["hp", "atk", "spe"]):
            with self.subTest(stats=stats):
                speed_goals = [
                    {"kind": "outspeed", "target": 130},
                    {"kind": "outspeed", "target": 132, "context": BattleContext(trick_room=True)},
                ] if "spe" in stats else []
                result = optimize_stat_points(engine, {"species": "Gengar", "stat_points": fixed},
                                              stats, damage_goals + speed_goals, ["Hardy"])
                self.assertGreater(len(result["front"]), 0)
                feasible = set()
                for values in product(range(11), repeat=len(stats)):
                    if sum(values) > 10:
                        continue
                    candidate = engine.create_pokemon("Gengar", stat_points={**fixed, **dict(zip(stats, values))})
                    if speed_goals and not 130 < candidate.stat("spe") < 132:
                        continue
                    survival = 1 - Fraction(engine.damage(attacker, candidate, "Foul Play")["ko_probability_exact"])
                    ko = Fraction(engine.damage(candidate, target, "Shadow Claw")["ko_probability_exact"])
                    margin = min(survival - Fraction(1, 2), ko - Fraction(1, 4))
                    if margin >= 0:
                        feasible.add((sum(values), margin))
                expected = {(cost, margin) for cost, margin in feasible
                            if not any(c <= cost and p >= margin and (c, p) != (cost, margin) for c, p in feasible)}
                self.assertEqual({(row["total"], Fraction(row["margin"])) for row in result["front"]}, expected)
                self.assertEqual(result["best"]["total"], min(cost for cost, _ in expected))

    def test_mcp_returns_the_nonmonotonic_optimum_and_preserves_legacy_mode(self):
        solve = mcp_server.vgc_spread_benchmark
        optimized = mcp_server.SpreadBenchmarkInput(
            regulation_id="REG_M_D", build={"species": "Gengar"}, stats=["atk"], natures=["Hardy"],
            constraints=[{"kind": "survive", "attacker": {"species": "Sableye"},
                          "move": "Foul Play", "min_probability": 0.5}],
        )
        output = json.loads(asyncio.run(solve(optimized)))
        self.assertEqual(output["best"]["stat_points"], {"atk": 0})
        self.assertEqual(output["analysis"]["exactness"], "EXACT")
        legacy = mcp_server.SpreadBenchmarkInput(
            regulation_id="REG_M_C", build={"species": "Kingambit", "nature": "Adamant"},
            stat="spe", kind="outspeed", target=100,
        )
        output = json.loads(asyncio.run(solve(legacy)))
        expected = stat_requirement(E, {"species": "Kingambit", "nature": "Adamant"}, "spe",
                                    {"kind": "outspeed", "target": 100})
        self.assertEqual(output["required_points"], expected["required_points"])

    def test_matches_brute_force_minimum(self):
        result = optimize_stat_points(E, {"species": "Farigiraf"}, ["hp", "def"], SURVIVE, natures=["Bold", "Adamant"])
        for nature in ("Bold", "Adamant"):
            with self.subTest(nature=nature):
                brute = next(total for total in range(65) for hp in range(min(total, 32) + 1)
                             if total - hp <= 32 and survives(nature, hp, total - hp))
                one_nature = optimize_stat_points(E, {"species": "Farigiraf"}, ["hp", "def"],
                                                 SURVIVE, natures=[nature])
                self.assertEqual(one_nature["best"]["total"], brute)
        self.assertEqual(result["best"]["nature"], "Bold")

    def test_front_is_minimal_per_first_stat(self):
        result = optimize_stat_points(E, {"species": "Farigiraf"}, ["hp", "def"], SURVIVE, natures=["Adamant"])
        for row in result["front"]:
            hp, defense = row["stat_points"]["hp"], row["stat_points"]["def"]
            self.assertTrue(survives("Adamant", hp, defense))
            if defense:
                self.assertFalse(survives("Adamant", hp, defense - 1))

    def test_single_stat_outspeed_matches_stat_requirement(self):
        build = {"species": "Kingambit", "nature": "Adamant"}
        goal = {"kind": "outspeed", "target": 100}
        old = stat_requirement(E, build, "spe", goal)
        new = optimize_stat_points(E, build, ["spe"], [goal], natures=["Adamant"])
        self.assertEqual(new["best"]["stat_points"]["spe"], old["required_points"])

    def test_ko_probability_constraint(self):
        result = optimize_stat_points(E, {"species": "Garchomp", "nature": "Adamant"}, ["atk"],
                                      [{"kind": "ko", "target": {"species": "Incineroar"}, "move": "Stomping Tantrum",
                                        "min_probability": 0.5}], natures=["Adamant"])
        atk = result["best"]["stat_points"]["atk"]
        attacker = lambda points: E.create_pokemon("Garchomp", nature="Adamant", stat_points={"atk": points})
        ko = lambda points: Fraction(E.damage(attacker(points), E.create_pokemon("Incineroar"),
                                              "Stomping Tantrum")["ko_probability_exact"])
        self.assertGreaterEqual(ko(atk), Fraction(1, 2))
        self.assertLess(ko(atk - 1), Fraction(1, 2))


if __name__ == "__main__":
    unittest.main()
