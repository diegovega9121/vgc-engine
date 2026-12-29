#!/usr/bin/env python3
"""Estadisticas del meta externo de una regulacion (META.json + META.md).

Lee las fuentes que dejan los scrapers en `meta_dir` del perfil de replays
(top cut de torneos, equipos destacados, replicas de Victory Road, pastes de
VGCPastes), las normaliza a equipos con especies resueltas por el motor y calcula:
uso por especie, transformaciones, pares/trios con lift, set dominante por especie,
validacion con el motor y contraste con el ladder propio (STATS.json).

Uso:
    python -X utf8 tools/meta_stats.py --regulation REG_M_C

Nunca mezcla regulaciones: una fuente cuyo regulation_id no coincide con el perfil se omite.
Los pastes no son resultados: no entran en uso/lift de "resultados", solo en sets dominantes.
Salida determinista (salvo `generated_at`).
"""
from __future__ import annotations

import argparse
import collections
import datetime
import itertools
import json
import re
import sys
from pathlib import Path

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.replay_stats import PROFILES_DIR, Resolver, load_profile, mark, repo_path, resolve_set_name, table
from vgc_engine.battle import BattleEngine
from vgc_engine.builds import nature_modifiers
from vgc_engine.mechanics import mechanic_id
from vgc_engine.team_rules import TeamSlot, validate_team

RESULT_KINDS = ("top_cut", "tournament", "replica")       # "paste" no es un resultado
KIND_LABEL = {"top_cut": "Top cut", "tournament": "Torneo", "replica": "Réplica", "paste": "Paste"}
MIN_COMBO = 3            # ponytail: umbral fijo de apariciones para pares/trios; parametrizar si hace falta
TOP_COMBOS = 25


# ------------------------------------------------------------------ NORMALIZACION
class Members:
    """Especie cruda de una fuente -> miembro normalizado (especie base + transformacion)."""

    def __init__(self, engine: BattleEngine, res: Resolver, transformation: str):
        self.engine, self.res, self.transformation = engine, res, transformation

    def form_with_stone(self, name: str, item: str | None) -> str:
        """Forma Mega que activa la piedra que lleva (lo decide el motor); si no, la misma."""
        record = self.engine.items.get(mechanic_id(item or "")) if item else None
        if name.startswith("Mega ") or not record or record.get("category") != "Mega Stone" or name not in self.engine.pokemon:
            return name
        try:
            return self.engine.mega_evolve(self.engine.create_pokemon(name, item=item)).name
        except ValueError:
            return name

    def __call__(self, raw: str, *, item=None, ability=None, nature=None, moves=(), stat_points=None,
                 tera_type=None, mega_flag=False) -> dict:
        form = self.form_with_stone(resolve_set_name(raw, self.res), item)   # conserva la Mega si la fuente la nombra
        species = self.engine.base_form_for_mega(form) or form
        transformed = None
        if self.transformation == "mega" and (mega_flag or form != species):
            transformed = species
        elif self.transformation == "tera" and tera_type:
            transformed = f"{species} ({tera_type})"
        return {"species": species, "form": form, "item": item or None, "ability": ability or None,
                "nature": nature or None, "moves": [m for m in moves if m], "stat_points": stat_points or None,
                "tera_type": tera_type or None, "transformed": transformed}


