#!/usr/bin/env python3
"""Compute auditable evidence for a regulation-specific competitive team report.

The JSON contains observations and engine calculations. Strategic prose belongs
to the vgc-team-report skill and the marked block in the team's Markdown file.
"""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import replace
from datetime import date
import json
import math
from pathlib import Path
import re
import sys
from typing import Any

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.replay_stats import load_profile
from tools.scrape_vgcpaste_teams import _stat_points
from vgc_engine.battle import BattleEngine, TYPES
from vgc_engine.analysis.calc import _after_charge, _calculation, _field_for
from vgc_engine.analysis.team import (
    _base, _mon, _final_stats, team_stats, _dominant, select_threats,
    _threat_mon, type_matrix, damage_matrix, speed_matrix,
    _single_stat_requirement, spread_derivation,
)
from vgc_engine.builds import STAT_POINT_BUDGET, STAT_POINT_CAP, nature_modifiers
from vgc_engine.context import BattleContext
from vgc_engine.mechanics import mechanic_id
from vgc_engine.speed import effective_speed
from vgc_engine.team_rules import TeamSlot, validate_team


ROOT = Path(__file__).resolve().parents[1]
VERSION = "1.1"
STATS = ("hp", "atk", "def", "spa", "spd", "spe")
START = re.compile(r"<!-- team-report:start v=[^>]+ -->")
END = "<!-- team-report:end -->"
FENCE = re.compile(r"(?ms)^```[^\n]*\n(?P<body>.*?)^```\s*$")
HEADINGS = ("Resumen", "Construcción del equipo", "Las piezas", "Sinergias",
            "Interacciones de habilidades y de campo", "Velocidad",
            "Enfrentamientos por arquetipo", "Planes de partida",
            "Mega principal y secundaria", "Récord", "Riesgos y huecos",
            "Qué cambiaría el informe", "Fuentes y supuestos")


def extract_paste(document: str) -> str:
    for match in FENCE.finditer(document):
        if "Ability:" in match["body"] and "EVs:" in match["body"]:
            return match["body"]
    raise ValueError("No hay bloque de paste Showdown con Ability y EVs en el equipo")


def parse_paste(document: str, engine: BattleEngine) -> tuple[list[dict], list[TeamSlot], list[str]]:
    """Parse the local text paste; reuse the existing Stat Point parser."""
    try:
        paste = extract_paste(document)
    except ValueError as error:
        return [], [], [str(error)]
    sets: list[dict] = []
    slots: list[TeamSlot] = []
    errors: list[str] = []
    for block in re.split(r"\n\s*\n", paste.strip()):
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if not lines:
            continue
        # "Species @ Item", or just "Species" when the set holds no item (Showdown export).
        header = re.match(r"(.+?)(?:\s+@\s+(.+))?$", lines[0])
        if not header or ":" in lines[0] or lines[0].startswith("-"):
            errors.append(f"Cabecera de set inválida: {lines[0]}")
            continue
        raw_name = re.sub(r"\s+\([MF]\)$", "", header[1]).strip()
        fields = {key.strip().casefold(): value.strip() for line in lines[1:]
                  if ":" in line and not line.startswith("-")
                  for key, value in [line.split(":", 1)]}
        nature = next((line.removesuffix(" Nature") for line in lines if line.endswith(" Nature")), None)
        moves = [line[2:].strip() for line in lines if line.startswith("- ")]
        points = _stat_points(fields.get("evs", ""))
        try:
            name = engine.resolve_species(raw_name)
        except ValueError as error:
            errors.append(str(error))
            name = raw_name
        item = header[2].strip() if header[2] else None
        item_record = engine.items.get(mechanic_id(item), {})
        mega = item_record.get("category") == "Mega Stone"
        slot = TeamSlot(name, item=item, ability=fields.get("ability"), moves=tuple(moves),
                        stat_points=points, nature=nature, tera_type=fields.get("tera type"), mega=mega)
        slots.append(slot)
        sets.append({"source_name": raw_name, "species": name, "item": item,
                     "ability": slot.ability, "nature": nature, "stat_points": points,
                     "moves": moves, "tera_type": slot.tera_type, "mega_stone": mega})
    if not slots:
        errors.append("El paste no contiene sets")
    errors.extend(validate_team(engine, slots))
    return sets, slots, errors














