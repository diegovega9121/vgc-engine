"""Pure competitive team analysis shared by CLI adapters and domain callers."""
from __future__ import annotations

from collections import Counter
from dataclasses import replace
from fractions import Fraction
from itertools import product

from .calc import _after_charge, _calculation, _field_for
from ..battle import BattleEngine, TYPES, calculate_stat
from ..builds import NATURES, STAT_POINT_BUDGET, STAT_POINT_CAP, nature_modifiers, stat_point_errors
from ..context import BattleContext
from ..mechanics import mechanic_id
from ..speed import effective_speed
from ..errors import VGCError

STATS = ("hp", "atk", "def", "spa", "spd", "spe")

def _base(engine: BattleEngine, species: str) -> str:
    try:
        resolved = engine.resolve_species(species)
    except ValueError:
        return species
    return engine.base_form_for_mega(resolved) or resolved


def _mon(engine: BattleEngine, set_data: dict, *, mega: bool = True):
    mon = engine.create_pokemon(set_data["species"], stat_points=set_data["stat_points"],
                                nature=nature_modifiers(set_data["nature"]),
                                item=set_data["item"], ability=set_data["ability"])
    return engine.mega_evolve(mon) if mega and set_data["mega_stone"] else mon


def _final_stats(mon) -> dict[str, int]:
    return {stat: mon.stat(stat) for stat in STATS}


def team_stats(engine: BattleEngine, sets: list[dict]) -> dict[str, dict]:
    result = {}
    weather_abilities = engine.mechanics.speed_rules()["weather_abilities"]
    for set_data in sets:
        base = _mon(engine, set_data, mega=False)
        battle = _mon(engine, set_data)
        weather = next((kind for ability, kind in weather_abilities.items()
                        if mechanic_id(ability) == mechanic_id(battle.ability)), None)
        result[set_data["species"]] = {
            "base_form": base.name, "battle_form": battle.name,
            "base": _final_stats(base), "mega": _final_stats(battle) if battle.name != base.name else None,
            "speed": {"normal": effective_speed(battle), "tailwind": effective_speed(battle, tailwind=True),
                      "weather": {"condition": weather, "value": effective_speed(battle, weather=weather)} if weather else None,
                      "paralyzed": effective_speed(battle, paralyzed=True),
                      "seed_consumed": effective_speed(battle, item_consumed=True) if battle.ability == "Unburden" else None},
        }
    return result


def _dominant(meta: dict, species: str) -> dict | None:
    record = meta.get("metrics", {}).get("dominant_sets", {}).get(species)
    if not record:
        return None
    def first(field: str):
        values = record.get(field, [])
        return values[0]["value"] if values else None
    return {"n": record.get("n", 0), "n_with_spread": record.get("n_with_spread", 0),
            "item": first("item"), "ability": first("ability"), "nature": first("nature"),
            "stat_points": first("stat_points") or {},
            "moves": [row["value"] for row in record.get("moves", [])[:4]],
            "assumed": True, "source": "META.json metrics.dominant_sets"}


def select_threats(engine: BattleEngine, meta: dict, stats: dict, count: int,
                   source: str, window: int) -> list[dict]:
    results = meta.get("metrics", {}).get("results", {})
    meta_pct = {_base(engine, row["species"]): float(row["pct"])
                for row in results.get("usage", [])}
    recent = stats.get("matches", [])[-window:]
    occurrences = Counter(_base(engine, species) for match in recent
                          for species in set(match.get("opp_team", ())))
    ladder_pct = {species: 100 * n / len(recent) for species, n in occurrences.items()} if recent else {}
    names = set(meta_pct if source in {"meta", "both"} else ()) | set(ladder_pct if source in {"ladder", "both"} else ())
    trend = stats.get("metrics", {}).get("all", {}).get("meta_trend", {}).get("delta", {}).get("species", {})
    opp_sets = stats.get("metrics", {}).get("all", {}).get("opponent_sets", {})
    transformations = {row["option"]: row["teams"] for row in results.get("transformations", [])}
    selected = []
    for name in names:
        try:
            engine.create_pokemon(name)
        except ValueError:
            continue
        score = (meta_pct.get(name, 0) if source == "meta" else ladder_pct.get(name, 0)
                 if source == "ladder" else (meta_pct.get(name, 0) + ladder_pct.get(name, 0)) / 2)
        dominant = _dominant(meta, name)
        selected.append({"species": name, "score_pct": round(score, 2),
                         "meta_pct": round(meta_pct.get(name, 0), 2),
                         "ladder_pct": round(ladder_pct.get(name, 0), 2),
                         "ladder_n": occurrences.get(name, 0), "ladder_window_n": len(recent),
                         "trend_delta_pct": trend.get(name), "dominant_set": dominant,
                         "ladder_seen": opp_sets.get(name),
                         "mega_n": transformations.get(name, 0)})
    selected.sort(key=lambda row: (-row["score_pct"], row["species"]))
    return selected[:count]


