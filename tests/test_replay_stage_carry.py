"""P2-3: replay state follows Baton Pass (stages pass to the replacement) and White Herb (drops cleared)."""

import unittest

from vgc_engine.replay_state import BattleState


class ReplayStageCarryTests(unittest.TestCase):
    def test_baton_pass_hands_over_stages(self):
        s = BattleState()
        s.apply_lines([
            "|switch|p1a: Espathra|Espathra, L50|100/100",
            "|-boost|p1a: Espathra|spa|2",
            "|switch|p1a: Archaludon|Archaludon, L50|100/100|[from] Baton Pass",
        ])
        self.assertEqual(s.active["p1a"].boosts, {"spa": 2})

    def test_plain_switch_resets_stages(self):
        s = BattleState()
        s.apply_lines([
            "|switch|p1a: Espathra|Espathra, L50|100/100",
            "|-boost|p1a: Espathra|spa|2",
            "|switch|p1a: Archaludon|Archaludon, L50|100/100",
        ])
        self.assertFalse(any(s.active["p1a"].boosts.values()))

    def test_white_herb_clears_only_drops(self):
        s = BattleState()
        s.apply_lines([
            "|switch|p1a: Sneasler|Sneasler, L50|100/100",
            "|-boost|p1a: Sneasler|spe|1",
            "|-unboost|p1a: Sneasler|atk|1",
            "|-enditem|p1a: Sneasler|White Herb",
            "|-clearnegativeboost|p1a: Sneasler|[silent]",
        ])
        self.assertEqual({k: v for k, v in s.active["p1a"].boosts.items() if v}, {"spe": 1})


if __name__ == "__main__":
    unittest.main()