def _external_teams(engine: BattleEngine, meta_dir: Path) -> list[dict]:
    teams = []
    for path in sorted(meta_dir.glob("*.json")):
        if path.name in {"META.json", "vgcpaste-teams.json"}:
            continue  # Repository teams are sets evidence, not event results.
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        groups = document.get("events", []) if "events" in document else [document]
        for group in groups:
            for team in group.get("teams", []):
                members = team.get("members") or []
                names = team.get("pokemon") or team.get("team_pokemon") or [
                    member.get("pokemon") for member in members]
                if not names:
                    continue
                details = team.get("paste_details") or {}
                sets = details.get("teams", []) if isinstance(details, dict) else []
                sets = sets or members
                teams.append({"species": sorted({_base(engine, name) for name in names}),
                              "sets": sets, "source": path.name,
                              "event": group.get("event") or team.get("section"),
                              "player": team.get("player") or team.get("result_and_player"),
                              "url": team.get("team_sheet_url") or team.get("paste_url")
                              or team.get("source_url")})
    return teams


def archetypes(engine: BattleEngine, meta: dict, stats: dict, meta_dir: Path) -> list[dict]:
    external = _external_teams(engine, meta_dir)
    matches = stats.get("matches", [])
    result = []
    seen = set()
    for kind in ("trios", "pairs"):
        for row in meta.get("metrics", {}).get("results", {}).get(kind, []):
            if float(row.get("lift", 0)) <= 1:
                continue
            core = tuple(sorted(_base(engine, name) for name in row["species"]))
            if core in seen:
                continue
            seen.add(core)
            examples = [team for team in external if set(core) <= set(team["species"])][:2]
            ladder_n = sum(set(core) <= {_base(engine, name) for name in match.get("opp_team", ())}
                           for match in matches)
            result.append({"name": " + ".join(core), "kind": kind, "core": list(core),
                           "lift": row["lift"], "meta_n": row["teams"],
                           "meta_pct": round(100 * row["teams"] / max(1, meta["metrics"]["results"]["teams"]), 2),
                           "ladder_n": ladder_n,
                           "ladder_pct": round(100 * ladder_n / max(1, len(matches)), 2),
                           "examples": [{k: team[k] for k in ("species", "source", "event", "player", "url")}
                                        for team in examples]})
    field_rules = (("rain", "weather", "rain"), ("sun", "weather", "sun"),
                   ("sand", "weather", "sand"), ("snow", "weather", "snow"),
                   ("Psychic Surge", "terrain", "psychic"), ("Grassy Surge", "terrain", "grassy"),
                   ("Electric Surge", "terrain", "electric"),
                   ("Trick Room", "move", "Trick Room"), ("Tailwind", "move", "Tailwind"))
    for name, kind, value in field_rules:
        def has_field(team: dict) -> bool:
            for data in team["sets"]:
                ability = data.get("ability", "")
                moves = data.get("moves", [])
                if kind == "move" and value in moves:
                    return True
                if kind == "weather" and (engine.mechanics.resolve_entry_weather(ability, None) or {}).get("weather") == value:
                    return True
                if kind == "terrain" and (engine.mechanics.resolve_entry_terrain(ability, None) or {}).get("terrain") == value:
                    return True
            return False
        examples = [team for team in external if has_field(team)]
        if not examples:
            continue
        result.append({"name": name, "kind": "field", "core": [], "lift": None,
                       "meta_n": len(examples), "meta_pct": round(100 * len(examples) / max(1, len(external)), 2),
                       "ladder_n": None, "ladder_pct": None,
                       "examples": [{k: team[k] for k in ("species", "source", "event", "player", "url")}
                                    for team in examples[:2]],
                       "evidence": "only source teams with revealed sets; composition-only teams excluded"})
    result.sort(key=lambda row: (-row["meta_pct"], row["name"]))
    return result