def normalize(doc: dict, member) -> list[dict]:
    """Un JSON de scraper -> equipos normalizados. El adaptador se elige por la forma del documento."""
    teams = []
    if "events" in doc:                                        # top cut publicado: solo especies
        for ev in doc["events"]:
            for t in ev.get("teams", []):
                result_and_player = str(t.get("result_and_player") or "")
                player = re.sub(r"\s+\(\d+-\d+\)$", "",
                                re.sub(r"^(?:\d+(?:st|nd|rd|th)|Top \d+)\s+", "",
                                       result_and_player, flags=re.IGNORECASE))
                teams.append({"kind": "top_cut", "label": f"{ev.get('event')} · {t.get('result_and_player')}",
                              "event": ev.get("event"), "player": player,
                              "id": t.get("team_sheet_url") or f"{ev.get('event')}|{t.get('result_and_player')}",
                              "members": [member(p) for p in t.get("pokemon", [])]})
        return teams
    for t in doc.get("teams", []):
        details = t.get("paste_details")
        if "members" in t:                                     # equipos destacados con puesto
            teams.append({"kind": "tournament", "label": f"{t.get('event')} · #{t.get('placing')} {t.get('player')}",
                          "event": t.get("event"), "player": t.get("player"),
                          "id": t.get("source_url") or f"{t.get('event')}|{t.get('placing')}|{t.get('player')}",
                          "members": [member(m["pokemon"], item=m.get("item"), ability=m.get("ability"),
                                             nature=m.get("nature"), moves=m.get("moves", []),
                                             mega_flag=m.get("mega", False)) for m in t["members"]]})
        elif isinstance(details, dict) and details.get("teams"):   # replica: sets sin repartos
            teams.append({"kind": "replica", "label": f"{t.get('section')} · {t.get('player')} ({t.get('best_result')})",
                          "event": t.get("section"), "player": t.get("player"),
                          "id": t.get("paste_url") or f"{t.get('section')}|{t.get('player')}",
                          "members": [member(m.get("species") or m["name"], item=m.get("item"),   # name = apodo
                                             ability=m.get("ability"), nature=m.get("nature"),
                                             moves=m.get("moves", [])) for m in details["teams"]]})
        elif isinstance(details, list) and details:            # paste con repartos reales
            teams.append({"kind": "paste", "label": f"{t.get('team_id')} · {t.get('team_description')}",
                          "event": None, "player": None,
                          "id": t.get("pokepaste_url") or t.get("team_id"),
                          "members": [member(m["name"], item=m.get("item"), ability=m.get("ability"),
                                             nature=m.get("nature"), moves=m.get("moves", []),
                                             stat_points=m.get("stat_points"), tera_type=m.get("tera_type"))
                                      for m in details]})
    return teams


def load_sources(meta_dir: str, profile: dict, member, warnings: set[str]) -> list[dict]:
    sources = []
    for path in sorted(Path(meta_dir).glob("*.json")):
        if path.name == "META.json":
            continue
        doc = json.loads(path.read_text(encoding="utf-8"))
        if doc.get("regulation_id") != profile["regulation_id"]:
            warnings.add(f"{path.name}: regulation_id {doc.get('regulation_id')!r} ≠ {profile['regulation_id']}; omitida")
            continue
        teams = normalize(doc, member)
        if not teams:
            warnings.add(f"{path.name}: formato no reconocido o sin equipos; omitida")
            continue
        seen: dict[tuple[str, ...], tuple[str, ...]] = {}
        unique = []
        shared_species: dict[tuple[str, tuple[str, ...]], set[str]] = collections.defaultdict(set)
        for t in teams:
            species = tuple(sorted({m["species"] for m in t["members"]}))
            player = t.get("player") or t["id"]
            event = t.get("event") or ""
            # Una hoja compartida o una composición idéntica no identifica al jugador.
            key = (event, player) if t["kind"] != "paste" else ("paste", t["id"])
            if key not in seen:
                seen[key] = species
                unique.append(t)
                if t["kind"] != "paste":
                    shared_species[(event, species)].add(player)
            elif seen[key] != species:
                warnings.add(f"{path.name}: {event} · {player}: composiciones distintas para la misma "
                             "identidad; se conserva la primera")
        if len(unique) < len(teams):
            warnings.add(f"{path.name}: {len(teams) - len(unique)} equipo(s) duplicado(s) contados una vez")
        for (event, species), players in shared_species.items():
            if len(players) > 1:
                warnings.add(f"{path.name}: {event}: {len(players)} jugadores distintos comparten "
                             f"{', '.join(species)}; se cuentan por separado")
        retrieved = doc.get("retrieved_at") or doc.get("source", {}).get("retrieved_at")
        sources.append({"file": path.name, "name": doc.get("source", {}).get("name", path.stem),
                        "kind": unique[0]["kind"], "retrieved_at": retrieved, "teams": unique})
    return sources


