#!/usr/bin/env python3
"""MCP server exposing the local vgc_engine over stdio.

Runs on the machine that owns the catalogs, so it can both answer questions about
a regulation and refresh that regulation's data from its declared sources — the
network reach the cloud session does not have.

Register in Claude Desktop (claude_desktop_config.json):

    {
      "mcpServers": {
        "vgc-engine": {
          "command": "python",
          "args": ["/path/to/vgc-engine/tools/mcp_server.py"]
        }
      }
    }

Requires: pip install "mcp[cli]"
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from enum import Enum
from pathlib import Path
from typing import Any, Optional

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mcp.server.fastmcp import Context, FastMCP  # noqa: E402

from vgc_engine.battle import BattleEngine, effectiveness_buckets  # noqa: E402
from vgc_engine.analysis.bring import BringMember, analyze_bring  # noqa: E402
from vgc_engine.analysis.team import optimize_stat_points, stat_requirement  # noqa: E402
from vgc_engine.turn_distribution import turn_outcomes  # noqa: E402
from vgc_engine.builds import NATURES, nature_modifiers, stat_point_errors  # noqa: E402
from vgc_engine.context import BattleContext  # noqa: E402
from vgc_engine.errors import (VGCError, RegulationNotFound, MoveBanned, MoveNotInMovepool,
                               StateRequired)  # noqa: E402
from vgc_engine.damage_observation import MatchObservation, declared_hit  # noqa: E402
from vgc_engine.damage_reconcile import ROUNDING_METHODS, OwnSet, reconcile_match  # noqa: E402
from vgc_engine.regulations import RegulationRepository, default_regulation_id  # noqa: E402
from vgc_engine.speed import rank_speed, turn_order, order_actions  # noqa: E402
from vgc_engine.session import BattleSession  # noqa: E402
from vgc_engine.session import MoveAction  # noqa: E402
from vgc_engine.session_store import SessionStore  # noqa: E402
from vgc_engine.team_rules import TeamSlot, set_warnings, validate_slot, validate_team, validation_notes  # noqa: E402

mcp = FastMCP("vgc_engine_mcp")

SCRAPER = ROOT / "tools" / "scrape_regulation.py"
MECHANICS_SCRAPER = ROOT / "tools" / "scrape_battle_mechanics.py"
STAT_KEYS = ("hp", "atk", "def", "spa", "spd", "spe")
_ENGINES: dict[str, BattleEngine] = {}
_SESSIONS = SessionStore()


# --------------------------------------------------------------------- helpers
def _engine(regulation_id: str) -> BattleEngine:
    """Cache one BattleEngine per regulation; catalogs are large."""
    key = regulation_id.upper()
    if key not in _ENGINES:
        try:
            _ENGINES[key] = BattleEngine.for_regulation(key)
        except RegulationNotFound as exc:
            available = ", ".join(RegulationRepository().available()) or "none"
            raise RegulationNotFound(
                f"Could not load regulation '{key}': {exc}. Declared regulations: {available}. "
                f"Add one as data/regulations/<id>.json.", RegulationRepository().available()
            ) from exc
    return _ENGINES[key]


def _nature_map(nature: Optional[str]) -> dict[str, float]:
    return nature_modifiers(nature)


def _resolve(engine: BattleEngine, name: str) -> str:
    """Keep the legacy helper while delegating names to the public engine API."""
    return engine.resolve_species(name)


def _json(payload: object) -> str:
    """Serialize one MCP tool response with the project's shared formatting."""
    return json.dumps(payload, indent=2, ensure_ascii=False)


def _ability_warnings(*pokemon) -> list[str]:
    return [f"{mon.name}: ability unspecified; ability effects not applied"
            for mon in pokemon if mon.ability is None]


def _session_snapshot(session: BattleSession, *, include_events: bool = False) -> dict[str, object]:
    snapshot = session.snapshot(include_events=include_events)
    pokemon = [entry.pokemon for side in session.state.sides for entry in side.active]
    pokemon.extend(entry.pokemon if hasattr(entry, "pokemon") else entry
                   for side in session.state.sides for entry in side.reserve)
    snapshot["warnings"] = _ability_warnings(*pokemon)
    return snapshot


def _err(exc: Exception) -> str:
    if isinstance(exc, VGCError):
        code, message, candidates = exc.code, str(exc), list(exc.candidates)
    elif isinstance(exc, ValueError):
        code, message, candidates = "invalid_input", str(exc), []
    elif isinstance(exc, KeyError):
        code, message, candidates = "internal_error", f"unknown key {exc}. Check the spelling against vgc_list_regulations output.", []
    elif isinstance(exc, FileNotFoundError):
        code, message, candidates = "internal_error", f"missing catalog file — {exc}. Run vgc_scrape to generate it.", []
    else:
        code, message, candidates = "internal_error", f"{type(exc).__name__}: {exc}", []
    return _error_response(code, message, candidates)


def _error_response(code: str, message: str, candidates=()) -> str:
    return _json({"error": {"code": code, "message": message, "candidates": list(candidates)}})


class ResponseFormat(str, Enum):
    MARKDOWN = "markdown"
    JSON = "json"


class MonSpec(BaseModel):
    """One Pokémon configured with Stat Points, nature, item and ability."""
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    name: str = Field(..., validation_alias=AliasChoices("name", "species"), min_length=1,
                      description="Roster name, e.g. 'Mega Lucario Z', 'Archaludon' (accepted as `species` too)")
    stat_points: dict[str, int] = Field(
        default_factory=dict,
        description="Stat Points per stat, keys hp/atk/def/spa/spd/spe. Champions allows 66 total, max 32 each. Example: {'hp':32,'spa':32,'spe':2}",
    )
    nature: Optional[str] = Field(default=None, description="Nature name, e.g. 'Timid', 'Modest', 'Adamant'. Omit for neutral.")
    item: Optional[str] = Field(default=None, description="Held item, e.g. 'Light Clay', 'Leftovers'")
    ability: Optional[str] = Field(default=None, description="Ability; omitted means unspecified unless the species has exactly one legal ability")

    @field_validator("stat_points")
    @classmethod
    def _check_sp(cls, v: dict[str, int]) -> dict[str, int]:
        errors = stat_point_errors(v)
        if errors:
            raise ValueError("; ".join(errors))
        return v

    @field_validator("nature")
    @classmethod
    def _check_nature(cls, v: Optional[str]) -> Optional[str]:
        if v and v.capitalize() not in NATURES:
            raise ValueError(f"unknown nature '{v}'; known: {', '.join(sorted(NATURES))}")
        return v

    def build(self, engine: BattleEngine):
        return engine.create_pokemon(
            _resolve(engine, self.name),
            stat_points=self.stat_points or None,
            nature=_nature_map(self.nature) or None,
            item=self.item,
            ability=self.ability,
        )


class RegulationInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    regulation_id: str = Field(default_factory=default_regulation_id,
                               description="Declared regulation ID: 'REG_M_B', 'REG_M_C' or 'REG_M_D'. "
                                           "Default: VGC_REGULATION if set, otherwise the regulation in force today (valid_from/valid_to)")


# ----------------------------------------------------------------------- bring analysis
class BringSlotInput(MonSpec):
    moves: list[str] = Field(..., min_length=1, max_length=4, description="Declared legal moves")
    mega: bool = Field(default=False, description="Evaluate a matching Mega Stone holder in Mega form")
    mega_form: Optional[str] = Field(default=None, description="Optional expected Mega form")


class BenchmarkBuildInput(MonSpec):
    mega: bool = Field(default=False, description="Evaluate the stone holder after Mega Evolution")


class ConstraintInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str = Field(..., pattern="^(survive|ko|outspeed)$")
    attacker: Optional[BenchmarkBuildInput] = None
    target: Optional[BenchmarkBuildInput | int] = None
    move: Optional[str] = None
    min_probability: float = Field(default=1.0, ge=0, le=1, description="Exact probability to reach (survive: 1 - P(KO))")
    critical: bool = Field(default=False, description="Force a critical hit (otherwise random critical hits are included)")


class SpreadBenchmarkInput(RegulationInput):
    build: BenchmarkBuildInput
    stat: Optional[str] = Field(default=None, description="Single stat with the fixed-roll contract (stat_requirement)")
    stats: Optional[list[str]] = Field(default=None, min_length=1, max_length=3,
                                       description="1-3 stats optimized together with exact probabilities, e.g. ['hp','def']")
    constraints: list[ConstraintInput] = Field(default_factory=list, max_length=6,
                                               description="With stats: every constraint must hold")
    natures: Optional[list[str]] = Field(default=None, description="With stats: natures to try (default all 25)")
    kind: str = Field(default="survive", pattern="^(survive|ko|outspeed)$")
    attacker: Optional[BenchmarkBuildInput] = None
    target: Optional[BenchmarkBuildInput | int] = None
    move: Optional[str] = None
    roll: str = Field(default="high", pattern="^(high|low)$")
    hits: int = Field(default=1, ge=1, le=2)
    guaranteed: bool = True
    weather: Optional[str] = None
    terrain: Optional[str] = None
    trick_room: bool = False
    attacker_tailwind: bool = False
    defender_tailwind: bool = False


