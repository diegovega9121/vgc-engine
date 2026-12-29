"""Characterize attacker modifiers before replacing their coded branches."""

import unittest

from vgc_engine.battle import BattleEngine, TYPE_ITEMS


class AttackerModifierRuleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.for_regulation("REG_M_C")
        cls.defender = cls.engine.create_pokemon("Incineroar")

    def test_existing_damage_and_new_rule_traces(self):
        # Expected values match @smogon/calc@eb9c8c1 (Champions) roll for roll (4096 modifier chain, 2026-12-03).
        cases = (
            ("Tough Claws", "Mega Metagross", "Aerial Ace", None, (), (45, 53)),
            ("Mega Launcher", "Mega Blastoise", "Aura Sphere", None, (), (128, 152)),
            ("Technician", "Scizor", "Bullet Punch", None, (), (24, 28)),
            ("Sharpness", "Gallade", "Sacred Sword", None, (), (204, 240)),
            ("Sheer Force", "Feraligatr", "Ice Punch", None, (), (21, 25)),
            ("Punk Rock", "Toxtricity", "Boomburst", None, (), (62, 74)),
            ("Steely Spirit", "Metagross", "Meteor Mash", None, ("Steely Spirit",), (54, 63)),
            ("Life Orb", "Garchomp", "Earthquake", "Life Orb", (), (151, 179)),
            ("Expert Belt", "Garchomp", "Earthquake", "Expert Belt", (), (139, 166)),
            ("Mystic Water", "Blastoise", "Surf", "Mystic Water", (), (86, 104)),
            ("Muscle Band", "Garchomp", "Earthquake", "Muscle Band", (), (128, 152)),
            ("Wise Glasses", "Blastoise", "Surf", "Wise Glasses", (), (80, 96)),
        )
        for label, species, move, item, allies, expected in cases:
            with self.subTest(label=label):
                ability = label if label in {"Tough Claws", "Mega Launcher", "Technician", "Sharpness",
                                             "Sheer Force", "Punk Rock"} else None
                attacker = self.engine.create_pokemon(species, ability=ability, item=item)
                self.assertIn(move, self.engine.legal_moves(species))
                result = self.engine.damage(attacker, self.defender, move, ally_abilities=allies)
                self.assertEqual(expected, (result["low"], result["high"]))
                self.assertIn(label, result["applied_damage_rules"])

    def test_type_items_remain_importable(self):
        self.assertEqual("Water", TYPE_ITEMS["Mystic Water"])


if __name__ == "__main__":
    unittest.main()