# ----------------------------------------------------------------------- METRICAS
def usage(teams: list[dict]) -> list[dict]:
    n = len(teams)
    c = collections.Counter(sp for t in teams for sp in {m["species"] for m in t["members"]})
    return [{"species": s, "teams": k, "pct": round(100 * k / n, 1)} for s, k in sorted(c.items(), key=lambda x: (-x[1], x[0]))]


def transformations(teams: list[dict]) -> list[dict]:
    c = collections.Counter(tf for t in teams for tf in {m["transformed"] for m in t["members"] if m["transformed"]})
    return [{"option": s, "teams": k} for s, k in sorted(c.items(), key=lambda x: (-x[1], x[0]))]


def combos(teams: list[dict], size: int) -> list[dict]:
    n = len(teams)
    sets = [sorted({m["species"] for m in t["members"]}) for t in teams]
    single = collections.Counter(sp for s in sets for sp in s)
    together = collections.Counter(c for s in sets for c in itertools.combinations(s, size))
    rows = []
    for combo, k in together.items():
        if k < MIN_COMBO:
            continue
        expected = n
        for sp in combo:
            expected *= single[sp] / n
        rows.append({"species": list(combo), "teams": k, "lift": round(k / expected, 2)})
    return sorted(rows, key=lambda r: (-r["teams"], -r["lift"], r["species"]))[:TOP_COMBOS]


def top(values, k: int = 1) -> list[dict]:
    c = collections.Counter(v for v in values if v)
    return [{"value": v, "n": n} for v, n in sorted(c.items(), key=lambda x: (-x[1], str(x[0])))[:k]]


COHERENCE_THRESHOLD = 16   # SP en un stat ofensivo que la naturaleza baja


def coherent(nature: str | None, spread: dict | None) -> bool:
    """False si la naturaleza baja Atk/SpA y el reparto invierte ahí (Modest/Timid con Atk ≥ 16, Adamant/Jolly con SpA ≥ 16)."""
    try:
        down = {stat for stat, factor in nature_modifiers(nature).items() if factor < 1}
    except ValueError:
        return True
    return not any((spread or {}).get(stat, 0) >= COHERENCE_THRESHOLD for stat in down & {"atk", "spa"})


def dominant_sets(teams: list[dict], warnings: set[str] | None = None) -> dict[str, dict]:
    """Set dominante por especie; el reparto se condiciona a la naturaleza (y objeto) dominantes."""
    by_species = collections.defaultdict(list)
    for t in teams:
        for m in t["members"]:
            by_species[m["species"]].append(m)
    out = {}
    for sp, ms in sorted(by_species.items()):
        item, nature = top(m["item"] for m in ms), top(m["nature"] for m in ms)
        item_value = item[0]["value"] if item else None
        nature_value = nature[0]["value"] if nature else None
        with_spread = [m for m in ms if m["stat_points"]]
        same_nature = [m for m in with_spread if m["nature"] == nature_value] if nature_value else with_spread
        pool = [m for m in same_nature if m["item"] == item_value] or same_nature
        spreads = top((json.dumps(m["stat_points"], sort_keys=True) for m in pool), 2)
        stat_points = [{"value": json.loads(r["value"]), "n": r["n"]} for r in spreads[:1]]
        if warnings is not None and with_spread and not stat_points:
            warnings.add(f"{sp}: ningún reparto con la naturaleza dominante {nature_value}; stat_points vacío")
        elif warnings is not None and len(spreads) == 2 and spreads[0]["n"] == spreads[1]["n"]:
            warnings.add(f"{sp}: reparto dominante empatado (n={spreads[0]['n']}); se elige el primero por orden")
        out[sp] = {"n": len(ms), "mark": mark(len(ms)), "item": item,
                   "ability": top(m["ability"] for m in ms), "nature": nature,
                   "moves": top((mv for m in ms for mv in m["moves"]), 4),
                   "stat_points": stat_points, "n_with_spread": len(with_spread),
                   "coherent": coherent(nature_value, stat_points[0]["value"] if stat_points else None)}
    return out