def _threat_mon(engine: BattleEngine, threat: dict):
    spec = threat["dominant_set"] or {}
    points = spec.get("stat_points") or {}
    if sum(points.values()) > STAT_POINT_BUDGET or any(value > STAT_POINT_CAP for value in points.values()):
        points = {}
    nature = spec.get("nature")
    try:
        mon = engine.create_pokemon(threat["species"], stat_points=points,
                                    nature=nature_modifiers(nature), item=spec.get("item"),
                                    ability=spec.get("ability"))
    except ValueError:
        mon = engine.create_pokemon(threat["species"], stat_points=points,
                                    nature=nature_modifiers(nature))
    if threat.get("mega_n") and mon.item:
        try:
            return engine.mega_evolve(mon)
        except ValueError:
            pass
    return mon


def type_matrix(engine: BattleEngine, sets: list[dict], threats: list[dict]) -> dict:
    members = {entry["species"]: _mon(engine, entry) for entry in sets}
    defending = {}
    counts = {}
    for attack_type in TYPES:
        row = {name: engine.type_effectiveness(attack_type, mon.name, mon.ability)
               for name, mon in members.items()}
        defending[attack_type] = row
        counts[attack_type] = {"weak": sum(value > 1 for value in row.values()),
                               "resist": sum(0 < value < 1 for value in row.values()),
                               "immune": sum(value == 0 for value in row.values())}
    coverage = {}
    for threat in threats:
        target = _threat_mon(engine, threat)
        row = {}
        for entry in sets:
            mon = members[entry["species"]]
            types = set()
            for move in entry["moves"]:
                move_data = engine.legal_moves(mon.name).get(move)
                if move_data and move_data.get("category") != "Other":
                    types.add(str(move_data["type"]))
            row[mon.name] = max((engine.type_effectiveness(kind, target.name, target.ability)
                                 for kind in types), default=0)
        coverage[threat["species"]] = row
    return {"defending": defending, "counts": counts, "offensive_coverage": coverage}