def team_record(engine: BattleEngine, sets: list[dict], stats: dict, threats: list[dict]) -> dict:
    signature = sorted(_base(engine, entry["species"]) for entry in sets)
    selected = [match for match in stats.get("matches", [])
                if sorted(_base(engine, name) for name in match.get("my_team", ())) == signature]
    def record(matches):
        wins = sum(bool(match["win"]) for match in matches)
        return {"n": len(matches), "w": wins, "l": len(matches) - wins,
                "mark": "dato" if len(matches) < 3 else "tendencia" if len(matches) < 10 else "muestra"}
    leads = {}
    megas = {}
    for match in selected:
        lead = " + ".join(match.get("my_lead") or match.get("my_entered", [])[:2])
        mega = match.get("my_transformation") or "ninguna"
        leads.setdefault(lead, []).append(match)
        megas.setdefault(mega, []).append(match)
    by_threat = {threat["species"]: record([match for match in selected
                  if threat["species"] in {_base(engine, name) for name in match.get("opp_team", ())}])
                 for threat in threats}
    table = [{key: match.get(key) for key in ("date", "opponent", "opp_team", "my_transformation",
                                               "opp_transformation", "win", "turns", "forfeited_by", "file", "id")}
             for match in selected]
    longest_wins = sorted((match for match in selected if match["win"]),
                          key=lambda match: (-match.get("turns", 0), match.get("date", "")))[:3]
    # Replay metrics lack total damage received; use longest losses and label the proxy.
    longest_losses = sorted((match for match in selected if not match["win"]),
                            key=lambda match: (-match.get("turns", 0), match.get("date", "")))[:3]
    return {"composition": signature, "total": record(selected),
            "by_lead": {key: record(value) for key, value in leads.items()},
            "by_mega": {key: record(value) for key, value in megas.items()},
            "by_threat": by_threat, "matches": table,
            "key_matches": {"longest_wins": [match["file"] for match in longest_wins],
                            "longest_losses": [match["file"] for match in longest_losses],
                            "loss_selection_limit": "STATS.json has no received-damage aggregate; longest losses are a proxy"}}










