"""Generate a regulation-specific Pokémon Champions moveset catalog from Serebii.

The input is the local roster. One Serebii page is fetched per National Dex
number, then each roster form is matched to the relevant moves table on that
page. The generated catalog is intentionally a single Markdown file.
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
import time
from collections import defaultdict
from pathlib import Path

import requests
from bs4 import BeautifulSoup


ROSTER_ROW = re.compile(r"^\|\s*(#\d{4})\s*\|\s*(.*?)\s*\|", re.MULTILINE)
BASE_PREFIXES = {
    "alolan", "blade", "dusk", "eternal", "fan", "female", "frost",
    "galarian", "heat", "hisuian", "mega", "midnight", "mow", "paldean",
    "rainy", "sunny", "snowy", "wash",
}
PARENTHETICAL_NOISE = {
    "average", "belly", "blade", "breed", "family", "form", "forms", "four",
    "flower", "full", "hangry", "hero", "large", "male", "mode", "phantom",
    "phony", "shield", "size", "small", "super", "three", "unremarkable", "zero",
}
SPECIAL_SLUGS = {
    # Champions Pokédex uses punctuation in these canonical URLs, while the
    # roster's normalizer deliberately removes it.  Toxtricity's form pages
    # are served from its shared base URL.
    "0083": "farfetch'd",
    "0122": "mr.mime",
    "0474": "porygon-z",
    "668": "pyroar",
    "681": "aegislash",
    "0784": "kommo-o",
    "0866": "mr.rime",
    "0849": "toxtricity",
    "0865": "sirfetch'd",
}
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; VGC-moveset-catalog/1.0)"}


def read_roster(path: Path) -> dict[str, list[str]]:
    roster: dict[str, list[str]] = defaultdict(list)
    for dex, name in ROSTER_ROW.findall(path.read_text(encoding="utf-8")):
        roster[dex[1:]].append(name.strip())
    if not roster:
        raise ValueError(f"No Pokemon rows found in {path}")
    return dict(roster)


def base_slug(dex: str, forms: list[str]) -> str:
    if dex in SPECIAL_SLUGS:
        return SPECIAL_SLUGS[dex]

    name = re.sub(r"\s*\([^)]*\)", "", forms[0]).strip()
    words = name.split()
    while words and words[0].lower() in BASE_PREFIXES:
        words.pop(0)
    if words and words[-1].lower() in {"x", "y"} and "mega" in name.lower():
        words.pop()
    slug = re.sub(r"[^a-z0-9]", "", " ".join(words).lower())
    if not slug:
        raise ValueError(f"Cannot derive a Serebii slug for #{dex}: {forms!r}")
    return slug


def fetch_page(session: requests.Session, slug: str) -> str:
    url = f"https://www.serebii.net/pokedex-champions/{slug}/"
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


def text(node) -> str:
    return " ".join(node.get_text(" ", strip=True).split())


def parse_movesets(page: str) -> dict[str, list[dict[str, str]]]:
    soup = BeautifulSoup(page, "html.parser")
    tables: dict[str, list[dict[str, str]]] = {}
    for table in soup.select("table.dextable"):
        # "Standard Moves" is an <h3>; the form-only "Special Moves" table titles a td.fooevo in <thead>.
        title = table.find("h3") or table.find(class_="fooevo")
        if not title or "moves" not in text(title).lower():
            continue
        rows = table.find_all("tr", recursive=False) or [
            row for section in table.find_all(["thead", "tbody"], recursive=False)
            for row in section.find_all("tr", recursive=False)]
        moves: list[dict[str, str]] = []
        index = 0
        while index < len(rows):
            cells = rows[index].find_all("td", recursive=False)
            attack = cells[0].find("a", href=re.compile(r"^/attackdex-champions/")) if cells else None
            if not attack or len(cells) < 7:
                index += 1
                continue
            type_image = cells[1].find("img")
            category_image = cells[2].find("img")
            move = {
                "name": text(attack),
                "type": (type_image.get("alt", "").rsplit(" - ", 1)[-1].removesuffix("-type") if type_image else ""),
                "category": (category_image.get("alt", "").replace(f"{text(attack)}: ", "") if category_image else ""),
                "power": text(cells[3]),
                "accuracy": text(cells[4]),
                "pp": text(cells[5]),
                "effect": text(cells[6]),
                "description": "",
            }
            form_image = cells[7].find("img") if len(cells) > 7 else None
            if form_image is not None:     # Special Moves: e.g. Overheat, "Heat Rotom" only
                move["form"] = form_image.get("alt", "").strip()
            if index + 1 < len(rows):
                description_cells = rows[index + 1].find_all("td", recursive=False)
                if len(description_cells) in (1, 2):    # the second cell repeats "<Form> Only"
                    move["description"] = text(description_cells[0])
                    index += 1
            moves.append(move)
            index += 1
        if moves:
            tables[text(title)] = moves
    if not tables:
        raise ValueError("No moveset tables found")
    return tables


def form_keywords(name: str, base_name: str) -> set[str]:
    cleaned = re.sub(r"[()]", " ", name.lower())
    base_words = set(re.findall(r"[a-z0-9]+", re.sub(r"[()]", " ", base_name.lower())))
    words = set(re.findall(r"[a-z0-9]+", cleaned))
    keywords = words - base_words - PARENTHETICAL_NOISE
    if "mega" in words:
        keywords.add("mega")
    return keywords


FORM_WORD_ALIASES = {
    "alolan": "alola",
    "hisuian": "hisui",
    "galarian": "galar",
    "paldean": "paldea",
}


def canonical_base_name(forms: list[str]) -> str:
    """Find the species stem shared by regional, gendered and Mega forms."""
    candidates = []
    for form in forms:
        cleaned = re.sub(r"\s*\([^)]*\)", "", form).strip()
        words = cleaned.split()
        while words and words[0].lower() in BASE_PREFIXES:
            words.pop(0)
        if words and words[-1].lower() in {"x", "y", "z"} and "mega" in cleaned.lower():
            words.pop()
        if words:
            candidates.append(" ".join(words))
    return min(candidates, key=len) if candidates else forms[0]


def normalized_form_keywords(name: str, base_name: str) -> set[str]:
    """Normalize Serebii's form vocabulary before table matching."""
    keywords = form_keywords(name, base_name)
    explicit_gender = set(re.findall(r"\b(female|male)\b", name.lower()))
    keywords.update(explicit_gender)
    return {FORM_WORD_ALIASES.get(keyword, keyword) for keyword in keywords}


