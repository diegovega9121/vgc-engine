#!/usr/bin/env python3
"""Estadisticas estructuradas de replays de Showdown (STATS.json + STATS.md).

Convierte los replays del jugador en un registro por partida y en las tablas de
metricas que antes se calculaban a mano: record global/diario, Elo, composiciones,
transformaciones (Mega/Tera), bring, meta rival, ejecucion, derrotas y efectividad.

Todo lo especifico de una regulacion (formato de Showdown, carpetas, transformacion)
sale de data/replay_profiles/<ID>.json; sin --regulation se infiere del prefijo de
formato mas frecuente en los archivos. Solo se analizan partidas del formato del perfil.

Uso:
    python -X utf8 tools/replay_stats.py --regulation REG_M_C --player USUARIO --tz -5
    python -X utf8 tools/replay_stats.py --team "<equipo>.md" --commit-state

Salida determinista (salvo `generated_at`). El estado solo se escribe con --commit-state.
Codigo de salida != 0 solo si no hay ningun replay legible.
"""
from __future__ import annotations

import argparse
import collections
import datetime
import json
import os
import re
import sys
from pathlib import Path

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.replay_report import LOGRE, _species
from vgc_engine.battle import BattleEngine
from vgc_engine.regulations import RegulationRepository

from vgc_engine.replay_profiles import (PROFILES_DIR, PROFILE_KEYS,
                                        load_profile as _domain_load_profile)
FILE_RE = re.compile(r"^(?P<id>(?P<fmt>[^-]+)-(?P<date>\d{4}-\d{2}-\d{2})-.+)\.(?P<ext>html|log)$")
# Como se ve cada tipo de transformacion en el protocolo de Showdown (el tipo lo fija el perfil).
TRANSFORMATION_EVENTS = {"mega": {"detailschange", "-mega"}, "tera": {"-terastallize"}, "none": set()}
WEATHER = {"raindance": "rain", "primordialsea": "rain", "sunnyday": "sun", "desolateland": "sun",
           "sandstorm": "sand", "snowscape": "snow", "snow": "snow", "hail": "snow"}
TERRAIN_RE = re.compile(r"(?:move: )?(\w+) Terrain$")
# ponytail: lista fija de protecciones; ampliar si Showdown reporta otra via -activate.
BLOCKERS = {"Protect", "Detect", "Wide Guard", "Quick Guard", "Spiky Shield", "King's Shield",
            "Baneful Bunker", "Silk Trap", "Burning Bulwark", "Obstruct", "Max Guard"}
EFFECT_KEYS = ("super", "neutral", "resisted", "immune", "blocked")


def norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def mark(n: int) -> str:
    return "(n<3)" if n < 3 else "(n<10)" if n < 10 else ""


# --------------------------------------------------------------------------- IO
def discover(dirs: list[str]) -> dict[str, dict]:
    """ID de partida -> {path, date, format}. Un .html y su .log son la misma partida; se prefiere el .log."""
    found: dict[str, dict] = {}
    for folder in dirs:
        if not os.path.isdir(folder):
            continue
        for name in sorted(os.listdir(folder)):
            m = FILE_RE.match(name)
            if not m:
                continue
            path = os.path.join(folder, name).replace("\\", "/")
            prev = found.get(m["id"])
            if prev is None or (m["ext"] == "log" and prev["path"].endswith(".html")):
                found[m["id"]] = {"path": path, "date": m["date"], "format": norm(m["fmt"])}
    return found


def load_profile(regulation_id: str, profiles_dir: Path = PROFILES_DIR) -> dict:
    try:
        return _domain_load_profile(regulation_id, profiles_dir)
    except ValueError as error:
        raise SystemExit(str(error)) from error


def infer_regulation(dirs: list[str] | None, profiles_dir: Path = PROFILES_DIR) -> tuple[str, str]:
    """Perfil cuyo showdown_format es el prefijo mas frecuente en los archivos -> (ID, aviso)."""
    profiles = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(Path(profiles_dir).glob("*.json"))]
    by_format = {norm(p["showdown_format"]): p["regulation_id"] for p in profiles}
    scan = dirs or sorted({repo_path(d) for p in profiles for d in p["replay_dirs"]})
    counts = collections.Counter(i["format"] for i in discover(scan).values() if i["format"] in by_format)
    if not counts:
        raise SystemExit("No se pudo inferir la regulacion: ningun replay coincide con un perfil de "
                         f"{profiles_dir}. Usa --regulation.")
    fmt, n = sorted(counts.items(), key=lambda x: (-x[1], x[0]))[0]
    return by_format[fmt], (f"Regulación inferida del prefijo más frecuente: {by_format[fmt]} "
                            f"({fmt}, {n} de {sum(counts.values())} replays con perfil)")


def propose_profile(regulation_id: str) -> tuple[dict, list[str]]:
    """Borrador de perfil para una regulacion sin perfil: data/regulations + nombres y logs de replays.

    No escribe nada; quien lo use debe confirmarlo antes de guardarlo en data/replay_profiles/.
    """
    try:
        reg = RegulationRepository().load(regulation_id)
    except ValueError as error:
        raise SystemExit(str(error)) from error
    folder = reg.regulation_id.lower().replace("_", "-")
    notes = [f"folder '{folder}' sale del ID de la regulación"]
    dirs = [f"{folder}/{d}" for d in ("replays", "equipos") if (ROOT / folder / d).is_dir()]
    found = discover([repo_path(d) for d in dirs])
    formats = collections.Counter(i["format"] for i in found.values())
    fmt = sorted(formats.items(), key=lambda x: (-x[1], x[0]))[0][0] if formats else None
    notes.append(f"showdown_format: {dict(formats) or 'sin replays'}; revisar a mano si hay varios")
    sample = next((read_log(i["path"]) for _, i in sorted(found.items()) if i["format"] == fmt), None) or ""
    game_type = {"battle": (re.search(r"^\|gametype\|(\w+)", sample, re.M) or [None, None])[1],
                 "brought": len(re.findall(r"^\|poke\|p1\|", sample, re.M)) or None,
                 "picked": int(m[1]) if (m := re.search(r"^\|teampreview\|(\d+)", sample, re.M)) else None}
    notes.append("game_type leído de un log de muestra" if sample else "game_type sin muestra: completarlo")
    transformation = "mega" if reg.allow_megas else "tera" if "|-terastallize|" in sample else "none"
    notes.append(f"transformation '{transformation}' según allow_megas y el log de muestra")
    return {
        "schema_version": 1, "regulation_id": reg.regulation_id, "showdown_format": fmt, "folder": folder,
        "replay_dirs": dirs, "teams_dir": f"{folder}/equipos", "meta_dir": f"{folder}/teams-meta",
        "findings_doc": f"{folder}/HALLAZGOS.md", "game_type": game_type, "transformation": transformation,
    }, notes


