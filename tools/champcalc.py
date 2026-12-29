"""Compatibility facade for the regulation-aware VGC battle engine.

Set ``VGC_REGULATION=REG_M_B|REG_M_C|REG_M_D``; unset, the regulation in force today is used. New
regulations are added as JSON under ``data/regulations/``; this module does not
need another regulation-specific branch.
"""

from __future__ import annotations

import os
from pathlib import Path
import sys
from dataclasses import replace


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from vgc_engine.battle import BattleEngine, Pokemon, calculate_stat, effectiveness
from vgc_engine.context import BattleContext
from vgc_engine.regulations import default_regulation_id


REGULATION_ID = default_regulation_id()   # VGC_REGULATION / CHAMP_REG, else the regulation in force today
ENGINE = BattleEngine.for_regulation(REGULATION_ID)

# Compatibility aliases for existing notebooks and local analyses.
PK = ENGINE.pokemon
MV = ENGINE.moves


def stat(base: int, sp: int, which: str, nat: float = 1.0) -> int:
    return calculate_stat(base, sp, which, nat)


class Mon(Pokemon):
    def __init__(self, name: str, sp: dict[str, int] | None = None, nat: str | dict[str, float] | None = None,
                 item: str | None = None, abil: str | None = None) -> None:
        source = ENGINE.create_pokemon(name, stat_points=sp, nature=nat, item=item, ability=abil)
        super().__init__(source.name, source.types, source.base, source.abilities, source.stat_points,
                         source.nature, source.item, source.ability, source.weightkg)

    def s(self, key: str) -> int:
        return self.stat(key)


def eff(move_type: str, defender_types: tuple[str, ...] | list[str]) -> float:
    return effectiveness(move_type, tuple(defender_types))


def dmg(att: Mon, dfn: Mon, move: str, *, rain: bool = False, sun: bool = False, spread: bool | None = None,
        screen: bool = False, boost_a: int = 0, boost_d: int = 0, extra: float = 1.0,
        crit: bool = False, terrain: str | None = None, attacker_grounded: bool | None = None,
        defender_grounded: bool | None = None, ally_abilities: tuple[str, ...] = (),
        targets_alive: int = 2, helping_hand: bool = False,
        atk_stage: int | None = None, spa_stage: int | None = None,
        def_stage: int | None = None, spd_stage: int | None = None,
        context: BattleContext | None = None, charge_state: str = "fresh",
        field_abilities: tuple[str, ...] = ()) -> dict[str, object]:
    stages = {field: value for field, value in (
        ("attacker_attack_stage", atk_stage), ("attacker_special_attack_stage", spa_stage),
        ("defender_defense_stage", def_stage), ("defender_special_defense_stage", spd_stage),
    ) if value is not None}
    if context is not None and (rain or sun or terrain is not None or screen
                                or attacker_grounded is not None or defender_grounded is not None):
        raise ValueError("use either BattleContext or legacy weather, terrain, screen, and grounded arguments")
    if rain and sun:
        raise ValueError("rain and sun cannot both be active")
    context = context or BattleContext(
        weather="rain" if rain else "sun" if sun else None, terrain=terrain,
        field_abilities=field_abilities, attacker_grounded=attacker_grounded,
        defender_grounded=defender_grounded, defender_screen=screen,
    )
    if stages or field_abilities:
        context = replace(context, **stages, **({"field_abilities": field_abilities} if field_abilities else {}))
    category = ENGINE.legal_moves(att.name)[move]["category"]
    physical = category == "Physical"
    if boost_a or boost_d:
        context = replace(
            context,
            attacker_attack_stage=context.attacker_attack_stage + (boost_a if physical else 0),
            attacker_special_attack_stage=context.attacker_special_attack_stage + (boost_a if not physical else 0),
            defender_defense_stage=context.defender_defense_stage + (boost_d if physical else 0),
            defender_special_defense_stage=context.defender_special_defense_stage + (boost_d if not physical else 0),
        )
    kwargs = {}
    if ally_abilities: kwargs["ally_abilities"] = ally_abilities
    if targets_alive != 2: kwargs["targets_alive"] = targets_alive
    if helping_hand: kwargs["helping_hand"] = helping_hand
    if extra != 1.0: kwargs["extra_modifier"] = extra
    if crit: kwargs["critical"] = crit
    kwargs["context"] = context
    kwargs["charge_state"] = charge_state
    if spread is not None: kwargs["spread"] = spread
    result = ENGINE.damage(att, dfn, move, **kwargs)
    compatibility = {"lo": result["low"], "hi": result["high"], "pct_lo": result["pct_low"],
            "pct_hi": result["pct_high"], "eff": result["effectiveness"], "hp": result["hp"],
            "ohko": result["ohko"], "possible_ohko": result["possible_ohko"]}
    compatibility.update(result)
    if result["charging"]:
        compatibility["charge_warning"] = (
            "Electro Shot sin lluvia efectiva: necesita un turno de carga (o Power Herb)."
            if move == "Electro Shot" else
            f"{move} necesita un turno de carga; Power Herb permite atacar de inmediato."
        )
    return compatibility
