"""Direct-hit extraction from public Showdown logs (HitObservation).

Builds on ``replay_state.BattleState`` and keeps its principle: only observed state.
Rival HP stays a percentage (``Hp.exact`` is False); nothing here calls the damage engine.
Each ``|move|`` opens a block that lasts until the next ``|move|``, ``|turn|``, ``|upkeep|``
or switch; the ``|-damage|`` lines without ``[from]`` inside it are that move's hits, one
per target (multi-hit moves are merged and carry ``hit_count``).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import re
from typing import TYPE_CHECKING

from .replay_state import BattleState, PokemonState, _hp, _position

if TYPE_CHECKING:
    from .battle import BattleEngine

WEATHER_IDS = {"raindance": "rain", "primordialsea": "primordialsea", "sunnyday": "sun",
               "desolateland": "sun", "sandstorm": "sand", "snowscape": "snow", "snow": "snow",
               "hail": "snow"}
# ponytail: fixed list of blockers; extend if Showdown reports another via -activate.
BLOCKERS = frozenset({"Protect", "Detect", "Wide Guard", "Quick Guard", "Spiky Shield", "King's Shield",
                      "Baneful Bunker", "Silk Trap", "Burning Bulwark", "Obstruct", "Max Guard", "Mat Block"})
SCREENS = frozenset({"Reflect", "Light Screen", "Aurora Veil"})
CLOSERS = frozenset({"Future Sight", "Doom Desire"})


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _tags(extra: list[str]) -> tuple[dict[str, str], list[str]]:
    """Split trailing ``[key] value`` tokens into a dict; return the leftover positional values."""
    tags: dict[str, str] = {}
    rest: list[str] = []
    for token in extra:
        match = re.match(r"^\[(\w+)\]\s*(.*)$", token)
        if match:
            tags[match.group(1)] = match.group(2).strip()
        else:
            rest.append(token)
    return tags, rest


@dataclass(frozen=True)
class Hp:
    cur: int
    max: int
    exact: bool

    @property
    def percent(self) -> float:
        return 100 * self.cur / self.max if self.max else 0.0


@dataclass
class HitObservation:
    match_id: str
    index: int
    turn: int
    move: str
    actor: dict
    target: dict
    hp_before: dict
    hp_after: dict
    field_state: dict
    attacker_boosts: dict
    defender_boosts: dict
    attacker_status: str | None
    defender_status: str | None
    spread: bool
    spread_targets: list
    foes_alive: int
    targets_at_use: int
    critical: bool
    effectiveness: str | None
    hit_count: int
    helping_hand: bool
    charge_state: str
    spread_forced: bool = False      # True only for declared hits: the caller fixed ``spread``
    attacker_item: dict = field(default_factory=dict)
    defender_item: dict = field(default_factory=dict)
    attacker_ability: dict = field(default_factory=dict)
    defender_ability: dict = field(default_factory=dict)
    exclusion: str | None = None
    lower_bound_only: bool = False
    lower_bound_reason: str | None = None
    # Battle state some moves read (Endeavor, Last Respects, Rage Fist, Lash Out, Stomping Tantrum).
    actor_hp: dict = field(default_factory=dict)
    allies_fainted: int = 0
    times_hit: int = 0
    stats_lowered_this_turn: bool = False
    last_move_failed: bool = False
    illusion_possible: bool = False   # the actor's team preview lists a Zoroark
    # Private bookkeeping used by finish(); not serialized.
    _seq: int = 0
    _block_start: int = 0
    _block_end: int = 0
    _actor_uid: int = -1
    _target_uid: int = -1
    _actor_epoch: int = 0
    _target_epoch: int = 0
    _contexts: dict = field(default_factory=dict)   # BattleContext cache owned by damage_reconcile

    def to_dict(self) -> dict:
        return {key: value for key, value in asdict(self).items() if not key.startswith("_")}


@dataclass
class MatchObservation:
    match_id: str
    my_side: str | None
    hits: list[HitObservation]
    ignored: list[dict]            # damage with [from] (recoil, weather, Rocky Helmet...), by reason
    mons: dict                     # uid -> {side, species, position}


@dataclass
class _Mon:
    uid: int
    side: str
    position: str
    species: str
    epoch: int = 0
    items: list = field(default_factory=list)      # (seq, item, "reveal" | "consumed")
    abilities: list = field(default_factory=list)  # (seq, ability, epoch, source)
    moves: set = field(default_factory=set)
    types: tuple = ()                               # from |-start|...|typechange| (Protean, Libero...)


@dataclass
class _Block:
    seq: int
    turn: int
    actor_pos: str
    actor_uid: int
    move: str
    actor: dict
    boosts: dict
    status: str | None
    helping_hand: bool
    charge_state: str
    foes_alive: int
    spread_targets: list
    spread_at_use: bool = False
    targets_at_use: int = 1
    prepare: bool = False
    anim: bool = False
    crit: set = field(default_factory=set)
    effect: dict = field(default_factory=dict)
    exclusions: dict = field(default_factory=dict)
    lower: dict = field(default_factory=dict)
    hits: dict = field(default_factory=dict)       # target pos -> dict
    field_at_use: tuple = ()                       # (weather, terrain, side conditions, field conditions)
    who: str = ""                                  # "p2:Nickname": survives switches (Rage Fist counter)
    move_state: dict = field(default_factory=dict)
    failed: bool = False


class HitExtractor:
    def __init__(self, match_id: str = "", engine: "BattleEngine | None" = None,
                 my_side: str | None = None, my_name: str | None = None) -> None:
        self.match_id, self.engine, self.my_side, self.my_name = match_id, engine, my_side, my_name
        self.state = BattleState(engine=engine)
        self.seq = 0
        self.uid_of: dict[str, int] = {}
        self.mons: dict[int, _Mon] = {}
        self.block: _Block | None = None
        self.hits: list[HitObservation] = []
        self.ignored: list[dict] = []
        self.helping: set[str] = set()
        self.pending_charge: dict[int, str] = {}
        self.fainted: dict[str, int] = {}                  # side -> faints so far
        self.times_hit: dict[str, int] = {}                # who -> damaging hits taken
        self.lowered: dict[str, int] = {}                  # who -> turn of the last stat drop
        self.last_result: dict[str, tuple[int, bool]] = {}  # who -> (turn, move failed)
        self.illusionists: set[str] = set()                # sides whose team preview has a Zoroark
        self.illusion_broken: dict[int, int] = {}          # uid -> seq of its |replace| line

    @staticmethod
    def _who(raw: str) -> str:
        side, _, nick = raw.partition(": ")
        return f"{side[:2]}:{nick}"

    # ------------------------------------------------------------------ helpers
    def _side_exact(self, side: str) -> bool:
        return side == self.my_side if self.my_side else False

    def _hp(self, mon: PokemonState, hp: int | None = None) -> dict:
        cur = mon.hp if hp is None else hp
        side = mon.position[:2]
        exact = self._side_exact(side) and (mon.max_hp or 0) != 100
        return asdict(Hp(int(cur or 0), int(mon.max_hp or 100), exact))

    def _is_mega(self, mon: PokemonState) -> bool:
        return mon.mega or mon.species.startswith("Mega ")

    def _ident(self, mon: PokemonState) -> dict:
        base = self.engine.base_form_for_mega(mon.species) if self.engine else None
        ident = {"position": mon.position, "side": mon.position[:2], "species": mon.species,
                 "base_species": base or mon.species, "mega": self._is_mega(mon),
                 "tera": mon.terastallized, "tera_type": mon.tera_type}
        if mon.transformed_into:
            ident["transformed_into"] = {"species": mon.transformed_into, "side": mon.transformed_side}
        return ident

    def _record_ability(self, pos: str | None, ability: str, source: str) -> None:
        uid = self.uid_of.get(pos or "")
        if uid is not None and ability:
            mon = self.mons[uid]
            mon.abilities.append((self.seq, ability, mon.epoch, source))

    def _record_item(self, pos: str | None, item: str, kind: str) -> None:
        uid = self.uid_of.get(pos or "")
        if uid is not None and item:
            self.mons[uid].items.append((self.seq, item, kind))

    # ------------------------------------------------------------------ reveals
    def _reveals(self, kind: str, values: list[str]) -> None:
        tags, rest = _tags(values[1:])
        pos = _position(values[0]) if values else None
        source = tags.get("from", "")
        of = _position(tags["of"]) if "of" in tags else None
        if kind == "-ability" and len(values) > 1:
            if source == "ability: Trace" and of:
                self._record_ability(pos, values[1], "trace")
                self._record_ability(of, values[1], "revealed")
            else:
                self._record_ability(pos, values[1], "revealed")
            return
        if kind in {"-item", "-enditem"} and len(values) > 1:
            self._record_item(pos, values[1], "consumed" if kind == "-enditem" else "reveal")
            return
        if kind == "-mega" and len(values) > 2 and values[2]:
            self._record_item(pos, values[2], "reveal")
        if source.startswith("ability: ") and not (kind == "-ability"):
            self._record_ability(of or pos, source[9:], "revealed")
        elif source.startswith("item: "):
            self._record_item(of or pos, source[6:], "reveal")
        if kind == "-activate" and len(values) > 1 and values[1].startswith("ability: "):
            self._record_ability(pos, values[1][9:], "revealed")

    # ------------------------------------------------------------------ blocks
    def _open_block(self, values: list[str]) -> None:
        pos = _position(values[0])
        mon = self.state.active.get(pos or "")
        if mon is None or len(values) < 2:
            return
        tags, rest = _tags(values[3:] if len(values) > 3 else [])
        spread = [p for p in (tags.get("spread", "").split(",")) if p]
        uid = self.uid_of.get(pos, -1)
        move = values[1]
        if uid in self.mons:
            self.mons[uid].moves.add(values[1])
        charge = "charged" if self.pending_charge.pop(uid, None) == move else "fresh"
        foes = sum(1 for other in self.state.active.values()
                   if other.position[:2] != pos[:2] and not other.fainted)
        allies = sum(1 for other in self.state.active.values()
                     if other.position[:2] == pos[:2] and other.position != pos and not other.fainted)
        helped = pos in self.helping
        self.helping.discard(pos)
        self.block = _Block(self.seq, self.state.turn, pos, uid, move, self._ident(mon), dict(mon.boosts),
                            mon.status, helped, charge, foes, spread,
                            self._spread_at_use(move, foes, allies, spread),
                            foes + (allies if self._target_type(move) == "allAdjacent" else 0))
        # Field as of the move line: residual lines (|-weather|none) arrive before |upkeep closes the block.
        self.block.field_at_use = self._field_snapshot()
        who = self.block.who = self._who(values[0])
        self.block.move_state = {
            "actor_hp": self._hp(mon), "allies_fainted": self.fainted.get(pos[:2], 0),
            "times_hit": self.times_hit.get(who, 0),
            "stats_lowered_this_turn": self.lowered.get(who) == self.state.turn,
            "last_move_failed": self.last_result.get(who) == (self.state.turn - 1, True)}

    def _target_type(self, move: str) -> str | None:
        try:
            return self.engine.mechanics.move(move).get("target") if self.engine else None
        except (KeyError, ValueError):
            return None

    def _spread_at_use(self, move: str, foes: int, allies: int, listed: list) -> bool:
        """Spread reduction depends on the targets when the move is used, even if one then protects.

        The ``[spread]`` tag only lists the targets actually hit, so it is the fallback when the
        move's target type is unknown.
        """
        target = self._target_type(move)
        if target in {"allAdjacentFoes", "allAdjacent"}:
            return foes + (allies if target == "allAdjacent" else 0) > 1
        return len(listed) > 1       # unknown type, or a single-target move that terrain turned into a spread

    def _close_block(self) -> None:
        block, self.block = self.block, None
        if block is None:
            return
        if block.prepare and not block.anim and not block.hits:
            self.pending_charge[block.actor_uid] = block.move
        targets = list(dict.fromkeys([*block.hits, *block.exclusions]))
        # Stomping Tantrum: failed, missed or every target immune; being blocked by Protect does not count.
        immune_only = not block.hits and block.exclusions and set(block.exclusions.values()) == {"immune"}
        self.last_result[block.who] = (block.turn, bool(block.failed or immune_only))
        for pos in targets:
            self._emit(block, pos)

    def _field_abilities(self) -> tuple:
        """Abilities known on the field: revealed in the current form, or the form's only Ability."""
        known = []
        for pos, mon in self.state.active.items():
            record = self.mons.get(self.uid_of.get(pos, -1))
            if mon.fainted or record is None:
                continue
            revealed = [ability for _, ability, epoch, _ in record.abilities if epoch == record.epoch]
            data = self.engine.pokemon.get(mon.species) if self.engine else None
            if revealed:
                known.append(revealed[-1])
            elif data and len(data["abilities"]) == 1:
                known.append(data["abilities"][0])
        return tuple(known)

    def _field_snapshot(self) -> tuple:
        state = self.state
        return (state.weather, state.terrain, {side: set(names) for side, names in state.side_conditions.items()},
                set(state.field_conditions), self._field_abilities())

    def _field(self, snapshot: tuple, target_side: str, actor_side: str) -> dict:
        weather, terrain, sides, conditions, abilities = snapshot
        clean = lambda names: sorted(name.removeprefix("move: ") for name in names)
        return {"weather": WEATHER_IDS.get(_norm(weather or ""), None) if weather else None,
                "terrain": (terrain.removesuffix(" Terrain").lower() if terrain else None),
                "target_side_conditions": clean(sides.get(target_side, ())),
                "actor_side_conditions": clean(sides.get(actor_side, ())),
                "tailwind": "Tailwind" in clean(sides.get(actor_side, ())),
                "trick_room": "Trick Room" in clean(conditions),
                "field_abilities": list(abilities)}

    def _types(self, uid: int) -> tuple:
        record = self.mons.get(uid)
        return record.types if record else ()

    @staticmethod
    def _with_types(ident: dict, types: tuple) -> dict:
        types = [t for t in types if t != "typeless"] if types else None
        return {**ident, "types": types} if types is not None else ident

    def _emit(self, block: _Block, pos: str) -> None:
        data = block.hits.get(pos)
        if data is not None and "before" not in data:   # a -hitcount with no direct damage (Substitute)
            data = None
        mon = self.state.active.get(pos)
        if mon is None:
            return
        before = data["before"] if data else self._hp(mon)
        after = data["after"] if data else before
        count = data["count"] if data else 0
        hit_count = data.get("hitcount") or count or 1 if data else 0
        exclusion = block.exclusions.get(pos)
        if exclusion is None and data and before["cur"] == after["cur"]:
            exclusion = "no_damage"
        lower = block.lower.get(pos)
        if lower is None and data and after["cur"] == 0 and exclusion is None:
            lower = "faint"
        def_boosts = dict(data["defender_boosts"]) if data else dict(mon.boosts)
        self.hits.append(HitObservation(
            match_id=self.match_id, index=len(self.hits), turn=block.turn, move=block.move,
            actor=self._with_types(block.actor, (data or {}).get("actor_types", self._types(block.actor_uid))),
            target=self._with_types({**self._ident(mon), "species": data["species"] if data else mon.species},
                                    (data or {}).get("target_types", self._types(self.uid_of.get(pos, -1)))),
            hp_before=before, hp_after=after,
            field_state=self._field((data or {}).get("field") or block.field_at_use, pos[:2], block.actor_pos[:2]),
            attacker_boosts=block.boosts, defender_boosts=def_boosts,
            attacker_status=block.status, defender_status=mon.status,
            spread=block.spread_at_use, spread_targets=block.spread_targets,
            foes_alive=block.foes_alive, targets_at_use=block.targets_at_use, critical=pos in block.crit, effectiveness=block.effect.get(pos),
            hit_count=hit_count, helping_hand=block.helping_hand, charge_state=block.charge_state,
            exclusion=exclusion, lower_bound_only=lower is not None and exclusion is None, **block.move_state,
            illusion_possible=block.actor_pos[:2] in self.illusionists,
            lower_bound_reason=lower, _seq=block.seq, _block_start=block.seq, _block_end=self.seq,
            _actor_uid=block.actor_uid, _target_uid=self.uid_of.get(pos, -1),
            _actor_epoch=self.mons[block.actor_uid].epoch if block.actor_uid in self.mons else 0,
            _target_epoch=self.mons[self.uid_of[pos]].epoch if pos in self.uid_of else 0,
        ))

    # ------------------------------------------------------------------ main loop
    def feed(self, line: str) -> None:
        if not line.startswith("|"):
            return
        fields = line.split("|")
        kind, values = fields[1], fields[2:]
        self.seq += 1
        if kind in {"turn", "upkeep", "move", "switch", "drag"}:
            self._close_block()
        if kind == "poke" and len(values) > 1 and "Zoroark" in values[1]:
            self.illusionists.add(values[0][:2])
        elif kind == "replace" and values:    # Illusion broke: this stint was not the species shown
            uid = self.uid_of.get(_position(values[0]) or "")
            if uid is not None:
                self.illusion_broken[uid] = self.seq
        if kind == "faint" and values:
            side = values[0][:2]
            self.fainted[side] = self.fainted.get(side, 0) + 1
        elif kind == "-unboost" and values:
            self.lowered[self._who(values[0])] = self.state.turn
        elif kind == "cant" and values and (len(values) < 2 or values[1] != "recharge"):
            self.last_result[self._who(values[0])] = (self.state.turn, True)
        if kind == "-start" and len(values) > 2 and values[1] == "typechange":
            uid = self.uid_of.get(_position(values[0]) or "")
            if uid is not None:
                # "???" is typeless (Double Shock, Burn Up): it adds no STAB and no matchup.
                self.mons[uid].types = tuple(t for t in values[2].split("/") if t != "???") or ("typeless",)
        self._reveals(kind, values)
        if kind == "move":
            self._open_block(values)
        elif kind == "-singleturn" and len(values) > 1 and values[1].removeprefix("move: ") == "Helping Hand":
            self.helping.add(_position(values[0]) or "")
        elif kind in {"turn", "upkeep"}:
            self.helping.clear()
        elif kind in {"switch", "drag"} and len(values) > 1:
            self._on_switch(values)
        elif kind in {"detailschange", "-formechange", "-mega"}:
            self._on_form(kind, values)
        elif self.block is not None:
            self._block_line(kind, values)
        self.state.apply_line(line)

    def _on_switch(self, values: list[str]) -> None:
        pos = _position(values[0])
        if not pos:
            return
        uid = len(self.mons)
        self.uid_of[pos] = uid
        self.mons[uid] = _Mon(uid, pos[:2], pos, self.state._canonical_species(values[1]))

    def _on_form(self, kind: str, values: list[str]) -> None:
        uid = self.uid_of.get(_position(values[0]) or "")
        if uid is not None:
            self.mons[uid].epoch += 1     # a new form (Mega...) may carry a different Ability

    def _block_line(self, kind: str, values: list[str]) -> None:
        block = self.block
        assert block is not None
        pos = _position(values[0]) if values else None
        if kind == "-prepare":
            block.prepare = True
        elif kind == "-anim":
            block.anim = True
        elif kind == "-crit" and pos:
            block.crit.add(pos)
        elif kind in {"-supereffective", "-resisted"} and pos:
            block.effect[pos] = "super" if kind == "-supereffective" else "resisted"
        elif kind in {"-fail", "-miss"} and pos == block.actor_pos:
            block.failed = True
        elif kind == "-immune" and pos:
            block.exclusions[pos] = "immune"
        elif kind == "-activate" and pos and len(values) > 1:
            name = values[1].removeprefix("move: ").removeprefix("ability: ")
            if name in BLOCKERS and values[1].startswith("move: "):
                block.exclusions[pos] = "protect"
            elif name == "Disguise":
                block.exclusions[pos] = "disguise"
            elif name == "Substitute":
                block.exclusions[pos] = "substitute"
            elif name in {"Sturdy", "Endure"}:
                block.lower[pos] = name.lower()
        elif kind == "-end" and pos and len(values) > 1:
            name = values[1].removeprefix("move: ")
            if name == "Substitute":
                block.exclusions[pos] = "substitute"
            elif name in CLOSERS:
                self.block = None
        elif kind == "-enditem" and pos and len(values) > 1 and values[1] == "Focus Sash":
            block.lower[pos] = "focus_sash"
        elif kind == "-hitcount" and pos and len(values) > 1 and values[1].isdigit():
            block.hits.setdefault(pos, {})["hitcount"] = int(values[1])
        elif kind == "-damage" and pos and len(values) > 1:
            self._damage(block, pos, values)

    def _damage(self, block: _Block, pos: str, values: list[str]) -> None:
        tags, _ = _tags(values[2:])
        if "from" in tags:
            self.ignored.append({"turn": block.turn, "target": pos, "reason": f"from:{tags['from']}"})
            return
        mon = self.state.active.get(pos)
        if mon is None:
            return
        self.times_hit[self._who(values[0])] = self.times_hit.get(self._who(values[0]), 0) + 1
        category = None
        if self.engine is not None:
            try:
                category = self.engine.mechanics.move(block.move).get("category")
            except (KeyError, ValueError):
                category = None
        if category == "Status":
            return
        cur, maximum, _, fainted = _hp(values[1])
        after = self._hp(mon, 0 if fainted else cur)
        if maximum:
            after["max"] = maximum
        entry = block.hits.get(pos)
        if not entry or "before" not in entry:
            # Field at the first damage line: Brick Break has already removed the screens it breaks.
            entry = {**(entry or {}), "before": self._hp(mon), "count": 0, "species": mon.species,
                     "defender_boosts": dict(mon.boosts), "field": self._field_snapshot(),
                     "actor_types": self._types(block.actor_uid), "target_types": self._types(self.uid_of.get(pos, -1))}
            block.hits[pos] = entry
        entry["after"], entry["count"] = after, entry["count"] + 1

    def finish(self) -> MatchObservation:
        self._close_block()
        for hit in self.hits:
            self._resolve_knowledge(hit)
        return MatchObservation(self.match_id, self.my_side, self.hits, self.ignored,
                                {uid: {"side": m.side, "species": m.species, "position": m.position,
                                       "moves": sorted(m.moves)}
                                 for uid, m in self.mons.items()})

    # ------------------------------------------------------------------ knowledge
    def _base(self, species: str) -> str:
        return (self.engine.base_form_for_mega(species) if self.engine else None) or species

    def _held_item(self, uid: int, hit: HitObservation) -> dict:
        mon = self.mons.get(uid)
        if mon is None:
            return {"value": None, "source": "unknown"}
        # Items persist across switches: read every stint of this Pokémon (same side and base species).
        same = lambda other: other.side == mon.side and self._base(other.species) == self._base(mon.species)
        history = sorted(entry for other in self.mons.values() if same(other) for entry in other.items)
        gone: set[str] = set()
        held = None
        for seq, item, kind in history:
            if kind == "consumed" and seq < hit._block_start:
                gone.add(item)
                if held and held[1] == item:
                    held = None
            elif item not in gone and (held is None or seq <= hit._block_end or held[0] > hit._block_end):
                held = (seq, item)
        if held is None:
            return {"value": None, "source": "consumed_before" if gone else "unrevealed"}
        seq = held[0]
        source = ("revealed_before" if seq < hit._block_start else
                  "revealed_in_move" if seq <= hit._block_end else "revealed_later")
        return {"value": held[1], "source": source}

    def _known_ability(self, uid: int, epoch: int, hit: HitObservation) -> dict:
        mon = self.mons.get(uid)
        records = [r for r in (mon.abilities if mon else []) if r[2] == epoch]
        if not records:
            return {"value": None, "source": "unrevealed"}
        before = [r for r in records if r[0] <= hit._block_end]
        seq, ability, _, source = before[-1] if before else records[0]
        return {"value": ability, "source": source if seq <= hit._block_end else "revealed_later"}

    def _resolve_knowledge(self, hit: HitObservation) -> None:
        if any(self.illusion_broken.get(uid, -1) > hit._seq for uid in (hit._actor_uid, hit._target_uid)):
            hit.exclusion = "illusion"
        hit.attacker_item = self._held_item(hit._actor_uid, hit)
        hit.defender_item = self._held_item(hit._target_uid, hit)
        hit.attacker_ability = self._known_ability(hit._actor_uid, hit._actor_epoch, hit)
        hit.defender_ability = self._known_ability(hit._target_uid, hit._target_epoch, hit)