@mcp.tool(
    name="vgc_spread_benchmark",
    annotations={"title": "Stat Point Benchmark", "readOnlyHint": True, "destructiveHint": False,
                 "idempotentHint": True, "openWorldHint": False},
)
async def vgc_spread_benchmark(params: SpreadBenchmarkInput) -> str:
    """Find the minimum legal Stat Points for a declared survival, KO, or Speed goal."""
    try:
        eng = _engine(params.regulation_id)
        def build(spec: BenchmarkBuildInput) -> dict:
            return {"species": spec.name, "nature": spec.nature,
                    "stat_points": spec.stat_points, "item": spec.item, "ability": spec.ability,
                    "mega": spec.mega}
        context = BattleContext(weather=params.weather, terrain=params.terrain, trick_room=params.trick_room,
                                attacker_tailwind=params.attacker_tailwind, defender_tailwind=params.defender_tailwind)
        if params.stats:
            if not params.constraints:
                raise VGCError("stats requires constraints")
            constraints = [{"kind": c.kind, "move": c.move, "min_probability": c.min_probability,
                            "critical": c.critical, "context": context,
                            **({"attacker": build(c.attacker)} if c.attacker else {}),
                            **({"target": build(c.target) if isinstance(c.target, BenchmarkBuildInput) else c.target}
                               if c.target is not None else {})} for c in params.constraints]
            return _json(optimize_stat_points(eng, build(params.build), params.stats, constraints, params.natures))
        if params.stat is None:
            raise VGCError("give stat (single stat) or stats with constraints")
        goal = {"kind": params.kind, "context": context}
        if params.kind == "survive":
            if params.attacker is None or params.move is None:
                raise VGCError("survive requires attacker and move")
            goal.update(attacker=build(params.attacker), move=params.move, roll=params.roll)
        elif params.kind == "ko":
            if not isinstance(params.target, BenchmarkBuildInput) or params.move is None:
                raise VGCError("ko requires target build and move")
            goal.update(target=build(params.target), move=params.move,
                        hits=params.hits, guaranteed=params.guaranteed)
        else:
            if params.target is None:
                raise VGCError("outspeed requires target build or Speed integer")
            goal["target"] = build(params.target) if isinstance(params.target, BenchmarkBuildInput) else params.target
        return json.dumps(stat_requirement(eng, build(params.build), params.stat, goal),
                          ensure_ascii=False, separators=(",", ":"))
    except Exception as exc:
        return _err(exc)


class TurnActiveInput(BenchmarkBuildInput):
    side: int = Field(..., ge=0, le=1)
    slot: int = Field(..., ge=0, le=1)
    current_hp: Optional[int] = Field(default=None, ge=0, description="Omitted means full HP")
    status: Optional[str] = Field(default=None, pattern="^(brn|par|psn|tox|slp|frz)$")
    status_turns: Optional[int] = Field(default=None, ge=1, le=3, description="Remaining sleep or freeze counter before the next action")
    critical_stage: int = Field(default=0, ge=0, le=3, description="Declared bonus stage, such as +2 from Focus Energy")


class OutcomeActionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    side: int = Field(..., ge=0, le=1)
    slot: int = Field(..., ge=0, le=1)
    move: str
    target: Optional[list[int]] = Field(default=None, min_length=2, max_length=2,
                                        description="[side, slot] for single-target moves")


class TurnOutcomesInput(RegulationInput):
    actives: list[TurnActiveInput] = Field(..., min_length=2, max_length=4)
    actions: list[OutcomeActionInput] = Field(..., min_length=1, max_length=4)
    turns: int = Field(default=1, ge=1, le=2)
    weather: Optional[str] = None
    terrain: Optional[str] = None
    trick_room: bool = False
    side0_tailwind: bool = False
    side1_tailwind: bool = False
    field_abilities: list[str] = Field(default_factory=list)


@mcp.tool(
    name="vgc_turn_outcomes",
    annotations={"title": "Turn Outcomes", "readOnlyHint": True, "destructiveHint": False,
                 "idempotentHint": True, "openWorldHint": False},
)
async def vgc_turn_outcomes(params: TurnOutcomesInput) -> str:
    """Exact probability distribution of one or two doubles turns, without a session.

    Includes Speed ties, priority protection, full paralysis, accuracy, random critical hits,
    flinch, supported Berries, and retargeting from a fainted foe. HP is measured after the
    declared actions and before the final end-of-turn effects. If a required transition is
    unavailable, analysis.unsupported lists the reasons and the response omits probabilities.
    """
    try:
        eng = _engine(params.regulation_id)
        actives = []
        for spec in params.actives:
            mon = spec.build(eng)
            actives.append({"pokemon": eng.mega_evolve(mon) if spec.mega else mon, "side": spec.side,
                            "slot": spec.slot, "current_hp": spec.current_hp, "status": spec.status,
                            "status_turns": spec.status_turns, "critical_stage": spec.critical_stage})
        actions = [{"side": a.side, "slot": a.slot, "move": a.move, **({"target": a.target} if a.target else {})}
                   for a in params.actions]
        context = BattleContext(weather=params.weather, terrain=params.terrain, trick_room=params.trick_room,
                                attacker_tailwind=params.side0_tailwind, defender_tailwind=params.side1_tailwind,
                                field_abilities=tuple(params.field_abilities))
        return _json(turn_outcomes(eng, actives, actions, context, params.turns))
    except Exception as exc:
        return _err(exc)


class BringInput(RegulationInput):
    team: list[BringSlotInput] = Field(..., min_length=1, max_length=24)
    opponents: list[BringSlotInput] = Field(..., min_length=1, max_length=24)
    weather: Optional[str] = None
    terrain: Optional[str] = None
    trick_room: bool = False
    tailwind: bool = Field(default=False, description="Tailwind on the own side")
    opponent_tailwind: bool = Field(default=False, description="Tailwind on the opponents' side")
    include_leads: bool = False
    limit: int = Field(default=15, ge=1, le=100)


@mcp.tool(
    name="vgc_bring4",
    annotations={"title": "Bring and Lead Matchups", "readOnlyHint": True, "destructiveHint": False,
                 "idempotentHint": True, "openWorldHint": False},
)
async def vgc_bring4(params: BringInput) -> str:
    """Report factual matchups for every permitted selection, optionally including leads."""
    try:
        eng = _engine(params.regulation_id)
        def build(slot: BringSlotInput) -> BringMember:
            mon = slot.build(eng)
            if slot.mega and not slot.mega_form:
                mega_form = eng.mega_form_for_stone(mon.item, mon.name)
            else:
                mega_form = slot.mega_form
            return BringMember(mon, tuple(slot.moves), mega_form)
        context = BattleContext(weather=params.weather, terrain=params.terrain,
                                trick_room=params.trick_room, attacker_tailwind=params.tailwind,
                                defender_tailwind=params.opponent_tailwind)
        result = analyze_bring(eng, [build(slot) for slot in params.team],
                               [build(slot) for slot in params.opponents], context,
                               include_leads=params.include_leads)
        result["total_combinations"] = len(result["combinations"])
        result["combinations"] = result["combinations"][:params.limit]
        return json.dumps(result, ensure_ascii=False, separators=(",", ":"))
    except Exception as exc:
        return _err(exc)


# ----------------------------------------------------------------------- tools
@mcp.tool(
    name="vgc_list_regulations",
    annotations={"title": "List VGC Regulations", "readOnlyHint": True, "destructiveHint": False,
                 "idempotentHint": True, "openWorldHint": False},
)
async def vgc_list_regulations() -> str:
    """List every declared regulation and whether its catalogs are present on disk.

    Call this first to discover valid regulation_id values and to see whether a
    regulation still needs scraping before its data can be queried.

    Returns:
        str: JSON with schema:
        {"regulations": [{"regulation_id": str, "name": str, "allow_megas": bool,
                          "pokemon_count": int|null, "moveset_count": int|null,
                          "catalogs": {name: {"path": str, "exists": bool}},
                          "data_sources": {name: url}, "error": str (only if unloadable)}]}
    """
    try:
        repo = RegulationRepository()
        out: list[dict[str, Any]] = []
        for rid in repo.available():
            row: dict[str, Any] = {"regulation_id": rid}
            try:
                reg = repo.load(rid)
                row.update(name=reg.name, allow_megas=reg.allow_megas,
                           data_sources=dict(reg.data_sources))
                cats: dict[str, Any] = {}
                for cname in reg.catalogs:
                    p = reg.catalog_path(cname, must_exist=False)
                    cats[cname] = {"path": str(p.relative_to(ROOT)) if p.is_absolute() and ROOT in p.parents else str(p),
                                   "exists": p.exists()}
                row["catalogs"] = cats
                eng = _engine(rid)
                row["pokemon_count"] = len(eng.pokemon)
                row["moveset_count"] = len(eng.moves)
            except Exception as exc:
                row["error"] = str(exc)
            out.append(row)
        return _json({"regulations": out})
    except Exception as exc:
        return _err(exc)


