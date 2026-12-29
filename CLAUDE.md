# CLAUDE.md

This is the primary entry point for any coding agent in this repository. The live
architecture contract is `docs/ARCHITECTURE.md`; MCP setup and tools are in
`docs/MCP_SETUP.md`; modeled mechanics and limitations are in
`docs/BATTLE_MECHANICS.md`; open defects are in `docs/KNOWN_ISSUES.md`.
Replay analyses and team proposals are evidence, not executable rules. When sources disagree, use current code and tests, then operational JSON,
then consumed catalogs, then current documentation.

## What this is

A local analysis engine for **Pokémon Champions VGC**: damage calculation, stats, Speed
tiers and per-regulation team legality, plus scrapers that build the catalogs and an MCP
server (`stdio`) that exposes it all to a Claude session. Python, stdlib-only core;
integration adapters use `requests`, `bs4`, `pydantic`, `mcp.server.fastmcp`.

Dependencies are declared in `requirements.txt`: `pip install -r requirements.txt`
(runtime: `mcp[cli]`, `pydantic`, `requests`, `beautifulsoup4`; test runner: `pytest`).

The MCP adapter and tests that import it require `pydantic` and the FastMCP version pinned in
`requirements.txt`.

## Commands

```powershell
python -X utf8 -m pytest -q                        # complete local regression suite
python -X utf8 -m pytest -q tests/test_multi_hit.py # one module

python tools/scrape_regulation.py validate REG_M_C # check declaration + catalog paths
python tools/scrape_regulation.py catalog REG_M_C  # roster/items/abilities from source
python tools/scrape_regulation.py movesets REG_M_C # Serebii movesets (resumable)
python -X utf8 tools/scrape_battle_mechanics.py    # refresh global mechanics catalog
python tools/scrape_meta_teams.py REG_M_B
python tools/scrape_victory_road_teams.py REG_M_C   # VR September Challenge #2
python tools/scrape_vgcpaste_teams.py REG_M_C       # VGCPastes sheet + PokéPaste links
python tools/scrape_showdown_replays.py REG_M_C     # public third-party replays (docs/SHOWDOWN_REPLAYS.md)
python tools/replay_report.py [--dir reg-m-c/replays --player <user> --force]
python -X utf8 tools/replay_stats.py [--regulation REG_M_C] --player <user> --tz -5   # STATS.json/.md
python -X utf8 tools/replay_stats.py --regulation REG_M_C --opp-window 70 --trend-window 0 --trait Gholdengo
python -X utf8 tools/replay_stats.py --propose-profile REG_M_B   # draft profile, writes nothing
python -X utf8 tools/meta_stats.py --regulation REG_M_C           # META.json/.md in meta_dir
python -X utf8 tools/damage_audit.py --regulation REG_M_C --player <user>   # DAMAGE_AUDIT.json/.md (docs/DAMAGE_AUDIT.md)
python tools/mcp_server.py                         # MCP over stdio (see docs/MCP_SETUP.md)
```

`damage_audit.py` reconciles every direct hit of the player's replays with `BattleEngine.damage()` and deduces
the compatible rival spreads; method, rounding of rival percentages and limits are in `docs/DAMAGE_AUDIT.md`
(MCP: `vgc_reconcile_hit`, `vgc_damage_audit`, both read-only).
`replay_stats.py` writes the opening lead pair and its win/loss record by Mega used.
`tools/findings_audit.py --regulation <ID>` genera `AUDIT.json`; la skill `vgc-findings-audit` corrige y verifica `findings_doc` al final de `vgc-replays`.
`tools/team_report.py --regulation <ID> --team <ruta.md>` genera un JSON auditable; la skill independiente `vgc-team-report` escribe y verifica el informe dentro del `.md` entre marcadores `<!-- team-report:start ... -->` y `<!-- team-report:end -->`.
`--opp-window N` (default 70) bounds rival moves, revealed items and abilities; Trace copies are excluded.
`--trend-window N` groups rival species and Megas into chronological windows; `0` (default) uses two halves and reports the difference.
Repeat `--trait Species` for with/without records overall and for the latest composition.
Repeat `--core "A+B"` (two own species) for records with/without the pair in the team and on the field, plus its Mega and lead split; `findings_audit.py` checks "A + B" claims against it.
Own forfeits include opponent, composition and turn, plus a turn distribution.

