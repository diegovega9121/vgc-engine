#!/usr/bin/env python3
"""Conciliacion golpe a golpe de los replays con el motor (DAMAGE_AUDIT.json + DAMAGE_AUDIT.md).

Extrae cada golpe directo con el estado publico del instante, lo calcula con
BattleEngine.damage(), lo clasifica contra el rango y deduce los repartos rivales
compatibles. Metodo, redondeo y limites: docs/DAMAGE_AUDIT.md.

Uso:
    python -X utf8 tools/damage_audit.py --regulation REG_M_C [--player USUARIO]
        [--team "<equipo>.md"] [--species "Mega Raichu Y"] [--match <id>]
        [--rounding any|showdown] [--include-public]

Solo cuenta partidas del jugador; replays/json/ de terceros solo con --include-public
(sin lado propio no hay PS exactos: sus golpes salen como excluded/no_player_side).
Salida determinista salvo `generated_at`. Codigo != 0 solo si no hay ninguna partida.
"""
from __future__ import annotations

import argparse
import collections
import datetime
import json
import os
import re
import statistics
import sys
from dataclasses import dataclass
from pathlib import Path

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.replay_stats import PROFILES_DIR, discover, load_profile, read_log
from tools.team_report import parse_paste
from vgc_engine.battle import BattleEngine
from vgc_engine.damage_observation import extract_hits, find_my_side
from vgc_engine.mechanics import mechanic_id
from vgc_engine.damage_reconcile import EXACT_TOLERANCE_HP, ROUNDING_METHODS, OwnSet, reconcile_match

ROOT = Path(__file__).resolve().parents[1]
FREQUENT = ("Rillaboom", "Sneasler", "Incineroar", "Gholdengo", "Garchomp", "Raichu", "Charizard")
CREATED = re.compile(r"Creado:\s*(\d{4}-\d{2}-\d{2})")
STATUSES = ("within", "below", "above", "lower_bound_only", "excluded", "engine_gap")


def repo_path(path: str) -> str:
    p = Path(path)
    return str(p if p.is_absolute() else ROOT / p)


# ------------------------------------------------------------------------ equipos propios
@dataclass(frozen=True)
class TeamPaste:
    name: str
    created: str | None
    sets: dict[str, OwnSet]


def load_teams(paths: list[Path], engine: BattleEngine) -> list[TeamPaste]:
    teams = []
    for path in paths:
        document = path.read_text(encoding="utf-8")
        parsed, _, _ = parse_paste(document, engine)
        if not parsed:
            continue
        sets = {}
        for entry in parsed:
            species = engine.base_form_for_mega(entry["species"]) or entry["species"]
            sets[species] = OwnSet(species, entry["item"], entry["ability"], entry["nature"],
                                   entry["stat_points"], entry["mega_stone"], tuple(entry["moves"]))
        created = CREATED.search(document)
        teams.append(TeamPaste(path.name, created.group(1) if created else None, sets))
    return teams


def match_roster(log: str, side: str | None, engine: BattleEngine) -> set[str]:
    """Especies base de los 6 traidos por el jugador (lineas |poke|)."""
    roster = set()
    for line in log.splitlines():
        parts = line.split("|")
        if len(parts) > 3 and parts[1] == "poke" and parts[2] == side:
            try:
                name = engine.resolve_species(parts[3].split(",")[0])
            except ValueError:
                continue
            roster.add(engine.base_form_for_mega(name) or name)
    return roster


def choose_team(teams: list[TeamPaste], date: str, roster: set[str],
                moves: dict[str, set[str]]) -> tuple[TeamPaste | None, list[str]]:
    """Paste que corresponde a la partida y las razones por las que podria no corresponder."""
    def mismatches(team: TeamPaste) -> list[str]:
        reasons = []
        if set(team.sets) != roster and roster:
            reasons.append(f"{team.name}: especies del paste {sorted(team.sets)} != traidas {sorted(roster)}")
        for species, used in sorted(moves.items()):
            known = team.sets.get(species)
            extra = sorted(used - set(known.moves)) if known else []
            if extra:
                reasons.append(f"{team.name}: {species} uso {', '.join(extra)}, que el paste no lleva")
        if team.created and team.created > date:
            reasons.append(f"{team.name}: paste creado el {team.created}, posterior a la partida ({date})")
        return reasons
    ordinal = lambda t: datetime.date.fromisoformat(t.created).toordinal() if t.created else 0
    # fewest mismatches first; among equals the most recent paste (already filtered by date mismatch)
    ranked = sorted(((len(mismatches(t)), -ordinal(t), t.name, t) for t in teams), key=lambda row: row[:3])
    if not ranked:
        return None, ["sin paste de equipo disponible"]
    team = ranked[0][3]
    return team, mismatches(team)