def interactions(engine: BattleEngine, sets: list[dict], threats: list[dict],
                 meta: dict, stats: dict, meta_dir: Path) -> list[dict]:
    result = []
    external = _external_teams(engine, meta_dir)
    matches = stats.get("matches", [])
    own_abilities = {entry["ability"] for entry in sets}
    own_moves = {move for entry in sets for move in entry["moves"]}
    threat_map = {row["species"]: row for row in threats}
    def frequency(names: set[str]) -> dict:
        meta_n = sum(bool(names & set(team["species"])) for team in external)
        ladder_n = sum(bool(names & {_base(engine, name) for name in match.get("opp_team", ())})
                       for match in matches)
        return {"meta_n": meta_n, "meta_total": len(external),
                "meta_pct": round(100 * meta_n / max(1, len(external)), 2),
                "ladder_n": ladder_n, "ladder_total": len(matches),
                "ladder_pct": round(100 * ladder_n / max(1, len(matches)), 2)}
    def emit(code: str, message: str, names: set[str] = frozenset(), *, source: str = "motor + catálogos"):
        result.append({"code": code, "explanation": message, "species": sorted(names),
                       "source": source, "frequency": frequency(names) if names else None,
                       "frequency_basis": "team contains species; ability/item may be assumed" if names else None})
    reactions = {"Defiant", "Competitive", "Mirror Armor", "Guard Dog", "Inner Focus",
                 "Own Tempo", "Oblivious", "Scrappy"}
    reaction_names = {name for name, row in threat_map.items()
                      if (row.get("dominant_set") or {}).get("ability") in reactions
                      or reactions & set((row.get("ladder_seen") or {}).get("abilities", {}))}
    if "Intimidate" in own_abilities and reaction_names:
        emit("intimidate_reaction", "Intimidate propio activa o no baja a estas habilidades; revisar entrada antes del lead.",
             reaction_names, source="engine_rules.json + META.json / STATS.json")
    drop_moves = own_moves & {"Icy Wind", "Mystical Fire", "Snarl", "Electroweb", "Parting Shot", "Struggle Bug"}
    reactive_names = {name for name in reaction_names if
                      (threat_map[name].get("dominant_set") or {}).get("ability") in {"Defiant", "Competitive"}
                      or {"Defiant", "Competitive"} & set((threat_map[name].get("ladder_seen") or {}).get("abilities", {}))}
    if drop_moves and reactive_names:
        emit("stat_drop_reaction", f"{', '.join(sorted(drop_moves))} pueden activar Defiant o Competitive rivales.",
             reactive_names, source="engine_rules.json + sets dominantes asumidos / habilidades reveladas")
    own_weather = {rule["weather"] for entry in sets
                   if (rule := engine.mechanics.resolve_entry_weather(entry["ability"], entry["item"]))}
    own_terrain = {rule["terrain"] for entry in sets
                   if (rule := engine.mechanics.resolve_entry_terrain(entry["ability"], entry["item"]))}
    for kind, own_values, resolver in (("weather", own_weather, engine.mechanics.resolve_entry_weather),
                                       ("terrain", own_terrain, engine.mechanics.resolve_entry_terrain)):
        if len(own_values) > 1:
            emit(f"own_{kind}_conflict", f"Entradas propias reemplazan {kind}: {', '.join(sorted(own_values))}.")
        opposing = {name for name, row in threat_map.items()
                    if (rule := resolver((row.get("dominant_set") or {}).get("ability"),
                                         (row.get("dominant_set") or {}).get("item")))
                    and rule[kind] not in own_values}
        if own_values and opposing:
            emit(f"opponent_{kind}_replacement", f"Estas amenazas pueden reemplazar el {kind} propio al entrar.",
                 opposing, source="habilidad dominante asumida de META.json")
    if "psychic" in own_terrain:
        seed_names = {name for name, row in threat_map.items() if
                      (row.get("dominant_set") or {}).get("item") == "Psychic Seed" or
                      "Psychic Seed" in (row.get("ladder_seen") or {}).get("items", {})}
        if seed_names:
            emit("terrain_seed", "Psychic Terrain propio consume Psychic Seed rival; con Unburden duplica Velocidad.",
                 seed_names, source="engine_rules.json + STATS.json opponent_sets / META.json")
            result[-1]["revealed_seed_uses_in_ladder_window"] = {
                name: (threat_map[name].get("ladder_seen") or {}).get("items", {}).get("Psychic Seed", 0)
                for name in seed_names}
        priority = {move for move in own_moves
                    if int(engine.mechanics.move(move).get("priority", 0)) > 0
                    and engine.mechanics.move(move).get("target") not in {"self", "adjacentAlly", "allySide"}}
        if priority:
            grounded = {name for name in threat_map if engine.mechanics.is_grounded(_threat_mon(engine, threat_map[name]))}
            emit("terrain_priority", f"Psychic Terrain propio bloquea {', '.join(sorted(priority))} contra objetivos en tierra.",
                 grounded, source="engine_rules.json + catálogo de movimientos")
    if own_moves & {"Follow Me", "Rage Powder"}:
        area = {name for name, row in threat_map.items() if any(
            engine.mechanics.move(move).get("target") in {"allAdjacentFoes", "allAdjacent"}
            for move in (row.get("dominant_set") or {}).get("moves", [])
            if engine.mechanics.move(move))}
        if area:
            emit("redirection_area", "Follow Me y Rage Powder no redirigen ataques en área.", area,
                 source="catálogo de movimientos + set dominante asumido")
        if "Rage Powder" in own_moves:
            grass = {name for name, row in threat_map.items() if "Grass" in _threat_mon(engine, row).types}
            emit("rage_powder_grass", "Rage Powder no atrae atacantes tipo Planta.", grass)
    if "Trace" in own_abilities and any(entry["mega_stone"] for entry in sets if entry["ability"] == "Trace"):
        emit("trace_pre_mega", "Trace puede copiar una habilidad de entrada antes de Mega Evolucionar; comprobar orden en el log.")
    weather_dependent = own_moves & {"Weather Ball", "Electro Shot", "Hurricane", "Thunder", "Solar Beam", "Solar Blade"}
    if weather_dependent:
        emit("weather_dependent_moves", f"{', '.join(sorted(weather_dependent))} cambian precisión, tipo, potencia o carga según clima; declarar el clima de cada cálculo.")
    if "rain" in own_weather and any("Fire" in _mon(engine, entry).types for entry in sets):
        emit("own_rain_fire_conflict", "La lluvia propia reduce daño de Fuego; afecta a compañeros de ese tipo.")
    speed_abilities = {"Swift Swim", "Chlorophyll", "Sand Rush", "Slush Rush"}
    if own_abilities & speed_abilities:
        setters = {name for name, row in threat_map.items() if
                   engine.mechanics.resolve_entry_weather((row.get("dominant_set") or {}).get("ability"), None)}
        if setters:
            emit("weather_speed_replacement", "Una entrada rival puede anular la mejora de Velocidad por clima.", setters)
    if "Imprison" in {move for row in threat_map.values() for move in (row.get("dominant_set") or {}).get("moves", [])}:
        names = {name for name in threat_map if "Indeedee" in name}
        shared = own_moves & {move for name in names for move in (threat_map[name].get("dominant_set") or {}).get("moves", [])}
        if shared:
            emit("imprison_overlap", f"Imprison rival puede bloquear movimientos compartidos: {', '.join(sorted(shared))}.",
                 names, source="META.json dominant_sets; set rival asumido")
    own_area = {move for move in own_moves if engine.mechanics.move(move).get("target") == "allAdjacent"}
    if own_area:
        immune_allies = {entry["species"] for entry in sets
                         if engine.type_effectiveness("Ground", _mon(engine, entry).name,
                                                      _mon(engine, entry).ability) == 0}
        emit("friendly_area", f"{', '.join(sorted(own_area))} golpea aliados; inmunes a Tierra: {', '.join(sorted(immune_allies)) or 'ninguno'}.")
    if sum(entry["mega_stone"] for entry in sets) > 1:
        emit("two_mega_stones", "Hay dos piedras Mega, pero solo una Mega Evolución puede usarse por combate.",
             source="regulación + validate_team")
    return result


