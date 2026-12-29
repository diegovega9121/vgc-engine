"""Phase 3: exact outcome distribution of one action."""
import random
import unittest
import warnings
from fractions import Fraction

from vgc_engine.battle import BattleEngine
from vgc_engine.context import BattleContext
from vgc_engine.distribution import hit_weights, total_damage

warnings.simplefilter("ignore", DeprecationWarning)
E = BattleEngine.for_regulation("REG_M_C")
MONS = ("Garchomp", "Incineroar", "Mega Gardevoir", "Archaludon", "Sinistcha (Masterpiece Form)", "Kingambit",
        "Mega Metagross", "Rillaboom", "Pelipper", "Mega Charizard Y")


def cases(n=40, seed=7):
    rng = random.Random(seed)
    for _ in range(n):
        attacker, defender = (E.create_pokemon(rng.choice(MONS)) for _ in range(2))
        move = rng.choice(sorted(E.legal_moves(attacker.name)))
        hp = defender.stat("hp")
        yield attacker, defender, move, rng.choice((None, hp, hp // 2, 1))


class DistributionPropertyTests(unittest.TestCase):
    def test_seeded_convolutions_conserve_exact_mass(self):
        rng = random.Random(20261203)
        for _ in range(10_000):
            cap = rng.randint(1, 400)
            normal = tuple(rng.randint(1, 150) for _ in range(16))
            critical = tuple(damage * 3 // 2 for damage in normal)
            hit = hit_weights(normal, critical, Fraction(1, 24))
            denominator, weights = total_damage([hit, hit], {1: Fraction(1, 2), 2: Fraction(1, 2)}, cap)
            self.assertEqual(sum(weights.values()), denominator)
            self.assertTrue(all(0 <= damage <= cap and 0 < weight <= denominator
                                for damage, weight in weights.items()))
            ko = Fraction(weights.get(cap, 0), denominator)
            survive = Fraction(sum(weight for damage, weight in weights.items() if damage < cap), denominator)
            self.assertEqual(ko + survive, 1)

    def test_triple_axel_can_stop_after_each_accuracy_check(self):
        attacker = E.create_pokemon("Weavile")
        defender = E.create_pokemon("Blastoise")
        result = E.damage(attacker, defender, "Triple Axel", distribution=True, include_critical=False)
        one_hit_hp = {defender.stat("hp") - dmg for dmg in result["per_hit"][0]["rolls"]}
        hp_after = {hp: Fraction(value) for hp, value in result["hp_after"].items()}
        chance = Fraction(str(result["accuracy"])) / 100
        self.assertEqual(hp_after[defender.stat("hp")], 1 - chance)
        self.assertEqual(sum(hp_after[hp] for hp in one_hit_hp), chance * (1 - chance))

    def test_multiscale_only_reduces_first_hit_at_full_hp(self):
        attacker = E.create_pokemon("Mega Pidgeot")
        defender = E.create_pokemon("Dragonite", ability="Multiscale")
        full = E.damage(attacker, defender, "Dual Wingbeat")
        hurt = E.damage(attacker, defender, "Dual Wingbeat", defender_current_hp=defender.stat("hp") - 1)
        self.assertLess(full["per_hit"][0]["high"], hurt["per_hit"][0]["high"])
        self.assertEqual(full["per_hit"][1]["rolls"], hurt["per_hit"][1]["rolls"])

    def test_hp_after_is_a_probability_distribution(self):
        for attacker, defender, move, current in cases():
            with self.subTest(attacker=attacker.name, defender=defender.name, move=move, hp=current):
                r = E.damage(attacker, defender, move, defender_current_hp=current, distribution=True)
                if r["analysis"]["exactness"] == "UNSUPPORTED":
                    self.assertTrue(r["analysis"]["unsupported"])
                    self.assertNotIn("hp_after", r)
                    self.assertIsNone(r["ko_probability_exact"])
                    continue
                hp_after = {hp: Fraction(p) for hp, p in r["hp_after"].items()}
                self.assertEqual(sum(hp_after.values()), 1)
                self.assertEqual(hp_after.get(0, Fraction(0)), Fraction(r["ko_probability_exact"]))
                cdf = [sum(p for hp, p in hp_after.items() if hp <= x) for x in range(0, r["hp"] + 1, 7)]
                self.assertEqual(cdf, sorted(cdf))
                self.assertEqual(r["hp_after"], E.damage(attacker, defender, move, defender_current_hp=current,
                                                         distribution=True)["hp_after"])

    def test_critical_chance(self):
        m = E.mechanics
        self.assertEqual(m.critical_chance("Earthquake", None, None), Fraction(1, 24))
        self.assertEqual(m.critical_chance("Earthquake", None, None, stage=2), Fraction(1, 2))
        self.assertEqual(m.critical_chance("Earthquake", "Super Luck", None, stage=2), Fraction(1))
        self.assertEqual(m.critical_chance("Stone Edge", None, None), Fraction(1, 8))
        self.assertEqual(m.critical_chance("Stone Edge", "Super Luck", "Scope Lens"), Fraction(1))
        self.assertEqual(m.critical_chance("Flower Trick", None, None), Fraction(1))
        r = E.damage(E.create_pokemon("Garchomp"), E.create_pokemon("Torkoal", ability="Shell Armor"), "Earthquake")
        self.assertEqual(r["critical_chance"], "0")

    def test_random_critical_and_accuracy_enter_ko_probability(self):
        attacker = E.create_pokemon("Garchomp")
        defender = E.create_pokemon("Incineroar")
        r = E.damage(attacker, defender, "Earthquake")   # no normal roll KOs, every critical roll does
        self.assertLess(r["high"], r["hp"])
        self.assertEqual(r["ko_probability_exact"], "1/24")
        focused = E.damage(attacker, defender, "Earthquake", context=BattleContext(attacker_critical_stage=2))
        self.assertEqual(focused["ko_probability_exact"], "1/2")
        self.assertEqual(r["analysis"]["exactness"], "EXACT")
        rock = E.damage(attacker, defender, "Stone Edge", defender_current_hp=1)
        self.assertEqual(Fraction(rock["ko_probability_exact"]), Fraction(rock["accuracy"]) / 100)

    def test_sash_and_sturdy_only_at_full_hp(self):
        attacker = E.create_pokemon("Mega Charizard Y")
        for defender in (E.create_pokemon("Kingambit", item="Focus Sash"),
                         E.create_pokemon("Archaludon", ability="Sturdy")):
            with self.subTest(defender=defender.name):
                full = E.damage(attacker, defender, "Heat Wave", context=BattleContext(weather="sun"),
                                defender_current_hp=defender.stat("hp") if defender.name == "Kingambit" else None)
                self.assertEqual(full["ko_probability"], 0.0)
                hurt = E.damage(attacker, defender, "Heat Wave", context=BattleContext(weather="sun"),
                                defender_current_hp=defender.stat("hp") - 1)
                self.assertGreater(hurt["ko_probability"], 0.0)


if __name__ == "__main__":
    unittest.main()