def read_log(path: str) -> str | None:
    """Log de batalla; en .html se extrae en memoria (no escribe cache, a diferencia de replay_report)."""
    import html
    raw = Path(path).read_text(encoding="utf-8", errors="replace")
    if path.endswith(".log"):
        return raw
    m = LOGRE.search(raw)
    return html.unescape(m.group(1)).replace("\\/", "/") if m else None


class Resolver:
    """Nombre/detalles de Showdown -> especie del motor (sin sufijo -Mega); lo no resuelto va a warnings."""

    def __init__(self, engine: BattleEngine, warnings: set[str]):
        self.engine, self.warnings, self.cache = engine, warnings, {}

    def __call__(self, details: str) -> str:
        if details not in self.cache:
            raw = _species(details)
            gender = next((x.strip() for x in details.split(",")[1:] if x.strip() in {"F", "M"}), None)
            try:
                self.cache[details] = self.engine.resolve_species(raw, gender=gender)
            except ValueError:
                self.warnings.add(f"Especie no reconocida por el motor: '{raw}' (se usa el nombre crudo)")
                self.cache[details] = raw
        return self.cache[details]


# ---------------------------------------------------------------------- PARSEO
def parse_match(mid: str, info: dict, log: str, me: str, res: Resolver, tz: int,
                transformation: str = "mega") -> dict | None:
    lines = [l.split("|") for l in log.splitlines() if l.startswith("|")]
    players = {p[2]: p for p in lines if p[1] == "player" and len(p) > 3 and p[3]}
    side = next((s for s, p in players.items() if norm(p[3]) == me), None)
    if side is None:
        res.warnings.add(f"{os.path.basename(info['path'])}: el jugador '{me}' no aparece en el log")
        return None
    foe = "p2" if side == "p1" else "p1"

    def who(slot: str) -> str:
        return "me" if slot.startswith(side) else "opp"

    def pos(slot: str) -> str:
        return slot.split(":")[0].strip()

    teams = {"me": [], "opp": []}
    entered = {"me": [], "opp": []}
    transformed = {"me": None, "opp": None}
    transform_turn = {"me": None, "opp": None}
    seeds: list[dict] = []
    opp_trace = collections.defaultdict(list)
    target_errors: list[dict] = []
    transform_events = TRANSFORMATION_EVENTS[transformation]
    items = {"me": {}, "opp": {}}
    setters = {"weather": [], "terrain": []}
    faints = collections.Counter()
    turns_on = {k: collections.Counter() for k in ("weather", "terrain", "own_weather", "own_terrain")}
    field = {"weather": None, "terrain": None}          # tipo -> (clase, dueño)
    moves = collections.defaultdict(collections.Counter)
    opp_moves = collections.defaultdict(collections.Counter)
    opp_items = collections.defaultdict(set)
    opp_abilities = collections.defaultdict(set)
    lead, opp_lead = [], []
    eff = collections.defaultdict(lambda: collections.defaultdict(collections.Counter))
    slots: dict[str, str] = {}
    pending = None                                    # (especie, movimiento, {slot rival: categoria})
    last_actor = None
    turns = 0
    ts = None
    win = forfeit = False
    forfeited_by = elo_after = None

    def flush():
        if pending:
            for cat in pending[2].values():
                eff[pending[0]][pending[1]][cat] += 1

    def start(kind: str, value: str, extra: list[str]):
        of = next((x[5:].strip() for x in extra if x.startswith("[of]")), None)
        slot = of or last_actor
        owner = who(slot) if slot else None
        field[kind] = (value, owner)
        src = next((x[7:].strip() for x in extra if x.startswith("[from]")), "move")
        entry = {"kind": value, "side": owner, "species": slots.get(pos(slot)) if slot else None, "source": src}
        if entry not in setters[kind]:
            setters[kind].append(entry)

    for p in lines:
        k = p[1]
        if k in ("move", "turn", "upkeep", "switch", "drag", "cant"):
            flush()
            pending = None
        if k == "t:" and ts is None and len(p) > 2 and p[2].isdigit():
            ts = int(p[2])
        elif k == "poke" and len(p) > 3:
            teams[who(p[2])].append(res(p[3]))
        elif k == "turn":
            turns += 1
            for kind in ("weather", "terrain"):
                if field[kind]:
                    turns_on[kind][field[kind][0]] += 1
                    if field[kind][1] == "me":
                        turns_on["own_" + kind][field[kind][0]] += 1
        elif k in ("switch", "drag", "replace") and len(p) > 3:
            resolved = res(p[3])
            sp = res.engine.base_form_for_mega(resolved) or resolved
            slots[pos(p[2])] = sp
            if k != "replace" and sp not in entered[who(p[2])]:
                entered[who(p[2])].append(sp)
            if k == "switch" and turns == 0:
                side_lead = lead if who(p[2]) == "me" else opp_lead
                if len(side_lead) < 2:
                    side_lead.append(sp)
        elif k in transform_events and len(p) > 2 \
                and (k != "detailschange" or (len(p) > 3 and "-Mega" in p[3].split(",")[0])):
            sp = slots.get(pos(p[2]))
            # Mega: la especie base; Tera: especie + tipo, porque el tipo es la decision.
            transformed[who(p[2])] = f"{sp} ({p[3]})" if k == "-terastallize" and len(p) > 3 else sp
            if transform_turn[who(p[2])] is None:
                transform_turn[who(p[2])] = turns
            if k == "-mega" and len(p) > 4 and p[4] and sp:
                items[who(p[2])].setdefault(sp, p[4])
        elif k == "move" and len(p) > 3:
            last_actor = p[2]
            if who(p[2]) == "me":
                sp = slots.get(pos(p[2]), p[2].split(": ")[-1])
                moves[sp][p[3]] += 1
                pending = (sp, p[3], {})
            else:
                sp = slots.get(pos(p[2]))
                if sp:
                    opp_moves[sp][p[3]] += 1
        elif pending and len(p) > 2 and p[2].startswith(foe) and k in ("-supereffective", "-resisted", "-immune"):
            pending[2][pos(p[2])] = {"-supereffective": "super", "-resisted": "resisted", "-immune": "immune"}[k]
            if k == "-immune":   # "It doesn't affect...": the move was aimed at a target it cannot touch
                target_errors.append({"turn": turns, "species": pending[0], "move": pending[1],
                                      "target": slots.get(pos(p[2]))})
        elif pending and k == "-activate" and len(p) > 3 and p[2].startswith(foe) \
                and p[3].removeprefix("move: ") in BLOCKERS:
            pending[2][pos(p[2])] = "blocked"
        elif pending and k == "-damage" and len(p) > 3 and p[2].startswith(foe) \
                and not any(x.startswith("[from]") for x in p[4:]):
            pending[2].setdefault(pos(p[2]), "neutral")
        elif k == "-weather" and len(p) > 2:
            if p[2] == "none":
                field["weather"] = None
            elif "[upkeep]" not in p[3:]:
                start("weather", WEATHER.get(norm(p[2]), norm(p[2])), p[3:])
        elif k == "-fieldstart" and len(p) > 2 and TERRAIN_RE.match(p[2]):
            start("terrain", TERRAIN_RE.match(p[2]).group(1).lower(), p[3:])
        elif k == "-fieldend" and len(p) > 2 and TERRAIN_RE.match(p[2]):
            field["terrain"] = None
        elif k in ("-enditem", "-item") and len(p) > 3:
            sp = slots.get(pos(p[2]))
            if sp:
                items[who(p[2])].setdefault(sp, p[3])
                if who(p[2]) == "opp":
                    opp_items[sp].add(p[3])
                if k == "-enditem" and p[3].endswith(" Seed"):
                    seeds.append({"side": who(p[2]), "species": sp, "item": p[3], "turn": turns,
                                  "unburden_possible": "Unburden" in res.engine.pokemon.get(sp, {}).get("abilities", ())})
        elif k == "-ability" and len(p) > 3 and who(p[2]) == "opp":
            sp = slots.get(pos(p[2]))
            if sp and not any("Trace" in extra for extra in p[4:]):
                opp_abilities[sp].add(p[3])
            elif sp:      # Trace: the holder's own Ability is Trace; p[3] is the copy
                source = next((x[4:].strip() for x in p[4:] if x.startswith("[of]")), None)
                opp_trace[sp].append({"original": "Trace", "copied": p[3],
                                      "from": slots.get(pos(source)) if source else None})
        elif k == "faint" and len(p) > 2:
            faints[who(p[2])] += 1
        elif k == "win" and len(p) > 2:
            win = norm(p[2]) == me
        elif k == "-message" and len(p) > 2 and p[2].endswith(" forfeited."):
            forfeit = True
            forfeited_by = "me" if norm(p[2][: -len(" forfeited.")]) == me else "opp"
        elif k == "raw" and len(p) > 2:
            m = re.match(r"(.+?)'s rating: \d+ (?:&rarr;|→) <strong>(\d+)", p[2])
            if m and norm(m.group(1)) == me:
                elo_after = int(m.group(2))
    flush()

    my_player = players[side]
    local = (datetime.datetime.fromtimestamp(ts, datetime.timezone.utc) + datetime.timedelta(hours=tz)
             if ts else None)
    return {
        "id": mid, "file": info["path"], "date": info["date"], "time": f"{local:%H:%M}" if local else None,
        "ts": ts, "my_side": side, "opponent": players.get(foe, [None] * 4)[3],
        "win": win, "forfeit": forfeit, "forfeited_by": forfeited_by, "turns": turns,
        "elo_before": int(my_player[5]) if len(my_player) > 5 and my_player[5].isdigit() else None,
        "elo_after": elo_after,
        "my_team": teams["me"], "opp_team": teams["opp"],
        "my_entered": entered["me"], "opp_entered": entered["opp"],
        "my_lead": lead, "opp_lead": opp_lead,
        "my_transformation": transformed["me"], "opp_transformation": transformed["opp"],
        "my_moves": {sp: dict(sorted(c.items())) for sp, c in sorted(moves.items())},
        "opp_sets": {sp: {"moves": dict(sorted(opp_moves[sp].items())),
                           "items": sorted(opp_items[sp]), "abilities": sorted(opp_abilities[sp]),
                           **({"trace": opp_trace[sp]} if opp_trace[sp] else {})}
                     for sp in sorted(set(opp_moves) | set(opp_items) | set(opp_abilities) | set(opp_trace))},
        "my_mega_turn": transform_turn["me"], "opp_mega_turn": transform_turn["opp"],
        "seed_consumption": seeds, "target_errors": target_errors,
        "weather_turns": {k: turns_on["weather"][k] for k in ("rain", "sun", "sand", "snow")},
        "terrain_turns": {k: turns_on["terrain"][k] for k in ("psychic", "grassy", "electric", "misty")},
        "own_weather_turns": sum(turns_on["own_weather"].values()),
        "own_terrain_turns": sum(turns_on["own_terrain"].values()),
        "weather_setters": setters["weather"], "terrain_setters": setters["terrain"],
        "revealed_items": {s: dict(sorted(v.items())) for s, v in items.items()},
        "faints_mine": faints["me"], "faints_opp": faints["opp"],
        "move_effectiveness": {sp: {mv: {c: cnt[c] for c in EFFECT_KEYS} for mv, cnt in sorted(d.items())}
                               for sp, d in sorted(eff.items())},
    }


