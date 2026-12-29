#!/usr/bin/env python3
"""Build the damage-calc differential fixture (development only; needs Node + damage-calc outside the repo).

    python -X utf8 tools/dev/damage_calc_fixture.py generate scratch/scenarios.json
    node tools/dev/diff_eval.js <damage-calc dir> scratch/scenarios.json scratch/dc.json
    python -X utf8 tools/dev/damage_calc_fixture.py finalize scratch/scenarios.json scratch/dc.json

`finalize` writes tests/fixtures/damage_calc_rolls.json: inputs + the 16 rolls of @smogon/calc (Champions, gen 0),
so the test suite never needs Node. Reference commit: DAMAGE_CALC_COMMIT.
"""
from __future__ import annotations

import json
import random
import sys
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from vgc_engine.battle import BattleEngine  # noqa: E402
from vgc_engine.context import BattleContext  # noqa: E402
from vgc_engine.species_names import aliases_for  # noqa: E402

DAMAGE_CALC_COMMIT = "eb9c8c198f731a7ba12f1a2d0453d23e03b0869f"
FIXTURE = ROOT / "tests" / "fixtures" / "damage_calc_rolls.json"
REGULATIONS = ("REG_M_C", "REG_M_D")
NATURES = ["Adamant", "Modest", "Jolly", "Timid", "Bold", "Calm", "Hardy", "Brave", "Quiet"]
ITEMS = [None, None, None, "Life Orb", "Choice Band", "Choice Specs", "Expert Belt", "Assault Vest", "Charcoal",
         "Mystic Water", "Sitrus Berry", "Leftovers", "Black Glasses", "Miracle Seed", "Magnet", "Twisted Spoon"]
WEATHERS = [None, None, "rain", "sun", "sand", "snow"]
TERRAINS = [None, None, "electric", "grassy", "psychic", "misty"]
PROBES = ["none", "stab", "crit", "burn", "helping_hand", "screen", "rain_water", "sun_fire", "rain_fire",
          "terrain_boost", "life_orb", "type_item", "stage_plus2", "stage_minus1_def", "crit_stab_screen",
          "super_effective", "resisted", "spread"]
TYPE_ITEM = {"Fire": "Charcoal", "Water": "Mystic Water", "Grass": "Miracle Seed", "Electric": "Magnet",
             "Psychic": "Twisted Spoon", "Dark": "Black Glasses"}
SPREAD_TARGETS = {"allAdjacent", "allAdjacentFoes"}


def scenario_context(s: dict) -> BattleContext:
    phys = s["category"] == "Physical"
    stages = ({"attacker_attack_stage": s["a_stage"], "defender_defense_stage": s["d_stage"]} if phys else
              {"attacker_special_attack_stage": s["a_stage"], "defender_special_defense_stage": s["d_stage"]})
    return BattleContext(weather=s["weather"], terrain=s["terrain"], defender_screen=s["screen"],
                         attacker_status="brn" if s["burn"] else None, **stages)


def build(engine: BattleEngine, side: dict):
    return engine.create_pokemon(side["species"], stat_points=side["sp"], nature=side["nature"],
                                 item=side["item"], ability=side["ability"])


def engine_damage(engine: BattleEngine, s: dict) -> dict:
    return engine.damage(build(engine, s["attacker"]), build(engine, s["defender"]), s["move"],
                         context=scenario_context(s), critical=s["crit"], helping_hand=s["helping_hand"])


def _side(engine, mon, name, nature, sp):
    return {"species": name, "dc_names": sorted(aliases_for(name)) + [name], "nature": nature, "sp": sp,
            "item": mon.item, "ability": mon.ability,
            "stats": {k: mon.stat(k) for k in ("hp", "atk", "def", "spa", "spd", "spe")}}


def _sp(rng):
    pts, budget = {s: 0 for s in ("hp", "atk", "def", "spa", "spd", "spe")}, 66
    for stat in rng.sample(list(pts), 3):
        pts[stat] = min(32, rng.randint(0, budget))
        budget -= pts[stat]
    return pts


