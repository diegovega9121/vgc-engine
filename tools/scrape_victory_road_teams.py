#!/usr/bin/env python3
"""Collect public Victory Road Replica Teams for any configured regulation.

This collector records tournament provenance, team codes and public VRPastes
links. It intentionally does not infer a roster or mechanics from an external
site; a regulation-specific set validator can consume the records later.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import time
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from vgc_engine.battle import BattleEngine
CONFIG = ROOT / "data" / "meta_sources" / "victory_road_teams.json"
USER_AGENT = "VGC-Engine-VictoryRoad/1.0 (+local research catalog; respectful 1 request/second)"
HEADERS = {"User-Agent": USER_AGENT}
PASTE_API_BASE = "https://vrpaste-backend.vercel.app/api/paste"


def resolve_team_names(team: dict, engine: BattleEngine) -> None:
    """Keep upstream labels while exposing canonical roster names."""
    if team.get("team_pokemon"):
        team["resolved_pokemon"] = [engine.resolve_species(name) for name in team["team_pokemon"]]
    details = team.get("paste_details") or {}
    for member in details.get("teams", ()):
        member["resolved_species"] = engine.resolve_species(member["species"], gender=member.get("gender"))
        mega = member.get("megaEvolution") or {}
        if mega.get("megaSpecies"):
            member["resolved_mega_species"] = engine.resolve_species(mega["megaSpecies"], gender=member.get("gender"))


def robots_for(url: str) -> RobotFileParser:
    parsed = urlparse(url)
    robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
    response = requests.get(robots_url, headers=HEADERS, timeout=45)
    response.raise_for_status()
    parser = RobotFileParser(robots_url)
    parser.parse(response.text.splitlines())
    return parser


def text(node) -> str:
    return " ".join(node.get_text(" ", strip=True).split())


def parse_paste_payload(payload: dict) -> dict:
    """Keep the public, competitive fields returned by VR Pastes."""
    return {
        "id": payload.get("id", ""),
        "title": payload.get("title", ""),
        "is_public": bool(payload.get("is_public", False)),
        "is_encrypted": bool(payload.get("is_encrypted", False)),
        "has_password": bool(payload.get("hasPassword", False)),
        "created_at": payload.get("createdAt"),
        "teams": payload.get("teams", []),
    }


def paste_slug(url: str) -> str:
    """Extract a VR Pastes identifier from a public paste URL."""
    path = urlparse(url).path.strip("/")
    if not path:
        return ""
    return path.rsplit("/", 1)[-1]


def fetch_paste_details(url: str) -> dict:
    """Fetch and normalize one public VR Pastes record."""
    slug = paste_slug(url)
    if not slug:
        raise ValueError(f"Invalid VR Pastes URL: {url}")
    response = requests.get(f"{PASTE_API_BASE}/{slug}", headers=HEADERS, timeout=45)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict) or not isinstance(payload.get("teams"), list):
        raise ValueError(f"VR Pastes returned no public team data for {url}")
    return parse_paste_payload(payload)


def enrich_with_paste_details(teams: list[dict]) -> None:
    """Add public paste details in place, preserving rows that fail individually."""
    for index, team in enumerate(teams):
        paste_url = team.get("paste_url", "")
        if paste_url:
            try:
                team["paste_details"] = fetch_paste_details(paste_url)
            except (ValueError, requests.RequestException) as error:
                team["paste_details"] = None
                team["paste_error"] = str(error)
            if index < len(teams) - 1:
                time.sleep(1)
        else:
            team["paste_details"] = None


def parse_rows(page: str) -> list[dict]:
    soup = BeautifulSoup(page, "html.parser")
    teams: list[dict[str, str]] = []
    for table in soup.select("table"):
        heading = table.find_previous(["h2", "h3"])
        section = text(heading) if heading else ""
        header_row = table.select_one("thead tr") or table.select_one("tr")
        header = [text(cell).lower() for cell in header_row.find_all("th", recursive=False)] if header_row else []
        is_event_table = "player" in header and "team" in header and "swiss" in header
        for row in table.select("tr"):
            cells = row.find_all(["th", "td"], recursive=False)
            values = [text(cell) for cell in cells]
            if not values or any(cell.name == "th" for cell in cells):
                continue
            if is_event_table:
                if len(values) < len(header):
                    continue
                player = values[header.index("player")]
                best_result = values[header.index("swiss")]
                team_cell = cells[header.index("team")]
                team_pokemon = [
                    image.get("alt", "") or image.get("title", "")
                    for image in team_cell.select("img.champsprite")
                ]
                team_pokemon = [pokemon for pokemon in team_pokemon if pokemon]
                team_code = ""
            else:
                if len(values) < 7 or values[1].lower() == "player":
                    continue
                player = values[1]
                best_result = values[2]
                team_code = values[4]
                team_pokemon = []
            links = [anchor.get("href", "") for anchor in row.select("a[href]")]
            paste = next((link for link in links if "vrpastes.com/" in link), "")
            image = next((image.get("src", "") for image in row.select("img[src]") if "flag" not in image.get("src", "")), "")
            teams.append({
                "section": section,
                "player": player,
                "best_result": best_result,
                "team_code": team_code,
                "paste_url": paste,
                "team_image_url": image,
                "team_pokemon": team_pokemon,
            })
    return teams


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("regulation_id", help="Configured regulation ID, e.g. REG_M_A")
    args = parser.parse_args()
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    try:
        source = config["regulations"][args.regulation_id.upper()]
    except KeyError as error:
        choices = ", ".join(sorted(config.get("regulations", {})))
        raise ValueError(f"Unknown Victory Road team source {args.regulation_id}; configured: {choices}") from error
    index_url = source["index_url"]
    robots = robots_for(index_url)
    if not robots.can_fetch(USER_AGENT, index_url):
        raise PermissionError(f"robots.txt disallows {index_url}")
    response = requests.get(index_url, headers=HEADERS, timeout=45)
    response.raise_for_status()
    teams = parse_rows(response.text)
    enrich_with_paste_details(teams)
    engine = BattleEngine.for_regulation(args.regulation_id.upper())
    for team in teams:
        resolve_team_names(team, engine)
    output = ROOT / source["output"]
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps({
        "schema_version": 1,
        "regulation_id": args.regulation_id.upper(),
        "source": {"name": config["source"], "index_url": index_url,
                   "robots_url": f"{urlparse(index_url).scheme}://{urlparse(index_url).netloc}/robots.txt",
                   "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                   "notice": "External tournament/ladder evidence; not a local legality source."},
        "teams": teams,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with_paste = sum(bool(team["paste_url"]) for team in teams)
    print(f"Wrote {output}: {len(teams)} rows, {with_paste} public paste links.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (PermissionError, ValueError, requests.RequestException) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(2)