def set_name_candidates(raw: str) -> list[str]:
    """Lecturas posibles de una cabecera de set de terceros, sin marca de genero.

    "Apodo (Especie)", "Especie (Apodo)" y "Especie (Forma)" se escriben igual: se prueban
    el nombre completo, lo de dentro del parentesis y lo de fuera, en ese orden.
    """
    head = re.sub(r"\s*\(\s*[FM]\s*\)\s*$", "", raw.strip())
    m = re.match(r"^(.*?)\s*\(\s*([^()]+?)\s*\)$", head)
    return list(dict.fromkeys([head, *((m.group(2), m.group(1)) if m else ())]))


def resolve_set_name(raw: str, res: Resolver) -> str:
    """Primera lectura que el motor reconoce; si ninguna, la primera va a warnings via Resolver."""
    candidates = set_name_candidates(raw)
    for name in candidates:
        try:
            return res.engine.resolve_species(name)
        except ValueError:
            continue
    return res(candidates[1] if len(candidates) > 1 else candidates[0])


def load_team(path: str, res: Resolver) -> dict:
    """Primeros 6 sets de un paste de Showdown dentro de un .md: especie -> movimientos."""
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    team: dict[str, list[str]] = {}
    current = None
    for i, line in enumerate(lines):
        if line.strip().startswith("Ability:") and i:
            current = resolve_set_name(lines[i - 1].split(" @ ")[0], res)
            current = res.engine.base_form_for_mega(current) or current
            if current in team or len(team) == 6:
                current = None
            else:
                team[current] = []
        elif current and line.strip().startswith("- "):
            team[current].append(line.strip()[2:].strip())
        elif not line.strip():
            current = None
    return team