def validation(teams: list[dict], engine: BattleEngine) -> dict:
    errors = collections.Counter()
    bad = 0
    for t in teams:
        slots = [TeamSlot(pokemon=m["form"], item=m["item"], ability=m["ability"], moves=tuple(m["moves"]),
                          stat_points=m["stat_points"] or {}, nature=m["nature"]) for m in t["members"]]
        found = validate_team(engine, slots)
        bad += bool(found)
        errors.update(set(found))
    return {"teams": len(teams), "teams_with_errors": bad,
            "top_errors": [{"error": e, "teams": k} for e, k in sorted(errors.items(), key=lambda x: (-x[1], x[0]))[:20]]}


def ladder_contrast(results: list[dict], stats_path: Path) -> list[dict]:
    if not stats_path.exists():
        return []
    stats = json.loads(stats_path.read_text(encoding="utf-8"))
    n_ladder = stats["totals"]["n"] or 1
    ladder = {r["species"]: r["n"] for r in stats["metrics"]["all"]["opp_species"]}
    meta = {r["species"]: r for r in usage(results)}
    rows = []
    for sp in sorted(set(ladder) | set(meta)):
        meta_pct = meta[sp]["pct"] if sp in meta else 0.0
        ladder_pct = round(100 * ladder.get(sp, 0) / n_ladder, 1)
        rows.append({"species": sp, "meta_pct": meta_pct, "ladder_pct": ladder_pct,
                     "delta": round(ladder_pct - meta_pct, 1), "ladder_n": ladder.get(sp, 0)})
    return sorted(rows, key=lambda r: (-abs(r["delta"]), r["species"]))


def new_threats(results: list[dict], previous: Path) -> list[str] | None:
    """Especies con uso en resultados que no aparecian en el META.json anterior (None si no hay anterior)."""
    if not previous.exists():
        return None
    before = {r["species"] for r in json.loads(previous.read_text(encoding="utf-8"))["metrics"]["results"]["usage"]}
    return sorted({r["species"] for r in usage(results)} - before)


def run(profile: dict) -> dict:
    warnings: set[str] = set()
    engine = BattleEngine.for_regulation(profile["regulation_id"])
    member = Members(engine, Resolver(engine, warnings), profile["transformation"])
    meta_dir = repo_path(profile["meta_dir"])
    sources = load_sources(meta_dir, profile, member, warnings)
    results = [t for s in sources if s["kind"] in RESULT_KINDS for t in s["teams"]]
    everything = [t for s in sources for t in s["teams"]]
    val = validation(everything, engine)
    if val["teams"] and val["teams_with_errors"] * 2 > val["teams"]:
        warnings.add(f"{val['teams_with_errors']}/{val['teams']} equipos con errores de validación: "
                     "sospechar primero del catálogo del motor")
    return {
        "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "params": {"regulation": profile["regulation_id"], "transformation": profile["transformation"],
                   "meta_dir": meta_dir},
        "sources": [{k: s[k] for k in ("file", "name", "kind", "retrieved_at")} | {"teams": len(s["teams"])}
                    for s in sources],
        "metrics": {
            "per_source": {s["file"]: {"usage": usage(s["teams"]), "transformations": transformations(s["teams"])}
                           for s in sources},
            "results": {"teams": len(results), "usage": usage(results), "transformations": transformations(results),
                        "pairs": combos(results, 2), "trios": combos(results, 3),
                        "new_species": new_threats(results, Path(meta_dir) / "META.json")},
            "dominant_sets": dominant_sets(everything, warnings),
            "validation": val,
            "ladder_contrast": ladder_contrast(results, Path(repo_path(profile["folder"])) / "replays" / "STATS.json"),
        },
        "warnings": sorted(warnings),
    }


