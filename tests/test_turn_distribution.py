"""Phase 4: exact distribution of a doubles turn."""
import unittest
import warnings
import asyncio
import json
from fractions import Fraction

from tools import mcp_server
from vgc_engine.battle import BattleEngine
from vgc_engine.context import BattleContext
from vgc_engine.turn_distribution import turn_outcomes

warnings.simplefilter("ignore", DeprecationWarning)
E = BattleEngine.for_regulation("REG_M_C")


def active(name, side, slot, *, engine=E, **kw):
    hp = kw.pop("current_hp", None)
    status = kw.pop("status", None)
    return {"pokemon": engine.create_pokemon(name, **kw), "side": side, "slot": slot, "current_hp": hp, "status": status}


class TurnDistributionTests(unittest.TestCase):
    def assert_unsupported(self, result, reason):
        self.assertEqual(set(result), {"analysis"})
        self.assertEqual(result["analysis"]["exactness"], "UNSUPPORTED")
        self.assertTrue(any(reason in item for item in result["analysis"]["unsupported"]), result)

    def test_armor_tail_protects_holder_and_partner(self):
        for regulation in ("REG_M_C", "REG_M_D"):
            engine = BattleEngine.for_regulation(regulation)
            scizor = active("Scizor", 0, 0, engine=engine)
            farigiraf = active("Farigiraf", 1, 0, engine=engine, ability="Armor Tail", item="Rocky Helmet")
            partner = active("Pelipper", 1, 1, engine=engine)
            for slot in (0, 1):
                with self.subTest(regulation=regulation, slot=slot):
                    action = {"side": 0, "slot": 0, "move": "Bullet Punch", "target": [1, slot]}
                    result = turn_outcomes(engine, [scizor, farigiraf, partner], [action])
                    target = result["actives"][1 + slot]
                    self.assertEqual(result["analysis"]["exactness"], "EXACT")
                    self.assertEqual(target["hp"], {target["max_hp"]: "1"})
                    self.assertEqual(result["actives"][0]["moved"]["exact"], "1")
            control = turn_outcomes(engine, [scizor, dict(farigiraf, current_hp=0), partner], [action])
            self.assertNotIn(control["actives"][2]["max_hp"], control["actives"][2]["hp"])

    def test_psychic_terrain_blocks_priority_on_ground(self):
        scizor = active("Scizor", 0, 0)
        for name, grounded in (("Farigiraf", True), ("Pelipper", False)):
            action = {"side": 0, "slot": 0, "move": "Bullet Punch", "target": [1, 0]}
            result = turn_outcomes(E, [scizor, active(name, 1, 0)], [action], BattleContext(terrain="psychic"))
            target = result["actives"][1]
            self.assertEqual(target["hp"].get(target["max_hp"]), "1" if grounded else None)

    def test_contact_reaction_is_guarded_only_on_reachable_targets(self):
        attacker = active("Garchomp", 0, 0)
        helmet = active("Farigiraf", 1, 0, item="Rocky Helmet")
        partner = active("Kingambit", 1, 1)
        contact = {"side": 0, "slot": 0, "move": "Dragon Claw", "target": [1, 0]}
        self.assert_unsupported(turn_outcomes(E, [attacker, helmet, partner], [contact]), "Rocky Helmet")
        other = turn_outcomes(E, [attacker, helmet, partner], [dict(contact, target=[1, 1])])
        self.assertEqual(other["analysis"]["exactness"], "EXACT")
        ranged = turn_outcomes(E, [attacker, helmet, partner], [dict(contact, move="Rock Slide")])
        self.assertEqual(ranged["analysis"]["exactness"], "EXACT")

    def test_charge_is_guarded_but_sun_skips_solar_beam_charge(self):
        actives = [active("Charizard", 0, 0), active("Farigiraf", 1, 0)]
        actions = [{"side": 0, "slot": 0, "move": "Solar Beam", "target": [1, 0]}]
        self.assert_unsupported(turn_outcomes(E, actives, actions, turns=2), "charge transition")
        result = turn_outcomes(E, actives, actions, BattleContext(weather="sun"))
        self.assertEqual(result["analysis"]["exactness"], "EXACT")
        self.assertNotIn(result["actives"][1]["max_hp"], result["actives"][1]["hp"])

    def test_hit_and_residual_transitions_are_reported(self):
        attacker = active("Garchomp", 0, 0)
        target = active("Farigiraf", 1, 0)
        attack = {"side": 0, "slot": 0, "move": "Dragon Claw", "target": [1, 0]}
        for item, reason in (("Air Balloon", "item reaction"), ("Leftovers", "end-of-turn item effect")):
            held = active("Farigiraf", 1, 0, item=item)
            self.assert_unsupported(turn_outcomes(E, [attacker, held], [attack], turns=2), reason)
        screened = turn_outcomes(E, [attacker, target], [attack], BattleContext(defender_screen=True))
        self.assert_unsupported(screened, "defender_screen")

    def test_mcp_omits_unavailable_turn_distributions(self):
        params = mcp_server.TurnOutcomesInput(
            regulation_id="REG_M_D", turns=2,
            actives=[dict(species="Charizard", side=0, slot=0), dict(species="Farigiraf", side=1, slot=0)],
            actions=[dict(side=0, slot=0, move="Solar Beam", target=[1, 0])],
        )
        self.assert_unsupported(json.loads(asyncio.run(mcp_server.vgc_turn_outcomes(params))), "charge transition")

    def test_flinch_only_when_the_target_still_has_to_move(self):
        actives = [active("Garchomp", 0, 0, nature="Jolly", stat_points={"spe": 32}),
                   active("Farigiraf", 1, 0), active("Kingambit", 1, 1)]
        actions = [{"side": 0, "slot": 0, "move": "Rock Slide"},
                   {"side": 1, "slot": 0, "move": "Psyshock", "target": [0, 0]}]
        fast = turn_outcomes(E, actives, actions)
        # Farigiraf moves later and is hit with 90 % accuracy: 9/10 x 3/10; Kingambit has no action.
        self.assertEqual(fast["actives"][1]["flinched"]["exact"], "27/100")
        self.assertEqual(fast["actives"][2]["flinched"]["exact"], "0")
        self.assertEqual(fast["actives"][1]["moved"]["exact"], "73/100")
        slow = turn_outcomes(E, actives, actions, context=BattleContext(trick_room=True))
        self.assertEqual(slow["actives"][1]["flinched"]["exact"], "0")
        self.assertEqual(slow["analysis"]["exactness"], "EXACT")

    def test_distributions_sum_to_one(self):
        actives = [active("Garchomp", 0, 0), active("Incineroar", 1, 0), active("Kingambit", 1, 1)]
        r = turn_outcomes(E, actives, [{"side": 0, "slot": 0, "move": "Rock Slide"},
                                       {"side": 1, "slot": 1, "move": "Iron Head", "target": [0, 0]}])
        for summary in r["actives"]:
            self.assertEqual(sum(Fraction(p) for p in summary["hp"].values()), 1)

    def test_speed_tie_branches_evenly(self):
        actives = [active("Garchomp", 0, 0), active("Garchomp", 1, 0)]
        r = turn_outcomes(E, actives, [{"side": 0, "slot": 0, "move": "Dragon Claw", "target": [1, 0]},
                                       {"side": 1, "slot": 0, "move": "Dragon Claw", "target": [0, 0]}])
        self.assertEqual([o["probability"] for o in r["orders"]], ["1/2", "1/2"])

    def test_full_paralysis_is_one_eighth(self):
        actives = [active("Garchomp", 0, 0, status="par"), active("Incineroar", 1, 0)]
        r = turn_outcomes(E, actives, [{"side": 0, "slot": 0, "move": "Dragon Claw", "target": [1, 0]}])
        self.assertEqual(r["actives"][0]["fully_paralyzed"]["exact"], "1/8")
        self.assertEqual(r["actives"][0]["moved"]["exact"], "7/8")

    def test_move_at_a_fainted_foe_goes_to_the_other_foe(self):
        actives = [active("Garchomp", 0, 0), active("Incineroar", 1, 0, current_hp=0), active("Kingambit", 1, 1)]
        r = turn_outcomes(E, actives, [{"side": 0, "slot": 0, "move": "Dragon Claw", "target": [1, 0]}])
        self.assertNotEqual(list(r["actives"][2]["hp"]), [r["actives"][2]["max_hp"]])

    def test_sitrus_heals_once_at_half(self):
        actives = [active("Garchomp", 0, 0), active("Incineroar", 1, 0, item="Sitrus Berry")]
        r = turn_outcomes(E, actives, [{"side": 0, "slot": 0, "move": "Earthquake"}])
        top = r["actives"][1]["max_hp"]
        plain = E.damage(actives[0]["pokemon"], E.create_pokemon("Incineroar"), "Earthquake", spread=False)
        self.assertGreater(min(int(hp) for hp in r["actives"][1]["hp"] if int(hp)), top - plain["high"])

    def test_status_moves_are_reported_unsupported(self):
        actives = [active("Incineroar", 0, 0), active("Garchomp", 1, 0)]
        r = turn_outcomes(E, actives, [{"side": 0, "slot": 0, "move": "Parting Shot", "target": [1, 0]}])
        self.assertEqual(r["analysis"]["exactness"], "UNSUPPORTED")


    def test_sleep_and_freeze_counters(self):
        actions = [{"side": 0, "slot": 0, "move": "Dragon Claw", "target": [1, 0]}]
        foe = active("Incineroar", 1, 0)
        sleeper = active("Garchomp", 0, 0, status="slp")
        frozen = active("Garchomp", 0, 0, status="frz")
        self.assertEqual(turn_outcomes(E, [sleeper, foe], actions)["actives"][0]["moved"]["exact"], "0")
        self.assertEqual(turn_outcomes(E, [sleeper, foe], actions, turns=2)["actives"][0]["moved"]["exact"], "1/3")
        self.assertEqual(turn_outcomes(E, [frozen, foe], actions)["actives"][0]["moved"]["exact"], "1/4")
        self.assertEqual(turn_outcomes(E, [frozen, foe], actions, turns=2)["actives"][0]["moved"]["exact"], "7/16")

    def test_status_move_omits_probabilities(self):
        actives = [active("Incineroar", 0, 0), active("Garchomp", 1, 0)]
        result = turn_outcomes(E, actives, [{"side": 0, "slot": 0, "move": "Parting Shot", "target": [1, 0]}])
        self.assertNotIn("actives", result)


if __name__ == "__main__":
    unittest.main()