# --------------------------------------------------------------------- METRICAS
def rec(ms: list[dict]) -> dict:
    w = sum(m["win"] for m in ms)
    return {"n": len(ms), "w": w, "l": len(ms) - w}


def grouped(ms: list[dict], key) -> list[dict]:
    groups: dict[str, list[dict]] = collections.defaultdict(list)
    for m in ms:
        groups[key(m)].append(m)
    rows = [{"key": k, **rec(v), "first": v[0]["date"], "last": v[-1]["date"], "mark": mark(len(v))}
            for k, v in groups.items()]
    return sorted(rows, key=lambda r: (-r["n"], r["key"]))


def elo_gaps(ms: list[dict]) -> list[dict]:
    """Elo que cambia entre partidas consecutivas: hubo partidas sin replay guardado."""
    return [{"date": b["date"], "after_match": a["id"], "next_match": b["id"],
             "elo_before": a["elo_after"], "elo_after": b["elo_before"], "diff": b["elo_before"] - a["elo_after"]}
            for a, b in zip(ms, ms[1:]) if a["elo_after"] and b["elo_before"] and a["elo_after"] != b["elo_before"]]


def elo_metrics(ms: list[dict]) -> dict:
    seen = [e for m in ms for e in (m["elo_before"], m["elo_after"]) if e]
    jumps = [{"after": a["id"], "before": b["id"], "elo_after": a["elo_after"], "next_elo_before": b["elo_before"]}
             for a, b in zip(ms, ms[1:]) if a["elo_after"] and b["elo_before"] and a["elo_after"] != b["elo_before"]]
    first = next((m["elo_before"] for m in ms if m["elo_before"]), None)
    last = next((m["elo_after"] or m["elo_before"] for m in reversed(ms) if m["elo_after"] or m["elo_before"]), None)
    return {"initial": first, "final": last, "peak": max(seen, default=None), "valley": min(seen, default=None),
            "jumps": jumps,
            "warning": "hay partidas no guardadas" if jumps else None}


def loss_traits(losses: list[dict]) -> tuple[list[dict], list[dict]]:
    details, traits = [], collections.Counter()
    for m in losses:
        opp_weather = sorted({s["kind"] for s in m["weather_setters"] if s["side"] == "opp"})
        opp_terrain = sorted({s["kind"] for s in m["terrain_setters"] if s["side"] == "opp"})
        details.append({"id": m["id"], "date": m["date"], "opponent": m["opponent"], "turns": m["turns"],
                        "forfeit": m["forfeit"], "forfeited_by": m["forfeited_by"], "opp_team": m["opp_team"],
                        "opp_transformation": m["opp_transformation"], "opp_weather": opp_weather, "opp_terrain": opp_terrain})
        traits.update({f"trae {sp}" for sp in m["opp_team"]}
                      | {f"transformación rival {m['opp_transformation']}" for _ in [0] if m["opp_transformation"]}
                      | {f"clima rival {w}" for w in opp_weather}
                      | {f"terreno rival {t}" for t in opp_terrain})
    common = [{"trait": t, "count": c, "of": len(losses)} for t, c in traits.items() if c * 2 >= len(losses)]
    return details, sorted(common, key=lambda r: (-r["count"], r["trait"]))


def lead_rows(ms: list[dict]) -> list[dict]:
    """Récord por lead propio (dos primeras entradas), desglosado por transformación usada."""
    leads = []
    for row in grouped([m for m in ms if len(m["my_lead"]) == 2],
                       lambda m: " · ".join(sorted(m["my_lead"]))):
        subset = [m for m in ms if len(m["my_lead"]) == 2
                  and " · ".join(sorted(m["my_lead"])) == row["key"]]
        leads.append({**row, "by_transformation": grouped(subset,
                      lambda m: m["my_transformation"] or "ninguna")})
    return leads


def trait_match(m: dict, trait: str) -> bool:
    """Rasgo rival: especie, "Mega X" (transformación rival) o "terrain:<tipo>" / "weather:<tipo>" puestos por el rival."""
    kind, _, value = trait.partition(":")
    if value and kind.strip().casefold() in ("terrain", "weather"):
        return any(s["side"] == "opp" and norm(value) in norm(s["kind"])
                   for s in m[f"{kind.strip().casefold()}_setters"])
    if trait.casefold().startswith("mega "):
        return bool(m["opp_transformation"]) and norm(m["opp_transformation"]) == norm(trait[5:])
    return any(norm(sp) == norm(trait) for sp in m["opp_team"])


def parse_core(text: str) -> tuple[str, str]:
    """"Indeedee+Gardevoir" -> ("Indeedee", "Gardevoir"): una pareja de especies propias distintas."""
    names = tuple(part.strip() for part in text.split("+"))
    if len(names) != 2 or not all(names) or norm(names[0]) == norm(names[1]):
        raise ValueError(f"--core espera dos especies distintas separadas por '+', recibido: {text!r}")
    return names


def _has(team: list[str], name: str) -> bool:
    return any(norm(sp).startswith(norm(name)) for sp in team)   # "Indeedee" cubre "Indeedee (Female)"


