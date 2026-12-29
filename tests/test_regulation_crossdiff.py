"""Every REG_M_C -> REG_M_D difference must be listed (and classified) in tests/fixtures/reg_m_c__reg_m_d.json.

A new difference fails until it is classified there: type V = game version (patch), R = regulation (legality).
Unchanged elements must compute identically in both regulations.

    python -X utf8 -m tests.test_regulation_crossdiff   # print the current difference set
"""
import json
import unittest
import warnings
from collections import Counter
from pathlib import Path

from tools.dev.damage_calc_fixture import FIXTURE as ROLLS_FIXTURE, engine_damage
from vgc_engine.battle import BattleEngine

FIXTURE = Path(__file__).parent / "fixtures" / "reg_m_c__reg_m_d.json"
MOVE_FIELDS = ("type", "category", "power")


def engines():
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return BattleEngine.for_regulation("REG_M_C"), BattleEngine.for_regulation("REG_M_D")


def regulation_diff(c: BattleEngine, d: BattleEngine) -> dict:
    pool_added, pool_removed, move_changes = Counter(), Counter(), {}
    for species in set(c.moves) & set(d.moves):
        a, b = c.moves[species], d.moves[species]
        pool_added.update(set(b) - set(a))
        pool_removed.update(set(a) - set(b))
        for move in set(a) & set(b):
            for field in MOVE_FIELDS:
                if a[move][field] != b[move][field]:
                    move_changes.setdefault(move, {})[field] = [a[move][field], b[move][field]]
    all_c = {m for s in c.moves.values() for m in s}
    all_d = {m for s in d.moves.values() for m in s}
    for move in sorted(all_c & all_d):
        acc = [e.mechanics.effective_accuracy(move, "", "", None) for e in (c, d)]
        if acc[0] != acc[1]:
            move_changes.setdefault(move, {})["accuracy"] = acc
        chance = [e.mechanics.secondary_chance(move) for e in (c, d)]
        if chance[0] != chance[1]:
            move_changes.setdefault(move, {})["secondary_chance"] = chance
    return {
        "roster_added": sorted(set(d.pokemon) - set(c.pokemon)),
        "roster_removed": sorted(set(c.pokemon) - set(d.pokemon)),
        "roster_changed": sorted(n for n in set(c.pokemon) & set(d.pokemon) if c.pokemon[n] != d.pokemon[n]),
        "items_added": sorted(set(d.items) - set(c.items)),
        "items_removed": sorted(set(c.items) - set(d.items)),
        "moves_added": sorted(all_d - all_c),
        "moves_removed": sorted(all_c - all_d),
        "movepool_added": dict(sorted(pool_added.items())),
        "movepool_removed": dict(sorted(pool_removed.items())),
        "move_changes": dict(sorted(move_changes.items())),
    }


class RegulationCrossDiffTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c, cls.d = engines()

    def test_difference_set_is_classified(self):
        expected = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.assertEqual(regulation_diff(self.c, self.d), expected["diff"])
        changed = set(expected["diff"]["move_changes"])
        self.assertEqual(changed, set(expected["classification"]["move_changes"]),
                         "every changed move needs a classification entry")

    def test_unchanged_elements_compute_identically(self):
        changed = set(json.loads(FIXTURE.read_text(encoding="utf-8"))["diff"]["move_changes"])
        scenarios = [s for s in json.loads(Path(ROLLS_FIXTURE).read_text(encoding="utf-8"))["scenarios"]
                     if s["reg"] == "REG_M_C" and s["move"] not in changed][:200]
        self.assertGreaterEqual(len(scenarios), 200)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            for s in scenarios:
                a, b = engine_damage(self.c, s), engine_damage(self.d, s)
                self.assertEqual((a["rolls"], a["accuracy"]), (b["rolls"], b["accuracy"]), s["id"])


if __name__ == "__main__":
    print(json.dumps(regulation_diff(*engines()), ensure_ascii=False, indent=1))
