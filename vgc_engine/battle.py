"""Regulation-independent damage and stat mechanics.

The engine has no regulation branches.  It receives a ``Regulation`` object,
then reads the roster, moves, bans, and balance overrides declared by that
object's JSON document.
"""

from __future__ import annotations

from dataclasses import dataclass
from collections import defaultdict
from difflib import get_close_matches
from fractions import Fraction
from functools import cached_property
import math
import re
import warnings

from . import damage_math as dm
from . import distribution as dist
from .mechanics import MechanicsCatalog, mechanic_id
from .regulations import Regulation, RegulationRepository
from .builds import TYPES, nature_modifiers, stat_point_errors
from .context import BattleContext
from .errors import (PokemonNotFound, PokemonBanned, MoveNotInMovepool, MoveBanned,
                     ItemNotFound, ItemBanned, AbilityNotAvailable, MechanicNotAllowed,
                     UnsupportedMechanic)
from .species_names import aliases_for, declared_aliases


_CHART = """1 1 1 1 1 1 1 1 1 1 1 1 .5 0 1 1 .5 1
1 .5 .5 1 2 2 1 1 1 1 1 2 .5 1 .5 1 2 1
1 2 .5 1 .5 1 1 1 2 1 1 1 2 1 .5 1 1 1
1 1 2 .5 .5 1 1 1 0 2 1 1 1 1 .5 1 1 1
1 .5 2 1 .5 1 1 .5 2 .5 1 .5 2 1 .5 1 .5 1
1 .5 .5 1 2 .5 1 1 2 2 1 1 1 1 2 1 .5 1
2 1 1 1 1 2 1 .5 1 .5 .5 .5 2 0 1 2 2 .5
1 1 1 1 2 1 1 .5 .5 1 1 1 .5 .5 1 1 0 2
1 2 1 2 .5 1 1 2 1 0 1 .5 2 1 1 1 2 1
1 1 1 .5 2 1 2 1 1 1 1 2 .5 1 1 1 .5 1
1 1 1 1 1 1 2 2 1 1 .5 1 1 1 1 0 .5 1
1 .5 1 1 2 1 .5 .5 1 .5 2 1 1 .5 1 2 .5 .5
1 2 1 1 1 2 .5 1 .5 2 1 2 1 1 1 1 .5 1
0 1 1 1 1 1 1 1 1 1 2 1 1 2 1 .5 1 1
1 1 1 1 1 1 1 1 1 1 1 1 1 1 2 1 .5 0
1 1 1 1 1 1 .5 1 1 1 2 1 1 2 1 .5 1 .5
1 .5 .5 .5 1 2 1 1 1 1 1 1 2 1 1 1 .5 2
1 .5 1 1 1 1 2 .5 1 1 1 1 1 1 2 2 .5 1"""
TYPE_CHART = {TYPES[i]: {TYPES[j]: float(value) for j, value in enumerate(row.split())}
              for i, row in enumerate(_CHART.splitlines())}

TYPE_ITEMS = MechanicsCatalog().type_boosting_items()


def effectiveness(move_type: str, defender_types: tuple[str, ...],
                  ignored_immunities: frozenset[str] = frozenset()) -> float:
    """Type multiplier; a type in ``ignored_immunities`` counts x1 instead of x0 (Scrappy)."""
    multiplier = 1.0
    for defender_type in defender_types:
        value = TYPE_CHART[move_type][defender_type]
        multiplier *= 1.0 if value == 0 and defender_type in ignored_immunities else value
    return multiplier


def effectiveness_buckets(defender_types: tuple[str, ...]) -> dict[str, object]:
    """Group every attacking type by its damage multiplier against these defender types."""
    buckets: dict[float, list[str]] = {}
    for attacking_type in TYPES:
        buckets.setdefault(effectiveness(attacking_type, defender_types), []).append(attacking_type)
    return {
        "weaknesses": {"x4": buckets.get(4.0, []), "x2": buckets.get(2.0, [])},
        "resistances": {"x0_5": buckets.get(0.5, []), "x0_25": buckets.get(0.25, [])},
        "immunities": buckets.get(0.0, []),
    }


def calculate_stat(base: int, points: int, stat_name: str, nature: float = 1.0) -> int:
    """Champions stat formula; rules-independent despite being used by each regulation."""
    if stat_name == "hp":
        return base + 75 + points
    return math.floor((base + 20 + points) * nature)


