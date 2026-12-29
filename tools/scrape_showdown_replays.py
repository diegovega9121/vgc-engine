#!/usr/bin/env python3
"""Synchronize public Pokémon Showdown replay JSON for a configured regulation."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from vgc_engine.scrapers.showdown_replays import ReplaySynchronizer, load_source


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("regulation_id", help="Configured regulation, e.g. REG_M_C")
    parser.add_argument("--full", action="store_true", help="Search all accessible history")
    parser.add_argument("--dry-run", action="store_true", help="Discover missing replays without writing")
    parser.add_argument("--delay", type=float, default=1.0, help="Minimum seconds between requests (at least 1)")
    parser.add_argument("--max-pages", type=int, help="Maximum search pages per format")
    parser.add_argument("--max-replays", type=int, help="Examine at most this many recent search entries per format")
    args = parser.parse_args(argv)
    if (args.delay < 1 or args.max_pages is not None and args.max_pages < 1
            or args.max_replays is not None and args.max_replays < 1):
        parser.error("--delay must be at least 1; --max-pages and --max-replays must be positive")
    try:
        source = load_source(ROOT / "data/meta_sources/showdown_replays.json", args.regulation_id, ROOT)
        with ReplaySynchronizer(source, delay=args.delay, dry_run=args.dry_run) as sync:
            summary = sync.run(full=args.full, max_pages=args.max_pages, max_replays=args.max_replays)
    except (OSError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    print(summary.render(ROOT))
    return 1 if summary.errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
