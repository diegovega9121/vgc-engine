"""Acceptance cases, in REG_M_C and REG_M_D.

The oracle is written by hand with fractions.Fraction from @smogon/calc@eb9c8c1 (Champions) rolls, pasted below;
it does not call the engine. Critical hit 1/24 (gen 9 stage 0), Rock Slide accuracy 90/95 and flinch 30/20 (M-C/M-D).
"""
import unittest
import warnings
from collections import defaultdict
from fractions import Fraction

from vgc_engine.analysis.team import optimize_stat_points
from vgc_engine.battle import BattleEngine
from vgc_engine.turn_distribution import turn_outcomes

warnings.simplefilter("ignore", DeprecationWarning)
CRIT = Fraction(1, 24)
ROCK_SLIDE = {"REG_M_C": (Fraction(90, 100), Fraction(3, 10)), "REG_M_D": (Fraction(95, 100), Fraction(1, 5))}
DC = {  # (normal rolls, critical rolls) from damage-calc, Doubles (Rock Slide hits two targets)
    "rock_slide_ninetales": ([82, 84, 84, 86, 86, 88, 88, 90, 90, 92, 92, 94, 94, 96, 96, 98],
                             [124, 124, 126, 128, 128, 130, 132, 134, 134, 136, 138, 140, 140, 142, 144, 146]),
    "rock_slide_farigiraf": ([43, 43, 44, 44, 45, 45, 46, 46, 47, 47, 48, 48, 49, 49, 50, 51],
                             [64, 65, 66, 66, 67, 68, 69, 69, 70, 71, 72, 72, 73, 74, 75, 76]),
    "iron_head_farigiraf": ([103, 105, 106, 108, 108, 109, 111, 112, 114, 115, 115, 117, 118, 120, 121, 123],
                            [156, 157, 160, 162, 163, 165, 166, 169, 171, 172, 174, 177, 178, 180, 181, 184]),
    "draco_meteor_farigiraf": ([159, 160, 162, 165, 166, 168, 169, 172, 174, 175, 177, 180, 181, 183, 184, 187],
                               [237, 240, 243, 246, 249, 252, 255, 258, 259, 262, 265, 268, 271, 274, 277, 280]),
    "adamant_rock_slide_farigiraf_crit": [71, 72, 73, 73, 74, 75, 76, 77, 78, 78, 79, 80, 81, 82, 83, 84],
}
FAST_GARCHOMP = {"nature": "Jolly", "stat_points": {"atk": 32, "spe": 32}}


def p_at_least(rolls, hp):
    normal, critical = rolls
    return ((1 - CRIT) * Fraction(sum(d >= hp for d in normal), 16)
            + CRIT * Fraction(sum(d >= hp for d in critical), 16))


def hit_pmf(rolls, accuracy):
    out = defaultdict(Fraction, {0: 1 - accuracy})
    for weight, values in ((1 - CRIT, rolls[0]), (CRIT, rolls[1])):
        for d in values:
            out[d] += accuracy * weight / 16
    return out


