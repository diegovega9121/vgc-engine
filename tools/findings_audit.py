#!/usr/bin/env python3
"""Audit a regulation's findings document against generated evidence and the engine.

The checks are deliberately conservative: a claim that cannot be mapped to a
specific generated metric is reported as unverifiable, not guessed.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from vgc_engine.replay_profiles import PROFILES_DIR, load_profile
from vgc_engine.battle import BattleEngine
from vgc_engine.builds import nature_modifiers
from vgc_engine.context import BattleContext
from vgc_engine.mechanics import mechanic_id
from vgc_engine.turn_state import DoublesState, SideState


ROOT = Path(__file__).resolve().parents[1]
# "2-0 (n=2)" o "4-1, n=5". Si el paréntesis contiene otro récord antes de n= ("2-0 (acumulado
# 4-1, n=5)"), n pertenece al interior: el exterior queda sin n y no se evalúa. El interior
# (grupo inline) solo se comprueba aritméticamente: su etiqueta no es el texto que lo precede.
RECORD = re.compile(r"(?<!\d)(\d+)-(\d+)\s*(?:\((?:(?!\d+-\d+)[^)])*?\bn\s*=\s*(\d+)[^)]*\)"
                    r"|,\s*n\s*=\s*(?P<inline>\d+))", re.I)
DAY = re.compile(r"^\|\s*(\d{4}-\d{2}-\d{2})\s*\|\s*(\d+)\s*\|\s*(\d+)-(\d+)")
PERCENT = re.compile(r"\d+(?:[.,]\d+)?\s*(?:[-–]\s*\d+(?:[.,]\d+)?\s*)?%")
TYPES_ES = {"acero": "Steel", "agua": "Water", "bicho": "Bug", "dragón": "Dragon",
            "dragon": "Dragon", "eléctrico": "Electric", "electrico": "Electric", "fantasma": "Ghost",
            "fuego": "Fire", "hada": "Fairy", "hielo": "Ice", "lucha": "Fighting", "normal": "Normal",
            "planta": "Grass", "psíquico": "Psychic", "psiquico": "Psychic", "roca": "Rock",
            "siniestro": "Dark", "tierra": "Ground", "veneno": "Poison", "volador": "Flying"}
TYPE_WORDS = "|".join(sorted(TYPES_ES, key=len, reverse=True))
TYPE_CLAIM = re.compile(rf"(?P<subject>[\wÀ-ÿ()’\-/: ]{{2,75}}?)\s+"
                        rf"(?P<claim>resiste|resisten|resistencia a|resistencias a|inmune a|inmunes a|débil a|debil a|débiles a|debiles a)\s+"
                        rf"(?P<type>{TYPE_WORDS})\b", re.I)
HISTORICAL_SECTIONS = ("Historial resumido de revisiones", "Errores corregidos en esta auditoría",
                       "Registro de auditoría")


def _section(line: str) -> str:
    return line.removeprefix("## ").strip()


def _in_section(section: str, name: str) -> bool:
    """Título igual a `name` o con un sufijo entre paréntesis ("Composiciones (solo el núcleo…)")."""
    return section == name or section.startswith(name + " (")


SCOPED = re.compile(r"núcleo|nucleo", re.I)


def _is_scoped(line: str, previous: str, end: int | None = None) -> bool:
    """Récord acotado a un subconjunto que STATS.json no desglosa (p. ej. el núcleo de composiciones).

    Solo cuenta el texto anterior al récord (`line[:end]`): "En el núcleo: A 9-2 · B 8-4" acota a ambos,
    pero "A 12-2 (n=14; 11-2 en el núcleo)" deja el 12-2 como global."""
    return bool(SCOPED.search(line[:end])) or previous.lstrip("*_ ").casefold().startswith(("núcleo", "nucleo"))


def _canonical(engine: BattleEngine, name: str) -> str | None:
    try:
        return engine.resolve_species(name.strip())
    except ValueError:
        return None


def _team_signature(engine: BattleEngine, value: str) -> tuple[str, ...] | None:
    species = []
    for part in value.split("·"):
        resolved = _canonical(engine, part)
        if resolved is None:
            return None
        species.append(engine.base_form_for_mega(resolved) or resolved)
    return tuple(sorted(species))


def _row_key(engine: BattleEngine, cell: str) -> str | None:
    """Clave de composición de una fila: "A · B · …" o el paréntesis "(A, B, …)" de exactamente 6 especies."""
    if "·" in cell:
        return cell
    for group in re.findall(r"\(([^()]*)\)", cell):
        names = [re.sub(r"\s+[XYZ]$", "", name.strip()) for name in group.split(",")]  # Charizard X → Charizard
        if len(names) == 6 and all(_canonical(engine, name) for name in names):
            return " · ".join(names)
    return None


def _record(matches: list[dict]) -> tuple[int, int, int]:
    wins = sum(bool(match["win"]) for match in matches)
    return wins, len(matches) - wins, len(matches)


def _metric_for_claim(label: str, section: str, field_index: int, stats: dict,
                      engine: BattleEngine, team_records: dict[str, tuple[int, int, int]]) -> tuple[int, int, int] | None:
    all_metrics = stats["metrics"]["all"]
    clean = re.sub(r"\*|`|\bGlobal\b|\bMega\b|\bLead\b", "", label, flags=re.I).strip(" :|. ")
    clean = re.sub(r"^.*?:\s*", "", clean).lstrip("-• ").strip()
    in_leads = section.startswith("Leads")   # en esa sección "A + B" es la pareja de apertura, no un core
    if "lead" in label.casefold() or in_leads:
        lead_label = re.split(r"\blead\b", label, flags=re.I)[-1].strip(" :*`-.")
        names = re.split(r"\s*\+\s*", lead_label)
        if len(names) == 2:
            names = [_canonical(engine, name) or name for name in names]
            key = " · ".join(sorted(names))
            for row in all_metrics.get("leads", []):
                if row["key"] == key:
                    return row["w"], row["l"], row["n"]
    core = None if in_leads else _core_record(label, all_metrics.get("core_cuts") or {}, engine)
    if core is not None:
        return core
    labels = set(re.findall(r"\bv\d+(?:-[A-Z])?\b", clean, re.I))
    if len(labels) == 1:
        team_record = team_records.get(next(iter(labels)).casefold())
        if team_record is not None:
            return team_record
    species = _canonical(engine, clean)
    if "Transformaciones" in section and (species or clean.casefold() == "ninguna"):
        base = engine.base_form_for_mega(species) or species if species else "ninguna"
        for row in all_metrics.get("transformations", []):
            if row["key"] == base:
                return row["w"], row["l"], row["n"]
    if species and "Bring" in section:
        entry = all_metrics.get("bring", {}).get(species, {}).get("entered")
        if entry:
            return entry["w"], entry["l"], entry["n"]
    if species and ("Derrotas" in section or "Meta" in section):
        selected = [match for match in stats.get("matches", []) if species in match.get("opp_team", [])]
        if field_index > 0 or "Meta" in section:
            selected = [match for match in selected if "Gardevoir" in match.get("my_team", [])]
        return _record(selected)
    return None


def _core_record(label: str, cuts: dict, engine: BattleEngine) -> tuple[int, int, int] | None:
    """Récord de una pareja propia citada como "A + B" (en el equipo; "entraron/campo" usa el corte del campo)."""
    if not cuts or not re.search(r"\+|\by\b", label):
        return None
    named = set(_subject_species(label, engine))
    for key, cut in cuts.items():
        pair = {_canonical(engine, name) or name for name in key.split("+")}
        if len(named) >= 2 and pair <= named:
            row = cut["entered" if re.search(r"entr|campo", label, re.I) else "team"]["with"]
            return row["w"], row["l"], row["n"]
    return None


def _subject_species(subject: str, engine: BattleEngine) -> list[str]:
    # Scan short spans because prose can insert typing or a colon after the species.
    out = []
    words = re.findall(r"[\wÀ-ÿ]+(?:[- ][\wÀ-ÿ]+)*", subject)
    for part in words:
        tokens = part.strip().split()
        start = 0
        while start < len(tokens):
            match = None
            for width in range(min(5, len(tokens) - start), 0, -1):
                candidate = _canonical(engine, " ".join(tokens[start:start + width]))
                if candidate:
                    match = candidate, width
                    break
            if match:
                out.append(match[0])
                start += match[1]
            else:
                start += 1
    return list(dict.fromkeys(out))


def _probe_gap(line: str, engine: BattleEngine) -> bool | None:
    """Return True when a named, reproducible gap is now closed."""
    folded = line.casefold()
    try:
        if "arena" in folded and "spd" in folded and "roca" in folded:
            attacker = engine.create_pokemon("Mega Gardevoir", ability="Pixilate",
                                             nature=nature_modifiers("Timid"),
                                             stat_points={"hp": 2, "spa": 32, "spe": 32})
            target = engine.create_pokemon("Mega Tyranitar", ability="Sand Stream",
                                           nature=nature_modifiers("Adamant"),
                                           stat_points={"hp": 17, "atk": 17, "spe": 32})
            clear = engine.damage(attacker, target, "Hyper Voice")
            sand = engine.damage(attacker, target, "Hyper Voice", context=BattleContext(weather="sand"))
            return sand["high"] < clear["high"] and bool(sand["weather_rules"])
        if "intimidate" in folded and "defiant" in folded:
            source = engine.create_pokemon("Incineroar", ability="Intimidate")
            target = engine.create_pokemon("Kingambit", ability="Defiant")
            state = DoublesState((SideState(active=[source]), SideState(active=[target])))
            state.apply_switch_in_ability(0, 0)
            return state.sides[1].active[0].attack_stage == 1
        if "rising voltage" in folded:
            user = next(name for name, pool in engine.moves.items()
                        if name in engine.pokemon and "Rising Voltage" in pool)
            result = engine.damage(engine.create_pokemon(user), engine.create_pokemon("Blastoise"),
                                   "Rising Voltage", context=BattleContext(terrain="electric"))
            return result["power"] == 140 and "rising_voltage_grounded_target" in result["terrain_move_rules"]
    except (ValueError, StopIteration, KeyError):
        return None
    return None


def audit_document(document: str, stats: dict, engine: BattleEngine,
                   meta: dict | None = None) -> dict[str, Any]:
    """Return line-addressed findings; never change the document or source data."""
    lines = document.splitlines()
    findings: list[dict[str, Any]] = []
    unverifiable: list[dict[str, Any]] = []
    totals = stats["totals"]
    current_section = ""
    sections: list[str] = []
    for line in lines:
        if line.startswith("## "):
            current_section = _section(line)
        sections.append(current_section)

    def add(severity: str, code: str, number: int, message: str, *, actual: Any = None,
            expected: Any = None) -> None:
        findings.append({"severity": severity, "code": code, "line": number, "message": message,
                         "actual": actual, "expected": expected})

    header = next(((i, line) for i, line in enumerate(lines, 1) if "n analizado:" in line), None)
    if header is None:
        add("error", "header_missing", 1, "Falta la cabecera con n, récord y nuevas")
    else:
        number, line = header
        checks = ((r"n analizado:\s*(\d+)", totals["n"], "n"),
                  (r"récord:\s*(\d+)-(\d+)", (totals["w"], totals["l"]), "récord"),
                  (r"nuevas(?: en esta revisión)?:\s*(\d+)", totals["new"]["n"], "nuevas"))
        for pattern, expected, name in checks:
            match = re.search(pattern, line, re.I)
            if not match:
                add("error", "header_field_missing", number, f"Falta {name} en la cabecera")
                continue
            actual = tuple(map(int, match.groups())) if len(match.groups()) > 1 else int(match[1])
            if name == "nuevas" and expected == 0:
                # Tras --commit-state STATS.json cuenta 0 nuevas; el documento conserva las de su revisión.
                unverifiable.append({"line": number, "claim": f"nuevas: {actual}",
                                     "context": "STATS.json ya confirmó el estado (0 nuevas)"})
                continue
            if actual != expected:
                add("error", "header_mismatch", number, f"Cabecera: {name} no coincide con STATS.json",
                    actual=actual, expected=expected)

    by_day = stats["metrics"]["all"].get("by_day", {})
    seen_days = set()
    for number, (line, section) in enumerate(zip(lines, sections), 1):
        if not _in_section(section, "Récord por día"):
            continue
        match = DAY.match(line)
        if not match:
            continue
        date, n, w, l = match.groups()
        seen_days.add(date)
        expected = by_day.get(date)
        actual = {"n": int(n), "w": int(w), "l": int(l)}
        if expected is None or actual != {k: expected[k] for k in ("n", "w", "l")}:
            add("error", "day_mismatch", number, f"Récord diario {date} no coincide", actual=actual,
                expected={k: expected[k] for k in ("n", "w", "l")} if expected else None)
    for date in sorted(set(by_day) - seen_days):
        add("error", "day_missing", 1, f"Falta el día {date} en la tabla", expected=by_day[date])

    compositions = stats["metrics"]["all"].get("compositions", [])
    expected_comp = {_team_signature(engine, row["key"]): row for row in compositions}
    found_comp = set()
    team_labels: dict[str, int] = {}
    team_records: dict[str, tuple[int, int, int]] = {}
    for number, (line, section) in enumerate(zip(lines, sections), 1):
        if not _in_section(section, "Composiciones") or not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        key = _row_key(engine, cells[0]) if len(cells) >= 3 else None
        if key is None or not cells[1].isdigit():
            continue
        signature = _team_signature(engine, key)
        if signature is None:
            add("aviso", "composition_unresolved", number, "No se pudo resolver una composición", actual=cells[0])
            continue
        found_comp.add(signature)
        if len(cells) > 3:
            for label in cells[3].split("/"):
                team_labels[label.strip().casefold()] = expected_comp.get(signature, {}).get("n", 0)
                row = expected_comp.get(signature)
                if row is not None:
                    for version in re.findall(r"\bv\d+(?:-[A-Z])?\b", label, re.I):
                        team_records[version.casefold()] = row["w"], row["l"], row["n"]
        record = re.match(r"(\d+)-(\d+)", cells[2])
        actual = (int(cells[1]), int(record[1]), int(record[2])) if record else None
        expected = expected_comp.get(signature)
        wanted = (expected["n"], expected["w"], expected["l"]) if expected else None
        if actual != wanted:
            add("error", "composition_mismatch", number, "Composición ausente o récord desactualizado",
                actual=actual, expected=wanted)
    for signature, row in expected_comp.items():
        if signature and row["n"] >= 4 and signature not in found_comp:
            add("error", "composition_missing", 1, "Falta una composición con n≥4",
                expected={"species": list(signature), "n": row["n"], "w": row["w"], "l": row["l"]})

    move_names = {move for pool in engine.moves.values() for move in pool if len(move) >= 6}
    for number, (line, section) in enumerate(zip(lines, sections), 1):
        historical = section.startswith(HISTORICAL_SECTIONS)
        if historical:
            continue
        for field_index, match in enumerate(RECORD.finditer(line)):
            w, l = int(match[1]), int(match[2])
            n = int(match[3] or match["inline"])
            if w + l != n:
                add("error", "record_arithmetic", number, "El récord no suma n", actual=(w, l, n))
            if match["inline"]:
                unverifiable.append({"line": number, "claim": match.group(), "context": "récord dentro de otro"})
                continue
            if _in_section(section, "Récord por día") or _in_section(section, "Composiciones"):
                continue
            if _is_scoped(line, lines[number - 2] if number > 1 else "", match.start()):
                unverifiable.append({"line": number, "claim": match.group(), "context": "récord acotado al núcleo"})
                continue
            prefix = line[:match.start()].split("·")[-1].split("|")[-1].strip()
            if not prefix and line.startswith("|"):
                prefix = line.strip("|").split("|")[0].strip()
            expected = _metric_for_claim(prefix, section, field_index, stats, engine, team_records)
            if expected is None:
                unverifiable.append({"line": number, "claim": match.group(), "context": prefix.strip()[-90:]})
            elif (w, l, n) != expected:
                add("error", "record_mismatch", number, "Récord citado no coincide con STATS.json",
                    actual=(w, l, n), expected=expected)

        if re.search(r"\b(?:0 partidas|sin partidas|sin datos)\b", line, re.I) and not re.search(r"sin datos con\b", line, re.I):
            for label, n in team_labels.items():
                if label and n > 0 and re.search(rf"(?<!\w){re.escape(label)}(?!\w)", line, re.I):
                    add("obsoleto", "played_team_marked_unplayed", number,
                        f"{label} figura sin partidas, pero su composición registra {n}",
                        actual="sin partidas", expected=n)
                    break

        for claim in TYPE_CLAIM.finditer(line):
            kind = claim["claim"].casefold()
            attack_type = TYPES_ES[claim["type"].casefold()]
            for species in _subject_species(claim["subject"], engine):
                value = engine.type_effectiveness(attack_type, species)
                valid = value == 0 if "inmune" in kind else value > 1 if "débil" in kind or "debil" in kind else 0 < value < 1
                if not valid:
                    add("error", "type_claim_false", number,
                        f"{species}: afirmación de {kind} {claim['type']} falsa; efectividad {value:g}",
                        actual=kind, expected=value)

        if PERCENT.search(line) and any(move in line for move in move_names):
            nearby = " ".join(lines[max(0, number - 2):min(len(lines), number + 1)]).casefold()
            if not any(mark in nearby for mark in ("asumido", "motor", "a mano", "fuente", "frecuencia", "uso")):
                add("aviso", "damage_source_missing", number,
                    "Porcentaje de daño sin marca de motor, supuesto, cálculo manual o fuente")

        if section == "Huecos" and line.lstrip().startswith("-"):
            closed = _probe_gap(line, engine)
            if line.lstrip(" -").startswith("**Cerrado"):
                # Antecedente ya marcado como cerrado: no es obsoleto; solo se confirma.
                if closed is True:
                    add("info", "gap_closed_confirmed", number, "Hueco cerrado: el motor lo sigue resolviendo")
            elif closed is True:
                add("obsoleto", "gap_resolved", number, "Hueco reproducido: el motor ya lo resuelve")
            elif closed is None:
                unverifiable.append({"line": number, "claim": "hueco", "context": line.strip()[:120]})

    if meta is not None:
        expected_meta = meta.get("metrics", {}).get("results", {}).get("teams")
        if isinstance(expected_meta, int):
            for number, line in enumerate(lines, 1):
                if sections[number - 1] == "Meta":
                    match = re.search(r"(\d+) equipos de resultados", line)
                    if match and int(match[1]) != expected_meta:
                        add("error", "meta_count_mismatch", number,
                            "Total de resultados externos no coincide con META.json",
                            actual=int(match[1]), expected=expected_meta)

    audit_rows = [(number, line) for number, (line, section) in enumerate(zip(lines, sections), 1)
                  if section == "Registro de auditoría" and re.match(r"^\|\s*\d{4}-\d{2}-\d{2}\s*\|", line)]
    if not audit_rows:
        add("error", "audit_log_missing", len(lines) or 1, "Falta una fila en el registro de auditoría")
    else:
        number, line = audit_rows[-1]
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        match = re.match(r"(\d+)-(\d+)", cells[2]) if len(cells) > 2 else None
        actual = (int(cells[1]), int(match[1]), int(match[2])) if match and cells[1].isdigit() else None
        expected = (totals["n"], totals["w"], totals["l"])
        if actual != expected:
            add("error", "audit_log_mismatch", number, "Última fila de auditoría no coincide con totales",
                actual=actual, expected=expected)

    counts = {severity: sum(item["severity"] == severity for item in findings)
              for severity in ("error", "obsoleto", "aviso")}
    return {"counts": counts, "findings": findings, "unverifiable": unverifiable,
            "stats_totals": totals}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--regulation", required=True, help="ID de data/replay_profiles")
    parser.add_argument("--profiles-dir", type=Path, default=PROFILES_DIR,
                        help="carpeta de perfiles (por defecto data/replay_profiles; igual que replay_stats.py)")
    parser.add_argument("--doc", type=Path, help="documento de hallazgos (por defecto, findings_doc)")
    parser.add_argument("--json", type=Path, help="salida (por defecto <folder>/replays/AUDIT.json)")
    args = parser.parse_args(argv)
    try:
        profile = load_profile(args.regulation, args.profiles_dir)
    except ValueError as error:   # perfil inexistente o inválido: mensaje claro, código != 0
        parser.exit(2, f"error: {error}\n")
    doc_path = args.doc or ROOT / profile["findings_doc"]
    stats_path = ROOT / profile["folder"] / "replays" / "STATS.json"
    meta_path = ROOT / profile["meta_dir"] / "META.json"
    out_path = args.json or ROOT / profile["folder"] / "replays" / "AUDIT.json"
    if not stats_path.exists():
        parser.exit(2, f"error: falta {stats_path}; genéralo con "
                       f"python -X utf8 tools/replay_stats.py --regulation {profile['regulation_id']} --player <nick>\n")
    if not doc_path.exists():
        parser.exit(2, f"error: falta el documento de hallazgos {doc_path}\n")
    stats = json.loads(stats_path.read_text(encoding="utf-8"))
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else None
    result = audit_document(doc_path.read_text(encoding="utf-8"), stats,
                            BattleEngine.for_regulation(profile["regulation_id"]), meta)
    result["sources"] = {"document": str(doc_path), "stats": str(stats_path),
                         "meta": str(meta_path) if meta is not None else None}
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    counts = result["counts"]
    print(f"{profile['regulation_id']}: {counts['error']} errores, {counts['obsoleto']} obsoletos, "
          f"{counts['aviso']} avisos; {len(result['unverifiable'])} no verificables → {out_path}")
    for finding in result["findings"][:10]:
        print(f"  L{finding['line']} [{finding['severity']}] {finding['message']}")
    return 1 if counts["error"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
