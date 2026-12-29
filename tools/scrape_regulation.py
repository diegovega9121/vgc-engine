#!/usr/bin/env python3
"""Run every catalog scraper through a declarative regulation ID.

Examples:
    python tools/scrape_regulation.py catalog REG_M_C
    python tools/scrape_regulation.py movesets REG_M_C
    python tools/scrape_battle_mechanics.py
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from vgc_engine.regulations import RegulationRepository
from vgc_engine.scrapers import gamewith_regulation_delta, serebii_movesets


def run_module(module_main, arguments: list[str]) -> int:
    original = sys.argv
    try:
        sys.argv = [original[0], *arguments]
        return module_main()
    finally:
        sys.argv = original


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("catalog", "movesets", "validate"))
    parser.add_argument("regulation_id", help="ID declared in data/regulations, e.g. REG_M_C")
    parser.add_argument("--max-pages", type=int, default=0, help="Fetch at most this many uncached Serebii pages")
    parser.add_argument("--delay", type=float, default=0.75, help="Seconds between Serebii requests")
    args = parser.parse_args()

    repository = RegulationRepository()
    regulation = repository.load(args.regulation_id)
    if args.command == "validate":
        print(f"{regulation.regulation_id}: {regulation.name}")
        for name, candidates in regulation.catalogs.items():
            selected = regulation.catalog_path(name)
            status = "OK" if selected.exists() else "OPTIONAL" if name.endswith("_cache") else "MISSING"
            print(f"  {name}: {selected.relative_to(ROOT)} {status}")
        return 0

    if args.command == "catalog":
        if regulation.scraper.get("profile") != "gamewith_regulation_delta":
            raise ValueError(f"{regulation.regulation_id} has no supported regulation-delta scraper profile")
        base = repository.load(str(regulation.scraper["base_regulation"]))
        return run_module(
            gamewith_regulation_delta.main,
            [
                "--source-url", regulation.data_sources["regulation_changes"],
                "--label", regulation.regulation_id.removeprefix("REG_").replace("_", "-"),
                "--base-label", base.regulation_id.removeprefix("REG_").replace("_", "-"),
                "--expected-counts", json.dumps(regulation.scraper["expected_counts"]),
                "--base-roster", str(base.catalog_path("roster")),
                "--base-items", str(base.catalog_path("items")),
                "--output-dir", str(regulation.catalog_path("roster", must_exist=False).parent),
            ],
        )

    common = ["--max-pages", str(args.max_pages), "--delay", str(args.delay)]
    if args.command == "movesets":
        return run_module(
            serebii_movesets.main,
            [
                "--regulation", regulation.regulation_id.removeprefix("REG_").replace("_", "-"),
                "--input", str(regulation.catalog_path("roster")),
                "--output", str(regulation.catalog_path("movesets", must_exist=False)),
                "--cache", str(regulation.catalog_path("moveset_cache", must_exist=False)),
                "--banned-moves-json", json.dumps(
                    {pokemon: sorted(moves) for pokemon, moves in regulation.banned_moves.items()}
                ),
                *common,
            ],
        )
    raise AssertionError(f"Unhandled command: {args.command}")


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (KeyError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(2)