class GetPokemonInput(RegulationInput):
    name: str = Field(..., description="Roster name, e.g. 'Mega Absol Z'", min_length=1)
    stat_points: dict[str, int] = Field(default_factory=dict, description="Optional Stat Points to compute final stats")
    nature: Optional[str] = Field(default=None, description="Optional nature for the computed stats")


class TypeEffectivenessInput(RegulationInput):
    move_type: str = Field(..., min_length=1, description="Attacking type, e.g. 'Fairy' or 'Ground'")
    species: str = Field(..., min_length=1, description="Defending roster species, including Mega forms")
    ability: Optional[str] = Field(default=None, description="Known defender Ability; Levitate grants a Ground immunity")
    attacker_ability: Optional[str] = Field(default=None, description="Known attacker Ability; Scrappy ignores the Ghost immunity to Normal/Fighting")


@mcp.tool(
    name="vgc_type_effectiveness",
    annotations={"title": "Type Effectiveness", "readOnlyHint": True, "destructiveHint": False,
                 "idempotentHint": True, "openWorldHint": False},
)
async def vgc_type_effectiveness(params: TypeEffectivenessInput) -> str:
    """Return the attacking type's multiplier against a roster species and known Ability."""
    try:
        eng = _engine(params.regulation_id)
        species = eng.resolve_species(params.species)
        return _json({"move_type": params.move_type, "species": species, "ability": params.ability, "attacker_ability": params.attacker_ability,
                      "effectiveness": eng.type_effectiveness(params.move_type, species, params.ability, params.attacker_ability)})
    except Exception as exc:
        return _err(exc)


@mcp.tool(
    name="vgc_get_pokemon",
    annotations={"title": "Get Pokémon Data", "readOnlyHint": True, "destructiveHint": False,
                 "idempotentHint": True, "openWorldHint": False},
)
async def vgc_get_pokemon(params: GetPokemonInput) -> str:
    """Get a Pokémon's types, base stats, abilities, and defensive type matchups.

    When stat_points/nature are supplied, also returns the final level-50 stats
    under the Champions Stat Point system.

    Returns:
        str: JSON with schema:
        {"name": str, "dex": str, "types": [str], "abilities": [str],
         "base": {stat: int}, "computed": {stat: int}|null,
         "weaknesses": {"x4": [str], "x2": [str]}, "resistances": {"x0_5": [str], "x0_25": [str]},
         "immunities": [str], "banned_moves": [str], "move_count": int}
    """
    try:
        eng = _engine(params.regulation_id)
        name = _resolve(eng, params.name)
        data = eng.pokemon[name]
        types = tuple(data["types"])
        result: dict[str, Any] = {
            "name": name, "dex": str(data.get("dex", "")), "types": list(types),
            "abilities": list(data["abilities"]), "base": dict(data["base"]),
            **effectiveness_buckets(types),
            "banned_moves": sorted(eng.regulation.banned_moves.get(name, [])),
            "move_count": len(eng.moves.get(name, {})),
        }
        if params.stat_points or params.nature:
            mon = MonSpec(name=name, stat_points=params.stat_points, nature=params.nature).build(eng)
            result["computed"] = {k: mon.stat(k) for k in STAT_KEYS}
            result["stat_points_total"] = sum(params.stat_points.values())
        else:
            result["computed"] = None
        return _json(result)
    except Exception as exc:
        return _err(exc)


class MovepoolInput(RegulationInput):
    name: str = Field(..., description="Roster name whose movepool to list", min_length=1)
    move_type: Optional[str] = Field(default=None, description="Filter by move type, e.g. 'Fairy'")
    category: Optional[str] = Field(default=None, description="Filter by 'Physical', 'Special' or 'Other'")
    min_power: Optional[int] = Field(default=None, description="Only moves with at least this base power", ge=0, le=300)
    contains: Optional[str] = Field(default=None, description="Substring match on the move name, e.g. 'Pulse'")
    limit: int = Field(default=200, description="Maximum moves to return", ge=1, le=500)


@mcp.tool(
    name="vgc_get_movepool",
    annotations={"title": "Get Movepool", "readOnlyHint": True, "destructiveHint": False,
                 "idempotentHint": True, "openWorldHint": False},
)
async def vgc_get_movepool(params: MovepoolInput) -> str:
    """List a Pokémon's legal moves in a regulation, with optional filters.

    Moves banned for that species by the regulation are excluded and reported
    separately. Use this to verify a set is legal before recommending it.

    Returns:
        str: JSON with schema:
        {"name": str, "total": int, "count": int,
         "moves": [{"move": str, "type": str, "category": str, "power": int|null,
                    "accuracy": str, "pp": int|null}],
         "excluded_banned": [str]}
    """
    try:
        eng = _engine(params.regulation_id)
        name = _resolve(eng, params.name)
        pool = eng.legal_moves(name)
        banned = set(eng.regulation.banned_moves.get(name, []))
        rows = []
        for mv, d in sorted(pool.items()):
            if mv in banned:
                continue
            if params.move_type and str(d.get("type", "")).lower() != params.move_type.lower():
                continue
            if params.category and not str(d.get("category", "")).lower().startswith(params.category.lower()):
                continue
            power = d.get("power")
            if params.min_power is not None and not (isinstance(power, int) and power >= params.min_power):
                continue
            if params.contains and params.contains.lower() not in mv.lower():
                continue
            rows.append({"move": mv, "type": d.get("type"), "category": d.get("category"),
                         "power": power, "accuracy": d.get("accuracy"), "pp": d.get("pp")})
        return _json({"name": name, "total": len(rows), "count": min(len(rows), params.limit),
                      "moves": rows[: params.limit], "excluded_banned": sorted(banned)})
    except Exception as exc:
        return _err(exc)


class SearchInput(RegulationInput):
    types: list[str] = Field(default_factory=list, description="Require ALL of these types, e.g. ['Steel','Dragon']", max_length=2)
    ability: Optional[str] = Field(default=None, description="Require this ability, e.g. 'Prankster', 'Grassy Surge'")
    knows_move: Optional[str] = Field(default=None, description="Require this move in the legal movepool, e.g. 'Rage Powder'")
    min_stats: dict[str, int] = Field(default_factory=dict, description="Minimum BASE stats, e.g. {'spe':100,'atk':120}")
    megas_only: bool = Field(default=False, description="Restrict to Mega forms")
    name_contains: Optional[str] = Field(default=None, description="Case-insensitive substring of the roster name, e.g. 'raichu'")
    limit: int = Field(default=60, description="Maximum results", ge=1, le=400)


@mcp.tool(
    name="vgc_search_pokemon",
    annotations={"title": "Search Roster", "readOnlyHint": True, "destructiveHint": False,
                 "idempotentHint": True, "openWorldHint": False},
)
async def vgc_search_pokemon(params: SearchInput) -> str:
    """Filter the roster by type, ability, known move, and base-stat thresholds.

    The workhorse for team building: answers questions like "who has Rage Powder",
    "which Fairy types have base Speed 100+", "which Megas have Intimidate".

    Returns:
        str: JSON with schema:
        {"total": int, "count": int, "results": [{"name": str, "types": [str],
         "abilities": [str], "base": {stat: int}, "bst": int}]}
    """
    try:
        eng = _engine(params.regulation_id)
        bad = set(params.min_stats) - set(STAT_KEYS)
        if bad:
            return _err(ValueError(f"unknown stat keys {sorted(bad)}; use {list(STAT_KEYS)}"))
        out = []
        for name, d in eng.pokemon.items():
            if params.megas_only and not name.startswith("Mega "):
                continue
            if params.name_contains and params.name_contains.lower() not in name.lower():
                continue
            mtypes = [t.lower() for t in d["types"]]
            if params.types and not all(t.lower() in mtypes for t in params.types):
                continue
            if params.ability and params.ability.lower() not in [a.lower() for a in d["abilities"]]:
                continue
            base = d["base"]
            if any(base.get(k, 0) < v for k, v in params.min_stats.items()):
                continue
            if params.knows_move:
                pool = eng.moves.get(name, {})
                hit = next((m for m in pool if m.lower() == params.knows_move.lower()), None)
                if not hit or eng.regulation.is_move_banned(name, hit):
                    continue
            out.append({"name": name, "types": list(d["types"]), "abilities": list(d["abilities"]),
                        "base": dict(base), "bst": sum(base.values())})
        out.sort(key=lambda r: -r["bst"])
        return _json({"total": len(out), "count": min(len(out), params.limit),
                      "results": out[: params.limit]})
    except Exception as exc:
        return _err(exc)


