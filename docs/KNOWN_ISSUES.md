# Known issues

Defects verified on 2026-12-24 that are still open. "Silent" means the result carries no warning, so check this list
before trusting a number that involves one of these mechanics.

## Single hits (`BattleEngine.damage`, `vgc_calculate_damage`)

- Guts only raises Attack under burn, not under poison or paralysis.
- Dry Skin gives no Water immunity. Grass Pelt also reduces special hits.
- Raging Bull keeps its Normal type on Paldean Tauros and stays blocked by Ghost.
- Flying Press ignores its Flying effectiveness.
- Dragon Darts lands both hits on one target even with two foes on the field.
- Venoshock, Infernal Parade and Barb Barrage never double their power from the target's status.
- Round, Avalanche, Assurance, Payback and Fickle Beam always use base power. Silent.
- Shell Side Arm is always special.
- Weather Ball receives the Technician boost although its power is already 100.
- Sheer Force misses Stone Axe; Reckless misses Supercell Slam; Steely Spirit misses its own holder.
- Iron Ball does not ground its holder. Wide Lens and Bright Powder do not change accuracy.
- The defender's Fairy Aura applies only when repeated in `field_abilities`. Silent.
- On a critical multi-hit, Stamina's Defense boost wrongly reduces later hits.
- Alternate forms use the base form's weight (Gourgeist sizes, Palafin Hero).
- Moves with a failure condition still return damage without a warning: Steel Roller, Poltergeist, Last Resort, Belch,
  Snore, Upper Hand, Future Sight.
- `damage()` neither applies nor mentions priority blocking (Psychic Terrain, Armor Tail, Queenly Majesty).
- A missing or misspelled mechanics value can yield a number instead of an error.

## Turn distributions (`vgc_turn_outcomes`)

- The user loses no HP from Explosion, Self-Destruct, Final Gambit or Steel Beam, nor when High Jump Kick or Supercell
  Slam misses.
- Future Sight, Sucker Punch, Focus Punch, Avalanche and Last Respects resolve as ordinary hits.
- These should return `UNSUPPORTED` and do not: Quick Claw, King's Rock, Bright Powder, Shell Bell, Oran Berry, Bug Bite
  or Knock Off against Sitrus Berry, Water Absorb healing, Electromorphosis, an ally's Unnerve, Telepathy, Pollen Puff
  on an ally, spread Expanding Force.
- With `turns=2`, state is lost between turns: Fire Spin, Burn Up, Gigaton Hammer, Moxie, Scale Shot, Gooey.
- `mega: true` does not trigger the Mega's entry Ability. Weather can be declared by hand; Intimidate cannot.
- Turn order is fixed at the start of the turn.

## Speed and turn order

- Grassy Glide does not get +1 priority in Grassy Terrain.
- Klutz does not cancel the Speed effect of Choice Scarf or Iron Ball.
- `vgc_turn_order` has no terrain field.

## Battle sessions (`vgc_session_*`)

Treat sessions as experimental. They do not reproduce a real battle:

- Context has no side: a screen protects both teams, and one side's Tailwind can serve the other.
- Spread moves hit only the declared target. Sturdy is not applied when HP is removed.
- User HP, fainted allies and the defender's ally Ability never reach `damage()`, and its `limitations` are dropped.
- `resolve_actions` is not atomic: actions before a rejected one stay applied.
- Flinching, draining, Life Orb recoil and several guaranteed stat drops are not applied.
- Fake Out never flinches and works on any turn. Consecutive Protect always works.
- A hit aimed at a fainted target is lost, and turn order is not recalculated mid-turn.
- Lightning Rod also redirects Mold Breaker and Stalwart. Parting Shot ignores Protect, Good as Gold and Dark immunity
  to Prankster.
- No MCP tool can Mega Evolve in a session.

## Data and team validation

- Paldean Tauros (Aqua) has the Combat form's movepool.
- Regional forms are accepted as holders of the base form's Mega Stone. A Mega declared with the wrong X/Y/Z stone, or
  with no item, is reported as legal.
- Teams of 1 to 3 Pokémon pass without a warning.
- Typos in a regulation JSON are ignored. A missing moveset file silently falls back to the previous regulation.

## Reports and other tools

- `tools/team_report.py` without `META.json` uses rivals with no Stat Points, neutral nature and no item, and marks the
  results `assumed: false`.
- `vgc_bring4` does not apply the weather and terrain set by your own team, although its output says they are inferred.
  It counts Fake Out as a 2HKO and Explosion as a normal answer, and shared weaknesses ignore Abilities.
- `vgc_spread_benchmark` in single-stat mode ignores terrain, status and Slow Start for Speed goals.
- `vgc_scrape` and `vgc_refresh_battle_mechanics` always fail through MCP. Use the CLI scripts instead.
- `vgc_calculate_damage` does not expose `ally_abilities`, Tailwind or some stat stages.
- The damage audit does not consider Choice Band, Choice Specs or Assault Vest on rivals, does not apply Blaze, Torrent,
  Overgrow or Swarm, and does not read some Flash Fire, Slow Start and Skill Swap log lines.

## About the validation figure

797 scenarios from `@smogon/calc` are stored in `tests/fixtures/damage_calc_rolls.json` and compared on every test run.
That sample does not include the defective moves and Abilities listed above, so passing it does not mean the engine
matches the game everywhere. `@smogon/calc` itself does not model Round, Avalanche, Fickle Beam or the Dragon Darts split.