class AcceptanceTests(unittest.TestCase):
    def regs(self):
        for reg in ROCK_SLIDE:
            with self.subTest(regulation=reg):
                yield reg, BattleEngine.for_regulation(reg)

    def mon(self, e, name, side, slot, hp=None, **kw):
        return {"pokemon": e.create_pokemon(name, **kw), "side": side, "slot": slot, "current_hp": hp}

    def test_1_ohko_with_accuracy_and_critical(self):
        for reg, e in self.regs():
            accuracy, _ = ROCK_SLIDE[reg]
            r = turn_outcomes(e, [self.mon(e, "Garchomp", 0, 0, **FAST_GARCHOMP), self.mon(e, "Ninetales", 1, 0, hp=90),
                                  self.mon(e, "Kingambit", 1, 1)], [{"side": 0, "slot": 0, "move": "Rock Slide"}])
            expected = accuracy * p_at_least(DC["rock_slide_ninetales"], 90)
            self.assertEqual(Fraction(r["actives"][1]["fainted"]["exact"]), expected)
            self.assertEqual(r["analysis"]["exactness"], "EXACT")

    def test_2_hp_after_two_attacks(self):
        results = []
        for reg, e in self.regs():
            r = turn_outcomes(e, [self.mon(e, "Kingambit", 0, 0, nature="Adamant", stat_points={"atk": 32}),
                                  self.mon(e, "Archaludon", 0, 1, nature="Modest", stat_points={"spa": 32}),
                                  self.mon(e, "Farigiraf", 1, 0)],
                              [{"side": 0, "slot": 0, "move": "Iron Head", "target": [1, 0]},
                               {"side": 0, "slot": 1, "move": "Draco Meteor", "target": [1, 0]}])
            expected = defaultdict(Fraction)
            for a, p in hit_pmf(DC["iron_head_farigiraf"], Fraction(1)).items():
                for b, q in hit_pmf(DC["draco_meteor_farigiraf"], Fraction(9, 10)).items():
                    expected[max(0, 195 - a - b)] += p * q
            got = {int(hp): Fraction(p) for hp, p in r["actives"][2]["hp"].items()}
            self.assertEqual(got, {hp: p for hp, p in expected.items() if p})
            self.assertEqual(r["analysis"]["exactness"], "EXACT")
            results.append(r["actives"][2]["hp"])
        self.assertEqual(results[0], results[1])

    def test_3_survive_and_act(self):
        for reg, e in self.regs():
            accuracy, flinch = ROCK_SLIDE[reg]
            r = turn_outcomes(e, [self.mon(e, "Garchomp", 0, 0, **FAST_GARCHOMP), self.mon(e, "Farigiraf", 1, 0, hp=60),
                                  self.mon(e, "Kingambit", 1, 1)],
                              [{"side": 0, "slot": 0, "move": "Rock Slide"},
                               {"side": 1, "slot": 0, "move": "Psyshock", "target": [0, 0]}])
            survive = 1 - p_at_least(DC["rock_slide_farigiraf"], 60)
            expected = (1 - accuracy) + accuracy * survive * (1 - flinch)
            self.assertEqual(Fraction(r["actives"][1]["moved"]["exact"]), expected)

    def test_4_flinch_on_one_or_both_foes(self):
        for reg, e in self.regs():
            accuracy, flinch = ROCK_SLIDE[reg]
            r = turn_outcomes(e, [self.mon(e, "Garchomp", 0, 0, **FAST_GARCHOMP), self.mon(e, "Farigiraf", 1, 0),
                                  self.mon(e, "Kingambit", 1, 1)],
                              [{"side": 0, "slot": 0, "move": "Rock Slide"},
                               {"side": 1, "slot": 0, "move": "Psyshock", "target": [0, 0]},
                               {"side": 1, "slot": 1, "move": "Iron Head", "target": [0, 0]}])
            p = accuracy * flinch   # neither foe can faint: max critical rolls 76 < 195 and 24 < 175
            combos = defaultdict(Fraction)
            for key, value in r["flinch_combinations"].items():
                combos[key.count("+") + bool(key)] += Fraction(value)
            self.assertEqual(dict(combos), {0: (1 - p) ** 2, 1: 2 * p * (1 - p), 2: p ** 2})

    def test_5_optimal_stat_points_with_survival(self):
        for reg, e in self.regs():
            r = optimize_stat_points(e, {"species": "Farigiraf"}, ["hp", "def"], [
                {"kind": "survive", "attacker": {"species": "Garchomp", "nature": "Adamant", "stat_points": {"atk": 32}},
                 "move": "Rock Slide", "critical": True, "min_probability": 0.95},
                {"kind": "survive", "attacker": {"species": "Kingambit", "nature": "Adamant", "stat_points": {"atk": 32}},
                 "move": "Iron Head", "min_probability": 1}])
            # Oracle: at 0 HP / 0 Def SP the highest critical rolls (84 and 184) stay below 195 HP.
            self.assertLess(max(DC["adamant_rock_slide_farigiraf_crit"]), 195)
            self.assertLess(max(DC["iron_head_farigiraf"][1]), 195)
            self.assertEqual(r["best"]["total"], 0)


    def test_5b_nontrivial_survival_matches_independent_oracle(self):
        # damage-calc@eb9c8c1, maximum critical Iron Head rolls for Def 0..32.
        max_rolls = [239, 235, 234, 230, 227, 224, 224, 222, 218, 216, 216, 212, 211, 211,
                     207, 204, 204, 200, 199, 199, 195, 195, 192, 188, 188, 187, 187, 183,
                     183, 181, 181, 177, 177]
        oracle = min(hp + defense for hp in range(33) for defense, high in enumerate(max_rolls) if 195 + hp > high)
        self.assertGreater(oracle, 0)
        for reg, e in self.regs():
            result = optimize_stat_points(e, {"species": "Farigiraf"}, ["hp", "def"], [{
                "kind": "survive", "move": "Iron Head", "critical": True,
                "attacker": {"species": "Kingambit", "nature": "Adamant", "item": "Life Orb", "stat_points": {"atk": 32}},
            }], natures=["Hardy"])
            self.assertEqual(result["best"]["total"], oracle)


if __name__ == "__main__":
    unittest.main()