class DamageInput(RegulationInput):
    attacker: MonSpec = Field(..., description="Attacking Pokémon configuration")
    defender: MonSpec = Field(..., description="Defending Pokémon configuration")
    move: str = Field(..., description="Move name, e.g. 'Aura Sphere'", min_length=1)
    rain: bool = Field(default=False, description="Deprecated: use weather='rain'.")
    sun: bool = Field(default=False, description="Deprecated: use weather='sun'.")
    weather: Optional[str] = Field(default=None, description="Optional field weather: rain, primordialsea, sun, sand, or snow. Do not combine with rain/sun.")
    field_abilities: list[str] = Field(default_factory=list, description="Abilities of the other active Pokémon: weather suppressors (Cloud Nine) and auras (Fairy Aura, Dark Aura)", max_length=4)
    defender_ally_abilities: list[str] = Field(default_factory=list, description="Ability of the defender's active ally, e.g. Friend Guard (x0.75)", max_length=1)
    charge_state: str = Field(default="fresh", pattern="^(fresh|charged)$", description="Use charged only on the attack turn after a two-turn move charged")
    terrain: Optional[str] = Field(default=None, description="Optional field terrain: electric, grassy, misty, or psychic.")
    attacker_tera_type: Optional[str] = Field(default=None, description="Attacker's active Tera Type. Rejected unless the regulation declares allow_tera (no current Champions regulation does).")
    defender_tera_type: Optional[str] = Field(default=None, description="Defender's active Tera Type. Rejected unless the regulation declares allow_tera (no current Champions regulation does).")
    attacker_grounded: Optional[bool] = Field(default=None, description="Override automatic grounding detection")
    defender_grounded: Optional[bool] = Field(default=None, description="Override automatic grounding detection")
    attacker_status: Optional[str] = Field(default=None, description="Attacker status: brn, par, psn, tox, slp, or frz")
    attacker_slow_start_active: bool = Field(default=True, description="Slow Start attacker still in its first 5 turns (Attack halved); false after that")
    attacker_flash_fire: bool = Field(default=False, description="Attacker's Flash Fire is active (absorbed a Fire move): x1.5 to its Fire moves; kept after Mega Evolution (Heatran -> Mega Heatran)")
    defender_status: Optional[str] = Field(default=None, description="Defender status: brn, par, psn, tox, slp, or frz")
    spread: Optional[bool] = Field(default=None, description="Override automatic spread detection")
    targets_alive: int = Field(default=2, description="Number of live targets hit by an area move", ge=1, le=3)
    helping_hand: bool = Field(default=False, description="Helping Hand supports this attack (1.5x)")
    screen: bool = Field(default=False, description="Deprecated legacy field: Reflect or Light Screen on defender; mapped to BattleContext")
    attack_boost: int = Field(default=0, description="Deprecated: use attacker_atk_stage or attacker_spa_stage", ge=-6, le=6)
    defense_boost: int = Field(default=0, description="Deprecated: use defender_def_stage or defender_spd_stage", ge=-6, le=6)
    attacker_atk_stage: int = Field(default=0, ge=-6, le=6)
    attacker_spa_stage: int = Field(default=0, ge=-6, le=6)
    defender_def_stage: int = Field(default=0, ge=-6, le=6)
    defender_spd_stage: int = Field(default=0, ge=-6, le=6)
    attacker_accuracy_stage: int = Field(default=0, ge=-6, le=6)
    defender_evasion_stage: int = Field(default=0, ge=-6, le=6)
    attacker_critical_stage: int = Field(default=0, ge=0, le=3, description="Declared bonus stage, such as +2 from Focus Energy")
    extra_modifier: float = Field(default=1.0, description="Manual multiplier only for a verified effect not modeled by the engine. Do not use for Sharpness, Aerilate, weather, terrain, STAB, Tera, screens, or supported items/abilities; those are applied automatically.", gt=0, le=8)
    critical: bool = Field(default=False, description="Treat as a critical hit")
    defender_current_hp: Optional[int] = Field(default=None, description="Current defender HP; omitted means full HP", ge=1)
    attacker_current_hp: Optional[int] = Field(default=None, description="Current attacker HP (Endeavor, Final Gambit, Eruption/Water Spout/Dragon Energy, Flail/Reversal); omitted means full HP", ge=1)
    allies_fainted: int = Field(default=0, description="Faints on the attacker's side so far (Last Respects: 50 + 50 each, max 100)", ge=0, le=100)
    times_hit: int = Field(default=0, description="Damaging hits the attacker has taken this battle (Rage Fist: 50 + 50 each, max 6)", ge=0)
    stats_lowered_this_turn: bool = Field(default=False, description="The attacker had a stat lowered this turn (Lash Out doubles)")
    last_move_failed: bool = Field(default=False, description="The attacker's move last turn failed; being blocked by Protect does not count (Stomping Tantrum doubles)")
    include_critical: bool = Field(default=True, description="Include random critical hits in the probability. critical=true still forces a critical hit.")
    distribution: bool = Field(default=False, description="Add hp_after: the target's remaining HP -> exact probability (misses, random critical hits and accuracy included)")


