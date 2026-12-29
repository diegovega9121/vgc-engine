#!/usr/bin/env python3
"""Synchronize public VGCPastes teams into a regulation-specific JSON file.

The repository is a public Google Sheet.  Each configured tab is downloaded as
CSV, then its PokéPaste links are fetched and parsed into complete team sets.
Rows are upserted by Team ID, so rerunning the command updates changed rows and
does not duplicate existing teams.
"""

from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys
import time
import requests
from bs4 import BeautifulSoup


ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "data" / "meta_sources" / "vgcpaste_teams.json"
HEADERS = {"User-Agent": "VGC-Engine-VGCPastes/1.0 (+public research catalog)"}
POKEPASTE_HOST = "https://pokepast.es/"
NATURES = {
    "Adamant", "Bashful", "Bold", "Brave", "Calm", "Careful", "Docile", "Gentle",
    "Hardy", "Hasty", "Impish", "Jolly", "Lax", "Lonely", "Mild", "Modest", "Naive",
    "Naughty", "Quiet", "Quirky", "Rash", "Relaxed", "Sassy", "Serious", "Timid",
}
STAT_NAMES = {"HP": "hp", "Atk": "atk", "Def": "def", "SpA": "spa", "SpD": "spd", "Spe": "spe"}


def fetch_csv(config: dict, regulation: str, session: requests.Session) -> str:
    source = config["regulations"][regulation]
    url = f"https://docs.google.com/spreadsheets/d/{config['spreadsheet_id']}/export"
    response = session.get(url, params={"format": "csv", "gid": source["gid"]}, timeout=60)
    response.raise_for_status()
    return response.content.decode("utf-8-sig")


def _header_index(header: list[str]) -> dict[str, int]:
    return {name.strip().lower(): index for index, name in enumerate(header) if name.strip()}


def _cell(row: list[str], indexes: dict[str, int], name: str) -> str:
    index = indexes.get(name.lower())
    return row[index].strip() if index is not None and index < len(row) else ""


def parse_csv(text: str) -> list[dict]:
    rows = list(csv.reader(text.splitlines()))
    if len(rows) < 4:
        raise ValueError("VGCPastes CSV does not contain a header and team rows")
    header_row = next((index for index, row in enumerate(rows) if "Team ID" in row), None)
    if header_row is None:
        raise ValueError("VGCPastes CSV has no Team ID header")
    indexes = _header_index(rows[header_row])
    if "team id" not in indexes or "pokepaste" not in indexes:
        raise ValueError("VGCPastes CSV is missing Team ID or Pokepaste columns")

    teams = []
    for row in rows[header_row + 1:]:
        team_id = _cell(row, indexes, "team id")
        if not team_id or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*\d+", team_id):
            continue
        teams.append({
            "team_id": team_id,
            "team_description": _cell(row, indexes, "team description"),
            "creator": _cell(row, indexes, "full name"),
            "pokepaste_url": _cell(row, indexes, "pokepaste"),
            "evs_available": _cell(row, indexes, "evs").lower() == "yes",
            "paste_extracted": _cell(row, indexes, "extracted paste?"),
            "replica_status": _cell(row, indexes, "replica status"),
            "replica_code": _cell(row, indexes, "replica code\n(click text for image)"),
            "date_shared": _cell(row, indexes, "date shared"),
            "tournament_event": _cell(row, indexes, "tournament / event"),
            "rank": _cell(row, indexes, "rank"),
            "source_url": _cell(row, indexes, "link to source"),
            "report_video": _cell(row, indexes, "report / video"),
            "other_links": _cell(row, indexes, "other links"),
            "owner": _cell(row, indexes, "owner"),
            "pokemon_text": _cell(row, indexes, "pokemon text for copypasta"),
        })
    return teams


def _stat_points(evs: str) -> dict[str, int]:
    points: dict[str, int] = {}
    for amount, stat in re.findall(r"(\d+)\s*(HP|Atk|Def|SpA|SpD|Spe)\b", evs):
        points[STAT_NAMES[stat]] = int(amount)
    return points