def normalized_table_keywords(title: str) -> set[str]:
    words = set(re.findall(r"[a-z0-9]+", title.lower()))
    words -= {"standard", "moves", "form"}
    return {FORM_WORD_ALIASES.get(word, word) for word in words}


def choose_moveset(name: str, forms: list[str], tables: dict[str, list[dict[str, str]]]) -> tuple[str, list[dict[str, str]], bool]:
    standard = next(((title, moves) for title, moves in tables.items() if title.lower() == "standard moves"), None)
    base_name = canonical_base_name(forms)
    keywords = normalized_form_keywords(name, base_name)
    candidates: list[tuple[int, str, list[dict[str, str]]]] = []
    special = [move for moves in tables.values() for move in moves if move.get("form") == name]
    if special:
        title, moves, fell_back = choose_moveset(name, forms, {
            title: [move for move in moves if not move.get("form")] for title, moves in tables.items()
            if any(not move.get("form") for move in moves)})
        names = {move["name"] for move in moves}
        return f"{title} + Special Moves", [*moves, *(m for m in special if m["name"] not in names)], fell_back
    for title, moves in tables.items():
        if any(move.get("form") for move in moves):
            continue
        title_words = normalized_table_keywords(title)
        score = len(keywords & title_words)
        if score:
            candidates.append((score, title, moves))
    if candidates:
        _, title, moves = max(candidates, key=lambda candidate: (candidate[0], len(candidate[1])))
        return title, moves, False
    if standard:
        # A gendered page often calls the male table the unqualified
        # species' standard table (Indeedee/Basculegion).  Likewise, pages
        # with one undifferentiated table are already the authoritative form.
        return standard[0], standard[1], bool(keywords and len(tables) > 1)
    title, moves = next(iter(tables.items()))
    return title, moves, len(tables) > 1


def escape_cell(value: str) -> str:
    return html.unescape(value).replace("|", "\\|").replace("\n", " ")


