# VGC Engine architecture

This is the current architecture contract. `CLAUDE.md` is the agent entry point;
`MCP_SETUP.md` covers MCP, `BATTLE_MECHANICS.md` covers modeled mechanics, `DAMAGE_AUDIT.md`
covers observed-damage reconciliation. Open defects are listed in [Known issues](KNOWN_ISSUES.md).

## Boundary

`vgc_engine/` contains game mechanics and knows no regulation IDs.  Each
regulation is declared in `data/regulations/<id>.json`, which provides the
legality policy, balance overrides, sources, and paths to its catalogs.

| Layer | Responsibility |
| --- | --- |
| `data/regulations/` | Declarative legality, bans, limits, sources, and regulation-specific catalog paths. |
| `data/battle_mechanics/` | Global baseline metadata and declarative engine-effect rules for moves and abilities. |
| `vgc_engine/regulations.py` | Schema validation and regulation lookup. |
| `vgc_engine/battle.py` | Stats, type effectiveness, regulation catalog loading, and damage. |
| `vgc_engine/damage_math.py` and `vgc_engine/distribution.py` | Staged damage rounding and exact single-action damage and HP distributions. |
| `vgc_engine/turn_distribution.py` | Read-only one- or two-turn doubles analysis with explicit unsupported transitions. |
| `vgc_engine/builds.py` | Champions Stat Point checks and nature modifiers. |
| `vgc_engine/context.py` | Validated public field state shared by damage and turn order. |
| `vgc_engine/turn_state.py` | Active/reserve state and declarative entry stat drops with reactions. |
| `vgc_engine/session.py` | Identified in-memory battle timeline: teams, field, turn counter, and event history. |
| `vgc_engine/session_store.py` | Process-local LRU session registry; no durable storage. |
| `vgc_engine/replay_state.py` | Public state reconstructed from Showdown logs. |
| `vgc_engine/damage_observation.py` | Extracts observed hits (actor, target, HP before/after, field) from replay logs. |
| `vgc_engine/damage_reconcile.py` | Compares observed hits with `BattleEngine.damage()` and deduces compatible rival spreads. |
| `vgc_engine/species_names.py` | Showdown and source-name aliases for roster forms. |
| `vgc_engine/mechanics.py` | Global move/ability metadata and declarative type-changing ability rules. |
| `vgc_engine/speed.py` | Effective Speed, Speed-tier ranking and turn order for 2–4 actives (`order_actions`: priority, Speed, Trick Room, ties). |
| `vgc_engine/team_rules.py` | Species Clause, Item Clause, team size, Mega, Paradox, and restricted checks. |
| `vgc_engine/errors.py` | Typed errors (`VGCError` subclasses of `ValueError`) carrying a machine-readable `code` and near `candidates`. |
| `vgc_engine/replay_profiles.py` | Loads `data/replay_profiles/<ID>.json` for reports and the MCP. |
| `vgc_engine/analysis/` | Team analysis without file I/O. `calc.py` shares calculation helpers, `team.py` handles matrices and both fixed-roll and probabilistic Stat Point benchmarks, and `bring.py` evaluates Bring 6 / Pick 4. |
| `vgc_engine/scrapers/` | Source adapters, reusable across regulation IDs. |
| `tools/scrape_regulation.py` | Regulation-aware roster, item and moveset scraper entrypoint. |
| `tools/scrape_battle_mechanics.py` | Global mechanics catalog refresher. |
| `tools/mcp_server.py` | FastMCP transport and input models; delegates rules to the engine. |
| `tools/replay_stats.py`, `tools/meta_stats.py` | Replay and external-meta evidence reports, never legality inputs. |
| `tools/damage_audit.py`, `tools/findings_audit.py`, `tools/team_report.py` | Damage reconciliation report, findings-document audit and team report (JSON). They read files and render output; the pure analysis lives in `vgc_engine/analysis/` and is re-exported under the old names. |
| `tools/champcalc.py` | Ad-hoc calculation facade over `BattleEngine`. |

## Add a regulation

1. Add `data/regulations/reg_x.json` using schema version `1`.
2. Point `catalogs` to its roster and moveset data. When `catalogs.items` is present, it is a closed item whitelist parsed from the regulation's Markdown catalog; when absent, item whitelist validation is skipped and surfaced as a validation note.
3. Set policy fields such as `allow_megas`, optional `max_mega_count`, optional `team_size`
   (default 6) and `select_count` (default 4), optional `allow_tera`
   (absent means `false`; Pokémon Champions has no Terastallization yet), `max_restricted_count`,
   bans, and per-move power/PP overrides.
4. Run `python tools/scrape_regulation.py validate REG_X`.

No damage, speed-tier, or team-legality branch should be added for a new
regulation.  A scraper adapter is only needed when the upstream source format
itself is new.

`BattleContext` is mechanics-only and deliberately independent of regulations.
It represents public weather, terrain, Tera, grounding, screens and supported
Speed state. Whether Tera may be used is decided by the regulation (`allow_tera`), which
`BattleEngine.damage()` and `validate_slot()` enforce as data, not as a regulation branch. A caller must provide either this context or the legacy calculator
arguments, never a conflicting mixture.

## Commands

```powershell
python tools/scrape_regulation.py validate REG_M_C
python tools/scrape_regulation.py catalog REG_M_C
python tools/scrape_regulation.py movesets REG_M_C
python tools/scrape_battle_mechanics.py
python tools/scrape_meta_teams.py REG_M_B
```

AbilityDex Markdown files are legacy/audit artifacts, not per-regulation runtime
inputs. The engine loads global ability behavior from
`data/battle_mechanics/pokemon_showdown.json` and its declarative rules from
`data/battle_mechanics/engine_rules.json`.

External meta teams are supplementary data. Each regulation may declare a
public MetaVGC index and regulation marker; `scrape_meta_teams.py` writes the
provenanced, locally validated records to `reg-*/teams-meta/metavgc-teams.json`.
If a provider omits its marker, the scraper labels the record as catalogue-compatible
rather than claiming an explicit provider marker.

`max_mega_count` remains optional in schema version 1 for backward compatibility.
REG M-B, M-C and M-D declare `max_mega_count: 1`. This caps Mega Evolution
per side and battle:
`validate_team` permits multiple eligible Pokémon/Mega Stones on a roster, while
`BattleSession.mega_evolve` enforces the declared count during a battle. Team validation
still checks each declared stone/species pairing, Item Clause and Species Clause.
Mega-stone/species correspondence is not inferred from an item name because it needs
explicit regulatory data.

For calculations, set `VGC_REGULATION` (for example `REG_M_B` or `REG_M_C`)
before importing `tools/champcalc.py`.