@mcp.tool(
    name="vgc_calculate_damage",
    annotations={"title": "Calculate Damage", "readOnlyHint": True, "destructiveHint": False,
                 "idempotentHint": True, "openWorldHint": False},
)
async def vgc_calculate_damage(params: DamageInput) -> str:
    """Calculate damage for one move under the Champions Stat Point system.

    Applies the regulation's move power overrides and rejects moves banned for
    that species. Percentages are of the defender's max HP.

    Returns:
        str: JSON with schema:
        {"attacker": str, "defender": str, "move": str, "type": str, "power": int,
         "low": int, "high": int, "pct_low": float, "pct_high": float,
         "effectiveness": float, "defender_hp": int, "ohko": bool, "possible_ohko": bool,
         "survives_with": str|null, "applied_damage_rules": [str],
         "charging": bool, "charge_boost": {stat: int}, "charge_rules": [str],
         "consumed_item": str|null, "self_boost_rules": [str],
         "min_hits": int, "max_hits": int, "hit_count_rule": str|null, "per_hit": [object],
         "attacker_stats": {stat: int}, "defender_stats": {stat: int}}

        "ohko" means guaranteed; "possible_ohko" means the high roll suffices.
    """
    try:
        eng = _engine(params.regulation_id)
        atk = params.attacker.build(eng)
        dfn = params.defender.build(eng)
        pool = eng.legal_moves(atk.name)
        move = next((m for m in pool if m.lower() == params.move.lower()), None)
        if move is None:
            if eng.regulation.is_move_banned(atk.name, params.move):
                raise MoveBanned(f"'{params.move}' is banned on {atk.name} in {params.regulation_id}.")
            near = [m for m in pool if params.move.lower() in m.lower()][:8]
            hint = f" Close matches in its movepool: {', '.join(near)}." if near else ""
            raise MoveNotInMovepool(f"'{params.move}' is not in {atk.name}'s movepool for "
                                    f"{params.regulation_id}.{hint} Use vgc_get_movepool to list legal moves.", near)
        if params.weather and (params.rain or params.sun):
            return _err(ValueError("use weather or the legacy rain/sun flags, not both."))
        weather = params.weather or ("rain" if params.rain else "sun" if params.sun else None)
        if params.attack_boost and (params.attacker_atk_stage or params.attacker_spa_stage):
            raise ValueError("attack_boost cannot be combined with attacker_atk_stage or attacker_spa_stage")
        if params.defense_boost and (params.defender_def_stage or params.defender_spd_stage):
            raise ValueError("defense_boost cannot be combined with defender_def_stage or defender_spd_stage")
        physical = pool[move]["category"] == "Physical"
        context = BattleContext(
            weather=weather, field_abilities=tuple(params.field_abilities),
            terrain=params.terrain, attacker_tera_type=params.attacker_tera_type,
            defender_tera_type=params.defender_tera_type, attacker_grounded=params.attacker_grounded,
            defender_grounded=params.defender_grounded, defender_screen=params.screen,
            attacker_status=params.attacker_status, defender_status=params.defender_status,
            attacker_flash_fire=params.attacker_flash_fire,
            attacker_slow_start_active=params.attacker_slow_start_active,
            attacker_attack_stage=params.attacker_atk_stage + (params.attack_boost if physical else 0),
            attacker_special_attack_stage=params.attacker_spa_stage + (params.attack_boost if not physical else 0),
            defender_defense_stage=params.defender_def_stage + (params.defense_boost if physical else 0),
            defender_special_defense_stage=params.defender_spd_stage + (params.defense_boost if not physical else 0),
            attacker_accuracy_stage=params.attacker_accuracy_stage,
            defender_evasion_stage=params.defender_evasion_stage,
            attacker_critical_stage=params.attacker_critical_stage,
        )
        r = eng.damage(atk, dfn, move, spread=params.spread,
                       targets_alive=params.targets_alive, helping_hand=params.helping_hand,
                       extra_modifier=params.extra_modifier,
                       critical=params.critical, defender_current_hp=params.defender_current_hp,
                       context=context, charge_state=params.charge_state,
                       attacker_current_hp=params.attacker_current_hp, allies_fainted=params.allies_fainted,
                       times_hit=params.times_hit, stats_lowered_this_turn=params.stats_lowered_this_turn,
                       last_move_failed=params.last_move_failed,
                       defender_ally_abilities=tuple(params.defender_ally_abilities),
                       distribution=params.distribution, include_critical=params.include_critical)
        meta = pool[move]
        out = {"attacker": atk.name, "defender": dfn.name, "move": move,
               "type": r["move_type"], "power": r["power"], "power_rules": r["power_rules"],
               "fixed_damage_rule": r["fixed_damage_rule"],
               "effective_power": r["effective_power"], "target": r["target"],
               "spread": r["spread"], "targets_alive": r["targets_alive"],
               "accuracy": r["accuracy"], "ko_probability": r["ko_probability"],
               "ko_probability_exact": r["ko_probability_exact"], "critical_chance": r["critical_chance"],
               "rolls": r["rolls"], "analysis": r["analysis"],
               **({"hp_after": r["hp_after"]} if "hp_after" in r else {}),
               "terrain_move_rules": r["terrain_move_rules"],
               "field_damage_rules": r["field_damage_rules"],
               "support_damage_rules": r["support_damage_rules"],
               "attacker_grounded": r["attacker_grounded"], "defender_grounded": r["defender_grounded"],
               "low": r["low"], "high": r["high"], "pct_low": round(r["pct_low"], 1),
               "pct_high": round(r["pct_high"], 1), "effectiveness": r["effectiveness"],
               "defender_hp": r["hp"], "ohko": r["ohko"], "possible_ohko": r["possible_ohko"],
               "would_ohko": r["would_ohko"], "would_possible_ohko": r["would_possible_ohko"],
               "survives_with": r["survives_with"], "ability_rules": r["ability_rules"],
               "attacker_ability": r["attacker_ability"], "defender_ability": r["defender_ability"],
               "charging": r["charging"], "charge_state": r["charge_state"],
               "charge_boost": r["charge_boost"], "charge_rules": r["charge_rules"],
               "consumed_item": r["consumed_item"],
               "self_boost_rules": r["self_boost_rules"],
               "attacker_stage_changes": r["attacker_stage_changes"],
               "ability_source": r["ability_source"],
               "defender_ability_source": r["defender_ability_source"],
               "applied_damage_rules": r["applied_damage_rules"],
               "item_damage_rules": r["item_damage_rules"],
               "defender_ability_rules": r["defender_ability_rules"],
               "status_damage_rules": r["status_damage_rules"],
                "limitations": r["limitations"],
               "min_hits": r["min_hits"], "max_hits": r["max_hits"], "per_hit": r["per_hit"],
               "hit_count_rule": r["hit_count_rule"],
               "per_hit_state_rules": r["per_hit_state_rules"],
               "defender_defense_stage_after": r["defender_defense_stage_after"],
               "defender_special_defense_stage_after": r["defender_special_defense_stage_after"],
               "defender_speed_stage_after": r["defender_speed_stage_after"],
               "expected_hits": r["expected_hits"], "expected_low": r["expected_low"],
               "expected_high": r["expected_high"], "weight_power_rule": r["weight_power_rule"],
               "attacker_stats": {k: atk.stat(k) for k in STAT_KEYS},
               "defender_stats": {k: dfn.stat(k) for k in STAT_KEYS},
               "warnings": _ability_warnings(atk, dfn)}
        return _json(out)
    except Exception as exc:
        return _err(exc)


class SpeedInput(RegulationInput):
    pokemon: list[MonSpec] = Field(default_factory=list, description="Configured Pokémon to rank. Leave empty to rank the whole roster at max Speed investment.")
    assume_max_speed: bool = Field(default=True, description="When pokemon is empty, rank the roster at 32 Speed SP with a positive nature")
    limit: int = Field(default=40, description="Maximum entries returned", ge=1, le=400)


@mcp.tool(
    name="vgc_speed_tiers",
    annotations={"title": "Speed Tiers", "readOnlyHint": True, "destructiveHint": False,
                 "idempotentHint": True, "openWorldHint": False},
)
async def vgc_speed_tiers(params: SpeedInput) -> str:
    """Rank Pokémon by final Speed, fastest first.

    With an explicit list, ranks exactly those builds. With an empty list, ranks the
    whole roster at the benchmark investment so you can read the format's speed tiers.

    Returns:
        str: JSON with schema:
        {"benchmark": str, "count": int,
         "tiers": [{"pokemon": str, "speed": int, "base_speed": int}]}
    """
    try:
        eng = _engine(params.regulation_id)
        if params.pokemon:
            mons = [s.build(eng) for s in params.pokemon]
            bench = "explicit builds"
        else:
            sp = {"spe": 32} if params.assume_max_speed else None
            nat = {"spe": 1.1, "atk": 0.9} if params.assume_max_speed else None
            mons = [eng.create_pokemon(n, stat_points=sp, nature=nat) for n in eng.pokemon]
            bench = "32 Speed SP + positive nature" if params.assume_max_speed else "0 SP, neutral nature"
        tiers = rank_speed(eng, mons)[: params.limit]
        return _json({"benchmark": bench, "count": len(tiers),
                     "warnings": _ability_warnings(*mons) if params.pokemon else
                     (["Abilities are unspecified for multi-ability roster species; ability effects not applied"]),
                     "tiers": [{"pokemon": t.pokemon, "speed": t.speed,
                                "base_speed": eng.pokemon[t.pokemon]["base"]["spe"]} for t in tiers]})
    except Exception as exc:
        return _err(exc)


class TurnActionInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    spec: MonSpec
    side: int = Field(..., ge=0, le=1)
    slot: int = Field(default=0, ge=0, le=1)
    move: Optional[str] = None
    item_consumed: bool = False
    speed_stage: Optional[int] = Field(default=None, ge=-6, le=6)
    status: Optional[str] = None
    current_hp: Optional[int] = Field(default=None, ge=0)


class TurnOrderInput(RegulationInput):
    attacker: Optional[MonSpec] = Field(default=None, description="First active Pokémon configuration")
    defender: Optional[MonSpec] = Field(default=None, description="Second active Pokémon configuration")
    pokemon: Optional[list[TurnActionInput]] = Field(default=None, min_length=2, max_length=4)
    weather: Optional[str] = Field(default=None, description="rain, sun, sand, or snow")
    field_abilities: list[str] = Field(default_factory=list)
    trick_room: bool = Field(default=False, description="Whether Trick Room is active")
    attacker_tailwind: bool = Field(default=False, description="Whether the attacker's side has Tailwind")
    defender_tailwind: bool = Field(default=False, description="Whether the defender's side has Tailwind")
    attacker_paralyzed: bool = Field(default=False, description="Whether the attacker is paralyzed")
    defender_paralyzed: bool = Field(default=False, description="Whether the defender is paralyzed")
    attacker_status: Optional[str] = Field(default=None, description="Attacker status; par also applies the Speed penalty")
    defender_status: Optional[str] = Field(default=None, description="Defender status; par also applies the Speed penalty")
    attacker_speed_stage: int = Field(default=0, ge=-6, le=6)
    defender_speed_stage: int = Field(default=0, ge=-6, le=6)
    attacker_slow_start_active: bool = Field(default=True, description="Slow Start holder on side 0 is in its first 5 turns (Speed halved)")
    defender_slow_start_active: bool = Field(default=True, description="Slow Start holder on side 1 is in its first 5 turns (Speed halved)")