Scrapers need network (Serebii/GameWith block cloud proxies — run them on this machine).
Use `-X utf8` on Windows for anything that writes Markdown with accented names.

External sources are declared in `data/meta_sources/*.json` (Showdown replays, VGCPastes,
Victory Road). Public replays land in `reg-m-*/replays/json/`; they are not the user's games and
`replay_stats.py` does not count them.

Replay/meta analysis is driven by per-regulation profiles in `data/replay_profiles/<ID>.json`
(format prefix, folders, transformation type) and by the project skills in `.claude/skills/`
(`vgc-replays` orchestrates, `vgc-meta` contrasts external meta, `vgc-calc` owns engine calculations).

For ad-hoc calculation: set `VGC_REGULATION=REG_M_B|REG_M_C|REG_M_D` (default: the regulation in force
by its `valid_from`/`valid_to` dates, `REG_M_D` since 2 Dec 2026 02:00 UTC) then
import `tools/champcalc.py`, which exposes `PK`, `MV`, `Mon`, `stat`, `eff`, `dmg`.

## Architecture: the one rule

**`vgc_engine/` must never branch on a regulation ID.** Regulations are data:
`data/regulations/<id>.json` (schema version 1) declares catalog paths, bans, limits,
balance overrides, source URLs and scraper profile. `RegulationRepository` validates and
loads it; `BattleEngine.for_regulation(id)` applies power/PP overrides and strips banned
moves from movepools at load time, so `damage()` never needs to know which regulation it
is in. Adding a regulation = adding a JSON file (+ a scraper adapter only if the upstream
source format is new). See `docs/ARCHITECTURE.md`.

Layers:

| Layer | Role |
| --- | --- |
| `data/regulations/*.json` | Legality policy, catalog paths, provenance. Authoritative over mechanics. |
| `data/battle_mechanics/pokemon_showdown.json` | Baseline move/ability/weight metadata scraped from Showdown. `champions_overlay.json` merges the Champions mod's flags, accuracy and secondary chances on top (pinned commit, `--champions-overlay`). |
| `data/battle_mechanics/engine_rules.json` | Declarative effect rules (see below). |
| `vgc_engine/` | Domain: `battle.py` (parsers, `Pokemon`, `BattleEngine.damage`), `damage_math.py` (4096 modifiers, pokeRound, 16 rolls), `distribution.py` (exact KO/HP distributions with `Fraction`), `turn_distribution.py` (exact doubles turn, `vgc_turn_outcomes`), `builds.py` (Stat Points, natures; the 25-nature table is `data/battle_mechanics/natures.json`; `create_pokemon` takes a nature name or dict, invalid names raise `InvalidNature`), `context.py` (`BattleContext`), `mechanics.py`, `team_rules.py`, `speed.py`, `turn_state.py` (doubles switch state), `session.py`/`session_store.py` (in-memory battle sessions), `regulations.py`, `replay_state.py`, `damage_observation.py`/`damage_reconcile.py` (observed-hit reconciliation), `species_names.py`, `errors.py` (typed errors with a `code`), `replay_profiles.py`, `analysis/` (pure team analysis: `calc.py`, `team.py` matrices and Stat Point benchmarks, `bring.py` Bring 6 / Pick 4). |
| `vgc_engine/scrapers/` | Source adapters, regulation-agnostic, with resumable JSON checkpoints. |
| `tools/` | Adapters: MCP server, CLI scrapers, replay/meta/team reports, `champcalc` facade. No mechanics or pure analysis here; `team_report.py`/`replay_stats.py` re-export the functions now in `vgc_engine/analysis/` and `vgc_engine/replay_profiles.py`. |
| `data/catalogs/reg_m_*/` | Per-regulation Markdown catalogs: roster, movesets and items (engine input). |
| `reg-m-*/` | The user's own `equipos/`, `replays/` and `teams-meta/`. Never engine input, never published. |

