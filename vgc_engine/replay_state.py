"""Incremental state reconstruction for public Pokémon Showdown battle logs.

The Showdown battle protocol is an event stream, not a snapshot API.  This
module deliberately keeps only *observed* state: an opponent's percentage HP
is never promoted to an exact value and unrevealed items, abilities and bench
members are left unknown.  It is therefore safe to use for replay analysis and
does not pretend to recreate the simulator's hidden state.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Iterable, TYPE_CHECKING

if TYPE_CHECKING:
    from .battle import BattleEngine


_POSITION = re.compile(r"^(p[1-4][a-d])(?::\s*(.*))?$")
_HP_TOKEN = re.compile(r"^(\d+)/(\d+)(?:[gry])?$")
_STATUSES = frozenset({"brn", "frz", "par", "psn", "slp", "tox"})


def _position(value: str) -> str | None:
    """Return a protocol field position (``p1a``), ignoring its nickname."""
    match = _POSITION.match(value.strip())
    return match.group(1) if match else None


def _side(value: str) -> str | None:
    position = _position(value)
    if position:
        return position[:2]
    candidate = value.strip().split(":", 1)[0]
    return candidate if candidate in {"p1", "p2", "p3", "p4"} else None


def _species(details: str) -> str:
    """Read the public species/form name from a Showdown details field."""
    return details.split(",", 1)[0].strip()


def _hp(condition: str) -> tuple[int | None, int | None, str | None, bool]:
    """Parse a public HP condition without assuming that its denominator is exact."""
    tokens = condition.split()
    hp_token = tokens[0] if tokens else ""
    fainted = hp_token == "0" or "fnt" in tokens
    current = maximum = None
    hp_match = _HP_TOKEN.fullmatch(hp_token)
    if hp_match:
        current, maximum = (int(value) for value in hp_match.groups())
    elif hp_token.isdigit():
        current = int(hp_token)
    status = next((token for token in tokens[1:] if token in _STATUSES), None)
    return current, maximum, status, fainted


def _display_mon(mon: "PokemonState") -> str:
    hp = "?"
    if mon.hp is not None and mon.max_hp is not None:
        hp = f"{mon.hp}/{mon.max_hp}"
    elif mon.hp is not None:
        hp = str(mon.hp)
    suffix = f" {mon.status}" if mon.status else ""
    boosts = ", ".join(f"{stat}{value:+d}" for stat, value in sorted(mon.boosts.items()) if value)
    if boosts:
        suffix += f" [{boosts}]"
    if mon.terastallized:
        suffix += f" Tera-{mon.tera_type or '?'}"
    if mon.mega:
        suffix += " Mega"
    return f"{mon.species} {hp}{suffix}"


@dataclass
class PokemonState:
    position: str
    species: str
    hp: int | None = None
    max_hp: int | None = None
    status: str | None = None
    boosts: dict[str, int] = field(default_factory=dict)
    volatiles: set[str] = field(default_factory=set)
    terastallized: bool = False
    tera_type: str | None = None
    mega: bool = False
    fainted: bool = False
    transformed_into: str | None = None     # Transform / Imposter: species copied (stats except HP, moves, ...)
    transformed_side: str | None = None

    def apply_hp(self, condition: str) -> None:
        hp, max_hp, status, fainted = _hp(condition)
        if hp is not None:
            self.hp = hp
        if max_hp is not None:
            self.max_hp = max_hp
        if status is not None:
            self.status = status
        self.fainted = fainted


@dataclass(frozen=True)
class BattleEvent:
    turn: int
    kind: str
    actor: str | None
    target: str | None
    data: dict[str, object]


@dataclass(frozen=True)
class DecisionPoint:
    """Public state immediately before one observed move is resolved."""
    turn: int
    actor: str
    move: str
    target: str | None
    weather: str | None
    terrain: str | None
    field_conditions: tuple[str, ...]
    side_conditions: tuple[tuple[str, tuple[str, ...]], ...]
    active: tuple[str, ...]


class BattleState:
    """Observed field state reconstructed by applying Showdown protocol lines."""

    def __init__(self, engine: BattleEngine | None = None) -> None:
        self.engine = engine
        self.turn = 0
        self.active: dict[str, PokemonState] = {}
        self.weather: str | None = None
        self.terrain: str | None = None
        self.field_conditions: set[str] = set()
        self.side_conditions: dict[str, set[str]] = {side: set() for side in ("p1", "p2", "p3", "p4")}
        self.events: list[BattleEvent] = []
        self.decision_points: list[DecisionPoint] = []

    @classmethod
    def from_log(cls, log: str, *, engine: BattleEngine | None = None) -> "BattleState":
        state = cls(engine=engine)
        state.apply_lines(log.splitlines())
        return state

    def _canonical_species(self, details: str) -> str:
        raw = _species(details)
        if self.engine is None:
            return raw
        gender = next((part.strip() for part in details.split(",")[1:]
                       if part.strip() in {"F", "M"}), None)
        try:
            return self.engine.resolve_species(raw, gender=gender)
        except ValueError:
            if raw.endswith("-Busted"):  # Mimikyu after Disguise breaks; same roster entry.
                return self._canonical_species(raw.removesuffix("-Busted"))
            return raw  # Replays can contain species absent from this regulation.

    def apply_lines(self, lines: Iterable[str]) -> None:
        for line in lines:
            self.apply_line(line)

    def apply_line(self, line: str) -> None:
        if not line.startswith("|"):
            return
        fields = line.split("|")
        if len(fields) < 2 or not fields[1]:
            return
        kind = fields[1]
        values = fields[2:]
        if kind == "turn" and values and values[0].isdigit():
            self.turn = int(values[0])
            self._event("turn", data={"number": self.turn})
            return
        if kind in {"switch", "drag", "replace"}:
            self._switch(kind, values)
        elif kind == "detailschange":
            self._detailschange(values)
        elif kind == "move":
            self._move(values)
        elif kind in {"-damage", "-heal", "-sethp"}:
            self._hp_change(kind, values)
        elif kind == "-status":
            self._status(values, cured=False)
        elif kind == "-curestatus":
            self._status(values, cured=True)
        elif kind in {"-boost", "-unboost", "-setboost"}:
            self._boost(kind, values)
        elif kind == "-clearboost":
            self._clear_boost(values)
        elif kind == "-clearnegativeboost":   # White Herb restores lowered stats
            mon = self._mon(values[0]) if values else None
            if mon:
                mon.boosts = {stat: value for stat, value in mon.boosts.items() if value > 0}
        elif kind == "-clearallboost":
            self._clear_all_boosts()
        elif kind in {"-start", "-end"}:
            self._volatile(kind, values)
        elif kind == "-weather":
            self._weather(values)
        elif kind in {"-fieldstart", "-fieldend"}:
            self._field_condition(kind, values)
        elif kind in {"-sidestart", "-sideend"}:
            self._side_condition(kind, values)
        elif kind == "-terastallize":
            self._tera(values)
        elif kind == "-mega":
            self._mega(values)
        elif kind == "-formechange":
            self._formechange(values)
        elif kind == "-transform":
            self._transform(values)
        elif kind == "faint":
            self._faint(values)

    def _mon(self, raw: str) -> PokemonState | None:
        position = _position(raw)
        return self.active.get(position) if position else None

    def _event(self, kind: str, actor: str | None = None, target: str | None = None,
               data: dict[str, object] | None = None) -> None:
        self.events.append(BattleEvent(self.turn, kind, actor, target, data or {}))

    def _switch(self, kind: str, values: list[str]) -> None:
        if len(values) < 2:
            return
        position = _position(values[0])
        if not position:
            return
        mon = PokemonState(position=position, species=self._canonical_species(values[1]))
        if len(values) > 2:
            mon.apply_hp(values[2])
        previous = self.active.get(position)
        if previous is not None and any(value.strip() == "[from] Baton Pass" for value in values[3:]):
            mon.boosts = dict(previous.boosts)   # Baton Pass hands the stat stages to the replacement
        self.active[position] = mon
        self._event(kind, actor=position, data={"species": mon.species})

    def _transform(self, values: list[str]) -> None:
        if len(values) < 2:
            return
        mon, target = self._mon(values[0]), self._mon(values[1])
        if not mon or not target:
            return
        mon.transformed_into, mon.transformed_side = target.species, target.position[:2]
        mon.boosts = dict(target.boosts)   # Transform copies the target's stat stages
        self._event("transform", actor=mon.position, target=target.position, data={"species": target.species})

    def _detailschange(self, values: list[str]) -> None:
        if len(values) < 2:
            return
        mon = self._mon(values[0])
        if not mon:
            return
        mon.species = self._canonical_species(values[1])
        self._event("detailschange", actor=mon.position, data={"species": mon.species})

    def _move(self, values: list[str]) -> None:
        if len(values) < 2:
            return
        mon = self._mon(values[0])
        actor = mon.position if mon else _position(values[0])
        target = _position(values[2]) if len(values) > 2 else None
        if not actor:
            return
        active_snapshot = tuple(
            _display_mon(self.active[position])
            for position in sorted(self.active)
            if not self.active[position].fainted
        )
        self.decision_points.append(DecisionPoint(
            turn=self.turn, actor=actor, move=values[1], target=target,
            weather=self.weather,
            terrain=self.terrain,
            field_conditions=tuple(sorted(self.field_conditions)),
            side_conditions=tuple(
                (side, tuple(sorted(conditions)))
                for side, conditions in sorted(self.side_conditions.items())
                if conditions
            ),
            active=active_snapshot,
        ))
        self._event("move", actor=actor, target=target, data={"move": values[1]})

    def _hp_change(self, kind: str, values: list[str]) -> None:
        if len(values) < 2:
            return
        mon = self._mon(values[0])
        if not mon:
            return
        mon.apply_hp(values[1])
        self._event(kind, actor=mon.position, data={"hp": values[1]})

    def _status(self, values: list[str], *, cured: bool) -> None:
        if len(values) < 2:
            return
        mon = self._mon(values[0])
        if not mon:
            return
        if cured:
            mon.status = None
        else:
            mon.status = values[1]
        self._event("curestatus" if cured else "status", actor=mon.position, data={"status": values[1]})

    def _boost(self, kind: str, values: list[str]) -> None:
        if len(values) < 3:
            return
        mon = self._mon(values[0])
        if not mon or not values[2].lstrip("-").isdigit():
            return
        stat, amount = values[1], int(values[2])
        if kind == "-boost":
            mon.boosts[stat] = min(6, mon.boosts.get(stat, 0) + amount)
        elif kind == "-unboost":
            mon.boosts[stat] = max(-6, mon.boosts.get(stat, 0) - amount)
        else:
            mon.boosts[stat] = max(-6, min(6, amount))
        self._event(kind.removeprefix("-"), actor=mon.position, data={"stat": stat, "value": mon.boosts[stat]})

    def _clear_boost(self, values: list[str]) -> None:
        if not values:
            return
        mon = self._mon(values[0])
        if mon:
            mon.boosts.clear()
            self._event("clearboost", actor=mon.position)

    def _clear_all_boosts(self) -> None:
        for mon in self.active.values():
            mon.boosts.clear()
        self._event("clearallboost")

    def _volatile(self, kind: str, values: list[str]) -> None:
        if len(values) < 2:
            return
        mon = self._mon(values[0])
        if not mon:
            return
        volatile = values[1]
        if kind == "-start":
            mon.volatiles.add(volatile)
        else:
            mon.volatiles.discard(volatile)
        self._event(kind.removeprefix("-"), actor=mon.position, data={"volatile": volatile})

    def _weather(self, values: list[str]) -> None:
        if not values:
            return
        self.weather = None if values[0] == "none" else values[0]
        self._event("weather", data={"weather": self.weather})

    def _field_condition(self, kind: str, values: list[str]) -> None:
        if not values:
            return
        condition = values[0]
        terrain = condition.removeprefix("move: ")
        if terrain.endswith(" Terrain"):
            self.terrain = terrain if kind == "-fieldstart" else None
        elif kind == "-fieldstart":
            self.field_conditions.add(condition)
        else:
            self.field_conditions.discard(condition)
        self._event(kind.removeprefix("-"), data={"condition": condition})

    def _side_condition(self, kind: str, values: list[str]) -> None:
        if len(values) < 2:
            return
        side = _side(values[0])
        if not side:
            return
        condition = values[1]
        if kind == "-sidestart":
            self.side_conditions[side].add(condition)
        else:
            self.side_conditions[side].discard(condition)
        self._event(kind.removeprefix("-"), actor=side, data={"condition": condition})

    def _tera(self, values: list[str]) -> None:
        if len(values) < 2:
            return
        mon = self._mon(values[0])
        if not mon:
            return
        mon.terastallized, mon.tera_type = True, values[1]
        self._event("terastallize", actor=mon.position, data={"type": values[1]})

    def _mega(self, values: list[str]) -> None:
        if not values:
            return
        mon = self._mon(values[0])
        if not mon:
            return
        mon.mega = True
        # Real logs send the *base* species here after a detailschange to the Mega form.
        if len(values) > 1 and ("-Mega" in values[1] or self._canonical_species(values[1]).startswith("Mega ")):
            mon.species = self._canonical_species(values[1])
        self._event("mega", actor=mon.position, data={"species": mon.species})

    def _formechange(self, values: list[str]) -> None:
        if len(values) < 2:
            return
        mon = self._mon(values[0])
        if not mon:
            return
        mon.species = self._canonical_species(values[1])
        self._event("formechange", actor=mon.position, data={"species": mon.species})

    def _faint(self, values: list[str]) -> None:
        if not values:
            return
        mon = self._mon(values[0])
        if mon:
            mon.fainted, mon.hp = True, 0
            self._event("faint", actor=mon.position)

    def final_active_summary(self) -> tuple[str, ...]:
        """Human-readable final active field state, ordered by protocol position."""
        return tuple(
            _display_mon(self.active[position])
            for position in sorted(self.active)
            if not self.active[position].fainted
        )