def core_cuts(ms: list[dict], cores: tuple[str, ...]) -> dict:
    """Por pareja: récord con/sin la pareja en el equipo y con/sin la pareja en el campo (entró)."""
    out = {}
    for text in cores:
        a, b = parse_core(text)
        both = lambda field: [m for m in ms if _has(m[field], a) and _has(m[field], b)]
        in_team, in_field = both("my_team"), both("my_entered")
        out[f"{a}+{b}"] = {
            "team": {"with": rec(in_team), "without": rec([m for m in ms if m not in in_team])},
            "entered": {"with": rec(in_field), "without": rec([m for m in ms if m not in in_field])},
            "transformations": grouped(in_team, lambda m: m["my_transformation"] or "ninguna"),
            "leads": lead_rows(in_team)}
    return out


def replay_extras(ms: list[dict], opp_window: int, trend_window: int,
                  traits: tuple[str, ...]) -> dict:
    leads = lead_rows(ms)
    sets = collections.defaultdict(lambda: {"moves": collections.Counter(),
                                            "items": collections.Counter(), "abilities": collections.Counter()})
    for m in ms[-opp_window:]:
        for sp, observed in m["opp_sets"].items():
            sets[sp]["moves"].update(observed["moves"])
            sets[sp]["items"].update(observed["items"])
            sets[sp]["abilities"].update(observed["abilities"])
    opponent_sets = {sp: {key: dict(sorted(counter.items(), key=lambda x: (-x[1], x[0])))
                          for key, counter in fields.items()} for sp, fields in sorted(sets.items())}
    if trend_window:
        windows = [ms[i:i + trend_window] for i in range(0, len(ms), trend_window)]
    else:
        middle = (len(ms) + 1) // 2
        windows = [ms[:middle], ms[middle:]]
    def frequency(window: list[dict], field: str) -> dict[str, float]:
        if not window:
            return {}
        counts = collections.Counter(sp for m in window
                                     for sp in (set(m["opp_team"]) if field == "opp_team"
                                                else {m[field]} if m[field] else set()))
        return {sp: round(100 * n / len(window), 1) for sp, n in sorted(counts.items())}
    trends = []
    for index, window in enumerate(windows):
        trends.append({"window": index + 1, "n": len(window),
                       "species": frequency(window, "opp_team"),
                       "megas": frequency(window, "opp_transformation")})
    trend_delta = {}
    if len(trends) >= 2:
        first, last = trends[0], trends[-1]
        for field in ("species", "megas"):
            trend_delta[field] = {sp: round(last[field].get(sp, 0) - first[field].get(sp, 0), 1)
                                  for sp in sorted(set(first[field]) | set(last[field]))}
    latest_team = sorted(ms[-1]["my_team"]) if ms else []
    cuts = {}
    for trait in traits:
        present = [m for m in ms if trait_match(m, trait)]
        absent = [m for m in ms if m not in present]
        current = [m for m in ms if sorted(m["my_team"]) == latest_team]
        current_present = [m for m in current if m in present]
        cuts[trait] = {"with": rec(present), "without": rec(absent),
                       "latest_composition": latest_team,
                       "latest_with": rec(current_present),
                       "latest_without": rec([m for m in current if m not in present])}
    forfeits = [{"id": m["id"], "turn": m["turns"], "opponent": m["opponent"],
                 "composition": sorted(m["my_team"])}
                for m in ms if m["forfeit"] and m["forfeited_by"] == "me"]
    return {"leads": leads, "opponent_sets": opponent_sets,
            "meta_trend": {"windows": trends, "delta": trend_delta}, "trait_cuts": cuts,
            "own_forfeits": {"matches": forfeits,
                             "turn_distribution": dict(sorted(collections.Counter(
                                 f["turn"] for f in forfeits).items()))}}


def metrics(ms: list[dict], team: dict | None, opp_window: int = 70,
            trend_window: int = 0, traits: tuple[str, ...] = (),
            cores: tuple[str, ...] = ()) -> dict:
    by_day = {d: rec([m for m in ms if m["date"] == d]) for d in sorted({m["date"] for m in ms})}
    bring = {}
    for sp in sorted({sp for m in ms for sp in m["my_team"]}):
        bring[sp] = {"entered": rec([m for m in ms if sp in m["my_team"] and sp in m["my_entered"]]),
                     "not_entered": rec([m for m in ms if sp in m["my_team"] and sp not in m["my_entered"]])}
    opp_freq = collections.Counter(sp for m in ms for sp in set(m["opp_team"]))
    opp_tf = collections.Counter(m["opp_transformation"] for m in ms if m["opp_transformation"])
    move_uses = collections.defaultdict(collections.Counter)
    effect = collections.defaultdict(lambda: collections.defaultdict(collections.Counter))
    for m in ms:
        for sp, mv in m["my_moves"].items():
            move_uses[sp].update(mv)
        for sp, mvs in m["move_effectiveness"].items():
            for mv, c in mvs.items():
                effect[sp][mv].update(c)
    details, common = loss_traits([m for m in ms if not m["win"]])
    out = {
        "record": rec(ms), "by_day": by_day, "elo": elo_metrics(ms),
        **replay_extras(ms, opp_window, trend_window, traits),
        "core_cuts": core_cuts(ms, cores),
        "compositions": grouped(ms, lambda m: "·".join(sorted(m["my_team"]))),
        "transformations": grouped(ms, lambda m: m["my_transformation"] or "ninguna"),
        "bring": bring,
        "opp_species": [{"species": s, "n": n} for s, n in sorted(opp_freq.items(), key=lambda x: (-x[1], x[0]))],
        "opp_transformations": [{"species": s, "n": n} for s, n in sorted(opp_tf.items(), key=lambda x: (-x[1], x[0]))],
        "vs_opp_transformation": grouped([m for m in ms if m["opp_transformation"]],
                                         lambda m: m["opp_transformation"]),
        "execution": {
            "turns": sum(m["turns"] for m in ms),
            "own_weather_turns": sum(m["own_weather_turns"] for m in ms),
            "own_terrain_turns": sum(m["own_terrain_turns"] for m in ms),
            "move_uses": {sp: dict(sorted(c.items(), key=lambda x: (-x[1], x[0]))) for sp, c in sorted(move_uses.items())},
            "my_mega_turns": dict(sorted(collections.Counter(
                m["my_mega_turn"] for m in ms if m["my_mega_turn"] is not None).items())),
            "seeds": {side: dict(sorted(collections.Counter(
                e["turn"] for m in ms for e in m["seed_consumption"] if e["side"] == side).items()))
                for side in ("me", "opp")},
            "target_errors": sum(len(m["target_errors"]) for m in ms),
            "off_paste_matches": sum(1 for m in ms if m.get("off_paste_moves")),
        },
        "losses": details, "loss_common_traits": common,
        "effectiveness": {sp: {mv: {k: c[k] for k in EFFECT_KEYS} for mv, c in sorted(d.items())}
                          for sp, d in sorted(effect.items())},
    }
    if team:
        tm = [m for m in ms if sorted(m["my_team"]) == sorted(team)]
        used = collections.defaultdict(collections.Counter)
        for m in tm:
            for sp, mv in m["my_moves"].items():
                used[sp].update(mv)
        out["team"] = {"species": sorted(team), **rec(tm),
                       "transformations": grouped(tm, lambda m: m["my_transformation"] or "ninguna"),
                       "leads": lead_rows(tm),
                       "unused_moves": {sp: [mv for mv in mvs if not used[sp][mv]] for sp, mvs in sorted(team.items())}
                       if tm else {}}
    return out


