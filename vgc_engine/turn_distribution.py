"""Exact outcome distribution of one or two doubles turns (fractions.Fraction); pure, no session is mutated.

Per action, in Speed order (ties branch with equal probability): a fainted or flinched user does not move;
full paralysis (``status_chance_rules``); each target separately: accuracy, 16 rolls x random critical
(``BattleEngine.damage(distribution=True)``), flinch only if the target still has to move, Sitrus Berry at
<= 50 %, resist Berries consumed. A single-target move at a fainted foe moves to the other foe or fails.
What is not resolved (status moves, recoil, other secondaries...) is listed and makes the result UNSUPPORTED.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import replace
from fractions import Fraction
from itertools import permutations, product
import math

from .context import BattleContext
from .errors import MoveNotInMovepool, UnsupportedMechanic, VGCError
from .mechanics import mechanic_id
from .speed import order_actions

MAX_STATES = 100_000
SINGLE_TARGET = {"normal", "any", "adjacentFoe", "adjacentAlly", "adjacentAllyOrSelf"}
CONTACT_PUNISHERS = {"rockyhelmet", "roughskin", "ironbarbs"}
END_TURN_ITEMS = {"leftovers", "blacksludge", "flameorb", "toxicorb"}
END_TURN_ABILITIES = {"icebody", "raindish", "dryskin", "solarpower", "poisonheal", "hydration",
                      "shedskin", "healer", "speedboost", "moody", "harvest", "cudchew", "slowstart"}
TURN_CONTEXT_FIELDS = {
    "weather", "field_abilities", "terrain", "trick_room",
    "attacker_tailwind", "defender_tailwind", "attacker_status", "defender_status",
    "attacker_paralyzed", "defender_paralyzed", "attacker_speed_stage", "defender_speed_stage",
    "attacker_slow_start_active", "defender_slow_start_active",
}


def _prob(value: Fraction) -> dict:
    return {"exact": str(value), "value": round(float(value), 6)}


def _orders(engine, actives, acts, context) -> list[tuple[tuple[int, ...], Fraction]]:
    """Every possible action order with its probability (speed ties are 50/50, three-way 1/6 each...)."""
    actors = sorted(acts)
    if len(actors) == 1:
        return [((actors[0],), Fraction(1))]
    entries = [{"pokemon": actives[i]["pokemon"], "side": actives[i]["side"], "slot": actives[i]["slot"],
                "move": acts[i]["move"], "current_hp": actives[i].get("current_hp"),
                "status": actives[i].get("status"), "item_consumed": actives[i].get("item_consumed", False)}
               for i in actors]
    index = {(actives[i]["side"], actives[i]["slot"]): i for i in actors}
    groups: list[list[int]] = []
    previous = None
    field = (*context.field_abilities, *(a["pokemon"].ability for a in actives
                                        if a.get("current_hp") != 0 and a["pokemon"].ability))
    for row in order_actions(engine, entries, replace(context, field_abilities=field)):
        key = (row["priority"], row["effective_speed"], "moves_last" in row)
        if key != previous:
            groups.append([])
            previous = key
        groups[-1].append(index[(row["side"], row["slot"])])
    weight = Fraction(1, math.prod(math.factorial(len(g)) for g in groups))
    return [(tuple(i for perm in combo for i in perm), weight)
            for combo in product(*(permutations(g) for g in groups))]


def turn_outcomes(engine, actives: list[dict], actions: list[dict], context: BattleContext | None = None,
                  turns: int = 1) -> dict:
    """``actives``: {pokemon, side, slot, current_hp?, status?}; ``actions``: {side, slot, move, target?: [side, slot]}.

    ``context`` gives the field (weather, terrain, field Abilities) and the order inputs (Tailwind, Trick Room);
    the same actions repeat on the second turn.
    """
    context = context or BattleContext()
    if turns not in (1, 2):
        raise VGCError("turns must be 1 or 2")
    pos = {(a["side"], a["slot"]): i for i, a in enumerate(actives)}
    if (len(pos) != len(actives) or not 2 <= len(actives) <= 4
            or any(side not in (0, 1) or slot not in (0, 1) for side, slot in pos)):
        raise VGCError("2 to 4 actives, each with a unique side and slot")
    mons = [a["pokemon"] for a in actives]
    sides = [a["side"] for a in actives]
    max_hp = [m.stat("hp") for m in mons]
    status = []
    roles = ["attacker" if side == 0 else "defender" for side in sides]
    for active, maximum, role in zip(actives, max_hp, roles):
        hp = active.get("current_hp")
        if hp is not None and (type(hp) is not int or not 0 <= hp <= maximum):
            raise VGCError(f"current_hp must be an integer between 0 and {maximum}")
        declared = active.get("status") or getattr(context, f"{role}_status")
        if declared is None and getattr(context, f"{role}_paralyzed"):
            declared = "par"
        status.append(BattleContext(attacker_status=declared).attacker_status)
    acts: dict[int, dict] = {}
    for action in actions:
        key = (action["side"], action["slot"])
        if key not in pos:
            raise VGCError(f"no active at side {key[0]} slot {key[1]}")
        if pos[key] in acts:
            raise VGCError(f"multiple actions for side {key[0]} slot {key[1]}")
        acts[pos[key]] = action
    if not acts:
        raise VGCError("at least one action is required")
    default_context = BattleContext()
    limitations = [f"turn context not applied: {key}" for key, value in vars(context).items()
                   if key not in TURN_CONTEXT_FIELDS and value != getattr(default_context, key)]
    rules = engine.mechanics._rules["status_chance_rules"]
    full_para = Fraction(rules["full_paralysis"])
    thaw = Fraction(rules["freeze_thaw_per_turn"])
    sleep_counts = Counter(rules["sleep_turns"])
    for i, active in enumerate(actives):
        timer = active.get("status_turns")
        if timer is not None and (status[i] not in {"slp", "frz"} or type(timer) is not int or not 1 <= timer <= 3):
            raise VGCError("status_turns must be 1 to 3 for a sleeping or frozen active")
    analysis = {
        "regulation_id": engine.regulation.regulation_id,
        "context": {"weather": context.weather, "terrain": context.terrain, "trick_room": context.trick_room},
        "horizon": "turn" if turns == 1 else "2_turns",
        "method": "exact_enumeration",
        "assumptions": ["Same declared actions on turn 2", "HP after actions, before final end-of-turn effects",
                        "Sleep and freeze are newly applied unless status_turns is given"],
        "mechanics": ["speed_ties", "priority_blocking", "accuracy", "critical", "damage_rolls",
                      "flinch", "paralysis", "sleep", "freeze"],
        "sources": {"status": rules["source"]},
    }

    def unsupported(reasons):
        return {"analysis": {**analysis, "exactness": "UNSUPPORTED", "unsupported": sorted(set(reasons))}}
    mechanics = engine.mechanics
    move_data = {i: mechanics.move(action["move"]) for i, action in acts.items()}
    for i, action in acts.items():
        move, data = action["move"], move_data[i]
        if move not in engine.legal_moves(mons[i].name):
            raise MoveNotInMovepool(f"{mons[i].name} cannot use {move} in the active catalog")
        if data.get("target", "normal") in SINGLE_TARGET and "target" not in action:
            raise VGCError(f"target must be declared for {move}")
        if "target" in action and tuple(action["target"]) not in pos:
            raise VGCError(f"no active at {action['target']}")
        if data.get("category") == "Status":
            limitations.append(f"status move not resolved: {move}")
        elif data.get("target", "normal") not in SINGLE_TARGET | {"allAdjacentFoes", "allAdjacent"}:
            limitations.append(f"target type not resolved: {move} ({data.get('target')})")
        if (data.get("recoil") or data.get("drain") or data.get("hasCrashDamage")
                or data.get("selfdestruct") or mechanics.move_action_rules(move)):
            limitations.append(f"recoil/drain/self-KO not applied: {move}")
        if mechanic_id(move) in {"fakeout", "firstimpression"}:
            limitations.append(f"requires turns since entry: {move}")
        if turns > 1 and "recharge" in mechanics.move_flags(move):
            limitations.append(f"recharge transition not applied: {move}")
        own_boosts = (data.get("self") or {}).get("boosts") or {}
        if data.get("self") and (turns == 2 or set(own_boosts) & {"def", "spd"} or not own_boosts):
            limitations.append(f"user's own stat changes not applied: {move}")
        if mechanic_id(mons[i].ability) != "sheerforce":
            limitations += [f"secondary effect not applied: {move} ({kind})"
                            for kind in engine.mechanics.secondary_effects(move) if kind != "flinch"]
        if mechanic_id(mons[i].item or "") == "lifeorb":
            limitations.append(f"Life Orb recoil not applied: {mons[i].name}")
    if limitations:
        return unsupported(limitations)

    flinch_chance = {}
    for u in acts:
        for t in range(len(mons)):
            f = engine.mechanics.secondary_effect_chance(acts[u]["move"], "flinch", attacker_ability=mons[u].ability,
                                                         defender_ability=mons[t].ability, defender_item=mons[t].item)
            flinch_chance[(u, t)] = (f, 1 - f)
    cache: dict[tuple, tuple] = {}
    projected: dict[tuple, tuple] = {}
    rules_by_move = {
        move: rule["mode"]
        for family in ("variable_power_rules", "fixed_damage_rules")
        for rule in engine.mechanics._rules[family] for move in rule["move_ids"]
    }
    fixed_moves = {move for rule in engine.mechanics._rules["fixed_damage_rules"] for move in rule["move_ids"]}
    hp_abilities = {
        mechanic_id(ability)
        for rule in engine.mechanics._rules["attacker_ability_damage_rules"]
        if "max_hp_fraction" in rule.get("match", {})
        for ability in rule.get("abilities", ())
    }
    hp_defense_abilities = {
        mechanic_id(ability)
        for rule in engine.mechanics._rules["defender_ability_rules"]
        if rule.get("match", {}).get("requires_full_hp")
        for ability in rule.get("abilities", ())
    }
    attacker_hp_sensitive = {
        u: mechanic_id(mons[u].ability) in hp_abilities or mechanic_id(action["move"]) in fixed_moves
        or rules_by_move.get(mechanic_id(action["move"])) in {"user_hp_ratio", "user_hp_table"}
        for u, action in acts.items()
    }
    target_hp_sensitive = {
        (u, t): mechanic_id(mons[t].ability) in hp_defense_abilities | {"sturdy"}
        or mechanic_id(mons[t].item) == "focussash" or bool(engine.mechanics.healing_berry_rule(mons[t].item))
        or mechanic_id(action["move"]) in fixed_moves
        or rules_by_move.get(mechanic_id(action["move"])) == "target_hp_ratio"
        for u, action in acts.items() for t in range(len(mons))
    }
    damage_limitations: set[str] = set()
    contact_moves = {
        u: "contact" in (mechanics.move_flags(action["move"]) - frozenset(
            mechanics.ability_value("flag_removal_rules", mons[u].ability, "flags", ())))
        for u, action in acts.items()
    }
    priorities = {u: tuple(mechanics.move_priority(action["move"], mons[u].ability, at_full_hp=full)
                           for full in (False, True)) for u, action in acts.items()}
    redirectors = {
        u: tuple(t for t, mon in enumerate(mons) if t != u
                 and mechanics.redirecting_ability(mon.ability, str(move_data[u].get("type", ""))))
        for u in acts if move_data[u].get("target") in {"normal", "any", "adjacentFoe"}
    }
    side_members = {side: tuple(i for i, value in enumerate(sides) if value == side) for side in (0, 1)}

    def active_item(i, used):
        return None if used[i] else mons[i].item

    def end_turn_limitations(hp, used):
        reasons = []
        for i, mon in enumerate(mons):
            if not hp[i]:
                continue
            if status[i] in {"brn", "psn", "tox"}:
                reasons.append(f"end-of-turn status damage: {mon.name}")
            if mechanic_id(active_item(i, used)) in END_TURN_ITEMS:
                reasons.append(f"end-of-turn item effect: {mon.item}")
            if mechanic_id(mon.ability) in END_TURN_ABILITIES:
                reasons.append(f"end-of-turn ability effect: {mon.ability}")
        if context.weather == "sand" or context.terrain == "grassy":
            reasons.append(f"end-of-turn field effect: {context.weather if context.weather == 'sand' else context.terrain}")
        return reasons

    def status_branches(u, timer):
        """(may move, fully paralyzed, next counter, probability)."""
        if status[u] == "par":
            return ((False, True, 0, full_para), (True, False, 0, 1 - full_para))
        if timer <= 1:
            return ((True, False, 0, Fraction(1)),)
        if status[u] == "frz":
            if "defrost" in engine.mechanics.move_flags(acts[u]["move"]):
                return ((True, False, 0, Fraction(1)),)
            return ((False, False, timer - 1, 1 - thaw), (True, False, 0, thaw))
        return ((False, False, timer - 1, Fraction(1)),)

    def damage(u, t, hp_u, hp_t, used_u, used_t, n, field_abilities, target_status, later):
        # In the absence of an HP-dependent rule, full-HP damage can be projected
        # to the live HP without recalculating the rolls for each earlier hit.
        live_hp = hp_t
        hp_u = hp_u if attacker_hp_sensitive[u] else max_hp[u]
        hp_t = hp_t if target_hp_sensitive[u, t] else max_hp[t]
        key = (u, t, hp_u, hp_t, used_u, used_t, n, field_abilities, target_status, later)
        if key not in cache:
            attacker = replace(mons[u], item=None) if used_u else mons[u]
            defender = replace(mons[t], item=None) if used_t else mons[t]
            field = BattleContext(weather=context.weather, terrain=context.terrain,
                                  field_abilities=field_abilities,
                                  attacker_tailwind=getattr(context, f"{roles[u]}_tailwind"),
                                  defender_tailwind=getattr(context, f"{roles[t]}_tailwind"),
                                  attacker_speed_stage=getattr(context, f"{roles[u]}_speed_stage"),
                                  defender_speed_stage=getattr(context, f"{roles[t]}_speed_stage"),
                                  attacker_slow_start_active=getattr(context, f"{roles[u]}_slow_start_active"),
                                  defender_slow_start_active=getattr(context, f"{roles[t]}_slow_start_active"),
                                  attacker_status=None if status[u] in {"slp", "frz"} else status[u],
                                  defender_status=target_status, attacker_critical_stage=actives[u].get("critical_stage", 0))
            move = acts[u]["move"]
            try:
                result = engine.damage(attacker, defender, move, context=field, spread=n > 1, targets_alive=n,
                                       defender_current_hp=hp_t, attacker_current_hp=hp_u, distribution=True)
            except UnsupportedMechanic as error:
                damage_limitations.add(str(error))
                return ()
            damage_limitations.update(result["limitations"])
            if result["charging"] or result["charge_boost"] or result["consumed_item"]:
                damage_limitations.add(f"charge transition not applied: {move}")
            can_damage = bool(result["accuracy"] and result["high"])
            if can_damage and contact_moves[u]:
                for effect in (defender.item, defender.ability):
                    if mechanic_id(effect) in CONTACT_PUNISHERS:
                        damage_limitations.add(f"contact damage not applied: {effect}")
            if later and result["accuracy"]:
                if (any(result[key] for key in ("defender_attack_stage_after",
                                                "defender_special_attack_stage_after", "defender_defense_stage_after"))
                        or result["defender_speed_stage_after"] != field.defender_speed_stage):
                    damage_limitations.add(f"defender stat change not applied: {defender.ability}")
                if can_damage:
                    reactions = mechanics.item_rules("hit_reaction_item_rules", defender.item)
                    if (mechanics.hit_consumed_item_rule(defender.item)
                            or any(not rule.get("requires_super_effective") or result["effectiveness"] > 1
                                   for rule in reactions)):
                        damage_limitations.add(f"item reaction not applied: {defender.item}")
                    if (mechanics.has_ability_rule("on_hit_type_change_rules", defender.ability)
                            or result["defender_on_damage_stage_changes"]):
                        damage_limitations.add(f"on-hit ability transition not applied: {defender.ability}")
                    if mechanics.has_ability_rule("on_ko_boost_rules", attacker.ability) and 0 in result.get("hp_after", {}):
                        damage_limitations.add(f"on-KO stat change not applied: {attacker.ability}")
                    if defender.item and mechanic_id(move) in {"knockoff", "incinerate", "bugbite", "pluck"}:
                        damage_limitations.add(f"target item change not applied: {move}")
            if result.get("analysis", {}).get("exactness") == "UNSUPPORTED":
                damage_limitations.update(result["analysis"].get("unsupported") or result["limitations"])
                cache[key] = ((hp_t, False, False, Fraction(1)),)
            elif "hp_item_after" in result:
                gem = bool(result["attacker_consumed_on_hit"])
                cache[key] = tuple((left, consumed, gem and (left != hp_t or consumed), Fraction(p))
                                   for left, consumed, p in result["hp_item_after"])
            else:
                cache[key] = tuple((int(left), int(left) < hp_t and bool(result["item_damage_rules"]), False, Fraction(p))
                                   for left, p in result["hp_after"].items())
        if hp_t == live_hp:
            return cache[key]
        projection = (key, live_hp)
        if projection not in projected:
            combined = defaultdict(Fraction)
            for left, consumed, gem, chance in cache[key]:
                combined[max(0, left - hp_t + live_hp), consumed, gem] += chance
            projected[projection] = tuple((left, consumed, gem, chance)
                                          for (left, consumed, gem), chance in sorted(combined.items()))
        return projected[projection]

    def targets(hp, u) -> list[int]:
        action, kind = acts[u], move_data[u].get("target", "normal")
        foes = [i for i in range(len(mons)) if sides[i] != sides[u] and hp[i] > 0]
        if kind == "allAdjacentFoes":
            return foes
        if kind == "allAdjacent":
            return foes + [i for i in range(len(mons)) if sides[i] == sides[u] and i != u and hp[i] > 0]
        if kind not in SINGLE_TARGET or "target" not in action:
            return []
        t = pos.get(tuple(action["target"]))
        if t is None:
            raise VGCError(f"no active at {action['target']}")
        if hp[t] > 0:
            return [t]
        return foes[:1] if sides[t] != sides[u] else []   # a fainted foe: the move goes to the other foe

    def priority_blocked(u, t, priority, hp, used):
        if priority <= 0:
            return False
        target = replace(mons[t], item=None) if used[t] else mons[t]
        return mechanics.priority_block_reason(
            priority=priority, attacker_ability=mons[u].ability,
            defending_abilities=tuple(mons[i].ability for i in side_members[sides[t]] if hp[i]),
            terrain=context.terrain, target_grounded=mechanics.is_grounded(target),
            target_is_ally=sides[u] == sides[t],
        ) is not None

    def act(current: dict[tuple, int], u: int, pending: frozenset[int], later_turn: bool) -> tuple[dict[tuple, int], int]:
        """One action on every state. Weights are integers over a denominator common to the whole step."""
        # Pass 1: the damage results this step needs, and a denominator every outcome probability divides.
        plans = {}
        for state, weight in current.items():
            hp, used, _, flinched, _, timers = state
            if not weight or not hp[u] or u in flinched:
                continue
            plans[state] = []
            if status[u] == "slp" and timers[u] > 1:
                continue
            aimed = targets(hp, u)
            priority = priorities[u][hp[u] == max_hp[u]]
            if (aimed and aimed[0] not in redirectors.get(u, ())
                    and any(hp[i] for i in redirectors.get(u, ()))):
                damage_limitations.add(f"ability redirection not applied: {acts[u]['move']}")
                return {}, 1
            field = (*context.field_abilities, *(mon.ability for i, mon in enumerate(mons)
                                                 if hp[i] > 0 and mon.ability))
            later = later_turn or any(hp[i] for i in pending)
            plans[state] = [
                (t, damage(u, t, hp[u], hp[t], used[u], used[t], len(aimed), field,
                           None if status[t] in {"slp", "frz"} and not timers[t] else status[t], later))
                for t in aimed if not priority_blocked(u, t, priority, hp, used)
            ]
            if damage_limitations:
                return {}, 1
        outcome_den = math.lcm(1, *(p.denominator for plan in plans.values() for _, outs in plan
                                    for _, _, _, p in outs))
        flinch_den = math.lcm(*(flinch_chance[(u, t)][0].denominator for t in range(len(mons))))
        per_target = outcome_den * flinch_den
        widest = max((len(plan) for plan in plans.values()), default=0)
        status_den = math.lcm(full_para.denominator, thaw.denominator)
        step_den = status_den * per_target ** widest
        flinch_w = {t: tuple(x.numerator * (flinch_den // x.denominator) for x in flinch_chance[(u, t)])
                    for t in range(len(mons))}
        scaled_cache: dict[int, tuple] = {}

        def scale(outcomes):
            key = id(outcomes)
            if key not in scaled_cache:
                scaled_cache[key] = tuple((left, consumed, gem, p.numerator * (outcome_den // p.denominator)) for left, consumed, gem, p in outcomes)
            return scaled_cache[key]

        # Pass 2: integer weights.
        nxt: dict[tuple, int] = defaultdict(int)
        for state, w in current.items():
            if state not in plans:   # fainted or flinched: no action
                nxt[state] += w * step_den
                continue
            hp, used, acted, flinched, paralyzed, timers = state
            moving = []
            for may_move, fully_paralyzed, timer, probability in status_branches(u, timers[u]):
                weight = probability.numerator * (status_den // probability.denominator)
                next_timers = timers[:u] + (timer,) + timers[u + 1:]
                if may_move:
                    moving.append((weight, next_timers))
                else:
                    par = paralyzed | {u} if fully_paralyzed else paralyzed
                    nxt[(hp, used, acted, flinched, par, next_timers)] += w * weight * per_target ** widest
            if not moving:
                continue
            branches = [(hp, used, flinched, 1)]
            for t, outcomes in plans[state]:
                f_w, keep_w = flinch_w[t]
                flinch_possible = f_w and t in pending
                scaled = scale(outcomes)
                step = []
                for hp_b, used_b, fl_b, q in branches:
                    for left, consumed, gem, ow in scaled:
                        qp = q * ow
                        hit = left != hp_b[t] or consumed
                        used_t = used_b[t] or consumed
                        hp2 = hp_b[:t] + (left,) + hp_b[t + 1:]
                        used2 = used_b[:t] + (used_t,) + used_b[t + 1:]
                        if gem:
                            used2 = used2[:u] + (True,) + used2[u + 1:]
                        if flinch_possible and hit and left > 0 and t not in fl_b:
                            step.append((hp2, used2, fl_b | {t}, qp * f_w))
                            if keep_w:
                                step.append((hp2, used2, fl_b, qp * keep_w))
                        else:
                            step.append((hp2, used2, fl_b, qp * flinch_den))
                branches = step
            pad = per_target ** (widest - len(plans[state])) * w
            for hp_b, used_b, fl_b, q in branches:
                for move_w, next_timers in moving:
                    nxt[(hp_b, used_b, acted | {u}, fl_b, paralyzed, next_timers)] += q * pad * move_w
        if len(nxt) > MAX_STATES:
            raise VGCError(f"more than {MAX_STATES} states; reduce the horizon or the actions")
        return nxt, step_den

    start_hp = tuple(max_hp[i] if a.get("current_hp") is None else a["current_hp"] for i, a in enumerate(actives))
    counters = [((a["status_turns"], 1),) if a.get("status_turns") is not None else
                tuple(sleep_counts.items()) if status[i] == "slp" else
                ((int(rules["freeze_max_turns"]), 1),) if status[i] == "frz" else ((0, 1),)
                for i, a in enumerate(actives)]
    total = math.prod(sum(w for _, w in c) for c in counters)
    states = {
        (start_hp, (False,) * len(mons), frozenset(), frozenset(), frozenset(), tuple(t for t, _ in options)):
        math.prod(w for _, w in options)
        for options in product(*counters)
    }
    orders = _orders(engine, actives, acts, context)
    for turn in range(turns):
        grouped = defaultdict(dict)
        for state, w in states.items():
            hp, used, *_ = state
            # Turn order only needs fainted/full-HP flags and consumed items, rather than exact HP.
            hp_for_order = tuple(0 if value == 0 else maximum if value == maximum else 1
                                 for value, maximum in zip(hp, max_hp))
            key = (hp_for_order, used) if turn else None
            grouped[key][state] = w
        results = []
        for key, group in grouped.items():
            current_orders = orders
            if key is not None:
                hp_for_order, used = key
                next_actives = [dict(a, pokemon=replace(mons[i], item=None) if used[i] else mons[i],
                                     current_hp=hp_for_order[i], item_consumed=used[i])
                                for i, a in enumerate(actives)]
                current_orders = _orders(engine, next_actives, acts, context)
            for order, weight in current_orders:
                current: dict[tuple, int] = defaultdict(int)
                for (hp, used, _, _, _, timers), w in group.items():
                    current[(hp, used, frozenset(), frozenset(), frozenset(), timers)] += w * weight.numerator
                denominator = total * weight.denominator
                for index, u in enumerate(order):
                    current, step_den = act(current, u, frozenset(order[index + 1:]), turn + 1 < turns)
                    if damage_limitations:
                        return unsupported(damage_limitations)
                    denominator *= step_den
                results.append((current, denominator))
        total = math.lcm(*(den for _, den in results))
        states = defaultdict(int)
        for current, den in results:
            for state, w in current.items():
                if w:
                    states[state] += w * (total // den)

        if len(states) > MAX_STATES:
            raise VGCError(f"more than {MAX_STATES} states; reduce the horizon or the actions")
        if turn + 1 < turns:
            reasons = {reason for hp, used, *_ in states for reason in end_turn_limitations(hp, used)}
            if reasons:
                return unsupported(reasons)
    names = [f"{m.name} (side {sides[i]}, slot {actives[i]['slot']})" for i, m in enumerate(mons)]
    share = lambda test: _prob(Fraction(sum(w for state, w in states.items() if test(state)), total))
    summary = []
    for i, mon in enumerate(mons):
        hp_dist: dict[int, int] = defaultdict(int)
        for (hp, *_), w in states.items():
            hp_dist[hp[i]] += w
        summary.append({"name": mon.name, "side": sides[i], "slot": actives[i]["slot"], "max_hp": max_hp[i],
                        "hp": {k: str(Fraction(v, total)) for k, v in sorted(hp_dist.items())},
                        "fainted": _prob(Fraction(hp_dist.get(0, 0), total)),
                        "moved": share(lambda state: i in state[2]),
                        "flinched": share(lambda state: i in state[3]),
                        "fully_paralyzed": share(lambda state: i in state[4])})
    flinch_sets: dict[str, int] = defaultdict(int)
    for state, w in states.items():
        flinch_sets[" + ".join(names[i] for i in sorted(state[3]))] += w
    listed = [(state, Fraction(w, total)) for state, w in sorted(states.items(), key=lambda item: -item[1])[:200]]
    return {
        "analysis": {**analysis, "exactness": "EXACT", "unsupported": [], "states": len(states)},
        "orders": [{"order": [names[i] for i in order], "probability": str(w)} for order, w in orders],
        "actives": summary,
        "flinch_combinations": {key: str(Fraction(w, total)) for key, w in sorted(flinch_sets.items())},
        "states": [{"hp": list(hp), "moved": [names[i] for i in sorted(acted)],
                    "flinched": [names[i] for i in sorted(fl)], "fully_paralyzed": [names[i] for i in sorted(par)],
                    "probability": str(p)} for (hp, _, acted, fl, par, _), p in listed],
    }
