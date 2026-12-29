"""Team and declared-set legality checks driven by a ``Regulation``."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
import re

from .battle import BattleEngine, TYPES
from .builds import NATURES as STANDARD_NATURES, STAT_NAMES, STAT_POINT_BUDGET, STAT_POINT_CAP, stat_point_errors
from .mechanics import mechanic_id


@dataclass(frozen=True)
class TeamSlot:
    """A team member and, when known, its complete set.

    ``pokemon`` and ``item`` preserve the original lightweight API. Omitted
    set fields are treated as unknown rather than being inferred.
    """

    pokemon: str
    item: str | None = None
    ability: str | None = None
    moves: tuple[str, ...] = ()
    stat_points: dict[str, int] = field(default_factory=dict)
    nature: str | None = None
    tera_type: str | None = None
    mega: bool = False


def validation_notes(engine: BattleEngine) -> list[str]:
    """Non-failing coverage notes for callers that expose validation results."""
    if "items" not in engine.regulation.catalogs:
        return [f"{engine.regulation.regulation_id} does not declare catalogs.items; item whitelist validation skipped"]
    return []


def _mega_stone_target(engine: BattleEngine, item: str | None) -> str | None:
    """Read the target from an explicit Mega-Stone item effect, never its name."""
    if not item or not engine.items:
        return None
    record = engine.items.get(mechanic_id(item))
    if not record or record.get("category") != "Mega Stone":
        return None
    effect = record.get("effect", "")
    match = re.search(r"allows?\s+(.+?)\s+to Mega Evolve", effect, flags=re.IGNORECASE)
    if not match:
        match = re.search(r"(.+?)\s+can Mega Evolve", effect, flags=re.IGNORECASE)
    return match.group(1).strip() if match else None


def _matches_mega_target(pokemon: str, target: str) -> bool:
    pokemon_id = mechanic_id(pokemon)
    target_id = mechanic_id(target)
    if target_id in pokemon_id:
        return True
    target_tokens = [mechanic_id(token) for token in re.findall(r"[A-Za-z0-9]+", target)]
    return bool(target_tokens) and all(token in pokemon_id for token in target_tokens)


def validate_slot(
    engine: BattleEngine, slot: TeamSlot, *, stat_point_budget: int = STAT_POINT_BUDGET,
    stat_point_cap: int = STAT_POINT_CAP,
) -> list[str]:
    """Return errors for the details declared in one slot.

    If Stat Points are supplied, they describe a complete Champions allocation
    and must use the declared budget. Empty fields stay valid for draft teams.
    """
    try:
        canonical = engine.resolve_species(slot.pokemon)
        slot = replace(slot, pokemon=canonical)
        data = engine.pokemon[canonical]
    except ValueError:
        return [f"{slot.pokemon} is not in {engine.regulation.regulation_id}'s allowed roster"]

    errors: list[str] = []
    if slot.ability:
        allowed = {mechanic_id(ability) for ability in data["abilities"]}
        base_form = engine.base_form_for_mega(slot.pokemon)
        if base_form:
            allowed.update(mechanic_id(ability) for ability in engine.pokemon[base_form]["abilities"])
        if mechanic_id(slot.ability) not in allowed:
            errors.append(f"ability {slot.ability!r} is not available to {slot.pokemon}")

    moves = tuple(slot.moves)
    if len(moves) > 4:
        errors.append(f"{slot.pokemon} has {len(moves)} moves; a set may contain at most 4")
    movepool: dict[str, dict[str, object]] = {}
    if moves:
        try:
            movepool = engine.legal_moves(slot.pokemon)
        except ValueError as error:
            errors.append(str(error))
    seen_moves: set[str] = set()
    for move in moves:
        move_id = mechanic_id(move)
        if not move_id:
            errors.append(f"{slot.pokemon} has an empty move name")
            continue
        if move_id in seen_moves:
            errors.append(f"{slot.pokemon} repeats move {move!r}")
            continue
        seen_moves.add(move_id)
        if engine.regulation.is_move_banned(slot.pokemon, move):
            errors.append(f"{move} is banned for {slot.pokemon} in {engine.regulation.regulation_id}")
        elif not any(mechanic_id(candidate) == move_id for candidate in movepool):
            errors.append(f"{slot.pokemon} cannot use {move} in the active catalog")

    points = dict(slot.stat_points)
    for message in stat_point_errors(
        points, budget=stat_point_budget, cap=stat_point_cap, require_full_budget=True,
    ):
        errors.append(f"{slot.pokemon} has {message}")

    if slot.nature and slot.nature.capitalize() not in STANDARD_NATURES:
        errors.append(f"{slot.pokemon} has unknown nature {slot.nature!r}")
    if slot.tera_type and slot.tera_type.capitalize() not in TYPES:
        errors.append(f"{slot.pokemon} has invalid Tera Type {slot.tera_type!r}")
    elif slot.tera_type and not engine.regulation.allow_tera:
        errors.append(f"{slot.pokemon} declares Tera Type {slot.tera_type!r}, but Terastallization "
                      f"is not allowed in {engine.regulation.regulation_id}")

    stone_target = _mega_stone_target(engine, slot.item)
    explicit_mega = slot.pokemon.startswith("Mega ")
    if slot.mega:
        if stone_target is None:
            errors.append(f"{slot.pokemon} is marked for Mega Evolution but is not holding a declared Mega Stone")
        elif not _matches_mega_target(slot.pokemon, stone_target):
            errors.append(f"{slot.item} is a Mega Stone for {stone_target}, not {slot.pokemon}")
    elif explicit_mega and slot.item and (
        stone_target is None or not _matches_mega_target(slot.pokemon, stone_target)
    ):
        errors.append(f"{slot.pokemon} requires its matching Mega Stone when an item is declared")
    return errors


def set_warnings(engine: BattleEngine, team: list[TeamSlot]) -> list[str]:
    """Legal but self-defeating item/move pairs (engine_rules set_warning_rules); never errors."""
    warnings: list[str] = []
    for slot in team:
        for rule in engine.mechanics.item_rules("set_warning_rules", slot.item):
            bad = [move for move in slot.moves
                   if (rule.get("forbid_category")
                       and engine.mechanics.move(move).get("category") == rule["forbid_category"])
                   or mechanic_id(move) in set(rule.get("forbid_move_ids", ()))]
            if bad:
                warnings.append(f"{slot.pokemon} @ {slot.item}: {', '.join(bad)} - {rule['message']}")
    return warnings


def _is_mega_slot(slot: TeamSlot) -> bool:
    return slot.mega or slot.pokemon.startswith("Mega ")


def validate_team(
    engine: BattleEngine, team: list[TeamSlot], *, include_set_errors: bool = True,
) -> list[str]:
    """Return all team and declared-set legality errors; empty means legal."""
    regulation = engine.regulation
    errors: list[str] = []
    if len(team) > regulation.team_size:
        errors.append(f"A Battle Team cannot contain more than {regulation.team_size} Pokémon")
    seen_dexes: set[str] = set()
    seen_items: set[str] = set()
    restricted_count = 0
    for slot in team:
        try:
            canonical = engine.resolve_species(slot.pokemon)
            slot = replace(slot, pokemon=canonical)
            data = engine.pokemon[canonical]
        except ValueError:
            errors.append(f"{slot.pokemon} is not in {regulation.regulation_id}'s allowed roster")
            continue
        if regulation.is_pokemon_banned(slot.pokemon):
            errors.append(f"{slot.pokemon} is banned")
        if not regulation.allow_megas and _is_mega_slot(slot):
            errors.append(f"Mega Evolution is disabled: {slot.pokemon}")
        if not regulation.allow_paradox and slot.pokemon in regulation.paradox_pokemon:
            errors.append(f"Paradox Pokémon are disabled: {slot.pokemon}")
        if slot.pokemon in regulation.restricted_pokemon:
            restricted_count += 1
        dex = str(data["dex"])
        if dex in seen_dexes:
            errors.append(f"Species Clause violation: National Dex {dex}")
        seen_dexes.add(dex)
        if slot.item:
            item_id = mechanic_id(slot.item)
            if regulation.is_item_banned(slot.item):
                errors.append(f"{slot.item} is banned in {regulation.regulation_id}")
            elif engine.items and item_id not in engine.items:
                errors.append(f"{slot.item} does not exist in {regulation.regulation_id}")
            if item_id in seen_items:
                errors.append(f"Item Clause violation: {slot.item}")
            seen_items.add(item_id)
        if include_set_errors:
            errors.extend(validate_slot(engine, slot))
    if restricted_count and not regulation.allow_restricted_legendaries:
        errors.append("Restricted Legendary Pokémon are disabled")
    if restricted_count > regulation.max_restricted_count:
        errors.append(f"Restricted Legendary limit exceeded: {restricted_count}/{regulation.max_restricted_count}")
    return errors