# -------------------------------------------------------------------- MARKDOWN
def table(headers: list[str], rows: list[list]) -> list[str]:
    return ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers),
            *("| " + " | ".join(str(c) for c in r) + " |" for r in rows), ""]


def pct(k: int, n: int) -> int:
    """Porcentaje entero redondeado al más cercano (medios hacia arriba): 7/8 -> 88, 12/18 -> 67."""
    return (200 * k + n) // (2 * n)


def wl(r: dict) -> str:
    return f"{r['w']}-{r['l']}" + (f" ({pct(r['w'], r['n'])} %)" if r["n"] else "")


def render_block(mt: dict, title: str, tf: str) -> dict[str, list[str]]:
    """Secciones de un subconjunto (total o nuevas), por clave de seccion."""
    s: dict[str, list[str]] = {}
    s["day"] = [f"### {title}\n", *table(["Fecha", "n", "Récord"], [[d, r["n"], wl(r)] for d, r in mt["by_day"].items()])]
    s["comp"] = [f"### {title}\n", *table(["Composición", "n", "Récord", "Primera", "Última", "Marca"],
                                          [[r["key"], r["n"], wl(r), r["first"], r["last"], r["mark"]] for r in mt["compositions"]])]
    s["mega"] = [f"### {title}\n", *table([tf, "n", "Récord", "Marca"],
                                          [[r["key"], r["n"], wl(r), r["mark"]] for r in mt["transformations"]])]
    if "team" in mt:
        t = mt["team"]
        s["mega"] += [f"Equipo actual ({' · '.join(t['species'])}): n={t['n']}, {wl(t)}\n",
                      *table([f"{tf} elegida", "n", "Récord", "Marca"], [[r["key"], r["n"], wl(r), r["mark"]] for r in t["transformations"]]),
                      *table(["Lead (equipo actual)", "n", "Récord", f"Por {tf}"],
                             [[r["key"], r["n"], wl(r), ", ".join(f"{x['key']} {wl(x)}" for x in r["by_transformation"])]
                              for r in t["leads"]])]
    s["bring"] = [f"### {title}\n", *table(["Pokémon", "Entró (n)", "Récord entró", "No entró (n)", "Récord no entró"],
                                           [[sp, b["entered"]["n"], wl(b["entered"]), b["not_entered"]["n"], wl(b["not_entered"])]
                                            for sp, b in mt["bring"].items()])]
    n = mt["record"]["n"]
    s["meta"] = [f"### {title}\n", *table(["Especie rival", "Partidas", "%"],
                                          [[r["species"], r["n"], f"{pct(r['n'], n)} %"] for r in mt["opp_species"]]),
                 *table([f"{tf} rival", "Partidas"], [[r["species"], r["n"]] for r in mt["opp_transformations"]]),
                 *table([f"Contra {tf} rival", "n", "Récord", "Marca"],
                        [[r["key"], r["n"], wl(r), r["mark"]] for r in mt["vs_opp_transformation"]])]
    ex = mt["execution"]
    s["exec"] = [f"### {title}\n",
                 f"Turnos totales: {ex['turns']} · con clima propio: {ex['own_weather_turns']} · "
                 f"con terreno propio: {ex['own_terrain_turns']}\n",
                 f"Turno de la Mega propia (turno: partidas): {ex['my_mega_turns']} · "
                 f"semillas consumidas por turno, propias {ex['seeds']['me']}, rivales {ex['seeds']['opp']} · "
                 f"errores de objetivo (inmune): {ex['target_errors']} · "
                 f"partidas con movimientos fuera del paste: {ex['off_paste_matches']}\n",
                 *table(["Pokémon", "Movimiento", "Usos"], [[sp, mv, c] for sp, d in ex["move_uses"].items() for mv, c in d.items()])]
    if mt.get("team", {}).get("unused_moves"):
        rows = [[sp, ", ".join(mvs)] for sp, mvs in mt["team"]["unused_moves"].items() if mvs]
        s["exec"] += ["Movimientos del equipo actual con 0 usos en sus partidas:\n",
                      *(table(["Pokémon", "Movimientos sin usar"], rows) if rows else ["Ninguno.\n"])]
    s["eff"] = [f"### {title}\n", *table(["Pokémon", "Movimiento", "Súper", "Neutro", "Resistido", "Inmune", "Bloqueado"],
                                         [[sp, mv, *(c[k] for k in EFFECT_KEYS)] for sp, d in mt["effectiveness"].items() for mv, c in d.items()])]
    return s


