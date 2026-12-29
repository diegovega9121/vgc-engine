#!/usr/bin/env python3
"""Build a machine-readable Pokémon battle-mechanics catalog.

The catalog is a baseline from Pokémon Showdown's public client data.  A
regulation remains authoritative for legality and balance changes; this file
adds the behavior metadata (priority, targeting, flags, secondary effects and
ability descriptions) that is absent from the Serebii moveset tables.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re

import requests


MOVES_URL = "https://play.pokemonshowdown.com/data/moves.json"
ABILITIES_URL = "https://play.pokemonshowdown.com/data/abilities.js"
POKEDEX_URL = "https://play.pokemonshowdown.com/data/pokedex.json"
# Champions changes to Showdown's base data (flags, secondary chances): data/mods/champions/moves.ts, pinned.
CHAMPIONS_COMMIT = "4d52ec0f6f0f716ae2ad96bc83ac2d6ffaa5e23b"
CHAMPIONS_MOVES_URL = ("https://raw.githubusercontent.com/smogon/pokemon-showdown/"
                       f"{CHAMPIONS_COMMIT}/data/mods/champions/moves.ts")
HEADERS = {"User-Agent": "vgc-engine-mechanics/1.0 (+local research catalog)"}
MOD_ENTRY = re.compile(r"^\t(?P<id>[a-z0-9]+): \{\n(?P<body>.*?)^\t\},", re.DOTALL | re.MULTILINE)
MOD_ACCURACY = re.compile(r"^\t\taccuracy: (\d+|true),", re.MULTILINE)
MOD_FLAGS = re.compile(r"^\t\tflags: \{(?P<value>[^{}]*)\}", re.MULTILINE)
MOD_SECONDARY = re.compile(r"^\t\tsecondary: \{(?P<value>.*?)^\t\t\}", re.DOTALL | re.MULTILINE)
MOD_SECONDARIES = re.compile(r"^\t\tsecondaries: \[(?P<value>.*?)^\t\t\]", re.DOTALL | re.MULTILINE)
MOD_CHANCE = re.compile(r"chance: (\d+)")
ABILITY_ENTRY = re.compile(r"(?P<id>[a-z0-9]+):\{(?P<body>(?:[^{}]|\{[^{}]*\})*)\}(?:,|;)", re.DOTALL)
STRING_FIELD = re.compile(r'(?P<key>name|desc|shortDesc):"(?P<value>(?:\\.|[^"\\])*)"')
NUMBER_FIELD = re.compile(r"(?P<key>num|rating|on[A-Za-z]+Priority):(?P<value>-?[0-9.]+)")
FLAGS_FIELD = re.compile(r"flags:\{(?P<value>[^{}]*)\}")

MOVE_FIELDS = (
    "num", "accuracy", "basePower", "category", "critRatio", "name", "pp", "priority", "target", "type",
    "flags", "secondary", "secondaries", "self", "selfBoost", "drain", "recoil", "multihit", "multiaccuracy",
    "breaksProtect", "ignoreAbility", "ignoreDefensive", "ignoreEvasion", "willCrit", "ohko",
    "forceSwitch", "overrideDefensiveStat", "overrideOffensivePokemon", "volatileStatus", "status", "weather", "terrain", "pseudoWeather", "slotCondition",
    "sideCondition", "desc", "shortDesc",
)


def fetch(url: str) -> requests.Response:
    response = requests.get(url, headers=HEADERS, timeout=45)
    response.raise_for_status()
    return response


def parse_abilities(source: str) -> dict[str, dict[str, object]]:
    """Extract public client metadata without executing downloaded JavaScript."""
    abilities: dict[str, dict[str, object]] = {}
    for match in ABILITY_ENTRY.finditer(source):
        body = match["body"]
        strings = {field["key"]: bytes(field["value"], "utf-8").decode("unicode_escape")
                   for field in STRING_FIELD.finditer(body)}
        if "name" not in strings:
            continue
        numbers: dict[str, int | float] = {}
        for field in NUMBER_FIELD.finditer(body):
            value = float(field["value"])
            numbers[field["key"]] = int(value) if value.is_integer() else value
        flags_match = FLAGS_FIELD.search(body)
        flags = []
        if flags_match:
            flags = re.findall(r"([A-Za-z]+):1", flags_match["value"])
        abilities[match["id"]] = {
            "id": match["id"],
            "name": strings["name"],
            "desc": strings.get("desc", ""),
            "shortDesc": strings.get("shortDesc", ""),
            "flags": sorted(flags),
            **numbers,
        }
    if len(abilities) < 100:
        raise ValueError(f"Could only parse {len(abilities)} abilities; source format may have changed")
    return abilities


def normalize_moves(source: dict[str, dict[str, object]]) -> dict[str, dict[str, object]]:
    moves: dict[str, dict[str, object]] = {}
    for move_id, move in source.items():
        record = {field: move[field] for field in MOVE_FIELDS if field in move}
        record["id"] = move_id
        record["flags"] = sorted(record.get("flags", {}))
        moves[move_id] = record
    if len(moves) < 500:
        raise ValueError(f"Could only parse {len(moves)} moves; source format may have changed")
    return moves


def parse_champions_moves(source: str) -> dict[str, dict[str, object]]:
    """Overlay fields from the Champions mod: accuracy, flags and secondary chances (read as text, not executed)."""
    overlay: dict[str, dict[str, object]] = {}
    for match in MOD_ENTRY.finditer(source):
        body, record = match["body"], {}
        if accuracy := MOD_ACCURACY.search(body):
            record["accuracy"] = True if accuracy[1] == "true" else int(accuracy[1])
        if flags := MOD_FLAGS.search(body):
            record["flags"] = sorted(re.findall(r"([A-Za-z]+): 1", flags["value"]))
        if (secondary := MOD_SECONDARY.search(body)) and (chance := MOD_CHANCE.search(secondary["value"])):
            record["secondary_chance"] = int(chance[1])
        if secondaries := MOD_SECONDARIES.search(body):
            record["secondaries_chances"] = [int(c) for c in MOD_CHANCE.findall(secondaries["value"])]
        if record:
            overlay[match["id"]] = record
    if len(overlay) < 10:
        raise ValueError(f"Could only parse {len(overlay)} Champions move overrides; source format may have changed")
    return overlay


def write_champions_overlay(output: Path) -> int:
    moves = parse_champions_moves(fetch(CHAMPIONS_MOVES_URL).text)
    overlay = {"schema_version": 1,
               "source": {"provider": "pokemon-showdown data/mods/champions/moves.ts", "url": CHAMPIONS_MOVES_URL,
                          "commit": CHAMPIONS_COMMIT, "status": "comunitaria",
                          "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds")},
               "moves": moves}
    output.write_text(json.dumps(overlay, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Wrote {output}: {len(moves)} Champions move overrides.")
    return 0


def normalize_pokemon(source: dict[str, dict[str, object]]) -> dict[str, dict[str, object]]:
    """Keep only stable identity and weight metadata needed by damage rules."""
    pokemon = {
        pokemon_id: {
            "id": pokemon_id,
            "name": record.get("name", pokemon_id),
            "weightkg": record["weightkg"],
        }
        for pokemon_id, record in source.items()
        if isinstance(record.get("weightkg"), (int, float)) and record.get("name")
    }
    if len(pokemon) < 500:
        raise ValueError(f"Could only parse {len(pokemon)} Pokémon weights; source format may have changed")
    return pokemon


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("data/battle_mechanics/pokemon_showdown.json"))
    parser.add_argument("--champions-overlay", type=Path, nargs="?",
                        const=Path("data/battle_mechanics/champions_overlay.json"),
                        help="only (re)build the Champions move overlay at the pinned commit")
    args = parser.parse_args()
    if args.champions_overlay:
        return write_champions_overlay(args.champions_overlay)

    moves = normalize_moves(fetch(MOVES_URL).json())
    abilities = parse_abilities(fetch(ABILITIES_URL).text)
    pokemon = normalize_pokemon(fetch(POKEDEX_URL).json())
    catalog = {
        "schema_version": 1,
        "source": {
            "provider": "Pokémon Showdown public client data",
            "moves_url": MOVES_URL,
            "abilities_url": ABILITIES_URL,
            "pokedex_url": POKEDEX_URL,
            "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "notice": "Baseline mechanics only. Regulation JSON and regulation-specific catalogs override balance and legality.",
        },
        "moves": moves,
        "abilities": abilities,
        "pokemon": pokemon,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(catalog, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Wrote {args.output}: {len(moves)} moves, {len(abilities)} abilities, {len(pokemon)} weights.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