def damage_matrix(engine: BattleEngine, sets: list[dict], threats: list[dict]) -> tuple[dict, list[dict]]:
    members = {entry["species"]: _mon(engine, entry) for entry in sets}
    threat_mons = {threat["species"]: _threat_mon(engine, threat) for threat in threats}
    own_terrain = next(((engine.mechanics.resolve_entry_terrain(mon.ability, mon.item) or {})["terrain"]
                        for mon in members.values() if engine.mechanics.resolve_entry_terrain(mon.ability, mon.item)), None)
    helping_hand = any("Helping Hand" in entry["moves"] for entry in sets)
    screen = any("Light Screen" in entry["moves"] for entry in sets)
    own_rain = any((engine.mechanics.resolve_entry_weather(entry["ability"], entry["item"]) or {}).get("weather") == "rain"
                   for entry in sets)
    matrix: dict[str, dict] = {"own_to_threat": {}, "threat_to_own": {}, "answers_per_threat": {}}
    for threat in threats:
        matrix["answers_per_threat"][threat["species"]] = {"possible_2hko": 0, "possible_ohko": 0}
    gaps: list[dict] = []
    for entry in sets:
        name = entry["species"]
        attacker = members[name]
        matrix["own_to_threat"][name] = {}
        matrix["threat_to_own"][name] = {}
        for threat in threats:
            enemy = threat_mons[threat["species"]]
            field = _field_for(engine, attacker, enemy, own_terrain)
            outgoing = [_calculation(engine, attacker, enemy, move, context=field, prefix="O")
                        for move in entry["moves"]]
            outgoing = [row for row in outgoing if row is not None]
            for row in outgoing:
                row["assumed"] = bool(threat.get("dominant_set"))
            for row in outgoing:
                if row.get("engine_gap"):
                    gaps.append({"cell": [name, threat["species"], "outgoing"],
                                 "move": row["move"], "reason": row.get("gap_reason") or row.get("error")})
            valid_out = sorted((row for row in outgoing if "pct_low" in row),
                               key=lambda row: (-row["pct_low"], -row["pct_high"], row["move"]))
            usable_out = [row for row in valid_out if not row["charging"]]
            answers = matrix["answers_per_threat"][threat["species"]]
            answers["possible_2hko"] += int(any(2 * row["high_hp"] >= enemy.stat("hp") for row in usable_out))
            answers["possible_ohko"] += int(any(row["possible_ohko"] for row in usable_out))
            best = valid_out[0] if valid_out else None
            cell = {"best": best, "runner_up": valid_out[1] if len(valid_out) > 1 else None,
                     "unresolved": [row for row in outgoing if "error" in row]}
            charging_out = [row for row in outgoing if row.get("charging")]
            if charging_out:
                cell["charge_release_variants"] = {
                    row["move"]: _calculation(engine, attacker, enemy, row["move"],
                                              context=_after_charge(field, row["charge_boost"]),
                                              charge_state="charged", prefix="O")
                    for row in charging_out}
            if best and helping_hand:
                cell["helping_hand"] = _calculation(engine, attacker, enemy, best["move"],
                                                      context=field, helping_hand=True, prefix="O")
            observed_items = (threat.get("ladder_seen") or {}).get("items", {})
            if best and field.terrain == "psychic" and "Psychic Seed" in observed_items:
                cell["psychic_seed_variant"] = _calculation(
                    engine, attacker, replace(enemy, item=None), best["move"],
                    context=replace(field, defender_special_defense_stage=1), prefix="O")
                if cell["psychic_seed_variant"]:
                    cell["psychic_seed_variant"]["context"]["psychic_seed_consumed"] = True
                    cell["psychic_seed_variant"]["assumed"] = True
            if best and own_rain and field.weather != "rain":
                cell["rain_variant"] = _calculation(engine, attacker, enemy, best["move"],
                                                     context=BattleContext(weather="rain", terrain=field.terrain),
                                                     prefix="O")
            if own_rain and field.weather != "rain":
                charge_moves = [move for move in entry["moves"]
                                if (rule := engine.mechanics.charge_move_rule(move))
                                and "rain" in rule.get("skip_charge_weather", ())]
                if charge_moves:
                    cell["rain_charge_variants"] = {
                        move: _calculation(engine, attacker, enemy, move,
                                           context=BattleContext(weather="rain", terrain=field.terrain), prefix="O")
                        for move in charge_moves}
            matrix["own_to_threat"][name][threat["species"]] = cell
            opponent_moves = (threat.get("dominant_set") or {}).get("moves", [])
            observed = (threat.get("ladder_seen") or {}).get("moves", {})
            opponent_moves = list(dict.fromkeys(opponent_moves + list(observed)))
            incoming = [_calculation(engine, enemy, attacker, move, context=field, prefix="D")
                        for move in opponent_moves]
            incoming = [row for row in incoming if row is not None]
            for row in incoming:
                if row.get("engine_gap"):
                    gaps.append({"cell": [name, threat["species"], "incoming"],
                                 "move": row["move"], "reason": row.get("gap_reason") or row.get("error")})
            valid_in = sorted((row for row in incoming if "pct_low" in row),
                              key=lambda row: (-row["pct_high"], -row["pct_low"], row["move"]))
            worst = valid_in[0] if valid_in else None
            defend_cell = {"worst": worst, "runner_up": valid_in[1] if len(valid_in) > 1 else None,
                           "unresolved": [row for row in incoming if "error" in row]}
            charging_in = [row for row in incoming if row.get("charging")]
            if charging_in:
                defend_cell["charge_release_variants"] = {
                    row["move"]: _calculation(engine, enemy, attacker, row["move"],
                                              context=_after_charge(field, row["charge_boost"]),
                                              charge_state="charged", prefix="D")
                    for row in charging_in}
            if worst and screen:
                defend_cell["light_screen"] = _calculation(engine, enemy, attacker, worst["move"],
                                                             context=field, screen=True, prefix="D")
            matrix["threat_to_own"][name][threat["species"]] = defend_cell
    unique = {(tuple(row["cell"]), row["move"], row["reason"]): row for row in gaps}
    return matrix, list(unique.values())


