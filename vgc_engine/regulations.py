"""Declarative regulation loading and legality checks.

Rules live in ``data/regulations/*.json``.  Adding a regulation is a data
change: provide a validated JSON file and the referenced catalogs; no Python
branch or regulation-specific constant is required.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timezone
import json
import os
from pathlib import Path
from typing import Any

from .errors import RegulationNotFound


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REGULATIONS_DIR = PROJECT_ROOT / "data" / "regulations"


def _bound(value: str | None, *, start: bool) -> datetime | None:
    if value is None:
        return None
    if len(value) == 10:   # bare date
        return datetime.combine(date.fromisoformat(value), time.min if start else time.max, tzinfo=timezone.utc)
    moment = datetime.fromisoformat(value.replace("Z", "+00:00"))   # Python 3.10 rejects "Z"
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


@dataclass(frozen=True)
class Regulation:
    regulation_id: str
    name: str
    allowed_dexes: tuple[str, ...]
    allow_restricted_legendaries: bool
    allow_paradox: bool
    max_restricted_count: int
    allow_megas: bool
    max_mega_count: int | None
    restricted_pokemon: frozenset[str]
    paradox_pokemon: frozenset[str]
    banned_pokemon: frozenset[str]
    banned_items: frozenset[str]
    banned_moves: dict[str, frozenset[str]]
    move_power_overrides: dict[str, int]
    move_pp_overrides: dict[str, int]
    catalogs: dict[str, tuple[str, ...]]
    data_sources: dict[str, str]
    scraper: dict[str, Any]
    # Optional in schema v1; absent means Terastallization is not part of the format.
    allow_tera: bool = False
    team_size: int = 6
    select_count: int = 4
    # Optional ISO validity window (ranked play). A bare date keeps the source's precision: it covers the whole UTC day.
    valid_from: str | None = None
    valid_to: str | None = None
    move_accuracy_overrides: dict[str, int] = field(default_factory=dict)
    # Game-version values that differ from the Champions overlay (e.g. pre-patch secondary chances).
    move_secondary_chance_overrides: dict[str, int] = field(default_factory=dict)

    def is_valid_at(self, moment: datetime) -> bool:
        start, end = _bound(self.valid_from, start=True), _bound(self.valid_to, start=False)
        return start is not None and start <= moment and (end is None or moment <= end)


    def catalog_candidates(self, name: str) -> tuple[Path, ...]:
        try:
            values = self.catalogs[name]
        except KeyError as error:
            raise KeyError(f"{self.regulation_id} has no '{name}' catalog") from error
        return tuple(PROJECT_ROOT / value for value in values)

    def catalog_path(self, name: str, *, must_exist: bool = True) -> Path:
        candidates = self.catalog_candidates(name)
        if not must_exist:
            return candidates[0]
        return next((path for path in candidates if path.exists()), candidates[0])

    def is_pokemon_banned(self, name: str) -> bool:
        return name.casefold() in {value.casefold() for value in self.banned_pokemon}

    def is_move_banned(self, pokemon: str, move: str) -> bool:
        return move.casefold() in {
            value.casefold() for value in self.banned_moves.get(pokemon, frozenset())
        }

    def is_item_banned(self, item: str) -> bool:
        """Compare display names without making typography part of legality."""
        from .mechanics import mechanic_id

        return mechanic_id(item) in {mechanic_id(value) for value in self.banned_items}


class RegulationRepository:
    """Loads regulation declarations from the filesystem, with strict schema checks."""

    def __init__(self, directory: Path = DEFAULT_REGULATIONS_DIR) -> None:
        self.directory = directory

    def available(self) -> tuple[str, ...]:
        return tuple(sorted(path.stem.upper() for path in self.directory.glob("*.json")))

    def current(self, moment: datetime | None = None) -> str:
        """ID of the regulation in force at ``moment`` (default now); overlapping windows go to the latest start."""
        moment = moment or datetime.now(timezone.utc)
        live = [reg for reg in map(self.load, self.available()) if reg.is_valid_at(moment)]
        if not live:
            raise RegulationNotFound(f"No regulation declares a validity window covering {moment.isoformat()}")
        return max(live, key=lambda reg: _bound(reg.valid_from, start=True)).regulation_id

    def load(self, regulation_id: str) -> Regulation:
        normalized = regulation_id.casefold()
        path = self.directory / f"{normalized}.json"
        if not path.exists():
            choices = ", ".join(self.available()) or "none"
            raise RegulationNotFound(f"Unknown regulation '{regulation_id}'. Available: {choices}")
        raw = json.loads(path.read_text(encoding="utf-8"))
        return self._parse(raw, path)

    @staticmethod
    def _parse(raw: dict[str, Any], path: Path) -> Regulation:
        required = {
            "schema_version", "regulation_id", "name", "allowed_dexes",
            "allow_restricted_legendaries", "allow_paradox", "max_restricted_count",
            "allow_megas", "restricted_pokemon", "paradox_pokemon", "banned_pokemon", "banned_items", "banned_moves",
            "move_power_overrides", "move_pp_overrides", "catalogs", "data_sources", "scraper",
        }
        missing = sorted(required - raw.keys())
        if missing:
            raise ValueError(f"{path}: missing required keys: {', '.join(missing)}")
        if raw["schema_version"] != 1:
            raise ValueError(f"{path}: unsupported schema_version {raw['schema_version']!r}")
        if raw["max_restricted_count"] < 0:
            raise ValueError(f"{path}: max_restricted_count cannot be negative")
        if raw.get("max_mega_count") is not None and (
            not isinstance(raw["max_mega_count"], int) or raw["max_mega_count"] < 0
        ):
            raise ValueError(f"{path}: max_mega_count must be a non-negative integer or absent")
        if not isinstance(raw.get("allow_tera", False), bool):
            raise ValueError(f"{path}: allow_tera must be true or false")
        team_size, select_count = raw.get("team_size", 6), raw.get("select_count", 4)
        if type(team_size) is not int or type(select_count) is not int or not 1 <= select_count <= team_size:
            raise ValueError(f"{path}: team_size and select_count must be integers with 1 <= select_count <= team_size")
        for key in ("valid_from", "valid_to"):
            try:
                _bound(raw.get(key), start=True)
            except (TypeError, ValueError) as error:
                raise ValueError(f"{path}: {key} must be an ISO date or datetime") from error
        if not raw["allow_restricted_legendaries"] and raw["max_restricted_count"]:
            raise ValueError(f"{path}: restricted count requires allow_restricted_legendaries=true")
        catalogs = {
            key: tuple(value if isinstance(value, list) else [value])
            for key, value in raw["catalogs"].items()
        }
        if not all(isinstance(value, str) and value for values in catalogs.values() for value in values):
            raise ValueError(f"{path}: catalog paths must be non-empty strings")
        return Regulation(
            regulation_id=raw["regulation_id"], name=raw["name"],
            allowed_dexes=tuple(raw["allowed_dexes"]),
            allow_restricted_legendaries=raw["allow_restricted_legendaries"],
            allow_paradox=raw["allow_paradox"],
            max_restricted_count=raw["max_restricted_count"], allow_megas=raw["allow_megas"],
            max_mega_count=raw.get("max_mega_count"),
            restricted_pokemon=frozenset(raw["restricted_pokemon"]),
            paradox_pokemon=frozenset(raw["paradox_pokemon"]),
            banned_pokemon=frozenset(raw["banned_pokemon"]),
            banned_items=frozenset(raw["banned_items"]),
            banned_moves={key: frozenset(value) for key, value in raw["banned_moves"].items()},
            move_power_overrides={key: int(value) for key, value in raw["move_power_overrides"].items()},
            move_pp_overrides={key: int(value) for key, value in raw["move_pp_overrides"].items()},
            catalogs=catalogs, data_sources=dict(raw["data_sources"]), scraper=dict(raw["scraper"]),
            allow_tera=raw.get("allow_tera", False),
            team_size=team_size, select_count=select_count,
            valid_from=raw.get("valid_from"), valid_to=raw.get("valid_to"),
            move_accuracy_overrides={key: int(value) for key, value in raw.get("move_accuracy_overrides", {}).items()},
            move_secondary_chance_overrides={key: int(value) for key, value
                                             in raw.get("move_secondary_chance_overrides", {}).items()},
        )


def default_regulation_id(repository: RegulationRepository | None = None) -> str:
    """``VGC_REGULATION`` (or legacy ``CHAMP_REG``) if set, otherwise the regulation in force today."""
    return (os.environ.get("VGC_REGULATION") or os.environ.get("CHAMP_REG")
            or (repository or RegulationRepository()).current())