def render_md(result: dict) -> str:
    allm, newm, tot = result["metrics"]["all"], result["metrics"]["new"], result["totals"]
    tf = result["params"]["transformation"].capitalize()
    blocks = [render_block(allm, f"Total (n={tot['n']})", tf)]
    if 0 < tot["new"]["n"] < tot["n"]:          # si todas son nuevas, el bloque seria identico al total
        blocks.append(render_block(newm, f"Nuevas (n={tot['new']['n']})", tf))
    e = allm["elo"]
    o = [f"# Estadísticas de replays — {result['player']} · {result['params']['regulation']}\n",
         "## Resumen\n",
         *table(["Métrica", "Valor"], [
             ["Partidas (n)", tot["n"]], ["Récord total", wl(allm["record"])],
             ["Nuevas (n)", tot["new"]["n"]], ["Récord de nuevas", wl(newm["record"]) if tot["new"]["n"] else "—"],
             ["Elo inicial → final", f"{e['initial']} → {e['final']}"], ["Elo pico / valle", f"{e['peak']} / {e['valley']}"],
             ["Saltos de Elo", len(e["jumps"])]])]
    if e["jumps"]:
        o += ["> ⚠️ Hay partidas no guardadas: el Elo salta entre partidas consecutivas.\n",
              *table(["Tras", "Elo después", "Siguiente", "Elo antes"],
                     [[j["after"], j["elo_after"], j["before"], j["next_elo_before"]] for j in e["jumps"]])]
    for key, title in (("day", "Récord por día"), ("comp", "Composiciones"), ("mega", f"Transformación ({tf})"),
                       ("bring", "Bring (entró al campo vs. estaba en el equipo y no entró)"),
                       ("meta", "Meta rival"), ("exec", "Ejecución")):
        o.append(f"## {title}\n")
        if key == "bring":
            o.append("> Showdown no registra los 4 elegidos en preview: \"no entró\" ≠ \"no fue llevado\".\n")
        for b in blocks:
            o += b[key]
    o.append(f"## Derrotas nuevas (n={len(newm['losses'])})\n")
    if newm["losses"]:
        o += table(["Fecha", "Rival", "Turnos", "Forfeit", "Equipo rival", f"{tf} rival", "Clima rival", "Terreno rival"],
                   [[d["date"], d["opponent"], d["turns"], d["forfeited_by"] or "no", " · ".join(d["opp_team"]),
                     d["opp_transformation"] or "—", ", ".join(d["opp_weather"]) or "—", ", ".join(d["opp_terrain"]) or "—"]
                    for d in newm["losses"]])
        o += ["Rasgos del rival presentes en ≥50 % de las derrotas nuevas:\n",
              *(table(["Rasgo", "Derrotas"], [[t["trait"], f"{t['count']}/{t['of']}"] for t in newm["loss_common_traits"]])
                if newm["loss_common_traits"] else ["Ninguno.\n"])]
    else:
        o.append("Sin derrotas nuevas.\n")
    o.append("## Efectividad real de movimientos\n")
    for b in blocks:
        o += b["eff"]
    o.append("## Leads propios (primeras dos entradas antes del turno 1)\n")
    for lead in allm["leads"]:
        o.append(f"- {lead['key']}: {wl(lead)}; " + ", ".join(
            f"{row['key']} {wl(row)}" for row in lead["by_transformation"]))
    o.append(f"\n## Sets rivales revelados (últimas {result['params']['opp_window']} partidas)\n")
    for sp, fields in allm["opponent_sets"].items():
        o.append(f"- {sp}: movimientos {fields['moves']}; objetos {fields['items']}; habilidades {fields['abilities']}")
    trend = allm["meta_trend"]
    o.append("\n## Tendencia del meta rival\n")
    o.append("Ventanas cronológicas: " + ", ".join(
        f"{window['window']} (n={window['n']})" for window in trend["windows"]))
    for field, title in (("species", "Especies rivales"), ("megas", "Megas rivales")):
        delta = trend["delta"].get(field, {})
        first = trend["windows"][0][field] if trend["windows"] else {}
        last = trend["windows"][-1][field] if trend["windows"] else {}
        o += [f"### {title}\n", *table(["Especie", "Primera %", "Última %", "Diferencia pp"],
                                      [[sp, first.get(sp, 0), last.get(sp, 0), f"{change:+}"]
                                       for sp, change in sorted(delta.items(),
                                                                key=lambda row: (-abs(row[1]), row[0]))[:30]])]
    o.append("\n## Cortes por rasgo rival\n")
    for trait, cut in allm["trait_cuts"].items():
        o.append(f"- {trait}: con {wl(cut['with'])}; sin {wl(cut['without'])}; "
                 f"composición reciente con {wl(cut['latest_with'])}, sin {wl(cut['latest_without'])}")
    if allm["core_cuts"]:
        o.append("\n## Cortes por core (pareja propia)\n")
        for core, cut in allm["core_cuts"].items():
            o.append(f"- {core}: en el equipo con {wl(cut['team']['with'])}, sin {wl(cut['team']['without'])}; "
                     f"en el campo con {wl(cut['entered']['with'])}, sin {wl(cut['entered']['without'])}")
            for row in cut["transformations"]:
                o.append(f"  - {tf} {row['key']}: {wl(row)}")
    o.append("\n## Abandonos propios\n")
    for abandon in allm["own_forfeits"]["matches"]:
        o.append(f"- Turno {abandon['turn']}: {abandon['opponent']} · {' · '.join(abandon['composition'])}")
    o.append(f"- Distribución por turno: {allm['own_forfeits']['turn_distribution']}")
    o.append("## Avisos\n")
    o += [f"- {w}" for w in result["warnings"]] or ["Sin avisos."]
    return "\n".join(o) + "\n"


# ------------------------------------------------------------------------- RUN
ROOT = Path(__file__).resolve().parents[1]


def repo_path(rel: str) -> str:
    """Las rutas del perfil son relativas a la raiz del repo; se expresan relativas al cwd."""
    try:
        return Path(os.path.relpath(ROOT / rel)).as_posix()
    except ValueError:   # Windows: the path and the cwd are on different drives
        return (ROOT / rel).as_posix()