# --------------------------------------------------------------------------------- META
def stone_fits(engine: BattleEngine, form: str, root: str, item: str | None) -> bool:
    """False when the META set holds a Mega Stone whose Mega is not ``form`` (Raichunite Y vs Mega Raichu X)."""
    record = engine.items.get(mechanic_id(item or ""), {})
    target = re.search(r"Mega Evolve into (Mega [^.]+?)\.", record.get("effect", ""))
    return not (form.startswith("Mega ") and target and target.group(1).strip() != form)


def meta_hypotheses(meta_dir: str) -> tuple[dict[str, dict], dict[str, list[dict]]]:
    """(known_spreads, named) por especie base desde META.json; solo ordena o se compara, nunca filtra."""
    path = Path(repo_path(meta_dir)) / "META.json"
    if not path.exists():
        return {}, {}
    sets = json.loads(path.read_text(encoding="utf-8")).get("metrics", {}).get("dominant_sets", {})
    known, named = {}, {}
    for species, record in sets.items():
        first = lambda key: (record.get(key) or [{}])[0].get("value")
        points = first("stat_points")
        if points:
            known[species] = {"nature": first("nature"), "stat_points": points}
            named[species] = [{"name": "meta_dominant (asumido)", "nature": first("nature"),
                               "stat_points": points, "item": first("item"), "ability": first("ability")}]
    return known, named


# ------------------------------------------------------------------------------ partidas
def audit_match(engine: BattleEngine, mid: str, info: dict, player: str, teams: list[TeamPaste], *,
                method: str, known: dict, named: dict, species: str | None) -> dict:
    log = read_log(info["path"]) or ""
    side = find_my_side(log, player)
    obs = extract_hits(log, match_id=mid, engine=engine, my_side=side)
    own_moves: dict[str, set[str]] = collections.defaultdict(set)
    for mon in obs.mons.values():
        if mon["side"] == side:
            own_moves[engine.base_form_for_mega(mon["species"]) or mon["species"]] |= set(mon["moves"])
    team, uncertain = choose_team(teams, info["date"], match_roster(log, side, engine), own_moves)
    base_known: dict[str, dict] = {}
    base_named: dict[str, list[dict]] = {}
    for form in engine.pokemon:
        root = engine.base_form_for_mega(form) or form
        if root in known:
            base_known[form] = known[root]
        specs = [spec for spec in named.get(root, []) if stone_fits(engine, form, root, spec.get("item"))]
        if specs:
            base_named[form] = specs
    result = reconcile_match(engine, obs, team.sets if team else {}, method=method, own_uncertain=uncertain,
                             named=base_named, known_spreads=base_known, species_filter=species)
    return {"id": mid, "date": info["date"], "file": info["path"].replace("\\", "/"),
            "own_team": {"paste": team.name if team else None, "created": team.created if team else None,
                         "own_set_uncertain": uncertain},
            "player_side": side, **result}


def summarize_species(matches: list[dict]) -> dict:
    """Por especie rival y rol: n partidas, n golpes y distribucion del indice de volumen."""
    rows = collections.defaultdict(list)
    for match in matches:
        for key, entry in match["species"].items():
            species, role = key.split("|")
            rows[(species, role)].append((match["id"], entry))
    out = {}
    for (species, role), entries in sorted(rows.items()):
        solved = [(mid, e) for mid, e in entries if e["status"] == "solutions"]
        record = {"role": role, "n_matches": len(entries), "n_hits": sum(e["n_hits"] for _, e in entries),
                  "no_legal_solution": [mid for mid, e in entries if e["status"] == "no_legal_solution"]}
        if role == "defender" and solved:
            stat_rows = collections.defaultdict(list)
            for mid, e in solved:
                for stat, span in e["volume_index"].items():
                    stat_rows[stat].append((mid, span["min"], span["max"]))
            record["volume_index"] = {}
            for stat, spans in sorted(stat_rows.items()):
                low, high = max(s[1] for s in spans), min(s[2] for s in spans)
                record["volume_index"][stat] = {
                    "overall_min": min(s[1] for s in spans), "overall_max": max(s[2] for s in spans),
                    "median_of_midpoints": round(statistics.median((s[1] + s[2]) / 2 for s in spans)),
                    "common_range": [low, high] if low <= high else None,
                    "consistent_across_matches": low <= high,
                    "per_match": [{"match": mid, "min": a, "max": b} for mid, a, b in spans]}
        if role == "attacker" and solved:
            ranges = collections.defaultdict(list)
            for _, e in solved:
                for stat, span in e["sp_ranges"].items():
                    ranges[stat].append(span)
            record["offense_sp"] = {stat: {"overall_min": min(s[0] for s in spans),
                                           "overall_max": max(s[1] for s in spans)}
                                    for stat, spans in sorted(ranges.items())}
        out[f"{species}|{role}"] = record
    return out


