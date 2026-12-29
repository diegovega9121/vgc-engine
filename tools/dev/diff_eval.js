// Evaluate scenarios with @smogon/calc (Champions, gen 0). Development only; see damage_calc_fixture.py.
// usage: node tools/dev/diff_eval.js <damage-calc dir> <scenarios.json> <out.json>
const fs = require('fs');
const path = require('path');
const [, , calcDir, inPath, outPath] = process.argv;
const c = require(path.resolve(calcDir, 'calc', 'dist'));
const gen = c.Generations.get(0);
const W = {rain: 'Rain', sun: 'Sun', sand: 'Sand', snow: 'Snow'};
const T = {electric: 'Electric', grassy: 'Grassy', psychic: 'Psychic', misty: 'Misty'};
const species = names => names.map(n => gen.species.get(n.toLowerCase().replace(/[^a-z0-9]/g, ''))).find(Boolean);
const out = [];
for (const s of JSON.parse(fs.readFileSync(inPath, 'utf8'))) {
  const rec = {id: s.id};
  try {
    const as = species(s.attacker.dc_names), ds = species(s.defender.dc_names);
    if (!as || !ds) throw new Error(`species not found ${!as ? s.attacker.species : s.defender.species}`);
    const phys = s.category === 'Physical';
    const mk = (sp, side, stage, isAtt) => new c.Pokemon(gen, sp.name, {
      nature: side.nature, evs: side.sp, level: 50, item: side.item || undefined,
      ability: side.ability || undefined, status: isAtt && s.burn ? 'brn' : '',
      boosts: isAtt ? (phys ? {atk: stage} : {spa: stage}) : (phys ? {def: stage} : {spd: stage}),
    });
    const att = mk(as, s.attacker, s.a_stage, true), dfn = mk(ds, s.defender, s.d_stage, false);
    rec.dc_stats = {attacker: att.rawStats, defender: dfn.rawStats};
    const field = new c.Field({
      gameType: 'Doubles', weather: W[s.weather], terrain: T[s.terrain],
      attackerSide: {isHelpingHand: s.helping_hand},
      defenderSide: phys ? {isReflect: s.screen} : {isLightScreen: s.screen},
    });
    const r = c.calculate(gen, att, dfn, new c.Move(gen, s.move, {isCrit: s.crit}), field);
    let d = r.damage;
    if (typeof d === 'number') d = Array(16).fill(d);
    rec.dc_rolls = Array.isArray(d[0]) ? null : d;
    rec.dc_desc = r.desc();
  } catch (err) {
    rec.error = String(err.message || err);
  }
  out.push(rec);
}
fs.writeFileSync(outPath, JSON.stringify(out));
console.log('evaluated', out.length, 'errors', out.filter(x => x.error).length);
