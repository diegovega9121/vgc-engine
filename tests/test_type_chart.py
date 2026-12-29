"""The complete Gen 6+ type chart is a critical calculation invariant."""

from __future__ import annotations

import unittest

from vgc_engine import builds, context
from vgc_engine.battle import TYPE_CHART, TYPES, effectiveness_buckets


_CANONICAL_CHART = """1 1 1 1 1 1 1 1 1 1 1 1 .5 0 1 1 .5 1
1 .5 .5 1 2 2 1 1 1 1 1 2 .5 1 .5 1 2 1
1 2 .5 1 .5 1 1 1 2 1 1 1 2 1 .5 1 1 1
1 1 2 .5 .5 1 1 1 0 2 1 1 1 1 .5 1 1 1
1 .5 2 1 .5 1 1 .5 2 .5 1 .5 2 1 .5 1 .5 1
1 .5 .5 1 2 .5 1 1 2 2 1 1 1 1 2 1 .5 1
2 1 1 1 1 2 1 .5 1 .5 .5 .5 2 0 1 2 2 .5
1 1 1 1 2 1 1 .5 .5 1 1 1 .5 .5 1 1 0 2
1 2 1 2 .5 1 1 2 1 0 1 .5 2 1 1 1 2 1
1 1 1 .5 2 1 2 1 1 1 1 2 .5 1 1 1 .5 1
1 1 1 1 1 1 2 2 1 1 .5 1 1 1 1 0 .5 1
1 .5 1 1 2 1 .5 .5 1 .5 2 1 1 .5 1 2 .5 .5
1 2 1 1 1 2 .5 1 .5 2 1 2 1 1 1 1 .5 1
0 1 1 1 1 1 1 1 1 1 2 1 1 2 1 .5 1 1
1 1 1 1 1 1 1 1 1 1 1 1 1 1 2 1 .5 0
1 1 1 1 1 1 .5 1 1 1 2 1 1 2 1 .5 1 .5
1 .5 .5 .5 1 2 1 1 1 1 1 1 2 1 1 1 .5 2
1 .5 1 1 1 1 2 .5 1 1 1 1 1 1 2 2 .5 1"""


class TypeChartTests(unittest.TestCase):
    def test_all_324_cells_match_the_canonical_gen_six_plus_chart(self) -> None:
        expected_rows = tuple(tuple(float(value) for value in row.split()) for row in _CANONICAL_CHART.splitlines())
        self.assertEqual(len(TYPES), len(expected_rows))
        for attacker, expected_row in zip(TYPES, expected_rows):
            with self.subTest(attacker=attacker):
                self.assertEqual(len(TYPES), len(expected_row))
                self.assertEqual(expected_row, tuple(TYPE_CHART[attacker][defender] for defender in TYPES))

    def test_types_are_the_single_shared_tuple(self) -> None:
        self.assertIs(TYPES, builds.TYPES)
        self.assertIs(context.TYPES, builds.TYPES)

    def test_effectiveness_buckets_groups_all_four_tiers_for_water_ground(self) -> None:
        buckets = effectiveness_buckets(("Water", "Ground"))
        self.assertEqual(["Grass"], buckets["weaknesses"]["x4"])
        self.assertEqual([], buckets["weaknesses"]["x2"])
        self.assertEqual(["Fire", "Poison", "Rock", "Steel"], buckets["resistances"]["x0_5"])
        self.assertEqual([], buckets["resistances"]["x0_25"])
        self.assertEqual(["Electric"], buckets["immunities"])


if __name__ == "__main__":
    unittest.main()
