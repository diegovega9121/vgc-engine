"""Speed and turn-order utilities over explicit public battle state."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import math

from .battle import BattleEngine, Pokemon
from .context import BattleContext
from .mechanics import mechanic_id
from .mechanics import MechanicsCatalog
from .errors import VGCError


@dataclass(frozen=True)
class SpeedTier:
    pokemon: str
    speed: int


@lru_cache(maxsize=1)
def _speed_rules() -> dict:
    # ponytail: engine_rules.json was re-read on every call; refresh needs a process restart, like MechanicsCatalog.
    return MechanicsCatalog().speed_rules()


@lru_cache(maxsize=1)
def _speed_mechanics() -> MechanicsCatalog:
    return MechanicsCatalog()


def _weather_suppressor(abilities: tuple[str, ...]) -> str | None:
    return next((ability for ability in abilities if
                 _speed_mechanics().has_ability_rule("weather_suppression_rules", ability)), None)


def _stage_multiplier(stage: int) -> float:
    return (2 + stage) / 2 if stage >= 0 else 2 / (2 - stage)


def effective_speed(
    pokemon: Pokemon, *, weather: str | None = None, tailwind: bool = False,
    paralyzed: bool = False, speed_stage: int = 0, item_consumed: bool = False,
    terrain: str | None = None, statused: bool = False, slow_start_active: bool = True,
    field_abilities: tuple[str, ...] = (),
) -> int:
    """Resolve public Speed modifiers supported by the stateless engine.

    Transient Unburden is applied only when the caller supplies the observed
    item-consumption state. Weather suppression uses the declared field Abilities.
    """
    if type(speed_stage) is not int or not -6 <= speed_stage <= 6:
        raise ValueError("speed_stage must be an integer from -6 to 6")
    speed = math.floor(pokemon.stat("spe") * _stage_multiplier(speed_stage))
    rules = _speed_rules()
    suppressor = _weather_suppressor((pokemon.ability, *field_abilities)) if weather else None
    weather_id = (weather or "").casefold() if not suppressor else ""
    weather_abilities = {mechanic_id(ability): condition for ability, condition in rules["weather_abilities"].items()}
    if weather_abilities.get(mechanic_id(pokemon.ability)) == weather_id:
        speed *= 2
    if item_consumed and mechanic_id(pokemon.ability) == mechanic_id(rules["unburden_ability"]):
        speed *= 2
    terrain_abilities = {mechanic_id(ability): kind for ability, kind in rules.get("terrain_abilities", {}).items()}
    if terrain and terrain_abilities.get(mechanic_id(pokemon.ability)) == terrain.casefold():
        speed *= 2
    status_multiplier = {mechanic_id(ability): value for ability, value in rules.get("status_abilities", {}).items()
                         }.get(mechanic_id(pokemon.ability)) if (statused or paralyzed) else None
    if status_multiplier:   # Quick Feet: x1.5 and the paralysis halving no longer applies
        speed = math.floor(speed * float(status_multiplier))
        paralyzed = False
    halving = {mechanic_id(ability): value for ability, value in rules.get("timed_halving_abilities", {}).items()}
    if slow_start_active and mechanic_id(pokemon.ability) in halving:   # Slow Start: first 5 turns
        speed = math.floor(speed * float(halving[mechanic_id(pokemon.ability)]))
    if tailwind:
        speed = math.floor(speed * float(rules["tailwind_multiplier"]))
    for item, multiplier in rules["item_multipliers"].items():
        if mechanic_id(pokemon.item or "") == mechanic_id(item):
            speed = math.floor(speed * float(multiplier))
            break
    if paralyzed:
        speed = math.floor(speed * float(rules["paralysis_multiplier"]))
    return speed


def rank_speed(engine: BattleEngine, pokemon: list[Pokemon]) -> list[SpeedTier]:
    """Rank unmodified legal Pokémon from fastest to slowest."""
    return sorted((SpeedTier(mon.name, effective_speed(mon)) for mon in pokemon), key=lambda tier: (-tier.speed, tier.pokemon))


def order_actions(engine: BattleEngine, entries: list[dict], context: BattleContext) -> list[dict]:
    """Order declared actives by move priority and Speed, exposing exact ties."""
    fields = ("pokemon", "side", "slot", "move", "item_consumed", "current_hp")
    entries = [entry if isinstance(entry, dict) else
               dict(zip(fields, entry)) if isinstance(entry, (tuple, list)) else vars(entry)
               for entry in entries]
    if not 2 <= len(entries) <= 4:
        raise VGCError("order_actions requires 2 to 4 active Pokémon")
    positions = [(entry.get("side"), entry.get("slot")) for entry in entries]
    if len(set(positions)) != len(positions) or any(side not in (0, 1) or slot not in (0, 1)
                                                   for side, slot in positions):
        raise VGCError("each active requires a unique side and slot (0 or 1)")
    rows = []
    field_abilities = (*context.field_abilities, *(entry["pokemon"].ability for entry in entries
                                                  if entry.get("current_hp") != 0))
    suppressor = _weather_suppressor(field_abilities) if context.weather else None
    for entry in entries:
        mon = entry["pokemon"]
        side = entry["side"]
        role = "attacker" if side == 0 else "defender"
        move = entry.get("move")
        hp = entry.get("current_hp")
        priority = (engine.mechanics.move_priority(move, mon.ability,
                    at_full_hp=(mon.stat("hp") if hp is None else hp) >= mon.stat("hp")) if move else 0)
        status = entry.get("status")
        statused = bool(status or getattr(context, f"{role}_status"))
        if status is None:
            paralyzed = getattr(context, f"{role}_paralyzed")
        else:
            try:
                paralyzed = BattleContext(attacker_status=status).attacker_paralyzed
            except ValueError as exc:
                raise VGCError(str(exc)) from exc
        speed = effective_speed(
            mon, weather=context.weather, tailwind=getattr(context, f"{role}_tailwind"),
            paralyzed=paralyzed,
            speed_stage=entry.get("speed_stage", getattr(context, f"{role}_speed_stage")),
            item_consumed=entry.get("item_consumed", False),
            terrain=context.terrain, statused=statused, field_abilities=field_abilities,
            slow_start_active=entry.get("slow_start_active", getattr(context, f"{role}_slow_start_active")),
        )
        stall = mechanic_id(mon.ability) in {mechanic_id(value) for value in _speed_rules().get("last_in_bracket_abilities", ())}
        rows.append({"name": mon.name, "side": side, "slot": entry["slot"],
                     "priority": priority, "effective_speed": speed,
                     **({"weather_rules": (f"suppressed:{suppressor}",)} if suppressor else {}),
                     **({"moves_last": "Stall"} if stall else {})})
    rows.sort(key=lambda row: (-row["priority"], "moves_last" in row,
                               row["effective_speed"] if context.trick_room
                               else -row["effective_speed"], row["side"], row["slot"]))
    groups = {}
    for row in rows:
        groups.setdefault((row["priority"], row["effective_speed"], "moves_last" in row), []).append(row)
    tied = [group for group in groups.values() if len(group) > 1]
    for row in rows:
        group = groups[(row["priority"], row["effective_speed"], "moves_last" in row)]
        row["speed_tie"] = len(group) > 1
        row["tie_group"] = tied.index(group) + 1 if len(group) > 1 else None
    return rows


def turn_order(engine: BattleEngine, attacker: Pokemon, defender: Pokemon, context: BattleContext) -> list[SpeedTier]:
    """Return the two declared active Pokémon in move order.

    Equal effective Speed remains a speed tie and is returned alphabetically for
    backward compatibility; the live game resolves that tie randomly.
    """
    rows = order_actions(engine, [{"pokemon": attacker, "side": 0, "slot": 0},
                                  {"pokemon": defender, "side": 1, "slot": 0}], context)
    if rows[0]["speed_tie"]:
        rows.sort(key=lambda row: row["name"])
    return [SpeedTier(row["name"], row["effective_speed"]) for row in rows]


def base_speed_tiers(engine: BattleEngine) -> list[SpeedTier]:
    """Rank every legal roster entry at zero Stat Points and neutral nature."""
    return rank_speed(engine, [engine.create_pokemon(name) for name in engine.pokemon])
