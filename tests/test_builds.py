"""Stat Point and nature rules shared by BattleEngine and team_rules."""

from __future__ import annotations

import unittest

from vgc_engine.builds import NATURES, nature_modifiers, stat_point_errors


class StatPointErrorsTests(unittest.TestCase):
    def test_partial_allocation_is_valid_by_default(self) -> None:
        self.assertEqual([], stat_point_errors({"hp": 4}))

    def test_partial_allocation_fails_when_full_budget_required(self) -> None:
        self.assertEqual(
            ["4 Stat Points; expected 66"],
            stat_point_errors({"hp": 4}, require_full_budget=True),
        )

    def test_custom_budget_and_cap_are_honored(self) -> None:
        self.assertEqual([], stat_point_errors({"atk": 40}, budget=40, cap=40, require_full_budget=True))
        self.assertEqual(
            ["Stat Points over the 10 cap: {'atk': 40}"],
            stat_point_errors({"atk": 40}, budget=40, cap=10),
        )

    def test_unknown_negative_and_non_integer_keys_are_reported(self) -> None:
        errors = stat_point_errors({"hp": -1, "spe": 4.5, "focus": 1})
        self.assertEqual(
            [
                "unknown Stat Point keys: focus",
                "non-integer Stat Points: {'spe': 4.5}",
                "negative Stat Points: {'hp': -1}",
            ],
            errors,
        )


class NatureModifiersTests(unittest.TestCase):
    def test_nature_modifiers_cover_all_25_natures(self) -> None:
        for name in NATURES:
            nature_modifiers(name)  # must not raise

    def test_neutral_nature_has_no_modifiers(self) -> None:
        self.assertEqual({}, nature_modifiers("Hardy"))

    def test_modest_boosts_special_attack_and_lowers_attack(self) -> None:
        self.assertEqual({"spa": 1.1, "atk": 0.9}, nature_modifiers("Modest"))

    def test_unknown_nature_raises(self) -> None:
        with self.assertRaises(ValueError):
            nature_modifiers("NotANature")

    def test_none_nature_returns_empty(self) -> None:
        self.assertEqual({}, nature_modifiers(None))


if __name__ == "__main__":
    unittest.main()
