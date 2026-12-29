# VGC Engine

[Español](README.es.md)

A local analysis engine for **Pokémon Champions VGC** (doubles): damage rolls and KO chances, Speed tiers and turn order,
team legality per regulation, Stat Point benchmarks and replay statistics. Use it from Python, from the command line or
from an AI assistant through its MCP server.

> **Beta.** Common single hits are the reliable part. Battle sessions, two-turn distributions and team reports still give
> wrong results in known cases. Read [Known issues](docs/KNOWN_ISSUES.md) before relying on a number.

## Install

Python 3.10 or later.

```bash
git clone https://github.com/diegovega9121/vgc-engine.git
cd vgc-engine
pip install -r requirements.txt
```

`vgc_engine/` itself uses only the standard library. The dependencies are for the MCP server, the scrapers and the tests.

## Example

Mega Gardevoir's Hyper Voice into a specially defensive Incineroar:

```python
from vgc_engine import BattleEngine

engine = BattleEngine.for_regulation("REG_M_D")
gardevoir = engine.mega_evolve(engine.create_pokemon(
    "Gardevoir", item="Gardevoirite", nature="Modest",
    stat_points={"hp": 2, "spa": 32, "spe": 32}))
incineroar = engine.create_pokemon(
    "Incineroar", ability="Intimidate", item="Sitrus Berry", nature="Careful",
    stat_points={"hp": 32, "def": 2, "spd": 32})

hit = engine.damage(gardevoir, incineroar, "Hyper Voice")
print(hit["low"], hit["high"], hit["hp"])   # 69 82 202
print(hit["limitations"])                   # effects the engine recognised but did not apply
```

Champions uses Stat Points (66 per Pokémon, 32 per stat) instead of EVs, IVs and levels.

## MCP server

```bash
python tools/mcp_server.py
```

It runs over stdio and exposes damage, Speed, movepool, team validation and planning tools. Setup and the full tool list
are in [docs/MCP_SETUP.md](docs/MCP_SETUP.md) (Spanish).

## Regulations

M-B, M-C and M-D are included. A regulation is data, not code: `data/regulations/<id>.json` declares its catalogs, bans
and balance changes. The one in force is chosen by date; set `VGC_REGULATION=REG_M_C` to override it for
`tools/champcalc.py`.

## Your own replays

Put your Showdown replays in `reg-m-d/replays/`. Git ignores the `reg-m-*/` folders, so they stay on your machine.

```bash
python -X utf8 tools/replay_stats.py --regulation REG_M_D --player <your-showdown-name>
```

## Documentation

- [Architecture](docs/ARCHITECTURE.md)
- [Battle mechanics](docs/BATTLE_MECHANICS.md)
- [Known issues](docs/KNOWN_ISSUES.md)
- [Damage audit](docs/DAMAGE_AUDIT.md) and [public replays](docs/SHOWDOWN_REPLAYS.md) (Spanish)

## Tests

```bash
python -X utf8 -m pytest -q
```

## License and credits

Code under the [MIT license](LICENSE). Mechanics data comes from Pokémon Showdown, and catalogs from Serebii, GameWith and
Game8: see [THIRD_PARTY.md](THIRD_PARTY.md). Unofficial fan project, not affiliated with Nintendo, The Pokémon Company or
GAME FREAK.
