# Battle mechanics data

The VGC engine has two sources of truth that serve different purposes:

| Layer | Purpose | Authority |
| --- | --- | --- |
| `data/regulations/*.json` | legal roster, bans, balance overrides and regulation-specific rules | Pokémon Champions regulation |
| `data/battle_mechanics/pokemon_showdown.json` | baseline behavior metadata for moves and abilities | Pokémon Showdown public client data |

Regulation data always takes precedence.  For example, M-C's changes to Slash, Snipe Shot, Meteor Assault, Wish and Strength Sap remain in `reg_m_c.json`, even when the baseline catalog has another value.

Damage uses sequential 4096 modifiers with `pokeRound`. The Champions overlay supplies move metadata on top of the Showdown baseline.

Normal Gem is consumed by the first damaging hit to which its rule applies in a session or an outcome distribution.

Cloud Nine and Air Lock suppress Speed bonuses from field weather. Mega Sol does not create field weather or grant a Speed bonus. The pinned Showdown `Pokemon.effectiveWeather()` separately supplies local sun for Mega Sol moves, even when the effective field weather is empty.

Special Order grants +1 Special Attack on entry in Mega form. Its activation during Mega Evolution in REG M-D is unverified. Showdown `4d52ec0` defines the generic ability callback, but its Champions regulation data tags the ability as `Future` and the pinned tree has no REG M-D mod.

### Expanded reference comparison

The deterministic sample with seed `20261203` matched 5,070 of 5,076 comparable scenarios against damage-calc `eb9c8c1`. The following mismatches are counted against the rate.

| Scenario | Move and matchup | Engine | Reference |
| --- | --- | ---: | ---: |
| 1906 | Mega Sableye Knock Off vs. Stunfisk | 271–321 | 274–324 |
| 2077 | Mega Chandelure Dark Pulse vs. Gogoat | 34–40 | 51–60 |
| 2530 | Falinks Knock Off vs. Eternal Flower Floette | 19–22 | 19–23 |
| 5056 | Ariados Knock Off vs. Pikachu | 119–140 | 119–141 |
| 5093 | Mega Banette Knock Off vs. Clawitzer | 53–63 | 54–64 |
| 6130 | Clawitzer Terrain Pulse vs. Mega Blaziken in Psychic Terrain | 64–75 | 325–385 |

Knock Off currently floors its nominal 97.5 power before the remaining power modifiers. The Dark Pulse case differs by the doubles screen factor and needs a separate comparison of the declared Abilities and screen state. Terrain Pulse under terrain is explicitly unsupported for grounded attackers.

## Refreshing the catalog

`data/battle_mechanics/champions_overlay.json` overlays Showdown's `data/mods/champions/moves.ts` (pinned commit,
status *comunitaria*) on the baseline: move flags (`slicing` on the claw moves, `punch` on Double Shock), accuracy and
secondary-effect chances. Rebuild it with `python -X utf8 tools/scrape_battle_mechanics.py --champions-overlay`.
Accuracy precedence is regulation `move_accuracy_overrides` > regulation moveset catalog > overlay > baseline.
Values from an older game version are regulation data (`move_secondary_chance_overrides` in `reg_m_c.json`:
Rock Slide 30 %, from the `championsregmb` mod). Moves with `overrideDefensiveStat` (Psyshock, Psystrike,
Secret Sword) hit Defense; `overrideOffensivePokemon: target` (Foul Play) uses the target's Attack and stages.

```powershell
python -X utf8 tools/scrape_battle_mechanics.py
```

The resulting versioned JSON records, for every available move, its targeting, priority, flags (such as `contact`, `sound`, `pulse` and `slicing`), secondary effects, drain/recoil, multi-hit data, protection interaction and human-readable effect text.  For abilities it records the canonical description, rating, identifier and public flags.

This lets an analysis agent link an ability such as Tough Claws or Punk Rock to actual move flags instead of guessing from a move name or from prose.  The engine currently applies the damage-relevant links listed below; the rest stay available as structured context for team analysis and future turn/state simulation.