@mcp.tool(
    name="vgc_turn_order",
    annotations={"title": "Resolve Turn Order", "readOnlyHint": True, "destructiveHint": False,
                 "idempotentHint": True, "openWorldHint": False},
)
async def vgc_turn_order(params: TurnOrderInput) -> str:
    """Resolve move order for two active Pokémon from declared public field state.

    Supports Speed stages, Tailwind, Trick Room, paralysis, Choice Scarf,
    Iron Ball, and weather Speed Abilities. Equal values are reported as a
    deterministic alphabetical order but remain a random speed tie in battle.
    """
    try:
        eng = _engine(params.regulation_id)
        context = BattleContext(
            weather=params.weather, trick_room=params.trick_room, field_abilities=tuple(params.field_abilities),
            attacker_tailwind=params.attacker_tailwind, defender_tailwind=params.defender_tailwind,
            attacker_paralyzed=params.attacker_paralyzed, defender_paralyzed=params.defender_paralyzed,
            attacker_status=params.attacker_status, defender_status=params.defender_status,
            attacker_speed_stage=params.attacker_speed_stage, defender_speed_stage=params.defender_speed_stage,
            attacker_slow_start_active=params.attacker_slow_start_active,
            defender_slow_start_active=params.defender_slow_start_active,
        )
        if params.pokemon is not None:
            entries = [dict(pokemon=entry.spec.build(eng), side=entry.side, slot=entry.slot,
                            move=entry.move, item_consumed=entry.item_consumed,
                            status=entry.status,
                            **({"speed_stage": entry.speed_stage} if entry.speed_stage is not None else {}),
                            **({"current_hp": entry.current_hp} if entry.current_hp is not None else {}))
                       for entry in params.pokemon]
            rows = order_actions(eng, entries, context)
            ties = [[{"side": row["side"], "slot": row["slot"]} for row in rows if row["tie_group"] == group]
                    for group in sorted({row["tie_group"] for row in rows if row["tie_group"] is not None})]
            return _json({"trick_room": context.trick_room, "weather": context.weather,
                          "speed_tie": bool(ties), "speed_ties": ties,
                          "warnings": _ability_warnings(*(entry["pokemon"] for entry in entries))
                          + list(eng.mechanics.speed_limitations(tuple(entry["pokemon"].ability for entry in entries)))
                          + list(eng.mechanics.speed_notes(tuple(entry["pokemon"].ability for entry in entries))),
                          "order": rows})
        if params.attacker is None or params.defender is None:
            raise VGCError("provide attacker and defender, or pokemon with 2 to 4 entries")
        atk = params.attacker.build(eng)
        dfn = params.defender.build(eng)
        tiers = turn_order(eng, atk, dfn, context)
        return _json({"trick_room": context.trick_room, "weather": context.weather,
                     "speed_tie": tiers[0].speed == tiers[1].speed,
                     "warnings": _ability_warnings(atk, dfn)
                     + list(eng.mechanics.speed_limitations((atk.ability, dfn.ability)))
                     + list(eng.mechanics.speed_notes((atk.ability, dfn.ability))),
                     "order": [{"pokemon": tier.pokemon, "effective_speed": tier.speed} for tier in tiers]})
    except Exception as exc:
        return _err(exc)


class SessionStartInput(RegulationInput):
    left_team: list[MonSpec] = Field(..., min_length=1, max_length=6, description="First side's legal Pokémon builds")
    right_team: list[MonSpec] = Field(..., min_length=1, max_length=6, description="Second side's legal Pokémon builds")
    initial_active_count: int = Field(default=2, ge=1, le=2, description="Initial active Pokémon per side")
    weather: Optional[str] = Field(default=None, description="Initial public weather: rain, primordialsea, sun, sand, or snow")
    terrain: Optional[str] = Field(default=None, description="Initial public terrain")
    trick_room: bool = False
    tailwind_sides: list[int] = Field(default_factory=list, description="Sides with initial Tailwind (0, 1)")


class SessionIdInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    session_id: str = Field(..., min_length=1, description="ID returned by vgc_session_start")
    include_events: bool = False


class SessionSwitchInput(SessionIdInput):
    side: int = Field(..., ge=0, le=1, description="Side index: 0 for left, 1 for right")
    active_slot: int = Field(..., ge=0, le=1, description="Active slot to replace")
    reserve_index: int = Field(..., ge=0, le=5, description="Reserve slot to bring in")


class SessionMoveActionInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    side: int = Field(..., ge=0, le=1)
    active_slot: int = Field(..., ge=0, le=1)
    move: str = Field(..., min_length=1)
    target_side: int = Field(..., ge=0, le=1)
    target_slot: int = Field(..., ge=0, le=1)
    roll: str = Field(default="low", pattern="^(low|high)$")
    hits: Optional[int] = Field(default=None, ge=1, le=10)
    pivot_reserve_index: Optional[int] = Field(default=None, ge=0, le=5)


class SessionResolveInput(SessionIdInput):
    actions: list[SessionMoveActionInput] = Field(..., min_length=0, max_length=4,
        description="Declared actions; may be empty when stored charge moves release automatically")


@mcp.tool(
    name="vgc_session_start",
    annotations={"title": "Start Battle Session", "readOnlyHint": False, "destructiveHint": False,
                 "idempotentHint": False, "openWorldHint": False},
)
async def vgc_session_start(params: SessionStartInput) -> str:
    """Create an in-memory, identified doubles session and return its snapshot.

    Sessions are process-local and LRU-bounded; retain the returned session_id for
    snapshot, switch, and turn tools. Lead Abilities are not auto-resolved yet.
    """
    try:
        eng = _engine(params.regulation_id)
        if len(set(params.tailwind_sides)) != len(params.tailwind_sides) or any(
                side not in (0, 1) for side in params.tailwind_sides):
            raise VGCError("tailwind_sides must be a subset of {0, 1}")
        left = [spec.build(eng) for spec in params.left_team]
        right = [spec.build(eng) for spec in params.right_team]
        session = BattleSession.create(
            left,
            right,
            context=BattleContext(weather=params.weather, terrain=params.terrain,
                                  trick_room=params.trick_room,
                                  attacker_tailwind=0 in params.tailwind_sides,
                                  defender_tailwind=1 in params.tailwind_sides),
            initial_active_count=params.initial_active_count,
            regulation_id=eng.regulation.regulation_id,
        )
        _SESSIONS.add(session)
        return _json(_session_snapshot(session))
    except Exception as exc:
        return _err(exc)


@mcp.tool(
    name="vgc_session_snapshot",
    annotations={"title": "Get Battle Session", "readOnlyHint": True, "destructiveHint": False,
                 "idempotentHint": True, "openWorldHint": False},
)
async def vgc_session_snapshot(params: SessionIdInput) -> str:
    """Return the latest public state and event history for a session."""
    try:
        return _json(_session_snapshot(_SESSIONS.get(params.session_id), include_events=params.include_events))
    except Exception as exc:
        return _err(exc)


@mcp.tool(
    name="vgc_session_switch",
    annotations={"title": "Switch In Session", "readOnlyHint": False, "destructiveHint": False,
                 "idempotentHint": False, "openWorldHint": False},
)
async def vgc_session_switch(params: SessionSwitchInput) -> str:
    """Perform one declared switch and return the updated session state and effects."""
    try:
        session = _SESSIONS.get(params.session_id)
        before = len(session.events)
        effects = session.switch_in(params.side, params.active_slot, params.reserve_index)
        return _json({"effects": effects, "events": session.events[before:],
                      "session": _session_snapshot(session)})
    except Exception as exc:
        return _err(exc)


@mcp.tool(
    name="vgc_session_advance_turn",
    annotations={"title": "Advance Session Turn", "readOnlyHint": False, "destructiveHint": False,
                 "idempotentHint": False, "openWorldHint": False},
)
async def vgc_session_advance_turn(params: SessionIdInput) -> str:
    """Advance the turn counter only; end-of-turn effects are not resolved yet."""
    try:
        session = _SESSIONS.get(params.session_id)
        session.advance_turn()
        return _json(_session_snapshot(session))
    except Exception as exc:
        return _err(exc)


@mcp.tool(
    name="vgc_session_resolve_actions",
    annotations={"title": "Resolve Session Actions", "readOnlyHint": False, "destructiveHint": False,
                 "idempotentHint": False, "openWorldHint": False},
)
async def vgc_session_resolve_actions(params: SessionResolveInput) -> str:
    """Resolve declared actions by priority and effective Speed.

    Each action must declare low/high damage roll and may declare a multi-hit
    count. Parting Shot may declare pivot_reserve_index; Misty Explosion self-KO,
    charge moves and Protect are resolved. Other status moves, broad redirection,
    and end-of-turn effects remain outside this action resolver.
    """
    try:
        session = _SESSIONS.get(params.session_id)
        if not session.regulation_id:
            return _err(StateRequired("session has no regulation; create it again with vgc_session_start."))
        actions = [MoveAction(**action.model_dump()) for action in params.actions]
        events = session.resolve_actions(_engine(session.regulation_id), actions)
        return _json({"events": events, "session": _session_snapshot(session)})
    except Exception as exc:
        return _err(exc)