def parse_pokepaste(html: str, url: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    sets = []
    for article in soup.select("article"):
        value = re.sub(r"\s+", " ", " ".join(article.stripped_strings)).strip()
        if "Ability:" not in value:
            continue
        header = re.match(r"(?P<name>.+?)\s+@\s+(?P<item>.+?)\s+Ability:\s*(?P<rest>.+)", value)
        if not header:
            continue
        name = header.group("name").strip()
        rest = header.group("rest")
        ability_match = re.match(
            r"(?P<ability>.+?)(?:\s+Level:\s*(?P<level>\d+))?"
            r"(?=\s+(?:EVs:|Tera Type:|IVs:|[A-Z][a-z]+ Nature)|\s+-\s+)(?P<rest>.*)",
            rest,
        )
        if not ability_match:
            continue
        tail = ability_match.group("rest")
        ev_match = re.search(r"\bEVs:\s*(.+?)(?=\s+(?:[A-Z][a-z]+) Nature\b|\s+Tera Type:|\s+IVs:|\s+-\s+|$)", tail)
        nature_match = re.search(r"\b(?P<nature>[A-Z][a-z]+) Nature\b", tail)
        tera_match = re.search(r"\bTera Type:\s*(?P<type>.+?)(?=\s+(?:IVs:|[A-Z][a-z]+ Nature\b)|\s+-\s+|$)", tail)
        moves = [move.strip() for move in re.findall(r"\s+-\s+(.+?)(?=\s+-\s+|$)", tail)]
        evs = ev_match.group(1).strip() if ev_match else ""
        record = {
            "name": name,
            "item": header.group("item").strip(),
            "ability": ability_match.group("ability").strip(),
            "level": int(ability_match.group("level")) if ability_match.group("level") else None,
            "evs": evs,
            "stat_points": _stat_points(evs),
            "nature": nature_match.group("nature") if nature_match else "",
            "tera_type": tera_match.group("type").strip() if tera_match else "",
            "moves": moves,
        }
        gender = re.search(r"\(([MF])\)\s*$", name)
        if gender:
            record["gender"] = gender.group(1)
        sets.append(record)
    if not sets:
        raise ValueError(f"No Pokémon sets found at {url}")
    return sets


def fetch_pokepaste(url: str, session: requests.Session) -> list[dict]:
    response = session.get(url, headers=HEADERS, timeout=45)
    response.raise_for_status()
    return parse_pokepaste(response.text, url)


def load_existing(path: Path) -> dict:
    if not path.exists():
        return {"schema_version": 1, "teams": []}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"Cannot read existing output {path}: {error}") from error
    if not isinstance(value, dict) or not isinstance(value.get("teams"), list):
        raise ValueError(f"Existing output {path} has an invalid schema")
    return value


def synchronize(
    regulation: str, config: dict, csv_text: str, output: Path, delay: float,
    refresh_existing: bool = False,
) -> tuple[int, int, int]:
    incoming = parse_csv(csv_text)
    document = load_existing(output)
    existing = {team.get("team_id"): team for team in document["teams"] if team.get("team_id")}
    session = requests.Session()
    session.headers.update(HEADERS)
    added = updated = failed = 0
    for position, team in enumerate(incoming, start=1):
        old = existing.get(team["team_id"], {})
        team["paste_details"] = old.get("paste_details")
        team["paste_error"] = ""
        url = team["pokepaste_url"]
        if url:
            unchanged = (
                old.get("pokepaste_url") == url
                and old.get("paste_details")
                and not refresh_existing
            )
            if unchanged:
                team["paste_details"] = old["paste_details"]
                team["paste_error"] = old.get("paste_error", "")
            else:
                try:
                    team["paste_details"] = fetch_pokepaste(url, session)
                except (requests.RequestException, ValueError) as error:
                    failed += 1
                    team["paste_error"] = str(error)
        if old:
            updated += 1
        else:
            added += 1
        existing[team["team_id"]] = team
        if position < len(incoming) and delay:
            time.sleep(delay)

    source = config["regulations"][regulation]
    document.update({
        "schema_version": 1,
        "regulation_id": regulation,
        "source": {
            "name": "VGCPastes Repository",
            "spreadsheet_url": config["spreadsheet_url"],
            "sheet_name": source["sheet_name"],
            "gid": source["gid"],
            "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        },
        "teams": sorted(existing.values(), key=lambda team: team["team_id"], reverse=True),
    })
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return added, updated, failed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("regulation", help="Configured regulation, e.g. REG_M_C")
    parser.add_argument("--input-csv", type=Path, help="Use a downloaded CSV instead of fetching Google Sheets")
    parser.add_argument("--delay", type=float, default=0.35, help="Seconds between PokéPaste requests")
    parser.add_argument("--refresh-existing", action="store_true", help="Refetch PokéPastes already present in the output")
    args = parser.parse_args()
    regulation = args.regulation.upper()
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    if regulation not in config.get("regulations", {}):
        raise ValueError(f"Unknown VGCPastes regulation {regulation}")
    session = requests.Session()
    session.headers.update(HEADERS)
    csv_text = args.input_csv.read_text(encoding="utf-8-sig") if args.input_csv else fetch_csv(config, regulation, session)
    output = ROOT / config["regulations"][regulation]["output"]
    added, updated, failed = synchronize(regulation, config, csv_text, output, args.delay, args.refresh_existing)
    print(f"Wrote {output}: {added} new, {updated} updated, {failed} PokéPaste failures.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, requests.RequestException) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(2)