def alternatives(engine: BattleEngine, sets: list[dict], threats: list[dict], damage: dict) -> dict:
    """Rank legal candidate changes on unresolved-threat coverage, never on prose."""
    output = {}
    for entry in sets:
        name = entry["species"]
        mon = _mon(engine, entry)
        unresolved = [row for row in threats if
                      (cell := damage["own_to_threat"][name][row["species"]]["best"]) is None
                      or cell["pct_high"] < 100]
        baseline = {row["species"]: damage["own_to_threat"][name][row["species"]]["best"]
                    for row in unresolved}
        legal = engine.legal_moves(mon.name)
        candidates = []
        # Evaluate the two strongest moves per type/category; every candidate comes from legal_moves.
        by_kind: dict[tuple[str, str], list[tuple[str, dict]]] = {}
        for move, data in legal.items():
            if move in entry["moves"] or data.get("category") == "Other":
                continue
            description = engine.mechanics.explain_move(move).casefold()
            if re.search(r"two turns|recharge|following turn|becomes typeless|charges|user faints", description):
                continue  # The stateless damage score cannot price delayed or costly execution.
            by_kind.setdefault((data["type"], data["category"]), []).append((move, data))
        move_pool = [pair[0] for group in by_kind.values()
                     for pair in sorted(group, key=lambda pair: -int(pair[1].get("power", 0)))[:2]]
        for move in move_pool:
            calculations = {}
            for row in threats:
                enemy = _threat_mon(engine, row)
                context = _field_for(engine, mon, enemy, None)
                calculations[row["species"]] = _calculation(engine, mon, enemy, move,
                                                              context=context, prefix="ALT")
            for removed in entry["moves"]:
                wins, losses = [], []
                for row in threats:
                    species = row["species"]
                    cell = damage["own_to_threat"][name][species]
                    old = cell["best"]
                    fallback = cell["runner_up"] if old and old["move"] == removed else old
                    calc = calculations[species]
                    new = max((value for value in (fallback, calc)
                               if value and "pct_low" in value),
                              key=lambda value: value["pct_low"], default=None)
                    before = old["pct_low"] if old else 0
                    after = new["pct_low"] if new else 0
                    if after > before:
                        wins.append({"species": species, "calculation": new, "old_pct_low": before})
                    elif after < before:
                        losses.append({"species": species, "old_pct_low": before,
                                       "new_pct_low": after, "calculation": new})
                if wins:
                    candidates.append({"kind": "move", "candidate": move, "replaces": removed,
                                       "gains": wins, "losses": losses,
                                       "weighted_gain": round(sum(row["score_pct"] for row in threats
                                                                  if row["species"] in {gain["species"] for gain in wins})
                                                              - sum(row["score_pct"] for row in threats
                                                                    if row["species"] in {loss["species"] for loss in losses}), 2)})
        if not entry["mega_stone"]:
            used_items = {value["item"] for value in sets if value is not entry}
            for item in ("Life Orb", "Expert Belt", "Choice Specs"):
                if item == entry["item"] or item in used_items or mechanic_id(item) not in engine.items:
                    continue
                trial = replace(mon, item=item)
                wins = []
                for row in unresolved:
                    enemy = _threat_mon(engine, row)
                    calc = _calculation(engine, trial, enemy,
                                        (baseline[row["species"]] or {}).get("move", ""),
                                        context=_field_for(engine, trial, enemy, None), prefix="ALT")
                    old = baseline[row["species"]]
                    if calc and "pct_low" in calc and old and calc["pct_low"] > old["pct_low"]:
                        wins.append({"species": row["species"], "calculation": calc,
                                     "old_pct_low": old["pct_low"]})
                if wins:
                    item_losses = ([{"effect": "Focus Sash", "reason": "Se pierde la supervivencia a PS completos"}]
                                   if entry["item"] == "Focus Sash" else
                                   [{"effect": entry["item"], "reason": "Efecto defensivo/de campo no comparado"}])
                    candidates.append({"kind": "item", "candidate": item,
                                       "replaces": entry["item"], "gains": wins, "losses": item_losses,
                                       "weighted_gain": round(sum(next(t["score_pct"] for t in threats
                                                                        if t["species"] == gain["species"])
                                                                  for gain in wins), 2)})
            for ability in engine.pokemon[name]["abilities"]:
                if ability == mon.ability:
                    continue
                trial = replace(mon, ability=ability)
                wins = []
                for row in unresolved:
                    enemy = _threat_mon(engine, row)
                    old = baseline[row["species"]]
                    if old is None:
                        continue
                    calc = _calculation(engine, trial, enemy, old["move"],
                                        context=_field_for(engine, trial, enemy, None), prefix="ALT")
                    if calc and "pct_low" in calc and calc["pct_low"] > old["pct_low"]:
                        wins.append({"species": row["species"], "calculation": calc,
                                     "old_pct_low": old["pct_low"]})
                if wins:
                    candidates.append({"kind": "ability", "candidate": ability,
                                       "replaces": entry["ability"], "gains": wins,
                                       "losses": [{"effect": entry["ability"],
                                                   "reason": "Efecto de entrada o utilidad no comparado"}],
                                       "weighted_gain": round(sum(next(t["score_pct"] for t in threats
                                                                        if t["species"] == gain["species"])
                                                                  for gain in wins), 2)})
        candidates.sort(key=lambda row: (-row["weighted_gain"], row["kind"], row["candidate"]))
        output[name] = {"candidates": candidates[:3],
                        "scope": "up to two strongest legal moves per type/category; item/ability effects only where modeled",
                        "unresolved_threats": [row["species"] for row in unresolved]}
    return output