@mcp.tool(
    name="vgc_session_close",
    annotations={"title": "Close Battle Session", "readOnlyHint": False, "destructiveHint": True,
                 "idempotentHint": True, "openWorldHint": False},
)
async def vgc_session_close(params: SessionIdInput) -> str:
    """Discard one process-local session when it is no longer needed."""
    try:
        _SESSIONS.remove(params.session_id)
        return json.dumps({"closed": params.session_id}, ensure_ascii=False)
    except Exception as exc:
        return _err(exc)


class TeamSlotInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid", populate_by_name=True)
    name: str = Field(
        ..., validation_alias=AliasChoices("pokemon", "name"), serialization_alias="pokemon",
        description="Roster name", min_length=1,
    )
    item: Optional[str] = Field(default=None, description="Held item")
    ability: Optional[str] = Field(default=None, description="Ability to verify against the species")
    moves: list[str] = Field(default_factory=list, description="Up to 4 moves to verify against the movepool", max_length=4)
    stat_points: dict[str, int] = Field(default_factory=dict, description="Stat Points; checked for the 66 total / 32 per stat limits")
    nature: Optional[str] = Field(default=None, description="Nature to verify, e.g. 'Timid' or 'Adamant'")
    tera_type: Optional[str] = Field(default=None, description="Declared Tera Type; an error unless the regulation declares allow_tera (no current Champions regulation does)")
    mega: bool = Field(default=False, description="Whether this base species is intended to Mega Evolve; requires its matching Mega Stone")


class ValidateTeamInput(RegulationInput):
    team: list[TeamSlotInput] = Field(..., description="The Battle Team, up to 6 Pokémon", min_length=1, max_length=6)


@mcp.tool(
    name="vgc_validate_team",
    annotations={"title": "Validate Team Legality", "readOnlyHint": True, "destructiveHint": False,
                 "idempotentHint": True, "openWorldHint": False},
)
async def vgc_validate_team(params: ValidateTeamInput) -> str:
    """Check a team against the regulation: Species Clause, Item Clause, bans, Mega and
    restricted limits, plus per-slot ability, move legality and Stat Point budget.

    Run this before recommending any team.

    Returns:
        str: JSON with schema:
        {"legal": bool, "regulation_id": str,
         "team_errors": [str], "validation_notes": [str], "slot_errors": {pokemon: [str]},
         "slots": [{"pokemon": str, "types": [str], "item": str|null,
                    "stat_points_total": int, "computed": {stat: int}|null}]}
    """
    try:
        eng = _engine(params.regulation_id)
        slot_errors: dict[str, list[str]] = {}
        slots_out, rule_slots = [], []
        for s in params.team:
            issues: list[str] = []
            try:
                name = _resolve(eng, s.name)
            except ValueError as exc:
                slot_errors[s.name] = [str(exc)]
                continue
            data = eng.pokemon[name]
            rule_slot = TeamSlot(
                name, s.item, s.ability, tuple(s.moves), s.stat_points,
                s.nature, s.tera_type, s.mega,
            )
            # Stat Point limits (66 total / 32 per stat) are game rules, not caller input.
            issues = validate_slot(eng, rule_slot)
            total = sum(value for value in s.stat_points.values() if type(value) is int)
            if issues:
                slot_errors[name] = issues
            computed = None
            if s.stat_points and not stat_point_errors(s.stat_points):   # an illegal spread is reported, not built
                mon = eng.create_pokemon(name, stat_points=s.stat_points, nature=_nature_map(s.nature) or None)
                computed = {k: mon.stat(k) for k in STAT_KEYS}
            slots_out.append({"pokemon": name, "types": list(data["types"]), "item": s.item,
                              "stat_points_total": total, "computed": computed})
            rule_slots.append(rule_slot)
        team_errors = validate_team(eng, rule_slots, include_set_errors=False)
        return _json({"legal": not team_errors and not slot_errors,
                      "regulation_id": eng.regulation.regulation_id,
                      "team_errors": team_errors, "validation_notes": validation_notes(eng),
                      "warnings": set_warnings(eng, rule_slots),
                      "checks_skipped": validation_notes(eng),
                      "slot_errors": slot_errors,
                      "slots": slots_out})
    except Exception as exc:
        return _err(exc)


class ScrapeCommand(str, Enum):
    CATALOG = "catalog"
    MOVESETS = "movesets"
    VALIDATE = "validate"


class ScrapeInput(RegulationInput):
    command: ScrapeCommand = Field(
        ...,
        description="'validate' checks the regulation JSON offline; 'catalog' refreshes regulation deltas; 'movesets' fetches regulation-legal moves from Serebii",
    )
    max_pages: int = Field(default=0, description="Fetch at most this many uncached pages, 0 for all. Use 20-40 to stay inside the client timeout; the cache makes runs resumable.", ge=0, le=1000)
    delay: float = Field(default=0.75, description="Seconds between source requests", ge=0.0, le=10.0)
    timeout_seconds: int = Field(default=600, description="Abort the run after this long", ge=10, le=3600)


@mcp.tool(
    name="vgc_scrape",
    annotations={"title": "Refresh Regulation Catalogs", "readOnlyHint": False, "destructiveHint": False,
                 "idempotentHint": False, "openWorldHint": True},
)
async def vgc_scrape(params: ScrapeInput, ctx: Context) -> str:
    """Refresh a regulation's catalogs from its declared sources, or validate its JSON.

    This runs on the machine hosting the catalogs, which is the only side with network
    access to Serebii and GameWith. Writes the Markdown catalogs the other tools read.

    Runs are resumable: partial fetches persist in the regulation's cache, so repeated
    calls with a bounded max_pages will finish a large scrape across several calls.

    Returns:
        str: JSON with schema:
        {"command": str, "regulation_id": str, "exit_code": int, "ok": bool,
         "stdout_tail": str, "stderr_tail": str, "changed_files": [{"path": str, "bytes": int}],
         "hint": str (only on failure)}

    Examples:
        - "check the M-C config is well formed" -> command='validate'
        - "pull the new Pokémon and items for M-C" -> command='catalog'
        - "finish the movesets, a bit at a time" -> command='movesets', max_pages=30
        - Don't use when: you only want to read data (use the query tools instead)
    """
    try:
        if not SCRAPER.exists():
            return _error_response("internal_error", f"scraper entrypoint not found at {SCRAPER}.")
        eng_reg = RegulationRepository().load(params.regulation_id.upper())
        before = {}
        for cname in eng_reg.catalogs:
            p = eng_reg.catalog_path(cname, must_exist=False)
            before[str(p)] = p.stat().st_mtime_ns if p.exists() else None

        argv = [sys.executable, str(SCRAPER), params.command.value, params.regulation_id.upper()]
        if params.command is ScrapeCommand.MOVESETS:
            argv += ["--max-pages", str(params.max_pages), "--delay", str(params.delay)]
        await ctx.log_info(f"running: {' '.join(argv[1:])}")
        await ctx.report_progress(0.1, f"{params.command.value} {params.regulation_id.upper()} started")

        def _run() -> subprocess.CompletedProcess:
            return subprocess.run(argv, cwd=str(ROOT), capture_output=True, text=True,
                                  timeout=params.timeout_seconds)

        try:
            proc = await asyncio.to_thread(_run)
        except subprocess.TimeoutExpired:
            return json.dumps({"command": params.command.value, "regulation_id": params.regulation_id.upper(),
                               "ok": False, "exit_code": None,
                               "hint": (f"Timed out after {params.timeout_seconds}s. The cache kept whatever was "
                                        f"fetched — call again with a smaller max_pages to continue.")}, indent=2)
        await ctx.report_progress(1.0, "finished")

        changed = []
        for path, old in before.items():
            p = Path(path)
            if p.exists() and p.stat().st_mtime_ns != old:
                changed.append({"path": p.name, "bytes": p.stat().st_size})
        ok = proc.returncode == 0
        out: dict[str, Any] = {"command": params.command.value,
                               "regulation_id": params.regulation_id.upper(),
                               "exit_code": proc.returncode, "ok": ok,
                               "stdout_tail": proc.stdout[-2000:], "stderr_tail": proc.stderr[-2000:],
                               "changed_files": changed}
        if not ok:
            out["hint"] = ("Non-zero exit. A 404 on a single source page usually means a slug with an "
                           "apostrophe or space; the run is resumable, so retry after fixing that entry.")
        _ENGINES.pop(params.regulation_id.upper(), None)  # force reload of refreshed catalogs
        return _json(out)
    except Exception as exc:
        return _err(exc)


class MechanicsRefreshInput(BaseModel):
    timeout_seconds: int = Field(default=120, description="Abort the global refresh after this many seconds", ge=10, le=600)