def run(regulation: str, player: str, dirs: list[str] | None, team_arg: str | None, species: str | None,
        match: str | None, method: str, include_public: bool, profiles_dir: Path = PROFILES_DIR) -> dict:
    profile = load_profile(regulation, profiles_dir)
    engine = BattleEngine.for_regulation(regulation)
    scan = [repo_path(d) for d in (dirs or profile["replay_dirs"])]
    found = {mid: i for mid, i in discover(scan).items() if i["format"] == profile["showdown_format"]}
    if match:
        found = {mid: i for mid, i in found.items() if match in mid}
    team_paths = [Path(team_arg) if team_arg and Path(team_arg).exists()
                  else Path(repo_path(profile["teams_dir"])) / team_arg] if team_arg \
        else sorted(Path(repo_path(profile["teams_dir"])).glob("*.md"))
    teams = load_teams(team_paths, engine)
    known, named = meta_hypotheses(profile["meta_dir"])
    matches, errors = [], []
    for mid, info in sorted(found.items()):
        try:
            matches.append(audit_match(engine, mid, info, player, teams, method=method, known=known,
                                       named=named, species=species))
        except Exception as error:   # one broken replay must not stop the audit; it is reported
            errors.append({"id": mid, "error": f"{type(error).__name__}: {error}"})
    if include_public:
        for path in sorted(Path(repo_path(profile["folder"])).glob("replays/json/*.json")):
            try:
                log = json.loads(path.read_text(encoding="utf-8")).get("log", "")
                obs = extract_hits(log, match_id=path.stem, engine=engine)
                matches.append({"id": path.stem, "date": None, "file": str(path).replace("\\", "/"),
                                "own_team": {"paste": None, "created": None, "own_set_uncertain": []},
                                "player_side": None, "public": True, "species": {}, "ignored_damage": len(obs.ignored),
                                "hits": [{"index": h.index, "turn": h.turn, "move": h.move, "status": "excluded",
                                          "reason": "no_player_side"} for h in obs.hits]})
            except (OSError, ValueError) as error:
                errors.append({"id": path.stem, "error": f"{type(error).__name__}: {error}"})
    hits = [h for m in matches for h in m["hits"]]
    return {"generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "regulation": regulation, "player": player,
            "params": {"rounding": method, "tolerance_hp": EXACT_TOLERANCE_HP, "team": team_arg,
                       "species": species, "match": match, "include_public": include_public},
            "totals": {"matches": len(matches), "hits": len(hits),
                       "by_status": {s: sum(1 for h in hits if h["status"] == s) for s in STATUSES},
                       "errors": len(errors)},
            "matches": matches, "species_summary": summarize_species(matches), "errors": errors}


# ----------------------------------------------------------------------------------- MD
def _is_frequent(label: str, counts: dict[str, int]) -> bool:
    return any(name in label for name in FREQUENT)


