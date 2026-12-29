"""Generate an optional global AbilityDex reference catalog from Serebii.

The AbilityDex index is the source of truth for the URLs, so unusual slugs and
Pokémon Champions abilities (for example, Eelevate) are discovered rather than
guessed. This is an audit/fallback source; regulation catalogs do not consume
its output. A JSON checkpoint makes the operation safe to stop and resume.
"""

from __future__ import annotations

import argparse
import html
import json
import sys
import time
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup


BASE_URL = "https://www.serebii.net"
INDEX_URL = f"{BASE_URL}/abilitydex/"
EXTRA_ABILITIES = {
    # Eelevate is a Pokémon Champions ability page but is currently absent from
    # the AbilityDex dropdown index.  Keep the user-provided canonical page in
    # the catalog rather than silently losing it during discovery.
    "eelevate": {
        "name": "Eelevate",
        "url": f"{BASE_URL}/abilitydex/eelevate.shtml",
    },
}
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; VGC-ability-catalog/1.0)"}
EFFECT_LABELS = {
    "Game's Text:": "Texto del juego",
    "In-Depth Effect:": "Efecto detallado",
    "Overworld Effect:": "Efecto fuera de combate",
}


def text(node) -> str:
    """Return visible text, normalized to a single line."""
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


def discover_abilities(index: str) -> dict[str, dict[str, str]]:
    """Read every ability name and canonical page path from the two menus."""
    soup = BeautifulSoup(index, "html.parser")
    abilities: dict[str, dict[str, str]] = {}
    for option in soup.select("select option[value]"):
        path = option.get("value", "")
        if not path.startswith("/abilitydex/") or not path.endswith(".shtml"):
            continue
        slug = path.rsplit("/", 1)[-1].removesuffix(".shtml")
        abilities[slug] = {"name": text(option), "url": urljoin(BASE_URL, path)}
    abilities.update(EXTRA_ABILITIES)
    if not abilities:
        raise ValueError("No AbilityDex pages found in the Serebii index")
    return dict(sorted(abilities.items(), key=lambda item: item[1]["name"].casefold()))


def details_table(soup: BeautifulSoup):
    """Find the table with the ability metadata, not its Pokémon lists."""
    for table in soup.select("table.dextable"):
        first_row = table.find("tr")
        if not first_row:
            continue
        cells = [text(cell) for cell in first_row.find_all("td", recursive=False)]
        if cells[:2] == ["Name", "Jp. Name"]:
            return table
    raise ValueError("Ability details table not found")


def parse_ability(page: str, fallback_name: str, url: str) -> dict[str, object]:
    soup = BeautifulSoup(page, "html.parser")
    table = details_table(soup)
    rows = table.find_all("tr", recursive=False)
    if len(rows) < 2:
        raise ValueError("Ability details table is incomplete")

    name_cells = rows[1].find_all("td", recursive=False)
    name = text(name_cells[0]) if name_cells else fallback_name
    japanese_name = text(name_cells[1]) if len(name_cells) > 1 else ""
    # The second cell starts with the English name on pages that include the
    # decorative title image; retain only the actual Japanese text.
    if japanese_name == name:
        japanese_name = ""
    elif japanese_name.startswith(f"{name} "):
        japanese_name = japanese_name[len(name) + 1 :]
    effects: dict[str, str] = {}
    restrictions: dict[str, str] = {}

    row_index = 2
    while row_index < len(rows):
        cells = rows[row_index].find_all("td", recursive=False)
        values = [text(cell) for cell in cells]
        if len(values) == 1 and values[0] in EFFECT_LABELS:
            if row_index + 1 < len(rows):
                effect_cells = rows[row_index + 1].find_all("td", recursive=False)
                if len(effect_cells) == 1:
                    effects[EFFECT_LABELS[values[0]]] = text(effect_cells[0])
                    row_index += 2
                    continue
        if len(values) == 4 and row_index + 1 < len(rows):
            value_cells = rows[row_index + 1].find_all("td", recursive=False)
            restriction_values = [text(cell) for cell in value_cells]
            if len(restriction_values) == 4:
                restrictions.update(dict(zip(values, restriction_values)))
                row_index += 2
                continue
        row_index += 1

    return {
        "name": name,
        "japanese_name": japanese_name,
        "url": url,
        "effects": effects,
        "restrictions": restrictions,
    }


