"""Scrape a published GameWith regulation delta and build local research catalogs.

The source lists the delta (e.g. M-C, M-D), not the full regulation.  This program
merges the confirmed additions into the previous regulation's roster and item
catalog, because the sources state that no previously legal Pokémon, held item, or
ability was removed.  It also writes the new abilities and, when the page has them,
the move changes as separate, traceable documents.  ``--label`` and
``--expected-counts`` come from the regulation JSON (``tools/scrape_regulation.py``).
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
import time
from pathlib import Path

import requests
from bs4 import BeautifulSoup, Tag


SOURCE_URL = "https://gamewith.ai/pokemon-champions/en/articles/regulation-mc"
# ponytail: module-level labels, overwritten once by main(); pass them around if this becomes a library.
LABEL, BASE_LABEL = "M-C", "M-B"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; Regulation-delta-scraper/1.0)"}
TYPE_NAMES = {
    "Normal", "Fire", "Water", "Electric", "Grass", "Ice", "Fighting",
    "Poison", "Ground", "Flying", "Psychic", "Bug", "Rock", "Ghost",
    "Dragon", "Dark", "Steel", "Fairy",
}
EXPECTED_COUNTS = {
    "mega_pokemon": 6,
    "standard_pokemon": 29,
    "items": 18,
    "abilities": 15,
    "moves": 14,
    "banned_moves": 3,
    "pp_changes": 2,
}
# Cards whose name collides with an existing roster entry of the same dex.
FORM_RENAMES = {
    ("0658", "Greninja", "Battle Bond"): "Greninja (Battle Bond)",
}
# GameWith shows one Mega card for a Mega that exists in several forms
# (Serebii and Showdown list all three Mega Tatsugiri, same stats).
MEGA_FORM_EXPANSIONS = {
    "Mega Tatsugiri (Curly Form)": ("Curly Form", "Droopy Form", "Stretchy Form"),
}
# The source presents these four cards with the shared species name but distinct
# form sprites.  Preserve their canonical form names instead of collapsing
# them into a single Species-Clause entry.
DUPLICATE_FORM_NAMES = {
    ("0931", "Squawkabilly"): (
        "Green Plumage", "Blue Plumage", "Yellow Plumage", "White Plumage",
    ),
}


def text(node: Tag) -> str:
    return " ".join(node.get_text(" ", strip=True).split())


def fetch(session: requests.Session, url: str) -> str:
    last_error: Exception | None = None
    for attempt in range(3):
        try:
            response = session.get(url, timeout=45)
            response.raise_for_status()
            return response.text
        except requests.RequestException as error:
            last_error = error
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"{url}: {last_error}")


def escape_cell(value: str) -> str:
    return html.unescape(value).replace("|", "\\|").replace("\n", " ")


def type_names(node: Tag) -> str:
    types = [text(span) for span in node.find_all("span") if text(span) in TYPE_NAMES]
    if not types:
        raise ValueError(f"No Pokémon type found in: {text(node)!r}")
    return " / ".join(types)


def stat_values(node: Tag) -> list[str]:
    values: list[str] = []
    for stat in node.find_all("div", recursive=False):
        value = stat.find("dd")
        if value is None:
            continue
        match = re.search(r"\d+", text(value))
        if match:
            values.append(match.group())
    if len(values) != 6:
        raise ValueError(f"Expected six base stats, found {values!r}")
    return values


def dex_from_image(card: Tag) -> str:
    image = card.find("img", src=re.compile(r"/gacha/\d+"))
    if image is None:
        raise ValueError(f"No Pokédex image in card: {text(card)[:80]!r}")
    match = re.search(r"/gacha/(\d+)", image.get("src", ""))
    if not match:
        raise ValueError(f"Cannot read Pokédex number from {image.get('src')!r}")
    return match.group(1).zfill(4)


def parse_mega_pokemon(section: Tag) -> list[dict[str, str]]:
    heading = next((h for h in section.find_all("h3") if text(h).startswith("Mega Evolutions")), None)
    if heading is None:
        raise ValueError("mega-evolution heading not found")
    grid = heading.find_next_sibling("div")
    if grid is None:
        raise ValueError("mega-evolution cards not found")
    pokemon: list[dict[str, str]] = []
    for card in grid.find_all("div", recursive=False):
        image = card.find("img", alt=True)
        name = image.get("alt", "").strip() if image else ""
        stats = card.find("dl")
        ability = card.find("a", href=re.compile(r"/abilities/"))
        if not name or stats is None or ability is None:
            raise ValueError(f"Incomplete mega-evolution card: {text(card)[:120]!r}")
        values = stat_values(stats)
        pokemon.append(
            {
                "dex": dex_from_image(card),
                "name": name,
                "type": type_names(card),
                "hp": values[0], "atk": values[1], "def": values[2],
                "spa": values[3], "spd": values[4], "spe": values[5],
                "total": str(sum(map(int, values))),
                "abilities": text(ability),
            }
        )
    expanded: list[dict[str, str]] = []
    for entry in pokemon:
        forms = MEGA_FORM_EXPANSIONS.get(entry["name"])
        stem = re.sub(r"\s*\([^)]*\)$", "", entry["name"])
        expanded.extend({**entry, "name": f"{stem} ({form})"} for form in forms) if forms else expanded.append(entry)
    return expanded


def parse_standard_pokemon(section: Tag) -> list[dict[str, str]]:
    table = section.find("table")
    if table is None:
        raise ValueError("standard-Pokémon table not found")
    pokemon: list[dict[str, str]] = []
    for row in table.find_all("tr")[1:]:
        cells = row.find_all("td", recursive=False)
        if len(cells) != 12:
            raise ValueError(f"Unexpected Pokémon row: {text(row)!r}")
        stats = []
        for cell in cells[4:10]:
            match = re.search(r"\d+", text(cell))
            if not match:
                raise ValueError(f"Missing base stat in row: {text(row)!r}")
            stats.append(match.group())
        total = re.search(r"\d+", text(cells[10]))
        if total is None:
            raise ValueError(f"Missing base-stat total in row: {text(row)!r}")
        abilities = [text(link).removesuffix(" (HA)") for link in cells[11].find_all("a")]
        if not abilities:
            raise ValueError(f"Missing abilities in row: {text(row)!r}")
        pokemon.append(
            {
                "dex": text(cells[0]).zfill(4),
                "name": text(cells[2]),
                "type": type_names(cells[3]),
                "hp": stats[0], "atk": stats[1], "def": stats[2],
                "spa": stats[3], "spd": stats[4], "spe": stats[5],
                "total": total.group(),
                "abilities": " / ".join(abilities),
            }
        )
    for entry in pokemon:
        entry["name"] = FORM_RENAMES.get((entry["dex"], entry["name"], entry["abilities"]), entry["name"])
    grouped: dict[tuple[str, str], list[dict[str, str]]] = {}
    for entry in pokemon:
        grouped.setdefault((entry["dex"], entry["name"]), []).append(entry)
    for key, entries in grouped.items():
        if len(entries) == 1:
            continue
        form_names = DUPLICATE_FORM_NAMES.get(key)
        if form_names is None or len(form_names) != len(entries):
            raise ValueError(f"Unrecognised repeated form cards: {key}")
        for entry, form_name in zip(entries, form_names, strict=True):
            entry["name"] = f"{entry['name']} ({form_name})"
    return pokemon


def parse_items(section: Tag) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    for grid in section.find_all("div", class_=re.compile(r"\bgrid\b"), recursive=False):
        for card in grid.find_all("a", recursive=False):
            name_image = card.find("img", alt=True)
            name = name_image.get("alt", "").strip() if name_image else ""
            match = re.search(r"/items/(\d+)", card.get("href", ""))
            if not name or not match:
                raise ValueError(f"Incomplete item card: {text(card)!r}")
            card_text = text(card)
            effect = card_text[len(name) :].strip()
            if not effect:
                raise ValueError(f"Missing item effect: {name}")
            items.append({"id": match.group(1), "name": name, "effect": effect})
    return items


def parse_abilities(section: Tag) -> list[dict[str, str]]:
    abilities: list[dict[str, str]] = []
    for card in section.select("ul li a[href*='/abilities/']"):
        span, effect_node = card.find("span"), card.find_parent("li").find("p")
        if span is not None:            # M-C layout: <a><span>name</span> effect</a>
            name = text(span)
            effect = text(card)[len(name) :].strip()
        else:                           # M-D layout: <a>name</a> ... <p>effect</p>
            name, effect = text(card), text(effect_node) if effect_node else ""
        if not name or not effect:
            raise ValueError(f"Incomplete ability card: {text(card)!r}")
        abilities.append({"name": name, "effect": effect})
    return abilities


def parse_moves(section: Tag) -> tuple[list[dict[str, str]], list[str]]:
    table = section.find("table")
    if table is None:
        raise ValueError("move table not found")
    moves: list[dict[str, str]] = []
    for row in table.find_all("tr")[1:]:
        cells = row.find_all("td", recursive=False)
        if len(cells) != 6:
            raise ValueError(f"Unexpected move row: {text(row)!r}")
        learners = ", ".join(text(link) for link in cells[5].find_all("a"))
        moves.append(
            {
                "name": text(cells[0]), "type": text(cells[1]),
                "category": text(cells[2]), "power": text(cells[3]),
                "accuracy": text(cells[4]), "learned_by": learners,
            }
        )
    power_heading = next((h for h in section.find_all("h3") if text(h).startswith("Moves With Changed Power")), None)
    if power_heading is None:
        raise ValueError("changed-power heading not found")
    changes_list = power_heading.find_next_sibling("ul")
    if changes_list is None:
        raise ValueError("changed-power list not found")
    return moves, [text(item) for item in changes_list.find_all("li", recursive=False)]


def parse_balance(section: Tag) -> tuple[list[dict[str, str]], list[str]]:
    lists = section.find_all("ul", recursive=False)
    if len(lists) != 2:
        raise ValueError("Expected move-ban and PP-change lists")
    bans: list[dict[str, str]] = []
    for item in lists[0].find_all("li", recursive=False):
        labels = [text(link) for link in item.find_all("a")]
        if len(labels) < 2:
            raise ValueError(f"Incomplete move ban: {text(item)!r}")
        bans.append({"pokemon": labels[0], "moves": ", ".join(labels[1:])})
    pp_changes = [text(item) for item in lists[1].find_all("li", recursive=False)]
    return bans, pp_changes


def parse_m_b_roster(path: Path) -> list[dict[str, str]]:
    roster: list[dict[str, str]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not re.match(r"^\|\s*#\d{4}\s*\|", line):
            continue
        cells = [cell.strip() for cell in line.split("|")]
        if len(cells) != 13:
            raise ValueError(f"Unexpected base roster row: {line!r}")
        roster.append(
            {
                "dex": cells[1][1:], "name": cells[2], "type": cells[3],
                "hp": cells[4], "atk": cells[5], "def": cells[6],
                "spa": cells[7], "spd": cells[8], "spe": cells[9],
                "total": cells[10], "abilities": cells[11],
            }
        )
    if not roster:
        raise ValueError(f"No roster rows found in {path}")
    return roster


def parse_m_b_items(path: Path) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not re.match(r"^\|\s*\d+\s*\|", line):
            continue
        cells = [cell.strip() for cell in line.split("|")]
        if len(cells) != 7:
            raise ValueError(f"Unexpected base item row: {line!r}")
        items.append(
            {"id": cells[1], "name": cells[2], "category": cells[3], "how": cells[4], "effect": cells[5]}
        )
    if not items:
        raise ValueError(f"No item rows found in {path}")
    return items


def merge_records(existing: list[dict[str, str]], additions: list[dict[str, str]], kind: str) -> list[dict[str, str]]:
    merged: dict[tuple[str, str], dict[str, str]] = {}
    for record in existing + additions:
        key = (record["dex"], record["name"])
        if key in merged:
            raise ValueError(f"Duplicate {kind}: #{record['dex']} {record['name']}")
        merged[key] = record
    return sorted(merged.values(), key=lambda item: (int(item["dex"]), item["name"].casefold()))


def merge_items(existing: list[dict[str, str]], additions: list[dict[str, str]]) -> list[dict[str, str]]:
    merged = {item["id"]: item for item in existing}
    for item in additions:
        if item["id"] in merged:
            raise ValueError(f"Duplicate item ID: {item['id']}")
        merged[item["id"]] = {
            **item,
            "category": "Mega Stone" if item["name"].endswith("ite") or item["name"].endswith("ite Z") else "Item",
            "how": f"New in Regulation {LABEL}",
        }
    return sorted(merged.values(), key=lambda item: int(item["id"]))


def write_roster(output: Path, roster: list[dict[str, str]]) -> None:
    with output.open("w", encoding="utf-8", newline="\n") as file:
        file.write(f"# Pokemon Champions - Regulation {LABEL} Pokemon List\n\n")
        file.write(f"Fuente de las adiciones {LABEL}: {SOURCE_URL}\n\n")
        file.write(f"{LABEL} conserva el roster de {BASE_LABEL} y añade las entradas publicadas para {LABEL}. ")
        file.write(f"Total: {len(roster)} Pokemon disponibles, incluidas formas y Mega Evolutions.\n\n")
        file.write("| Dex | Pokemon | Type | HP | Atk | Def | SpA | SpD | Spe | Total | Abilities |\n")
        file.write("| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |\n")
        for pokemon in roster:
            file.write(
                "| #{dex} | {name} | {type} | {hp} | {atk} | {def} | {spa} | {spd} | {spe} | {total} | {abilities} |\n".format(
                    **{key: escape_cell(value) for key, value in pokemon.items()}
                )
            )


def stone_effect(item: dict[str, str]) -> str:
    """Only fact kept from a source effect text: which Pokémon a Mega Stone evolves, and into what."""
    if item["category"] != "Mega Stone":
        return ""
    match = (re.search(r"allows (.+?) to Mega Evolve(?: into (Mega [^.]+))?", item["effect"], re.IGNORECASE)
             or re.search(r"^(.+?) can Mega Evolve(?: into (Mega [^.]+))?", item["effect"]))
    if not match:
        raise ValueError(f"Mega Stone without a readable holder: {item['name']}: {item['effect']!r}")
    holder, form = match.groups()
    return f"Allows {holder} to Mega Evolve" + (f" into {form}." if form else ".")


def write_items(output: Path, items: list[dict[str, str]]) -> None:
    with output.open("w", encoding="utf-8", newline="\n") as file:
        file.write(f"# Pokemon Champions - Regulation {LABEL} Item List\n\n")
        file.write(f"Fuente de las adiciones {LABEL}: {SOURCE_URL}\n\n")
        file.write(f"{LABEL} conserva los objetos de {BASE_LABEL} y añade los objetos confirmados para {LABEL}. ")
        file.write(f"Total: {len(items)} held items disponibles.\n\n")
        file.write("| ID | Item | Category | How to Get | Effect |\n")
        file.write("| ---: | --- | --- | --- | --- |\n")
        for item in items:
            file.write(
                "| {id} | {name} | {category} | {how} | {effect} |\n".format(
                    **{key: escape_cell(value) for key, value in {**item, "effect": stone_effect(item)}.items()}
                )
            )


def write_abilities(output: Path, abilities: list[dict[str, str]]) -> None:
    with output.open("w", encoding="utf-8", newline="\n") as file:
        file.write(f"# Pokemon Champions - Regulation {LABEL} New Abilities\n\n")
        file.write(f"Fuente: {SOURCE_URL}\n\n")
        file.write(f"Habilidades añadidas en {LABEL}: {len(abilities)}.\n\n")
        file.write("| Ability | Effect |\n| --- | --- |\n")
        for ability in abilities:
            file.write("| {name} | {effect} |\n".format(**{key: escape_cell(value) for key, value in ability.items()}))


def write_moves(output: Path, moves: list[dict[str, str]], power_changes: list[str], bans: list[dict[str, str]], pp_changes: list[str]) -> None:
    with output.open("w", encoding="utf-8", newline="\n") as file:
        file.write(f"# Pokemon Champions - Regulation {LABEL} Move Changes\n\n")
        file.write(f"Fuente: {SOURCE_URL}\n\n")
        file.write(f"## New Moves ({len(moves)})\n\n")
        file.write("| Move | Type | Category | Power | Accuracy | Learned By |\n")
        file.write("| --- | --- | --- | ---: | ---: | --- |\n")
        for move in moves:
            file.write("| {name} | {type} | {category} | {power} | {accuracy} | {learned_by} |\n".format(**{key: escape_cell(value) for key, value in move.items()}))
        file.write("\n## Changed Power\n\n")
        for change in power_changes:
            file.write(f"- {escape_cell(change)}\n")
        file.write("\n## Moves Banned on Specific Pokemon\n\n| Pokemon | Banned moves |\n| --- | --- |\n")
        for ban in bans:
            file.write("| {pokemon} | {moves} |\n".format(**{key: escape_cell(value) for key, value in ban.items()}))
        file.write("\n## PP Changes\n\n")
        for change in pp_changes:
            file.write(f"- {escape_cell(change)}\n")


def main() -> int:
    global SOURCE_URL, LABEL, BASE_LABEL
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-url", default=SOURCE_URL)
    parser.add_argument("--label", default=LABEL, help="Regulation label, e.g. M-D")
    parser.add_argument("--base-label", default=BASE_LABEL, help="Label of the regulation being extended")
    parser.add_argument("--expected-counts", type=json.loads, default=EXPECTED_COUNTS,
                        help="JSON object; a moves/balance section counted 0 is not parsed")
    parser.add_argument("--m-b-roster", "--base-roster", dest="m_b_roster", type=Path,
                        default=Path("data/catalogs/reg_m_b/reg-m-b-pkm-list.md"))
    parser.add_argument("--m-b-items", "--base-items", dest="m_b_items", type=Path,
                        default=Path("data/catalogs/reg_m_b/item-list.md"))
    parser.add_argument("--output-dir", type=Path, default=Path("data/catalogs/reg_m_c"))
    args = parser.parse_args()
    SOURCE_URL, LABEL, BASE_LABEL = args.source_url, args.label, args.base_label
    expected, prefix = args.expected_counts, "reg-" + args.label.lower()

    session = requests.Session()
    session.headers.update(HEADERS)
    soup = BeautifulSoup(fetch(session, args.source_url), "html.parser")
    pokemon_section = soup.select_one("#new-pokemon")
    items_section = soup.select_one("#new-items")
    abilities_section = soup.select_one("#new-abilities")
    moves_section = soup.select_one("#new-moves")
    balance_section = soup.select_one("#balance")
    # The M-D page has no move table and a different balance layout (global patch
    # notes); those sections are parsed only when the expected counts declare them.
    has_moves = bool(expected.get("moves"))
    has_balance = bool(expected.get("banned_moves") or expected.get("pp_changes"))
    required = (pokemon_section, items_section, abilities_section,
                moves_section if has_moves else True, balance_section if has_balance else True)
    if not all(required):
        raise ValueError(f"One or more required Regulation {LABEL} sections are missing")

    mega_pokemon = parse_mega_pokemon(pokemon_section)
    standard_pokemon = parse_standard_pokemon(pokemon_section)
    additions = mega_pokemon + standard_pokemon
    items = parse_items(items_section)
    abilities = parse_abilities(abilities_section)
    moves, power_changes = parse_moves(moves_section) if has_moves else ([], [])
    bans, pp_changes = parse_balance(balance_section) if has_balance else ([], [])
    actual_counts = {
        "mega_pokemon": len(mega_pokemon), "standard_pokemon": len(standard_pokemon),
        "items": len(items), "abilities": len(abilities), "moves": len(moves),
        "banned_moves": sum(len(ban["moves"].split(", ")) for ban in bans),
        "pp_changes": len(pp_changes),
    }
    actual_counts = {key: actual_counts[key] for key in expected}
    if actual_counts != expected:
        raise ValueError(f"Source layout or data changed: expected {expected}, got {actual_counts}")

    roster = merge_records(parse_m_b_roster(args.m_b_roster), additions, "Pokémon roster entry")
    all_items = merge_items(parse_m_b_items(args.m_b_items), items)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    write_roster(args.output_dir / f"{prefix}-pkm-list.md", roster)
    write_items(args.output_dir / "item-list.md", all_items)
    write_abilities(args.output_dir / f"{prefix}-new-abilities.md", abilities)
    if has_moves or has_balance:
        write_moves(args.output_dir / f"{prefix}-move-changes.md", moves, power_changes, bans, pp_changes)
    print(f"Wrote {LABEL} roster ({len(roster)} entries), items ({len(all_items)}), "
          f"abilities ({len(abilities)}), and moves ({len(moves)}).")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, requests.RequestException) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(1)
