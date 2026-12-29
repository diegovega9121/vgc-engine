"""Facts for choosing a battle subset from a regulation's Battle Team."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from itertools import combinations

from vgc_engine.analysis.calc import _calculation, _field_for
from vgc_engine.battle import BattleEngine, Pokemon, effectiveness_buckets
from vgc_engine.context import BattleContext
from vgc_engine.mechanics import mechanic_id
from vgc_engine.speed import effective_speed


@dataclass(frozen=True)
class BringMember:
    pokemon: Pokemon
    moves: tuple[str, ...]
    mega_form: str | None = None


def _active(engine: BattleEngine, member: BringMember) -> Pokemon:
    if member.mega_form or member.pokemon.name.startswith("Mega "):
        evolved = engine.mega_evolve(member.pokemon)
        if member.mega_form and evolved.name != member.mega_form:
            raise ValueError(f"{member.pokemon.name} cannot use Mega form {member.mega_form}")
        return evolved
    if member.pokemon.item:
        record = engine.items.get(mechanic_id(member.pokemon.item), {})
        if record.get("category") == "Mega Stone":
            return engine.mega_evolve(member.pokemon)
    return member.pokemon


def _reverse(context: BattleContext) -> BattleContext:
    updates = {}
    for field in ("tailwind", "paralyzed", "status", "attack_stage", "defense_stage",
                  "special_attack_stage", "special_defense_stage", "speed_stage"):
        updates[f"attacker_{field}"] = getattr(context, f"defender_{field}")
        updates[f"defender_{field}"] = getattr(context, f"attacker_{field}")
    for field in ("grounded", "tera_type"):
        updates[f"attacker_{field}"] = getattr(context, f"defender_{field}")
        updates[f"defender_{field}"] = getattr(context, f"attacker_{field}")
    # The declared screen protects the opponents; own-side screens are not part of this context.
    updates["defender_screen"] = False
    return replace(context, **updates)


def _pressure(engine: BattleEngine, attacker: BringMember, defender: BringMember,
              attacker_mon: Pokemon, defender_mon: Pokemon, context: BattleContext) -> dict:
    hp = defender_mon.stat("hp")
    calculations = [_calculation(engine, attacker_mon, defender_mon, move, context=context,
                                 screen=context.defender_screen, prefix="BRING")
                    for move in attacker.moves]
    valid = [row for row in calculations if row and not row.get("engine_gap")]
    best = max(valid, key=lambda row: (row["low_hp"], row["high_hp"]), default=None)
    return {
        "best_move": best["move"] if best else None,
        "best_low_hp": best["low_hp"] if best else 0,
        "best_high_hp": best["high_hp"] if best else 0,
        "best_pct_low": best["pct_low"] if best else 0.0,
        "best_pct_high": best["pct_high"] if best else 0.0,
        "guaranteed_ohko": any(row["ohko"] for row in valid),
        "possible_ohko": any(row["possible_ohko"] for row in valid),
        "guaranteed_2hko": any(row["low_hp"] * 2 >= hp
                                for row in valid),
        "possible_2hko": any(row["high_hp"] * 2 >= hp for row in valid),
        "unresolved_moves": [row["move"] for row in calculations if row and row.get("engine_gap")],
        "limitations": sorted({message for row in valid for message in row["limitations"]}),
    }


def _modes(engine: BattleEngine, members: list[BringMember], active: list[Pokemon],
           indices: tuple[int, ...]) -> list[str]:
    modes: set[str] = set()
    for index in indices:
        mon = active[index]
        moves = {mechanic_id(move) for move in members[index].moves}
        if "tailwind" in moves:
            modes.add("Tailwind")
        if "trickroom" in moves:
            modes.add("Trick Room")
        if "fakeout" in moves:
            modes.add("Fake Out")
        if moves.intersection({"followme", "ragepowder"}):
            modes.add("redirection")
        if mechanic_id(mon.ability) == "intimidate":
            modes.add("Intimidate")
        weather = engine.mechanics.resolve_entry_weather(mon.ability, mon.item)
        terrain = engine.mechanics.resolve_entry_terrain(mon.ability, mon.item)
        if weather:
            modes.add(f"weather:{weather['weather']}")
        if terrain:
            modes.add(f"terrain:{terrain['terrain']}")
    return sorted(modes)


def analyze_bring(engine: BattleEngine, members: list[BringMember], opponents: list[BringMember],
                  context: BattleContext | None = None, include_leads: bool = False) -> dict:
    """Compute matchup facts once, then reuse them for every legal selection."""
    count = engine.regulation.select_count
    if not count <= len(members) <= engine.regulation.team_size:
        raise ValueError(f"bring requires {count}..{engine.regulation.team_size} team members")
    if not opponents:
        raise ValueError("bring requires at least one opponent")
    names = [member.pokemon.name for member in members]
    threat_names = [member.pokemon.name for member in opponents]
    if len(set(names)) != len(names) or len(set(threat_names)) != len(threat_names):
        raise ValueError("bring requires distinct Pokemon names on each side")
    active = [_active(engine, member) for member in members]
    foes = [_active(engine, member) for member in opponents]
    for member, mon in (*zip(members, active), *zip(opponents, foes)):
        legal = engine.legal_moves(mon.name)
        if any(move not in legal for move in member.moves):
            raise ValueError(f"{mon.name} has a move outside its active catalog")

    outgoing, incoming, outspeeds = {}, {}, {}
    gaps: set[str] = set()
    effect_limitations: set[str] = set()
    for i, member in enumerate(members):
        for j, opponent in enumerate(opponents):
            field = context or _field_for(engine, active[i], foes[j], None)
            outgoing[i, j] = _pressure(engine, member, opponent, active[i], foes[j], field)
            incoming[i, j] = _pressure(engine, opponent, member, foes[j], active[i], _reverse(field))
            for direction, cell in (("own", outgoing[i, j]), ("opponent", incoming[i, j])):
                effect_limitations.update(cell["limitations"])
                for move in cell["unresolved_moves"]:
                    gaps.add(f"{direction} {move} vs {names[i]}/{threat_names[j]} could not be calculated")
            own_speed = effective_speed(active[i], weather=field.weather,
                                        tailwind=field.attacker_tailwind,
                                        paralyzed=field.attacker_paralyzed,
                                        speed_stage=field.attacker_speed_stage)
            foe_speed = effective_speed(foes[j], weather=field.weather,
                                        tailwind=field.defender_tailwind,
                                        paralyzed=field.defender_paralyzed,
                                        speed_stage=field.defender_speed_stage)
            outspeeds[i, j] = (own_speed < foe_speed if field.trick_room else own_speed > foe_speed)

    weaknesses = []
    for mon in active:
        buckets = effectiveness_buckets(mon.types)["weaknesses"]
        weaknesses.append(set(buckets["x2"] + buckets["x4"]))
    rows = []
    for indices in combinations(range(len(members)), count):
        threats = {}
        for j, name in enumerate(threat_names):
            threats[name] = {key: sum(bool(outgoing[i, j][key]) for i in indices)
                             for key in ("guaranteed_ohko", "possible_ohko", "guaranteed_2hko", "possible_2hko")}
            threats[name]["outspeeds"] = sum(outspeeds[i, j] for i in indices)
        common = Counter(kind for i in indices for kind in weaknesses[i])
        shared = {kind: [names[i] for i in indices if kind in weaknesses[i]]
                  for kind in sorted(common) if common[kind] >= 2}
        mega_candidates = [names[i] for i in indices if active[i].name.startswith("Mega ")]
        row = {
            "members": [names[i] for i in indices],
            "threats": threats,
            "unanswered": [name for name in threat_names if not threats[name]["possible_2hko"]],
            "incoming_ko_pressure": {names[i]: sum(incoming[i, j]["possible_ohko"] for j in range(len(opponents)))
                                     for i in indices},
            "outspeeds_count": sum(outspeeds[i, j] for i in indices for j in range(len(opponents))),
            "shared_weaknesses": shared,
            "mega_candidates": mega_candidates,
            "mega_conflict": engine.regulation.max_mega_count is not None and
                             len(mega_candidates) > engine.regulation.max_mega_count,
            "modes": _modes(engine, members, active, indices),
            "answered_threats": sum(bool(threats[name]["possible_2hko"]) for name in threat_names),
            "ohko_count": sum(threats[name]["guaranteed_ohko"] for name in threat_names),
        }
        if include_leads:
            row["leads"] = [{"members": [names[a], names[b]],
                             "ko_pressure": {name: {key: sum(outgoing[i, j][key] for i in (a, b))
                                                    for key in ("guaranteed_ohko", "possible_ohko",
                                                                "guaranteed_2hko", "possible_2hko")}
                                             for j, name in enumerate(threat_names)}}
                            for a, b in combinations(indices, 2)]
        rows.append(row)
    for row in rows:
        vector = (row["answered_threats"], row["ohko_count"], row["outspeeds_count"],
                  -len(row["shared_weaknesses"]))
        row["pareto"] = not any(
            all(other_value >= value for other_value, value in zip(other_vector, vector)) and
            other_vector != vector
            for other in rows if other is not row
            for other_vector in [(other["answered_threats"], other["ohko_count"],
                                  other["outspeeds_count"], -len(other["shared_weaknesses"]))]
        )
    # A selection whose Megas cannot all evolve is evaluated optimistically, so it never leads the list.
    rows.sort(key=lambda row: (row["mega_conflict"], -row["answered_threats"], -row["ohko_count"],
                               -row["outspeeds_count"], len(row["shared_weaknesses"]), row["members"]))
    return {
        "team_size": engine.regulation.team_size, "select_count": count,
        "ordering": "selections without mega_conflict first (their Megas are evaluated as if all could evolve), then answered_threats descending, guaranteed OHKO member-threat pairs descending, outspeeds pairs descending, shared weakness types ascending, member names ascending; pareto uses the same four metrics",
        "assumptions": ["Megas evaluated in Mega form when a matching Mega Stone or mega_form is declared",
                        "Every opponent build is treated as an independent threat at full HP",
                        "Without explicit context, entry weather and terrain are inferred separately for each pair",
                        "Speed ties do not count as outspeeding",
                        "A declared screen protects the opponents only; incoming hits assume no screen on the own side"],
        "limitations": ["Static one-on-one damage and Speed; no Protect, redirection, accuracy sequencing, or turn simulation",
                        "Two-hit KO counts use twice the single-hit range without intermediate effects",
                        *sorted(effect_limitations), *sorted(gaps)],
        "combinations": rows,
    }