The report CLIs take the Showdown user from `--player` or `VGC_PLAYER`.

## Declarative effects, not code branches

New ability/item damage behavior goes into `data/battle_mechanics/engine_rules.json`, not
into `damage()`. Main rule families: `ability_move_rules` (type/power changes),
`item_damage_rules` (all 18 reducing Berries), `defender_ability_rules`,
`attacker_ability_damage_rules`/`attacker_item_damage_rules` (Tough Claws, Life Orb, type items…),
`unmodeled_effects` (recognized but not applied → `limitations` in the result),
`multi_hit_power_rules`, `weight_power_rules`, `charge_move_rules`, `entry_weather_rules`
and the session families (seeds, Sitrus, White Herb, Air Balloon, terrain priority block,
stat-drop reactions). `self_boost_rules` is currently empty: charge boosts live in
`charge_move_rules`. The full list is the top-level keys of `engine_rules.json`; behaviour
is documented in `docs/BATTLE_MECHANICS.md`. Each rule has a `priority`, a `match` on
baseline move metadata (type, flags such as `contact`/`sound`/`pulse`/`slicing`,
secondary effects) and a multiplier. `damage()` returns the applied-rule trace
(`item_damage_rules`, `defender_ability_rules`, `applied_damage_rules`, selected
attacker/defender Abilities, and self-boost traces) — keep that auditability when extending it.

Every roster Ability must be classified in `engine_rules.json` (a rule family, `code_abilities`,
`unmodeled_effects` or `out_of_calc_abilities`); `tests/test_ability_coverage.py` fails otherwise. A new Ability
gets a rule if it changes a stateless hit, or a warning in `unmodeled_effects` — never silence.

The calculator is **stateless**: effects needing tera/turn state (Tera Shell, Wonder Guard,
Protosynthesis) are deliberately not approximated; ally effects are applied only when the caller
passes them (`ally_abilities`, `defender_ally_abilities` for Friend Guard). `defender_current_hp` is how
callers signal non-full HP for Multiscale-family rules. See `docs/BATTLE_MECHANICS.md`.

## Markdown catalogs are a strict format

`_read_roster`, `_read_movesets` and `_read_items` in `vgc_engine/battle.py` parse pipe
tables and raise on malformed rows: roster lines start with `| #` and need exactly 13
cells; item lines need 5 cells and unique names after `mechanic_id()` normalization
(which folds typographic apostrophes); movesets are `## Name (#dex)` sections with
Spanish header rows (`Movimiento`) skipped. Hand-editing these files is easy to get
wrong — prefer regenerating via the scrapers. They keep game facts only: never store the
source sites' own descriptions.

## Champions is not mainline Pokémon

Stats use Stat Points, not EVs/IVs/levels: `hp = base + 75 + points`,
others = `floor((base + 20 + points) * nature)`. Teams get `STAT_POINT_BUDGET = 66` with
`STAT_POINT_CAP = 32` per stat (`vgc_engine/builds.py`). Don't port mainline formulas.

There is no Terastallization in Champions yet (it is planned). It is regulation policy:
`allow_tera` in `data/regulations/<id>.json`, absent = `false`, and no regulation declares it,
so the engine rejects Tera input. When Tera ships, enable it in the new regulation's JSON.
Team size and how many are brought are also policy: optional `team_size` (default 6) and
`select_count` (default 4).

## Conventions

- Documentation mixes English and Spanish. Match the language of the file you edit.
  `CLAUDE.md` itself stays at repo root — Claude Code only reads it from there.
- Among MCP tools, only `vgc_scrape` and `vgc_refresh_battle_mechanics` write files;
  session tools mutate process-local state. CLI report tools write `STATS.*`, `META.*`,
  `DAMAGE_AUDIT.*` and `AUDIT.json`; `team_report.py` writes its block inside the team `.md`.
- Scraper caches (`.reg-*-cache.json`) and extracted replay `*.log` files are resumable
  caches, not sources — never treat them as authoritative output.
- Errors should stay actionable: misspelled names return near candidates, out-of-movepool
  vs. banned moves are reported distinctly, nonexistent vs. banned items likewise.