def load_cache(path: Path) -> dict[str, dict[str, object]]:
    if not path.exists():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Invalid cache file: {path}")
    for ability in raw.values():
        if not isinstance(ability, dict):
            continue
        name = ability.get("name")
        japanese_name = ability.get("japanese_name")
        if isinstance(name, str) and isinstance(japanese_name, str):
            if japanese_name == name:
                ability["japanese_name"] = ""
            elif japanese_name.startswith(f"{name} "):
                ability["japanese_name"] = japanese_name[len(name) + 1 :]
    return raw


def save_cache(path: Path, cache: dict[str, dict[str, object]]) -> None:
    path.write_text(
        json.dumps(cache, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def escape_cell(value: str) -> str:
    return html.unescape(value).replace("|", "\\|").replace("\n", " ")


def write_catalog(output: Path, abilities: list[dict[str, object]]) -> None:
    with output.open("w", encoding="utf-8", newline="\n") as file:
        file.write("# Pokémon Champions — AbilityDex\n\n")
        file.write(
            "Fuente: [Serebii AbilityDex](https://www.serebii.net/abilitydex/). "
            "El índice de Serebii se consulta para descubrir las URLs, incluidos "
            "los slugs no convencionales y las habilidades de Pokémon Champions.\n\n"
        )
        file.write(f"Habilidades recopiladas: {len(abilities)}.\n\n")
        for ability in abilities:
            name = str(ability["name"])
            file.write(f"## {name}\n\n")
            file.write(f"Fuente: [{name}]({ability['url']})\n\n")
            japanese_name = str(ability.get("japanese_name", ""))
            if japanese_name:
                file.write(f"Nombre japonés: {japanese_name}\n\n")
            effects = ability.get("effects", {})
            if effects:
                file.write("| Campo | Información |\n| --- | --- |\n")
                for label, value in effects.items():
                    file.write(f"| {label} | {escape_cell(str(value))} |\n")
                file.write("\n")
            restrictions = ability.get("restrictions", {})
            if restrictions:
                file.write("| Interacción | Valor |\n| --- | --- |\n")
                for label, value in restrictions.items():
                    file.write(f"| {escape_cell(str(label))} | {escape_cell(str(value))} |\n")
                file.write("\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--max-pages", type=int, default=0, help="Fetch at most this many uncached pages (0 means all)")
    parser.add_argument("--delay", type=float, default=0.75, help="Seconds between Serebii requests")
    args = parser.parse_args()

    session = requests.Session()
    session.headers.update(HEADERS)
    discovered = discover_abilities(fetch(session, INDEX_URL))
    cache = load_cache(args.cache)
    cache = {slug: cache[slug] for slug in discovered if slug in cache}
    failures: list[str] = []
    fetched = 0

    for position, (slug, source) in enumerate(discovered.items(), start=1):
        if slug in cache:
            continue
        try:
            cache[slug] = parse_ability(fetch(session, source["url"]), source["name"], source["url"])
            save_cache(args.cache, cache)
            fetched += 1
            print(f"[{position}/{len(discovered)}] {source['name']}", flush=True)
        except Exception as error:
            failures.append(f"{source['name']} ({source['url']}): {error}")
            print(f"[{position}/{len(discovered)}] FAILED {source['name']}: {error}", file=sys.stderr, flush=True)
        if position < len(discovered):
            time.sleep(args.delay)
        if args.max_pages and fetched >= args.max_pages:
            break

    if failures:
        print("Scrape incomplete; output was not written:\n" + "\n".join(failures), file=sys.stderr)
        return 1
    if len(cache) != len(discovered):
        print(f"Checkpoint saved: {len(cache)}/{len(discovered)} pages. Run again to resume.")
        return 0

    args.output.parent.mkdir(parents=True, exist_ok=True)
    abilities = sorted(cache.values(), key=lambda ability: str(ability["name"]).casefold())
    write_catalog(args.output, abilities)
    print(f"Wrote {args.output} for {len(abilities)} abilities.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