| Link | Engine behavior |
| --- | --- |
| `contact` | Tough Claws, Aura Guard and Fluffy |
| `pulse` | Mega Launcher |
| `slicing` | Sharpness |
| `sound` | Punk Rock |
| secondary effect | Sheer Force eligibility |
| Body Press | uses the attacker's Defense and its Defense stage as its offensive stat |
| Mega Sol | applies Sun to the holder's own move calculation, including Weather Ball |
| grassy / psychic / electric terrain | type boosts; Grassy Terrain's Earthquake-family reduction |
| sand / snow | Rock Special Defense ×1.5 in sand; Ice Defense ×1.5 in snow, with `weather_rules` trace |
| Rising Voltage / Misty Explosion | conditional base power from `terrain_move_rules`; the ordinary Electric Terrain type boost remains separate |
| Grassy Terrain + Grass Pelt | Defense multiplier |
| ally ability + Steel move | Steely Spirit multiplier |
| ability move-type rules | Aerilate, Pixilate, Refrigerate, Galvanize, Dragonize, Normalize and Liquid Voice |

Attacker-side final modifiers are declarative: `attacker_ability_damage_rules` (Tough Claws,
Mega Launcher, Technician, Sharpness, Sheer Force, Punk Rock, Steely Spirit from
`ally_abilities`) and `attacker_item_damage_rules` (Life Orb, Expert Belt, Muscle Band, Wise
Glasses and the 18 type-boosting items) match on move flags, category, type, effectiveness,
base power or secondary effects, and every applied rule appears in `applied_damage_rules`.
`TYPE_ITEMS` is still importable but is read from those rules. A few effects remain in code
because they are not final multipliers: Adaptability (STAB), Guts/burn (`status_damage_rules`),
Grass Pelt (Defense stat), Weather Ball (type and power), Focus Sash/Sturdy (`survives_with`)
and Stamina/Weak Armor (per-hit stages).

`unmodeled_effects` lists effects the stateless calculator recognizes but does not apply:
Friend Guard when it only appears in `field_abilities` (the side is unknown), Tera Shell and
Wonder Guard (defender), Protosynthesis/Quark Drive (either side) and the HP-dependent power of
Brine (not in any current roster). When one is present, `damage()` returns it in `limitations`
(also exposed by `vgc_calculate_damage`), so a caller never mistakes the number for a complete one.

Applied from explicit inputs (2026-11-08):
- Sniper: `attacker_ability_damage_rules` with `match.critical`, ×1.5 on top of the critical ×1.5.
- Infiltrator: `screen_ignoring_rules`; the screen is skipped and `field_damage_rules` records
  `infiltrator_ignores_screen`.
- Friend Guard: `ally_defense_rules`, ×0.75 when passed in `damage(defender_ally_abilities=...)`
  (MCP `defender_ally_abilities`); traced in `applied_damage_rules`; Mold Breaker ignores it.
- Facade and Hex: `variable_power_rules` modes `attacker_status`/`target_status` read
  `BattleContext.attacker_status`/`defender_status`; Facade also skips the burn halving.
- One-hit KO moves (Fissure, Sheer Cold, Horn Drill, Guillotine): `fixed_damage_rules` mode `ohko`,
  damage equal to the target's current HP; Sturdy blocks them and Ice types are immune to Sheer
  Cold (`fixed_damage_rule` = `<move>:ohko_blocked:<reason>`). Their accuracy ignores stages and
  Ability multipliers; No Guard still makes them hit. Sheer Cold's 20 % for non-Ice users is not
  modeled because no non-Ice user is legal.

The 18×18 Gen 6+ type chart is also covered by a complete canonical regression test,
not isolated matchup examples. This prevents an erroneous chart cell from silently
invalidating all damage calculations that pass through it.

Rising Voltage doubles its base power only when the target is grounded in Electric
Terrain; the 1.3× Electric type boost additionally requires a grounded user.
Misty Explosion gains 1.5× base power for a grounded user in Misty Terrain.
In a session, its user faints after execution, even when its declared target has
already fainted. An active Damp blocks the move; both outcomes appear in the
move event. The stateless damage calculator still reports damage only.

`engine_rules.json` is intentionally declarative: an additional ability that changes a move's type, base power, received damage, multi-hit power, or weight-based power can be added as data, with ordering, move flags and exclusions, without adding a regulation branch.

`charge_move_rules` covers every two-turn attack legal in M-B or M-C: Bounce, Dig,
Dive, Electro Shot, Fly, Meteor Beam, Phantom Force, Sky Attack, Solar Beam and
Solar Blade. On a fresh use without a skip condition, `damage()` returns
`charging: true` and zero damage; `charge_state="charged"` calculates the later
attack. Power Herb skips the charge and is consumed. Effective sun skips Solar
Beam/Blade's charge; effective rain or Primordial Sea skips Electro Shot's charge.
Electro Shot and Meteor Beam raise SpA on the first turn, including an immediate
attack, and never raise it again on release. Sheer Force boosts Electro Shot even
without an ordinary secondary effect. Utility Umbrella on the user and Cloud
Nine/Air Lock on the field suppress the relevant weather effects. Solar Beam/Blade
have half base power in effective rain, Primordial Sea, sand or snow, including on
the release turn. `weather_rules` traces the applied skip or power change.