def extract_hits(log: str, *, match_id: str = "", engine: "BattleEngine | None" = None,
                 my_side: str | None = None) -> MatchObservation:
    """Extract every direct hit of one battle log; ``my_side`` (``p1``/``p2``) marks exact-HP side."""
    extractor = HitExtractor(match_id, engine, my_side)
    for line in log.splitlines():
        extractor.feed(line)
    return extractor.finish()


def find_my_side(log: str, player: str) -> str | None:
    """Side (``p1``..) whose ``|player|`` name matches ``player`` (case/punctuation-insensitive)."""
    for line in log.splitlines():
        parts = line.split("|")
        if len(parts) > 3 and parts[1] == "player" and parts[3] and _norm(parts[3]) == _norm(player):
            return parts[2]
    return None


def declared_hit(*, known_species: str, rival_species: str, known_role: str, move: str,
                 hp_before: int, hp_after: int, known_max_hp: int | None = None, weather: str | None = None,
                 terrain: str | None = None, screen: bool = False, attacker_boosts: dict | None = None,
                 defender_boosts: dict | None = None, spread: bool = False, critical: bool = False,
                 helping_hand: bool = False, hit_count: int = 1, known_base: str | None = None,
                 known_mega: bool = False, rival_item: str | None = None, rival_ability: str | None = None,
                 known_item_state: str = "unrevealed") -> HitObservation:
    """A hit declared by a caller (MCP) instead of read from a log: p1a is the known side, p2a the rival.

    HP of the known side is exact (``known_max_hp``); the rival's is a percentage over 100.
    """
    attacker_known = known_role == "attacker"
    known_hp = lambda value: {"cur": value, "max": known_max_hp or 0, "exact": True}
    rival_hp = lambda value: {"cur": value, "max": 100, "exact": False}
    ident = lambda species, side, base, mega: {"position": f"{side}a", "side": side, "species": species,
                                               "base_species": base, "mega": mega, "tera": False,
                                               "tera_type": None}
    known = ident(known_species, "p1", known_base or known_species, known_mega)
    rival = ident(rival_species, "p2", rival_species, rival_species.startswith("Mega "))
    before, after = (rival_hp(hp_before), rival_hp(hp_after)) if attacker_known else (
        known_hp(hp_before), known_hp(hp_after))
    info = lambda value, source: {"value": value, "source": source if value else "unrevealed"}
    rival_item_info = info(rival_item, "declared")
    return HitObservation(
        match_id="declared", index=0, turn=0, move=move,
        actor=known if attacker_known else rival, target=rival if attacker_known else known,
        hp_before=before, hp_after=after,
        field_state={"weather": weather, "terrain": terrain,
                     "target_side_conditions": ["Reflect", "Light Screen"] if screen else [],
                     "actor_side_conditions": [], "tailwind": False, "trick_room": False},
        attacker_boosts=attacker_boosts or {}, defender_boosts=defender_boosts or {},
        attacker_status=None, defender_status=None, spread=spread, spread_targets=[], foes_alive=2,
        targets_at_use=2, spread_forced=True,
        critical=critical, effectiveness=None, hit_count=hit_count, helping_hand=helping_hand,
        charge_state="fresh",
        attacker_item={"value": None, "source": known_item_state} if attacker_known else rival_item_info,
        defender_item=rival_item_info if attacker_known else {"value": None, "source": known_item_state},
        attacker_ability={"value": None, "source": "unrevealed"} if attacker_known else info(rival_ability, "declared"),
        defender_ability=info(rival_ability, "declared") if attacker_known else {"value": None, "source": "unrevealed"},
        lower_bound_only=after["cur"] == 0, lower_bound_reason="faint" if after["cur"] == 0 else None)
