from __future__ import annotations

import json
from pathlib import Path
import unittest

from tools.scrape_vgcpaste_teams import parse_csv, parse_pokepaste


class VgcpasteTeamsTests(unittest.TestCase):
    def test_parse_pokepaste_extracts_set_details_and_stat_points(self) -> None:
        html = """<article><div>Indeedee (F) @ Psychic Seed Ability: Psychic Surge Level: 50 EVs: 30 HP / 32 SpA / 4 SpD Timid Nature - Follow Me - Helping Hand - Psychic - Protect</div></article>"""
        self.assertEqual([{
            "name": "Indeedee (F)", "item": "Psychic Seed", "ability": "Psychic Surge", "level": 50,
            "evs": "30 HP / 32 SpA / 4 SpD", "stat_points": {"hp": 30, "spa": 32, "spd": 4},
            "nature": "Timid", "tera_type": "", "moves": ["Follow Me", "Helping Hand", "Psychic", "Protect"],
            "gender": "F",
        }], parse_pokepaste(html, "https://pokepast.es/demo"))

    def test_parse_pokepaste_accepts_sets_without_level(self) -> None:
        html = """<article><div>Indeedee-F @ Rocky Helmet Ability: Psychic Surge EVs: 32 HP / 32 Def / 2 SpD Relaxed Nature - Trick Room - Helping Hand - Follow Me - Psychic</div></article>"""
        parsed = parse_pokepaste(html, "https://pokepast.es/demo")
        self.assertEqual(None, parsed[0]["level"])
        self.assertEqual(["Trick Room", "Helping Hand", "Follow Me", "Psychic"], parsed[0]["moves"])

    def test_parse_csv_uses_named_columns_and_keeps_pokepaste(self) -> None:
        csv = """,Title,,,,,,,,,,,,,,,,,,,,,,,Pokepaste,EVs,Extracted paste?,Replica Status,Replica Code\n(Click text for image),Date Shared\nTeam ID,Team Description,,Full Name,,,,,,,,,,,,,,,,,,,,,,,Pokepaste,EVs,Extracted paste?,Replica Status,Replica Code\n(Click text for image),Date Shared\nMC1,Team,,Creator,,,,,,,,,,,,,,,,,,,,,,,https://pokepast.es/demo,Yes,Extracted,✔,ABC,10 Sep 2026\n"""
        rows = parse_csv(csv)
        self.assertEqual(1, len(rows))
        self.assertEqual("MC1", rows[0]["team_id"])
        self.assertEqual("https://pokepast.es/demo", rows[0]["pokepaste_url"])
        self.assertTrue(rows[0]["evs_available"])
