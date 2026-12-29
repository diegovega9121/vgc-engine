"""P1-4: M-D items in the session (Weakness Policy, Adrenaline Orb, Choice lock), declared-only items
(Flame/Toxic Orb, Mirror Herb) and validate_team warnings."""

import unittest

from vgc_engine.battle import BattleEngine
from vgc_engine.session import BattleSession, MoveAction
from vgc_engine.team_rules import TeamSlot, set_warnings, validate_team


class SessionNewItemTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.for_regulation("REG_M_D")

    def mon(self, name, **kwargs):
        return self.engine.create_pokemon(name, **kwargs)

    def test_normal_gem_consumed_by_first_damaging_normal_move(self):
        mon = self.mon("Blastoise", item="Normal Gem")
        foe = self.mon("Dondozo")
        session = BattleSession.create([mon], [foe], initial_active_count=1)
        move = MoveAction(0, 0, "Rapid Spin", 1, 0)
        boosted = self.engine.damage(mon, foe, move.move)["low"]
        plain = self.engine.damage(self.mon("Blastoise"), foe, move.move)["low"]
        first, = session.resolve_actions(self.engine, [move])
        session.advance_turn()
        second, = session.resolve_actions(self.engine, [move])
        self.assertGreater(boosted, plain)
        self.assertEqual((first["damage"], second["damage"]), (boosted, plain))
        self.assertEqual(first["attacker_consumed_item"], "Normal Gem")
        self.assertNotIn("attacker_consumed_item", second)

    def test_weakness_policy_after_super_effective_hit(self):
        session = BattleSession.create([self.mon("Dondozo", item="Weakness Policy")], [self.mon("Rillaboom")],
                                       initial_active_count=1)
        session.resolve_actions(self.engine, [MoveAction(1, 0, "Wood Hammer", 0, 0)])
        dondozo = session.state.sides[0].active[0]
        self.assertEqual((dondozo.attack_stage, dondozo.special_attack_stage), (2, 2))
        self.assertIsNone(dondozo.pokemon.item)

    def test_weakness_policy_ignores_neutral_hits(self):
        session = BattleSession.create([self.mon("Dondozo", item="Weakness Policy")], [self.mon("Kingambit")],
                                       initial_active_count=1)
        session.resolve_actions(self.engine, [MoveAction(1, 0, "Kowtow Cleave", 0, 0)])
        self.assertEqual(session.state.sides[0].active[0].pokemon.item, "Weakness Policy")

    def test_adrenaline_orb_reacts_to_intimidate(self):
        session = BattleSession.create([self.mon("Kingambit"), self.mon("Incineroar", ability="Intimidate")],
                                       [self.mon("Dondozo", item="Adrenaline Orb")], initial_active_count=1)
        session.switch_in(0, 0, 0)
        dondozo = session.state.sides[1].active[0]
        self.assertEqual((dondozo.attack_stage, dondozo.speed_stage), (-1, 1))
        self.assertIsNone(dondozo.pokemon.item)

    def test_choice_lock(self):
        session = BattleSession.create([self.mon("Kingambit", item="Choice Band")], [self.mon("Dondozo")],
                                       initial_active_count=1)
        session.resolve_actions(self.engine, [MoveAction(0, 0, "Iron Head", 1, 0)])
        session.advance_turn()
        with self.assertRaisesRegex(ValueError, "locked into Iron Head"):
            session.resolve_actions(self.engine, [MoveAction(0, 0, "Kowtow Cleave", 1, 0)])

    def test_orbs_and_mirror_herb_are_declared_limitations(self):
        e = self.engine
        result = e.damage(self.mon("Zangoose", item="Toxic Orb"), self.mon("Dondozo"), "Close Combat")
        self.assertTrue(any(text.startswith("Toxic Orb") for text in result["limitations"]))

    def test_validate_team_warns_but_stays_legal(self):
        team = [TeamSlot("Archaludon", item="Assault Vest", moves=("Electro Shot", "Protect")),
                TeamSlot("Regidrago", item="Choice Specs", moves=("Dragon Energy", "Protect"))]
        self.assertEqual(validate_team(self.engine, team, include_set_errors=False), [])
        warnings = set_warnings(self.engine, team)
        self.assertEqual(len(warnings), 2)
        self.assertTrue(all("Protect" in text for text in warnings))


if __name__ == "__main__":
    unittest.main()