def build_report(engine: BattleEngine, profile: dict, team_path: Path, *,
                 threat_count: int = 20, threat_source: str = "both",
                 ladder_window: int = 76, meta: dict | None = None,
                 stats: dict | None = None) -> dict:
    document = team_path.read_text(encoding="utf-8")
    sets, slots, errors = parse_paste(document, engine)
    result: dict[str, Any] = {"schema_version": 1, "script_version": VERSION,
                              "regulation_id": profile["regulation_id"],
                              "team": {"file": str(team_path), "sets": sets, "validation_errors": errors}}
    if errors:
        return result
    meta_path = ROOT / profile["meta_dir"] / "META.json"
    stats_path = ROOT / profile["folder"] / "replays" / "STATS.json"
    meta_missing = meta is None and not meta_path.exists()   # new regulation: no external meta scraped yet
    meta = meta if meta is not None else {} if meta_missing else json.loads(meta_path.read_text(encoding="utf-8"))
    stats = stats if stats is not None else json.loads(stats_path.read_text(encoding="utf-8"))
    threats = select_threats(engine, meta, stats, threat_count, threat_source, ladder_window)
    result["sources"] = {"meta": str(meta_path), "meta_generated_at": meta.get("generated_at"),
                         "stats": str(stats_path), "stats_generated_at": stats.get("generated_at"),
                         "team": str(team_path), "threat_source": threat_source,
                         "ladder_window": ladder_window}
    result["stats"] = team_stats(engine, sets)
    result["threats"] = threats
    result["archetypes"] = archetypes(engine, meta, stats, ROOT / profile["meta_dir"])
    result["type_matrix"] = type_matrix(engine, sets, threats)
    damage, gaps = damage_matrix(engine, sets, threats)
    result["damage_matrix"] = damage
    result["speed_matrix"] = speed_matrix(engine, sets, threats)
    result["spread_derivation"] = spread_derivation(engine, sets, threats, damage, result["speed_matrix"])
    result["interactions"] = interactions(engine, sets, threats, meta, stats, ROOT / profile["meta_dir"])
    result["alternatives"] = alternatives(engine, sets, threats, damage)
    result["record"] = team_record(engine, sets, stats, threats)
    result["engine_gaps"] = gaps
    rain_available = any((engine.mechanics.resolve_entry_weather(entry["ability"], entry["item"]) or {}).get("weather") == "rain"
                         for entry in sets)
    result["warnings"] = (["Electro Shot sin lluvia en el equipo: necesita un turno de carga (o Power Herb)."]
                          if not rain_available and any("Electro Shot" in entry["moves"] for entry in sets) else [])
    if meta_missing:
        result["warnings"].append(f"Sin META.json ({meta_path}): amenazas y arquetipos solo salen del ladder propio; "
                                  f"genera el meta con tools/meta_stats.py --regulation {profile['regulation_id']}.")
    result["limitations"] = [
        "Los sets dominantes rivales son supuestos de META.json; las revelaciones de ladder no prueban el reparto completo.",
        "La matriz de daño es estática; no predice Protect, redirección rival, precisión ni secuencias completas de turnos.",
        "La selección de partidas clave por daño recibido no es posible: STATS.json no agrega ese daño.",
        "Los umbrales se buscan variando un stat cada vez y las alternativas se reevalúan con el motor.",
    ]
    return result