@mcp.tool(
    name="vgc_refresh_battle_mechanics",
    annotations={"title": "Refresh Global Battle Mechanics", "readOnlyHint": False, "destructiveHint": False,
                 "idempotentHint": False, "openWorldHint": True},
)
async def vgc_refresh_battle_mechanics(params: MechanicsRefreshInput, ctx: Context) -> str:
    """Refresh the single global move/ability mechanics catalog.

    This intentionally has no regulation ID: ability behavior is shared across
    regulations. Regulation-specific legality and balance remain in their JSON.
    """
    try:
        if not MECHANICS_SCRAPER.exists():
            return _error_response("internal_error", f"mechanics scraper not found at {MECHANICS_SCRAPER}.")
        output = ROOT / "data" / "battle_mechanics" / "pokemon_showdown.json"
        before = output.stat().st_mtime_ns if output.exists() else None
        argv = [sys.executable, str(MECHANICS_SCRAPER)]
        await ctx.log_info(f"running: {' '.join(argv[1:])}")
        await ctx.report_progress(0.1, "global mechanics refresh started")

        def _run() -> subprocess.CompletedProcess:
            return subprocess.run(argv, cwd=str(ROOT), capture_output=True, text=True,
                                  timeout=params.timeout_seconds)

        try:
            proc = await asyncio.to_thread(_run)
        except subprocess.TimeoutExpired:
            return json.dumps({"command": "battle_mechanics", "ok": False, "exit_code": None,
                               "hint": f"Timed out after {params.timeout_seconds}s."}, indent=2)
        await ctx.report_progress(1.0, "finished")
        changed = output.exists() and output.stat().st_mtime_ns != before
        _ENGINES.clear()
        return _json({"command": "battle_mechanics", "exit_code": proc.returncode,
                     "ok": proc.returncode == 0,
                     "stdout_tail": proc.stdout[-2000:], "stderr_tail": proc.stderr[-2000:],
                     "changed_files": [{"path": str(output.relative_to(ROOT)), "bytes": output.stat().st_size}]
                     if changed else []})
    except Exception as exc:
        return _err(exc)


# ------------------------------------------------------------- damage reconciliation
class ReconcileHitInput(RegulationInput):
    known: MonSpec = Field(..., description="The side whose set is known (yours). For a Mega give the Mega name and its stone as item.")
    known_role: str = Field(..., pattern="^(attacker|defender)$", description="Whether the known side attacked or defended")
    rival: str = Field(..., min_length=1, description="Rival species (roster name); its Stat Points/nature/item are deduced")
    move: str = Field(..., min_length=1)
    hp_before: int = Field(..., ge=0, description="Target HP before the hit: exact if the target is the known side, otherwise the rival's percentage (0-100)")
    hp_after: int = Field(..., ge=0, description="Target HP after the hit (same unit); 0 means it fainted (lower bound only)")
    known_max_hp: Optional[int] = Field(default=None, ge=1, description="Known side's max HP; required when the known side is the target")
    weather: Optional[str] = Field(default=None, description="rain, primordialsea, sun, sand or snow")
    terrain: Optional[str] = Field(default=None, description="electric, grassy, misty or psychic")
    screen: bool = Field(default=False, description="Reflect/Light Screen/Aurora Veil protect the target")
    attacker_boosts: dict[str, int] = Field(default_factory=dict, description="Attacker stages by stat, e.g. {'spa': 1}")
    defender_boosts: dict[str, int] = Field(default_factory=dict, description="Defender stages by stat")
    spread: bool = Field(default=False, description="The move hit more than one target")
    critical: bool = False
    helping_hand: bool = False
    hit_count: int = Field(default=1, ge=1, le=10)
    rival_item: Optional[str] = Field(default=None, description="Rival item if revealed")
    rival_ability: Optional[str] = Field(default=None, description="Rival ability if revealed")
    named_sets: list[dict[str, Any]] = Field(default_factory=list, description="Concrete rival sets to classify against: {name, nature, stat_points, item, ability}")
    rounding: str = Field(default="any", description="Rival % reading method: 'any' (no assumption) or 'showdown' (ceil)")


@mcp.tool(
    name="vgc_reconcile_hit",
    annotations={"title": "Reconcile Observed Hit", "readOnlyHint": True, "destructiveHint": False,
                 "idempotentHint": True, "openWorldHint": False},
)
async def vgc_reconcile_hit(params: ReconcileHitInput) -> str:
    """Classify one declared hit against the engine and deduce the compatible rival spreads.

    Status is within/below/above/lower_bound_only/engine_gap against ALL legal rival spreads
    (66 SP, 32 per stat, any nature); `hypotheses` classifies the given named sets; `rival_spreads`
    summarises the compatible SP ranges, volume index (HP x defence) and nearest known sets.
    Read-only: no files are written.
    """
    try:
        if params.rounding not in ROUNDING_METHODS:
            return _err(ValueError(f"rounding must be one of {list(ROUNDING_METHODS)}"))
        eng = _engine(params.regulation_id)
        known_name = _resolve(eng, params.known.name)
        base = eng.base_form_for_mega(known_name) or known_name
        if params.known_role == "defender" and not params.known_max_hp:
            return _err(StateRequired("known_max_hp is required when the known side is the target"))
        rival = _resolve(eng, params.rival)
        hit = declared_hit(
            known_species=known_name, known_base=base, known_mega=known_name.startswith("Mega "),
            rival_species=rival, known_role=params.known_role, move=params.move,
            hp_before=params.hp_before, hp_after=params.hp_after, known_max_hp=params.known_max_hp,
            weather=params.weather, terrain=params.terrain, screen=params.screen,
            attacker_boosts=params.attacker_boosts, defender_boosts=params.defender_boosts,
            spread=params.spread, critical=params.critical, helping_hand=params.helping_hand,
            hit_count=params.hit_count, rival_item=params.rival_item, rival_ability=params.rival_ability)
        mega = known_name.startswith("Mega ")   # the Mega form brings its own Ability
        own = OwnSet(base, params.known.item, None if mega else params.known.ability, params.known.nature,
                     params.known.stat_points, mega)
        obs = MatchObservation("declared", "p1", [hit], [], {})
        result = reconcile_match(eng, obs, {base: own}, method=params.rounding,
                                 named={rival: params.named_sets} if params.named_sets else None)
        record = result["hits"][0]
        hidden = {"attacker_item", "defender_item", "attacker_ability", "defender_ability"}
        return _json({"hit": {k: v for k, v in record.items() if k not in hidden},
                      "rival_spreads": result["species"]})
    except Exception as exc:
        return _err(exc)


class DamageAuditInput(RegulationInput):
    species: Optional[str] = Field(default=None, description="Rival species (engine name) to filter by, e.g. 'Mega Raichu Y'")
    match: Optional[str] = Field(default=None, description="Substring of a match ID to filter by")


@mcp.tool(
    name="vgc_damage_audit",
    annotations={"title": "Read Damage Audit", "readOnlyHint": True, "destructiveHint": False,
                 "idempotentHint": True, "openWorldHint": False},
)
async def vgc_damage_audit(params: DamageAuditInput) -> str:
    """Summarise <folder>/replays/DAMAGE_AUDIT.json (not regenerated; run tools/damage_audit.py).

    Returns totals, the per-species deduced spreads / volume index, and the out-of-range hits
    (above/below) for the requested species or match.
    """
    try:
        from vgc_engine.replay_profiles import load_profile
        regulation = params.regulation_id.upper()
        path = ROOT / load_profile(regulation)["folder"] / "replays" / "DAMAGE_AUDIT.json"
        if not path.exists():
            return _error_response("internal_error", f"{path.relative_to(ROOT)} does not exist; run "
                                   f"`python -X utf8 tools/damage_audit.py --regulation {regulation}`.")
        audit = json.loads(path.read_text(encoding="utf-8"))
        matches = [m for m in audit["matches"] if not params.match or params.match in m["id"]]
        summary = {key: value for key, value in audit["species_summary"].items()
                   if not params.species or key.split("|")[0] == params.species}
        outliers = [{"match": m["id"], "turn": h["turn"], "move": h["move"], "actor": h["actor"]["species"],
                     "target": h["target"]["species"], "status": h["status"], "diff_pp": h.get("diff_pp"),
                     "own_set_uncertain": h.get("own_set_uncertain"), "roll_member": h.get("roll_member"),
                     "possible_causes": [c["cause"] for c in h.get("possible_causes", []) if c.get("would_explain")]}
                    for m in matches for h in m["hits"] if h["status"] in {"above", "below"}
                    and (not params.species or params.species in {h["actor"]["species"], h["target"]["species"]})]
        return _json({"generated_at": audit["generated_at"], "params": audit["params"],
                      "totals": audit["totals"], "matches_considered": len(matches),
                      "species_summary": summary, "out_of_range_hits": outliers,
                      "roll_member": {"decided": sum(h.get("roll_member") is not None for m in matches for h in m["hits"]),
                                      "member": sum(h.get("roll_member") is True for m in matches for h in m["hits"])}})
    except Exception as exc:
        return _err(exc)


if __name__ == "__main__":
    mcp.run()