The session persists the chosen move and target, releases it on a later turn, pauses
for sleep/freeze/flinch, and retargets if the chosen opponent faints. During the
charge turn, Fly/Bounce, Dig, Dive and Phantom Force are semi-invulnerable. The
declared exceptions can hit them; Earthquake against Dig and Surf against Dive
double base power, while No Guard bypasses semi-invulnerability. The calculator
records an explicit base-power multiplier in `power_rules`. Smack Down
interrupts Fly/Bounce. Phantom Force breaks Protect when it attacks; Protect
blocks the other supported charge attacks. Session events report the charge,
target-visibility and interruption rules. Power Herb is calculable but absent from
the current REG_M_C legal item catalog.

The catalog also contains Freeze Shock, Geomancy, Ice Burn, Razor Wind, Shadow
Force, Skull Bash and Sky Drop, none legal in M-B or M-C. A future regulation that
makes one legal will receive an explicit missing-rule error rather than a false
one-turn result. The session does not simulate Gravity interrupting an aerial
charge, persistent grounding from Smack Down, random accuracy, Sky Attack's
increased critical-hit chance, or secondary effects such as Bounce paralysis and
Sky Attack flinch. `damage()` remains stateless and cannot infer a target's charge
phase; use the session to resolve semi-invulnerability. Responses expose
`self_boost_rules`, `attacker_stage_changes`, `charge_boost`, `charge_rules`,
`consumed_item` and `weather_rules`.
`tools/team_report.py` records `charge_release_variants` in both damage-matrix
directions, applying the first-turn boost and assuming the declared field remains
unchanged until release. These variants are conditional two-turn calculations, not
first-turn damage or a prediction that the attacker will survive the charge.

## Damage arithmetic (4096 modifiers)

`vgc_engine/damage_math.py` reproduces the game's integer pipeline (Showdown `champions/scripts.ts`
`modifyDamage`, `@smogon/calc` `champions.ts`). Modifiers are 4096ths, chained with `(M*m+2048)>>12`
and applied with pokeRound (.5 rounds down), at four stages:

| Stage | Applied to | Examples |
| --- | --- | --- |
| `base_power` | base power, before the formula | Helping Hand 6144, terrain 5325, Technician, type items 4915, Muscle Band 4505, -ate, auras, Dry Skin |
| `attack` | attacking stat after stages | Guts, Flash Fire, Blaze family, Water Bubble; defender Thick Fat / Heatproof / Purifying Salt 2048 |
| `defense` | defending stat after stages | Fur Coat, Marvel Scale, Grass Pelt, Assault Vest; sand/snow ×1.5 is applied directly |
| `final` | each roll, last | screens 2732, Life Orb 5324, Expert Belt, Sniper, Multiscale, Friend Guard, resist Berries (first hit) |

Order per hit: base → spread 3072 → Parental Bond factor → weather → critical (floor ×1.5) → random
(floor r/100) → STAB → effectiveness (integer) → burn (floor /2) → final chain, minimum 1. Rules in
`engine_rules.json` declare `stage` (family default otherwise: attacker abilities/items `base_power`,
defender abilities and Berries `final`) and `modifier_4096` when the value is not `round(m*4096)`.
`damage()` returns the 16 first-hit `rolls`. Misty Terrain halves Dragon moves against a grounded target;
Brick Break, Psychic Fangs and Raging Bull ignore screens (`screen_ignoring_rules.moves`).

`tests/test_damage_calc_diff.py` compares the 16 rolls with `@smogon/calc@eb9c8c1` on 797 fixture scenarios:
every scenario without a known divergence matches exactly. Known divergences (damage-calc differs, engine kept):
damage-calc does not model Choice Band/Specs or Assault Vest; it assumes Rivalry with the same gender and
Payback at 100 BP; it resets Castform's form from the weather (Forecast); it gives Protean/Libero STAB on every move.

### Exact outcome of one action

