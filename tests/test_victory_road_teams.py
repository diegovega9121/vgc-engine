from __future__ import annotations

import json
from pathlib import Path
import unittest

from tools.scrape_victory_road_teams import parse_paste_payload, parse_rows
from vgc_engine.battle import BattleEngine
from vgc_engine.scrapers.serebii_movesets import choose_moveset
from vgc_engine.team_rules import TeamSlot, validate_team


def _engine_species(engine: BattleEngine, species: str) -> str:
    """Translate Showdown/VRPastes labels to the motor's roster labels."""
    return engine.resolve_species(species)


def _team_slots(engine: BattleEngine, row: dict) -> list[TeamSlot]:
    slots = []
    for member in row["paste_details"]["teams"]:
        points = member.get("statPoints") or member.get("stat_points") or member.get("evs") or {}
        slots.append(TeamSlot(
            pokemon=_engine_species(engine, member["species"]),
            item=member.get("item"),
            ability=member.get("ability"),
            moves=tuple(member.get("moves", ())),
            stat_points=points,
            nature=member.get("nature"),
        ))
    return slots


class VictoryRoadTeamsTests(unittest.TestCase):
    def test_parse_rows_extracts_provenance_and_paste(self) -> None:
        page = """<h2>Major events</h2><table><tr><th>Flag</th><th>Player</th><th>Best results</th><th>Team</th><th>Code</th><th>Paste</th><th>Rep.</th></tr><tr><td></td><td>Ash</td><td>Top 8</td><td></td><td>ABC12</td><td><a href='https://www.vrpastes.com/demo'>Paste</a></td><td></td></tr></table>"""
        self.assertEqual([{"section": "Major events", "player": "Ash", "best_result": "Top 8", "team_code": "ABC12", "paste_url": "https://www.vrpastes.com/demo", "team_image_url": "", "team_pokemon": []}], parse_rows(page))

    def test_parse_event_table_extracts_pokemon_and_paste(self) -> None:
        page = """<h2>Top cut</h2><table><tr><th>#</th><th>Swiss</th><th>Flag</th><th>Player</th><th>Prize</th><th>Team</th><th>OTS</th><th>Replica</th></tr><tr><td>1</td><td>10-0</td><td></td><td>Ash</td><td>$100</td><td><img class='champsprite' alt='Dragonite Mega'><img class='champsprite' alt='Rillaboom'></td><td></td><td><a href='https://vrpastes.com/demo'>Paste</a></td></tr></table>"""
        self.assertEqual([{"section": "Top cut", "player": "Ash", "best_result": "10-0", "team_code": "", "paste_url": "https://vrpastes.com/demo", "team_image_url": "", "team_pokemon": ["Dragonite Mega", "Rillaboom"]}], parse_rows(page))

    def test_parse_paste_payload_keeps_competitive_details(self) -> None:
        payload = {
            "id": "demo",
            "is_public": True,
            "is_encrypted": False,
            "title": "Rain core",
            "hasPassword": False,
            "createdAt": 123,
            "teams": [{
                "name": "Pelipper",
                "species": "Pelipper",
                "item": "Damp Rock",
                "ability": "Drizzle",
                "moves": ["Hurricane", "Protect"],
                "nature": "Bold",
                "level": 50,
                "type1": "Water",
                "type2": "Flying",
                "baseStats": {"hp": 85},
                "megaEvolution": None,
            }],
        }
        self.assertEqual({
            "id": "demo",
            "title": "Rain core",
            "is_public": True,
            "is_encrypted": False,
            "has_password": False,
            "created_at": 123,
            "teams": payload["teams"],
        }, parse_paste_payload(payload))

    def test_choose_moveset_matches_regional_and_gender_tables(self) -> None:
        regional = {
            "Standard Moves": [{"name": "Ninetales Move"}],
            "Alola Form Standard Moves": [{"name": "Blizzard"}],
        }
        self.assertEqual("Alola Form Standard Moves", choose_moveset(
            "Alolan Ninetales", ["Alolan Ninetales", "Ninetales"], regional,
        )[0])

        gendered = {
            "Standard Moves - Male": [{"name": "Male Move"}],
            "Standard Moves - Female": [{"name": "Follow Me"}],
        }
        self.assertEqual("Standard Moves - Female", choose_moveset(
            "Female Indeedee", ["Female Indeedee", "Indeedee"], gendered,
        )[0])
        self.assertEqual("Standard Moves - Male", choose_moveset(
            "Basculegion (Male)", ["Basculegion (Male)", "Female Basculegion"], gendered,
        )[0])

    def test_victory_road_reg_m_c_teams_are_legal(self) -> None:
        payload = json.loads(Path("tests/fixtures/meta/victory-road-teams.json").read_text(encoding="utf-8"))
        engine = BattleEngine.for_regulation("REG_M_C")
        rows = payload["teams"]
        self.assertGreater(len(rows), 0)
        invalid = [(row["player"], validate_team(engine, _team_slots(engine, row))) for row in rows]
        invalid = [(player, errors) for player, errors in invalid if errors]
        self.assertEqual([], invalid)