def speed_matrix(engine: BattleEngine, sets: list[dict], threats: list[dict]) -> dict:
    members = {entry["species"]: _mon(engine, entry) for entry in sets}
    own_terrain = next(((engine.mechanics.resolve_entry_terrain(mon.ability, mon.item) or {})["terrain"]
                        for mon in members.values() if engine.mechanics.resolve_entry_terrain(mon.ability, mon.item)), None)
    rows = {}
    for name, mon in members.items():
        rows[name] = {}
        for threat in threats:
            enemy = _threat_mon(engine, threat)
            field = _field_for(engine, mon, enemy, own_terrain)
            own = effective_speed(mon, weather=field.weather)
            rival = effective_speed(enemy, weather=field.weather)
            def compare(left: int, right: int, trick_room: bool = False):
                if left == right:
                    return "empate"
                return "antes" if (left < right if trick_room else left > right) else "después"
            rows[name][threat["species"]] = {
                "own_speed": own, "threat_speed": rival,
                "normal": compare(own, rival),
                "own_tailwind": compare(effective_speed(mon, weather=field.weather, tailwind=True), rival),
                "rival_tailwind": compare(own, effective_speed(enemy, weather=field.weather, tailwind=True)),
                "trick_room": compare(own, rival, True), "weather": field.weather,
                "assumed": bool(threat.get("dominant_set")),
            }
            observed_items = (threat.get("ladder_seen") or {}).get("items", {})
            if (field.terrain == "psychic" and "Psychic Seed" in observed_items
                    and enemy.ability == "Unburden"):
                seed_speed = effective_speed(replace(enemy, item=None), weather=field.weather,
                                             item_consumed=True)
                rows[name][threat["species"]]["psychic_seed_consumed"] = {
                    "threat_speed": seed_speed, "order": compare(own, seed_speed),
                    "source": "STATS.json opponent_sets: Psychic Seed; Unburden from dominant set"}
    return rows


def _single_stat_requirement(engine: BattleEngine, base_set: dict, stat: str, predicate) -> int | None:
    base_mon = _mon(engine, base_set)
    for points in range(STAT_POINT_CAP + 1):
        trial = replace(base_mon, stat_points=dict(base_mon.stat_points, **{stat: points}))
        try:
            if predicate(trial):
                return points
        except ValueError:
            continue
    return None


def stat_requirement(engine: BattleEngine, build: dict, stat: str, goal: dict) -> dict:
    """Find the first legal single-stat allocation meeting a damage or Speed goal."""
    if stat not in STATS:
        raise VGCError(f"stat must be one of {STATS}")
    if not isinstance(goal, dict) or goal.get("kind") not in {"survive", "ko", "outspeed"}:
        raise VGCError("goal kind must be survive, ko, or outspeed")
    kind = goal["kind"]
    required = {"survive": ("attacker", "move"), "ko": ("target", "move"),
                "outspeed": ("target",)}[kind]
    missing = [key for key in required if goal.get(key) is None]
    if missing:
        raise VGCError(f"{kind} requires {', '.join(missing)}")
    if "species" not in build:
        raise VGCError("build requires species")
    context = goal.get("context") or BattleContext()
    if isinstance(context, dict):
        context = BattleContext(**context)
    if not isinstance(context, BattleContext):
        raise VGCError("goal context must be a BattleContext or field mapping")
    points = dict(build.get("stat_points") or {})
    other_points = sum(value for key, value in points.items() if key != stat)
    if other_points > STAT_POINT_BUDGET:
        raise VGCError("other stats exceed the Stat Point budget")
    max_legal = min(STAT_POINT_CAP, STAT_POINT_BUDGET - other_points)

    def make_mon(spec: dict):
        mon = engine.create_pokemon(spec["species"], stat_points=spec.get("stat_points") or None,
                                    nature=nature_modifiers(spec.get("nature")) or None,
                                    item=spec.get("item"), ability=spec.get("ability"))
        return engine.mega_evolve(mon) if spec.get("mega") or spec.get("mega_stone") else mon

    if kind == "survive":
        if goal.get("roll", "high") not in {"high", "low"}:
            raise VGCError("survive roll must be high or low")
        foe = make_mon(goal["attacker"])
    elif kind == "ko":
        if goal.get("hits", 1) not in (1, 2):
            raise VGCError("ko hits must be 1 or 2")
        foe = make_mon(goal["target"])
    else:
        target = goal["target"]
        foe = make_mon(target) if isinstance(target, dict) else target
        if (type(foe) is int and foe <= 0) or (type(foe) is not int and not hasattr(foe, "stat")):
            raise VGCError("outspeed target must be a build, Pokémon, or positive Speed integer")

    def calculate(candidate):
        if kind in {"survive", "ko"}:
            damage = (engine.damage(foe, candidate, goal["move"], context=context, outcome=False)
                      if kind == "survive" else engine.damage(candidate, foe, goal["move"], context=context,
                                                              outcome=False))
            roll = (goal.get("roll", "high") if kind == "survive" else
                    "low" if goal.get("guaranteed", True) else "high")
            amount = damage[roll]
            hp = candidate.stat("hp") if kind == "survive" else foe.stat("hp")
            hits = 1 if kind == "survive" else goal.get("hits", 1)
            facts = {"roll": roll, "damage": amount, "hp": hp, "hits": hits,
                     "damage_total": amount * hits}
            return (amount < hp if kind == "survive" else amount * hits >= hp), facts
        own_speed = effective_speed(candidate, weather=context.weather,
                                    tailwind=context.attacker_tailwind,
                                    paralyzed=context.attacker_paralyzed,
                                    speed_stage=context.attacker_speed_stage)
        target_speed = (foe if isinstance(foe, int) else effective_speed(
            foe, weather=context.weather, tailwind=context.defender_tailwind,
            paralyzed=context.defender_paralyzed, speed_stage=context.defender_speed_stage))
        facts = {"own_speed": own_speed, "target_speed": target_speed,
                 "trick_room": context.trick_room}
        return ((own_speed < target_speed if context.trick_room else own_speed > target_speed), facts)

    observations = []
    for value in range(max_legal + 1):
        trial = dict(build, stat_points={**points, stat: value})
        met, facts = calculate(make_mon(trial))
        observations.append({"points": value, "met": met, **facts})
        if met:
            return {"stat": stat, "required_points": value, "reachable": True,
                    "decisive_calculation": {"at_threshold": observations[-1],
                                             "below_threshold": observations[-2] if value else None},
                    "assumptions": {"goal": kind, "other_points_fixed": other_points,
                                    "spread_moves_hit_two_targets": kind in {"survive", "ko"},
                                    "two_hits_no_healing_or_stage_change": kind == "ko" and goal.get("hits", 1) == 2}}
    return {"stat": stat, "required_points": None, "reachable": False,
            "decisive_calculation": {"last_within_budget": observations[-1] if observations else None},
            "assumptions": {"goal": kind, "other_points_fixed": other_points,
                            "max_points_within_budget": max_legal,
                            "reason": "unreachable within budget given other stats" if max_legal < STAT_POINT_CAP
                                      else "unreachable within stat cap"}}


