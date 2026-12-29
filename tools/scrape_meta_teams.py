#!/usr/bin/env python3
"""Collect public MetaVGC team pages for a declared regulation.

Usage:
    python tools/scrape_meta_teams.py REG_M_B
    python tools/scrape_meta_teams.py REG_M_C --max-teams 20

The source is supplementary evidence, never a replacement for local legality,
move, item, or mechanics data. Output is written to the regulation's own
``teams-meta/metavgc-teams.json`` with source URLs and validation warnings.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from difflib import get_close_matches
import json
from pathlib import Path
import re
import sys
import time
from typing import Any
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup


for stream in (sys.stdout, sys.stderr):
    if hasattr(stream, "reconfigure"):
        stream.reconfigure(encoding="utf-8", errors="backslashreplace")


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from vgc_engine.battle import BattleEngine
from vgc_engine.regulations import RegulationRepository
from vgc_engine.species_names import aliases_for


SOURCE_NAME = "MetaVGC"
USER_AGENT = "VGC-Engine-MetaTeams/1.0 (+local research catalog; respectful 1 request/second)"
HEADERS = {"User-Agent": USER_AGENT}
TEAM_PATH = re.compile(r"^/teams/[^/?#]+$")
EXCLUDED_TEAM_PREFIXES = ("/teams/featured/", "/teams/with/", "/teams/finder", "/teams/tournaments")


def fetch(session: requests.Session, url: str) -> str:
    response = session.get(url, timeout=45)
    response.raise_for_status()
    return response.text


def robots_for(url: str) -> RobotFileParser:
    parsed = urlparse(url)
    robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
    response = requests.get(robots_url, headers=HEADERS, timeout=45)
    response.raise_for_status()
    robots = RobotFileParser()
    robots.set_url(robots_url)
    # urllib (used by RobotFileParser.read) is rejected by this site's edge
    # while the same public robots document is available to our identified
    # HTTP client. Parse that document directly rather than treating a 403 as
    # a blanket prohibition.
    robots.parse(response.text.splitlines())
    return robots


def discover_team_urls(index_html: str, index_url: str) -> list[str]:
    soup = BeautifulSoup(index_html, "html.parser")
    urls = {
        urljoin(index_url, anchor["href"])
        for anchor in soup.select("a[href]")
        if TEAM_PATH.match(anchor["href"])
        and not anchor["href"].startswith(EXCLUDED_TEAM_PREFIXES)
    }
    return sorted(urls)


def json_ld_objects(page: str) -> list[dict[str, Any]]:
    soup = BeautifulSoup(page, "html.parser")
    objects: list[dict[str, Any]] = []
    for script in soup.find_all("script", {"type": "application/ld+json"}):
        try:
            data = json.loads(script.string or "")
        except json.JSONDecodeError:
            continue
        objects.extend(data if isinstance(data, list) else [data])
    return [value for value in objects if isinstance(value, dict)]


def parse_member(description: str, source_name: str) -> dict[str, Any]:
    fields = [value.strip() for value in description.split("|")]
    values = {key: "" for key in ("ability", "item", "nature")}
    moves: list[str] = []
    mega = False
    for field in fields:
        if field == "Mega Evolution":
            mega = True
        elif field.startswith("Ability: "):
            values["ability"] = field.removeprefix("Ability: ")
        elif field.startswith("Item: "):
            values["item"] = field.removeprefix("Item: ")
        elif field.startswith("Nature: "):
            values["nature"] = field.removeprefix("Nature: ")
        elif field.startswith("Moves: "):
            moves = [move.strip() for move in field.removeprefix("Moves: ").split(",") if move.strip()]
    return {"source_name": source_name, "mega": mega, **values, "moves": moves, "raw_description": description}


def parse_team_page(page: str, source_url: str) -> dict[str, Any] | None:
    web_page = next((obj for obj in json_ld_objects(page) if obj.get("@type") == "WebPage" and "mainEntity" in obj), None)
    if not web_page or not isinstance(web_page.get("mainEntity"), dict):
        return None
    team = web_page["mainEntity"]
    members = [
        parse_member(str(member.get("description", "")), str(member.get("name", "")))
        for member in team.get("member", [])
        if isinstance(member, dict)
    ]
    title = str(web_page.get("name", ""))
    placing = re.search(r"#(\d+)(?:st|nd|rd|th)\b", title, re.IGNORECASE)
    coach = team.get("coach", {})
    return {
        "source_url": source_url,
        "title": title,
        "event": next((str(value.get("name")) for value in web_page.get("about", []) if isinstance(value, dict)), ""),
        "placing": int(placing.group(1)) if placing else None,
        "player": str(coach.get("name", "")) if isinstance(coach, dict) else "",
        "members": members,
    }


def _normalized(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.casefold().replace("’", "").replace("'", ""))


def pokemon_aliases(name: str) -> set[str]:
    """Compatibility alias for the engine's shared structural name parser."""
    return aliases_for(name)


def resolve_pokemon_name(source_name: str, engine: BattleEngine) -> str | None:
    try:
        return engine.resolve_species(source_name)
    except ValueError:
        return None


def resolve_catalog_name(source_name: str, catalog: dict[str, Any]) -> str | None:
    """Resolve capitalization and one-character source typos against an active catalog."""
    normalized = _normalized(source_name)
    names = {_normalized(name): name for name in catalog}
    if normalized in names:
        return names[normalized]
    close = get_close_matches(normalized, names, n=1, cutoff=0.88)
    return names[close[0]] if close else None


