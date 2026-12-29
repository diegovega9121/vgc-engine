"""P2-2: the audit uses the item the log reveals for the player's own Pokemon (not the paste's), and a rival
whose Ability is outside its form's list (Skill Swap) keeps its revealed item."""

import unittest

from vgc_engine.battle import BattleEngine
from vgc_engine.damage_observation import extract_hits
from vgc_engine.damage_reconcile import OwnSet, reconcile_match, rival_probe


class RevealedOwnItemTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.for_regulation("REG_M_C")

    def test_revealed_berry_replaces_paste_item(self):
        e = self.engine
        own = OwnSet("Female Indeedee", "Psychic Seed", "Psychic Surge", "Bold", {"hp": 32, "def": 32})
        mine = e.create_pokemon("Female Indeedee", stat_points=own.stat_points, nature="Bold", item="Colbur Berry")
        kingambit = e.create_pokemon("Kingambit")
        dealt = e.damage(kingambit, mine, "Kowtow Cleave")["low"]
        hp = mine.stat("hp")
        log = "\n".join([
            "|switch|p1a: Kingambit|Kingambit, L50|100/100",
            f"|switch|p2a: Indeedee|Indeedee-F, L50, F|{hp}/{hp}",
            "|turn|1",
            "|move|p1a: Kingambit|Kowtow Cleave|p2a: Indeedee",
            "|-supereffective|p2a: Indeedee",
            "|-enditem|p2a: Indeedee|Colbur Berry|[eat]",
            "|-enditem|p2a: Indeedee|Colbur Berry|[weaken]",
            f"|-damage|p2a: Indeedee|{hp - dealt}/{hp}",
        ])
        obs = extract_hits(log, match_id="colbur", engine=e, my_side="p2")
        record = reconcile_match(e, obs, {"Female Indeedee": own})["hits"][0]
        self.assertEqual(record["status"], "within")

    def test_swapped_ability_keeps_item(self):
        mon = rival_probe(self.engine, "Female Indeedee", "Colbur Berry", "Stamina")
        self.assertEqual((mon.item, mon.ability), ("Colbur Berry", "Stamina"))


if __name__ == "__main__":
    unittest.main()
