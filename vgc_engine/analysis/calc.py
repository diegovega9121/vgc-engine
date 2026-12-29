"""Shared stateless calculation helpers for team analysis."""

from dataclasses import replace

from vgc_engine.battle import BattleEngine
from vgc_engine.context import BattleContext


def _field_for(engine: BattleEngine, attacker, defender, own_terrain: str | None):
    weather = (engine.mechanics.resolve_entry_weather(defender.ability, defender.item) or {}).get("weather")
    weather = weather or (engine.mechanics.resolve_entry_weather(attacker.ability, attacker.item) or {}).get("weather")
    terrain = (engine.mechanics.resolve_entry_terrain(defender.ability, defender.item) or {}).get("terrain")
    terrain = terrain or (engine.mechanics.resolve_entry_terrain(attacker.ability, attacker.item) or {}).get("terrain")
    return BattleContext(weather=weather, terrain=terrain or own_terrain)


def _calculation(engine: BattleEngine, attacker, defender, move: str, *,
                 context: BattleContext, helping_hand: bool = False,
                 screen: bool = False, prefix: str = "",
                 charge_state: str = "fresh") -> dict | None:
    data = engine.legal_moves(attacker.name).get(move)
    if not data or data.get("category") == "Other" or int(data.get("power", 0)) == 0:
        return None
    try:
        result = engine.damage(attacker, defender, move, context=replace(context, defender_screen=screen),
            targets_alive=2, helping_hand=helping_hand, charge_state=charge_state)
    except ValueError as error:
        return {"move": move, "error": str(error), "engine_gap": True,
                "calculation_id": f"{prefix}:{attacker.name}:{move}:{defender.name}:unresolved"}
    trace_keys = ("weather_rules", "terrain_move_rules", "field_damage_rules", "power_rules",
                  "applied_damage_rules", "ability_rules", "self_boost_rules", "charge_rules",
                  "item_damage_rules", "defender_ability_rules", "status_damage_rules")
    trace = {key: result[key] for key in trace_keys if result.get(key)}
    rules = [str(value) for values in trace.values() for value in values]
    return {"calculation_id": f"{prefix}:{attacker.name}:{move}:{defender.name}:"
                              f"{context.weather or 'none'}:{context.terrain or 'none'}:"
                              f"{'hh' if helping_hand else 'nohh'}:{'screen' if screen else 'noscreen'}:"
                               f"spd{context.defender_special_defense_stage}" +
                               (":charged" if charge_state == "charged" else ""),
            "attacker": attacker.name, "defender": defender.name, "move": move,
            "low_hp": result["low"], "high_hp": result["high"],
            "pct_low": round(result["pct_low"], 2), "pct_high": round(result["pct_high"], 2),
            "ko_probability": result["ko_probability"], "ohko": result["ohko"],
            "charging": result["charging"], "charge_state": result["charge_state"],
            "charge_boost": result["charge_boost"],
            "consumed_item": result["consumed_item"],
            "accuracy_pct": result["accuracy"],
            "possible_ohko": result["possible_ohko"], "survives_with": result["survives_with"],
            "context": {"weather": context.weather, "terrain": context.terrain,
                        "spread": result["spread"], "targets_alive": 2,
                        "helping_hand": helping_hand, "defender_screen": screen,
                        "defender_special_defense_stage": context.defender_special_defense_stage},
            "rules": sorted(set(rules)), "trace": trace,
            "limitations": result["limitations"],
            "assumed": prefix.startswith("D"),
            "engine_gap": False, "gap_reason": None}


def _after_charge(context: BattleContext, boosts: dict[str, int]) -> BattleContext:
    fields = {"atk": "attacker_attack_stage", "def": "attacker_defense_stage",
              "spa": "attacker_special_attack_stage", "spd": "attacker_special_defense_stage",
              "spe": "attacker_speed_stage"}
    return replace(context, **{fields[stat]: min(6, getattr(context, fields[stat]) + stages)
                               for stat, stages in boosts.items()})