def render_md(result: dict) -> str:
    t = result["totals"]
    lines = [f"# Auditoría de daño — {result['regulation']}", "",
             f"Jugador `{result['player']}` · redondeo `{result['params']['rounding']}` · "
             f"tolerancia {result['params']['tolerance_hp']} PS · método y límites: `docs/DAMAGE_AUDIT.md`.", "",
             f"{t['matches']} partidas, {t['hits']} golpes · " +
             " · ".join(f"{k} {v}" for k, v in t["by_status"].items()) + f" · errores {t['errors']}", ""]
    summary = result["species_summary"]
    defenders = {k.split("|")[0]: v for k, v in summary.items() if k.endswith("|defender")}
    ordered = sorted(defenders, key=lambda s: (-defenders[s]["n_matches"], s))
    chosen = [s for s in ordered if _is_frequent(s, {})] + [s for s in ordered if not _is_frequent(s, {})][:8]
    lines += ["## Volumen efectivo deducido por especie rival (HP × Def/SpD)", "",
              "| Especie | Partidas | Golpes | Estadística | Rango global | Mediana | ¿Coherente entre partidas? |",
              "|---|---|---|---|---|---|---|"]
    for species in dict.fromkeys(chosen):
        record = defenders[species]
        for stat, v in record.get("volume_index", {}).items():
            lines.append(f"| {species} | {record['n_matches']} | {record['n_hits']} | {stat} | "
                         f"{v['overall_min']}–{v['overall_max']} | {v['median_of_midpoints']} | "
                         f"{'sí' if v['consistent_across_matches'] else 'NO (cada rival lleva su reparto)'} |")
        if record["no_legal_solution"]:
            lines.append(f"| {species} | {record['n_matches']} | {record['n_hits']} | — | sin solución legal en "
                         f"{', '.join(record['no_legal_solution'])} | | |")
    lines += ["", "## Golpes fuera de rango", "",
              "| Partida | T | Golpe | Estado | Δ pp | Hipótesis META | Causas posibles |", "|---|---|---|---|---|---|---|"]
    for match in result["matches"]:
        for hit in match["hits"]:
            if hit["status"] not in {"above", "below"}:
                continue
            meta = "; ".join(f"{h['status']} {h.get('diff_pp', '')}" for h in hit.get("hypotheses", [])) or "—"
            causes = ", ".join([c["cause"] + ("✓" if c.get("would_explain") else "") for c in hit.get("possible_causes", [])]
                               + [f"sin modelar: {text.split(':')[0]}" for text in hit.get("unmodeled_suspects", [])])
            label = f"{hit['actor']['species']} {hit['move']} → {hit['target']['species']}"
            flag = " (set propio incierto)" if hit.get("own_set_uncertain") else ""
            lines.append(f"| {match['id'][-40:]} | {hit['turn']} | {label} | {hit['status']}{flag} | "
                         f"{hit['diff_pp']} | {meta} | {causes or '—'} |")
    if result["errors"]:
        lines += ["", "## Errores capturados", ""] + [f"- {e['id']}: {e['error']}" for e in result["errors"]]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--regulation", required=True, help="ID de perfil en data/replay_profiles")
    ap.add_argument("--profiles-dir", default=str(PROFILES_DIR), help=argparse.SUPPRESS)
    ap.add_argument("--player", default=os.environ.get("VGC_PLAYER"), help="usuario de Showdown (por defecto, VGC_PLAYER)")
    ap.add_argument("--dirs", nargs="+", help="carpetas de replays (por defecto, replay_dirs del perfil)")
    ap.add_argument("--team", help="paste: ruta o nombre dentro de teams_dir; sin él se elige por partida")
    ap.add_argument("--species", help="solo golpes contra/de esta especie rival (nombre del motor)")
    ap.add_argument("--match", help="subcadena del ID de partida")
    ap.add_argument("--rounding", choices=ROUNDING_METHODS, default="any")
    ap.add_argument("--include-public", action="store_true")
    ap.add_argument("--out-json")
    ap.add_argument("--out-md")
    a = ap.parse_args(argv)
    if not a.player:
        ap.error("indica --player o la variable de entorno VGC_PLAYER")
    result = run(a.regulation, a.player, a.dirs, a.team, a.species, a.match, a.rounding, a.include_public,
                 Path(a.profiles_dir))
    if not result["matches"]:
        print("Sin partidas que auditar", file=sys.stderr)
        return 1
    folder = repo_path(load_profile(a.regulation, Path(a.profiles_dir))["folder"])
    out_json = a.out_json or f"{folder}/replays/DAMAGE_AUDIT.json"
    out_md = a.out_md or f"{folder}/replays/DAMAGE_AUDIT.md"
    Path(out_json).write_text(json.dumps(result, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    Path(out_md).write_text(render_md(result), encoding="utf-8")
    t = result["totals"]
    print(f"{t['matches']} partidas, {t['hits']} golpes {t['by_status']}, {t['errors']} errores → {out_json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
