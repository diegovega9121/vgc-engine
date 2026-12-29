"""H2: Scrappy ignora la inmunidad Fantasma para movimientos Normal/Lucha (regla declarativa)."""
import unittest

from vgc_engine.battle import BattleEngine


class ScrappyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.eng = BattleEngine.for_regulation("REG_M_C")

    def hit(self, ability, defender, move, attacker="Kangaskhan"):
        a = self.eng.create_pokemon(attacker, ability=ability)
        d = self.eng.create_pokemon(defender, ability="Prankster" if defender == "Sableye" else None)
        return self.eng.damage(a, d, move)

    def test_scrappy_fake_out_hits_sableye_and_is_traced(self):
        r = self.hit("Scrappy", "Sableye", "Fake Out")
        self.assertGreater(r["high"], 0)
        self.assertIn("Scrappy", r["ability_rules"])
        # Sableye Dark/Ghost: Normal vs Dark = x1, Ghost ignorado = x1
        self.assertEqual(1.0, r["effectiveness"])

    def test_inner_focus_stays_zero(self):
        r = self.hit("Inner Focus", "Sableye", "Fake Out")
        self.assertEqual((0, 0), (r["low"], r["high"]))
        self.assertNotIn("Scrappy", r["ability_rules"])

    def test_pure_ghost_normal_move(self):
        self.assertGreater(self.hit("Scrappy", "Banette", "Fake Out")["high"], 0)
        self.assertEqual(0, self.hit("Inner Focus", "Banette", "Fake Out")["high"])

    def test_non_normal_fighting_move_unchanged(self):
        for move in ("Crunch", "Earthquake"):
            with self.subTest(move=move):
                a, b = self.hit("Scrappy", "Sableye", move), self.hit("Inner Focus", "Sableye", move)
                self.assertEqual((b["low"], b["high"]), (a["low"], a["high"]))
                self.assertNotIn("Scrappy", a["ability_rules"])

    def test_type_effectiveness_matches_damage(self):
        for ability in ("Scrappy", "Inner Focus"):
            r = self.hit(ability, "Sableye", "Fake Out")
            self.assertEqual(r["effectiveness"],
                             self.eng.type_effectiveness("Normal", "Sableye", attacker_ability=ability))
        self.assertEqual(0.0, self.eng.type_effectiveness("Normal", "Banette"))
        self.assertEqual(1.0, self.eng.type_effectiveness("Fighting", "Banette", attacker_ability="Scrappy"))

    def test_other_defender_type_still_counts(self):
        # Fighting vs Sableye (Dark/Ghost): Dark x2, Ghost ignorado x1 -> 2.0
        self.assertEqual(2.0, self.eng.type_effectiveness("Fighting", "Sableye", attacker_ability="Scrappy"))
        self.assertEqual(0.0, self.eng.type_effectiveness("Fighting", "Sableye"))


if __name__ == "__main__":
    unittest.main()