# ------------------------------------------------------------------------ MARKDOWN
def render_md(r: dict) -> str:
    m, res = r["metrics"], r["metrics"]["results"]
    tf = r["params"]["transformation"].capitalize()
    o = [f"# Meta externo — {r['params']['regulation']}\n", "## Fuentes\n",
         *table(["Archivo", "Fuente", "Tipo", "Equipos", "Obtenida"],
                [[s["file"], s["name"], KIND_LABEL[s["kind"]], s["teams"], s["retrieved_at"] or "—"] for s in r["sources"]]),
         "> Uso, transformaciones y pares/tríos se calculan sobre **resultados** (top cut, torneo, réplicas); "
         "los pastes solo aportan sets.\n",
         f"## Uso por especie (resultados, n={res['teams']})\n",
         *table(["Especie", "Equipos", "%"], [[u["species"], u["teams"], f"{u['pct']} %"] for u in res["usage"]]),
         f"## {tf} (resultados)\n",
         *table([tf, "Equipos"], [[t["option"], t["teams"]] for t in res["transformations"]]),
         f"## Pares con lift (≥{MIN_COMBO} equipos)\n",
         *table(["Par", "Equipos", "Lift"], [[" + ".join(p["species"]), p["teams"], p["lift"]] for p in res["pairs"]]),
         f"## Tríos con lift (≥{MIN_COMBO} equipos)\n",
         *table(["Trío", "Equipos", "Lift"], [[" + ".join(p["species"]), p["teams"], p["lift"]] for p in res["trios"]]),
         "## Especies nuevas respecto al META.json anterior\n",
         ("Sin META.json anterior.\n" if res["new_species"] is None else
          (", ".join(res["new_species"]) or "Ninguna.") + "\n"),
         "## Set dominante por especie (todas las fuentes)\n",
         *table(["Especie", "n", "Objeto", "Habilidad", "Naturaleza", "Movimientos", "Reparto (n con reparto)", "Marca"],
                [[sp, d["n"], _fmt(d["item"]), _fmt(d["ability"]), _fmt(d["nature"]), _fmt(d["moves"]),
                  f"{_fmt(d['stat_points'])} ({d['n_with_spread']})", d["mark"]] for sp, d in m["dominant_sets"].items()]),
         "## Validación con el motor\n",
         f"{m['validation']['teams_with_errors']}/{m['validation']['teams']} equipos con errores.\n",
         *table(["Error", "Equipos"], [[e["error"], e["teams"]] for e in m["validation"]["top_errors"]])]
    if m["ladder_contrast"]:
        o += ["## Contraste con el ladder propio (STATS.json)\n",
              "> Delta = % en tu ladder − % en resultados. Positivo: sobre-representado en tu ladder.\n",
              *table(["Especie", "% resultados", "% ladder", "Delta", "n ladder"],
                     [[c["species"], c["meta_pct"], c["ladder_pct"], f"{c['delta']:+}", c["ladder_n"]]
                      for c in m["ladder_contrast"][:40]])]
    o += ["## Avisos\n", *([f"- {w}" for w in r["warnings"]] or ["Sin avisos."])]
    return "\n".join(o) + "\n"


def _fmt(rows: list[dict]) -> str:
    return ", ".join(f"{json.dumps(r['value'], ensure_ascii=False) if isinstance(r['value'], dict) else r['value']} ({r['n']})"
                     for r in rows) or "—"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--regulation", required=True, help="ID de perfil en data/replay_profiles")
    ap.add_argument("--profiles-dir", default=str(PROFILES_DIR), help=argparse.SUPPRESS)
    ap.add_argument("--out-json", help="por defecto <meta_dir>/META.json")
    ap.add_argument("--out-md", help="por defecto <meta_dir>/META.md")
    a = ap.parse_args(argv)
    profile = load_profile(a.regulation, a.profiles_dir)
    result = run(profile)
    if not result["sources"]:
        print(f"Sin fuentes legibles de {profile['regulation_id']} en {result['params']['meta_dir']}", file=sys.stderr)
        return 1
    meta_dir = result["params"]["meta_dir"]
    out_json, out_md = a.out_json or f"{meta_dir}/META.json", a.out_md or f"{meta_dir}/META.md"
    Path(out_json).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    Path(out_md).write_text(render_md(result), encoding="utf-8", newline="\n")
    res = result["metrics"]["results"]
    print(f"{profile['regulation_id']}: {len(result['sources'])} fuentes, {res['teams']} equipos de resultados, "
          f"{len(result['warnings'])} avisos\n-> {out_json}\n-> {out_md}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
