"""Game damage arithmetic: 4096-based modifiers, pokeRound and the modifier order of Champions.

Order (pokemon-showdown@4d52ec0 data/mods/champions/scripts.ts ``modifyDamage``; @smogon/calc ``champions.ts``):
base -> spread -> per-hit factor (Parental Bond) -> weather -> critical (floor x1.5) -> random (floor r/100)
-> STAB -> type effectiveness (integer) -> burn (floor /2) -> final modifiers (chained) -> min 1.
Base power, Attack and Defense take their own chained modifiers before the base formula.
"""
from __future__ import annotations

import math
from collections.abc import Iterable

UNIT = 4096
BOUNDS = {"base_power": (41, 2097152), "attack": (410, 131072), "defense": (410, 131072), "final": (41, 131072)}


def poke_round(value: float) -> int:
    """Round half down (Showdown/Game Freak): .5 goes down, anything above goes up."""
    return math.ceil(value) if value % 1 > 0.5 else math.floor(value)


def to_4096(multiplier: float) -> int:
    return round(multiplier * UNIT)


def chain(mods: Iterable[int], stage: str = "final") -> int:
    """Combine 4096-based modifiers one by one, rounding each step: (M*m + 2048) >> 12."""
    total = UNIT
    for mod in mods:
        if mod != UNIT:
            total = (total * mod + 2048) >> 12
    low, high = BOUNDS[stage]
    return max(low, min(high, total))


def apply(value: int, mod: int) -> int:
    return poke_round(value * mod / UNIT)


def apply_chain(value: int, mods: list[int], stage: str) -> int:
    """Stat or base power after its chained modifiers (min 1); no modifiers leaves it untouched."""
    if not mods:
        return value
    return max(1, apply(value, chain(mods, stage)))


def stage_stat(stat: int, stage: int) -> int:
    """Stat after a -6..+6 stage, with the game's integer fractions."""
    return stat * (2 + stage) // 2 if stage >= 0 else stat * 2 // (2 - stage)


def base_damage(power: int, attack: int, defense: int, level: int = 50) -> int:
    return (2 * level // 5 + 2) * power * attack // defense // 50 + 2


def rolls(base: int, *, spread: bool = False, per_hit_factor: int = UNIT, weather: int = UNIT,
          critical: bool = False, stab: int = UNIT, effectiveness: float = 1.0, burn: bool = False,
          final_mods: list[int] = ()) -> tuple[int, ...]:
    """The 16 damage values (random factor 85..100) for one hit."""
    if effectiveness == 0 or any(mod == 0 for mod in final_mods):
        return (0,) * 16
    if spread:
        base = apply(base, 3072)
    if per_hit_factor != UNIT:
        base = apply(base, per_hit_factor)
    if weather != UNIT:
        base = apply(base, weather)
    if critical:
        base = math.floor(base * 1.5)
    final = chain(final_mods)
    out = []
    for roll in range(85, 101):
        damage: float = base * roll // 100
        if stab != UNIT:
            damage = damage * stab / UNIT
        damage = math.floor(poke_round(damage) * effectiveness)
        if burn:
            damage //= 2
        out.append(poke_round(max(1, damage * final / UNIT)))
    return tuple(out)


if __name__ == "__main__":
    # @smogon/calc@eb9c8c1 (Champions): neutral no-modifier hit, STAB, and a super-effective STAB Life Orb hit.
    assert rolls(50) == (42, 43, 43, 44, 44, 45, 45, 46, 46, 47, 47, 48, 48, 49, 49, 50)
    assert poke_round(2.5) == 2 and poke_round(2.5001) == 3 and chain([5324, 4915]) == 6389
    assert rolls(40, stab=6144, effectiveness=2.0, final_mods=[5324]) == (
        133, 133, 133, 135, 135, 140, 140, 140, 143, 143, 148, 148, 148, 151, 151, 156)
    assert all(value % 2 == 0 for value in rolls(40, stab=6144, effectiveness=2.0)), "SE before final mods is even"
    print("damage_math ok")
