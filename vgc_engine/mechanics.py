"""Lookup service for the versioned, machine-readable battle-mechanics catalog."""

from __future__ import annotations

from functools import cached_property, lru_cache
import json
from fractions import Fraction
import math
from pathlib import Path
import re
from typing import Any

from .errors import UnsupportedMechanic


DEFAULT_CATALOG = Path(__file__).resolve().parents[1] / "data" / "battle_mechanics" / "pokemon_showdown.json"
DEFAULT_ENGINE_RULES = Path(__file__).resolve().parents[1] / "data" / "battle_mechanics" / "engine_rules.json"
CHAMPIONS_OVERLAY_NAME = "champions_overlay.json"   # next to the baseline catalog; see scrape_battle_mechanics.py


@lru_cache(maxsize=4096)
def mechanic_id(name: str | None) -> str:
    """Match display names such as ``Farfetch’d`` and ``X-Scissor`` to catalog IDs."""
    return re.sub(r"[^a-z0-9]", "", (name or "").casefold().replace("’", "").replace("'", ""))


def _mod_4096(multiplier: float) -> int:
    return round(multiplier * 4096)


def _rule_mod(rule: dict[str, Any], default_stage: str, multiplier: float) -> tuple[str, int]:
    """(stage, 4096-based modifier) of a damage rule; ``modifier_4096`` overrides the rounded multiplier."""
    return str(rule.get("stage", default_stage)), int(rule.get("modifier_4096", _mod_4096(multiplier)))