def _candidate(engine, rng, feature):
    species = [s for s in engine.pokemon if "Gourgeist" not in s and "Pumpkaboo" not in s]
    a_name, d_name = rng.choice(species), rng.choice(species)
    moves = [m for m, d in engine.moves.get(a_name, {}).items() if d["category"] != "Status" and d["power"]]
    spread_move = lambda m: engine.mechanics.move(m).get("target") in SPREAD_TARGETS
    mtype = lambda m: engine.moves[a_name][m]["type"]
    stab = lambda m: mtype(m) in engine.pokemon[a_name]["types"]
    filters = {
        "rain_water": lambda m: mtype(m) == "Water", "sun_fire": lambda m: mtype(m) == "Fire",
        "rain_fire": lambda m: mtype(m) == "Fire",
        "terrain_boost": lambda m: mtype(m) in ("Electric", "Grass", "Psychic"),
        "type_item": lambda m: mtype(m) in TYPE_ITEM, "spread": spread_move,
    }
    if feature != "random":
        moves = [m for m in moves if not spread_move(m) or feature == "spread"]
        moves = [m for m in moves if filters.get(feature, lambda m: True)(m)]
        wants_stab = feature in ("stab", "crit_stab_screen")
        moves = [m for m in moves if stab(m) == wants_stab or feature in ("super_effective", "resisted", "spread")]
    if not moves:
        return None
    move = rng.choice(moves)
    cat = engine.moves[a_name][move]["category"]
    phys = cat == "Physical"
    if feature == "burn" and not phys:
        return None
    a_nat, d_nat = rng.choice(NATURES), rng.choice(NATURES)
    a_sp, d_sp = _sp(rng), _sp(rng)
    abilities = lambda n: engine.pokemon[n].get("abilities") or [None]
    if feature == "random":
        a_item, d_item = rng.choice(ITEMS), rng.choice(ITEMS)
        weather, terrain = rng.choice(WEATHERS), rng.choice(TERRAINS)
        crit, burn = rng.random() < 0.2, phys and rng.random() < 0.1
        hh, screen = rng.random() < 0.15, rng.random() < 0.15
        a_stage, d_stage = rng.choice([0, 0, 0, 1, 2, -1]), rng.choice([0, 0, 0, 1, -1])
        a_abil, d_abil = rng.choice(abilities(a_name)), rng.choice(abilities(d_name))
    else:
        a_item = {"life_orb": "Life Orb", "type_item": TYPE_ITEM.get(engine.moves[a_name][move]["type"])}.get(feature)
        d_item = None
        weather = {"rain_water": "rain", "rain_fire": "rain", "sun_fire": "sun"}.get(feature)
        terrain = ({"Electric": "electric", "Grass": "grassy", "Psychic": "psychic"}.get(mtype(move))
                   if feature == "terrain_boost" else None)
        crit = feature in ("crit", "crit_stab_screen")
        burn = feature == "burn"
        hh = feature == "helping_hand"
        screen = feature in ("screen", "crit_stab_screen")
        a_stage = 2 if feature == "stage_plus2" else 0
        d_stage = -1 if feature == "stage_minus1_def" else 0
        # first listed ability; probes rely on effectiveness/feature filters below, not on ability choice
        a_abil, d_abil = abilities(a_name)[0], abilities(d_name)[0]
    try:
        att = engine.create_pokemon(a_name, stat_points=a_sp, nature=a_nat, item=a_item, ability=a_abil)
        dfn = engine.create_pokemon(d_name, stat_points=d_sp, nature=d_nat, item=d_item, ability=d_abil)
    except Exception:
        return None
    s = {"feature": feature, "attacker": _side(engine, att, a_name, a_nat, a_sp),
         "defender": _side(engine, dfn, d_name, d_nat, d_sp), "move": move, "category": cat,
         "weather": weather, "terrain": terrain, "crit": crit, "burn": burn, "helping_hand": hh,
         "screen": screen, "a_stage": a_stage, "d_stage": d_stage}
    try:
        r = engine_damage(engine, s)
    except Exception:
        return None
    if (r.get("fixed_damage_rule") or r["max_hits"] != 1 or r["min_hits"] != 1 or r["charging"]
            or r["low"] <= 0 or r["effectiveness"] == 0):
        return None
    eff = r["effectiveness"]
    if feature == "super_effective" and eff <= 1 or feature == "resisted" and eff >= 1:
        return None
    if feature not in ("random", "super_effective", "resisted") and eff != 1:
        return None
    if feature != "random" and r["applied_damage_rules"] and feature not in ("life_orb", "type_item"):
        return None   # probes isolate one variable: no incidental ability/item rule
    s["spread"] = bool(r["spread"])
    return s


def generate(out: Path, per_probe: int = 15, random_count: int = 200) -> None:
    warnings.simplefilter("ignore")
    scenarios = []
    for reg in REGULATIONS:
        engine = BattleEngine.for_regulation(reg)
        rng = random.Random(f"{reg}-20261203")
        for feature in PROBES + ["random"]:
            target = random_count if feature == "random" else per_probe
            got = tries = 0
            while got < target and tries < target * 300:
                tries += 1
                s = _candidate(engine, rng, feature)
                if s:
                    s.update(id=len(scenarios), reg=reg)
                    scenarios.append(s)
                    got += 1
    out.write_text(json.dumps(scenarios, ensure_ascii=False), encoding="utf-8")
    print("scenarios", len(scenarios))


def finalize(scenarios_path: Path, dc_path: Path, out: Path = FIXTURE) -> None:
    scenarios = {s["id"]: s for s in json.loads(scenarios_path.read_text(encoding="utf-8"))}
    kept, dropped = [], {}
    for r in json.loads(dc_path.read_text(encoding="utf-8")):
        s = scenarios[r["id"]]
        reason = (r.get("error") and "dc_error") or (r.get("dc_rolls") is None and "dc_multihit") or (
            any(r["dc_stats"][side][k] != s[side]["stats"][k] for side in ("attacker", "defender")
                for k in s[side]["stats"]) and "stats_differ")
        if reason:
            dropped[reason] = dropped.get(reason, 0) + 1
            continue
        s = dict(s, dc_rolls=sorted(r["dc_rolls"]), dc_desc=r["dc_desc"])
        for side in ("attacker", "defender"):
            s[side] = {k: v for k, v in s[side].items() if k != "dc_names"}
        kept.append(s)
    out.write_text(json.dumps({"damage_calc_commit": DAMAGE_CALC_COMMIT, "scenarios": kept},
                              ensure_ascii=False, indent=0), encoding="utf-8")
    print("kept", len(kept), "dropped", dropped)


if __name__ == "__main__":
    command, *args = sys.argv[1:]
    if command == "generate":
        generate(Path(args[0]), *map(int, args[1:]))
    elif command == "finalize":
        finalize(Path(args[0]), Path(args[1]), Path(args[2]) if len(args) > 2 else FIXTURE)
    else:
        raise SystemExit("Use generate SCENARIOS [PER_PROBE RANDOM_COUNT] or finalize SCENARIOS ORACLE [FIXTURE]")