def replace_report_block(original: str, body: str, *, today: date | None = None) -> str:
    """Insert/replace a single marked block without rewriting any outside bytes."""
    marker = f"<!-- team-report:start v={VERSION} fecha={(today or date.today()).isoformat()} -->"
    block = f"{marker}\n{body.strip()}\n{END}"
    starts = list(START.finditer(original))
    ends = [match.start() for match in re.finditer(re.escape(END), original)]
    if starts or ends:
        if len(starts) != 1 or len(ends) != 1 or ends[0] < starts[0].end():
            raise ValueError("Marcadores team-report incompletos o duplicados")
        return original[:starts[0].start()] + block + original[ends[0] + len(END):]
    paste = next((match for match in FENCE.finditer(original)
                  if "Ability:" in match["body"] and "EVs:" in match["body"]), None)
    if paste is None:
        raise ValueError("No se encontró el paste antes de insertar el informe")
    review = re.search(r"(?m)^## Revisión\b", original[paste.end():])
    offset = paste.end() + review.start() if review else len(original)
    leading = "\n" if offset and not original[:offset].endswith("\n\n") else ""
    trailing = "\n\n" if offset < len(original) else "\n"
    return original[:offset] + leading + block + trailing + original[offset:]


def _report_body(document: str) -> str | None:
    starts = list(START.finditer(document))
    ends = [match.start() for match in re.finditer(re.escape(END), document)]
    if len(starts) != 1 or len(ends) != 1 or ends[0] < starts[0].end():
        return None
    return document[starts[0].end():ends[0]]


