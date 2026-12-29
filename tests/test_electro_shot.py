"""Electro Shot's charge, weather, item, and session contract."""

from __future__ import annotations

from dataclasses import replace
import asyncio
import json
from pathlib import Path
import tempfile
import unittest
import warnings

def setUpModule():
    warnings.filterwarnings("ignore", message="Legacy damage field arguments are deprecated", category=DeprecationWarning)

from tools import champcalc, mcp_server
from tools import team_report
from tools.replay_stats import load_profile
from vgc_engine.session_store import SessionStore
from vgc_engine.battle import BattleEngine
from vgc_engine.context import BattleContext
from vgc_engine.session import BattleSession, MoveAction


class ElectroShotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = BattleEngine.for_regulation("REG_M_C")
        cls.archaludon = cls.engine.create_pokemon(
            "Archaludon", stat_points={"hp": 32, "spa": 16, "spd": 18},
            nature={"spa": 1.1, "atk": 0.9}, ability="Stamina", item="Leftovers",
        )
        cls.gholdengo = cls.engine.create_pokemon(
            "Gholdengo", stat_points={"hp": 17, "spa": 17, "spe": 32},
            nature={"spa": 1.1, "atk": 0.9}, ability="Good as Gold", item="Life Orb",
        )

    def damage(self, *, attacker=None, defender=None, **kwargs):
        return self.engine.damage(attacker or self.archaludon, defender or self.gholdengo,
                                  "Electro Shot", **kwargs)

    def session(self, *, context=None, attacker=None, defender=None):
        return BattleSession.create([attacker or self.archaludon],
                                    [defender or self.gholdengo],
                                    context=context, initial_active_count=1)

    def test_rain_boost_and_consecutive_uses(self) -> None:
        fresh = self.damage(context=BattleContext(weather="rain"))
        charged = self.damage(context=BattleContext(weather="rain"),
                              charge_state="charged", attack_boost=1)
        self.assertEqual((fresh["low"], fresh["high"]), (charged["low"], charged["high"]))
        self.assertEqual({"spa": 1}, fresh["attacker_stage_changes"])
        self.assertIn("Electro Shot", fresh["self_boost_rules"])
        self.assertTrue(any("rain" in rule for rule in fresh["weather_rules"]))
        twice = self.damage(context=BattleContext(weather="rain"), attack_boost=1)
        self.assertEqual(2, twice["attacker_offensive_stage"])
        self.assertGreater(twice["low"], fresh["low"])

    def test_dry_first_use_charges_and_release_does_not_boost_again(self) -> None:
        first = self.damage()
        self.assertTrue(first["charging"])
        self.assertEqual((0, 0), (first["low"], first["high"]))
        self.assertEqual({"spa": 1}, first["charge_boost"])
        self.assertEqual((), first["applied_damage_rules"])
        self.assertEqual({"low": 0, "high": 0}, first["damage_per_hit"])
        released = self.damage(charge_state="charged", attack_boost=1)
        rain = self.damage(context=BattleContext(weather="rain"))
        self.assertEqual((rain["low"], rain["high"]), (released["low"], released["high"]))
        self.assertEqual({}, released["attacker_stage_changes"])
        self.assertEqual((), released["weather_rules"])

    def test_power_herb_and_rain_precedence(self) -> None:
        herb = replace(self.archaludon, item="Power Herb")
        dry = self.damage(attacker=herb)
        self.assertFalse(dry["charging"])
        self.assertEqual("Power Herb", dry["consumed_item"])
        self.assertEqual({"spa": 1}, dry["charge_boost"])
        rain = self.damage(attacker=herb, context=BattleContext(weather="rain"))
        self.assertFalse(rain["charging"])
        self.assertIsNone(rain["consumed_item"])
        self.assertEqual((dry["low"], dry["high"]), (rain["low"], rain["high"]))

    def test_umbrella_cloud_nine_and_primordial_sea(self) -> None:
        umbrella = replace(self.archaludon, item="Utility Umbrella")
        blocked = self.damage(attacker=umbrella, context=BattleContext(weather="rain"))
        suppressed = self.damage(context=BattleContext(weather="rain", field_abilities=("Cloud Nine",)))
        air_lock = self.damage(context=BattleContext(weather="rain", field_abilities=("Air Lock",)))
        primordial = self.damage(context=BattleContext(weather="primordialsea"))
        self.assertTrue(blocked["charging"])
        self.assertTrue(suppressed["charging"])
        self.assertTrue(air_lock["charging"])
        self.assertIn("weather_blocked:Utility Umbrella", blocked["charge_rules"])
        self.assertIn("weather_suppressed:Cloud Nine", suppressed["charge_rules"])
        self.assertFalse(primordial["charging"])
        self.assertEqual((self.damage(context=BattleContext(weather="rain"))["low"],
                          self.damage(context=BattleContext(weather="rain"))["high"]),
                         (primordial["low"], primordial["high"]))

    def test_stage_cap_and_sheer_force(self) -> None:
        capped = self.damage(context=BattleContext(weather="rain"), attack_boost=6)
        self.assertEqual({}, capped["attacker_stage_changes"])
        self.assertIn("stage_cap:spa:6", capped["charge_rules"])
        # Archaludon cannot have Sheer Force; replace isolates the modifier rule.
        artificial = replace(self.archaludon, ability="Sheer Force")
        boosted = self.damage(attacker=artificial, context=BattleContext(weather="rain"))
        normal = self.damage(context=BattleContext(weather="rain"))
        self.assertIn("Sheer Force", boosted["applied_damage_rules"])
        self.assertAlmostEqual(boosted["low"] / normal["low"], 1.3, delta=0.02)

    def test_own_boost_does_not_trigger_opposing_drop_reactions(self) -> None:
        for species, ability in (("Kingambit", "Defiant"), ("Milotic", "Competitive")):
            with self.subTest(species=species):
                target = self.engine.create_pokemon(species, ability=ability)
                session = self.session(context=BattleContext(weather="rain"), defender=target)
                session.resolve_actions(self.engine, [MoveAction(0, 0, "Electro Shot", 1, 0)])
                defender = session.state.sides[1].active[0]
                self.assertEqual(0, defender.attack_stage)
                self.assertEqual(0, defender.special_attack_stage)

    def test_session_charge_release_and_pause(self) -> None:
        session = self.session()
        first = session.resolve_actions(self.engine, [MoveAction(0, 0, "Electro Shot", 1, 0)])[0]
        source = session.state.sides[0].active[0]
        self.assertTrue(first["charging"])
        self.assertEqual(1, source.special_attack_stage)
        self.assertEqual("Electro Shot", source.charge_move)
        session.advance_turn()
        source.status = "slp"
        paused = session.resolve_actions(self.engine, [])[0]
        self.assertTrue(paused["charging_preserved"])
        self.assertEqual("Electro Shot", source.charge_move)
        session.advance_turn()
        source.status = None
        released = session.resolve_actions(self.engine, [])[0]
        self.assertGreater(released["damage"], 0)
        self.assertEqual(1, source.special_attack_stage)
        self.assertIsNone(source.charge_move)

    def test_session_freeze_flinch_protect_and_retarget(self) -> None:
        for condition in ("frz", "flinch"):
            with self.subTest(condition=condition):
                session = self.session()
                session.resolve_actions(self.engine, [MoveAction(0, 0, "Electro Shot", 1, 0)])
                session.advance_turn()
                source = session.state.sides[0].active[0]
                if condition == "frz":
                    source.status = "frz"
                else:
                    source.flinched = True
                self.assertTrue(session.resolve_actions(self.engine, [])[0]["charging_preserved"])
                self.assertEqual("Electro Shot", source.charge_move)
        session = self.session()
        session.resolve_actions(self.engine, [MoveAction(0, 0, "Electro Shot", 1, 0)])
        session.advance_turn()
        blocked = session.resolve_actions(self.engine, [MoveAction(1, 0, "Protect", 1, 0)])
        self.assertTrue(any(event.get("blocked_by") == "Protect" for event in blocked))
        self.assertIsNone(session.state.sides[0].active[0].charge_move)
        session = BattleSession.create([self.archaludon], [self.gholdengo, self.engine.create_pokemon("Blastoise")])
        session.resolve_actions(self.engine, [MoveAction(0, 0, "Electro Shot", 1, 0)])
        session.state.sides[1].active[0].current_hp = 0
        session.advance_turn()
        retargeted = session.resolve_actions(self.engine, [])[0]
        self.assertEqual(1, retargeted["target_slot"])
        self.assertTrue(retargeted["retargeted"])

    def test_session_weather_suppression_herb_and_repeated_rain(self) -> None:
        suppressed = self.session(context=BattleContext(weather="rain"),
                                  defender=replace(self.gholdengo, ability="Cloud Nine"))
        event = suppressed.resolve_actions(self.engine, [MoveAction(0, 0, "Electro Shot", 1, 0)])[0]
        self.assertTrue(event["charging"])
        self.assertIn("weather_suppressed:Cloud Nine", event["charge_rules"])
        herb = self.session(attacker=replace(self.archaludon, item="Power Herb"))
        event = herb.resolve_actions(self.engine, [MoveAction(0, 0, "Electro Shot", 1, 0)])[0]
        self.assertFalse(event.get("charging", False))
        self.assertIsNone(herb.state.sides[0].active[0].pokemon.item)
        rainy = self.session(context=BattleContext(weather="rain"),
                             defender=self.engine.create_pokemon("Mega Venusaur", ability="Thick Fat"))
        rainy.resolve_actions(self.engine, [MoveAction(0, 0, "Electro Shot", 1, 0)])
        rainy.advance_turn()
        rainy.resolve_actions(self.engine, [MoveAction(0, 0, "Electro Shot", 1, 0)])
        self.assertEqual(2, rainy.state.sides[0].active[0].special_attack_stage)

    def test_regulation_pp_and_generic_charge_moves(self) -> None:
        self.assertEqual(12, self.engine.legal_moves("Archaludon")["Electro Shot"]["pp"])
        self.assertEqual(12, self.engine.regulation.move_pp_overrides["Electro Shot"])
        # REG_M_C's item catalog does not list Power Herb; isolate the generic
        # mechanics rule without changing the regulation's legal items.
        meteor_user = replace(self.archaludon, item="Power Herb")
        self.assertFalse(self.engine.damage(meteor_user, self.gholdengo, "Meteor Beam")["charging"])
        solar_user = self.engine.create_pokemon("Venusaur")
        self.assertFalse(self.engine.damage(solar_user, self.gholdengo, "Solar Beam", sun=True)["charging"])

    def test_champcalc_exposes_charge_warning(self) -> None:
        dry = champcalc.dmg(self.archaludon, self.gholdengo, "Electro Shot")
        wet = champcalc.dmg(self.archaludon, self.gholdengo, "Electro Shot", rain=True)
        self.assertTrue(dry["charging"])
        self.assertIn("charge_warning", dry)
        self.assertFalse(wet["charging"])
        self.assertNotIn("charge_warning", wet)

    def test_mcp_damage_and_session_expose_charge(self) -> None:
        params = mcp_server.DamageInput(
            regulation_id="REG_M_C", attacker=mcp_server.MonSpec(name="Archaludon"),
            defender=mcp_server.MonSpec(name="Gholdengo"), move="Electro Shot",
        )
        calculated = json.loads(asyncio.run(mcp_server.vgc_calculate_damage(params)))
        self.assertTrue(calculated["charging"])
        self.assertEqual(0, calculated["low"])
        mcp_server._SESSIONS = SessionStore()
        started = json.loads(asyncio.run(mcp_server.vgc_session_start(mcp_server.SessionStartInput(
            regulation_id="REG_M_C", left_team=[mcp_server.MonSpec(name="Archaludon")],
            right_team=[mcp_server.MonSpec(name="Gholdengo")], initial_active_count=1,
        ))))
        session_id = started["session_id"]
        action = mcp_server.SessionMoveActionInput(side=0, active_slot=0, move="Electro Shot",
                                                   target_side=1, target_slot=0)
        first = json.loads(asyncio.run(mcp_server.vgc_session_resolve_actions(
            mcp_server.SessionResolveInput(session_id=session_id, actions=[action]))))
        self.assertTrue(first["events"][0]["charging"])
        asyncio.run(mcp_server.vgc_session_advance_turn(mcp_server.SessionIdInput(session_id=session_id)))
        second = json.loads(asyncio.run(mcp_server.vgc_session_resolve_actions(
            mcp_server.SessionResolveInput(session_id=session_id, actions=[]))))
        self.assertGreater(second["events"][0]["damage"], 0)

    def test_team_report_warns_without_rain_setter(self) -> None:
        profile = load_profile("REG_M_C")
        team_path = team_report.ROOT / "tests" / "fixtures" / "team_report" / "team.md"
        document = team_path.read_text(encoding="utf-8")
        self.assertIn("Ability: Drizzle", document)
        with tempfile.TemporaryDirectory() as directory:
            altered = Path(directory) / "dry-team.md"
            altered.write_text(document.replace("Ability: Drizzle", "Ability: Keen Eye", 1), encoding="utf-8")
            result = team_report.build_report(self.engine, profile, altered, stats={}, threat_count=1)
        self.assertEqual([], result["team"]["validation_errors"])
        self.assertTrue(any("Electro Shot sin lluvia" in value for value in result["warnings"]))
        self.assertEqual([], result["engine_gaps"])


if __name__ == "__main__":
    unittest.main()