`ko_probability` is exact (`vgc_engine/distribution.py`, integer weights turned into `fractions.Fraction`): 16 rolls
× a random critical hit, independent per hit × hit-count distribution × accuracy. Focus Sash and Sturdy cap the first
hit at full HP. `ko_probability_exact` gives the fraction, `critical_chance` the rate (`critical_rate_rules`: stages
1/24, 1/8, 1/2, 1; move `critRatio`, Super Luck, Scope Lens/Razor Claw; `willCrit` moves always crit; Shell/Battle
Armor 0; `critical=True` means a certain crit). `distribution=True` adds `hp_after` (remaining HP → probability, misses
included). `per_hit[i].rolls` lists each hit's 16 rolls. `analysis` records regulation, horizon, method, assumptions and
`exactness`: `EXACT`, or `UNSUPPORTED` when `limitations` is not empty. The damage audit and fixed-roll Stat Point
search pass `outcome=False` to skip the probability calculation. Probabilistic Stat Point constraints use exact KO probabilities.

### Exact turn (`vgc_engine/turn_distribution.py`)

`turn_outcomes(engine, actives, actions, context, turns=1|2)` enumerates doubles actions without touching a session.
It handles Speed ties, paralysis, sleep and freeze counters, flinch before an actor's turn, supported Berries, and
retargeting from a fainted foe. It uses the session's priority-protection rules against each reachable target.
Blocked attacks count as attempted actions and leave HP and items untouched.

HP is reported after the declared actions and before the final end-of-turn effects. If a branch requires an
unavailable transition, the response contains only `analysis`, with `exactness: UNSUPPORTED` and the reasons in
`analysis.unsupported`. These include contact damage from Rocky Helmet, charge and release across turns,
Power Herb consumption, ability redirection, and item, stat, or end-of-turn changes that can affect later actions.
Declared battle context fields the turn resolver cannot apply also produce `UNSUPPORTED`. The state limit is
100,000.

### Stat Point optimization

`vgc_engine.analysis.team.optimize_stat_points(engine, build, stats, constraints, natures=None)` finds the minimum
Stat Points over 1–3 stats that meet every constraint: `survive` (P = 1 − exact P(KO), random critical and accuracy
included, with `critical: true` to force a crit), `ko`, and `outspeed`. Damage goals use `min_probability` (default
1). Natures are grouped only when their resulting stats agree across the legal search ranges. Binary search is
used only for certified nondecreasing goals in the last stat. Other goals scan legal values in order, including
survival against Foul Play when optimizing Attack and Gyro Ball when optimizing Speed. The Pareto front uses total
optimized Stat Points and the smallest margin above the requested probabilities across the damage goals.
`stat_requirement` keeps its single-stat, fixed-roll contract.

## Defensive damage rules

After type effectiveness and before the random roll, `damage()` resolves the defender's
item rules first and defensive Ability rules second, ordered by their `priority` in
`engine_rules.json`. The response exposes `item_damage_rules`,
`defender_ability_rules`, and their combined `applied_damage_rules` trace.

The item rules cover all 18 reducing Berries. The typed Berries apply only to a
super-effective hit; Chilan Berry is intentionally separate and applies to Normal
damage even when it is neutral. A calculation represents the first hit consuming a
Berry; on a multi-hit move only its first hit receives that Berry modifier.