def check_report(document: str, evidence: dict) -> list[str]:
    body = _report_body(document)
    if body is None:
        return ["Falta un único bloque team-report entre marcadores válidos"]
    errors = []
    sections = re.findall(r"(?m)^## (.+?)\s*$", body)
    if sections != list(HEADINGS):
        errors.append("Faltan secciones o el orden de las 13 secciones es incorrecto")
    pieces = re.search(r"(?ms)^## Las piezas\s*$(.*?)(?=^## |\Z)", body)
    pieces_text = pieces[1] if pieces else ""
    calculations = []
    def walk_calculations(value):
        if isinstance(value, dict):
            if "low_hp" in value and "high_hp" in value:
                yield value
            else:
                for child in value.values():
                    yield from walk_calculations(child)
        elif isinstance(value, list):
            for child in value:
                yield from walk_calculations(child)

    valid_ranges = list(walk_calculations(evidence.get("damage_matrix", {})))
    valid_ranges.extend(walk_calculations(evidence.get("alternatives", {})))
    pattern = re.compile(r"(?P<low>\d+)\s*[-–]\s*(?P<high>\d+)\s*PS\s*"
                         r"\((?P<pct_low>\d+(?:[.,]\d+)?)\s*[-–]\s*"
                         r"(?P<pct_high>\d+(?:[.,]\d+)?)\s*%\)")
    for line in body.splitlines():
        matches = list(pattern.finditer(line))
        if " vs. " not in line and not matches:
            continue
        if not matches or " vs. " not in line:
            errors.append(f"Cálculo sin notación obligatoria: {line[:90]}")
            continue
        left, right = line.split(" vs. ", 1)
        for match in matches:
            low, high = int(match["low"]), int(match["high"])
            pct_low = float(match["pct_low"].replace(",", "."))
            pct_high = float(match["pct_high"].replace(",", "."))
            if not any(value["low_hp"] == low and value["high_hp"] == high
                       and abs(value["pct_low"] - pct_low) <= 1
                       and abs(value["pct_high"] - pct_high) <= 1
                       and value["attacker"] in left and value["move"] in left
                       and value["defender"] in right for value in valid_ranges):
                errors.append(f"Cifra o escenario de daño ausente del JSON: {line[:90]}")
        if "[asumido:" not in line.casefold():
            errors.append(f"Set rival sin marca «asumido»: {line[:90]}")
        calculations.append(line)
    for entry in evidence.get("team", {}).get("sets", []):
        name = entry["species"]
        subsection = re.search(rf"(?ms)^### {re.escape(name)}\b(.*?)(?=^### |\Z)", pieces_text)
        if not subsection:
            errors.append(f"Falta subsección de {name}")
            continue
        piece = subsection[1]
        if piece.count("|") < 8 or "umbral" not in piece.casefold():
            errors.append(f"Falta tabla de umbrales para {name}")
        if len(re.findall(r"(?m)^- Ofensivo:", piece)) < 2:
            errors.append(f"{name}: menos de 2 cálculos ofensivos")
        if len(re.findall(r"(?m)^- Defensivo:", piece)) < 2:
            errors.append(f"{name}: menos de 2 cálculos defensivos")
        if "alternativa descartada" not in piece.casefold():
            errors.append(f"{name}: falta alternativa descartada")
    matchup = re.search(r"(?ms)^## Enfrentamientos por arquetipo\s*$(.*?)(?=^## |\Z)", body)
    if matchup and sum(line.startswith("|") for line in matchup[1].splitlines()) < 10:
        errors.append("La tabla de enfrentamientos tiene menos de 8 arquetipos")
    plans = re.search(r"(?ms)^## Planes de partida\s*$(.*?)(?=^## |\Z)", body)
    if plans:
        plan_text = plans[1]
        if len(re.findall(r"(?m)^### Plan ", plan_text)) < 3:
            errors.append("Hay menos de 3 planes de partida")
        for fragment in re.split(r"(?m)^### Plan ", plan_text)[1:]:
            if not all(f"Turno {turno}" in fragment for turno in (1, 2, 3)):
                errors.append("Un plan carece de turnos 1-3")
    mega = re.search(r"(?ms)^## Mega principal y secundaria\s*$(.*?)(?=^## |\Z)", body)
    if mega and not all(word in mega[1].casefold() for word in ("principal", "secundaria", " vs. ")):
        errors.append("Falta regla de Mega principal/secundaria respaldada por cálculo")
    if evidence.get("record", {}).get("total", {}).get("n", 0) and "| Fecha |" not in body:
        errors.append("El equipo tiene partidas y falta la tabla de récord")
    if not calculations:
        errors.append("No hay cálculos auditables en el bloque")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--regulation", required=True)
    parser.add_argument("--team", type=Path, required=True)
    parser.add_argument("--threats", type=int, default=20)
    parser.add_argument("--threat-source", choices=("meta", "ladder", "both"), default="both")
    parser.add_argument("--ladder-window", type=int, default=76)
    parser.add_argument("--json", type=Path)
    parser.add_argument("--check", type=Path, help="Validate a marked team report against the generated JSON")
    args = parser.parse_args(argv)
    if args.threats < 1 or args.ladder_window < 1:
        parser.error("--threats y --ladder-window deben ser positivos")
    profile = load_profile(args.regulation)
    teams_dir = (ROOT / profile["teams_dir"]).resolve()
    if any(mark in str(args.team) for mark in "*?"):
        matches = list(teams_dir.glob(str(args.team)))
        if len(matches) != 1:
            parser.error(f"--team coincide con {len(matches)} archivos; señala uno")
        candidate = matches[0]
    else:
        candidate = args.team if args.team.exists() else teams_dir / args.team
    team_path = candidate.resolve()
    if not team_path.is_relative_to(teams_dir) or not team_path.is_file():
        parser.error(f"El equipo debe ser un .md existente dentro de {teams_dir}")
    if team_path.suffix.casefold() != ".md":
        parser.error("--team debe apuntar a un archivo .md")
    stats_path = ROOT / profile["folder"] / "replays" / "STATS.json"
    if not stats_path.exists():
        parser.exit(2, f"error: falta {stats_path}; genéralo con "
                       f"python -X utf8 tools/replay_stats.py --regulation {profile['regulation_id']} --player <nick>\n")
    evidence = build_report(BattleEngine.for_regulation(profile["regulation_id"]), profile, team_path,
                            threat_count=args.threats, threat_source=args.threat_source,
                            ladder_window=args.ladder_window)
    errors = evidence["team"]["validation_errors"]
    if errors:
        print(json.dumps({"team": evidence["team"]}, ensure_ascii=False, indent=2))
        return 2
    output = args.json or teams_dir / "reports" / f"{team_path.stem}.report.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{team_path.name}: {len(evidence['threats'])} amenazas, "
          f"{len(evidence['engine_gaps'])} huecos de cálculo → {output}")
    if args.check:
        check_path = team_path if str(args.check) == str(args.team) else args.check.resolve()
        if check_path != team_path:
            parser.error("--check debe señalar el mismo equipo que --team")
        issues = check_report(check_path.read_text(encoding="utf-8"), evidence)
        if issues:
            print("CHECK: FAIL")
            for issue in issues:
                print(f"- {issue}")
            return 1
        print("CHECK: PASS — 13 secciones, cálculos, supuestos y tablas verificados")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