class MechanicsCatalog:
    """Read-only mechanics metadata; it does not decide regulation legality."""

    def __init__(self, path: Path = DEFAULT_CATALOG, rules_path: Path = DEFAULT_ENGINE_RULES) -> None:
        self.path = path
        self.rules_path = rules_path
        self.accuracy_overrides: dict[str, int] = {}   # regulation balance patch, keyed by mechanic_id
        self.secondary_chance_overrides: dict[str, int] = {}   # idem, for the secondary-effect chance
        self.catalog_accuracy: dict[str, int | bool] = {}   # regulation moveset catalog (Serebii), keyed by mechanic_id

    @cached_property
    def _data(self) -> dict[str, Any]:
        if not self.path.exists():
            raise FileNotFoundError(
                f"Battle mechanics catalog missing: {self.path}. "
                "Run `python tools/scrape_battle_mechanics.py`."
            )
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if data.get("schema_version") != 1 or not data.get("moves") or not data.get("abilities"):
            raise ValueError(f"Invalid mechanics catalog: {self.path}")
        return data

    @cached_property
    def _moves(self) -> dict[str, dict[str, Any]]:
        """Showdown baseline with the Champions overlay (flags, accuracy, secondary chances) merged on top."""
        moves = dict(self._data["moves"])
        overlay_path = self.path.with_name(CHAMPIONS_OVERLAY_NAME)
        if not overlay_path.exists():
            return moves
        for move_id, changes in json.loads(overlay_path.read_text(encoding="utf-8"))["moves"].items():
            if move_id not in moves:
                continue
            move = dict(moves[move_id])
            if "flags" in changes:
                move["flags"] = list(changes["flags"])
            if "accuracy" in changes:
                move["accuracy"] = changes["accuracy"]
            if "secondary_chance" in changes and move.get("secondary"):
                move["secondary"] = {**move["secondary"], "chance": changes["secondary_chance"]}
            if "secondaries_chances" in changes and move.get("secondaries"):
                move["secondaries"] = [{**effect, "chance": chance} for effect, chance
                                       in zip(move["secondaries"], changes["secondaries_chances"])]
            moves[move_id] = move
        return moves

    def move(self, name: str) -> dict[str, Any]:
        return self._moves.get(mechanic_id(name), {})

    def ability(self, name: str) -> dict[str, Any]:
        return self._data["abilities"].get(mechanic_id(name), {})

    def pokemon(self, name: str) -> dict[str, Any]:
        """Showdown species record for a roster name ("Mega Aggron" -> aggronmega, "Alolan Raichu" -> raichualola)."""
        from .species_names import aliases_for, declared_aliases

        catalog = self._data.get("pokemon", {})
        plain = re.sub(r"\s*\([^)]*\)", "", name).strip()
        mega = re.match(r"Mega (.+?)(?: ([XYZ]))?$", plain)
        words = plain.split(" ")
        candidates = [name, plain, *sorted(aliases_for(name)), " ".join(words[-1:] + words[:-1]),
                      *sorted(alias for alias, canonical in declared_aliases().items() if canonical == name)]
        if mega:
            candidates.append(f"{mega.group(1)}mega{mega.group(2) or ''}")
        return next((catalog[mechanic_id(value)] for value in candidates if mechanic_id(value) in catalog), {})

    def pokemon_weight(self, name: str) -> float | None:
        value = self.pokemon(name).get("weightkg")
        return float(value) if isinstance(value, (int, float)) else None

    def move_flags(self, name: str) -> frozenset[str]:
        return frozenset(self.move(name).get("flags", ()))

    @cached_property
    def _rules(self) -> dict[str, Any]:
        if not self.rules_path.exists():
            raise FileNotFoundError(f"Battle mechanics rules missing: {self.rules_path}")
        rules = json.loads(self.rules_path.read_text(encoding="utf-8"))
        required_rule_lists = (
            "unmodeled_effects",
            "ability_move_rules", "ability_weather_rules", "move_stat_rules", "item_damage_rules",
            "attacker_ability_damage_rules", "attacker_item_damage_rules",
            "entry_weather_rules", "self_boost_rules", "charge_move_rules", "defender_ability_rules", "multi_hit_power_rules",
            "weight_power_rules", "entry_terrain_rules", "terrain_move_rules", "support_damage_rules",
            "seed_rules", "healing_berry_rules", "stage_restoration_item_rules", "on_hit_stage_rules",
            "terrain_type_boost_rules", "terrain_damage_reduction_rules", "terrain_priority_block_rules",
            "hit_consumed_item_rules",
            "weather_defense_rules", "self_stage_drop_rules", "stat_drop_ability_rules",
            "entry_stat_drop_rules",
        )
        if rules.get("schema_version") != 1 or any(not isinstance(rules.get(key), list) for key in required_rule_lists):
            raise ValueError(f"Invalid battle mechanics rules: {self.rules_path}")
        return rules

    def unmodeled_effects(self, attacker_ability: str | None, defender_ability: str | None,
                          field_abilities: tuple[str, ...], attacker_item: str | None,
                          defender_item: str | None, move: str, *, critical: bool = False,
                          scope: str = "damage") -> tuple[str, ...]:
        """Explain declared effects that this stateless result did not apply.

        A rule's optional ``match`` narrows the warning to the moves it affects
        (``types``, ``flags``, ``category``, ``moves``, ``critical``) so a
        Water Absorb holder hit by a Fighting move does not report it.
        """
        values = {"attacker": (attacker_ability, attacker_item),
                  "defender": (defender_ability, defender_item),
                  "field": field_abilities, "move": (move,)}
        data = self.move(move) if move else {}
        found: list[str] = []
        for rule in self._rules["unmodeled_effects"]:
            if rule.get("scope", "damage") != scope:
                continue
            side = rule["side"]
            candidates = {mechanic_id(value) for value in values[side] if value}
            names = (*rule.get("abilities", ()), *rule.get("items", ()), *rule.get("moves", ()))
            if not candidates.intersection(mechanic_id(value) for value in names):
                continue
            match = rule.get("match", {})
            if match.get("types") and str(data.get("type", "")).casefold() not in {
                    value.casefold() for value in match["types"]}:
                continue
            if match.get("flags") and not set(match["flags"]) & set(data.get("flags", ())):
                continue
            if match.get("category") and data.get("category") != match["category"]:
                continue
            if match.get("moves") and mechanic_id(move) not in {mechanic_id(value) for value in match["moves"]}:
                continue
            if match.get("critical") and not critical:
                continue
            message = f"{rule['name']}: {rule['reason']}; not applied"
            if message not in found:
                found.append(message)
        return tuple(found)

    def speed_limitations(self, abilities: tuple[str | None, ...]) -> tuple[str, ...]:
        """Speed/priority Abilities that ``effective_speed`` and ``order_actions`` do not apply."""
        found: list[str] = []
        for ability in abilities:
            for message in self.unmodeled_effects(ability, None, (), None, None, "", scope="speed"):
                if message not in found:
                    found.append(message)
        return tuple(found)

    def ability_coverage(self, abilities: set[str] | frozenset[str]) -> dict[str, str]:
        """Classify each Ability: modeled, code, unmodeled, session or none (missing = unclassified)."""
        rules = self._rules
        declared: set[str] = set()

        def walk(value: Any) -> None:
            if isinstance(value, str):
                declared.add(mechanic_id(value))
            elif isinstance(value, dict):
                for key, item in value.items():
                    declared.add(mechanic_id(key))
                    walk(item)
            elif isinstance(value, list):
                for item in value:
                    walk(item)

        walk({key: value for key, value in rules.items()
              if key not in {"unmodeled_effects", "code_abilities", "out_of_calc_abilities", "notice"}})
        unmodeled = {mechanic_id(name) for rule in rules["unmodeled_effects"] for name in rule.get("abilities", ())}
        code = {mechanic_id(name) for name in rules.get("code_abilities", ())}
        outside = {mechanic_id(name): kind for kind, names in rules.get("out_of_calc_abilities", {}).items()
                   for name in names}
        result: dict[str, str] = {}
        for ability in abilities:
            key = mechanic_id(ability)
            kind = ("modeled" if key in declared else "code" if key in code else
                    "unmodeled" if key in unmodeled else outside.get(key))
            if kind:
                result[ability] = kind
        return result

    def resolve_move(self, name: str, ability: str, *, base_type: str, power: int,
                     category: str) -> dict[str, Any]:
        """Resolve type-changing ability rules for a move before damage modifiers.

        A rule contributes its power multiplier only to damaging moves.  The
        returned trace makes the calculation explainable to callers and agents.
        """
        move = self.move(name)
        move_id = str(move.get("id", mechanic_id(name)))
        flags = frozenset(move.get("flags", ()))
        resolved_type = base_type
        multiplier = 1.0
        applied: list[str] = []
        ability_id = mechanic_id(ability)
        for rule in sorted(self._rules["ability_move_rules"], key=lambda value: int(value.get("priority", 0))):
            if ability_id not in {mechanic_id(value) for value in rule.get("abilities", ())}:
                continue
            if move_id in set(rule.get("excluded_move_ids", ())):
                continue
            match = rule.get("match", {})
            if match.get("type") and resolved_type.casefold() != str(match["type"]).casefold():
                continue
            if match.get("flag") and str(match["flag"]) not in flags:
                continue
            resolved_type = str(rule.get("set_type", resolved_type))
            if category != "Other" and power > 0:
                multiplier *= float(rule.get("power_multiplier", 1.0))
            applied.append(ability)
        return {"type": resolved_type, "power_multiplier": multiplier, "applied_rules": tuple(applied)}

    def _ability_rules(self, family: str, ability: str | None) -> list[dict[str, Any]]:
        ability_id = mechanic_id(ability)
        return [rule for rule in self._rules.get(family, ())
                if ability_id and ability_id in {mechanic_id(value) for value in rule.get("abilities", ())}]

    def attacker_stat_multiplier(self, ability: str | None, stat: str, move_type: str, *,
                                 weather: str | None = None,
                                 ally_abilities: tuple[str, ...] = (),
                                 slow_start_active: bool = True) -> dict[str, Any]:
        """Offensive-stat multipliers from the attacker's Ability (Huge Power, Fire Mane, Hustle, Solar Power, Plus)."""
        multiplier, applied = 1.0, []
        allies = {mechanic_id(value) for value in ally_abilities}
        for rule in self._ability_rules("attacker_stat_rules", ability):
            match = rule.get("match", {})
            if stat not in rule["stats"]:
                continue
            if match.get("type") and match["type"].casefold() != move_type.casefold():
                continue
            if match.get("weather") and (weather or "") not in match["weather"]:
                continue
            if match.get("ally_abilities") and not allies & {mechanic_id(value) for value in match["ally_abilities"]}:
                continue
            if match.get("slow_start_active") and not slow_start_active:
                continue
            multiplier *= float(rule["multiplier"])
            applied.append(str(ability))
        return {"multiplier": multiplier, "applied_rules": tuple(applied)}

    def defender_stat_multiplier(self, ability: str | None, stat: str, *, status: str | None) -> dict[str, Any]:
        """Defensive-stat multipliers from the defender's Ability (Fur Coat, Marvel Scale)."""
        multiplier, applied = 1.0, []
        for rule in self._ability_rules("defender_stat_rules", ability):
            if stat not in rule["stats"] or (rule.get("match", {}).get("requires_status") and not status):
                continue
            multiplier *= float(rule["multiplier"])
            applied.append(str(ability))
        return {"multiplier": multiplier, "applied_rules": tuple(applied)}

    def item_rules(self, family: str, item: str | None) -> list[dict[str, Any]]:
        """Declarative rules of ``family`` that name the held ``item``."""
        item_id = mechanic_id(item or "")
        return [rule for rule in self._rules.get(family, ())
                if item_id and item_id in {mechanic_id(value) for value in rule.get("items", ())}]

    def is_choice_item(self, item: str | None) -> bool:
        return bool(item) and mechanic_id(item) in {mechanic_id(value) for value in self._rules.get("choice_lock_items", ())}

    def ability_rules(self, family: str, ability: str | None) -> list[dict[str, Any]]:
        """Declarative rules of ``family`` that name ``ability`` (session effects)."""
        return self._ability_rules(family, ability)

    def volatile_stat_multiplier(self, volatiles: frozenset[str] | set[str], stat: str,
                                 move_type: str) -> dict[str, Any]:
        """Stat multipliers from declared battle states (Flash Fire's Fire Boost)."""
        multiplier, applied = 1.0, []
        for rule in self._rules.get("volatile_stat_rules", ()):
            match_type = rule.get("match", {}).get("type")
            if (rule["volatile"] in volatiles and stat in rule["stats"]
                    and (not match_type or match_type.casefold() == move_type.casefold())):
                multiplier *= float(rule["multiplier"])
                applied.append(f"{rule['name']} (active)")
        return {"multiplier": multiplier, "applied_rules": tuple(applied)}

    def volatile_set_on_hit(self, ability: str | None) -> str | None:
        """State an absorbing defender Ability leaves on its holder (Flash Fire -> flash_fire)."""
        return next((str(rule["sets_volatile"]) for rule in self._ability_rules("defender_ability_rules", ability)
                     if rule.get("sets_volatile")), None)

    def item_stat_multiplier(self, item: str | None, side: str, stat: str) -> dict[str, Any]:
        """Stat multipliers from held items (Choice Band/Specs on the attacker, Assault Vest on the defender)."""
        item_id = mechanic_id(item or "")
        multiplier, applied = 1.0, []
        for rule in self._rules.get("item_stat_rules", ()):
            if (item_id and rule["side"] == side and stat in rule["stats"]
                    and item_id in {mechanic_id(value) for value in rule["items"]}):
                multiplier *= float(rule["multiplier"])
                applied.append(str(item))
        return {"multiplier": multiplier, "applied_rules": tuple(applied)}

    def has_ability_rule(self, family: str, ability: str | None) -> bool:
        """Flag-style families (critical immunity, Unaware, Klutz, Unnerve, Ripen, Long Reach)."""
        return bool(self._ability_rules(family, ability))

    def ability_value(self, family: str, ability: str | None, key: str, default: Any = None) -> Any:
        rules = self._ability_rules(family, ability)
        return rules[0].get(key, default) if rules else default

    def field_aura(self, abilities: tuple[str | None, ...], move_type: str) -> dict[str, Any]:
        """Aura Abilities boost a type for every Pokémon while their holder is active (once each)."""
        multiplier, applied = 1.0, []
        present = {mechanic_id(ability) for ability in abilities if ability}
        for rule in self._rules.get("field_aura_rules", ()):
            names = [value for value in rule["abilities"] if mechanic_id(value) in present]
            if names and rule["type"].casefold() == move_type.casefold():
                multiplier *= float(rule["power_multiplier"])
                applied.append(names[0])
        return {"power_multiplier": multiplier, "applied_rules": tuple(applied)}

    def critical_chance(self, move: str, ability: str | None, item: str | None, stage: int = 0) -> Fraction:
        """Combine the declared stage (for example Focus Energy) with move, Ability and item bonuses."""
        data = self.move(move)
        if data.get("willCrit"):
            return Fraction(1)
        rules = self._rules["critical_rate_rules"]
        stage += int(data.get("critRatio", 1)) - 1
        stage += sum(int(rule["stage"]) for rule in rules["ability_stages"]
                     if mechanic_id(ability) in {mechanic_id(name) for name in rule["abilities"]})
        stage += sum(int(rule["stage"]) for rule in rules["item_stages"]
                     if item and mechanic_id(item) in {mechanic_id(name) for name in rule["items"]})
        chances = rules["stage_chances"]
        return Fraction(chances[min(stage, len(chances) - 1)])

    def ignores_screen(self, ability: str | None, move: str | None = None) -> bool:
        """Infiltrator, and screen-breaking moves (Brick Break): Reflect/Light Screen do not reduce the hit."""
        move_id = mechanic_id(move) if move else None
        return bool(self._ability_rules("screen_ignoring_rules", ability)) or any(
            move_id in {mechanic_id(name) for name in rule.get("moves", ())}
            for rule in self._rules["screen_ignoring_rules"])

    def ally_defense(self, ally_abilities: tuple[str, ...]) -> dict[str, Any]:
        """Friend Guard family: damage reduction from the defender's active ally."""
        multiplier, applied = 1.0, []
        for ability in ally_abilities:
            for rule in self._ability_rules("ally_defense_rules", ability):
                multiplier *= float(rule["multiplier"])
                applied.append(str(rule["name"]))
        return {"damage_multiplier": multiplier, "applied_rules": tuple(applied),
                "mods": (("final", _mod_4096(multiplier)),) if applied else ()}

    def ignores_target_ability(self, ability: str | None) -> bool:
        """Mold Breaker family: the target's Ability does not modify the hit."""
        return bool(self._ability_rules("target_ability_ignoring_rules", ability))

    def redirecting_ability(self, ability: str | None, move_type: str) -> dict[str, Any] | None:
        """Lightning Rod / Storm Drain rule that draws a single-target move of ``move_type``."""
        return next((rule for rule in self._ability_rules("defender_ability_rules", ability)
                     if rule.get("redirects_single_target")
                     and str(rule.get("match", {}).get("type", "")).casefold() == move_type.casefold()), None)

    def _move_rule(self, family: str, name: str) -> dict[str, Any] | None:
        move_id = str(self.move(name).get("id", mechanic_id(name)))
        return next((rule for rule in self._rules.get(family, ()) if move_id in rule["move_ids"]), None)

    def variable_power(self, name: str, base_power: int, *, attacker_has_item: bool,
                       target_has_removable_item: bool, positive_attacker_stages: int = 0,
                       allies_fainted: int = 0, times_hit: int = 0, target_hp_ratio: float = 1.0,
                       stats_lowered_this_turn: bool = False, last_move_failed: bool = False,
                       attacker_status: str | None = None, target_status: str | None = None,
                       user_hp: int | None = None, user_max_hp: int | None = None,
                       user_speed: int | None = None, target_speed: int | None = None) -> dict[str, Any]:
        """Base power that depends on explicit battle state (Showdown basePowerCallback/onBasePower)."""
        rule = self._move_rule("variable_power_rules", name)
        if rule is None:
            return {"power": base_power, "rule": None, "ignores_burn_penalty": False}
        mode = rule["mode"]
        statuses = set(rule.get("statuses", ()))
        doubled = {"attacker_has_no_item": not attacker_has_item,
                   "target_has_removable_item": target_has_removable_item,
                   "stats_lowered_this_turn": stats_lowered_this_turn,
                   "last_move_failed": last_move_failed,
                   "attacker_status": attacker_status in statuses, "target_status": target_status in statuses}
        units = {"positive_attacker_stages": positive_attacker_stages, "allies_fainted": allies_fainted,
                 "times_hit": times_hit}
        if mode in doubled:
            power = math.floor(base_power * float(rule["power_multiplier"])) if doubled[mode] else base_power
        elif mode in units:
            count = min(max(0, int(units[mode])), int(rule.get("max_units", 10 ** 6)))
            power = int(rule["base"]) + int(rule["per_unit"]) * count
        elif mode == "target_hp_ratio":   # rounded half down, never below 1
            power = max(1, math.ceil(int(rule["max_power"]) * target_hp_ratio - 0.5))
        elif mode == "user_hp_ratio":   # Eruption, Water Spout, Dragon Energy: max(1, floor(bp * hp / maxhp))
            if user_hp is None or not user_max_hp:
                raise ValueError(f"{name} needs the user's current and max HP")
            power = max(1, math.floor(base_power * user_hp / user_max_hp))
        elif mode == "user_hp_table":   # Flail/Reversal: max(floor(hp * 48 / maxhp), 1) against the table
            if user_hp is None or not user_max_hp:
                raise ValueError(f"{name} needs the user's current and max HP")
            ratio = max(math.floor(user_hp * int(rule["scale"]) / user_max_hp), 1)
            power = next((int(bp) for limit, bp in rule["table"] if ratio < int(limit)), int(rule["default"]))
        elif mode == "speed_ratio_table":   # Electro Ball: floor(user / target) Speed, capped at the last entry
            if user_speed is None or target_speed is None:
                raise ValueError(f"{name} needs both Speeds")
            ratio = math.floor(user_speed / target_speed) if target_speed > 0 else 0
            power = int(rule["table"][min(ratio, len(rule["table"]) - 1)])
        elif mode == "inverse_speed":   # Gyro Ball: floor(25 * target / user) + 1, at most 150
            if user_speed is None or target_speed is None:
                raise ValueError(f"{name} needs both Speeds")
            power = (min(int(rule["max_power"]), math.floor(int(rule["factor"]) * target_speed / user_speed) + 1)
                     if user_speed > 0 else 1)
        else:
            raise ValueError(f"Unknown variable power mode {mode!r}")
        return {"power": power, "rule": f"{rule['move_ids'][0]}:{mode}" if power != base_power else None,
                "ignores_burn_penalty": bool(rule.get("ignores_burn_penalty"))}

    def fixed_damage(self, name: str, *, target_current_hp: int, user_current_hp: int,
                     target_ability: str | None = None, target_types: tuple[str, ...] = ()) -> dict[str, Any] | None:
        """Damage that ignores the formula (Super Fang, Endeavor, one-hit KO moves)."""
        rule = self._move_rule("fixed_damage_rules", name)
        if rule is None:
            return None
        if rule["mode"] == "half_target_current_hp":
            value = max(1, target_current_hp // 2)
        elif rule["mode"] == "target_minus_user_hp":
            value = max(0, target_current_hp - user_current_hp)
        elif rule["mode"] == "level":   # Night Shade, Seismic Toss: damage equals the user's level
            value = int(rule["level"])
        elif rule["mode"] == "user_current_hp":   # Final Gambit
            value = user_current_hp
        elif rule["mode"] == "ohko":   # the target's max HP, capped later at its current HP
            blocked = mechanic_id(target_ability) in {mechanic_id(v) for v in rule.get("blocked_by_abilities", ())}
            immune = set(target_types) & set(rule.get("immune_types", ()))
            if blocked or immune:
                return {"damage": 0, "rule": f"{rule['move_ids'][0]}:ohko_blocked:{target_ability if blocked else min(immune)}"}
            value = target_current_hp
        else:
            raise ValueError(f"Unknown fixed damage mode {rule['mode']!r}")
        return {"damage": value, "rule": f"{rule['move_ids'][0]}:{rule['mode']}"}

    def unmodeled_power(self, name: str) -> str | None:
        """Reason a power-0 damaging move cannot be computed (Counter family, Spit Up...), or None."""
        rule = self._move_rule("unmodeled_power_moves", name)
        return str(rule["reason"]) if rule else None

    def speed_dependent_power(self, name: str) -> bool:
        rule = self._move_rule("variable_power_rules", name)
        return bool(rule and rule["mode"] in {"speed_ratio_table", "inverse_speed"})

    def uses_current_hp(self, name: str) -> bool:
        rule = self._move_rule("variable_power_rules", name)
        fixed = self._move_rule("fixed_damage_rules", name)
        return bool(fixed and fixed["mode"] != "level") or bool(
            rule and rule["mode"] in {"target_hp_ratio", "user_hp_table", "user_hp_ratio"})

    def ignored_type_immunities(self, ability: str | None, move_type: str) -> dict[str, Any]:
        """Defender types whose immunity to `move_type` the attacker's Ability ignores (Scrappy)."""
        types: set[str] = set()
        for rule in self._ability_rules("type_immunity_ignoring_rules", ability):
            if move_type in rule.get("move_types", ()):
                types.update(rule.get("ignores_immunity_of", ()))
        return {"types": frozenset(types), "ability": ability}

    def effectiveness_overrides(self, name: str) -> dict[str, float]:
        """Per-defending-type matchups a move changes (Freeze-Dry is super effective on Water)."""
        rule = self._move_rule("move_effectiveness_rules", name)
        return {rule["type"]: float(rule["effectiveness"])} if rule else {}

    def move_priority(self, name: str, ability: str | None, *, at_full_hp: bool = True) -> int:
        """Move priority including Ability boosts such as Gale Wings (Flying moves at full HP)."""
        move = self.move(name)
        priority = int(move.get("priority", 0))
        for rule in self._ability_rules("priority_ability_rules", ability):
            match_type = rule.get("match", {}).get("type")
            if match_type and str(move.get("type", "")).casefold() != match_type.casefold():
                continue
            match_category = rule.get("match", {}).get("category")
            if match_category and move.get("category") != match_category:
                continue
            if rule.get("requires_full_hp") and not at_full_hp:
                continue
            priority += int(rule["priority_boost"])
        return priority

    def priority_blocking_ability(self, abilities: tuple[str | None, ...], priority: int) -> str | None:
        """Armor Tail family on the target's side: the first holder that blocks this priority."""
        for ability in abilities:
            if any(priority >= int(rule["minimum_priority"])
                   for rule in self._ability_rules("priority_block_ability_rules", ability)):
                return ability
        return None

    def emergency_exit_fraction(self, ability: str | None) -> float | None:
        rule = next(iter(self._ability_rules("emergency_exit_rules", ability)), None)
        return float(rule["hp_fraction"]) if rule else None

    def resolve_attacker_weather(self, ability: str, field_weather: str | None) -> dict[str, Any]:
        """Return weather effects that apply exclusively to the attacker's moves.

        Mega Sol does not alter the public field state. It makes its holder's
        moves behave as though Sun were active, so Weather Ball and the
        Fire/Water weather modifiers must use this resolved value.
        """
        weather = field_weather
        applied: list[str] = []
        ability_id = mechanic_id(ability)
        for rule in sorted(self._rules["ability_weather_rules"], key=lambda value: int(value.get("priority", 0))):
            if ability_id not in {mechanic_id(value) for value in rule.get("abilities", ())}:
                continue
            weather = str(rule.get("set_weather", weather)) if rule.get("set_weather") else weather
            applied.append(ability)
        return {"weather": weather, "applied_rules": tuple(applied)}

    def resolve_entry_weather(self, ability: str, item: str | None) -> dict[str, Any] | None:
        """Resolve weather started by an entering Pokémon from declarative rules."""
        ability_id = mechanic_id(ability)
        item_id = mechanic_id(item or "")
        for rule in sorted(self._rules["entry_weather_rules"], key=lambda value: int(value.get("priority", 0))):
            if ability_id not in {mechanic_id(value) for value in rule.get("abilities", ())}:
                continue
            duration = int(rule["duration"])
            for extension in rule.get("duration_items", ()):
                if item_id in {mechanic_id(name) for name in extension.get("items", ())}:
                    duration = int(extension["duration"])
            return {"weather": str(rule["weather"]), "duration": duration, "ability": ability}
        return None

    def resolve_entry_terrain(self, ability: str, item: str | None) -> dict[str, Any] | None:
        ability_id, item_id = mechanic_id(ability), mechanic_id(item or "")
        for rule in self._rules["entry_terrain_rules"]:
            if ability_id not in {mechanic_id(value) for value in rule["abilities"]}:
                continue
            duration = int(rule["duration"])
            for extension in rule.get("duration_items", ()):
                if item_id in {mechanic_id(value) for value in extension["items"]}:
                    duration = int(extension["duration"])
            return {"terrain": rule["terrain"], "duration": duration, "ability": ability}
        return None

    def is_grounded(self, pokemon: Any) -> bool:
        rules = self._rules["grounding_rules"]
        return not (
            any(value in pokemon.types for value in rules["ungrounded_types"])
            or mechanic_id(pokemon.ability) in {mechanic_id(value) for value in rules["ungrounded_abilities"]}
            or mechanic_id(pokemon.item or "") in {mechanic_id(value) for value in rules["ungrounded_items"]}
        )

    def terrain_move(self, name: str, terrain: str | None, attacker_grounded: bool,
                     defender_grounded: bool = True) -> dict[str, Any]:
        move_id = mechanic_id(name)
        for rule in self._rules["terrain_move_rules"]:
            if move_id not in rule["move_ids"] or terrain != rule["terrain"]:
                continue
            if rule.get("requires_attacker_grounded") and not attacker_grounded:
                continue
            if rule.get("requires_defender_grounded") and not defender_grounded:
                continue
            return {"power_multiplier": float(rule["power_multiplier"]),
                    "target": rule.get("target"), "applied_rules": (rule["name"],)}
        return {"power_multiplier": 1.0, "target": None, "applied_rules": ()}

    def weather_defense(self, weather: str | None, defender_types: tuple[str, ...],
                        stat: str) -> dict[str, Any]:
        """Weather boost to the defensive stat actually used (Psyshock in snow hits the boosted Def)."""
        multiplier = 1.0
        applied = []
        for rule in self._rules["weather_defense_rules"]:
            if (rule["weather"] == weather and rule["defender_type"] in defender_types
                    and rule["stat"] == stat):
                multiplier *= float(rule["multiplier"])
                applied.append(rule["name"])
        return {"multiplier": multiplier, "applied_rules": tuple(applied)}

    def stat_drop_ability_rules(self, ability: str) -> tuple[dict[str, Any], ...]:
        ability_id = mechanic_id(ability)
        return tuple(rule for rule in self._rules["stat_drop_ability_rules"]
                     if ability_id in {mechanic_id(name) for name in rule["abilities"]})

    def entry_stat_drops(self, ability: str) -> tuple[dict[str, Any], ...]:
        ability_id = mechanic_id(ability)
        return tuple(rule for rule in self._rules["entry_stat_drop_rules"]
                     if ability_id in {mechanic_id(name) for name in rule["abilities"]})

    def self_stage_drops(self, move: str) -> dict[str, int]:
        move_id = mechanic_id(move)
        return next((dict(rule["stage_changes"]) for rule in self._rules["self_stage_drop_rules"]
                     if move_id in rule["move_ids"]), {})

    def move_action_rules(self, move: str) -> tuple[dict[str, Any], ...]:
        move_id = mechanic_id(move)
        return tuple(rule for rule in self._rules.get("move_action_rules", ())
                     if move_id in rule["move_ids"])

    def spread_multiplier(self) -> float:
        return float(self._rules["spread_damage_multiplier"])

    def terrain_type_boost(self, terrain: str | None, move_type: str, attacker_grounded: bool) -> float:
        if not attacker_grounded:
            return 1.0
        return next((float(rule["multiplier"]) for rule in self._rules["terrain_type_boost_rules"]
                     if rule["terrain"] == terrain and rule["type"] == move_type), 1.0)

    def terrain_damage_reduction(self, terrain: str | None, move: str, defender_grounded: bool,
                                 move_type: str | None = None) -> float:
        """Grassy halves Earthquake-family moves, Misty halves Dragon moves, against a grounded target."""
        if not defender_grounded:
            return 1.0
        return next((float(rule["multiplier"]) for rule in self._rules["terrain_damage_reduction_rules"]
                     if rule["terrain"] == terrain and (mechanic_id(move) in rule.get("move_ids", ())
                                                        or rule.get("type") == move_type)), 1.0)

    def priority_blocked_by_terrain(self, terrain: str | None, priority: int,
                                    target_grounded: bool, target_is_ally: bool) -> bool:
        return any(rule["terrain"] == terrain and priority >= int(rule["minimum_priority"])
                   and (not rule["requires_target_grounded"] or target_grounded)
                   and (rule["includes_allies"] or not target_is_ally)
                   for rule in self._rules["terrain_priority_block_rules"])

    def priority_block_reason(
        self, *, priority: int, attacker_ability: str | None, defending_abilities: tuple[str | None, ...],
        terrain: str | None, target_grounded: bool, target_is_ally: bool,
    ) -> str | None:
        if not target_is_ally and not self.ignores_target_ability(attacker_ability):
            blocker = self.priority_blocking_ability(defending_abilities, priority)
            if blocker:
                return blocker
        if self.priority_blocked_by_terrain(terrain, priority, target_grounded, target_is_ally):
            return f"{terrain} terrain"
        return None

    def effective_accuracy(self, name: str, attacker_ability: str, defender_ability: str,
                           weather: str | None, accuracy_stage: int = 0, evasion_stage: int = 0) -> float:
        return float(self.exact_accuracy(name, attacker_ability, defender_ability, weather, accuracy_stage, evasion_stage))

    def exact_accuracy(self, name: str, attacker_ability: str, defender_ability: str,
                           weather: str | None, accuracy_stage: int = 0, evasion_stage: int = 0) -> Fraction:
        rules = self._rules["accuracy_rules"]
        move_id = mechanic_id(name)   # precedence: regulation override > regulation catalog > Champions/Showdown data
        base = self.accuracy_overrides.get(move_id, self.catalog_accuracy.get(move_id, self.move(name).get("accuracy", 100)))
        if base is True:
            return Fraction(100)
        always = {mechanic_id(value) for value in rules["always_hit_abilities"]}
        if mechanic_id(attacker_ability) in always or mechanic_id(defender_ability) in always:
            return Fraction(100)
        weather_moves = rules["weather_always_hit_moves"].get(weather or "", ())
        if mechanic_id(name) in {mechanic_id(value) for value in weather_moves}:
            return Fraction(100)
        value = Fraction(base)
        if self.move(name).get("ohko"):   # one-hit KO moves ignore accuracy modifiers and stages
            # ponytail: Sheer Cold's 20% for non-Ice users skipped; no non-Ice user is legal yet.
            return value
        for move_name, fixed_accuracy in rules["weather_fixed_accuracy_moves"].get(weather or "", {}).items():
            if mechanic_id(name) == mechanic_id(move_name):
                value = Fraction(fixed_accuracy)
                break
        category = self.move(name).get("category")
        for rule in rules["ability_multipliers"]:
            if rule.get("category") and rule["category"] != category:
                continue
            if rule.get("weather") and (weather or "") != rule["weather"]:
                continue
            holder = defender_ability if rule.get("side") == "defender" else attacker_ability
            if mechanic_id(holder) in {mechanic_id(ability) for ability in rule["abilities"]}:
                value *= Fraction(str(rule["multiplier"]))
        def stage_factor(stage: int) -> Fraction:
            stage = max(-6, min(6, stage))
            return Fraction(3 + stage, 3) if stage >= 0 else Fraction(3, 3 - stage)

        move = self.move(name)
        if not move.get("ignoreAccuracy"):
            value *= stage_factor(accuracy_stage)
        if not move.get("ignoreEvasion"):
            value /= stage_factor(evasion_stage)
        return min(Fraction(100), value)

    def speed_rules(self) -> dict[str, Any]:
        return self._rules["speed_rules"]

    def speed_notes(self, abilities: tuple[str | None, ...], *, slow_start_active: bool = True) -> tuple[str, ...]:
        """Applied timed Speed rules worth stating next to an order (Slow Start's first five turns)."""
        halving = {mechanic_id(name) for name in self._rules["speed_rules"].get("timed_halving_abilities", {})}
        state = "applied" if slow_start_active else "not applied (slow_start_active=false)"
        return tuple(dict.fromkeys(
            f"{ability}: Attack and Speed halved for 5 turns from entry; {state}"
            for ability in abilities if ability and mechanic_id(ability) in halving))

    def support_damage_multiplier(self, name: str) -> float:
        return next(float(rule["multiplier"]) for rule in self._rules["support_damage_rules"]
                    if rule["name"] == name)

    def seed_rule(self, item: str | None, terrain: str | None) -> dict[str, Any] | None:
        return next((rule for rule in self._rules["seed_rules"]
                     if mechanic_id(item or "") == mechanic_id(rule["item"]) and terrain == rule["terrain"]), None)

    def healing_berry_rule(self, item: str | None) -> dict[str, Any] | None:
        return next((rule for rule in self._rules["healing_berry_rules"]
                     if mechanic_id(item or "") == mechanic_id(rule["item"])), None)

    def stage_restoration_item_rule(self, item: str | None) -> dict[str, Any] | None:
        return next((rule for rule in self._rules["stage_restoration_item_rules"]
                     if mechanic_id(item or "") == mechanic_id(rule["item"])), None)

    def hit_consumed_item_rule(self, item: str | None) -> dict[str, Any] | None:
        return next((rule for rule in self._rules["hit_consumed_item_rules"]
                     if mechanic_id(item or "") == mechanic_id(rule["item"])), None)

    def on_hit_stage_changes(self, move: str) -> dict[str, int]:
        return next((rule["target_stage_changes"] for rule in self._rules["on_hit_stage_rules"]
                     if mechanic_id(move) in rule["move_ids"]), {})

    def offensive_stat(self, name: str, *, category: str) -> dict[str, str]:
        """Return the stat used in the numerator of a damaging move's formula."""
        move_id = str(self.move(name).get("id", mechanic_id(name)))
        default = "atk" if category == "Physical" else "spa"
        for rule in self._rules["move_stat_rules"]:
            if move_id in set(rule.get("move_ids", ())):
                stat = str(rule.get("offensive_stat", default))
                if stat not in {"atk", "def", "spa", "spd"}:
                    raise ValueError(f"Invalid offensive stat {stat!r} for {name}")
                return {"stat": stat, "rule": move_id}
        return {"stat": default, "rule": ""}

    def self_boosts(self, name: str) -> dict[str, Any]:
        """Return stat-stage changes a move applies to its user before damage."""
        move_id = str(self.move(name).get("id", mechanic_id(name)))
        changes: dict[str, int] = {}
        applied: list[str] = []
        for rule in sorted(self._rules["self_boost_rules"], key=lambda value: int(value.get("priority", 0))):
            if move_id not in set(rule.get("move_ids", ())):
                continue
            for stat, change in rule.get("stage_changes", {}).items():
                if stat not in {"atk", "def", "spa", "spd", "spe"} or type(change) is not int:
                    raise ValueError(f"Invalid self stage change for {name}")
                changes[stat] = changes.get(stat, 0) + change
            applied.append(str(rule.get("name", self.move(name).get("name", name))))
        return {"stage_changes": changes, "applied_rules": tuple(applied)}

    def charge_move_rule(self, name: str) -> dict[str, Any] | None:
        """Return a declared two-turn move rule, if this move has one."""
        move_id = str(self.move(name).get("id", mechanic_id(name)))
        for rule in self._rules["charge_move_rules"]:
            if move_id not in rule.get("move_ids", ()):
                continue
            if "charge" not in self.move_flags(name):
                raise ValueError(f"Charge rule for {name} lacks the catalog charge flag")
            for stat, change in rule.get("charge_boost", {}).items():
                if stat not in {"atk", "def", "spa", "spd", "spe"} or type(change) is not int or change < 0:
                    raise ValueError(f"Invalid charge boost for {name}")
            return rule
        if "charge" in self.move_flags(name):
            raise UnsupportedMechanic(f"Charge behavior for {name} is not declared in engine_rules.json")
        return None

    def resolve_charge(self, name: str, *, item: str | None, weather: str | None,
                       field_abilities: tuple[str, ...] = (), state: str = "fresh") -> dict[str, Any]:
        """Resolve first-use boost, weather/item skip, and the charging phase."""
        if state not in {"fresh", "charged"}:
            raise ValueError("charge_state must be 'fresh' or 'charged'")
        rule = self.charge_move_rule(name)
        if rule is None:
            if state == "charged":
                raise ValueError(f"{name} is not a declared charge move")
            return {"charging": False, "boost": {}, "rules": (), "weather_rules": (),
                    "consumed_item": None, "effective_weather": weather, "power_multiplier": 1.0}
        applied = [str(rule["name"])]
        suppressors = {mechanic_id(value) for value in rule.get("field_weather_suppressors", ())}
        suppressor = next((ability for ability in field_abilities
                           if mechanic_id(ability) in suppressors), None)
        effective_weather = weather
        if suppressor:
            effective_weather = None
            applied.append(f"weather_suppressed:{suppressor}")
        elif mechanic_id(item or "") in {mechanic_id(value) for value in rule.get("weather_blockers", ())}:
            effective_weather = None
            applied.append(f"weather_blocked:{item}")
        skip_weather = effective_weather in rule.get("skip_charge_weather", ()) if state == "fresh" else False
        skip_item = (next((candidate for candidate in rule.get("skip_charge_items", ())
                           if mechanic_id(item or "") == mechanic_id(candidate)), None)
                     if state == "fresh" else None)
        consumed = None
        if state == "charged":
            applied.append("charge_released")
        elif skip_weather:
            applied.append(f"charge_skipped_weather:{effective_weather}")
        elif skip_item:
            consumed = str(skip_item)
            applied.append(f"charge_skipped_item:{consumed}")
        else:
            applied.append("charging")
        charging = state == "fresh" and not (skip_weather or skip_item)
        power_multiplier = (float(rule.get("weather_power", {}).get(effective_weather, 1.0))
                            if not charging else 1.0)
        weather_rules = (f"{rule['name']}:skip_charge:{effective_weather}",) if skip_weather else ()
        if power_multiplier != 1.0:
            weather_rules += (f"{rule['name']}:power:{effective_weather}:{power_multiplier}",)
        return {"charging": charging,
                "boost": dict(rule.get("charge_boost", {})) if state == "fresh" else {},
                "rules": tuple(applied),
                "weather_rules": weather_rules, "power_multiplier": power_multiplier,
                "consumed_item": consumed, "effective_weather": effective_weather}

    def charged_target_hit(self, charge_move: str, incoming_move: str,
                           attacker_ability: str | None, defender_ability: str | None) -> dict[str, Any]:
        """Whether an attack reaches a target during its semi-invulnerable charge turn."""
        rule = self.charge_move_rule(charge_move)
        if not rule or not rule.get("invulnerability"):
            return {"can_hit": True, "multiplier": 1.0, "rule": None}
        bypass = {mechanic_id(value) for value in self._rules["accuracy_rules"]["always_hit_abilities"]}
        if mechanic_id(attacker_ability or "") in bypass or mechanic_id(defender_ability or "") in bypass:
            return {"can_hit": True, "multiplier": 1.0, "rule": "No Guard:charge_invulnerability"}
        move_id = mechanic_id(incoming_move)
        multiplier = rule.get("hit_while_charging", {}).get(move_id)
        if multiplier is not None:
            return {"can_hit": True, "multiplier": float(multiplier),
                    "rule": f"{rule['name']}:hit_during_charge:{incoming_move}"}
        return {"can_hit": False, "multiplier": 0.0,
                "rule": f"{rule['name']}:invulnerable:{rule['invulnerability']}"}

    def has_secondary_effect(self, name: str) -> bool:
        move = self.move(name)
        return bool(move.get("secondary") or move.get("secondaries"))

    def secondary_chance(self, name: str) -> int | None:
        """Percent chance of the move's (first) secondary effect, after the regulation's override; None if none."""
        override = self.secondary_chance_overrides.get(mechanic_id(name))
        if override is not None:
            return override
        move = self.move(name)
        secondary = move.get("secondary") or next(iter(move.get("secondaries") or ()), None)
        return int(secondary["chance"]) if secondary and secondary.get("chance") is not None else None

    def secondary_effect_chance(self, move: str, effect: str, *, attacker_ability: str | None = None,
                                defender_ability: str | None = None, defender_item: str | None = None) -> Fraction:
        """Chance that ``move`` applies ``effect`` (e.g. "flinch", "brn") to a target it hits."""
        data = self.move(move)
        entries = [data["secondary"]] if data.get("secondary") else list(data.get("secondaries") or ())
        override = self.secondary_chance_overrides.get(mechanic_id(move))
        chance = Fraction(0)
        for index, entry in enumerate(entries):
            if effect in (entry.get("volatileStatus"), entry.get("status")):
                chance = Fraction(override if index == 0 and override is not None else entry.get("chance", 100), 100)
                break
        for rule in self._rules["secondary_chance_rules"]:
            if rule.get("effects") and effect not in rule["effects"]:
                continue
            ability, item = ((attacker_ability, None) if rule["side"] == "attacker"
                             else (defender_ability, defender_item))
            if (mechanic_id(ability) in {mechanic_id(n) for n in rule.get("abilities", ())}
                    or (item and mechanic_id(item) in {mechanic_id(n) for n in rule.get("items", ())})):
                chance *= rule["multiplier"]
        return min(chance, Fraction(1))

    def secondary_effects(self, move: str) -> tuple[str, ...]:
        """Kinds of secondary effect a move carries ("flinch", "brn", "boosts"...)."""
        data = self.move(move)
        entries = [data["secondary"]] if data.get("secondary") else list(data.get("secondaries") or ())
        return tuple(entry.get("volatileStatus") or entry.get("status") or
                     ("boosts" if entry.get("boosts") or entry.get("self") else "other") for entry in entries)

    def multi_hit_profile(
        self, name: str, power: int, *, ability: str = "", item: str | None = None, spread: bool = False,
    ) -> dict[str, Any]:
        """Return hit bounds, probabilities, and per-hit power exceptions.

        The Pokémon Showdown move catalog exposes the base hit range but not
        the attacking Pokémon's state.  Apply the two public hit-count effects
        here so callers do not accidentally treat Skill Link or Loaded Dice as
        an ordinary two-to-five-hit move.
        """
        multihit = self.move(name).get("multihit")
        if isinstance(multihit, int):
            minimum = maximum = multihit
        elif isinstance(multihit, list) and len(multihit) == 2:
            minimum, maximum = (int(value) for value in multihit)
        else:
            minimum = maximum = 1
        move_id = str(self.move(name).get("id", mechanic_id(name)))
        powers = [power] * maximum
        for rule in self._rules["multi_hit_power_rules"]:
            if move_id not in set(rule.get("move_ids", ())):
                continue
            multipliers = rule.get("per_hit_power_multipliers", ())
            if len(multipliers) != maximum:
                raise ValueError(f"Invalid multi-hit power rule for {name}")
            powers = [math.floor(power * float(multiplier)) for multiplier in multipliers]
            break
        probabilities = None
        if minimum == 2 and maximum == 5:
            probabilities = {2: 0.35, 3: 0.35, 4: 0.15, 5: 0.15}
        hit_count_rule = None
        damage_multipliers = (1.0,) * maximum
        flags = set(self.move(name).get("flags", ()))
        for rule in self._ability_rules("ability_multi_hit_rules", ability):
            if (maximum == 1 and power > 0 and not flags & set(rule.get("excluded_flags", ()))
                    and not (spread and rule.get("excluded_when_spread"))):
                minimum = maximum = int(rule["hits"])
                powers = [power] * maximum
                damage_multipliers = tuple(float(value) for value in rule["per_hit_damage_multipliers"])
                hit_count_rule = ability
        if mechanic_id(ability) == "skilllink" and minimum < maximum:
            minimum = maximum
            probabilities = {maximum: 1.0}
            hit_count_rule = "Skill Link"
        elif mechanic_id(item or "") == "loadeddice":
            if minimum == 2 and maximum == 5:
                # Showdown first samples 2/3/4/5 at 35/35/15/15, then rerolls
                # a 2 or 3 uniformly to 4 or 5: the resulting odds are 50/50.
                minimum, maximum = 4, 5
                probabilities = {4: 0.5, 5: 0.5}
                hit_count_rule = "Loaded Dice"
            elif minimum == maximum == 10:
                # Population Bomb's ten-hit profile becomes an even 4–10 roll.
                minimum = 4
                probabilities = {hits: 1 / 7 for hits in range(4, 11)}
                hit_count_rule = "Loaded Dice"
        return {"min_hits": minimum, "max_hits": maximum, "per_hit_powers": tuple(powers),
                "per_hit_damage_multipliers": damage_multipliers,
                "probabilities": probabilities, "hit_count_rule": hit_count_rule}

    def resolve_weight_power(
        self, name: str, *, attacker_weightkg: float | None, defender_weightkg: float | None,
    ) -> dict[str, Any]:
        """Resolve weight-dependent base power solely from data-backed weights."""
        move_id = str(self.move(name).get("id", mechanic_id(name)))
        for rule in self._rules["weight_power_rules"]:
            if move_id not in set(rule.get("move_ids", ())):
                continue
            mode = rule.get("mode")
            if mode == "target_weight_kg":
                if defender_weightkg is None:
                    return {"power": None, "rule": move_id, "unresolved": "defender weight is unavailable"}
                value = defender_weightkg
            elif mode == "attacker_to_target_weight_ratio":
                if attacker_weightkg is None or defender_weightkg is None or defender_weightkg <= 0:
                    return {"power": None, "rule": move_id, "unresolved": "attacker or defender weight is unavailable"}
                value = attacker_weightkg / defender_weightkg
            else:
                raise ValueError(f"Unknown weight power mode {mode!r}")
            selected = None
            for threshold, power in rule.get("thresholds", ()):
                if value >= float(threshold):
                    selected = int(power)
            if selected is None:
                raise ValueError(f"Weight power rule for {name} has no matching threshold")
            return {"power": selected, "rule": move_id, "unresolved": None}
        return {"power": None, "rule": None, "unresolved": None}

    def resolve_item_damage(self, item: str | None, *, move_type: str, effectiveness: float,
                            doubled: bool = False) -> dict[str, Any]:
        """Resolve declarative defender-item effects and retain an audit trace.

        ``doubled`` (Ripen) doubles each reduction: x0.5 becomes x0.25.
        """
        if not item:
            return {"damage_multiplier": 1.0, "applied_rules": (), "mods": ()}
        if doubled:
            single = self.resolve_item_damage(item, move_type=move_type, effectiveness=effectiveness)
            if single["applied_rules"]:
                doubled_multiplier = max(0.0, 1 - 2 * (1 - float(single["damage_multiplier"])))
                return {"damage_multiplier": doubled_multiplier, "applied_rules": (*single["applied_rules"], "Ripen"),
                        "mods": (("final", _mod_4096(doubled_multiplier)),)}
            return single
        item_id = mechanic_id(item)
        multiplier = 1.0
        applied: list[str] = []
        mods: list[tuple[str, int]] = []
        for rule in sorted(self._rules["item_damage_rules"], key=lambda value: int(value.get("priority", 0))):
            if item_id not in {mechanic_id(value) for value in rule.get("items", ())}:
                continue
            match = rule.get("match", {})
            if match.get("type") and move_type.casefold() != str(match["type"]).casefold():
                continue
            if match.get("requires_super_effective") and effectiveness <= 1:
                continue
            multiplier *= float(rule.get("damage_multiplier", 1.0))
            applied.append("/".join(rule["items"]))
            mods.append(_rule_mod(rule, "final", float(rule.get("damage_multiplier", 1.0))))
        return {"damage_multiplier": multiplier, "applied_rules": tuple(applied), "mods": tuple(mods)}

    def type_boosting_items(self) -> dict[str, str]:
        """Compatibility view of the type item rules, sourced from the rules catalog."""
        return {item: str(rule["match"]["type"])
                for rule in self._rules["attacker_item_damage_rules"] if rule.get("type_boosting_item")
                for item in rule["items"]}

    def attacker_item_consumed_on_hit(self, applied: tuple[str, ...]) -> str | None:
        return next((rule["name"] for rule in self._rules["attacker_item_damage_rules"]
                     if rule.get("consume_on_hit") and rule["name"] in applied), None)

    def resolve_attacker_damage(
        self, ability: str | None, item: str | None, *, move_type: str,
        flags: frozenset[str], category: str, effectiveness: float,
        base_power: int, has_secondary: bool, ally_abilities: tuple[str, ...], critical: bool = False,
        has_recoil: bool = False, weather: str | None = None, attacker_hp_fraction: float = 1.0,
        allies_fainted: int = 0, attacker_status: str | None = None,
    ) -> dict[str, Any]:
        """Resolve attacker Ability, ally Ability, and held item damage rules.

        ``mods`` lists each applied rule as (stage, 4096-based modifier); the stage defaults to base power.
        """
        multiplier = 1.0
        applied: list[str] = []
        mods: list[tuple[str, int]] = []
        ability_id, item_id = mechanic_id(ability), mechanic_id(item)
        ally_ids = {mechanic_id(value) for value in ally_abilities}
        for family in ("attacker_ability_damage_rules", "attacker_item_damage_rules"):
            for rule in self._rules[family]:
                if family == "attacker_ability_damage_rules":
                    if rule.get("abilities") and ability_id not in {mechanic_id(value) for value in rule["abilities"]}:
                        continue
                elif item_id not in {mechanic_id(value) for value in rule["items"]}:
                    continue
                match = rule.get("match", {})
                if match.get("flag") and match["flag"] not in flags:
                    continue
                if match.get("category") and match["category"].casefold() != category.casefold():
                    continue
                if match.get("type") and match["type"].casefold() != move_type.casefold():
                    continue
                if match.get("types") and move_type.casefold() not in {value.casefold() for value in match["types"]}:
                    continue
                if match.get("recoil") and not has_recoil:
                    continue
                if match.get("attacker_status") and attacker_status not in match["attacker_status"]:
                    continue
                if match.get("weather") and (weather or "") not in match["weather"]:
                    continue
                if "max_hp_fraction" in match and attacker_hp_fraction > float(match["max_hp_fraction"]):
                    continue
                if "per_fainted_ally" in match:
                    if not allies_fainted:
                        continue
                    overlord = 1 + float(match["per_fainted_ally"]) * min(allies_fainted, int(match.get("max_allies", 5)))
                    multiplier *= overlord
                    applied.append(str(rule["name"]))
                    mods.append((rule.get("stage", "base_power"), _mod_4096(overlord)))
                    continue
                if match.get("requires_super_effective") and effectiveness <= 1:
                    continue
                if "max_base_power" in match and base_power > match["max_base_power"]:
                    continue
                if match.get("has_secondary") and not has_secondary:
                    continue
                if match.get("ally_ability") and mechanic_id(match["ally_ability"]) not in ally_ids:
                    continue
                if match.get("critical") and not critical:
                    continue
                multiplier *= float(rule["multiplier"])
                applied.append(str(rule["name"]))
                mods.append(_rule_mod(rule, "base_power", float(rule["multiplier"])))
        return {"damage_multiplier": multiplier, "applied_rules": tuple(applied), "mods": tuple(mods)}

    def resolve_defender_ability_damage(
        self, ability: str, *, move_type: str, flags: frozenset[str], category: str,
        effectiveness: float, defender_at_full_hp: bool,
    ) -> dict[str, Any]:
        """Resolve direct damage reduction/amplification from the defender's Ability."""
        ability_id = mechanic_id(ability)
        multiplier = 1.0
        applied: list[str] = []
        mods: list[tuple[str, int]] = []
        on_hit_stage_changes: dict[str, int] = {}
        on_hit_after_damage: dict[str, int] = {}
        for rule in sorted(self._rules["defender_ability_rules"], key=lambda value: int(value.get("priority", 0))):
            if ability_id not in {mechanic_id(value) for value in rule.get("abilities", ())}:
                continue
            match = rule.get("match", {})
            types = tuple(str(value).casefold() for value in match.get("types", ()))
            if match.get("type") and move_type.casefold() != str(match["type"]).casefold():
                continue
            if types and move_type.casefold() not in types:
                continue
            if match.get("flag") and str(match["flag"]) not in flags:
                continue
            if match.get("category") and category.casefold() != str(match["category"]).casefold():
                continue
            if match.get("requires_super_effective") and effectiveness <= 1:
                continue
            if match.get("requires_full_hp") and not defender_at_full_hp:
                continue
            multiplier *= float(rule.get("damage_multiplier", 1.0))
            if rule.get("damage_multiplier") is not None:
                mods.append(_rule_mod(rule, "final", float(rule["damage_multiplier"])))
            if rule.get("requires_damage"):   # Water Compaction: stage change only, after a damaging hit
                on_hit_after_damage.update(rule.get("on_hit_stage_changes", {}))
                applied.append(ability)
                continue
            applied.append(ability)
            for stat, change in rule.get("on_hit_stage_changes", {}).items():
                if stat not in {"atk", "def", "spa", "spd", "spe"} or type(change) is not int:
                    raise ValueError(f"Invalid on-hit stage change for {ability}")
                on_hit_stage_changes[stat] = on_hit_stage_changes.get(stat, 0) + change
        return {
            "damage_multiplier": multiplier,
            "applied_rules": tuple(applied),
            "mods": tuple(mods),
            "on_hit_stage_changes": on_hit_stage_changes,
            "on_damage_stage_changes": on_hit_after_damage,
        }

    def explain_move(self, name: str) -> str:
        return str(self.move(name).get("desc", ""))

    def explain_ability(self, name: str) -> str:
        return str(self.ability(name).get("desc", ""))