Defender Ability rules cover Heatproof, Purifying Salt, Thick Fat, Multiscale,
Shadow Shield, Filter, Solid Rock, Prism Armor, Fluffy, Ice Scales, Dry Skin, Punk
Rock, Aura Guard and Thermal Exchange. Thermal Exchange does not block Fire damage: the hit lands normally and the
returned `defender_attack_stage_after` records its +1 Attack reaction (applied after the hit; it does not change that hit's damage). Its burn immunity is not modeled and is reported as a `limitations` warning on Fire hits. `defender_current_hp` lets callers state whether full-HP rules
apply; omitted means full HP. Tera Shell and Wonder Guard require terastallization or
immunity state that this stateless calculator does not accept and are therefore deliberately
not approximated; Friend Guard is applied only when the caller states the defender's ally.

## Multi-hit, weight, and survival verdicts

`damage()` keeps `low`, `high`, percentages, and OHKO fields as total-move values.
It also returns `min_hits`, `max_hits`, per-hit ranges, and expected ranges. The 2–5
hit distribution uses the Showdown probabilities (35%, 35%, 15%, 15%). Skill Link
forces the maximum hit count; Loaded Dice produces an even 4–5 result (and an even
4–10 result for Population Bomb). Exceptional per-hit power such as Triple Axel is declarative. Life Orb and ordinary modifiers are
applied to every hit. Most turn state is still not simulated; see the explicit
per-hit exceptions below rather than assuming all reactive effects are applied.

For multi-hit attacks, the calculator now resolves Stamina, and resolves Weak Armor
for physical hits, between impacts. Each later hit is recalculated using
the new Defense stage; the response records `per_hit_state_rules`,
`defender_defense_stage_after`, and `defender_speed_stage_after`. The stage result
assumes the reported maximum hit count, so callers evaluating a variable-hit move
must use its per-hit ranges rather than treating that final state as guaranteed.

Low Kick, Grass Knot, Heavy Slam and Heat Crash use the declarative threshold tables
and Showdown `weightkg` data. If a form has no reliable weight, the engine raises a
`power unresolved` error rather than presenting a zero-power calculation. At full HP,
Focus Sash or Sturdy preserves the raw damage range but makes a one-hit KO verdict
conditional through `survives_with`; multi-hit attacks correctly do not receive that
survival verdict.

Intimidate, Guard Dog, Defiant, Competitive, Mirror Armor and the declared
Intimidate immunities are resolved by `DoublesState` when an entry effect occurs.
The same stat-drop path is used by supported opposing move effects (Icy Wind,
Electroweb, Bulldoze, Snarl, Struggle Bug, Mystical Fire and Parting Shot).
Self-caused drops from Draco Meteor, Overheat, Close Combat and Armor Cannon do
not trigger Defiant or Competitive. Session move events expose `stage_events`;
Parting Shot sets `pivot_pending` only after a successful opposing stat drop and
when a living reserve exists. Passing `pivot_reserve_index` resolves the switch
in the same action and records `pivot_resolved`; otherwise the caller can choose
a reserve later. Other reactive effects such as
Emergency Exit, Rattled and Libero remain unsupported.

## Public battle context and Speed

`BattleContext` is the typed, validated input for public field state. It supports one
weather condition (rain, Primordial Sea, sun, sand or snow), field Abilities, one terrain, grounding, a defender screen,
standard defensive/offensive Tera types, Tailwind, Trick Room, paralysis, the relevant
Attack/Defense stages and Speed stages. Passing a context together with conflicting legacy weather/terrain arguments
raises an error rather than selecting an arbitrary result.

**Terastallization is regulation policy.** Pokémon Champions has no Tera yet (it is
planned). A regulation enables it with the optional `allow_tera: true` (schema v1;
absent means `false`, and no current regulation declares it). Without it, `damage()`
rejects any `attacker_tera_type`/`defender_tera_type` and `validate_slot()` reports a
declared Tera Type as an error. When a regulation allows it, damage applies ordinary Tera
defensive typing and STAB, including the stronger STAB when a Pokémon Terastallizes into
one of its original types. Stellar Tera is always rejected: its one-time per-type boosts
require turn history, which this stateless calculator does not infer.

Speed has three separate layers: the Speed stat, effective Speed (`speed.effective_speed`:
stages, weather Speed Abilities, Unburden once the item is consumed, Tailwind, Choice
Scarf/Iron Ball, paralysis) and turn order. `speed.order_actions(engine, entries, context)`
orders 2-4 actives: move priority first (Gale Wings included), then effective Speed, reversed
inside each priority bracket under Trick Room. Tailwind is per side
(`attacker_tailwind` = side 0, `defender_tailwind` = side 1). Equal priority and Speed are
returned in side/slot order and flagged with `speed_tie`/`tie_group`; callers must treat them as
live-game random ties. `BattleSession.resolve_actions` and the two-Pokémon `turn_order()` wrapper
both use it.

A critical hit ignores the defender's screen and the attacker's negative offensive stage (as well
as the defender's positive defensive stage). Each case is traced in `field_damage_rules` as
`critical_ignores_screen` / `critical_ignores_attack_drop`; `attacker_offensive_stage` still
reports the declared stage.

**Known approximation — modifier rounding.** The final modifiers (weather, terrain, crit,
STAB, effectiveness, Berries, Abilities, screens, items, Helping Hand…) are multiplied as one
float and applied with a single `floor` per roll. The game chains them in 4096ths with
rounding at each step, so a roll can differ by ±1 HP. Measured on 2026-11-08 by rerunning the
full REG_M_C damage audit with a Showdown-style chained variant: **no observed hit changed
status** (within 2 606, above 32, below 18, engine_gap 4 in both). The formula was therefore
left unchanged; the out-of-range hits have other causes.

`BattleContext` also accepts public status identifiers. Burn halves physical damage
unless the attacker has Guts, which instead raises its physical Attack by 1.5×.
Paralysis normalizes to the existing 0.5× Speed state. Session actions fail while
asleep or frozen; wake and thaw probability and residual damage remain outside the
resolver. The stateless result deliberately exposes only the applied
`status_damage_rules`.

`create_pokemon()` selects an Ability automatically only when the form has exactly one
legal Ability (for example most Mega forms); a form with several Abilities keeps
`ability=None` unless the caller passes one. This is not inferred to be a competitive set. Every `damage()`
response therefore exposes `attacker_ability` and `defender_ability`; callers analyzing
competitive sets should pass an explicit Ability and can audit both selected values.

## Session item, terrain and accuracy rules

These rules are declared in `engine_rules.json` and consumed by `BattleSession`
(or reported by `damage()` where stated); they are not regulation-specific.

| Rule family | Behaviour |
| --- | --- |
| `seed_rules` | Psychic/Grassy/Electric/Misty Seed raise the grounded holder's SpD or Def by one stage when the matching terrain is active, and the item is consumed (this is what enables Unburden). |
| `terrain_priority_block_rules` | Psychic Terrain blocks priority ≥ 1 moves aimed at grounded opposing targets during `resolve_actions()`. |
| `healing_berry_rules` | Sitrus Berry restores 25 % of max HP once the holder drops to 50 % or below. |
| `stage_restoration_item_rules` | White Herb restores lowered stat stages once and is consumed. |
| `hit_consumed_item_rules` | Air Balloon is consumed by a damaging hit (Focus Sash and reducing Berries are also consumed when they apply). |
| `self_stage_drop_rules` | Draco Meteor/Overheat (-2 SpA) and Close Combat/Armor Cannon (-1 Def/-1 SpD) on the user; they never trigger Defiant/Competitive. |
| `support_damage_rules` | Helping Hand multiplier, exposed in `support_damage_rules`. |
| `accuracy_rules` | `damage()` reports the move's effective accuracy (No Guard, Compound Eyes, Hurricane/Thunder in rain or sun, Blizzard in snow). No random hit/miss roll is simulated. |

## Active/reserve transitions

`DoublesState` is a deliberately small state machine for two sides with up to two
active Pokémon and explicit reserves. `switch_in()` moves the outgoing active to the
reserve, creates fresh active state for the incoming Pokémon, and runs supported
entry effects. Intimidate lowers each opposing active's Attack stage by one,
subject to the immunity and reaction rules in `engine_rules.json`; changes clamp
to -6/+6 and return an event trace. Switching preserves HP, status and consumed
item state while resetting stat stages. It does not yet
resolve simultaneous switch priority, other pivot moves, entry hazards, ability suppression,
or automatic end-of-turn effects.

`BattleSession` additionally owns weather duration created by supported entry Abilities.
Drizzle, Drought, Sand Stream and Snow Warning set their corresponding weather for five
turns; Damp, Heat, Smooth and Icy Rock extend their matching weather to eight. A new
entry weather replaces and resets the prior one, and switching out or fainting never
ends it. `advance_turn()` performs the decrement and the session snapshot exposes
`field.weather_turns_remaining`. A `BattleContext` supplied directly remains a static
declaration for the stateless calculator. Simultaneous lead Ability ordering remains
outside session creation, so only explicit `switch_in()` entries trigger this model.

`BattleSession` wraps that state in a UUID-like session identifier, field context,
turn counter and JSON-safe event history. `BattleSession.create()` receives already
validated teams, promotes up to two members on each side to active status and leaves
the remainder in reserve. It does not auto-trigger lead abilities: simultaneous lead
ordering is outside this first direct-damage action resolver.

`resolve_actions()` resolves declared damaging moves and the declared stat-only
Parting Shot effect within a session. It orders
them by move priority and effective Speed (reversed inside each priority bracket when the
session context declares Trick Room), applies a caller-declared `low` or `high`
damage roll and optional legal hit count, updates current HP, and appends an auditable
event. It also persists supported reactive stat changes, including Thermal Exchange.
It resolves the data-declared Parting Shot pivot and Misty Explosion self-KO.
Protect blocks targeted damage and charge releases; other status moves remain
unsupported, so Tailwind and Trick Room can only be declared in the session's initial
`BattleContext` (`vgc_session_start` accepts `trick_room` and `tailwind_sides`). It does not yet
implement accuracy, general redirection, other pivot moves, replacements, or end-of-turn
effects.

The Serebii AbilityDex scraper remains available only as an optional source audit. It does not generate an AbilityDex file for every regulation and is not part of calculation or legality loading.

## Further declarative families

All are declarative families in `engine_rules.json` (added 2026-10-28); sources are the Showdown
descriptions in `pokemon_showdown.json` unless noted.

- `attacker_stat_rules`: Huge Power/Pure Power (Atk ×2), Fire Mane (Atk/SpA ×1.5 on Fire moves); traced in `ability_rules`.
- `field_aura_rules`: Fairy Aura / Dark Aura ×5448/4096 for any attacker while a holder is active; pass other
  active Abilities as `BattleContext.field_abilities`.
- `ability_multi_hit_rules`: Parental Bond, two hits, the second ×0.25 (Showdown `modify`), not on spread hits.
- `target_ability_ignoring_rules`: Mold Breaker, Teravolt, Turboblaze ignore the target's Ability.
- `defender_ability_rules` gain Lightning Rod / Storm Drain (immunity, SpA +1, `redirects_single_target`); sessions redirect.
- `priority_ability_rules` (Gale Wings), `priority_block_ability_rules` (Armor Tail, Queenly Majesty, Dazzling),
  `emergency_exit_rules` (session event `emergency_exit_pending`).
- `variable_power_rules`: Acrobatics, Knock Off (removable item only), Stored Power, Last Respects (≤100),
  Rage Fist (≤6), Hard Press, Lash Out, Stomping Tantrum. State is explicit: `damage(..., allies_fainted,
  times_hit, stats_lowered_this_turn, last_move_failed, attacker_current_hp)`; Protect blocks do not count as failure.
- `fixed_damage_rules`: Super Fang/Ruination/Nature's Madness (half current HP), Endeavor (target − user HP).
- `move_effectiveness_rules`: Freeze-Dry is super effective on Water.
- `type_immunity_ignoring_rules`: Scrappy and Mind's Eye make Normal/Fighting moves ignore the Ghost immunity (the Ghost type counts x1; the defender's other type still applies). Traced in `ability_rules`; `vgc_type_effectiveness` accepts `attacker_ability`.
- Move metadata `ignoreDefensive` (Sacred Sword, Darkest Lariat) drops the target's stat stages.
- Mega Evolution in a session starts its entry Ability (Electric Surge, Drought...) and seeds react;
  seeds trigger on ungrounded holders too.

## M-D families (2026-12-02)

- `item_stat_rules`: Choice Band (Atk ×1.5), Choice Specs (SpA ×1.5), Assault Vest (defender SpD ×1.5); traced in `applied_damage_rules`.
- `weather_suppression_rules`: Cloud Nine / Air Lock on the attacker, the defender or `field_abilities` set the weather to none for the hit (`weather_rules: suppressed:<ability>`). Weather Speed abilities and Mega Sol are not suppressed.
- `variable_power_rules` modes:
  - `user_hp_ratio`: Eruption, Water Spout, Dragon Energy.
  - `user_hp_table`: Flail, Reversal.
  - `speed_ratio_table`: Electro Ball.
  - `inverse_speed`: Gyro Ball.
- `fixed_damage_rules` modes: `level` (Night Shade, Seismic Toss: 50) and `user_current_hp` (Final Gambit).
- `unmodeled_power_moves`: Counter, Mirror Coat, Metal Burst, Comeuppance, Spit Up, Beat Up and Fling return fixed 0 with an explicit `engine_gap: <move>` limitation. Every non-Status move with power 0 in every regulation needs a rule or a gap (`tests/test_zero_power_moves.py`).
- Toxic Boost is in `attacker_ability_damage_rules` (×2 physical while poisoned; Champions value).
- `volatile_stat_rules`: the Flash Fire boost (`BattleContext.attacker_flash_fire`). Sessions set it on absorption and keep it through Mega Evolution.
- Slow Start (`attacker_slow_start_active` / `defender_slow_start_active`): Atk ×0.5 in `attacker_stat_rules`, Spe ×0.5 via `speed_rules.timed_halving_abilities`. Sessions count 5 turns from entry.
- Session families:
  - `entry_boost_rules`: Download, Special Order (on entry in Mega form, not on Mega Evolution), Costar, Commander.
  - Water Compaction (`requires_damage`), `on_hit_type_change_rules` (Color Change), `on_ko_boost_rules` (Battle Bond, once per battle).
  - `hit_reaction_item_rules` (Weakness Policy), `intimidate_reaction_item_rules` (Adrenaline Orb), `choice_lock_items`.
- `set_warning_rules`: `vgc_validate_team` warns about Assault Vest with Status moves and Choice items with Protect.
- Regulation data:
  - `move_accuracy_overrides` (patch 1.3.0) feed `effective_accuracy`.
  - `valid_from`/`valid_to` pick the default regulation (`default_regulation_id()`).
- `attacker_item_damage_rules` adds Normal Gem ×1.3 to Normal moves. It is stateless: sessions do not consume it.
- Replay audit:
  - Transform/Imposter copies of an own Pokémon are computed from the own set (all but HP).
  - An own item revealed in the log replaces the paste's item.
  - Baton Pass hands over stat stages, and White Herb (`-clearnegativeboost`) clears drops.

## Ability coverage contract

Since 2026-11-12, every Ability that can appear in a regulation's roster must be classified in
`engine_rules.json`. `tests/test_ability_coverage.py` enforces it for every `data/regulations/*.json`, so a new
regulation with a new Ability fails until someone places it. `MechanicsCatalog.ability_coverage()` derives the
class, which nobody writes by hand:

| Class | Where it is declared | What the caller sees |
| --- | --- | --- |
| `modeled` | named in any rule family | the rule shows in the trace |
| `code` | `code_abilities` (Adaptability, Guts, Stamina, Weak Armor, Grass Pelt, Skill Link); the test checks the literal exists in `vgc_engine/` | applied |
| `unmodeled` | `unmodeled_effects` | a `limitations` entry, filtered by `match` (`types`, `flags`, `category`, `moves`, `critical`) so unrelated moves stay quiet; `scope: "speed"` entries appear in `vgc_turn_order` `warnings` instead |
| `session` / `none` | `out_of_calc_abilities` | real effect outside a stateless hit (Regenerator, Moxie, Rough Skin…) / no battle-calculation effect (Frisk, Pressure…) |

`partial: true` marks a warning that coexists with a modeled rule (Friend Guard via `field_abilities`;
Flash Fire's boost after absorbing, while its immunity is modeled).

Families added on 2026-11-12 (all data, traced):

- `defender_ability_rules`: Water Absorb, Volt Absorb, Motor Drive (+1 Spe), Earth Eater, Sap Sipper (+1 Atk),
  Flash Fire (immunity), Bulletproof (`bullet`), Soundproof (`sound`), Water Bubble (Fire ×0.5).
- `defender_stat_rules`: Fur Coat (Def ×2), Marvel Scale (Def ×1.5 with `defender_status`).
- `attacker_ability_damage_rules` gains Iron Fist (`punch`), Strong Jaw (`bite`), Reckless (moves with `recoil`),
  Water Bubble (Water ×2), Sand Force (`weather`), Blaze/Overgrow/Torrent/Swarm (`max_hp_fraction` from
  `attacker_current_hp`), Supreme Overlord (`per_fainted_ally` from `allies_fainted`). New `match` keys: `types`,
  `recoil`, `weather`, `max_hp_fraction`, `per_fainted_ally`.
- `attacker_stat_rules` gains Hustle (Atk ×1.5), Solar Power (SpA ×1.5 in sun), Plus/Minus (SpA ×1.5 with the
  partner in `ally_abilities`). New `match` keys: `weather`, `ally_abilities`.
- `critical_immunity_rules` (Shell Armor, Battle Armor), `critical_on_poison_rules` (Merciless with
  `defender_status` psn/tox), `stage_ignoring_rules` (Unaware, both sides), `item_ignoring_rules` (Klutz),
  `berry_blocking_rules` (Unnerve), `berry_doubling_rules` (Ripen: x0.5 Berry → x0.25),
  `weight_ability_rules` (Heavy Metal ×2, Light Metal ×0.5), `flag_removal_rules` (Long Reach drops `contact`).
  They show in `field_damage_rules` (`critical_blocked`, `merciless_critical`, `unaware_ignores_*`,
  `klutz_ignores_item`) or in `applied_damage_rules` (`Ripen`).
- `accuracy_rules.ability_multipliers` accepts `category`, `weather` and `side`: Hustle (physical ×0.8),
  Sand Veil / Snow Cloak (defender, ×0.8 in their weather).
- `speed_rules`: `terrain_abilities` (Surge Surfer), `status_abilities` (Quick Feet ×1.5, ignores the paralysis
  halving), `last_in_bracket_abilities` (Stall: `moves_last` in `order_actions`). `priority_ability_rules` accepts
  `match.category` (Prankster +1 on Status moves).
- `grounding_rules.ungrounded_abilities` gains Eelevate (Mega Eelektross); `stat_drop_ability_rules` gains Big Pecks.

Still `unmodeled` (warned): Disguise, Imposter (Transform), Forecast/Mimicry, Protean/Libero, Analytic, Stakeout,
Rivalry, Hunger Switch (Aura Wheel), Quick Draw, Flash Fire's boost, plus the earlier Tera Shell, Wonder Guard,
Protosynthesis/Quark Drive and Brine. Out-of-range hits in `DAMAGE_AUDIT.json` carry `unmodeled_suspects` when
one of them could explain the gap.