def _spec_mon(engine: BattleEngine, spec: dict):
    mon = engine.create_pokemon(spec["species"], stat_points=spec.get("stat_points") or None,
                                nature=nature_modifiers(spec.get("nature")) or None,
                                item=spec.get("item"), ability=spec.get("ability"))
    return engine.mega_evolve(mon) if spec.get("mega") or spec.get("mega_stone") else mon


def _increasing_goal(engine, kind, context, foe, candidate, stat, speed_power):
    """Certify a nondecreasing feasibility predicate in the last search stat."""
    if kind == "outspeed":
        return stat != "spe" or not context.trick_room
    if stat == "spe":
        return not speed_power
    defender = candidate if kind == "survive" else foe
    if (engine.mechanics.healing_berry_rule(defender.item)
            or mechanic_id(defender.ability) in {"multiscale", "shadowshield"}):
        return False
    if kind == "survive":
        return stat in {"hp", "def", "spd"}
    return stat in {"atk", "spa"}


def optimize_stat_points(engine: BattleEngine, build: dict, stats: list[str], constraints: list[dict],
                         natures: list[str] | None = None) -> dict:
    """Minimum Stat Points over 1-3 ``stats`` meeting every probabilistic constraint; returns the Pareto front.

    Constraints: ``{"kind": "survive", "attacker": build, "move", "min_probability"=1, "critical"=False, "context"}``
    (P(survive) = 1 - exact P(KO), random critical and accuracy included), ``{"kind": "ko", "target": build, "move",
    "min_probability"=1}`` and ``{"kind": "outspeed", "target": build or Speed}``. For each nature and each value
    of the first stats, binary search is used only for certified nondecreasing constraints. Other constraints
    use a linear scan of legal values.
    """
    if not 1 <= len(stats) <= 3 or len(set(stats)) != len(stats) or any(s not in STATS for s in stats):
        raise VGCError(f"stats: 1 to 3 distinct values from {STATS}")
    if not constraints:
        raise VGCError("at least one constraint")
    points = {k: v for k, v in (build.get("stat_points") or {}).items() if k not in stats}
    if errors := stat_point_errors(points):
        raise VGCError("; ".join(errors))
    budget = STAT_POINT_BUDGET - sum(points.values())
    prepared = []
    for goal in constraints:
        kind = goal.get("kind")
        if kind not in {"survive", "ko", "outspeed"}:
            raise VGCError("constraint kind must be survive, ko, or outspeed")
        context = goal.get("context") or BattleContext()
        context = BattleContext(**context) if isinstance(context, dict) else context
        foe_spec = goal.get("attacker") if kind == "survive" else goal.get("target")
        if foe_spec is None or (kind != "outspeed" and (not isinstance(foe_spec, dict) or not goal.get("move"))):
            raise VGCError(f"{kind} requires {'attacker' if kind == 'survive' else 'target'} and move")
        foe = foe_spec if isinstance(foe_spec, int) else _spec_mon(engine, foe_spec)
        need = Fraction(str(goal.get("min_probability", 1)))
        if not 0 <= need <= 1:
            raise VGCError("min_probability must be between 0 and 1")
        rule = engine.mechanics._move_rule("variable_power_rules", goal["move"]) if kind != "outspeed" else None
        speed_power = bool(rule and rule["mode"] in {"speed_ratio_table", "inverse_speed"})
        prepared.append((goal, kind, context, foe, need, speed_power))

    chances: dict[tuple, Fraction] = {}

    def evaluate(candidate) -> tuple[bool, list]:
        report = []
        for index, (goal, kind, context, foe, need, speed_power) in enumerate(prepared):
            if kind == "outspeed":
                field = (*context.field_abilities, candidate.ability, getattr(foe, "ability", None))
                own = effective_speed(candidate, weather=context.weather, tailwind=context.attacker_tailwind,
                                      speed_stage=context.attacker_speed_stage, paralyzed=context.attacker_paralyzed,
                                      statused=bool(context.attacker_status), terrain=context.terrain,
                                      slow_start_active=context.attacker_slow_start_active, field_abilities=field)
                other = foe if isinstance(foe, int) else effective_speed(
                    foe, weather=context.weather, tailwind=context.defender_tailwind,
                    speed_stage=context.defender_speed_stage, paralyzed=context.defender_paralyzed,
                    statused=bool(context.defender_status), terrain=context.terrain,
                    slow_start_active=context.defender_slow_start_active, field_abilities=field)
                met = own < other if context.trick_room else own > other
                report.append({"kind": kind, "met": met, "own_speed": own, "target_speed": other})
            else:
                attacker, defender = (foe, candidate) if kind == "survive" else (candidate, foe)
                relevant_stats = STATS if speed_power else STATS[:-1]
                key = (index, *(candidate.stat(stat) for stat in relevant_stats))
                if key not in chances:
                    result = engine.damage(attacker, defender, goal["move"], context=context,
                                           critical=bool(goal.get("critical")))
                    if result["ko_probability_exact"] is None:
                        raise VGCError("unsupported probability for " + goal["move"] + ": "
                                       + "; ".join(result["analysis"]["unsupported"]))
                    chances[key] = Fraction(result["ko_probability_exact"])
                ko = chances[key]
                chance = 1 - ko if kind == "survive" else ko
                met = chance >= need
                report.append({"kind": kind, "move": goal["move"], "met": met, "probability": str(chance),
                               "value": round(float(chance), 6), "margin": str(chance - need)})
            if not report[-1]["met"]:
                return False, report
        return True, report

    classes = {}
    for name in natures or sorted(NATURES):
        template = _spec_mon(engine, dict(build, nature=name, stat_points=points))
        signature = tuple(
            tuple(calculate_stat(template.base[stat], value, stat, template.nature.get(stat, 1.0))
                  for value in range(min(budget, STAT_POINT_CAP) + 1))
            if stat in stats else (template.stat(stat),)
            for stat in STATS
        )
        classes.setdefault(signature, (name, template))
    *outer, last = stats
    margins = [need for _, kind, _, _, need, _ in prepared if kind != "outspeed"]
    variable_margin = bool(margins) and all(need < 1 for need in margins)
    front = []
    evaluations = 0
    searches = set()
    for nature, template in classes.values():
        binary = all(_increasing_goal(engine, kind, context, foe, template, last, speed_power)
                     for _, kind, context, foe, _, speed_power in prepared)
        searches.add("binary feasibility in the last stat" if binary else "linear in the last stat")

        def check(values: dict) -> tuple[bool, list]:
            nonlocal evaluations
            evaluations += 1
            return evaluate(replace(template, stat_points={**template.stat_points, **values}))
        for combo in product(*(range(STAT_POINT_CAP + 1) for _ in outer)):
            fixed = dict(zip(outer, combo))
            room = min(STAT_POINT_CAP, budget - sum(combo))
            if room < 0:
                continue
            if binary:
                low, high = 0, room
                if not check({**fixed, last: high})[0]:
                    continue
                while low < high:
                    middle = (low + high) // 2
                    low, high = (low, middle) if check({**fixed, last: middle})[0] else (middle + 1, high)
                values_to_try = range(low, room + 1 if variable_margin else low + 1)
            else:
                values_to_try = range(room + 1)
            for value in values_to_try:
                values = {**fixed, last: value}
                met, report = check(values)
                if met:
                    margin = min((Fraction(row["margin"]) for row in report if "margin" in row), default=Fraction(0))
                    front.append({"nature": nature, "stat_points": values, "total": sum(values.values()),
                                  "constraints": report, "margin": str(margin)})
                    if not variable_margin:
                        break
    front.sort(key=lambda row: (row["total"], -Fraction(row["margin"]), row["nature"],
                                tuple(row["stat_points"].values())))
    pareto = []
    best_margin = Fraction(-1)
    for row in front:
        margin = Fraction(row["margin"])
        if margin > best_margin:
            best_margin = margin
            pareto.append(row)
    return {"stats": stats, "reachable": bool(pareto), "best": pareto[0] if pareto else None, "front": pareto,
            "evaluations": evaluations,
            "analysis": {"regulation_id": engine.regulation.regulation_id, "horizon": "hit",
                         "method": "exact_enumeration", "exactness": "EXACT", "unsupported": []},
            "assumptions": {"other_points_fixed": points, "natures": sorted(name for name, _ in classes.values()),
                            "search": " / ".join(sorted(searches)),
                            "probability": "exact: 16 rolls x random critical x accuracy (fractions.Fraction)"}}



