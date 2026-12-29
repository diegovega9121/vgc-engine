"""Shared validation and normalization for legal Champions builds."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Mapping

from .errors import InvalidNature


STAT_NAMES = frozenset({"hp", "atk", "def", "spa", "spd", "spe"})
STAT_POINT_BUDGET = 66
STAT_POINT_CAP = 32

TYPES = ("Normal", "Fire", "Water", "Electric", "Grass", "Ice", "Fighting", "Poison", "Ground",
         "Flying", "Psychic", "Bug", "Rock", "Ghost", "Dragon", "Dark", "Steel", "Fairy")

_NATURES_PATH = Path(__file__).resolve().parent.parent / "data" / "battle_mechanics" / "natures.json"
_NATURE_TABLE: dict[str, dict[str, str | None]] = json.loads(_NATURES_PATH.read_text(encoding="utf-8"))["natures"]
NATURES = frozenset(_NATURE_TABLE)


def nature_modifiers(name: str | Mapping[str, float] | None) -> dict[str, float]:
    """Return the stat multipliers for a nature given by name (any case) or as a ready dict."""
    if not name:
        return {}
    if isinstance(name, Mapping):
        return dict(name)
    canonical = name.strip().capitalize()
    try:
        entry = _NATURE_TABLE[canonical]
    except KeyError as error:
        raise InvalidNature(f"unknown nature {name!r}; known: {', '.join(sorted(NATURES))}",
                            sorted(NATURES)) from error
    return {} if entry["up"] is None else {entry["up"]: 1.1, entry["down"]: 0.9}


def stat_point_errors(
    points: Mapping[str, object], *, budget: int = STAT_POINT_BUDGET, cap: int = STAT_POINT_CAP,
    require_full_budget: bool = False,
) -> list[str]:
    """Return legality errors without coupling build rules to a transport layer."""
    unknown = sorted(set(points) - STAT_NAMES)
    errors = [f"unknown Stat Point keys: {', '.join(unknown)}"] if unknown else []
    valid = {key: value for key, value in points.items() if key in STAT_NAMES}
    non_integers = {key: value for key, value in valid.items() if type(value) is not int}
    if non_integers:
        errors.append(f"non-integer Stat Points: {non_integers}")
    integers = {key: value for key, value in valid.items() if type(value) is int}
    negative = {key: value for key, value in integers.items() if value < 0}
    if negative:
        errors.append(f"negative Stat Points: {negative}")
    over_cap = {key: value for key, value in integers.items() if value > cap}
    if over_cap:
        errors.append(f"Stat Points over the {cap} cap: {over_cap}")
    total = sum(integers.values())
    if total > budget:
        errors.append(f"{total} Stat Points exceeds the {budget} budget")
    if require_full_budget and points and not errors and total != budget:
        errors.append(f"{total} Stat Points; expected {budget}")
    return errors
