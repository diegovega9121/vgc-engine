"""P2-1: Transform / Imposter in the replay audit: the copy takes the target's stats except HP, its moves and stages."""

import unittest

from vgc_engine.battle import BattleEngine
from vgc_engine.context import BattleContext
from vgc_engine.damage_observation import extract_hits
from vgc_engine.damage_reconcile import OwnSet, reconcile_match


class TransformAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.for_regulation("REG_M_C")

    def test_ditto_copy_of_own_pokemon_is_computed_exactly(self):
        e = self.engine
        own = OwnSet("Archaludon", None, "Stamina", "Modest", {"hp": 32, "spa": 32, "spe": 2})
        mine = e.create_pokemon("Archaludon", stat_points=own.stat_points, nature="Modest", ability="Stamina")
        hp = mine.stat("hp")
        expected = e.damage(mine, mine, "Flash Cannon", context=BattleContext(attacker_special_attack_stage=1))
        dealt = expected["high"]
        log = "\n".join([
            "|switch|p1a: Ditto|Ditto, L50|100/100",
            f"|switch|p2a: Archaludon|Archaludon, L50|{hp}/{hp}",
            "|turn|1",
            "|-boost|p2a: Archaludon|spa|1",
            "|-transform|p1a: Ditto|p2a: Archaludon|[from] ability: Imposter",
            "|move|p1a: Ditto|Flash Cannon|p2a: Archaludon",
            f"|-damage|p2a: Archaludon|{hp - dealt}/{hp}",
        ])
        obs = extract_hits(log, match_id="ditto", engine=e, my_side="p2")
        hit = obs.hits[0]
        self.assertEqual(hit.actor["transformed_into"], {"species": "Archaludon", "side": "p2"})
        self.assertEqual(hit.attacker_boosts.get("spa"), 1)   # stages copied with the transform
        record = reconcile_match(e, obs, {"Archaludon": own})["hits"][0]
        self.assertEqual(record["status"], "within")
        self.assertIn("transformed into own Archaludon", record["basis"])


if __name__ == "__main__":
    unittest.main()