def spread_derivation(engine: BattleEngine, sets: list[dict], threats: list[dict],
                      damage: dict, speeds: dict) -> dict:
    output = {}
    nearest_nature = {"Timid": "Modest", "Modest": "Timid", "Bold": "Calm",
                      "Calm": "Bold", "Jolly": "Adamant", "Adamant": "Jolly",
                      "Quiet": "Modest", "Brave": "Adamant"}
    for entry in sets:
        name = entry["species"]
        current = _mon(engine, entry)
        checks = []
        for threat in threats:
            enemy = _threat_mon(engine, threat)
            if current.stat("spe") > enemy.stat("spe"):
                required = _single_stat_requirement(
                    engine, entry, "spe", lambda mon, foe=enemy: effective_speed(mon) > effective_speed(foe))
                if required is not None:
                    checks.append({"kind": "speed", "threat": threat["species"], "stat": "spe",
                                   "required_points": required, "target": effective_speed(enemy) + 1,
                                   "frequency_pct": threat["score_pct"], "met": True})
            incoming = damage["threat_to_own"][name][threat["species"]]["worst"]
            if incoming and 90 <= incoming["pct_high"] <= 110:
                move = incoming["move"]
                field = BattleContext(weather=incoming["context"]["weather"],
                                      terrain=incoming["context"]["terrain"])
                options = {}
                category = engine.legal_moves(enemy.name)[move]["category"]
                defensive_stat = "def" if category == "Physical" else "spd"
                for stat in ("hp", defensive_stat):
                    required = _single_stat_requirement(
                        engine, entry, stat,
                        lambda mon, foe=enemy, attack=move, context=field: (
                            engine.damage(foe, mon, attack, context=context,
                                          targets_alive=2)["high"] < mon.stat("hp")))
                    if required is not None:
                        options[stat] = required
                checks.append({"kind": "survive", "threat": threat["species"], "move": move,
                               "required_options": options, "frequency_pct": threat["score_pct"],
                               "met": incoming["high_hp"] < current.stat("hp")})
            outgoing = damage["own_to_threat"][name][threat["species"]]["best"]
            if outgoing and 90 <= outgoing["pct_low"] <= 110:
                move = outgoing["move"]
                category = engine.legal_moves(current.name)[move]["category"]
                stat = "atk" if category == "Physical" else "spa"
                field = BattleContext(weather=outgoing["context"]["weather"],
                                      terrain=outgoing["context"]["terrain"])
                required = _single_stat_requirement(
                    engine, entry, stat,
                    lambda mon, foe=enemy, attack=move, context=field: (
                        engine.damage(mon, foe, attack, context=context,
                                      targets_alive=2)["low"] >= foe.stat("hp")))
                if required is not None:
                    checks.append({"kind": "ohko", "threat": threat["species"], "move": move,
                                   "stat": stat, "required_points": required,
                                   "frequency_pct": threat["score_pct"],
                                   "met": outgoing["low_hp"] >= enemy.stat("hp")})
            if (outgoing and not outgoing["engine_gap"]
                    and 90 <= 2 * outgoing["pct_low"] <= 110):
                # Conditional two-hit threshold: both hits land, no healing or
                # intervening stat change. It is not a turn simulation.
                move = outgoing["move"]
                category = engine.legal_moves(current.name)[move]["category"]
                stat = "atk" if category == "Physical" else "spa"
                field = BattleContext(weather=outgoing["context"]["weather"],
                                      terrain=outgoing["context"]["terrain"])
                required = _single_stat_requirement(
                    engine, entry, stat,
                    lambda mon, foe=enemy, attack=move, context=field: (
                        2 * engine.damage(mon, foe, attack, context=context,
                                          targets_alive=2)["low"] >= foe.stat("hp")))
                if required is not None:
                    checks.append({"kind": "2hko", "threat": threat["species"], "move": move,
                                   "stat": stat, "required_points": required,
                                   "frequency_pct": threat["score_pct"],
                                   "met": 2 * outgoing["low_hp"] >= enemy.stat("hp"),
                                   "condition": "two identical hits land; no healing or stat changes"})
        # Points removable without losing any threshold in the detected set.
        spare = {}
        for stat in STATS:
            current_points = entry["stat_points"].get(stat, 0)
            relevant = [row for row in checks if row["met"] and
                        (row.get("stat") == stat or stat in row.get("required_options", {}))]
            required = max((row.get("required_points", row.get("required_options", {}).get(stat, 0))
                            for row in relevant), default=0)
            spare[stat] = max(0, current_points - required)
        def score(points: dict, nature: str):
            build = dict(entry, stat_points=points, nature=nature)
            mon = _mon(engine, build)
            passed = []
            for row in checks:
                enemy = _threat_mon(engine, next(t for t in threats if t["species"] == row["threat"]))
                kind = row["kind"]
                if kind == "speed":
                    met = effective_speed(mon) > effective_speed(enemy)
                else:
                    cell = (damage["threat_to_own"] if kind == "survive" else damage["own_to_threat"])[name][row["threat"]]
                    old = cell["worst" if kind == "survive" else "best"]
                    context = BattleContext(weather=old["context"]["weather"],
                                            terrain=old["context"]["terrain"])
                    try:
                        result = (engine.damage(enemy, mon, row["move"], context=context, targets_alive=2)
                                  if kind == "survive" else
                                  engine.damage(mon, enemy, row["move"], context=context, targets_alive=2))
                        met = (result["high"] < mon.stat("hp") if kind == "survive" else
                               (2 if kind == "2hko" else 1) * result["low"] >= enemy.stat("hp"))
                    except ValueError:
                        met = False
                if met:
                    passed.append(f"{kind}:{row['threat']}")
            weight = sum(row["frequency_pct"] for row in checks
                         if f"{row['kind']}:{row['threat']}" in passed)
            return round(weight, 2), passed
        original_points = {stat: entry["stat_points"].get(stat, 0) for stat in STATS}
        baseline_score, baseline_passed = score(original_points, entry["nature"])
        candidates = []
        natures = [entry["nature"], nearest_nature.get(entry["nature"], entry["nature"])]
        for nature in dict.fromkeys(natures):
            for donor in STATS:
                for receiver in STATS:
                    if donor == receiver:
                        continue
                    for amount in (1, 2, 4, 8, 16, 32):
                        if original_points[donor] < amount or original_points[receiver] + amount > STAT_POINT_CAP:
                            continue
                        points = dict(original_points)
                        points[donor] -= amount
                        points[receiver] += amount
                        value, passed = score(points, nature)
                        if value <= baseline_score:
                            continue
                        candidates.append({"nature": nature, "stat_points": points, "score": value,
                                           "gains": sorted(set(passed) - set(baseline_passed)),
                                           "losses": sorted(set(baseline_passed) - set(passed))})
        candidates.sort(key=lambda row: (-row["score"], len(row["losses"]), row["nature"],
                                         tuple(row["stat_points"].values())))
        unique = []
        for row in candidates:
            if (row["nature"], tuple(row["stat_points"].items())) not in {
                (item["nature"], tuple(item["stat_points"].items())) for item in unique}:
                unique.append(row)
            if len(unique) == 3:
                break
        output[name] = {"current": original_points, "nature": entry["nature"],
                        "thresholds": checks, "spare_points_by_stat": spare,
                        "score": baseline_score, "alternatives": unique,
                        "method": "Single-stat thresholds; alternatives verified with engine. 2HKO assumes two identical hits without healing or stat changes."}
    return output