def _read_roster(path) -> dict[str, dict[str, object]]:
    pokemon: dict[str, dict[str, object]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.startswith("| #"):
            continue
        cells = [cell.strip() for cell in line.split("|")]
        if len(cells) != 13:
            raise ValueError(f"Malformed roster line in {path}: {line!r}")
        pokemon[cells[2]] = {
            "dex": cells[1],
            "types": tuple(value.strip() for value in cells[3].split("/")),
            "base": dict(zip(("hp", "atk", "def", "spa", "spd", "spe"), map(int, cells[4:10]))),
            "abilities": tuple(value.strip() for value in cells[11].split("/")),
        }
    if not pokemon:
        raise ValueError(f"No Pokémon rows found in {path}")
    return pokemon


def _read_movesets(path) -> dict[str, dict[str, dict[str, object]]]:
    movesets: dict[str, dict[str, dict[str, object]]] = {}
    for section in re.split(r"\n## ", path.read_text(encoding="utf-8"))[1:]:
        name = section.split(" (#", 1)[0]
        moves: dict[str, dict[str, object]] = {}
        for match in re.finditer(r"^\| ([^|]+?) \| ([^|]*?) \| ([^|]*?) \| ([^|]*?) \| ([^|]*?) \| ([^|]*?) \|", section, re.MULTILINE):
            move, move_type, category, power, accuracy, pp = (value.strip() for value in match.groups())
            if move == "Movimiento" or move.startswith("---"):
                continue
            moves[move] = {
                "type": move_type, "category": category.removesuffix(" Move"),
                "power": int(power) if power.isdigit() else 0,
                "accuracy": accuracy, "pp": int(pp) if pp.isdigit() else 0,
            }
        if moves:
            movesets[name] = moves
    if not movesets:
        raise ValueError(f"No moveset sections found in {path}")
    return movesets


def _read_items(path) -> dict[str, dict[str, str]]:
    """Read an allowed-items Markdown catalog, keyed by regulation-neutral ID.

    Item catalogues are regulatory policy rather than battle mechanics.  Their
    display names intentionally remain intact for callers, while ``mechanic_id``
    makes straight and typographic apostrophes equivalent during validation.
    """
    items: dict[str, dict[str, str]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not re.match(r"^\|\s*\d+\s*\|", line):
            continue
        cells = [cell.strip() for cell in line.split("|")[1:-1]]
        if len(cells) != 5:
            raise ValueError(f"Malformed item catalog line in {path}: {line!r}")
        item_id, name, category, how_to_get, effect = cells
        normalized = mechanic_id(name)
        if not normalized:
            raise ValueError(f"Item with no usable name in {path}: {line!r}")
        if normalized in items:
            raise ValueError(f"Duplicate item {name!r} in {path}")
        items[normalized] = {
            "id": item_id,
            "name": name,
            "category": category,
            "how_to_get": how_to_get,
            "effect": effect,
        }
    if not items:
        raise ValueError(f"No item rows found in {path}")
    return items


@dataclass
class Pokemon:
    name: str
    types: tuple[str, ...]
    base: dict[str, int]
    abilities: tuple[str, ...]
    stat_points: dict[str, int]
    nature: dict[str, float]
    item: str | None
    ability: str | None
    weightkg: float | None = None

    def stat(self, name: str) -> int:
        return calculate_stat(self.base[name], self.stat_points[name], name, self.nature.get(name, 1.0))


class BattleEngine:
    def __init__(self, regulation: Regulation) -> None:
        self.regulation = regulation
        self.pokemon = _read_roster(regulation.catalog_path("roster"))
        self.moves = _read_movesets(regulation.catalog_path("movesets"))
        self.items = (
            _read_items(regulation.catalog_path("items"))
            if "items" in regulation.catalogs
            else {}
        )
        self.mechanics = MechanicsCatalog()
        self.mechanics.accuracy_overrides = {mechanic_id(move): value
                                             for move, value in regulation.move_accuracy_overrides.items()}
        self.mechanics.secondary_chance_overrides = {
            mechanic_id(move): value for move, value in regulation.move_secondary_chance_overrides.items()}
        # Catalog accuracy is the regulation's game version ("101" = never misses, "--" = not given).
        self.mechanics.catalog_accuracy = {
            mechanic_id(move): (True if str(data["accuracy"]) == "101" else int(data["accuracy"]))
            for move_set in self.moves.values() for move, data in move_set.items()
            if str(data["accuracy"]).isdigit()}
        for move_set in self.moves.values():
            for move, power in regulation.move_power_overrides.items():
                if move in move_set:
                    move_set[move]["power"] = power
            for move, pp in regulation.move_pp_overrides.items():
                if move in move_set:
                    move_set[move]["pp"] = pp
        for pokemon_name, banned_moves in regulation.banned_moves.items():
            for move in banned_moves:
                self.moves.get(pokemon_name, {}).pop(move, None)

    @classmethod
    def for_regulation(cls, regulation_id: str) -> "BattleEngine":
        return cls(RegulationRepository().load(regulation_id))

    def base_form_for_mega(self, name: str) -> str | None:
        if not name.startswith("Mega ") or name not in self.pokemon:
            return None
        base = re.sub(r" [XYZ]$", "", name.removeprefix("Mega "))
        if base in self.pokemon and self.pokemon[base]["dex"] == self.pokemon[name]["dex"]:
            return base
        return next((candidate for candidate, data in self.pokemon.items()
                     if not candidate.startswith("Mega ") and data["dex"] == self.pokemon[name]["dex"]), None)

    @cached_property
    def _species_name_index(self) -> dict[str, str]:
        index: dict[str, str] = {}
        for canonical in self.pokemon:
            for alias in aliases_for(canonical):
                index.setdefault(alias, canonical)
        for alias, canonical in declared_aliases().items():
            if canonical in self.pokemon:
                index[alias] = canonical
        return index

    def resolve_species(self, nombre_showdown: str, gender: str | None = None) -> str:
        """Resolve a Showdown or public-site label to this regulation's roster name."""
        name = nombre_showdown.strip()
        if name in self.pokemon and not gender:
            return name
        name_id = mechanic_id(name)
        sex = (gender or "").casefold()
        if sex in {"f", "female", "m", "male"} and not re.search(r"(?:-|\s)(?:f|m)(?:-|$)", name, re.I):
            suffix = "f" if sex.startswith("f") else "m"
            candidate = self._species_name_index.get(name_id + suffix)
            if candidate:
                return candidate
        candidate = self._species_name_index.get(name_id)
        if candidate:
            return candidate
        near_ids = get_close_matches(name_id, self._species_name_index, n=5, cutoff=0.65)
        near = list(dict.fromkeys(self._species_name_index[key] for key in near_ids))
        hint = f" Did you mean: {', '.join(near)}?" if near else ""
        raise PokemonNotFound(f"'{nombre_showdown}' is not in this regulation's roster.{hint}", near)

    def create_pokemon(self, name: str, *, stat_points: dict[str, int] | None = None,
                       nature: str | dict[str, float] | None = None, item: str | None = None,
                       ability: str | None = None) -> Pokemon:
        if self.regulation.is_pokemon_banned(name):
            raise PokemonBanned(f"{name} is banned in {self.regulation.regulation_id}")
        if name not in self.pokemon:   # Showdown/site labels (Tatsugiri-Droopy, Indeedee-F); unknown -> near names
            name = self.resolve_species(name)
            if self.regulation.is_pokemon_banned(name):
                raise PokemonBanned(f"{name} is banned in {self.regulation.regulation_id}")
        data = self.pokemon[name]
        if item and self.regulation.is_item_banned(item):
            raise ItemBanned(f"{item} is banned in {self.regulation.regulation_id}")
        if item and self.items:
            try:
                item = self.items[mechanic_id(item)]["name"]
            except KeyError as error:
                raise ItemNotFound(f"{item} does not exist in {self.regulation.regulation_id}") from error
        points = {key: 0 for key in ("hp", "atk", "def", "spa", "spd", "spe")}
        points.update(stat_points or {})
        errors = stat_point_errors(points)
        if errors:
            raise ValueError("; ".join(errors))
        selected_ability = ability if ability is not None else (
            data["abilities"][0] if len(data["abilities"]) == 1 else None
        )
        allowed_abilities = {mechanic_id(value): value for value in data["abilities"]}
        base_form = self.base_form_for_mega(name)
        if base_form:
            allowed_abilities.update({mechanic_id(value): value for value in self.pokemon[base_form]["abilities"]})
        if selected_ability is not None:
            try:
                selected_ability = allowed_abilities[mechanic_id(selected_ability)]
            except KeyError as error:
                raise AbilityNotAvailable(f"{selected_ability} is not an ability of {name}") from error
        return Pokemon(name, data["types"], data["base"], data["abilities"], points, nature_modifiers(nature), item,
                       selected_ability, self.mechanics.pokemon_weight(name))

    def _removable_item(self, pokemon: Pokemon) -> bool:
        """Knock Off can take the item; a Mega Stone of the holder's own line cannot be removed."""
        if not pokemon.item:
            return False
        if self.items.get(mechanic_id(pokemon.item), {}).get("category") != "Mega Stone":
            return True
        try:
            form = self.mega_form_for_stone(pokemon.item, pokemon.name)
        except ValueError:
            return True
        return self.pokemon[form]["dex"] != self.pokemon.get(pokemon.name, {}).get("dex")

    def mega_form_for_stone(self, item: str | None, holder: str | None = None) -> str:
        """Mega form a stone produces, read from the item catalog and the roster.

        The effect text names the form ("... into Mega Raichu X") or only the holder
        ("allows Dragonite to Mega Evolve"); in the latter case the holder's Mega forms
        are narrowed by the stone's trailing X/Y/Z token (Garchompite vs Garchompite Z)
        and, for several Mega forms (Tatsugiri) or gendered Megas (Pyroar, Meowstic), by the
        ``holder``'s form in parentheses or its sex.
        """
        record = self.items.get(mechanic_id(item or ""), {})
        if record.get("category") != "Mega Stone":
            raise ValueError(f"{item} is not a Mega Stone in {self.regulation.regulation_id}")
        effect = record.get("effect", "")
        named = re.search(r"into (Mega [A-Za-z' -]+?)\.?(?:\s|$)", effect)
        if named and named.group(1) in self.pokemon:
            return named.group(1)
        named_holder = (re.search(r"allows (.+?) to Mega Evolve", effect, flags=re.IGNORECASE)
                        or re.search(r"^(.+?) can Mega Evolve", effect))
        try:
            holder_name = self.resolve_species(named_holder.group(1)) if named_holder else None
        except ValueError:
            holder_name = None
        if holder_name is None:
            raise ValueError(f"No roster holder found for {item}: {effect!r}")
        token = record["name"].rsplit(" ", 1)[-1] if " " in record["name"] else ""
        suffix = f" {token}" if token in {"X", "Y", "Z"} else ""
        candidates = [name for name, data in self.pokemon.items()
                      if name.startswith("Mega ") and data["dex"] == self.pokemon[holder_name]["dex"]
                      and (name.endswith(suffix) if suffix else not re.search(r" [XYZ]$", name))]
        form = re.search(r"(\([^)]*\))$", holder or "")
        if len(candidates) > 1 and form:   # Tatsugiri (Droopy Form) -> Mega Tatsugiri (Droopy Form)
            candidates = [name for name in candidates if name.endswith(form.group(1))] or candidates
        if len(candidates) > 1 and holder:
            sex = next((s for s in ("Female", "Male") if s in holder), None)
            candidates = [name for name in candidates if sex and sex in name]
        if len(candidates) != 1:
            raise ValueError(f"No Mega form matches {holder_name} and {item}: {candidates}")
        return candidates[0]

    def mega_evolve(self, pokemon: Pokemon) -> Pokemon:
        """Resolve the active Mega form and its ability from a declared Mega Stone."""
        from dataclasses import replace

        if pokemon.name.startswith("Mega "):
            mega_name = pokemon.name
        else:
            mega_name = self.mega_form_for_stone(pokemon.item, pokemon.name)
            if self.pokemon[mega_name]["dex"] != self.pokemon[pokemon.name]["dex"]:
                raise ValueError(f"No Mega form matches {pokemon.name} and {pokemon.item}")
        data = self.pokemon[mega_name]
        return replace(pokemon, name=mega_name, types=data["types"], base=data["base"],
                       abilities=data["abilities"], ability=data["abilities"][0],
                       weightkg=self.mechanics.pokemon_weight(mega_name))

    def _moves_for(self, pokemon: Pokemon) -> dict[str, dict[str, object]]:
        if pokemon.name in self.moves:
            return self.moves[pokemon.name]
        for candidate in (pokemon.name.replace(" Z", ""), pokemon.name.replace("Mega ", "").replace(" Z", "")):
            if candidate in self.moves:
                return self.moves[candidate]
        raise ValueError(f"No moveset catalog is available for {pokemon.name}")

    def legal_moves(self, species: str) -> dict[str, dict[str, object]]:
        """Return the active regulation's legal movepool for a roster species."""
        return dict(self._moves_for(self.create_pokemon(species)))

    def type_effectiveness(self, move_type: str, species: str, ability: str | None = None,
                           attacker_ability: str | None = None) -> float:
        """Type matchup against a roster form, including a known Ground immunity and Scrappy-style attackers."""
        if move_type not in TYPE_CHART:
            raise ValueError(f"Unknown move type: {move_type}")
        defender = self.create_pokemon(self.resolve_species(species), ability=ability)
        if move_type == "Ground" and not self.mechanics.is_grounded(defender):
            return 0.0
        ignored = self.mechanics.ignored_type_immunities(attacker_ability, move_type)["types"]
        return effectiveness(move_type, defender.types, ignored)

    def damage(self, attacker: Pokemon, defender: Pokemon, move_name: str, *, rain: bool = False, sun: bool = False,
               terrain: str | None = None, attacker_grounded: bool | None = None, defender_grounded: bool | None = None,
               ally_abilities: tuple[str, ...] = (), spread: bool | None = None, targets_alive: int = 2,
               helping_hand: bool = False, screen: bool = False,
                attack_boost: int = 0, defense_boost: int = 0, extra_modifier: float = 1.0,
                base_power_multiplier: float = 1.0,
               critical: bool = False, defender_current_hp: int | None = None,
               context: BattleContext | None = None, charge_state: str = "fresh",
               attacker_current_hp: int | None = None, allies_fainted: int = 0, times_hit: int = 0,
               stats_lowered_this_turn: bool = False, last_move_failed: bool = False,
               defender_ally_abilities: tuple[str, ...] = (), distribution: bool = False,
               outcome: bool = True, include_critical: bool = True) -> dict[str, object]:
        outcome = outcome or distribution
        call_args = {name: value for name, value in locals().items() if name != "self"}
        if (rain or sun or terrain is not None or screen or attacker_grounded is not None
                or defender_grounded is not None or attack_boost or defense_boost):
            warnings.warn("Legacy damage field arguments are deprecated; use BattleContext",
                          DeprecationWarning, stacklevel=2)
        if context is not None and (rain or sun or terrain is not None or screen or attacker_grounded is not None or defender_grounded is not None):
            raise ValueError("use either BattleContext or legacy weather, terrain, screen, and grounded arguments")
        if rain and sun:
            raise ValueError("rain and sun cannot both be active")
        context = context or BattleContext(
            weather="rain" if rain else "sun" if sun else None, terrain=terrain,
            attacker_grounded=attacker_grounded, defender_grounded=defender_grounded,
            defender_screen=screen,
        )
        if (context.attacker_tera_type or context.defender_tera_type) and not self.regulation.allow_tera:
            raise MechanicNotAllowed(f"Terastallization is not allowed in {self.regulation.regulation_id} "
                                     "(the regulation does not declare allow_tera: true)")
        if targets_alive < 1:
            raise ValueError("targets_alive must be positive")
        if base_power_multiplier <= 0:
            raise ValueError("base_power_multiplier must be positive")
        from dataclasses import replace
        mechanics = self.mechanics
        # Cloud Nine / Air Lock anywhere on the field: weather does not affect the hit (Mold Breaker does not stop it).
        suppressor = next((ability for ability in (attacker.ability, defender.ability, *context.field_abilities)
                           if mechanics.has_ability_rule("weather_suppression_rules", ability)), None)
        suppression_rules: tuple[str, ...] = ()
        if suppressor and context.weather:
            suppression_rules = (f"suppressed:{suppressor}",)
            context = replace(context, weather=None)
        mold_breaker = mechanics.ignores_target_ability(attacker.ability)
        if mold_breaker:
            defender = replace(defender, ability=None)
        # Klutz: the holder's item does nothing; Unnerve: the target cannot eat its Berry.
        attacker_item_ignored = mechanics.has_ability_rule("item_ignoring_rules", attacker.ability)
        defender_item_ignored = (mechanics.has_ability_rule("item_ignoring_rules", defender.ability)
                                 or (mechanics.has_ability_rule("berry_blocking_rules", attacker.ability)
                                     and (defender.item or "").endswith("Berry")))
        if attacker_item_ignored and attacker.item:
            attacker = replace(attacker, item=None)
        if defender_item_ignored and defender.item:
            defender = replace(defender, item=None)
        critical_rule = None
        if not critical and mechanics.move(move_name).get("willCrit"):
            critical, critical_rule = True, "guaranteed_critical"
        if (not critical and context.defender_status in {"psn", "tox"}
                and mechanics.has_ability_rule("critical_on_poison_rules", attacker.ability)):
            critical, critical_rule = True, "merciless_critical"
        if critical and mechanics.has_ability_rule("critical_immunity_rules", defender.ability):
            critical, critical_rule = False, "critical_blocked"
        limitations = self.mechanics.unmodeled_effects(
            attacker.ability, defender.ability, context.field_abilities,
            attacker.item, defender.item, move_name, critical=critical)
        attacker_on_ground = self.mechanics.is_grounded(attacker) if context.attacker_grounded is None else context.attacker_grounded
        if mechanic_id(move_name) == "terrainpulse" and context.terrain and attacker_on_ground:
            limitations = (*limitations, "Terrain Pulse: type and power under terrain are not modeled")
        defender_on_ground = self.mechanics.is_grounded(defender) if context.defender_grounded is None else context.defender_grounded
        if self.regulation.is_move_banned(attacker.name, move_name):
            raise MoveBanned(f"{move_name} is banned for {attacker.name} in {self.regulation.regulation_id}")
        try:
            move = self._moves_for(attacker)[move_name]
        except KeyError as error:
            raise MoveNotInMovepool(f"{attacker.name} cannot use {move_name} in the active catalog") from error
        base_power, move_type = int(move["power"]), str(move["type"])
        move_data_full = mechanics.move(move_name)
        weight_of = lambda mon: (mon.weightkg * float(mechanics.ability_value("weight_ability_rules", mon.ability,
                                                                              "multiplier", 1.0))
                                 if mon.weightkg is not None else None)
        weight_resolution = self.mechanics.resolve_weight_power(
            move_name, attacker_weightkg=weight_of(attacker), defender_weightkg=weight_of(defender)
        )
        if weight_resolution["unresolved"]:
            raise UnsupportedMechanic(f"{move_name} power unresolved: {weight_resolution['unresolved']}")
        if weight_resolution["power"] is not None:
            base_power = int(weight_resolution["power"])
        defender_hp = defender.stat("hp")
        target_hp_now = defender_hp if defender_current_hp is None else defender_current_hp
        attacker_hp_now = attacker.stat("hp") if attacker_current_hp is None else attacker_current_hp
        speeds = None
        if mechanics.speed_dependent_power(move_name):
            from .speed import effective_speed   # speed imports battle
            speeds = tuple(effective_speed(
                mon, weather=context.weather, tailwind=getattr(context, f"{role}_tailwind"),
                paralyzed=getattr(context, f"{role}_paralyzed"), speed_stage=getattr(context, f"{role}_speed_stage"),
                terrain=context.terrain, slow_start_active=getattr(context, f"{role}_slow_start_active"))
                for mon, role in ((attacker, "attacker"), (defender, "defender")))
        positive_stages = sum(max(0, int(getattr(context, f"attacker_{name}_stage", 0))) for name in
                              ("attack", "defense", "special_attack", "special_defense", "speed", "accuracy"))
        variable = self.mechanics.variable_power(
            move_name, base_power, attacker_has_item=bool(attacker.item),
            target_has_removable_item=self._removable_item(defender),
            positive_attacker_stages=positive_stages + max(0, attack_boost),
            allies_fainted=allies_fainted, times_hit=times_hit, target_hp_ratio=target_hp_now / defender_hp,
            stats_lowered_this_turn=stats_lowered_this_turn, last_move_failed=last_move_failed,
            attacker_status=context.attacker_status, target_status=context.defender_status,
            user_hp=attacker_hp_now, user_max_hp=attacker.stat("hp"),
            user_speed=speeds[0] if speeds else None, target_speed=speeds[1] if speeds else None)
        base_power = int(variable["power"])
        fixed = self.mechanics.fixed_damage(
            move_name, target_current_hp=target_hp_now,
            user_current_hp=attacker_hp_now,
            target_ability=defender.ability, target_types=tuple(defender.types))
        # A damaging move with no power and no rule is never computed on power 0: explicit engine_gap.
        if fixed is None and base_power <= 0 and move_data_full.get("category") != "Status":
            reason = mechanics.unmodeled_power(move_name) or "no power rule in engine_rules.json"
            limitations = (*limitations, f"engine_gap: {move_name}: {reason}")
            fixed = {"damage": 0, "rule": None}
        flags = self.mechanics.move_flags(move_name)
        flags = flags - frozenset(mechanics.ability_value("flag_removal_rules", attacker.ability, "flags", ()))
        terrain_id = context.terrain or ""
        weather_resolution = self.mechanics.resolve_attacker_weather(attacker.ability, context.weather)
        attacker_weather = weather_resolution["weather"]
        charge_resolution = self.mechanics.resolve_charge(
            move_name, item=attacker.item, weather=attacker_weather,
            field_abilities=context.field_abilities, state=charge_state,
        )
        if self.mechanics.charge_move_rule(move_name) is not None:
            attacker_weather = charge_resolution["effective_weather"]
        power = math.floor(base_power * float(charge_resolution["power_multiplier"]) * base_power_multiplier)
        if move_name == "Weather Ball" and attacker_weather:
            power *= 2
            move_type = {"rain": "Water", "primordialsea": "Water", "sun": "Fire",
                         "sand": "Rock", "snow": "Ice"}[attacker_weather]
        resolution = self.mechanics.resolve_move(
            move_name, attacker.ability, base_type=move_type, power=power, category=str(move["category"])
        )
        move_type = str(resolution["type"])
        # Base-power modifiers are chained in 4096ths and applied once (damage_math), not floored one by one.
        power_mods = [dm.to_4096(float(value)) for value in (resolution["power_multiplier"],) if float(value) != 1.0]
        aura = self.mechanics.field_aura((attacker.ability, *context.field_abilities), move_type)
        if float(aura["power_multiplier"]) != 1.0:
            power_mods.append(dm.to_4096(float(aura["power_multiplier"])))
        terrain_move = self.mechanics.terrain_move(move_name, context.terrain, attacker_on_ground,
                                                  defender_on_ground)
        if float(terrain_move["power_multiplier"]) != 1.0:
            power_mods.append(dm.to_4096(float(terrain_move["power_multiplier"])))
        target = terrain_move["target"] or self.mechanics.move(move_name).get("target", "normal")
        is_spread = (target in {"allAdjacentFoes", "allAdjacent"} and targets_alive > 1) if spread is None else spread
        multi_hit = self.mechanics.multi_hit_profile(
            move_name, power, ability=attacker.ability, item=attacker.item, spread=is_spread,
        )
        physical = move["category"] == "Physical"
        offensive_stat_resolution = self.mechanics.offensive_stat(move_name, category=str(move["category"]))
        attack_stat = offensive_stat_resolution["stat"]
        # Psyshock, Psystrike, Secret Sword: special moves that hit the target's Defense.
        defense_stat = move_data_full.get("overrideDefensiveStat") or ("def" if physical else "spd")
        self_boost_resolution = self.mechanics.self_boosts(move_name)
        requested_stage_changes = dict(self_boost_resolution["stage_changes"])
        for stat, change in charge_resolution["boost"].items():
            requested_stage_changes[stat] = requested_stage_changes.get(stat, 0) + int(change)
        stage_field = {"atk": "attacker_attack_stage", "def": "attacker_defense_stage",
                       "spa": "attacker_special_attack_stage", "spd": "attacker_special_defense_stage"}[attack_stat]
        base_attack_stage = getattr(context, stage_field) + (attack_boost if attack_stat in {"atk", "spa"} else 0)
        attack_stage = max(-6, min(6, base_attack_stage + int(requested_stage_changes.get(attack_stat, 0))))
        # Foul Play: the target's own Attack and Attack stages; the user's Abilities and items still modify it.
        uses_target_attack = move_data_full.get("overrideOffensivePokemon") == "target"
        offense_source = defender if uses_target_attack else attacker
        if uses_target_attack:
            attack_stage = max(-6, min(6, context.defender_attack_stage))
        stage_fields = {"atk": "attacker_attack_stage", "def": "attacker_defense_stage",
                        "spa": "attacker_special_attack_stage", "spd": "attacker_special_defense_stage",
                        "spe": "attacker_speed_stage"}
        actual_stage_changes: dict[str, int] = {}
        charge_trace = list(charge_resolution["rules"])
        for stat, requested in requested_stage_changes.items():
            previous = getattr(context, stage_fields[stat])
            if stat == attack_stat and stat in {"atk", "spa"}:
                previous += attack_boost
            previous = max(-6, min(6, previous))
            actual = max(-6, min(6, previous + requested)) - previous
            if actual:
                actual_stage_changes[stat] = actual
            if actual != requested:
                charge_trace.append(f"stage_cap:{stat}:{previous}")
        # A critical hit ignores the attacker's negative offensive stages (and the defender's positive ones below).
        # Unaware: the holder ignores the other side's stat stages.
        defender_unaware = mechanics.has_ability_rule("stage_ignoring_rules", defender.ability)
        attacker_unaware = mechanics.has_ability_rule("stage_ignoring_rules", attacker.ability)
        crit_ignores_attack_drop = critical and attack_stage < 0
        staged_attack = dm.stage_stat(offense_source.stat(attack_stat),
                                      0 if crit_ignores_attack_drop or defender_unaware else attack_stage)
        stat_resolution = self.mechanics.attacker_stat_multiplier(
            attacker.ability, attack_stat, move_type, weather=attacker_weather, ally_abilities=ally_abilities,
            slow_start_active=context.attacker_slow_start_active)
        attacker_item_stat = self.mechanics.item_stat_multiplier(attacker.item, "attacker", attack_stat)
        volatile_stat = self.mechanics.volatile_stat_multiplier(
            {"flash_fire"} if context.attacker_flash_fire else set(), attack_stat, move_type)
        attack_mods = [dm.to_4096(float(r["multiplier"])) for r in (stat_resolution, volatile_stat)
                       if float(r["multiplier"]) != 1.0]
        status_damage_rules: tuple[str, ...] = ()
        burn_penalty = False
        if physical and context.attacker_status == "brn":
            if attacker.ability == "Guts":
                attack_mods.append(6144)
                status_damage_rules = ("Guts",)
            elif not variable["ignores_burn_penalty"]:
                burn_penalty = True
                status_damage_rules = ("Burn",)
        physical_defense_stage = context.defender_defense_stage + (defense_boost if physical else 0)
        special_defense_stage = context.defender_special_defense_stage + (defense_boost if not physical else 0)
        selected_defense_stage = (context.defender_defense_stage if defense_stat == "def" and not physical
                                  else physical_defense_stage if physical else special_defense_stage)
        calculation_defense_stage = 0 if critical and selected_defense_stage > 0 else selected_defense_stage
        spread_multiplier = self.mechanics.spread_multiplier() if is_spread else 1.0
        terrain_boost = self.mechanics.terrain_type_boost(terrain_id, move_type, attacker_on_ground)
        terrain_reduction = self.mechanics.terrain_damage_reduction(terrain_id, move_name, defender_on_ground, move_type)
        crit_ignores_screen = critical and context.defender_screen
        infiltrator_ignores_screen = (context.defender_screen and not critical
                                      and self.mechanics.ignores_screen(attacker.ability, move_name))
        field_damage_rules = tuple(name for name, active in (
            ("spread", is_spread), ("terrain_type_boost", terrain_boost != 1.0),
            ("terrain_damage_reduction", terrain_reduction != 1.0),
            ("critical_ignores_screen", crit_ignores_screen),
            ("critical_ignores_attack_drop", crit_ignores_attack_drop),
            ("infiltrator_ignores_screen", infiltrator_ignores_screen),
            (critical_rule or "", critical_rule is not None),
            ("unaware_ignores_attack_stages", defender_unaware and attack_stage != 0),
            ("unaware_ignores_defense_stages", attacker_unaware and selected_defense_stage != 0),
            ("klutz_ignores_item", attacker_item_ignored or defender_item_ignored),
        ) if active)
        rain_like = attacker_weather in {"rain", "primordialsea"}
        weather_mod = ({"Water": 6144 if rain_like else 2048 if attacker_weather == "sun" else 4096,
                        "Fire": 2048 if rain_like else 6144 if attacker_weather == "sun" else 4096}
                       .get(move_type, 4096))
        # Reported power: the move's own base power with -ate, aura and terrain-move changes (not field boosts).
        move_power = dm.apply_chain(power, list(power_mods), "base_power")
        for value in (terrain_boost, terrain_reduction):
            if value != 1.0:
                power_mods.append(dm.to_4096(value))
        stab_mod = 4096
        original_stab = move_type in attacker.types
        tera_stab = context.attacker_tera_type == move_type
        if original_stab or tera_stab:
            stab = 2.0 if original_stab and tera_stab else 1.5
            if attacker.ability == "Adaptability" and original_stab:
                stab = 2.25 if stab == 2.0 else 2.0
            stab_mod = dm.to_4096(stab)
        defender_types = (context.defender_tera_type,) if context.defender_tera_type else defender.types
        overrides = self.mechanics.effectiveness_overrides(move_name)
        immunity_ignoring = self.mechanics.ignored_type_immunities(attacker.ability, move_type)
        ignored_immunities = immunity_ignoring["types"] & set(defender_types)
        effectiveness_value = math.prod(
            overrides.get(kind, effectiveness(move_type, (kind,), immunity_ignoring["types"])) for kind in defender_types)
        immunity_rules = ((attacker.ability,) if ignored_immunities
                          and any(TYPE_CHART[move_type][kind] == 0 for kind in ignored_immunities) else ())
        if move_type == "Ground" and not defender_on_ground:
            effectiveness_value = 0.0
        item_resolution = self.mechanics.resolve_item_damage(
            defender.item, move_type=move_type, effectiveness=effectiveness_value,
            doubled=mechanics.has_ability_rule("berry_doubling_rules", defender.ability),
        )
        hp = defender.stat("hp")
        current_hp = hp if defender_current_hp is None else defender_current_hp
        ability_damage_resolution = self.mechanics.resolve_defender_ability_damage(
            defender.ability, move_type=move_type, flags=flags, category=str(move["category"]),
            effectiveness=effectiveness_value, defender_at_full_hp=current_hp >= hp,
        )
        ally_defense = self.mechanics.ally_defense(() if mold_breaker else defender_ally_abilities)
        charge_rule = self.mechanics.charge_move_rule(move_name)
        attacker_damage_resolution = self.mechanics.resolve_attacker_damage(
            attacker.ability, attacker.item, move_type=move_type, flags=flags,
            category=str(move["category"]), effectiveness=effectiveness_value,
            base_power=base_power,
            has_secondary=(self.mechanics.has_secondary_effect(move_name) or bool(
                charge_rule is not None and charge_rule.get("sheer_force_boost", False))),
            ally_abilities=ally_abilities, critical=critical,
            has_recoil=bool(move_data_full.get("recoil") or move_data_full.get("hasCrashDamage")),
            weather=attacker_weather,
            attacker_hp_fraction=(attacker.stat("hp") if attacker_current_hp is None
                                  else attacker_current_hp) / attacker.stat("hp"),
            allies_fainted=allies_fainted, attacker_status=context.attacker_status,
        )
        staged: dict[str, list[int]] = {"base_power": [], "attack": [], "defense": [], "final": []}
        if context.defender_screen and not critical and not infiltrator_ignores_screen:
            staged["final"].append(2732)   # Reflect / Light Screen in doubles
        if helping_hand:
            staged["base_power"].append(dm.to_4096(self.mechanics.support_damage_multiplier("helping_hand")))
        staged["base_power"].extend(power_mods)
        for stage_name, value in (*ability_damage_resolution["mods"], *ally_defense["mods"],
                                  *attacker_damage_resolution["mods"]):
            staged[stage_name].append(value)
        if extra_modifier != 1.0:
            staged["final"].append(dm.to_4096(extra_modifier))
        berry_mods = [value for _, value in item_resolution["mods"]]   # consumed by the first hit only
        if float(attacker_item_stat["multiplier"]) != 1.0:
            staged["attack"].append(dm.to_4096(float(attacker_item_stat["multiplier"])))
        attack = dm.apply_chain(staged_attack, attack_mods + staged["attack"], "attack")

        reactive_rule = None
        if effectiveness_value > 0:
            if defender.ability == "Stamina":
                reactive_rule = "Stamina"
            elif defender.ability == "Weak Armor" and physical:
                reactive_rule = "Weak Armor"

        ignore_defensive = bool(move_data_full.get("ignoreDefensive")) or attacker_unaware
        defender_stat = mechanics.defender_stat_multiplier(defender.ability, defense_stat,
                                                          status=context.defender_status)
        weather_defense = self.mechanics.weather_defense(context.weather, defender_types, defense_stat)
        defender_item_stat = self.mechanics.item_stat_multiplier(defender.item, "defender", defense_stat)

        def base_damage_for(hit_power: int, hit_index: int) -> int:
            defense_stage = calculation_defense_stage
            if reactive_rule == "Stamina":
                defense_stage += hit_index
            elif reactive_rule == "Weak Armor":
                defense_stage -= hit_index
            defense_stage = max(-6, min(6, defense_stage))
            if ignore_defensive:   # Sacred Sword, Darkest Lariat: the target's stat stages do not count
                defense_stage = 0
            defense = dm.stage_stat(defender.stat(defense_stat), defense_stage)
            if float(weather_defense["multiplier"]) != 1.0:   # sand/snow: applied directly, not as a modifier
                defense = dm.poke_round(defense * float(weather_defense["multiplier"]))
            defense_mods = [dm.to_4096(float(r["multiplier"])) for r in (defender_stat, defender_item_stat)
                            if float(r["multiplier"]) != 1.0]
            if defender.ability == "Grass Pelt" and terrain_id == "grassy" and defender_on_ground:
                defense_mods.append(6144)
            defense = dm.apply_chain(defense, defense_mods + staged["defense"], "defense")
            hit_bp = dm.apply_chain(hit_power, staged["base_power"], "base_power")
            return dm.base_damage(hit_bp, attack, defense)

        later_final = staged["final"]
        if len(multi_hit["per_hit_powers"]) > 1 and current_hp >= hp and defender.ability in {"Multiscale", "Shadow Shield"}:
            after_first = self.mechanics.resolve_defender_ability_damage(
                defender.ability, move_type=move_type, flags=flags, category=str(move["category"]),
                effectiveness=effectiveness_value, defender_at_full_hp=False)
            if after_first["mods"] != ability_damage_resolution["mods"]:
                later_final = list(staged["final"])
                for stage_name, value in ability_damage_resolution["mods"]:
                    if stage_name == "final":
                        later_final.remove(value)
                for stage_name, value in after_first["mods"]:
                    if stage_name == "final":
                        later_final.append(value)

        def hit_rolls(index: int) -> tuple[int, ...]:
            hit_power = multi_hit["per_hit_powers"][index]
            factor = float(multi_hit["per_hit_damage_multipliers"][index])   # Parental Bond's second hit
            return dm.rolls(base_damage_for(hit_power, index), spread=is_spread, per_hit_factor=dm.to_4096(factor),
                            weather=weather_mod, critical=critical, stab=stab_mod, effectiveness=effectiveness_value,
                            burn=burn_penalty, final_mods=staged["final"] + berry_mods if index == 0 else later_final)

        all_hit_rolls = tuple(hit_rolls(index) for index in range(len(multi_hit["per_hit_powers"])))
        per_hit = tuple({"power": hit_power, "low": min(rolls), "high": max(rolls), "rolls": rolls}
                        for hit_power, rolls in zip(multi_hit["per_hit_powers"], all_hit_rolls))
        first_hit_rolls = all_hit_rolls[0]

        def total_for(hit_count: int, bound: str) -> int:
            return sum(int(hit[bound]) for hit in per_hit[:hit_count])

        min_hits, max_hits = int(multi_hit["min_hits"]), int(multi_hit["max_hits"])
        low, high = total_for(min_hits, "low"), total_for(max_hits, "high")
        probabilities = multi_hit["probabilities"]
        if probabilities:
            expected_low = round(sum(probability * total_for(hits, "low") for hits, probability in probabilities.items()), 4)
            expected_high = round(sum(probability * total_for(hits, "high") for hits, probability in probabilities.items()), 4)
            expected_hits = round(sum(hits * probability for hits, probability in probabilities.items()), 4)
        else:
            expected_low, expected_high, expected_hits = float(low), float(high), float(min_hits)
        applied_damage_rules = (item_resolution["applied_rules"] + ability_damage_resolution["applied_rules"] +
                                attacker_damage_resolution["applied_rules"] + ally_defense["applied_rules"]
                                + attacker_item_stat["applied_rules"] + defender_item_stat["applied_rules"])
        applied_hits = max_hits if reactive_rule else 0
        defender_defense_stage_after = physical_defense_stage
        defender_attack_stage_after = context.defender_attack_stage
        defender_speed_stage_after = context.defender_speed_stage
        if reactive_rule == "Stamina":
            defender_defense_stage_after = min(6, physical_defense_stage + applied_hits)
        elif reactive_rule == "Weak Armor":
            defender_defense_stage_after = max(-6, physical_defense_stage - applied_hits)
            defender_speed_stage_after = min(6, context.defender_speed_stage + 2 * applied_hits)
        defender_attack_stage_after = max(
            -6,
            min(6, defender_attack_stage_after + int(ability_damage_resolution["on_hit_stage_changes"].get("atk", 0))),
        )
        would_ohko, would_possible_ohko = low >= hp, high >= hp
        survives_with = None
        if min_hits == max_hits == 1 and current_hp >= hp and would_possible_ohko:
            if mechanic_id(defender.item or "") == "focussash":
                survives_with = "Focus Sash"
            elif mechanic_id(defender.ability) == "sturdy":
                survives_with = "Sturdy"
        accuracy_exact = self.mechanics.exact_accuracy(
            move_name, attacker.ability, defender.ability, attacker_weather,
            context.attacker_accuracy_stage, context.defender_evasion_stage,
        )
        accuracy = float(accuracy_exact)
        # Exact outcome: each hit is critical with its own chance; the move hits with ``accuracy``.
        crit_chance = (Fraction(1) if critical else Fraction(0)
                       if not include_critical or mechanics.has_ability_rule("critical_immunity_rules", defender.ability)
                       else self.mechanics.critical_chance(move_name, attacker.ability, attacker.item,
                                                          context.attacker_critical_stage))
        crit_rolls = all_hit_rolls
        # outcome=False (bulk callers that read only rolls/low/high): skip the critical branch.
        if outcome and not critical and crit_chance and effectiveness_value > 0 and fixed is None and not charge_resolution["charging"]:
            branch = {**call_args, "critical": True, "context": context, "rain": False, "sun": False, "terrain": None,
                      "screen": False, "attacker_grounded": None, "defender_grounded": None, "distribution": False, "outcome": False}
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", DeprecationWarning)
                crit_rolls = tuple(hit["rolls"] for hit in self.damage(**branch)["per_hit"])
        hit_chance = min(Fraction(1), accuracy_exact / 100)
        hp_states: dict[tuple[int, bool], int] = {}
        weight_den = 1
        if outcome and not limitations and not charge_resolution["charging"]:
            hit_counts = {count: Fraction(p).limit_denominator(10 ** 6)
                          for count, p in (probabilities or {min_hits: 1.0}).items()}
            if (move_data_full.get("multiaccuracy") and max_hits > 1 and
                    mechanic_id(attacker.ability) != "skilllink" and mechanic_id(attacker.item or "") != "loadeddice"):
                hit_counts = {n: hit_chance ** (n - 1) * (1 - hit_chance if n < max_hits else 1)
                              for n in range(1, max_hits + 1)}
            if fixed is None:
                hit_dists = [dist.hit_weights(normal, crit, crit_chance) for normal, crit in zip(all_hit_rolls, crit_rolls)]
            else:
                value = int(fixed["damage"]) if effectiveness_value > 0 else 0
                hit_dists, hit_counts = [(1, {value: 1})], {1: Fraction(1)}
            sash = mechanic_id(defender.item or "") == "focussash"
            sturdy = mechanic_id(defender.ability) == "sturdy" and not mold_breaker
            berry = mechanics.healing_berry_rule(defender.item)
            healing = (Fraction(str(berry["hp_threshold"])), Fraction(str(berry["heal_fraction"]))) if berry else None
            resist_berry = bool(item_resolution["applied_rules"])
            if sash or sturdy or resist_berry or healing:
                weight_den, hp_states = dist.hp_with_consumables(
                    hit_dists, hit_counts, current_hp, hp, sash=sash, sturdy=sturdy,
                    berry=resist_berry, healing=healing)
            else:
                weight_den, damage_dist = dist.total_damage(hit_dists, hit_counts, current_hp)
                hp_states = {(current_hp - amount, False): weight for amount, weight in damage_dist.items()}
        elif charge_resolution["charging"] and outcome and not limitations:
            hp_states = {(current_hp, False): 1}
        ko_exact = (hit_chance * Fraction(sum(w for (left, _), w in hp_states.items() if left == 0), weight_den)
                    if outcome and not limitations else None)
        ko_probability = round(float(ko_exact), 6) if ko_exact is not None else None
        if fixed is not None:   # the formula does not apply; only type immunity does
            value = min(current_hp, int(fixed["damage"])) if effectiveness_value > 0 else 0
            per_hit = ({"power": 0, "low": value, "high": value},)
            low = high = value
            first_hit_rolls = (value,) * 16
            min_hits = max_hits = 1
            expected_low = expected_high = float(value)
            would_ohko = would_possible_ohko = value >= hp
        power = move_power
        effective_power = math.floor(power * spread_multiplier * terrain_boost)
        result = {"low": low, "high": high, "pct_low": 100 * low / hp, "pct_high": 100 * high / hp,
                 "limitations": limitations,
                "effectiveness": effectiveness_value, "hp": hp,
                "ohko": would_ohko and survives_with is None,
                "possible_ohko": would_possible_ohko and survives_with is None,
                "would_ohko": would_ohko, "would_possible_ohko": would_possible_ohko,
                "survives_with": survives_with,
                "move_type": move_type, "power": power, "effective_power": effective_power,
                "power_rules": (((f"base_power_multiplier:{base_power_multiplier:g}",)
                                 if base_power_multiplier != 1.0 else ())
                                + ((variable["rule"],) if variable["rule"] else ())),
                "fixed_damage_rule": fixed["rule"] if fixed else None,
                "target": target, "spread": is_spread, "targets_alive": targets_alive,
                "terrain_move_rules": terrain_move["applied_rules"],
                "field_damage_rules": field_damage_rules,
                "support_damage_rules": ("helping_hand",) if helping_hand else (),
                "attacker_grounded": attacker_on_ground, "defender_grounded": defender_on_ground,
                "accuracy": accuracy, "ko_probability": ko_probability, "ko_probability_exact": str(ko_exact) if ko_exact is not None else None,
                "critical_chance": str(crit_chance),
                "analysis": {"regulation_id": self.regulation.regulation_id, "horizon": "hit",
                             "context": {"weather": context.weather, "terrain": context.terrain},
                             "method": "convolution" if max_hits > 1 else "exact_enumeration",
                             "assumptions": ["Field, stats, stages and items as declared"],
                             "mechanics": ["random_roll", "critical", "hit_count", "accuracy"],
                             "sources": {"critical_rate": mechanics._rules["critical_rate_rules"]["source"]},
                             "exactness": "UNSUPPORTED" if limitations else "EXACT",
                             "unsupported": list(limitations)},
                "ability_rules": (resolution["applied_rules"] + aura["applied_rules"]
                                  + stat_resolution["applied_rules"] + volatile_stat["applied_rules"]
                                  + (("Mold Breaker",) if mold_breaker else ()) + immunity_rules),
                "offensive_stat": attack_stat, "offensive_stat_rule": offensive_stat_resolution["rule"],
                "attacker_offensive_stage": attack_stage,
                "attacker_stage_changes": actual_stage_changes,
                "self_boost_rules": (self_boost_resolution["applied_rules"] +
                                     ((move_name,) if charge_resolution["boost"] else ())),
                "charging": charge_resolution["charging"], "charge_state": charge_state,
                "charge_boost": {stat: actual_stage_changes.get(stat, 0)
                                 for stat in charge_resolution["boost"]},
                "charge_rules": tuple(charge_trace),
                "consumed_item": charge_resolution["consumed_item"],
                "attacker_ability": attacker.ability, "defender_ability": defender.ability,
                "ability_source": "unspecified" if attacker.ability is None else "known",
                "defender_ability_source": "unspecified" if defender.ability is None else "known",
                "context": context,
                "attacker_weather": attacker_weather,
                "weather_rules": (suppression_rules + weather_resolution["applied_rules"] +
                                  charge_resolution["weather_rules"] + weather_defense["applied_rules"]),
                "item_damage_rules": item_resolution["applied_rules"],
                "defender_ability_rules": ability_damage_resolution["applied_rules"],
                "defender_on_damage_stage_changes": ability_damage_resolution["on_damage_stage_changes"],
                "status_damage_rules": status_damage_rules,
                "applied_damage_rules": applied_damage_rules,
                "attacker_consumed_on_hit": mechanics.attacker_item_consumed_on_hit(
                    attacker_damage_resolution["applied_rules"]),
                "weight_power_rule": weight_resolution["rule"],
                "min_hits": min_hits, "max_hits": max_hits, "per_hit": per_hit, "rolls": first_hit_rolls,
                "hit_count_rule": multi_hit["hit_count_rule"],
                "per_hit_state_rules": (reactive_rule,) if reactive_rule else (),
                "defender_defense_stage_after": defender_defense_stage_after,
                "defender_special_defense_stage_after": special_defense_stage,
                "defender_attack_stage_after": defender_attack_stage_after,
                "defender_special_attack_stage_after": max(-6, min(6, context.defender_special_attack_stage + int(
                    ability_damage_resolution["on_hit_stage_changes"].get("spa", 0)))),
                "defender_speed_stage_after": defender_speed_stage_after,
                "damage_per_hit": {"low": per_hit[0]["low"], "high": per_hit[0]["high"]},
                "expected_hits": expected_hits, "expected_low": expected_low, "expected_high": expected_high}
        if distribution and not limitations:
            by_item: dict[tuple[int, bool], Fraction] = defaultdict(Fraction)
            for state, weight in hp_states.items():
                by_item[state] += hit_chance * Fraction(weight, weight_den)
            by_item[current_hp, False] += 1 - hit_chance
            hp_after: dict[int, Fraction] = defaultdict(Fraction)
            for (left, _), probability in by_item.items():
                hp_after[left] += probability
            result["hp_after"] = {left: str(p) for left, p in sorted(hp_after.items()) if p}
            result["hp_item_after"] = [[left, consumed, str(p)] for (left, consumed), p in sorted(by_item.items()) if p]
        if charge_resolution["charging"]:
            result.update(low=0, high=0, pct_low=0.0, pct_high=0.0,
                          ohko=False, possible_ohko=False, would_ohko=False,
                          would_possible_ohko=False, ko_probability=ko_probability, ko_probability_exact=str(ko_exact) if ko_exact is not None else None,
                          survives_with=None, min_hits=0, max_hits=0, per_hit=(),
                          expected_hits=0.0, expected_low=0.0, expected_high=0.0, rolls=(),
                          damage_per_hit={"low": 0, "high": 0},
                          ability_rules=(), terrain_move_rules=(), field_damage_rules=(),
                          support_damage_rules=(), item_damage_rules=(),
                          defender_ability_rules=(), applied_damage_rules=(),
                          status_damage_rules=(), per_hit_state_rules=(),
                          weather_rules=(suppression_rules + weather_resolution["applied_rules"] +
                                         charge_resolution["weather_rules"]),
                          defender_attack_stage_after=context.defender_attack_stage,
                          defender_defense_stage_after=context.defender_defense_stage,
                          defender_special_defense_stage_after=context.defender_special_defense_stage,
                          defender_speed_stage_after=context.defender_speed_stage)
        return result
