"""MCP: `species` alias, `name_contains`, vgc_reconcile_hit and vgc_damage_audit (read-only)."""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pydantic import ValidationError

from tools import mcp_server
from vgc_engine.session_store import SessionStore

GARDEVOIR = {"species": "Mega Gardevoir", "item": "Gardevoirite", "nature": "Timid",
             "stat_points": {"hp": 2, "spa": 32, "spe": 32}}
DEFENSIVE = {"name": "defensivo", "nature": "Timid", "stat_points": {"hp": 32, "def": 11, "spe": 23}}
OFFENSIVE = {"name": "ofensivo", "nature": "Timid", "stat_points": {"hp": 2, "spa": 32, "spe": 32}}


def call(tool, params) -> dict:
    return json.loads(asyncio.run(tool(params)))


class SpeciesAliasTests(unittest.TestCase):
    def test_species_is_an_alias_of_name_and_name_stays_canonical(self) -> None:
        self.assertEqual(mcp_server.MonSpec(species="Archaludon").name, "Archaludon")
        self.assertEqual(mcp_server.MonSpec(name="Archaludon").name, "Archaludon")

    def test_other_unknown_fields_are_still_forbidden(self) -> None:
        with self.assertRaises(ValidationError) as caught:
            mcp_server.MonSpec(species="Archaludon", colour="blue")
        self.assertIn("extra_forbidden", str(caught.exception))

    def test_damage_tool_accepts_species(self) -> None:
        result = call(mcp_server.vgc_calculate_damage, mcp_server.DamageInput(
            attacker={"species": "Mega Gardevoir", "ability": "Pixilate"}, defender={"species": "Blastoise"},
            move="Hyper Voice"))
        self.assertEqual(result["attacker"], "Mega Gardevoir")

    def test_session_tools_accept_species(self) -> None:
        mcp_server._SESSIONS = SessionStore()
        started = call(mcp_server.vgc_session_start, mcp_server.SessionStartInput(
            left_team=[{"species": "Blastoise"}], right_team=[{"species": "Archaludon"}], initial_active_count=1))
        self.assertEqual(started["sides"][0]["active"][0], "Blastoise")


class SearchNameContainsTests(unittest.TestCase):
    def test_substring_is_case_insensitive(self) -> None:
        result = call(mcp_server.vgc_search_pokemon, mcp_server.SearchInput(name_contains="RAICHU"))
        names = {row["name"] for row in result["results"]}
        self.assertIn("Mega Raichu Y", names)
        self.assertTrue(all("raichu" in name.lower() for name in names))

    def test_it_combines_with_other_filters(self) -> None:
        result = call(mcp_server.vgc_search_pokemon, mcp_server.SearchInput(name_contains="raichu", megas_only=True))
        self.assertTrue(all(row["name"].startswith("Mega ") for row in result["results"]))
        self.assertEqual(call(mcp_server.vgc_search_pokemon,
                              mcp_server.SearchInput(name_contains="zzzz"))["count"], 0)


