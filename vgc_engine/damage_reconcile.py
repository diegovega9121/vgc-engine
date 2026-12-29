"""Reconcile observed hits (``damage_observation``) with ``BattleEngine.damage()``.

Everything here *consumes* the engine; no damage modifier is re-implemented:

* ``calc_hit``       - engine call with the exact public context of one hit.
* ``classify``       - compare the engine range with the observed damage.
* ``deduce_defender`` / ``deduce_attacker`` - enumerate the legal rival spreads (66 SP, 32 per
  stat, nature) compatible with a set of hits.

Rival HP is a percentage: ``reading_interval`` turns each integer reading into the interval of
true HP fractions it can come from (docs/DAMAGE_AUDIT.md).
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from itertools import product
import math
from typing import Callable, Iterable

from .battle import BattleEngine, Pokemon, TYPE_ITEMS, calculate_stat
from .builds import NATURES, STAT_POINT_BUDGET, STAT_POINT_CAP, TYPES, nature_modifiers
from .context import BattleContext, STATUSES
from .damage_observation import HitObservation, MatchObservation
from .mechanics import mechanic_id

EXACT_TOLERANCE_HP = 1          # engine multiplies floats; Showdown rounds every modifier (4096 chain)
ROUNDING_METHODS = ("any", "showdown")
OFFENSIVE_ITEMS = ("Life Orb", "Expert Belt", "Muscle Band", "Wise Glasses")
MODS = (0.9, 1.0, 1.1)
SP_RANGE = range(STAT_POINT_CAP + 1)


class EngineGap(Exception):
    """The engine has no rule (or no data) for this hit; it is flagged, never estimated."""


# ----------------------------------------------------------------------------- rounding
def reading_interval(percent: int, method: str = "any") -> tuple[float, float]:
    """Interval of true HP fractions that can display as ``percent`` (0-100).

    ``any`` (default) assumes no rounding method: the union of floor, nearest and ceil, i.e.
    ``[(p-1)/100, (p+1)/100]`` (``[0.995, 1]`` for 100; exactly 0 for a faint).
    ``showdown`` is the verified Showdown rule (sim/pokemon.ts ``getHealth``): ``ceil(100*r)``,
    shown as 99 while r < 1, so ``((p-1)/100, p/100]`` (``(0.98, 1)`` for 99, exactly 1 for 100).
    """
    if method not in ROUNDING_METHODS:
        raise ValueError(f"unknown rounding method {method!r}; expected one of {ROUNDING_METHODS}")
    if percent <= 0:
        return 0.0, 0.0
    if method == "showdown":
        if percent >= 100:
            return 1.0, 1.0
        return (percent - 1) / 100, (1.0 if percent == 99 else percent / 100)
    if percent >= 100:
        return 0.995, 1.0
    return max(0.0, (percent - 1) / 100), min(1.0, (percent + 1) / 100)


@dataclass(frozen=True)
class Observed:
    unit: str                 # "hp" (exact) or "fraction" of the target's max HP
    lo: float
    hi: float                 # math.inf when only a lower bound is known
    lower_bound: bool

    def to_dict(self) -> dict:
        return {"unit": self.unit, "lo": round(self.lo, 4), "hi": None if math.isinf(self.hi) else round(self.hi, 4),
                "lower_bound": self.lower_bound}


def observed_damage(hit: HitObservation, method: str = "any") -> Observed:
    before, after = hit.hp_before, hit.hp_after
    bounded = hit.lower_bound_only
    faint = hit.lower_bound_reason == "faint"
    if before["exact"] and after["exact"]:
        lo = float(before["cur"] if faint else before["cur"] - after["cur"])
        return Observed("hp", lo, math.inf if bounded else lo, bounded)
    blo, bhi = reading_interval(before["cur"], method)
    alo, ahi = reading_interval(after["cur"], method)
    if faint:
        return Observed("fraction", blo, math.inf, True)
    lo, hi = max(0.0, blo - ahi), max(0.0, bhi - alo)
    return Observed("fraction", lo, math.inf if bounded else hi, bounded)


def classify(observed: Observed, low: int, high: int, hp_stat: int,
             tolerance: int = EXACT_TOLERANCE_HP) -> tuple[str, float]:
    """(status, signed gap in points of the target's max HP): >0 observed above the engine, <0 below."""
    scale = 1.0 if observed.unit == "hp" else float(hp_stat)
    to_pp = 100 / hp_stat if observed.unit == "hp" else 100.0
    engine_lo, engine_hi = (low - tolerance) / scale, (high + tolerance) / scale
    if observed.lo > engine_hi:
        return "above", (observed.lo - engine_hi) * to_pp
    if observed.hi < engine_lo:
        return "below", (observed.hi - engine_lo) * to_pp
    return ("lower_bound_only" if observed.lower_bound else "within"), 0.0


# ----------------------------------------------------------------------------- engine call
@dataclass(frozen=True)
class OwnSet:
    species: str
    item: str | None
    ability: str | None
    nature: str | None
    stat_points: dict
    mega_stone: bool = False
    moves: tuple = ()


def _stage(boosts: dict, stat: str) -> int:
    return max(-6, min(6, int(boosts.get(stat, 0))))


def hit_context(hit: HitObservation, category: str, *, critical: bool | None = None) -> BattleContext:
    crit = hit.critical if critical is None else critical
    conditions = set(hit.field_state["target_side_conditions"])
    screen = not crit and ("Aurora Veil" in conditions or (category == "Physical" and "Reflect" in conditions)
                           or (category == "Special" and "Light Screen" in conditions))
    names = (("attack", "atk"), ("defense", "def"), ("special_attack", "spa"), ("special_defense", "spd"),
             ("speed", "spe"))
    attacker = {f"attacker_{name}_stage": _stage(hit.attacker_boosts, key) for name, key in names}
    defender = {f"defender_{name}_stage": _stage(hit.defender_boosts, key) for name, key in names}
    if crit:    # a critical hit ignores the attacker's drops (the engine handles the defender's boosts)
        attacker = {key: max(0, value) for key, value in attacker.items()}
    status = lambda value: value if value in STATUSES else None
    tera = lambda actor: actor["tera_type"] if actor["tera"] and actor["tera_type"] in TYPES else None
    return BattleContext(
        weather=hit.field_state["weather"], terrain=hit.field_state["terrain"], defender_screen=screen,
        attacker_status=status(hit.attacker_status), defender_status=status(hit.defender_status),
        attacker_tera_type=tera(hit.actor), defender_tera_type=tera(hit.target),
        field_abilities=tuple(hit.field_state.get("field_abilities", ())), **attacker, **defender)


def _context(hit: HitObservation, category: str, crit: bool) -> BattleContext:
    if crit not in hit._contexts:
        hit._contexts[crit] = hit_context(hit, category, critical=crit)
    return hit._contexts[crit]


def calc_hit(engine: BattleEngine, hit: HitObservation, attacker: Pokemon, defender: Pokemon, *,
             helping_hand: bool | None = None, critical: bool | None = None) -> dict:
    """Engine range for one hit in HP units, honouring its observed hit count. Raises EngineGap."""
    try:
        category = str(engine.mechanics.move(hit.move)["category"])
        crit = hit.critical if critical is None else critical
        # A logged typechange (Protean, Libero...) replaces the form's types for STAB and matchups.
        if hit.actor.get("types") is not None:
            attacker = replace(attacker, types=tuple(hit.actor["types"]))
        if hit.target.get("types") is not None:
            defender = replace(defender, types=tuple(hit.target["types"]))
        hp = defender.stat("hp")
        full = (hit.hp_before["cur"] >= hit.hp_before["max"]) if hit.hp_before["exact"] \
            else hit.hp_before["cur"] >= 100
        call = lambda target_hp, user_hp: engine.damage(
            attacker, defender, hit.move, spread=hit.spread if hit.spread_forced else None,
            targets_alive=max(1, hit.targets_at_use),
            helping_hand=hit.helping_hand if helping_hand is None else helping_hand, critical=crit,
            defender_current_hp=target_hp, attacker_current_hp=user_hp,
            context=_context(hit, category, crit), charge_state=hit.charge_state,
            allies_fainted=hit.allies_fainted, times_hit=hit.times_hit,
            stats_lowered_this_turn=hit.stats_lowered_this_turn, last_move_failed=hit.last_move_failed, outcome=False)
        if engine.mechanics.uses_current_hp(hit.move):
            # Super Fang, Endeavor, Hard Press: bound the damage with the HP each % reading allows.
            target_lo, target_hi = hp_bounds(hit.hp_before, hp)
            user_lo, user_hi = (None, None)
            if hit.actor_hp:   # a rival's HP stat is not enumerated: span every legal one (0..32 SP)
                base_hp = engine.pokemon[attacker.name]["base"]["hp"] if attacker.name in engine.pokemon else None
                exact = hit.actor_hp.get("exact") or base_hp is None
                user_lo = hp_bounds(hit.actor_hp, attacker.stat("hp") if exact else base_hp + 75)[0]
                user_hi = hp_bounds(hit.actor_hp, attacker.stat("hp") if exact else base_hp + 75 + STAT_POINT_CAP)[1]
            lowest, highest = call(target_lo, user_hi), call(target_hi, user_lo)
            result = {**highest, "per_hit": tuple(
                {"low": min(a["low"], b["low"]), "high": max(a["high"], b["high"])}
                for a, b in zip(lowest["per_hit"], highest["per_hit"]))}
        else:
            result = call(None if full else max(1, hp - 1), None)
    except (ValueError, KeyError) as error:
        raise EngineGap(str(error)) from error
    if result["charging"]:
        raise EngineGap(f"{hit.move} would still be charging under the engine's weather/item rules")
    if result["power"] <= 0 and result["weight_power_rule"] is None and not result["fixed_damage_rule"]:
        raise EngineGap(f"{hit.move} has no power rule in the engine (variable or fixed damage)")
    per_hit = result["per_hit"]
    count = min(max(hit.hit_count, 1), len(per_hit))
    return {"low": sum(h["low"] for h in per_hit[:count]), "high": sum(h["high"] for h in per_hit[:count]),
            "rolls": per_hit[0].get("rolls") if count == 1 else None,
            "hp": hp, "offensive_stat": result["offensive_stat"], "move_type": result["move_type"],
            "rules": sorted(result["applied_damage_rules"])}


def roll_member(observed: Observed, call: dict) -> bool | None:
    """Whether an exact observed damage is one of the engine's 16 rolls (None when that cannot be decided)."""
    if observed.unit != "hp" or observed.lower_bound or not call.get("rolls"):
        return None
    return int(observed.lo) in call["rolls"]


def hp_bounds(reading: dict, max_hp: int) -> tuple[int, int]:
    """Current HP compatible with a reading: exact, or a Showdown percentage (ceil, 99 below full)."""
    cur = int(reading["cur"])
    if reading.get("exact") or cur <= 0:
        return max(1, cur), max(1, cur)
    if cur >= 100:
        return max_hp, max_hp
    return max(1, (cur - 1) * max_hp // 100 + 1), max(1, cur * max_hp // 100)


def pct_range(call: dict) -> list[float]:
    return [round(100 * call["low"] / call["hp"], 2), round(100 * call["high"] / call["hp"], 2)]


def own_pokemon(engine: BattleEngine, own: OwnSet, hit: HitObservation, role: str) -> Pokemon:
    """The player's set as it stood at this hit (Mega form, Trace copy, consumed item)."""
    ident, item_info, ability_info = ((hit.actor, hit.attacker_item, hit.attacker_ability) if role == "attacker"
                                      else (hit.target, hit.defender_item, hit.defender_ability))
    gone = item_info.get("source") == "consumed_before"
    # The log outranks the paste: an item revealed for this Pokemon (e.g. a Colbur Berry eaten on this hit)
    # is the one it held. Mega Stones stay as pasted (the Mega form already reflects them).
    revealed = item_info.get("value")
    item = None if gone else revealed if revealed and not ident["mega"] else own.item
    try:
        mon = engine.create_pokemon(own.species, stat_points=own.stat_points,
                                    nature=nature_modifiers(own.nature),
                                    item=item, ability=own.ability)
        if ident["mega"]:
            mon = engine.mega_evolve(mon)
    except ValueError as error:
        raise EngineGap(f"own set for {own.species}: {error}") from error
    if not ident["mega"] and ability_info.get("source") == "trace" and ability_info.get("value"):
        mon = replace(mon, ability=ability_info["value"])
    return mon


def own_set_mismatch(own: OwnSet, hit: HitObservation, role: str) -> str | None:
    """Evidence in the log that the paste does not describe this mon (different revealed item)."""
    info = hit.attacker_item if role == "attacker" else hit.defender_item
    if info.get("value") and own.item and mechanic_id(info["value"]) != mechanic_id(own.item):
        return f"{own.species}: paste holds {own.item} but the log reveals {info['value']}"
    return None


# ----------------------------------------------------------------------------- rival model
def ability_choices(engine: BattleEngine, species: str, revealed: Iterable[str | None]) -> list[str | None]:
    known = [value for value in revealed if value]
    if known:
        return [known[-1]]
    data = engine.pokemon.get(species)
    return list(data["abilities"]) if data else [None]


def rival_probe(engine: BattleEngine, species: str, item: str | None, ability: str | None,
                points: dict | None = None, nature: dict | None = None) -> Pokemon:
    try:
        return engine.create_pokemon(species, stat_points=points, nature=nature, item=item, ability=ability)
    except ValueError:
        pass
    # An Ability outside the form's list (Skill Swap, Trace, Doodle) must not drop a legal item, and an
    # item outside the catalog must not drop the Ability: retry without the failing part only.
    error = None
    for held in (item, None):
        try:
            mon = engine.create_pokemon(species, stat_points=points, nature=nature, item=held)
            break
        except ValueError as failure:
            error = failure
    else:
        raise EngineGap(str(error)) from error
    return replace(mon, ability=ability) if ability else mon


def nature_classes(stats: tuple[str, ...]) -> dict[tuple, list[str]]:
    """Natures grouped by their effect on ``stats``; the rest of the stats do not matter."""
    classes: dict[tuple, list[str]] = {}
    for name in sorted(NATURES):
        mods = nature_modifiers(name)
        classes.setdefault(tuple(mods.get(stat, 1.0) for stat in stats), []).append(name)
    return classes


def defense_stat(engine: BattleEngine, move: str) -> str:
    return "def" if engine.mechanics.move(move)["category"] == "Physical" else "spd"


@dataclass
class Aggregate:
    """Compressed set of compatible spreads (can stand for hundreds of thousands of solutions)."""
    count: int = 0
    sp_min: dict = field(default_factory=dict)
    sp_max: dict = field(default_factory=dict)
    natures: dict = field(default_factory=dict)        # mods tuple -> nature names
    abilities: set = field(default_factory=set)
    items: set = field(default_factory=set)
    volume: dict = field(default_factory=dict)
    nearest: list = field(default_factory=list)
    exemplars: dict = field(default_factory=dict)

    def add(self, variant: tuple, key: tuple, names: list, points: dict, volume: dict,
            known: dict | None, keep: int = 5) -> None:
        self.count += 1
        for stat, value in points.items():
            if value < self.sp_min.get(stat, 99):
                self.sp_min[stat] = value
            if value > self.sp_max.get(stat, -1):
                self.sp_max[stat] = value
        self.natures[key] = names
        self.abilities.add(variant[0])
        self.items.add(variant[1])
        solution = None
        for stat, value in volume.items():
            low, high = self.volume.get(stat, (value, value))
            if value <= low:
                solution = solution or {"sp": dict(points), "mods": key, "ability": variant[0], "item": variant[1]}
                self.exemplars[f"min_{stat}"] = solution
            if value >= high:
                solution = solution or {"sp": dict(points), "mods": key, "ability": variant[0], "item": variant[1]}
                self.exemplars[f"max_{stat}"] = solution
            self.volume[stat] = (min(low, value), max(high, value))
        if known:
            distance = _distance(points, names, known)
            if len(self.nearest) < keep or distance < self.nearest[-1][0]:
                self.nearest.append((distance, sorted(points.items()),
                                     {"sp": dict(points), "mods": key, "ability": variant[0], "item": variant[1]}))
                self.nearest.sort(key=lambda row: (row[0], row[1]))
                del self.nearest[keep:]

    def summary(self, stats: tuple[str, ...], names: dict[tuple, list[str]]) -> dict:
        public = lambda s: {k: v for k, v in s.items() if k != "mods"} | {
            "nature_effect": {stat: mod for stat, mod in zip(stats, s["mods"]) if mod != 1.0} or "neutral",
            "natures": names.get(s["mods"], [])}
        return {"solutions": self.count,
                "sp_ranges": {stat: [self.sp_min[stat], self.sp_max[stat]] for stat in self.sp_min},
                "nature_effects": [{stat: mod for stat, mod in zip(stats, key) if mod != 1.0} or "neutral"
                                   for key in sorted(self.natures)],
                "abilities": sorted(a for a in self.abilities if a), "items": sorted(i for i in self.items if i),
                "volume_index": {stat: {"min": low, "max": high} for stat, (low, high) in sorted(self.volume.items())},
                "exemplars": {key: public(value) for key, value in sorted(self.exemplars.items())},
                "nearest_known": [{"distance": row[0], **public(row[2])} for row in self.nearest]}


@dataclass
class Case:
    """One hit against a rival: the *known* side is already built, the rival side is enumerated."""
    hit: HitObservation
    known: Pokemon
    observed: Observed


class _Model:
    """Engine access for one rival species and role (defender: enumerate bulk; attacker: offence)."""

    def __init__(self, engine: BattleEngine, species: str, role: str, cases: list[Case]) -> None:
        self.engine, self.species, self.role, self.cases = engine, species, role, cases
        self.base = engine.pokemon[species]["base"]
        self.memo: dict = {}
        self.gaps: set[str] = set()
        self.stat_of: dict[int, str] = {}
        self.usable: list[Case] = []
        for case in cases:
            try:
                self.stat_of[case.hit.index] = self._stat(case)
                self.usable.append(case)
            except EngineGap as gap:
                self.gaps.add(str(gap))
        self.stats = tuple(sorted(set(self.stat_of.values())))
        revealed = [(c.hit.defender_ability if role == "defender" else c.hit.attacker_ability).get("value")
                    for c in self.usable]
        self.abilities = ability_choices(engine, species, revealed)
        self.items = self._items() if role == "attacker" else [None]
        self.collapsed = False

    def _info(self, case: Case) -> tuple[dict, dict]:
        hit = case.hit
        return ((hit.defender_item, hit.defender_ability) if self.role == "defender"
                else (hit.attacker_item, hit.attacker_ability))

    def _item(self, case: Case, variant_item: str | None) -> str | None:
        info = self._info(case)[0]
        return info["value"] if info.get("value") else (None if info.get("source") == "consumed_before"
                                                        else variant_item)

    def _stat(self, case: Case) -> str:
        if self.role == "defender":
            return defense_stat(self.engine, case.hit.move)
        ability = ability_choices(self.engine, self.species, [self._info(case)[1].get("value")])[0]
        probe = rival_probe(self.engine, self.species, self._item(case, None), ability)
        return calc_hit(self.engine, case.hit, probe, case.known)["offensive_stat"]

    def _items(self) -> list[str | None]:
        if all(self._info(c)[0].get("value") or self._info(c)[0].get("source") == "consumed_before"
               for c in self.usable):
            return [None]
        types = {self._move_type(c) for c in self.usable}
        return item_choices(self.engine, types)

    def _move_type(self, case: Case) -> str:
        return str(self.engine.mechanics.move(case.hit.move)["type"])

    def call(self, case: Case, ability: str | None, item: str | None, stat: str, sp: int, mod: float) -> dict:
        """Engine range with the rival stat ``stat`` at (sp, mod); memoised by the resulting stat value."""
        value = calculate_stat(self.base[stat], sp, stat, mod)
        key = (case.hit.index, ability, item, stat, value)
        if key not in self.memo:
            try:
                rival = rival_probe(self.engine, self.species, self._item(case, item) if self.role == "attacker"
                                    else self._info(case)[0].get("value"), ability, {stat: sp}, {stat: mod})
                self.memo[key] = (calc_hit(self.engine, case.hit, case.known, rival) if self.role == "defender"
                                  else calc_hit(self.engine, case.hit, rival, case.known))
            except EngineGap as gap:
                self.gaps.add(str(gap))
                self.memo[key] = {"gap": str(gap)}
        return self.memo[key]

    def variants(self) -> list[tuple]:
        """(ability, item) variants; abilities that never change any range are collapsed to one."""
        abilities = self.abilities
        if len(abilities) > 1:
            def signature(ability: str | None) -> tuple:
                rows = []
                for case in self.usable:
                    stat = self.stat_of[case.hit.index]
                    for sp, mod in ((0, 0.9), (STAT_POINT_CAP, 1.1)):
                        call = self.call(case, ability, None, stat, sp, mod)
                        rows.append((call.get("low"), call.get("high")))
                return tuple(rows)
            if len({signature(a) for a in abilities}) == 1:
                abilities = abilities[:1]
        self.collapsed = len(abilities) < len(self.abilities)
        return [(a, i) for a in abilities for i in self.items]


def _union_gap(model: _Model, case: Case) -> tuple[float, dict] | None:
    """Smallest gap between the observation and the union of all legal rival ranges (corner method).

    Damage is monotonic in the rival stat and in HP, so the extremes of the legal space bound the
    union: ``within`` when the observation touches [lowest, highest] engine damage.
    """
    stat = model.stat_of[case.hit.index]
    obs = case.observed
    corners = []
    for ability, item in model.variants():
        for sp, mod in ((0, 0.9), (STAT_POINT_CAP, 1.1)):
            call = model.call(case, ability, item, stat, sp, mod)
            if "gap" in call:
                continue
            hp_options = ((model.base["hp"] + 75, model.base["hp"] + 75 + STAT_POINT_CAP)
                          if model.role == "defender" else (call["hp"],))
            for hp_stat in hp_options:
                scale = 1.0 if obs.unit == "hp" else float(hp_stat)
                corners.append(((call["low"] - EXACT_TOLERANCE_HP) / scale, (call["high"] + EXACT_TOLERANCE_HP) / scale,
                                hp_stat, ability, item, sp, mod))
    if not corners:
        return None
    lowest = min(corners, key=lambda row: row[0])
    highest = max(corners, key=lambda row: row[1])
    to_pp = (100 / lowest[2]) if obs.unit == "hp" else 100.0
    if obs.lo > highest[1]:
        return (obs.lo - highest[1]) * to_pp, _corner_config(model, highest)
    if obs.hi < lowest[0]:
        return (obs.hi - lowest[0]) * to_pp, _corner_config(model, lowest)
    return 0.0, _corner_config(model, highest)


def _corner_config(model: _Model, corner: tuple) -> dict:
    _, _, hp_stat, ability, item, sp, mod = corner
    stat = model.stats[0]
    points = {stat: sp}
    if model.role == "defender":
        points["hp"] = hp_stat - model.base["hp"] - 75
    return {"sp": points, "mods": {stat: mod}, "ability": ability, "item": item}


def _distance(sp: dict, names: list[str], known: dict | None) -> float | None:
    if not known:
        return None
    wanted = known.get("stat_points") or {}
    return sum(abs(sp.get(stat, 0) - wanted.get(stat, 0)) for stat in sp) + (
        0 if not known.get("nature") or known["nature"] in names else 8)


def _enumerate(model: _Model, known: dict | None, want_best: bool) -> tuple[Aggregate, dict | None]:
    """Every legal (SP, nature, Ability, item) combination compatible with all usable cases.

    Per case the engine is asked once per distinct stat value; the gap against the observation is
    then tabulated by (HP stat, stat value), so the combination loop is only dictionary lookups.
    """
    stats, defender = model.stats, model.role == "defender"
    classes = nature_classes(stats)
    table = {stat: {mod: [calculate_stat(model.base[stat], sp, stat, mod) for sp in SP_RANGE] for mod in MODS}
             for stat in stats}
    hp_options = [(sp, model.base["hp"] + 75 + sp) for sp in SP_RANGE] if defender else [(0, 0)]
    index = {stat: i for i, stat in enumerate(stats)}
    agg, best = Aggregate(), None
    for variant in model.variants():
        gaps: dict[int, dict] = {}
        for case in model.usable:
            stat = model.stat_of[case.hit.index]
            grid: dict = {}
            representative: dict[int, tuple] = {}
            for mod in MODS:
                for sp, value in enumerate(table[stat][mod]):
                    representative.setdefault(value, (mod, sp))
            for value, (mod, sp) in representative.items():
                call = model.call(case, variant[0], variant[1], stat, sp, mod)
                for _, hp_stat in hp_options:
                    grid[(hp_stat, value)] = (math.inf if "gap" in call else
                                              classify(case.observed, call["low"], call["high"],
                                                       hp_stat if defender else call["hp"]))
            gaps[case.hit.index] = grid
        case_rows = [(gaps[c.hit.index], index[model.stat_of[c.hit.index]], model.stat_of[c.hit.index])
                     for c in model.usable]
        for key, names in classes.items():
            rows = {stat: table[stat][key[index[stat]]] for stat in stats}
            for hp_points, hp_stat in hp_options:
                for combo in product(SP_RANGE, repeat=len(stats)):
                    if hp_points + sum(combo) > STAT_POINT_BUDGET:
                        continue
                    worst, worst_status = 0.0, "within"
                    for grid, position, stat in case_rows:
                        result = grid[(hp_stat, rows[stat][combo[position]])]
                        if result is math.inf:
                            worst = math.inf
                            break
                        status, gap = result
                        if gap:
                            if abs(gap) > abs(worst):
                                worst, worst_status = gap, status
                            if not want_best:
                                break
                    if worst == math.inf:
                        continue
                    points = {"hp": hp_points, **dict(zip(stats, combo))} if defender else dict(zip(stats, combo))
                    if worst == 0.0:
                        volume = {stat: hp_stat * rows[stat][combo[index[stat]]] for stat in stats} if defender else {}
                        agg.add(variant, key, names, points, volume, known)
                    elif want_best and (best is None or abs(worst) < abs(best["gap"])):
                        best = {"gap": worst, "status": worst_status, "sp": points, "mods": dict(zip(stats, key)),
                                "ability": variant[0], "item": variant[1], "natures": names}
    return agg, best


def _deduce(engine: BattleEngine, species: str, role: str, cases: list[Case], known: dict | None,
            want_best: bool) -> dict:
    model = _Model(engine, species, role, cases)
    if not model.usable:
        return {"role": role, "solutions": 0, "engine_gaps": sorted(model.gaps)}
    agg, best = _enumerate(model, known, want_best)
    out = {"role": role, "stats": list(model.stats), **agg.summary(model.stats, nature_classes(model.stats))}
    if model.collapsed:     # the Ability never changed any range, so every candidate is compatible
        out["abilities"] = sorted(a for a in model.abilities if a)
    if model.gaps:
        out["engine_gaps"] = sorted(model.gaps)
    if want_best:
        out["best"] = best
    return out


def deduce_defender(engine: BattleEngine, species: str, cases: list[Case], *, known: dict | None = None,
                    want_best: bool = False) -> dict:
    """Legal (HP, Def/SpD, nature, Ability) combinations compatible with every case (rival defends)."""
    return _deduce(engine, species, "defender", cases, known, want_best)


def deduce_attacker(engine: BattleEngine, species: str, cases: list[Case], *, known: dict | None = None,
                    want_best: bool = False) -> dict:
    """Legal (offensive SP, nature, item, Ability) combinations compatible with every case (rival attacks)."""
    return _deduce(engine, species, "attacker", cases, known, want_best)


def best_single(engine: BattleEngine, species: str, role: str, case: Case, *,
                check_roll: bool = False) -> dict | None:
    """Classification of one hit against *all* legal rival spreads (corner method, no enumeration)."""
    model = _Model(engine, species, role, [case])
    if not model.usable:
        return {"gaps": sorted(model.gaps)}
    result = _union_gap(model, case)
    if result is None:
        return {"gaps": sorted(model.gaps)}
    gap, config = result
    member = _rival_roll_member(model, case) if check_roll else None
    return {"gap": gap, **config, **({"roll_member": member} if check_roll else {})}


def _rival_roll_member(model: _Model, case: Case) -> bool | None:
    """Whether any candidate in the rival-stat model can produce this exact observed roll."""
    observed = case.observed
    if observed.unit != "hp" or observed.lower_bound or case.hit.hit_count != 1:
        return None
    stat = model.stat_of[case.hit.index]
    representatives = {}
    for mod in MODS:
        for sp in SP_RANGE:
            value = calculate_stat(model.base[stat], sp, stat, mod)
            representatives.setdefault(value, (sp, mod))
    any_classifiable = False
    # Begin near the middle of the continuous range so a compatible roll usually exits early.
    middle = (min(representatives) + max(representatives)) / 2
    candidates = [representatives[value] for value in sorted(representatives, key=lambda n: (abs(n - middle), n))]
    for ability, item in model.variants():
        for sp, mod in candidates:
            member = roll_member(observed, model.call(case, ability, item, stat, sp, mod))
            if member:
                return True
            any_classifiable |= member is False
    return False if any_classifiable else None


def item_choices(engine: BattleEngine, move_types: Iterable[str]) -> list[str | None]:
    """``None`` stands for any item without a damage effect; the rest are the legal offensive ones."""
    names = list(OFFENSIVE_ITEMS) + [item for item, kind in TYPE_ITEMS.items() if kind in set(move_types)]
    legal = [item for item in names if not engine.items or mechanic_id(item) in engine.items]
    return [None, *legal]


# ----------------------------------------------------------------------------- per-match driver
def _status_of(observed: Observed, gap: float, sign_status: str) -> str:
    if gap == 0:
        return "lower_bound_only" if observed.lower_bound else "within"
    return sign_status


def _hit_summary(hit: HitObservation) -> dict:
    return {"turn": hit.turn, "move": hit.move,
            "actor": {"position": hit.actor["position"], "species": hit.actor["species"], "mega": hit.actor["mega"]},
            "target": {"position": hit.target["position"], "species": hit.target["species"]},
            "hp_before": f"{hit.hp_before['cur']}/{hit.hp_before['max']}",
            "hp_after": f"{hit.hp_after['cur']}/{hit.hp_after['max']}",
            "exact_hp": hit.hp_before["exact"], "weather": hit.field_state["weather"],
            "terrain": hit.field_state["terrain"], "screens": hit.field_state["target_side_conditions"],
            "attacker_boosts": hit.attacker_boosts, "defender_boosts": hit.defender_boosts,
            "spread": hit.spread, "critical": hit.critical, "effectiveness": hit.effectiveness,
            "hit_count": hit.hit_count, "helping_hand": hit.helping_hand,
            "attacker_item": hit.attacker_item, "defender_item": hit.defender_item,
            "attacker_ability": hit.attacker_ability, "defender_ability": hit.defender_ability}


def named_result(engine: BattleEngine, hit: HitObservation, known: Pokemon, species: str, role: str,
                 spec: dict, observed: Observed) -> dict:
    """Classify one hit against a concrete rival set (e.g. the META dominant set)."""
    info = hit.defender_item if role == "defender" else hit.attacker_item
    ability_info = hit.defender_ability if role == "defender" else hit.attacker_ability
    item = info.get("value") or (None if info.get("source") == "consumed_before" else spec.get("item"))
    ability = ability_info.get("value") or spec.get("ability")
    entry = {"name": spec.get("name", "named"),
             "set": {key: spec.get(key) for key in ("nature", "stat_points", "item", "ability")}}
    try:
        rival = rival_probe(engine, species, item, ability, spec.get("stat_points"),
                            nature_modifiers(spec.get("nature")))
        call = (calc_hit(engine, hit, known, rival) if role == "defender"
                else calc_hit(engine, hit, rival, known))
    except (EngineGap, ValueError) as error:
        return {**entry, "status": "engine_gap", "message": str(error)}
    status, gap = classify(observed, call["low"], call["high"], call["hp"])
    return {**entry, "status": status, "diff_pp": round(gap, 2), "range_pct": pct_range(call),
            "roll_member": roll_member(observed, call)}


def _explain(engine: BattleEngine, hit: HitObservation, case: Case, species: str, role: str, best: dict,
             observed: Observed, own_uncertain: list[str]) -> list[dict]:
    """Verifiable alternatives for a hit that sits above every legal rival spread."""
    points = {stat: best["sp"].get(stat, 0) for stat in ("hp", "atk", "def", "spa", "spd", "spe")}
    mods = dict(best["mods"])
    ability = best["ability"]
    info = hit.attacker_item if role == "attacker" else hit.defender_item
    item = info.get("value") or best.get("item")

    def rerun(known: Pokemon | None = None, **toggles) -> bool:
        try:
            rival = rival_probe(engine, species, item, ability, points, mods)
            known = known or case.known
            call = (calc_hit(engine, hit, known, rival, **toggles) if role == "defender"
                    else calc_hit(engine, hit, rival, known, **toggles))
        except EngineGap:
            return False
        return classify(observed, call["low"], call["high"], call["hp"])[0] != "above"

    out = []
    if not hit.critical:
        out.append({"cause": "critical_not_recorded", "evidence": "no |-crit| in the log (should not happen)",
                    "would_explain": rerun(critical=True)})
    if not hit.helping_hand:
        out.append({"cause": "helping_hand_unrecorded", "evidence": "no Helping Hand before this move",
                    "would_explain": rerun(helping_hand=True)})
    if role == "defender":      # the player's attacker: its offensive item is the paste's, not the log's
        for item_name in OFFENSIVE_ITEMS:
            if mechanic_id(item_name) == mechanic_id(case.known.item or ""):
                continue
            out.append({"cause": f"own_attacker_holds_{item_name.replace(' ', '_').lower()}",
                        "evidence": f"paste item {case.known.item}; {item_name} would not show in the log",
                        "would_explain": rerun(known=replace(case.known, item=item_name))})
    if own_uncertain:
        out.append({"cause": "own_set_uncertain", "evidence": "; ".join(own_uncertain), "would_explain": None})
    return out


def _leave_one_out(deduce: Callable, engine: BattleEngine, species: str, cases: list[Case]) -> list[int]:
    if len(cases) < 2:
        return [c.hit.index for c in cases]
    freed = [c.hit.index for c in cases
             if deduce(engine, species, [o for o in cases if o is not c])["solutions"] > 0]
    return freed or [c.hit.index for c in cases]


def reconcile_match(engine: BattleEngine, obs: MatchObservation, own_sets: dict[str, OwnSet] | None, *,
                    method: str = "any", own_uncertain: list[str] | None = None,
                    named: dict[str, list[dict]] | None = None, known_spreads: dict[str, dict] | None = None,
                    species_filter: str | None = None) -> dict:
    """Classify every hit of one match and deduce the rival spreads per species."""
    own_sets, named, known_spreads = own_sets or {}, named or {}, known_spreads or {}
    uncertain = own_uncertain or []
    me = obs.my_side
    hits_out: list[dict] = []
    cases: dict[tuple[str, str], list[Case]] = {}
    for hit in obs.hits:
        rival_species = hit.target["species"] if hit.actor["side"] == me else hit.actor["species"]
        if species_filter and rival_species != species_filter:
            continue
        rec = {"index": hit.index, **_hit_summary(hit), "own_set_uncertain": bool(uncertain)}
        hits_out.append(rec)
        if hit.exclusion:
            rec.update(status="excluded", reason=hit.exclusion)
            continue
        if me is None or hit.actor["side"] not in {"p1", "p2"}:
            rec.update(status="excluded", reason="no_player_side")
            continue
        try:
            _reconcile_hit(engine, hit, rec, me, own_sets, method, uncertain, named, cases)
        except EngineGap as gap:
            rec.update(status="engine_gap", message=str(gap))
    return {"hits": hits_out, "species": _deduce_species(engine, cases, known_spreads),
            "ignored_damage": len(obs.ignored)}


def _reconcile_hit(engine, hit, rec, me, own_sets, method, uncertain, named, cases) -> None:
    actor_own, target_own = hit.actor["side"] == me, hit.target["side"] == me
    observed = observed_damage(hit, method)
    rec["observed"] = observed.to_dict()
    if not actor_own and not target_own:
        rec.update(status="excluded", reason="rival_vs_rival")
        return
    own_side = hit.actor if actor_own else hit.target
    own = own_sets.get(own_side["base_species"])
    if own is None:
        rec.update(status="excluded", reason="own_set_unavailable")
        return
    role_own = "attacker" if actor_own else "defender"
    mismatch = own_set_mismatch(own, hit, role_own)
    uncertain_here = [*uncertain, *([mismatch] if mismatch else [])]
    rec["own_set_uncertain"] = bool(uncertain_here)
    own_mon = own_pokemon(engine, own, hit, role_own)
    if actor_own and target_own:
        other = own_sets.get(hit.target["base_species"]) or own
        call = calc_hit(engine, hit, own_mon, own_pokemon(engine, other, hit, "defender"))
        status, gap = classify(observed, call["low"], call["high"], call["hp"])
        rec.update(status=status, diff_pp=round(gap, 2), range_pct=pct_range(call),
                   roll_member=roll_member(observed, call))
        return
    rival_ident = hit.target if actor_own else hit.actor
    if rival_ident.get("transformed_into"):
        _reconcile_transformed(engine, hit, rec, me, own_sets, own_mon, actor_own, rival_ident, observed)
        return
    rival_species = rival_ident["species"]
    if rival_species not in engine.pokemon:
        raise EngineGap(f"{rival_species} is not in the regulation roster")
    if not actor_own and hit.illusion_possible and hit.move not in engine.legal_moves(rival_species) \
            and not engine.regulation.is_move_banned(rival_species, hit.move):
        # A Zoroark in the rival's preview: a move outside the shown species' pool betrays Illusion.
        rec.update(status="excluded", reason="possible_illusion")
        return
    if rival_ident["mega"] and not rival_species.startswith("Mega "):
        raise EngineGap(f"the Mega form of {rival_species} is not in the regulation roster")
    role = "defender" if actor_own else "attacker"       # role of the rival
    case = Case(hit, own_mon, observed)
    best = best_single(engine, rival_species, role, case, check_roll=True)
    if "gap" not in best:
        raise EngineGap("; ".join(best["gaps"]) or "no legal rival spread could be evaluated")
    sign = "above" if best["gap"] > 0 else "below"
    rec.update(status=_status_of(observed, best["gap"], sign), diff_pp=round(best["gap"], 2),
               roll_member=best["roll_member"],
               rival_role=role, rival_species=rival_species,
               basis="union of all legal rival spreads (66 SP, 32 per stat, any nature)")
    rec["hypotheses"] = [named_result(engine, hit, own_mon, rival_species, role, spec, observed)
                         for spec in named.get(rival_species, [])]
    named_above = [h for h in rec["hypotheses"] if h["status"] == "above"]
    if rec["status"] == "above":
        rec["possible_causes"] = _explain(engine, hit, case, rival_species, role, best, observed, uncertain_here)
    elif rec["hypotheses"] and len(named_above) == len(rec["hypotheses"]):
        # Some legal spread fits, but every named (e.g. META) set is out: list what else could explain it.
        spec = named_above[0]["set"]
        config = {"sp": spec["stat_points"] or {}, "mods": nature_modifiers(spec["nature"]),
                  "ability": spec["ability"], "item": spec["item"]}
        rec["possible_causes"] = _explain(engine, hit, case, rival_species, role, config, observed,
                                          uncertain_here)
        rec["causes_basis"] = f"named set {named_above[0]['name']}"
    if rec["status"] in {"above", "below"}:
        suspects = _unmodeled_suspects(engine, hit, own_mon, rival_species, role)
        if suspects:
            rec["unmodeled_suspects"] = suspects
    if not uncertain_here:
        cases.setdefault((rival_species, role), []).append(case)


def _reconcile_transformed(engine, hit, rec, me, own_sets, own_mon, actor_own, rival_ident, observed) -> None:
    """A transformed rival (Transform / Imposter) copies the target's stats except HP, its types, Ability and
    moves. Copied from one of the player's own Pokemon, every stat but HP is known exactly."""
    copied = rival_ident["transformed_into"]
    if copied["side"] != me:
        raise EngineGap(f"{rival_ident['species']} transformed into a rival {copied['species']}: copied stats unknown")
    base = engine.base_form_for_mega(copied["species"]) or copied["species"]
    own = own_sets.get(base)
    if own is None or copied["species"] not in engine.pokemon:
        raise EngineGap(f"{rival_ident['species']} transformed into {copied['species']}: no own set to copy")
    try:
        copy = engine.create_pokemon(copied["species"], stat_points=own.stat_points,
                                     nature=nature_modifiers(own.nature),
                                     ability=None if copied["species"] != own.species else own.ability)
    except ValueError as error:
        raise EngineGap(f"transformed copy of {copied['species']}: {error}") from error
    item_info = hit.defender_item if actor_own else hit.attacker_item
    copy = replace(copy, item=item_info.get("value"))
    rival_hp_base = engine.pokemon[rival_ident["species"]]["base"]["hp"] if rival_ident["species"] in engine.pokemon \
        else None
    if rival_hp_base is None:
        raise EngineGap(f"{rival_ident['species']} is not in the regulation roster")
    results = []
    for hp_points in (range(STAT_POINT_CAP + 1) if actor_own else (0,)):   # the rival's own HP is unknown
        rival = replace(copy, base={**copy.base, "hp": rival_hp_base},
                        stat_points={**copy.stat_points, "hp": hp_points})
        call = calc_hit(engine, hit, own_mon, rival) if actor_own else calc_hit(engine, hit, rival, own_mon)
        status, gap = classify(observed, call["low"], call["high"], call["hp"])
        results.append((abs(gap), status, gap, call))
    _, status, gap, call = min(results, key=lambda row: row[0])
    rec.update(status=status, diff_pp=round(gap, 2), range_pct=pct_range(call),
               rival_role="defender" if actor_own else "attacker", rival_species=rival_ident["species"],
               basis=f"transformed into own {copied['species']}: exact copy except HP (any legal HP)")


def _unmodeled_suspects(engine: BattleEngine, hit: HitObservation, own_mon: Pokemon, rival_species: str,
                        role: str) -> list[str]:
    """Declared-but-unmodeled Abilities that could explain an out-of-range hit (revealed or possible)."""
    info = hit.attacker_ability if role == "attacker" else hit.defender_ability
    rival = [info["value"]] if info.get("value") else list(engine.pokemon[rival_species]["abilities"])
    attackers, defenders = (rival, [own_mon.ability]) if role == "attacker" else ([own_mon.ability], rival)
    found: list[str] = []
    for ability in attackers:
        found += engine.mechanics.unmodeled_effects(ability, None, (), None, None, hit.move, critical=hit.critical)
    for ability in defenders:
        found += engine.mechanics.unmodeled_effects(None, ability, (), None, None, hit.move, critical=hit.critical)
    return list(dict.fromkeys(found))


def _deduce_species(engine: BattleEngine, cases: dict, known_spreads: dict) -> dict:
    out = {}
    for (species, role), group in sorted(cases.items()):
        deduce = deduce_defender if role == "defender" else deduce_attacker
        result = deduce(engine, species, group, known=known_spreads.get(species))
        entry = {"role": role, "hits": [c.hit.index for c in group], "n_hits": len(group), **result}
        if result["solutions"] == 0:
            entry["status"] = "no_legal_solution"
            entry["conflicting_hits"] = _leave_one_out(deduce, engine, species, group)
            miss = deduce(engine, species, group, want_best=True).get("best")
            if miss:
                entry["nearest_miss"] = {"gap_pp": round(miss["gap"], 2), "sp": miss["sp"]}
        else:
            entry["status"] = "solutions"
        out[f"{species}|{role}"] = entry
    return out