def write_catalog(
    output: Path,
    roster: dict[str, list[str]],
    pages: dict[str, tuple[str, dict[str, list[dict[str, str]]]]],
    regulation: str,
    roster_name: str,
    banned_moves: dict[str, list[str]] | None = None,
) -> list[str]:
    banned_moves = banned_moves or {}
    fallback_forms: list[str] = []
    with output.open("w", encoding="utf-8", newline="\n") as file:
        file.write(f"# Pokemon Champions - Regulation {regulation} Movesets\n\n")
        file.write("Fuente: [Serebii Pokemon Champions Pokedex](https://www.serebii.net/pokedex-champions/). ")
        file.write(f"Movesets recopilados desde las paginas de cada Pokemon del listado `{roster_name}`.\n\n")
        file.write(f"Entradas del roster: {sum(map(len, roster.values()))}. Pokemon base consultados: {len(pages)}.\n\n")
        file.write("Campos: tipo, categoria, potencia, precision, PP y probabilidad de efecto. ")
        file.write("Las formas que Serebii no separa en una tabla propia usan `Standard Moves`, indicado en cada seccion.\n\n")
        if banned_moves:
            file.write("Los movimientos prohibidos por esta regulacion se excluyen del catalogo; la fuente sin filtrar permanece en la cache local.\n\n")
        for dex, forms in roster.items():
            slug, tables = pages[dex]
            source = f"https://www.serebii.net/pokedex-champions/{slug}/"
            for form in forms:
                table_name, moves, fell_back = choose_moveset(form, forms, tables)
                legal_moves = [move for move in moves if move["name"] not in banned_moves.get(form, [])]
                if fell_back:
                    fallback_forms.append(f"#{dex} {form}")
                anchor = re.sub(r"[^a-z0-9]+", "-", f"{dex}-{form}".lower()).strip("-")
                file.write(f"## {form} (#{dex}) {{#{anchor}}}\n\n")
                file.write(f"Fuente: [{slug}]({source}) | Tabla de Serebii: `{table_name}` | Movimientos: {len(legal_moves)}\n\n")
                file.write("| Movimiento | Tipo | Categoria | Potencia | Precision | PP | Efecto % |\n")
                file.write("| --- | --- | --- | ---: | ---: | ---: | ---: |\n")
                for move in legal_moves:
                    file.write(
                        "| {name} | {type} | {category} | {power} | {accuracy} | {pp} | {effect} |\n".format(
                            **{key: escape_cell(value) for key, value in move.items() if key != "form"}
                        )
                    )
                file.write("\n")
    return fallback_forms


def load_cache(path: Path) -> dict[str, tuple[str, dict[str, list[dict[str, str]]]]]:
    if not path.exists():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    return {dex: (value["slug"], value["tables"]) for dex, value in raw.items()}


def save_cache(path: Path, pages: dict[str, tuple[str, dict[str, list[dict[str, str]]]]]) -> None:
    serializable = {dex: {"slug": slug, "tables": tables} for dex, (slug, tables) in pages.items()}
    path.write_text(json.dumps(serializable, ensure_ascii=False), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--regulation", required=True, help="Label used in the generated catalog heading")
    parser.add_argument(
        "--banned-moves-json",
        default="{}",
        help="JSON mapping of Pokemon name to moves excluded by the regulation",
    )
    parser.add_argument("--max-pages", type=int, default=0, help="Fetch at most this many uncached pages (0 means all)")
    parser.add_argument("--delay", type=float, default=0.75, help="Seconds between Serebii requests")
    args = parser.parse_args()
    banned_moves = json.loads(args.banned_moves_json)
    if not isinstance(banned_moves, dict) or any(not isinstance(value, list) for value in banned_moves.values()):
        raise ValueError("--banned-moves-json must be a JSON mapping of Pokemon names to move lists")

    roster = read_roster(args.input)
    session = requests.Session()
    session.headers.update(HEADERS)
    pages = load_cache(args.cache)
    failures: list[str] = []
    items = list(roster.items())
    fetched = 0
    for position, (dex, forms) in enumerate(items, start=1):
        if dex in pages:
            continue
        slug = base_slug(dex, forms)
        try:
            pages[dex] = (slug, parse_movesets(fetch_page(session, slug)))
            save_cache(args.cache, pages)
            fetched += 1
            print(f"[{position}/{len(items)}] #{dex} {slug}", flush=True)
        except Exception as error:
            failures.append(f"#{dex} {', '.join(forms)}: {error}")
            print(f"[{position}/{len(items)}] FAILED #{dex} {slug}: {error}", file=sys.stderr, flush=True)
        if position < len(items):
            time.sleep(args.delay)
        if args.max_pages and fetched >= args.max_pages:
            break
    if failures:
        print("Scrape incomplete; output was not written:\n" + "\n".join(failures), file=sys.stderr)
        return 1

    if len(pages) != len(roster):
        print(f"Checkpoint saved: {len(pages)}/{len(roster)} pages. Run again to resume.")
        return 0

    args.output.parent.mkdir(parents=True, exist_ok=True)
    fallback_forms = write_catalog(args.output, roster, pages, args.regulation, args.input.name, banned_moves)
    print(f"Wrote {args.output} for {sum(map(len, roster.values()))} roster entries.")
    if fallback_forms:
        print("Used Standard Moves because no form-specific table matched for:")
        print("\n".join(fallback_forms))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