class ReconcileHitToolTests(unittest.TestCase):
    def reconcile(self, hp_after: int, rounding: str) -> dict:
        return call(mcp_server.vgc_reconcile_hit, mcp_server.ReconcileHitInput(
            known=GARDEVOIR, known_role="attacker", rival="Mega Raichu Y", move="Hyper Voice", hp_before=100,
            hp_after=hp_after, spread=True, rounding=rounding, named_sets=[DEFENSIVE, OFFENSIVE]))

    def test_classifies_named_sets_and_returns_the_compatible_spreads(self) -> None:
        result = self.reconcile(25, "any")
        named = {row["name"]: row for row in result["hit"]["hypotheses"]}
        self.assertEqual((named["defensivo"]["status"], named["ofensivo"]["status"]), ("above", "within"))
        self.assertEqual(named["defensivo"]["range_pct"], [59.88, 70.66])
        entry = result["rival_spreads"]["Mega Raichu Y|defender"]
        self.assertGreater(entry["solutions"], 0)
        self.assertEqual(entry["status"], "solutions")
        self.assertIn("spd", entry["volume_index"])

    def test_rounding_method_changes_the_72_percent_verdict(self) -> None:
        any_ = {r["name"]: r for r in self.reconcile(28, "any")["hit"]["hypotheses"]}
        showdown = {r["name"]: r for r in self.reconcile(28, "showdown")["hit"]["hypotheses"]}
        self.assertEqual((any_["defensivo"]["status"], showdown["defensivo"]["status"]), ("within", "above"))

    def test_known_defender_needs_its_max_hp(self) -> None:
        out = asyncio.run(mcp_server.vgc_reconcile_hit(mcp_server.ReconcileHitInput(
            known=GARDEVOIR, known_role="defender", rival="Mega Raichu Y", move="Focus Blast",
            hp_before=145, hp_after=20)))
        self.assertIn("known_max_hp", out)

    def test_rival_attacker_against_known_defender(self) -> None:
        result = call(mcp_server.vgc_reconcile_hit, mcp_server.ReconcileHitInput(
            known={"species": "Archaludon", "item": "Leftovers", "ability": "Stamina", "nature": "Modest",
                   "stat_points": {"hp": 32, "spa": 16, "spd": 18}},
            known_role="defender", known_max_hp=197, rival="Mega Raichu Y", move="Focus Blast",
            hp_before=197, hp_after=11))
        self.assertIn(result["hit"]["status"], {"within", "above", "below"})
        self.assertEqual(result["hit"]["rival_role"], "attacker")

    def test_tool_does_not_write_files(self) -> None:
        with mock.patch("pathlib.Path.write_text") as write:
            self.reconcile(28, "any")
        write.assert_not_called()


class DamageAuditToolTests(unittest.TestCase):
    def audit_file(self) -> dict:
        hit = {"turn": 3, "move": "Hyper Voice", "actor": {"species": "Mega Gardevoir"},
               "target": {"species": "Mega Raichu Y"}, "status": "above", "diff_pp": 2.2, "own_set_uncertain": False,
               "possible_causes": [{"cause": "helping_hand_unrecorded", "would_explain": True}]}
        other = {**hit, "actor": {"species": "Pelipper"}, "target": {"species": "Rillaboom"}, "status": "within"}
        return {"generated_at": "t", "params": {}, "totals": {"matches": 2},
                "matches": [{"id": "Gen9-aaa", "hits": [hit, other]}, {"id": "Gen9-bbb", "hits": [other]}],
                "species_summary": {"Mega Raichu Y|defender": {"n_matches": 1}, "Rillaboom|defender": {"n_matches": 2}}}

    def test_reads_filters_and_never_regenerates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "reg-m-c" / "replays"
            folder.mkdir(parents=True)
            path = folder / "DAMAGE_AUDIT.json"
            path.write_text(json.dumps(self.audit_file()), encoding="utf-8")
            before = path.stat().st_mtime_ns
            with mock.patch.object(mcp_server, "ROOT", Path(tmp)):
                result = call(mcp_server.vgc_damage_audit, mcp_server.DamageAuditInput(regulation_id="REG_M_C", species="Mega Raichu Y"))
                by_match = call(mcp_server.vgc_damage_audit, mcp_server.DamageAuditInput(regulation_id="REG_M_C", match="bbb"))
            self.assertEqual(list(result["species_summary"]), ["Mega Raichu Y|defender"])
            self.assertEqual([h["match"] for h in result["out_of_range_hits"]], ["Gen9-aaa"])
            self.assertEqual(result["out_of_range_hits"][0]["possible_causes"], ["helping_hand_unrecorded"])
            self.assertEqual((by_match["matches_considered"], by_match["out_of_range_hits"]), (1, []))
            self.assertEqual(path.stat().st_mtime_ns, before)

    def test_missing_file_explains_how_to_generate_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(mcp_server, "ROOT", Path(tmp)):
            out = asyncio.run(mcp_server.vgc_damage_audit(mcp_server.DamageAuditInput()))
        self.assertIn("tools/damage_audit.py", out)


if __name__ == "__main__":
    unittest.main()
