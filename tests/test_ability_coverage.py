"""Every legal Ability is classified, and unmodeled ones are never silent.

A new regulation that adds an Ability fails here until it is placed in
``engine_rules.json``: a rule family (modeled), ``code_abilities``,
``unmodeled_effects`` (warned in ``limitations``) or ``out_of_calc_abilities``.
"""

import json
import unittest
from pathlib import Path

import math
from dataclasses import replace

from vgc_engine.battle import BattleEngine
from vgc_engine.context import BattleContext
from vgc_engine.speed import effective_speed, order_actions
from vgc_engine.mechanics import mechanic_id

ROOT = Path(__file__).resolve().parents[1]
RULES = json.loads((ROOT / "data/battle_mechanics/engine_rules.json").read_text(encoding="utf-8"))
REGULATIONS = sorted(path.stem.upper() for path in (ROOT / "data/regulations").glob("*.json"))


class AbilityCoverageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engines = {reg: BattleEngine.for_regulation(reg) for reg in REGULATIONS}

    def test_every_roster_ability_is_classified(self):
        for reg, engine in self.engines.items():
            abilities = {name for data in engine.pokemon.values() for name in data["abilities"]}
            coverage = engine.mechanics.ability_coverage(abilities)
            with self.subTest(regulation=reg):
                self.assertEqual(sorted(abilities - set(coverage)), [])

    def test_declared_lists_are_not_shadowed_by_rule_families(self):
        mechanics = next(iter(self.engines.values())).mechanics
        # A "partial" warning (Friend Guard on the field) coexists with a modeled rule.
        expected = {name: "unmodeled" for rule in RULES["unmodeled_effects"] if not rule.get("partial")
                    for name in rule.get("abilities", ())}
        expected.update({name: kind for kind, names in RULES["out_of_calc_abilities"].items() for name in names})
        expected.update({name: "code" for name in RULES["code_abilities"]})
        self.assertEqual({name: kind for name, kind in mechanics.ability_coverage(set(expected)).items()
                          if kind != expected[name]}, {})

    def test_code_abilities_exist_in_engine_source(self):
        source = "".join(path.read_text(encoding="utf-8") for path in (ROOT / "vgc_engine").glob("*.py"))
        for name in RULES["code_abilities"]:
            with self.subTest(ability=name):
                self.assertTrue(f'"{name}"' in source or f'"{mechanic_id(name)}"' in source)

    def test_unmodeled_abilities_reach_limitations(self):
        engine = self.engines["REG_M_C"]
        cases = (  # (attacker, attacker ability, defender, defender ability, move, expected)
            ("Garchomp", None, "Mimikyu", "Disguise", "Earthquake", "Disguise"),
            ("Chandelure", "Flash Fire", "Garchomp", None, "Heat Wave", None),   # boost is declared state now
            ("Infernape", "Iron Fist", "Garchomp", None, "Mach Punch", None),
            ("Blastoise", "Torrent", "Vaporeon", "Water Absorb", "Surf", None),
        )
        for attacker, attacker_ability, defender, defender_ability, move, expected in cases:
            with self.subTest(move=move, expected=expected):
                result = engine.damage(engine.create_pokemon(attacker, ability=attacker_ability),
                                       engine.create_pokemon(defender, ability=defender_ability), move)
                if expected is None:   # modeled now: nothing left to warn about
                    self.assertEqual(result["limitations"], ())
                else:
                    self.assertTrue(any(text.startswith(expected) for text in result["limitations"]),
                                    result["limitations"])

    def test_match_keeps_unrelated_moves_quiet(self):
        engine = self.engines["REG_M_C"]
        result = engine.damage(engine.create_pokemon("Garchomp"),
                               engine.create_pokemon("Mimikyu", ability="Disguise"), "Earthquake")
        self.assertTrue(result["limitations"])
        quiet = engine.damage(engine.create_pokemon("Chandelure", ability="Flash Fire"),
                              engine.create_pokemon("Garchomp"), "Shadow Ball")
        self.assertEqual(quiet["limitations"], ())

    def test_speed_abilities_warn_outside_damage(self):
        mechanics = self.engines["REG_M_C"].mechanics
        self.assertEqual(mechanics.unmodeled_effects("Quick Draw", None, (), None, None, "Tackle"), ())
        self.assertTrue(any("Quick Draw" in text for text in mechanics.speed_limitations(("Quick Draw", None))))

    def test_modeled_ability_ratios(self):
        """Damage with the Ability over the same hit without it (ability=None)."""
        engine = self.engines["REG_M_C"]
        cases = (  # (attacker, ability, defender, ability, move, context kwargs, ratio)
            ("Blastoise", None, "Vaporeon", "Water Absorb", "Surf", {}, 0.0),
            ("Garchomp", None, "Orthworm", "Earth Eater", "Earthquake", {}, 0.0),
            ("Rillaboom", None, "Azumarill", "Sap Sipper", "Wood Hammer", {}, 0.0),
            ("Charizard", None, "Ninetales", "Flash Fire", "Flamethrower", {}, 0.0),
            ("Garchomp", None, "Kommo-o", "Bulletproof", "Rock Slide", {}, 1.0),
            ("Charizard", None, "Kommo-o", "Bulletproof", "Focus Blast", {}, 0.0),
            ("Infernape", "Iron Fist", "Garchomp", None, "Mach Punch", {}, 1.2),
            ("Araquanid", "Water Bubble", "Garchomp", None, "Liquidation", {}, 2.0),
            ("Charizard", None, "Araquanid", "Water Bubble", "Flamethrower", {}, 0.5),
            ("Garchomp", None, "Alolan Persian", "Fur Coat", "Earthquake", {}, 0.5),
            ("Garchomp", None, "Milotic", "Marvel Scale", "Earthquake",
             {"context": BattleContext(defender_status="brn")}, 2 / 3),
            ("Blastoise", "Torrent", "Garchomp", None, "Surf", {"attacker_current_hp": 1}, 1.5),
            ("Blastoise", "Torrent", "Garchomp", None, "Surf", {}, 1.0),
            ("Charizard", "Solar Power", "Garchomp", None, "Air Slash",
             {"context": BattleContext(weather="sun")}, 1.5),
            ("Garchomp", None, "Clefable", "Unaware", "Earthquake",
             {"context": BattleContext(attacker_attack_stage=2)}, 0.5),
            ("Garchomp", None, "Torkoal", "Shell Armor", "Earthquake", {"critical": True}, 1 / 1.5),
        )
        for attacker, a_ability, defender, d_ability, move, kwargs, ratio in cases:
            with self.subTest(attacker=attacker, defender=defender, move=move):
                atk = engine.create_pokemon(attacker, ability=a_ability)
                dfn = engine.create_pokemon(defender, ability=d_ability)
                with_it = engine.damage(atk, dfn, move, **kwargs)
                plain_atk = replace(atk, ability=None) if a_ability else atk
                plain_dfn = replace(dfn, ability=None) if d_ability else dfn
                without = engine.damage(plain_atk, plain_dfn, move, **kwargs)
                if ratio is None:
                    continue
                if ratio == 0.0:
                    self.assertEqual(with_it["high"], 0)
                else:
                    # Stat modifiers round before the base formula, so ratios are approximate (Water Bubble 90/46).
                    self.assertAlmostEqual(with_it["high"] / without["high"], ratio, delta=0.05)

    def test_speed_ability_rules(self):
        engine = self.engines["REG_M_C"]
        jolteon = engine.create_pokemon("Jolteon", ability="Quick Feet")
        raichu = engine.create_pokemon("Alolan Raichu", ability="Surge Surfer")
        base = effective_speed(jolteon)
        self.assertEqual(effective_speed(jolteon, statused=True), math.floor(base * 1.5))
        self.assertEqual(effective_speed(jolteon, paralyzed=True), math.floor(base * 1.5))
        self.assertEqual(effective_speed(raichu, terrain="electric"), effective_speed(raichu) * 2)
        sableye = engine.create_pokemon("Sableye", ability="Prankster")
        self.assertEqual(engine.mechanics.move_priority("Fake Out", "Prankster"), 3)
        status_move = next(m for m in engine.legal_moves("Sableye")
                           if engine.mechanics.move(m).get("category") == "Status" and not engine.mechanics.move(m).get("priority"))
        self.assertEqual(engine.mechanics.move_priority(status_move, "Prankster"), 1)
        stall = replace(sableye, ability="Stall")
        rows = order_actions(engine, [{"pokemon": stall, "side": 0, "slot": 0},
                                      {"pokemon": engine.create_pokemon("Torkoal"), "side": 1, "slot": 0}],
                             BattleContext())
        self.assertEqual(rows[-1]["name"], "Sableye")

    def test_eelevate_is_ungrounded(self):
        engine = self.engines["REG_M_C"]
        result = engine.damage(engine.create_pokemon("Garchomp"),
                               engine.create_pokemon("Mega Eelektross", ability="Eelevate"), "Earthquake")
        self.assertEqual(result["high"], 0)


if __name__ == "__main__":
    unittest.main()