def run(player: str, profile: dict, dirs: list[str] | None = None, tz: int = -5, since: str | None = None,
        team_path: str | None = None, state_path: str | None = None, notes: tuple[str, ...] = (),
        opp_window: int = 70, trend_window: int = 0, traits: tuple[str, ...] = (),
        cores: tuple[str, ...] = ()) -> dict:
    for core in cores:
        parse_core(core)   # falla pronto con un mensaje claro
    me = norm(player)
    warnings: set[str] = set(notes)
    engine = BattleEngine.for_regulation(profile["regulation_id"])
    if profile["transformation"] == "mega" and not engine.regulation.allow_megas:
        warnings.add(f"El perfil declara transformation=mega pero {profile['regulation_id']} no permite Megas")
    res = Resolver(engine, warnings)
    dirs = dirs or [repo_path(d) for d in profile["replay_dirs"]]
    fmt = profile["showdown_format"]
    found = discover(dirs)
    for other, n in sorted(collections.Counter(i["format"] for i in found.values() if i["format"] != fmt).items()):
        warnings.add(f"Excluidos {n} replay(s) de otro formato: {other}")
    matches = []
    for mid, info in sorted(found.items()):
        if info["format"] != fmt:
            continue
        log = read_log(info["path"])
        if not log:
            warnings.add(f"{os.path.basename(info['path'])}: sin battle-log-data legible")
            continue
        m = parse_match(mid, info, log, me, res, tz, profile["transformation"])
        if m:
            matches.append(m)
    matches.sort(key=lambda m: (m["date"], m["ts"] or 0, m["id"]))
    state = {}
    if state_path and os.path.exists(state_path):
        state = json.loads(Path(state_path).read_text(encoding="utf-8"))
    known = set(state.get("analyzed_ids", []))
    for m in matches:
        m["new"] = m["date"] >= since if since else m["id"] not in known
    team = load_team(team_path, res) if team_path else None
    if team:   # moves used in each match that the given paste does not list
        for m in matches:
            m["off_paste_moves"] = {sp: sorted(mv for mv in used if mv not in team[sp])
                                    for sp, used in m["my_moves"].items()
                                    if sp in team and any(mv not in team[sp] for mv in used)}
    new = [m for m in matches if m["new"]]
    return {
        "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "player": player,
        "params": {"regulation": profile["regulation_id"], "showdown_format": fmt,
                   "transformation": profile["transformation"], "game_type": profile["game_type"],
                   "dirs": dirs, "tz": tz, "since": since, "team": team_path,
                   "opp_window": opp_window, "trend_window": trend_window, "traits": list(traits), "cores": list(cores)},
        "totals": {**rec(matches), "new": rec(new)},
        "matches": matches,
        "elo_gaps": elo_gaps(matches),
        "metrics": {"all": metrics(matches, team, opp_window, trend_window, traits, cores),
                    "new": metrics(new, team, opp_window, trend_window, traits, cores)},
        "warnings": sorted(warnings),
    }


def commit_state(result: dict, state_path: str) -> None:
    state = {"regulation": result["params"]["regulation"],
             "analyzed_ids": sorted(m["id"] for m in result["matches"]),
             "last_run": result["generated_at"], "n_total": result["totals"]["n"]}
    Path(state_path).write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--regulation", help="ID de perfil en data/replay_profiles (se infiere si falta)")
    ap.add_argument("--profiles-dir", default=str(PROFILES_DIR), help=argparse.SUPPRESS)
    ap.add_argument("--player", default=os.environ.get("VGC_PLAYER"), help="usuario de Showdown (por defecto, VGC_PLAYER)")
    ap.add_argument("--dirs", nargs="+", help="carpetas de replays (por defecto, replay_dirs del perfil)")
    ap.add_argument("--tz", type=int, default=-5, help="offset horario solo para mostrar horas (UTC-5 = -5)")
    ap.add_argument("--since", help="AAAA-MM-DD: partidas desde esa fecha cuentan como nuevas")
    ap.add_argument("--team", help="paste del equipo actual: ruta, o nombre dentro de teams_dir del perfil")
    ap.add_argument("--opp-window", type=int, default=70, help="últimas N partidas para sets rivales (70)")
    ap.add_argument("--trend-window", type=int, default=0,
                    help="partidas por ventana de tendencia (0 = dos mitades)")
    ap.add_argument("--trait", action="append", default=[], help='rasgo rival para corte con/sin: especie, "Mega X", terrain:psychic o weather:rain; repetible')
    ap.add_argument("--core", action="append", default=[], help='pareja propia "A+B" para corte con/sin (equipo y campo); repetible')
    ap.add_argument("--state", help="por defecto <folder>/replays/.replay_stats_state.json")
    ap.add_argument("--commit-state", action="store_true", help="actualizar el estado tras el analisis")
    ap.add_argument("--out-json", help="por defecto <folder>/replays/STATS.json")
    ap.add_argument("--out-md", help="por defecto <folder>/replays/STATS.md")
    ap.add_argument("--propose-profile", metavar="ID", help="imprime un borrador de perfil y sale (no escribe)")
    a = ap.parse_args(argv)
    if a.opp_window <= 0 or a.trend_window < 0:
        ap.error("--opp-window debe ser positivo y --trend-window no puede ser negativo")
    if a.propose_profile:
        draft, draft_notes = propose_profile(a.propose_profile)
        print(json.dumps(draft, ensure_ascii=False, indent=2))
        print("\n".join(f"# {n}" for n in draft_notes), file=sys.stderr)
        return 0
    if not a.player:
        ap.error("indica --player o la variable de entorno VGC_PLAYER")
    notes: tuple[str, ...] = ()
    regulation = a.regulation
    if not regulation:
        regulation, note = infer_regulation(a.dirs, a.profiles_dir)
        notes = (note,)
        print(note, file=sys.stderr)
    for core in a.core:
        try:
            parse_core(core)
        except ValueError as error:
            ap.error(str(error))
    profile = load_profile(regulation, a.profiles_dir)
    out_dir = f"{repo_path(profile['folder'])}/replays"
    state = a.state or f"{out_dir}/.replay_stats_state.json"
    team = a.team
    if team and not os.path.exists(team):
        team = f"{repo_path(profile['teams_dir'])}/{team}"
    result = run(a.player, profile, a.dirs, a.tz, a.since, team, state, notes,
                 a.opp_window, a.trend_window, tuple(a.trait), tuple(a.core))
    if not result["matches"]:
        print(f"Ningun replay legible de {profile['showdown_format']} en "
              + ", ".join(result["params"]["dirs"]), file=sys.stderr)
        return 1
    out_json, out_md = a.out_json or f"{out_dir}/STATS.json", a.out_md or f"{out_dir}/STATS.md"
    Path(out_json).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    Path(out_md).write_text(render_md(result), encoding="utf-8", newline="\n")
    if a.commit_state:
        commit_state(result, state)
    t = result["totals"]
    print(f"{profile['regulation_id']}: {t['n']} partidas ({t['w']}-{t['l']}), {t['new']['n']} nuevas, "
          f"{len(result['warnings'])} avisos\n-> {out_json}\n-> {out_md}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
