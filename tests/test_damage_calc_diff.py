"""Differential test: the engine's 16 rolls against @smogon/calc (Champions) frozen in a fixture.

Regenerate with tools/dev/damage_calc_fixture.py (needs Node + damage-calc outside the repo).
A mismatch is accepted only when ``divergence_reason`` names an effect damage-calc models differently
(documented in docs/BATTLE_MECHANICS.md); every other mismatch counts against the exact rate.
"""
import json
import unittest
import warnings
from collections import Counter
from pathlib import Path

from tools.dev.damage_calc_fixture import FIXTURE, engine_damage
from vgc_engine.battle import BattleEngine

MIN_EXACT_RATE = 0.995   # of scenarios without a known divergence (fase 2: 4096 modifier chain)


def divergence_reason(s: dict) -> str | None:
    """Why damage-calc@eb9c8c1 (Champions) cannot agree with the engine on this scenario, if it cannot."""
    attacker, defender = s["attacker"], s["defender"]
    if attacker["item"] in {"Choice Band", "Choice Specs"}:
        return "damage-calc Champions does not model Choice Band/Specs"
    if defender["item"] == "Assault Vest" and s["category"] == "Special":
        return "damage-calc Champions does not model Assault Vest"
    if "Rivalry" in s["dc_desc"]:
        return "Rivalry: damage-calc assumes the same gender; the engine has no gender"
    if s["move"] == "Payback":
        return "Payback: damage-calc assumes the target moved first (100 BP)"
    if "Castform" in attacker["species"] or "Castform" in defender["species"]:
        return "Forecast: damage-calc resets Castform's form from the weather"
    if attacker["ability"] in {"Protean", "Libero"}:
        return "Protean/Libero: damage-calc gives STAB on every move"
    return None


def compare(fixture: Path = FIXTURE) -> tuple[list[dict], Counter, Counter]:
    data = json.loads(fixture.read_text(encoding="utf-8"))
    engines = {}
    mismatches, total, exact = [], Counter(), Counter()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for s in data["scenarios"]:
            if s["reg"] not in engines:
                engines[s["reg"]] = BattleEngine.for_regulation(s["reg"])
            engine = engines[s["reg"]]
            rolls = sorted(engine_damage(engine, s)["rolls"])
            total[s["feature"]] += 1
            if rolls == s["dc_rolls"]:
                exact[s["feature"]] += 1
            elif divergence_reason(s):
                total[s["feature"]] -= 1   # known divergence: excluded from the rate
            else:
                mismatches.append({"id": s["id"], "feature": s["feature"], "engine": rolls, "dc": s["dc_rolls"],
                                   "desc": s["dc_desc"]})
    return mismatches, total, exact


class DamageCalcDifferentialTests(unittest.TestCase):
    def test_rolls_match_damage_calc(self):
        mismatches, total, exact = compare()
        rate = sum(exact.values()) / sum(total.values())
        detail = "\n".join(f"  {f}: {exact[f]}/{n}" for f, n in sorted(total.items()))
        self.assertGreaterEqual(rate, MIN_EXACT_RATE, f"exact {rate:.3f}\n{detail}\nfirst: {mismatches[:3]}")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Compare the engine with a frozen Champions damage-calc fixture.")
    parser.add_argument("limit", type=int, nargs="?", default=0, help="number of mismatches to print")
    parser.add_argument("--fixture", type=Path, default=FIXTURE)
    args = parser.parse_args()
    mismatches, total, exact = compare(args.fixture)
    print(f"exact {sum(exact.values())}/{sum(total.values())}")
    for feature, n in sorted(total.items()):
        print(f"  {feature:18s} {exact[feature]:4d}/{n}")
    for m in mismatches[:args.limit]:
        print(json.dumps(m, ensure_ascii=False))
