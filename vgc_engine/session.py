"""Identified, in-memory battle sessions built on explicit doubles state."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from uuid import uuid4

from .battle import BattleEngine, Pokemon
from .context import BattleContext
from .mechanics import MechanicsCatalog, mechanic_id
from .speed import order_actions
from .turn_state import DoublesState, SideState


@dataclass(frozen=True)
class MoveAction:
    side: int
    active_slot: int
    move: str
    target_side: int
    target_slot: int
    roll: str = "low"
    hits: int | None = None
    pivot_reserve_index: int | None = None


@dataclass
class BattleSession:
    """One mutable battle timeline, intentionally independent of transport/session storage."""

    session_id: str
    state: DoublesState
    context: BattleContext = field(default_factory=BattleContext)
    turn: int = 1
    events: list[dict[str, object]] = field(default_factory=list)
    regulation_id: str | None = None
    weather_turns_remaining: int | None = None
    terrain_turns_remaining: int | None = None
    mega_evolution_counts: dict[int, int] = field(default_factory=dict)
    once_per_battle: set = field(default_factory=set)   # (side, species, ability) of spent once-per-battle effects
    mechanics: MechanicsCatalog = field(default_factory=MechanicsCatalog, repr=False)

    @classmethod
    def create(
        cls, left_team: list[Pokemon], right_team: list[Pokemon], *,
        context: BattleContext | None = None, initial_active_count: int = 2,
        regulation_id: str | None = None,
    ) -> "BattleSession":
        """Create a session from already validated Pokémon builds.

        Teams may have fewer than two members for analysis fixtures. Initial
        entry Abilities are not auto-resolved because simultaneous lead ordering
        is a future turn-resolution concern.
        """
        if not left_team or not right_team:
            raise ValueError("both sides require at least one Pokémon")
        if initial_active_count not in (1, 2):
            raise ValueError("initial_active_count must be 1 or 2")

        def side(team: list[Pokemon]) -> SideState:
            count = min(initial_active_count, len(team))
            return SideState(active=list(team[:count]), reserve=list(team[count:]))

        session = cls(uuid4().hex, DoublesState((side(left_team), side(right_team))), context or BattleContext(),
                      regulation_id=regulation_id)
        session._activate_seeds()
        return session

    def _activate_seeds(self) -> None:
        # Seeds trigger on any holder, grounded or not (Showdown items.ts: no isGrounded check).
        for side in self.state.sides:
            for active in side.active:
                if active.fainted:
                    continue
                rule = self.mechanics.seed_rule(active.pokemon.item, self.context.terrain)
                if rule is None:
                    continue
                attribute = {"def": "defense_stage", "spd": "special_defense_stage"}[rule["stat"]]
                setattr(active, attribute, min(6, getattr(active, attribute) + int(rule["stages"])))
                item = active.pokemon.item
                active.pokemon.item = None
                active.item_consumed = True
                self.events.append({"kind": "item_consumed", "turn": self.turn,
                                    "item": item, "pokemon": active.pokemon.name, "effect": attribute})

    def _restore_negative_stages(self) -> None:
        attributes = ("attack_stage", "defense_stage", "special_attack_stage",
                      "special_defense_stage", "speed_stage")
        for side in self.state.sides:
            for active in side.active:
                if not self.mechanics.stage_restoration_item_rule(active.pokemon.item):
                    continue
                restored = [name for name in attributes if getattr(active, name) < 0]
                if not restored:
                    continue
                for name in restored:
                    setattr(active, name, 0)
                item = active.pokemon.item
                active.pokemon.item = None
                active.item_consumed = True
                self.events.append({"kind": "item_consumed", "turn": self.turn,
                                    "item": item, "pokemon": active.pokemon.name,
                                    "effect": "restore_negative_stages", "stages": restored})

    def _apply_entry_ability(self, pokemon: Pokemon) -> tuple[dict | None, dict | None]:
        """Start weather/terrain from an entry Ability (switch-in or Mega Evolution), then seeds."""
        weather = self.mechanics.resolve_entry_weather(pokemon.ability, pokemon.item)
        if weather is not None:
            self.context = replace(self.context, weather=str(weather["weather"]))
            self.weather_turns_remaining = int(weather["duration"])
        terrain = self.mechanics.resolve_entry_terrain(pokemon.ability, pokemon.item)
        if terrain is not None:
            self.context = replace(self.context, terrain=str(terrain["terrain"]))
            self.terrain_turns_remaining = int(terrain["duration"])
        self._activate_seeds()
        return weather, terrain

    def _slow_start_active(self, active) -> bool:
        return self.turn - active.entry_turn < 5

    def switch_in(self, side_index: int, active_slot: int, reserve_index: int) -> tuple[tuple[str, str, int], ...]:
        effects = self.state.switch_in(side_index, active_slot, reserve_index)
        self.state._side(side_index).active[active_slot].entry_turn = self.turn
        weather, terrain = self._apply_entry_ability(self.state._side(side_index).active[active_slot].pokemon)
        self._restore_negative_stages()
        event: dict[str, object] = {
            "kind": "switch", "turn": self.turn, "side": side_index, "active_slot": active_slot,
            "reserve_index": reserve_index, "effects": effects,
        }
        if weather is not None:
            event["weather"] = weather
        if terrain is not None:
            event["terrain"] = terrain
        self.events.append(event)
        return effects

    def mega_evolve(self, engine: BattleEngine, side_index: int, active_slot: int) -> dict[str, object]:
        active = self.state._side(side_index).active[active_slot]
        if active.fainted:
            raise ValueError("a fainted Pokémon cannot Mega Evolve")
        if not engine.regulation.allow_megas:
            raise ValueError("Mega Evolution is disabled in this regulation")
        used = self.mega_evolution_counts.get(side_index, 0)
        limit = engine.regulation.max_mega_count
        if limit is not None and used >= limit:
            raise ValueError(f"Mega Evolution limit exceeded in battle for side {side_index}: {used}/{limit}")
        before = active.pokemon
        active.pokemon = engine.mega_evolve(before)
        self.mega_evolution_counts[side_index] = used + 1
        event: dict[str, object] = {"kind": "mega_evolution", "turn": self.turn,
                                    "side": side_index, "active_slot": active_slot,
                                    "from": before.name, "to": active.pokemon.name,
                                    "ability": active.pokemon.ability}
        self.events.append(event)
        # The Mega's Ability activates on evolving, before any move (e.g. Electric Surge, Drought).
        weather, terrain = self._apply_entry_ability(active.pokemon)
        if weather is not None:
            event["weather"] = weather
        if terrain is not None:
            event["terrain"] = terrain
        boosts = self.state.apply_entry_boosts(side_index, active_slot, mega_evolution=True)
        if boosts:
            event["effects"] = boosts
        return event

    def _redirect(self, engine: BattleEngine, action: MoveAction, source, target):
        """Lightning Rod / Storm Drain draw single-target moves of their type from any other user."""
        move = engine.mechanics.move(action.move)
        move_type = str(move.get("type", ""))
        if move.get("category") == "Status" or move.get("target") not in {"normal", "any", "adjacentFoe"}:
            return None
        if engine.mechanics.redirecting_ability(target.pokemon.ability, move_type):
            return None
        for side_index, side in enumerate(self.state.sides):
            for slot, entry in enumerate(side.active):
                if entry is not source and not entry.fainted and \
                        engine.mechanics.redirecting_ability(entry.pokemon.ability, move_type):
                    return side_index, slot, entry
        return None

    def advance_turn(self) -> int:
        self.turn += 1
        event: dict[str, object] = {"kind": "turn", "turn": self.turn}
        for side in self.state.sides:
            for active in side.active:
                active.protected = False
                active.flinched = False
        if self.weather_turns_remaining is not None:
            self.weather_turns_remaining -= 1
            if self.weather_turns_remaining == 0:
                event["weather_expired"] = self.context.weather
                self.context = replace(self.context, weather=None)
                self.weather_turns_remaining = None
            else:
                event["weather_turns_remaining"] = self.weather_turns_remaining
        if self.terrain_turns_remaining is not None:
            self.terrain_turns_remaining -= 1
            if self.terrain_turns_remaining == 0:
                event["terrain_expired"] = self.context.terrain
                self.context = replace(self.context, terrain=None)
                self.terrain_turns_remaining = None
            else:
                event["terrain_turns_remaining"] = self.terrain_turns_remaining
        self.events.append(event)
        return self.turn

    def resolve_actions(self, engine: BattleEngine, actions: list[MoveAction]) -> tuple[dict[str, object], ...]:
        """Resolve declared actions in deterministic priority/Speed order.

        Randomness is never hidden: each action declares its low/high damage roll
        and may declare a legal multi-hit count. Two-turn moves release their
        stored target on a later turn. Protect is supported for blocking attacks;
        other unsupported status moves are rejected.
        """
        prepared = list(actions)
        for side_index, side in enumerate(self.state.sides):
            for active_slot, active in enumerate(side.active):
                if not active.charge_move or active.charge_started_turn is None or active.charge_started_turn >= self.turn:
                    continue
                target_side, target_slot = active.charge_target or (1 - side_index, 0)
                forced = MoveAction(side_index, active_slot, active.charge_move, target_side, target_slot)
                for index, declared in enumerate(prepared):
                    if (declared.side, declared.active_slot) == (side_index, active_slot):
                        prepared[index] = replace(forced, roll=declared.roll, hits=declared.hits)
                        break
                else:
                    prepared.append(forced)
        if not prepared:
            raise ValueError("at least one action is required")
        if len({(action.side, action.active_slot) for action in prepared}) != len(prepared):
            raise ValueError("an active Pokémon may declare only one action per resolution")

        def actor(action: MoveAction):
            return self.state._side(action.side).active[action.active_slot]

        action_by_position = {(action.side, action.active_slot): action for action in prepared}
        ordered = order_actions(engine, [
            {"pokemon": actor(action).pokemon, "side": action.side, "slot": action.active_slot,
             "move": action.move, "item_consumed": actor(action).item_consumed,
             "current_hp": actor(action).current_hp, "speed_stage": actor(action).speed_stage,
             "status": actor(action).status, "slow_start_active": self._slow_start_active(actor(action))}
            for action in prepared], replace(self.context, field_abilities=(
                *self.context.field_abilities, *(active.pokemon.ability for side in self.state.sides
                                                 for active in side.active if not active.fainted and active.pokemon.ability),
            ))) if len(prepared) >= 2 else None
        ordered_actions = ([action_by_position[(row["side"], row["slot"])] for row in ordered]
                           if ordered is not None else prepared)

        def apply_self_changes(source, damage: dict[str, object]) -> None:
            for stat, change in dict(damage["attacker_stage_changes"]).items():
                attribute = {
                    "atk": "attack_stage", "def": "defense_stage", "spa": "special_attack_stage",
                    "spd": "special_defense_stage", "spe": "speed_stage",
                }[str(stat)]
                setattr(source, attribute, max(-6, min(6, getattr(source, attribute) + int(change))))

        resolved: list[dict[str, object]] = []
        interrupted_charges: set[tuple[int, int]] = set()
        for action in ordered_actions:
            source = actor(action)
            target = self.state._side(action.target_side).active[action.target_slot]
            action_rules = engine.mechanics.move_action_rules(action.move)
            pivot_rule = next((rule for rule in action_rules if rule["effect"] == "pivot_after_target_stat_drop"), None)
            self_faint_rule = next((rule for rule in action_rules if rule["effect"] == "self_faint"), None)
            if source.fainted:
                resolved.append({"side": action.side, "move": action.move, "skipped": "source fainted"})
                continue
            if "commanding" in source.volatiles:
                event = {"kind": "move", "turn": self.turn, "side": action.side, "move": action.move,
                         "skipped": "commanding (Commander)"}
                self.events.append(event)
                resolved.append(event)
                continue
            if "commanding" in target.volatiles:
                event = {"kind": "move", "turn": self.turn, "side": action.side, "move": action.move,
                         "target_side": action.target_side, "target_slot": action.target_slot,
                         "skipped": "target commanding (Commander)", "damage": 0}
                self.events.append(event)
                resolved.append(event)
                continue
            if (action.side, action.active_slot) in interrupted_charges:
                event = {"kind": "move", "turn": self.turn, "side": action.side,
                         "move": action.move, "skipped": "charge interrupted"}
                self.events.append(event)
                resolved.append(event)
                continue
            if source.status in {"slp", "frz"} or source.flinched:
                reason = "flinched" if source.flinched else "asleep" if source.status == "slp" else "frozen"
                event = {"kind": "move", "turn": self.turn, "side": action.side,
                         "move": action.move, "skipped": reason,
                         "charging_preserved": bool(source.charge_move)}
                self.events.append(event)
                resolved.append(event)
                continue
            if source.charge_move and source.charge_started_turn == self.turn:
                event = {"kind": "move", "turn": self.turn, "side": action.side,
                         "move": action.move, "skipped": "already charging this turn"}
                self.events.append(event)
                resolved.append(event)
                continue
            if source.choice_lock and source.choice_lock != action.move and \
                    engine.mechanics.is_choice_item(source.pokemon.item):
                raise ValueError(f"{source.pokemon.name} is locked into {source.choice_lock} by {source.pokemon.item}")
            if engine.mechanics.is_choice_item(source.pokemon.item):
                source.choice_lock = action.move
            move_metadata = engine.mechanics.move(action.move)
            if move_metadata.get("volatileStatus") == "protect" and move_metadata.get("target") == "self":
                if action.move not in engine.legal_moves(source.pokemon.name):
                    raise ValueError(f"{source.pokemon.name} cannot use {action.move}")
                source.protected = True
                event = {"kind": "move", "turn": self.turn, "side": action.side,
                         "move": action.move, "protected": True, "damage": 0}
                self.events.append(event)
                resolved.append(event)
                continue
            if action.pivot_reserve_index is not None and pivot_rule is None:
                raise ValueError("pivot_reserve_index is only valid for a pivot move")
            reserve = self.state._side(action.side).reserve
            if action.pivot_reserve_index is not None and not 0 <= action.pivot_reserve_index < len(reserve):
                raise ValueError("pivot_reserve_index is unavailable")
            if (action.pivot_reserve_index is not None
                    and getattr(reserve[action.pivot_reserve_index], "fainted", False)):
                raise ValueError("a fainted reserve Pokémon cannot switch in")
            if self_faint_rule is not None:
                blockers = {mechanic_id(ability) for ability in self_faint_rule.get("blocked_by_abilities", ())}
                if any(not entry.fainted and mechanic_id(entry.pokemon.ability) in blockers
                       for side in self.state.sides for entry in side.active):
                    event = {"kind": "move", "turn": self.turn, "side": action.side,
                             "move": action.move, "skipped": "Damp", "action_rules": (self_faint_rule["name"],)}
                    self.events.append(event)
                    resolved.append(event)
                    continue
            redirector = self._redirect(engine, action, source, target)
            if redirector is not None:
                action, target = replace(action, target_side=redirector[0], target_slot=redirector[1]), redirector[2]
            retargeted = False
            if target.fainted and source.charge_move and source.charge_started_turn < self.turn:
                alternatives = self.state._side(action.target_side).active
                slot = next((index for index, active in enumerate(alternatives) if not active.fainted), None)
                if slot is not None:
                    action = replace(action, target_slot=slot)
                    target = alternatives[slot]
                    retargeted = True
            if target.fainted:
                event = {"kind": "move", "turn": self.turn, "side": action.side,
                         "move": action.move, "skipped": "target fainted"}
                if source.charge_move:
                    source.charge_move = source.charge_target = source.charge_started_turn = None
                    event["charge_released"] = True
                if self_faint_rule is not None:
                    source.current_hp = 0
                    event.update({"self_fainted": True, "self_hp": 0,
                                  "action_rules": (self_faint_rule["name"],)})
                self.events.append(event)
                resolved.append(event)
                continue
            priority = engine.mechanics.move_priority(
                action.move, source.pokemon.ability, at_full_hp=source.current_hp >= source.pokemon.stat("hp"))
            blocker = engine.mechanics.priority_block_reason(
                priority=priority, attacker_ability=source.pokemon.ability,
                defending_abilities=tuple(entry.pokemon.ability for entry in self.state._side(action.target_side).active
                                          if not entry.fainted),
                terrain=self.context.terrain, target_grounded=engine.mechanics.is_grounded(target.pokemon),
                target_is_ally=action.side == action.target_side,
            )
            if blocker:
                event = {"kind": "move", "turn": self.turn, "side": action.side, "move": action.move,
                         "target_side": action.target_side, "target_slot": action.target_slot,
                         "skipped": blocker}
                self.events.append(event)
                resolved.append(event)
                continue
            if action.roll not in {"low", "high"}:
                raise ValueError("roll must be 'low' or 'high'")
            move_data = engine.legal_moves(source.pokemon.name).get(action.move)
            if not move_data:
                raise ValueError(f"{source.pokemon.name} cannot resolve non-damaging move {action.move!r}")
            target_drops = engine.mechanics.on_hit_stage_changes(action.move)
            if move_data.get("category") == "Other":
                if not target_drops:
                    raise ValueError(f"{source.pokemon.name} cannot resolve non-damaging move {action.move!r}")
                stage_events = []
                for stat, change in target_drops.items():
                    if change < 0:
                        stage_events.extend(self.state.apply_stat_drop(
                            target, stat, -change, action.side, target_side=action.target_side,
                            source_state=source, cause=action.move))
                self._restore_negative_stages()
                successful_drop = any(event[0] == action.move for event in stage_events)
                available_reserve = any(not getattr(entry, "fainted", False) for entry in reserve)
                pivot_pending = bool(pivot_rule and successful_drop and available_reserve)
                event = {"kind": "move", "turn": self.turn, "side": action.side, "move": action.move,
                         "target_side": action.target_side, "target_slot": action.target_slot,
                         "damage": 0, "stage_events": tuple(stage_events),
                         "pivot_pending": pivot_pending,
                         "action_rules": (pivot_rule["name"],) if pivot_rule else ()}
                self.events.append(event)
                if pivot_pending and action.pivot_reserve_index is not None:
                    self.switch_in(action.side, action.active_slot, action.pivot_reserve_index)
                    event["pivot_pending"] = False
                    event["pivot_resolved"] = True
                    event["pivot_reserve_index"] = action.pivot_reserve_index
                resolved.append(event)
                continue
            field_abilities = tuple(active.pokemon.ability for side in self.state.sides
                                    for active in side.active if not active.fainted and active.pokemon.ability)
            context = replace(self.context, field_abilities=field_abilities,
                              attacker_status=source.status, defender_status=target.status,
                              attacker_flash_fire="flash_fire" in source.volatiles,
                              attacker_slow_start_active=self._slow_start_active(source),
                              defender_slow_start_active=self._slow_start_active(target),
                              attacker_defense_stage=source.defense_stage,
                              attacker_attack_stage=source.attack_stage,
                              attacker_special_attack_stage=source.special_attack_stage,
                              attacker_special_defense_stage=source.special_defense_stage,
                              defender_attack_stage=target.attack_stage,
                              defender_defense_stage=target.defense_stage,
                              defender_special_attack_stage=target.special_attack_stage,
                              defender_special_defense_stage=target.special_defense_stage,
                              attacker_speed_stage=source.speed_stage, defender_speed_stage=target.speed_stage)
            move_target = engine.mechanics.move(action.move).get("target")
            if move_target == "allAdjacentFoes":
                targets_alive = sum(not entry.fainted for entry in self.state._side(1 - action.side).active)
            elif move_target == "allAdjacent":
                targets_alive = sum(not entry.fainted for side in self.state.sides for entry in side.active) - 1
            else:
                targets_alive = sum(not entry.fainted for entry in self.state._side(action.target_side).active)
            releasing_charge = bool(source.charge_move and source.charge_started_turn is not None
                                     and source.charge_started_turn < self.turn)
            charged_target_hit = (engine.mechanics.charged_target_hit(
                target.charge_move, action.move, source.pokemon.ability, target.pokemon.ability)
                if target.charge_move else {"can_hit": True, "multiplier": 1.0, "rule": None})
            damage = engine.damage(source.pokemon, target.pokemon, action.move,
                                    targets_alive=targets_alive, defender_current_hp=target.current_hp,
                                    base_power_multiplier=(charged_target_hit["multiplier"]
                                                           if charged_target_hit["can_hit"] else 1.0),
                                    context=context, charge_state="charged" if releasing_charge else "fresh")
            apply_self_changes(source, damage)
            for ability in damage["defender_ability_rules"]:
                volatile = engine.mechanics.volatile_set_on_hit(ability)
                if volatile and not (target.protected and not move_metadata.get("breaksProtect")):
                    target.volatiles.add(volatile)
            if damage["consumed_item"]:
                source.pokemon.item = None
                source.item_consumed = True
            if damage["charging"]:
                source.charge_move = action.move
                source.charge_target = (action.target_side, action.target_slot)
                source.charge_started_turn = self.turn
                event = {"kind": "move", "turn": self.turn, "side": action.side,
                         "move": action.move, "target_side": action.target_side,
                         "target_slot": action.target_slot, "charging": True, "damage": 0,
                         "charge_boost": damage["charge_boost"],
                         "charge_rules": damage["charge_rules"],
                         "self_boost_rules": damage["self_boost_rules"]}
                self.events.append(event)
                resolved.append(event)
                continue
            if not charged_target_hit["can_hit"]:
                event = {"kind": "move", "turn": self.turn, "side": action.side,
                         "move": action.move, "target_side": action.target_side,
                         "target_slot": action.target_slot, "skipped": "target semi-invulnerable",
                         "damage": 0, "target_charge_rule": charged_target_hit["rule"],
                         "charge_rules": damage["charge_rules"],
                         "self_boost_rules": damage["self_boost_rules"]}
                if damage["consumed_item"]:
                    event["consumed_item"] = damage["consumed_item"]
                if releasing_charge:
                    source.charge_move = source.charge_target = source.charge_started_turn = None
                    event["charge_released"] = True
                self.events.append(event)
                resolved.append(event)
                continue
            breaks_protect = bool(target.protected and move_metadata.get("breaksProtect"))
            if breaks_protect:
                target.protected = False
            if target.protected:
                event = {"kind": "move", "turn": self.turn, "side": action.side,
                         "move": action.move, "target_side": action.target_side,
                         "target_slot": action.target_slot, "blocked_by": "Protect", "damage": 0,
                         "charge_rules": damage["charge_rules"],
                         "self_boost_rules": damage["self_boost_rules"]}
                if damage["consumed_item"]:
                    event["consumed_item"] = damage["consumed_item"]
                if releasing_charge:
                    source.charge_move = source.charge_target = source.charge_started_turn = None
                    event["charge_released"] = True
                self.events.append(event)
                resolved.append(event)
                continue
            hits = action.hits if action.hits is not None else int(damage["min_hits"])
            if not int(damage["min_hits"]) <= hits <= int(damage["max_hits"]):
                raise ValueError(f"hits must be between {damage['min_hits']} and {damage['max_hits']}")
            hit_damage = [int(hit[action.roll]) for hit in damage["per_hit"][:hits]]
            dealt = min(target.current_hp, sum(hit_damage))
            if damage["survives_with"] == "Focus Sash" and dealt >= target.current_hp:
                dealt = target.current_hp - 1
            hp_before_hit = target.current_hp
            target.current_hp -= dealt
            interrupted_charge = None
            if dealt and target.charge_move:
                target_charge_rule = engine.mechanics.charge_move_rule(target.charge_move)
                if mechanic_id(action.move) in target_charge_rule.get("interrupt_on_hit", ()):
                    interrupted_charge = target.charge_move
                    target.charge_move = target.charge_target = target.charge_started_turn = None
                    interrupted_charges.add((action.target_side, action.target_slot))
            attacker_consumed_item = None
            if dealt and damage["attacker_consumed_on_hit"]:
                attacker_consumed_item = source.pokemon.item
                source.pokemon.item = None
                source.item_consumed = True
            consumed_item = None
            if dealt and (damage["item_damage_rules"] or damage["survives_with"] == "Focus Sash"
                          or self.mechanics.hit_consumed_item_rule(target.pokemon.item)):
                consumed_item = target.pokemon.item
                target.pokemon.item = None
                target.item_consumed = True
            berry = self.mechanics.healing_berry_rule(target.pokemon.item)
            if berry and 0 < target.current_hp <= int(target.pokemon.stat("hp") * float(berry["hp_threshold"])):
                consumed_item = target.pokemon.item
                target.pokemon.item = None
                target.item_consumed = True
                target.current_hp = min(target.pokemon.stat("hp"), target.current_hp +
                                        int(target.pokemon.stat("hp") * float(berry["heal_fraction"])))
            if damage["per_hit_state_rules"] and target.current_hp > 0:
                if "Stamina" in damage["per_hit_state_rules"]:
                    target.defense_stage = min(6, target.defense_stage + hits)
                elif "Weak Armor" in damage["per_hit_state_rules"]:
                    target.defense_stage = max(-6, target.defense_stage - hits)
                    target.speed_stage = min(6, target.speed_stage + 2 * hits)
            stage_events = []
            if dealt and target.current_hp > 0:
                stage_events.extend(self.state.raise_stages(
                    target, damage["defender_on_damage_stage_changes"], str(target.pokemon.ability)))
                if self.mechanics.ability_rules("on_hit_type_change_rules", target.pokemon.ability) \
                        and target.pokemon.types != (damage["move_type"],):
                    target.pokemon = replace(target.pokemon, types=(str(damage["move_type"]),))
                    stage_events.append((str(target.pokemon.ability), target.pokemon.name, 0))
            if dealt and target.current_hp == 0 and source.current_hp > 0:
                for rule in self.mechanics.ability_rules("on_ko_boost_rules", source.pokemon.ability):
                    key = (action.side, source.pokemon.name, source.pokemon.ability)
                    if rule.get("once_per_battle") and key in self.once_per_battle:
                        continue
                    self.once_per_battle.add(key)
                    stage_events.extend(self.state.raise_stages(source, rule["boosts"], str(source.pokemon.ability)))
            if target.current_hp > 0:
                target.attack_stage = int(damage["defender_attack_stage_after"])
                target.special_attack_stage = int(damage["defender_special_attack_stage_after"])
                for stat, change in (target_drops if dealt else {}).items():
                    if change < 0:
                        stage_events.extend(self.state.apply_stat_drop(
                            target, stat, -change, action.side, target_side=action.target_side,
                            source_state=source, cause=action.move))
                self._restore_negative_stages()
            for rule in self.mechanics.item_rules("hit_reaction_item_rules", target.pokemon.item):
                if dealt and target.current_hp > 0 and (
                        not rule.get("requires_super_effective") or float(damage["effectiveness"]) > 1):
                    item = target.pokemon.item
                    stage_events.extend(self.state.raise_stages(target, rule["boosts"], str(item)))
                    if rule.get("consumed"):
                        target.pokemon.item = None
                        target.item_consumed = True
                        consumed_item = item
            for stat, change in self.mechanics.self_stage_drops(action.move).items():
                if change < 0:
                    stage_events.extend(self.state.apply_stat_drop(
                        source, stat, -change, action.side, target_side=action.side,
                        source_state=source, cause=action.move))
            event = {"kind": "move", "turn": self.turn, "side": action.side, "move": action.move,
                      "target_side": action.target_side, "target_slot": action.target_slot,
                      "roll": action.roll, "hits": hits, "damage": dealt, "target_hp": target.current_hp,
                      "fainted": target.fainted, "stage_events": tuple(stage_events)}
            if charged_target_hit["rule"]:
                event["target_charge_rule"] = charged_target_hit["rule"]
                event["target_charge_multiplier"] = charged_target_hit["multiplier"]
            if breaks_protect:
                event["broke_protect"] = True
                event["charge_rules"] = tuple(damage["charge_rules"]) + ("breaks_protect",)
            if interrupted_charge:
                event["interrupted_charge"] = interrupted_charge
                event["target_charge_rule"] = f"{charged_target_hit['rule']}:interrupted"
            if engine.mechanics.charge_move_rule(action.move):
                event.update(charge_rules=tuple(event.get("charge_rules", damage["charge_rules"])),
                              self_boost_rules=damage["self_boost_rules"],
                              charge_boost=damage["charge_boost"])
            if retargeted:
                event["retargeted"] = True
            if redirector is not None:
                event["redirected_by"] = target.pokemon.ability
            exit_fraction = engine.mechanics.emergency_exit_fraction(target.pokemon.ability)
            if exit_fraction and target.current_hp > 0 and any(
                    not getattr(entry, "fainted", False) for entry in self.state._side(action.target_side).reserve):
                threshold = target.pokemon.stat("hp") * exit_fraction
                if hp_before_hit > threshold >= target.current_hp:
                    event["emergency_exit_pending"] = True   # the caller chooses the replacement
            if releasing_charge:
                source.charge_move = source.charge_target = source.charge_started_turn = None
                event["charge_released"] = True
            if damage["consumed_item"]:
                event["consumed_item"] = damage["consumed_item"]
            if consumed_item:
                event["consumed_item"] = consumed_item
            if attacker_consumed_item:
                event["attacker_consumed_item"] = attacker_consumed_item
            if self_faint_rule is not None:
                source.current_hp = 0
                event.update({"self_fainted": True, "self_hp": 0,
                              "action_rules": (self_faint_rule["name"],)})
            self.events.append(event)
            resolved.append(event)
        return tuple(resolved)

    def snapshot(self, include_events: bool = True) -> dict[str, object]:
        """Return JSON-safe public state without exposing implementation objects."""
        def side_snapshot(side: SideState) -> dict[str, object]:
            return {
                "active": [entry.pokemon.name for entry in side.active],
                "reserve": [entry.name for entry in side.reserve],
                "stages": [{"attack": entry.attack_stage, "defense": entry.defense_stage,
                            "special_attack": entry.special_attack_stage,
                            "special_defense": entry.special_defense_stage,
                            "speed": entry.speed_stage} for entry in side.active],
                "volatiles": [sorted(entry.volatiles) for entry in side.active],
                "charging": [{"move": entry.charge_move,
                              "target": entry.charge_target,
                              "started_turn": entry.charge_started_turn}
                             if entry.charge_move else None for entry in side.active],
                "hp": [{"current": entry.current_hp, "max": entry.pokemon.stat("hp")} for entry in side.active],
            }
        field_state = asdict(self.context)
        field_state["weather_turns_remaining"] = self.weather_turns_remaining
        field_state["terrain_turns_remaining"] = self.terrain_turns_remaining
        result = {"session_id": self.session_id, "regulation_id": self.regulation_id,
                "turn": self.turn, "field": field_state,
                "sides": [side_snapshot(side) for side in self.state.sides],
                "event_count": len(self.events)}
        if include_events:
            result["events"] = list(self.events)
        return result
