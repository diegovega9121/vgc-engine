"""Small, explicit doubles state machine for switch-driven public effects.

This is intentionally not a full battle simulator. It owns active/reserve
placement and permanent-in-play stat stages so a caller can chain public turn
events without teaching ``BattleEngine.damage`` about teams or switching.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .battle import Pokemon
from .mechanics import MechanicsCatalog, mechanic_id

STAGE_ATTRIBUTES = {"atk": "attack_stage", "def": "defense_stage", "spa": "special_attack_stage",
                    "spd": "special_defense_stage", "spe": "speed_stage"}


@dataclass
class ActivePokemon:
    pokemon: Pokemon
    current_hp: int | None = None
    attack_stage: int = 0
    defense_stage: int = 0
    special_attack_stage: int = 0
    special_defense_stage: int = 0
    speed_stage: int = 0
    status: str | None = None
    item_consumed: bool = False
    charge_move: str | None = None
    charge_target: tuple[int, int] | None = None
    charge_started_turn: int | None = None
    protected: bool = False
    flinched: bool = False
    volatiles: set[str] = field(default_factory=set)   # cleared on switch-out, kept through Mega Evolution
    entry_turn: int = 1   # session turn this Pokemon entered (Slow Start's five turns)
    choice_lock: str | None = None   # move a Choice item holder is locked into

    def __post_init__(self) -> None:
        if self.current_hp is None:
            self.current_hp = self.pokemon.stat("hp")
        if not 0 <= self.current_hp <= self.pokemon.stat("hp"):
            raise ValueError("current_hp must be within the Pokémon's HP range")

    @property
    def fainted(self) -> bool:
        return self.current_hp == 0

    @property
    def name(self) -> str:
        return self.pokemon.name


@dataclass
class SideState:
    active: list[Pokemon | ActivePokemon] = field(default_factory=list)
    reserve: list[Pokemon | ActivePokemon] = field(default_factory=list)

    def __post_init__(self) -> None:
        if len(self.active) > 2:
            raise ValueError("a doubles side can have at most two active Pokémon")
        self.active = [entry if isinstance(entry, ActivePokemon) else ActivePokemon(entry) for entry in self.active]


@dataclass
class DoublesState:
    """Two sides of up to two active Pokémon, plus explicit reserves."""

    sides: tuple[SideState, SideState]
    mechanics: MechanicsCatalog = field(default_factory=MechanicsCatalog)

    def __post_init__(self) -> None:
        if len(self.sides) != 2:
            raise ValueError("DoublesState requires exactly two sides")

    def switch_in(self, side_index: int, active_slot: int, reserve_index: int) -> tuple[tuple[str, str, int], ...]:
        """Replace an active slot with a reserve Pokémon and run its entry Ability."""
        side = self._side(side_index)
        if not 0 <= active_slot < len(side.active):
            raise ValueError(f"active slot {active_slot} is unavailable")
        if not 0 <= reserve_index < len(side.reserve):
            raise ValueError(f"reserve slot {reserve_index} is unavailable")
        outgoing = side.active[active_slot]
        incoming = side.reserve[reserve_index]
        if isinstance(incoming, ActivePokemon) and incoming.fainted:
            raise ValueError("a fainted reserve Pokémon cannot switch in")
        side.reserve.pop(reserve_index)
        side.reserve.append(outgoing)
        side.active[active_slot] = (ActivePokemon(incoming.pokemon, current_hp=incoming.current_hp,
                                                  status=incoming.status, item_consumed=incoming.item_consumed)
                                    if isinstance(incoming, ActivePokemon) else ActivePokemon(incoming))
        return self.apply_switch_in_ability(side_index, active_slot)

    def apply_switch_in_ability(self, side_index: int, active_slot: int) -> tuple[tuple[str, str, int], ...]:
        """Apply supported public entry effects and return an auditable event trace."""
        side = self._side(side_index)
        if not 0 <= active_slot < len(side.active):
            raise ValueError(f"active slot {active_slot} is unavailable")
        source = side.active[active_slot]
        events: list[tuple[str, str, int]] = []
        for rule in self.mechanics.entry_stat_drops(source.pokemon.ability):
            if rule["target"] != "opponents":
                raise ValueError(f"Unsupported entry stat-drop target {rule['target']!r}")
            for target in self._side(1 - side_index).active:
                dropped = self.apply_stat_drop(target, rule["stat"], int(rule["stages"]), side_index,
                                               target_side=1 - side_index, source_state=source,
                                               cause=rule["name"])
                events.extend(dropped)
                for item_rule in self.mechanics.item_rules("intimidate_reaction_item_rules", target.pokemon.item):
                    if dropped and mechanic_id(item_rule["trigger"]) == mechanic_id(rule["name"]):
                        item = target.pokemon.item
                        events.extend(self.raise_stages(target, item_rule["boosts"], str(item)))
                        if item_rule.get("consumed"):
                            target.pokemon.item = None
                            target.item_consumed = True
        return tuple(events) + self.apply_entry_boosts(side_index, active_slot)

    def raise_stages(self, state: ActivePokemon, boosts: dict, cause: str) -> tuple[tuple[str, str, int], ...]:
        events = []
        for stat, stages in boosts.items():
            attribute = STAGE_ATTRIBUTES[stat]
            setattr(state, attribute, max(-6, min(6, getattr(state, attribute) + int(stages))))
            events.append((cause, state.pokemon.name, getattr(state, attribute)))
        return tuple(events)

    def apply_entry_boosts(self, side_index: int, active_slot: int,
                           *, mega_evolution: bool = False) -> tuple[tuple[str, str, int], ...]:
        """Entry boosts from engine_rules entry_boost_rules (Special Order, Download, Costar, Commander)."""
        side = self._side(side_index)
        source = side.active[active_slot]
        allies = [entry for slot, entry in enumerate(side.active) if slot != active_slot and not entry.fainted]
        foes = [entry for entry in self._side(1 - side_index).active if not entry.fainted]
        events: list[tuple[str, str, int]] = []
        rules = list(self.mechanics.ability_rules("entry_boost_rules", source.pokemon.ability))
        # Dondozo entering beside a Commander ally triggers the ally's Commander.
        for ally in allies:
            for rule in self.mechanics.ability_rules("entry_boost_rules", ally.pokemon.ability):
                if rule["effect"] == "commander" and not mega_evolution:
                    events.extend(self._commander(ally, source, rule))
        for rule in rules:
            if mega_evolution and not rule.get("on_mega_evolution"):
                continue
            cause = source.pokemon.ability
            if rule["effect"] == "self_boost":
                events.extend(self.raise_stages(source, rule["boosts"], cause))
            elif rule["effect"] == "download" and foes:
                stage = lambda value: (2 + value) / 2 if value >= 0 else 2 / (2 - value)
                defense = sum(int(foe.pokemon.stat("def") * stage(foe.defense_stage)) for foe in foes)
                special = sum(int(foe.pokemon.stat("spd") * stage(foe.special_defense_stage)) for foe in foes)
                boosts = rule["when_defense_not_higher"] if defense >= special else rule["otherwise"]
                events.extend(self.raise_stages(source, boosts, cause))
            elif rule["effect"] == "copy_ally_stages" and allies:
                for attribute in STAGE_ATTRIBUTES.values():
                    setattr(source, attribute, getattr(allies[0], attribute))
                events.append((cause, source.pokemon.name, 0))
            elif rule["effect"] == "commander":
                for ally in allies:
                    events.extend(self._commander(source, ally, rule))
        return tuple(events)

    def _commander(self, commander: ActivePokemon, ally: ActivePokemon, rule: dict) -> tuple[tuple[str, str, int], ...]:
        species = {mechanic_id(name) for name in rule["ally_species"]}
        base = ally.pokemon.name.removeprefix("Mega ").split(" (")[0]
        if mechanic_id(base) not in species or "commanding" in commander.volatiles or "commanded" in ally.volatiles:
            return ()
        commander.volatiles.add("commanding")
        ally.volatiles.add("commanded")
        return self.raise_stages(ally, rule["ally_boosts"], commander.pokemon.ability)

    def apply_stat_drop(self, target_state: ActivePokemon, stat: str, stages: int, source_side: int,
                        *, target_side: int, source_state: ActivePokemon | None = None,
                        cause: str = "stat_drop", allow_reflect: bool = True) -> tuple[tuple[str, str, int], ...]:
        """Apply a stage drop and its data-declared ability reaction, preserving a trace."""
        if stat not in STAGE_ATTRIBUTES or stages <= 0:
            raise ValueError("stat must be a supported stat and stages must be positive")
        self._side(source_side)
        self._side(target_side)
        opposing = source_side != target_side
        ability = target_state.pokemon.ability
        rules = self.mechanics.stat_drop_ability_rules(ability)
        events: list[tuple[str, str, int]] = []
        for rule in rules:
            effect = rule["effect"]
            if rule.get("trigger") and mechanic_id(cause) != mechanic_id(rule["trigger"]):
                continue
            if effect == "immune" and (not rule.get("stats") or stat in rule["stats"]):
                return ()
            if effect == "boost_instead":
                attribute = STAGE_ATTRIBUTES[rule["stat"]]
                setattr(target_state, attribute, min(6, getattr(target_state, attribute) + int(rule["stages"])))
                return ((ability, target_state.pokemon.name, getattr(target_state, attribute)),)
            if opposing and allow_reflect and effect == "reflect" and source_state is not None:
                reflected = self.apply_stat_drop(source_state, stat, stages, target_side,
                                                 target_side=source_side, source_state=target_state,
                                                 cause="Mirror Armor", allow_reflect=False)
                return reflected
        attribute = STAGE_ATTRIBUTES[stat]
        previous = getattr(target_state, attribute)
        setattr(target_state, attribute, max(-6, previous - stages))
        if getattr(target_state, attribute) == previous:
            return ()
        events.append((cause, target_state.pokemon.name, getattr(target_state, attribute)))
        if opposing:
            for rule in rules:
                if rule["effect"] == "react":
                    boosted_attribute = STAGE_ATTRIBUTES[rule["stat"]]
                    setattr(target_state, boosted_attribute,
                            min(6, getattr(target_state, boosted_attribute) + int(rule["stages"])))
                    events.append((ability, target_state.pokemon.name, getattr(target_state, boosted_attribute)))
        return tuple(events)

    def _side(self, index: int) -> SideState:
        if index not in (0, 1):
            raise ValueError("side_index must be 0 or 1")
        return self.sides[index]