def matches_regulation(team: dict[str, Any], marker: str) -> bool:
    """Accept provider spellings such as M-B, M B and MB without substring false positives."""
    letters = [re.escape(character) for character in marker if character.isalnum()]
    pattern = r"\b" + r"[-\s]?".join(letters) + r"\b"
    evidence = f"{team['title']} {team['event']}"
    return bool(re.search(pattern, evidence, re.IGNORECASE))


def validate_team(team: dict[str, Any], engine: BattleEngine) -> list[str]:
    warnings: list[str] = []
    for member in team["members"]:
        source_name = str(member["source_name"])
        resolved = resolve_pokemon_name(source_name, engine)
        member["pokemon"] = resolved
        if not resolved:
            warnings.append(f"Unresolved Pokémon name: {source_name}")
            continue
        data = engine.pokemon[resolved]
        ability = str(member["ability"])
        if ability and ability.casefold() not in {value.casefold() for value in data["abilities"]}:
            warnings.append(f"{resolved}: ability not in roster data: {ability}")
        legal_moves = engine.legal_moves(resolved)
        canonical_moves: list[str] = []
        for move in member["moves"]:
            canonical_move = resolve_catalog_name(move, legal_moves)
            if not canonical_move:
                warnings.append(f"{resolved}: move absent from active catalog: {move}")
                canonical_moves.append(move)
                continue
            canonical_moves.append(canonical_move)
            if engine.regulation.is_move_banned(resolved, canonical_move):
                warnings.append(f"{resolved}: banned move: {canonical_move}")
        member["moves"] = canonical_moves
        item = str(member["item"])
        if item and engine.regulation.is_item_banned(item):
            warnings.append(f"{resolved}: banned item: {item}")
        elif item and engine.items and _normalized(item) not in engine.items:
            warnings.append(f"{resolved}: item does not exist in {engine.regulation.regulation_id}: {item}")
    return warnings


def catalog_compatible(warnings: list[str]) -> bool:
    """A missing provider marker may be accepted only with local legality evidence."""
    disqualifying = ("Unresolved Pokémon name:", "move absent from active catalog:", "banned move:",
                     "banned item:", "item does not exist")
    return not any(any(marker in warning for marker in disqualifying) for warning in warnings)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("regulation_id", help="Declared regulation ID, for example REG_M_B")
    parser.add_argument("--max-teams", type=int, default=0, help="Maximum public team pages to request (0 means every discovered page)")
    parser.add_argument("--delay", type=float, default=1.0, help="Seconds between public page requests")
    args = parser.parse_args()
    if args.max_teams < 0 or args.delay < 0:
        raise ValueError("--max-teams and --delay cannot be negative")

    regulation = RegulationRepository().load(args.regulation_id)
    index_url = regulation.data_sources.get("meta_teams_index")
    marker = regulation.data_sources.get("meta_teams_marker")
    if not index_url or not marker:
        raise ValueError(f"{regulation.regulation_id} needs meta_teams_index and meta_teams_marker data sources")
    robots = robots_for(index_url)
    if not robots.can_fetch(USER_AGENT, index_url):
        raise PermissionError(f"robots.txt disallows {index_url} for {USER_AGENT}")

    engine = BattleEngine(regulation)
    session = requests.Session()
    session.headers.update(HEADERS)
    candidates = discover_team_urls(fetch(session, index_url), index_url)
    if args.max_teams:
        candidates = candidates[:args.max_teams]
    print(f"Scraping {regulation.regulation_id}: {len(candidates)} public {SOURCE_NAME} team pages from {index_url}")

    teams: list[dict[str, Any]] = []
    skipped = 0
    for position, team_url in enumerate(candidates, start=1):
        if not robots.can_fetch(USER_AGENT, team_url):
            skipped += 1
            continue
        try:
            parsed = parse_team_page(fetch(session, team_url), team_url)
            if not parsed:
                skipped += 1
            else:
                parsed["validation_warnings"] = validate_team(parsed, engine)
                marked = matches_regulation(parsed, marker)
                if marked or catalog_compatible(parsed["validation_warnings"]):
                    parsed["regulation_evidence"] = (
                        "provider regulation marker" if marked
                        else "local roster, move and item catalogs compatible; provider marker absent"
                    )
                    teams.append(parsed)
                    print(f"[{position}/{len(candidates)}] kept #{parsed['placing'] or '?'} {parsed['title']}", flush=True)
                else:
                    skipped += 1
        except (requests.RequestException, ValueError) as error:
            skipped += 1
            print(f"[{position}/{len(candidates)}] skipped {team_url}: {error}", file=sys.stderr, flush=True)
        if position < len(candidates):
            time.sleep(args.delay)

    output_dir = ROOT / regulation.regulation_id.lower().replace("_", "-") / "teams-meta"
    output_dir.mkdir(parents=True, exist_ok=True)
    output = output_dir / "metavgc-teams.json"
    payload = {
        "schema_version": 1,
        "regulation_id": regulation.regulation_id,
        "source": {
            "name": SOURCE_NAME,
            "index_url": index_url,
            "robots_url": f"{urlparse(index_url).scheme}://{urlparse(index_url).netloc}/robots.txt",
            "regulation_marker": marker,
            "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "notice": "Supplementary public source. A page is retained with an explicit provider marker or local catalog-compatibility evidence; local regulation catalogs remain authoritative.",
        },
        "discovered_pages": len(candidates),
        "skipped_pages": skipped,
        "teams": teams,
    }
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {output}: {len(teams)} teams kept, {skipped} pages skipped.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (KeyError, PermissionError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(2)
