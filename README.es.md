# VGC Engine

[English](README.md)

Motor de análisis local para **Pokémon Champions VGC** (dobles): tiradas de daño y probabilidad de KO, Velocidad y orden
de turno, legalidad de equipos por regulación, repartos de Stat Points y estadísticas de replays. Se usa desde Python,
desde la línea de comandos o desde un asistente de IA con su servidor MCP.

> **Beta.** Lo fiable son los golpes individuales habituales. Las sesiones de batalla, las distribuciones de dos turnos y
> los informes de equipo aún fallan en casos conocidos. Lee los [problemas conocidos](docs/KNOWN_ISSUES.md) (en inglés)
> antes de fiarte de un número.

## Instalación

Python 3.10 o posterior.

```bash
git clone https://github.com/diegovega9121/vgc-engine.git
cd vgc-engine
pip install -r requirements.txt
```

`vgc_engine/` solo usa la biblioteca estándar. Las dependencias son para el servidor MCP, los scrapers y los tests.

## Ejemplo

Hyper Voice de Mega Gardevoir contra un Incineroar con defensa especial:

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
print(hit["limitations"])                   # efectos reconocidos que el motor no aplicó
```

Champions usa Stat Points (66 por Pokémon, 32 por estadística) en lugar de EV, IV y niveles.

## Servidor MCP

```bash
python tools/mcp_server.py
```

Funciona por stdio y ofrece herramientas de daño, Velocidad, movimientos, validación y planificación de equipos. La
configuración y la lista completa están en [docs/MCP_SETUP.md](docs/MCP_SETUP.md).

## Regulaciones

Incluye M-B, M-C y M-D. Una regulación son datos, no código: `data/regulations/<id>.json` declara sus catálogos,
prohibiciones y cambios de balance. La vigente se elige por fecha; `VGC_REGULATION=REG_M_C` la cambia para
`tools/champcalc.py`.

## Tus replays

Guarda tus replays de Showdown en `reg-m-d/replays/`. Git ignora las carpetas `reg-m-*/`, así que no salen de tu equipo.

```bash
python -X utf8 tools/replay_stats.py --regulation REG_M_D --player <tu-usuario-de-showdown>
```

## Documentación

- [Arquitectura](docs/ARCHITECTURE.md), [mecánicas](docs/BATTLE_MECHANICS.md) y
  [problemas conocidos](docs/KNOWN_ISSUES.md) (en inglés)
- [Conciliación de daño](docs/DAMAGE_AUDIT.md) y [replays públicos](docs/SHOWDOWN_REPLAYS.md)

## Tests

```bash
python -X utf8 -m pytest -q
```

## Licencia y créditos

Código con [licencia MIT](LICENSE). Los datos de mecánicas proceden de Pokémon Showdown, y los catálogos, de Serebii,
GameWith y Game8: consulta [THIRD_PARTY.md](THIRD_PARTY.md). Proyecto no oficial, sin relación con Nintendo, The Pokémon
Company ni GAME FREAK.
