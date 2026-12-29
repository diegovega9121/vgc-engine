"""Phase 2: 4096 modifiers are applied at the game's stage."""
import json
import unittest
import warnings

from vgc_engine import damage_math as dm
from vgc_engine.battle import BattleEngine
from vgc_engine.mechanics import MechanicsCatalog

warnings.simplefilter("ignore", DeprecationWarning)
STAGES = set(dm.BOUNDS)
RULES = json.load(open("data/battle_mechanics/engine_rules.json", encoding="utf-8"))


class ModifierStageTests(unittest.TestCase):
    def test_declared_stages_are_known(self):
        for family in ("attacker_ability_damage_rules", "attacker_item_damage_rules", "defender_ability_rules",
                       "item_damage_rules"):
            for rule in RULES[family]:
                self.assertIn(rule.get("stage", "final"), STAGES, (family, rule))

    def test_resolvers_tag_their_stage(self):
        m = MechanicsCatalog()
        common = dict(flags=frozenset(), category="Physical", effectiveness=2.0, base_power=80,
                      has_secondary=False, ally_abilities=())
        self.assertEqual(m.resolve_attacker_damage(None, "Life Orb", move_type="Ground", **common)["mods"],
                         (("final", 5324),))
        self.assertEqual(m.resolve_attacker_damage(None, "Muscle Band", move_type="Ground", **common)["mods"],
                         (("base_power", 4505),))
        heatproof = m.resolve_defender_ability_damage("Heatproof", move_type="Fire", flags=frozenset(),
                                                      category="Special", effectiveness=1.0, defender_at_full_hp=True)
        self.assertEqual(heatproof["mods"], (("attack", 2048),))
        self.assertEqual(m.resolve_item_damage("Shuca Berry", move_type="Ground", effectiveness=2.0)["mods"],
                         (("final", 2048),))

    def test_clean_super_effective_hits_are_even(self):
        # Type effectiveness multiplies an integer before final modifiers: x2 leaves no odd roll.
        e = BattleEngine.for_regulation("REG_M_C")
        result = e.damage(e.create_pokemon("Garchomp"), e.create_pokemon("Incineroar"), "Earthquake", spread=False)
        self.assertTrue(all(roll % 2 == 0 for roll in result["rolls"]), result["rolls"])


if __name__ == "__main__":
    unittest.main()
