"""Regresiones de los huecos cerrados el 2026-10-28 (una clase por punto)."""

import unittest
import warnings

def setUpModule():
    warnings.filterwarnings("ignore", message="Legacy damage field arguments are deprecated", category=DeprecationWarning)

from vgc_engine.battle import BattleEngine
from vgc_engine.context import BattleContext
from vgc_engine.session import BattleSession
from vgc_engine.speed import effective_speed


ENGINE = BattleEngine.for_regulation("REG_M_C")


class A1MegaStoneFormTests(unittest.TestCase):
    """Fuente: data/catalogs/reg_m_c/item-list.md (efecto «allows X to Mega Evolve [into Mega X]») + roster."""

    def mega(self, species, stone):
        return ENGINE.mega_evolve(ENGINE.create_pokemon(species, item=stone)).name

    def test_multi_stone_and_irregular_stems(self):
        self.assertEqual(self.mega("Raichu", "Raichunite X"), "Mega Raichu X")
        self.assertEqual(self.mega("Raichu", "Raichunite Y"), "Mega Raichu Y")
        self.assertEqual(self.mega("Dragonite", "Dragoninite"), "Mega Dragonite")
        self.assertEqual(self.mega("Scrafty", "Scraftinite"), "Mega Scrafty")

    def test_existing_stones_still_work(self):
        self.assertEqual(self.mega("Gardevoir", "Gardevoirite"), "Mega Gardevoir")
        self.assertEqual(self.mega("Garchomp", "Garchompite Z"), "Mega Garchomp Z")
        self.assertEqual(self.mega("Garchomp", "Garchompite"), "Mega Garchomp")

    def test_every_stone_resolves_exactly_one_form(self):
        stones = [item["name"] for item in ENGINE.items.values() if item["category"] == "Mega Stone"]
        self.assertGreater(len(stones), 50)
        for stone in stones:
            # Megas por sexo: la forma depende del portador.
            holders = {"Pyroarite": ["Pyroar (Female)", "Pyroar (Male)"],
                       "Meowsticite": ["Female Meowstic", "Meowstic (Male)"]}.get(stone, [None])
            for holder in holders:
                with self.subTest(stone=stone, holder=holder):
                    form = ENGINE.mega_form_for_stone(stone, holder)
                    self.assertTrue(form.startswith("Mega ") and form in ENGINE.pokemon)

    def test_wrong_holder_is_rejected(self):
        self.assertEqual(self.mega("Female Meowstic", "Meowsticite"), "Mega Meowstic (Female)")
        with self.assertRaises(ValueError):
            self.mega("Pikachu" if "Pikachu" in ENGINE.pokemon else "Incineroar", "Raichunite X")



def _mon(name, item=None, ability=None):
    return ENGINE.create_pokemon(name, item=item, ability=ability)


class A2MegaEntryAbilityTests(unittest.TestCase):
    """Fuente: replay 2026-10-13 T1 (-mega Raichu → -fieldstart Electric Terrain →
    -enditem Espathra|Electric Seed); Showdown data/abilities.ts electricsurge.onStart."""

    def test_mega_raichu_x_sets_terrain_and_consumes_ally_seed(self):
        hawlucha = _mon("Hawlucha", "Electric Seed", "Unburden")
        session = BattleSession.create([_mon("Raichu", "Raichunite X"), hawlucha],
                                       [_mon("Incineroar"), _mon("Incineroar")])
        base_speed = effective_speed(hawlucha)
        session.mega_evolve(ENGINE, 0, 0)
        self.assertEqual(session.context.terrain, "electric")
        self.assertEqual(session.terrain_turns_remaining, 5)
        ally = session.state.sides[0].active[1]
        self.assertEqual(ally.defense_stage, 1)
        self.assertTrue(ally.item_consumed)
        self.assertTrue(any(e["kind"] == "item_consumed" and e["item"] == "Electric Seed" for e in session.events))
        self.assertEqual(effective_speed(ally.pokemon, item_consumed=ally.item_consumed), base_speed * 2)

    def test_mega_charizard_y_sets_sun(self):
        session = BattleSession.create([_mon("Charizard", "Charizardite Y")], [_mon("Incineroar")])
        session.mega_evolve(ENGINE, 0, 0)
        self.assertEqual(session.context.weather, "sun")
        self.assertEqual(session.weather_turns_remaining, 5)


class A3UngroundedSeedTests(unittest.TestCase):
    """Fuente: replay 2026-10-02 (Hawlucha consume Electric Seed al entrar con terreno);
    Showdown data/items.ts electricseed: onStart/onTerrainChange sin comprobar isGrounded."""

    def test_flying_holder_consumes_seed_on_entry(self):
        session = BattleSession.create([_mon("Incineroar"), _mon("Incineroar"), _mon("Hawlucha", "Electric Seed", "Unburden")],
                                       [_mon("Incineroar")], context=BattleContext(terrain="electric"))
        session.switch_in(0, 1, 0)
        hawlucha = session.state.sides[0].active[1]
        self.assertEqual(hawlucha.pokemon.name, "Hawlucha")
        self.assertEqual(hawlucha.defense_stage, 1)
        self.assertTrue(hawlucha.item_consumed)



class A4FieldAtMoveLineTests(unittest.TestCase):
    """Fuente: replay 2026-09-24 T5 (Electro Shot instantáneo; «|-weather|none» llega
    en el residual, antes de «|upkeep»); Showdown data/moves.ts electroshot (sin carga con lluvia)."""

    LOG = "\n".join([
        "|player|p1|player|x|1000", "|player|p2|rival|y|1000",
        "|switch|p1a: Indeedee|Indeedee-F, L50, F|167/167", "|switch|p1b: Incineroar|Incineroar, L50, M|202/202",
        "|switch|p2a: Pelipper|Pelipper, L50, M|100/100", "|switch|p2b: Archaludon|Archaludon, L50, M|100/100",
        "|-weather|RainDance|[from] ability: Drizzle|[of] p2a: Pelipper", "|turn|1",
        "|move|p2b: Archaludon|Electro Shot||[still]", "|-prepare|p2b: Archaludon|Electro Shot",
        "|-boost|p2b: Archaludon|spa|1", "|-anim|p2b: Archaludon|Electro Shot|p1a: Indeedee",
        "|-damage|p1a: Indeedee|100/167", "|", "|-weather|none", "|upkeep", "|turn|2"])

    def test_weather_is_read_at_the_move_line(self):
        from vgc_engine.damage_observation import extract_hits
        obs = extract_hits(self.LOG, match_id="a4", engine=ENGINE, my_side="p1")
        hit = next(h for h in obs.hits if h.move == "Electro Shot")
        self.assertEqual(hit.field_state["weather"], "rain")
        self.assertEqual(hit.charge_state, "fresh")

    def test_brick_break_hits_after_removing_the_screen(self):
        """Fuente: replay 2026-09-28 T7; Showdown data/moves.ts brickbreak.onTryHit
        (quita Reflect/Light Screen/Aurora Veil antes del daño)."""
        from vgc_engine.damage_observation import extract_hits
        log = self.LOG.replace("|turn|1", "|turn|1\n|-sidestart|p1: player|Reflect").replace(
            "|move|p2b: Archaludon|Electro Shot||[still]",
            "|move|p2b: Archaludon|Brick Break|p1a: Indeedee\n|-sideend|p1: player|Reflect|[from] move: Brick Break"
            "\n|-damage|p1b: Incineroar|150/202\n|move|p2a: Pelipper|Hurricane|p1a: Indeedee"
            "\n|move|p2b: Archaludon|Electro Shot||[still]")
        obs = extract_hits(log, match_id="a4b", engine=ENGINE, my_side="p1")
        hit = next(h for h in obs.hits if h.move == "Brick Break")
        self.assertEqual(hit.field_state["target_side_conditions"], [])



def _dmg(attacker, defender, move, **kwargs):
    return ENGINE.damage(attacker, defender, move, **kwargs)


class B1AbilityDamageRuleTests(unittest.TestCase):
    """Fuente: data/battle_mechanics/pokemon_showdown.json (descripciones de Showdown data/abilities.ts)
    y roster de REG_M_C (habilidad única de cada Mega)."""

    def without(self, mon, ability="Inner Focus"):
        from dataclasses import replace
        return replace(mon, ability=ability)

    def test_fairy_aura_boosts_fairy_moves_for_any_attacker(self):
        floette = _mon("Mega Floette (Eternal Flower)")
        target = _mon("Incineroar")
        with_aura = _dmg(floette, target, "Dazzling Gleam")
        without = _dmg(self.without(floette), target, "Dazzling Gleam")
        self.assertIn("Fairy Aura", with_aura["ability_rules"])
        self.assertGreater(with_aura["high"], without["high"])
        self.assertEqual(with_aura["power"], 106)            # 80 × 5448/4096
        gardevoir = _mon("Mega Gardevoir")
        ally_aura = _dmg(gardevoir, target, "Dazzling Gleam", context=BattleContext(field_abilities=("Fairy Aura",)))
        alone = _dmg(gardevoir, target, "Dazzling Gleam")
        self.assertGreater(ally_aura["high"], alone["high"])
        self.assertIn("Fairy Aura", ally_aura["ability_rules"])

    def test_huge_power_doubles_attack(self):
        mawile, target = _mon("Mega Mawile"), _mon("Incineroar")
        boosted = _dmg(mawile, target, "Play Rough")
        plain = _dmg(self.without(mawile), target, "Play Rough")
        self.assertIn("Huge Power", boosted["ability_rules"])
        self.assertGreater(boosted["high"], plain["high"] * 1.8)

    def test_fire_mane_boosts_fire_moves_only(self):
        pyroar, target = _mon("Mega Pyroar (Male)"), _mon("Farigiraf")
        boosted = _dmg(pyroar, target, "Heat Wave")
        plain = _dmg(self.without(pyroar), target, "Heat Wave")
        self.assertIn("Fire Mane", boosted["ability_rules"])
        self.assertGreater(boosted["high"], plain["high"] * 1.4)

    def test_parental_bond_hits_twice_second_at_a_quarter(self):
        kangaskhan, target = _mon("Mega Kangaskhan"), _mon("Incineroar")
        result = _dmg(kangaskhan, target, "Hammer Arm")
        self.assertEqual((result["min_hits"], result["max_hits"]), (2, 2))
        self.assertEqual(result["hit_count_rule"], "Parental Bond")
        first, second = result["per_hit"]
        self.assertAlmostEqual(second["high"] / first["high"], 0.25, delta=0.03)
        plain = _dmg(self.without(kangaskhan), target, "Hammer Arm")
        self.assertEqual((plain["min_hits"], plain["max_hits"]), (1, 1))
        spread = _dmg(kangaskhan, target, "Hammer Arm", spread=True)
        self.assertEqual(spread["max_hits"], 1)              # spreadHit: no Parental Bond

    def test_dragonize_turns_normal_moves_into_dragon(self):
        feraligatr, target = _mon("Mega Feraligatr"), _mon("Incineroar")
        result = _dmg(feraligatr, target, "Double-Edge")
        self.assertEqual(result["move_type"], "Dragon")
        self.assertIn("Dragonize", result["ability_rules"])

    def test_mold_breaker_ignores_multiscale(self):
        gyarados, dragonite = _mon("Mega Gyarados"), _mon("Dragonite", ability="Multiscale")
        broken = _dmg(gyarados, dragonite, "Waterfall")
        plain = _dmg(self.without(gyarados), dragonite, "Waterfall")
        self.assertEqual(broken["defender_ability_rules"], ())
        self.assertIn("Multiscale", plain["defender_ability_rules"])
        self.assertGreater(broken["high"], plain["high"])
        self.assertIn("Mold Breaker", broken["ability_rules"])

    def test_lightning_rod_absorbs_electric_and_raises_spa(self):
        raichu = _mon("Raichu", ability="Lightning Rod")
        result = _dmg(_mon("Mega Raichu X"), raichu, "Thunderbolt")
        self.assertEqual(result["high"], 0)
        self.assertIn("Lightning Rod", result["defender_ability_rules"])
        self.assertEqual(result["defender_special_attack_stage_after"], 1)
        self.assertGreater(_dmg(_mon("Mega Raichu X"), _mon("Raichu", ability="Static"), "Thunderbolt")["high"], 0)



class B2IgnoreDefensiveTests(unittest.TestCase):
    """Investigación Mega Gallade (2026-09-15 T4): el log revela Inner Focus (dato correcto);
    el exceso venía de +1 Def (Stamina) que Sacred Sword ignora. Fuente: pokemon_showdown.json
    sacredsword/darkestlariat «ignoreDefensive» (Showdown data/moves.ts)."""

    def test_sacred_sword_and_darkest_lariat_ignore_defense_boosts(self):
        archaludon = _mon("Archaludon", ability="Stamina")
        for attacker, move in ((_mon("Mega Gallade"), "Sacred Sword"), (_mon("Incineroar"), "Darkest Lariat")):
            with self.subTest(move=move):
                plain = _dmg(attacker, archaludon, move)
                boosted = _dmg(attacker, archaludon, move, defense_boost=2)
                self.assertEqual(plain["high"], boosted["high"])
        flare = _mon("Incineroar")
        self.assertLess(_dmg(flare, archaludon, "Flare Blitz", defense_boost=2)["high"],
                        _dmg(flare, archaludon, "Flare Blitz")["high"])



class B3LoggedFieldAbilityTests(unittest.TestCase):
    """Protean: replay 2026-10-14 T1 («|-start|p2b: Greninja|typechange|Ice|[from] ability:
    Protean» antes del daño). Fairy Aura: afecta a cualquier atacante mientras Mega Floette esté activa
    (Showdown data/abilities.ts fairyaura.onAnyBasePower)."""

    HEADER = ["|player|p1|player|x|1000", "|player|p2|rival|y|1000",
              "|switch|p1a: Incineroar|Incineroar, L50, M|202/202", "|switch|p1b: Archaludon|Archaludon, L50, M|197/197",
              "|switch|p2a: Floette|Floette-Eternal, L50, F|100/100", "|switch|p2b: Greninja|Greninja, L50, M|100/100",
              "|turn|1"]

    def extract(self, *lines):
        from vgc_engine.damage_observation import extract_hits
        return extract_hits("\n".join([*self.HEADER, *lines, "|upkeep"]), match_id="b3", engine=ENGINE, my_side="p1")

    def test_typechange_sets_actor_types_and_gives_stab(self):
        from vgc_engine.damage_reconcile import calc_hit
        obs = self.extract("|detailschange|p2b: Greninja|Greninja-Mega, L50, M", "|-mega|p2b: Greninja|Greninja|Greninjite",
                           "|move|p2b: Greninja|Ice Beam|p1b: Archaludon",
                           "|-start|p2b: Greninja|typechange|Ice|[from] ability: Protean",
                           "|-damage|p1b: Archaludon|150/197")
        hit = next(h for h in obs.hits if h.move == "Ice Beam")
        self.assertEqual(hit.actor["types"], ["Ice"])
        greninja, archaludon = _mon("Mega Greninja"), _mon("Archaludon", ability="Stamina")
        typed = calc_hit(ENGINE, hit, greninja, archaludon)
        plain = ENGINE.damage(greninja, archaludon, "Ice Beam")
        self.assertGreater(typed["high"], plain["high"] * 1.4)

    def test_typechange_after_the_damage_line_does_not_rewrite_that_hit(self):
        """Fuente: replay 2026-10-16 T1 (Double Shock: «typechange|???/Fighting» tras el daño)."""
        obs = self.extract("|move|p2b: Greninja|Double Shock|p1a: Incineroar", "|-damage|p1a: Incineroar|100/202",
                           "|-start|p2b: Greninja|typechange|???/Fighting|[from] move: Double Shock",
                           "|move|p1a: Incineroar|Flare Blitz|p2b: Greninja", "|-damage|p2b: Greninja|60/100")
        shock = next(h for h in obs.hits if h.move == "Double Shock")
        self.assertNotIn("types", shock.actor)
        blitz = next(h for h in obs.hits if h.move == "Flare Blitz")
        self.assertEqual(blitz.target["types"], ["Fighting"])

    def test_mega_floette_aura_reaches_the_ally_attack(self):
        obs = self.extract("|detailschange|p2a: Floette|Floette-Mega, L50, F", "|-mega|p2a: Floette|Floette|Floettite",
                           "|move|p2b: Greninja|Dazzling Gleam|p1a: Incineroar|[spread] p1a,p1b",
                           "|-damage|p1a: Incineroar|180/202", "|-damage|p1b: Archaludon|190/197")
        hit = next(h for h in obs.hits if h.move == "Dazzling Gleam")
        self.assertIn("Fairy Aura", hit.field_state["field_abilities"])



class B4SessionAbilityTests(unittest.TestCase):
    """Fuente: pokemon_showdown.json (lightningrod, galewings, armortail, emergencyexit);
    replay 2026-10-22 rival (Volt Tackle absorbido por Lightning Rod de Raichu)."""

    def test_lightning_rod_redirects_single_target_electric_move(self):
        from vgc_engine.session import MoveAction
        session = BattleSession.create([_mon("Incineroar"), _mon("Raichu", ability="Lightning Rod")],
                                       [_mon("Mega Raichu X"), _mon("Incineroar")])
        events = session.resolve_actions(ENGINE, [MoveAction(1, 0, "Thunderbolt", 0, 0)])
        raichu = session.state.sides[0].active[1]
        self.assertEqual(events[0]["redirected_by"], "Lightning Rod")
        self.assertEqual(session.state.sides[0].active[0].current_hp, _mon("Incineroar").stat("hp"))
        self.assertEqual(raichu.special_attack_stage, 1)

    def test_gale_wings_gives_priority_at_full_hp(self):
        from vgc_engine.session import MoveAction
        talonflame = _mon("Talonflame", ability="Gale Wings")
        fast = ENGINE.create_pokemon("Mega Raichu X", stat_points={"spe": 32}, nature={"spe": 1.1})
        session = BattleSession.create([talonflame], [fast])
        events = session.resolve_actions(ENGINE, [MoveAction(1, 0, "Thunderbolt", 0, 0), MoveAction(0, 0, "Brave Bird", 1, 0)])
        self.assertEqual(events[0]["move"], "Brave Bird")

    def test_armor_tail_blocks_opposing_priority_on_holder_and_allies(self):
        from vgc_engine.session import MoveAction
        session = BattleSession.create([_mon("Incineroar"), _mon("Farigiraf", ability="Armor Tail")],
                                       [_mon("Incineroar"), _mon("Incineroar")])
        events = session.resolve_actions(ENGINE, [MoveAction(1, 0, "Fake Out", 0, 0)])
        self.assertEqual(events[0]["skipped"], "Armor Tail")

    def test_emergency_exit_flags_a_pending_switch(self):
        from vgc_engine.session import MoveAction
        session = BattleSession.create([_mon("Golisopod"), _mon("Incineroar"), _mon("Incineroar")],
                                       [_mon("Mega Raichu X")])
        events = session.resolve_actions(ENGINE, [MoveAction(1, 0, "Thunderbolt", 0, 0, roll="low")])
        golisopod = session.state.sides[0].active[0]
        self.assertLessEqual(golisopod.current_hp * 2, golisopod.pokemon.stat("hp"))
        self.assertTrue(events[0]["emergency_exit_pending"])


class C1MovePowerRuleTests(unittest.TestCase):
    """Fuente: pokemon_showdown.json, descripciones de Showdown data/moves.ts (freezedry, acrobatics,
    storedpower, lastrespects «X ≤ 100», ragefist «X ≤ 6», superfang, endeavor, hardpress, heavyslam,
    lashout, stompingtantrum, knockoff)."""

    def test_freeze_dry_is_super_effective_on_water(self):
        result = _dmg(_mon("Alolan Ninetales"), _mon("Mega Swampert"), "Freeze-Dry")
        self.assertEqual(result["effectiveness"], 4.0)     # Agua ×2 (regla) · Tierra ×2

    def test_acrobatics_doubles_without_item(self):
        hawlucha = _mon("Hawlucha", ability="Unburden")
        self.assertEqual(_dmg(hawlucha, _mon("Incineroar"), "Acrobatics")["power"], 110)
        self.assertEqual(_dmg(_mon("Hawlucha", "Sitrus Berry", "Unburden"), _mon("Incineroar"), "Acrobatics")["power"], 55)

    def test_stored_power_counts_positive_stages(self):
        result = _dmg(_mon("Mega Clefable"), _mon("Incineroar"), "Stored Power",
                      context=BattleContext(attacker_special_attack_stage=2, attacker_speed_stage=1,
                                            attacker_defense_stage=-1))
        self.assertEqual(result["power"], 80)

    def test_last_respects_and_rage_fist_use_explicit_counts_with_caps(self):
        basculegion, target = _mon("Basculegion (Male)"), _mon("Incineroar")
        self.assertEqual(_dmg(basculegion, target, "Last Respects", allies_fainted=2)["power"], 150)
        self.assertEqual(_dmg(basculegion, target, "Last Respects")["power"], 50)
        self.assertEqual(_dmg(_mon("Annihilape"), target, "Rage Fist", times_hit=9)["power"], 350)

    def test_super_fang_and_endeavor_are_fixed_damage(self):
        target = _mon("Incineroar")
        fang = _dmg(_mon("Mega Houndoom"), target, "Super Fang", defender_current_hp=151)
        self.assertEqual((fang["low"], fang["high"]), (75, 75))
        self.assertEqual(fang["fixed_damage_rule"], "superfang:half_target_current_hp")
        self.assertEqual(_dmg(_mon("Mega Houndoom"), _mon("Gholdengo"), "Super Fang")["high"], 0)  # Fantasma
        endeavor = _dmg(_mon("Whimsicott"), target, "Endeavor", attacker_current_hp=12, defender_current_hp=150)
        self.assertEqual(endeavor["high"], 138)
        self.assertEqual(_dmg(_mon("Whimsicott"), target, "Endeavor", attacker_current_hp=200)["high"], 0)

    def test_hard_press_scales_with_target_hp(self):
        target = _mon("Incineroar")
        self.assertEqual(_dmg(_mon("Snorlax"), target, "Hard Press")["power"], 100)
        half = target.stat("hp") // 2
        self.assertEqual(_dmg(_mon("Snorlax"), target, "Hard Press", defender_current_hp=half)["power"], 50)

    def test_heavy_slam_resolves_mega_weights(self):
        result = _dmg(_mon("Mega Aggron"), _mon("Grimmsnarl"), "Heavy Slam")   # 395 kg / 61 kg ≥ 5
        self.assertEqual(result["power"], 120)

    def test_lash_out_and_stomping_tantrum_double_on_explicit_flags(self):
        target = _mon("Incineroar")
        self.assertEqual(_dmg(_mon("Mega Tyranitar"), target, "Lash Out", stats_lowered_this_turn=True)["power"], 150)
        self.assertEqual(_dmg(_mon("Garchomp"), target, "Stomping Tantrum", last_move_failed=True)["power"], 150)
        self.assertEqual(_dmg(_mon("Garchomp"), target, "Stomping Tantrum")["power"], 75)

    def test_knock_off_boost_needs_a_removable_item(self):
        attacker = _mon("Mega Venusaur")
        self.assertEqual(_dmg(attacker, _mon("Incineroar", "Sitrus Berry"), "Knock Off")["power"], 97)
        self.assertEqual(_dmg(attacker, _mon("Incineroar"), "Knock Off")["power"], 65)
        mega = ENGINE.mega_evolve(_mon("Gardevoir", "Gardevoirite"))
        self.assertEqual(_dmg(attacker, mega, "Knock Off")["power"], 65)


class C2ObservedMoveStateTests(unittest.TestCase):
    """El auditor lee del log el estado que piden Last Respects, Rage Fist, Lash Out, Stomping Tantrum
    y Endeavor (fuentes: descripciones de Showdown en pokemon_showdown.json)."""

    def test_counters_from_the_log(self):
        from vgc_engine.damage_observation import extract_hits
        log = "\n".join([
            "|player|p1|player|x|1000", "|player|p2|rival|y|1000",
            "|switch|p1a: Incineroar|Incineroar, L50, M|202/202", "|switch|p1b: Archaludon|Archaludon, L50, M|197/197",
            "|switch|p2a: Garchomp|Garchomp, L50, M|100/100", "|switch|p2b: Basculegion|Basculegion, L50, M|100/100",
            "|turn|1",
            "|move|p2a: Garchomp|Earthquake|p1a: Incineroar|[spread] p1a,p1b", "|-immune|p1b: Archaludon",
            "|-damage|p1a: Incineroar|150/202",
            "|move|p1a: Incineroar|Fake Out|p2b: Basculegion", "|-damage|p2b: Basculegion|90/100",
            "|move|p2b: Basculegion|Wave Crash|p1a: Incineroar", "|-miss|p2b: Basculegion|p1a: Incineroar",
            "|faint|p2a: Garchomp", "|upkeep", "|turn|2",
            "|move|p1a: Incineroar|Parting Shot|p2b: Basculegion", "|-unboost|p2b: Basculegion|atk|1",
            "|move|p2b: Basculegion|Last Respects|p1a: Incineroar", "|-damage|p1a: Incineroar|20/202",
            "|upkeep"])
        obs = extract_hits(log, match_id="c2", engine=ENGINE, my_side="p1")
        hit = next(h for h in obs.hits if h.move == "Last Respects")
        self.assertEqual(hit.allies_fainted, 1)
        self.assertEqual(hit.times_hit, 1)                  # Fake Out
        self.assertTrue(hit.stats_lowered_this_turn)        # Parting Shot este turno
        self.assertTrue(hit.last_move_failed)               # Wave Crash falló (miss) el turno anterior
        self.assertEqual(hit.actor_hp, {"cur": 90, "max": 100, "exact": False})

    def test_consumed_item_survives_a_switch(self):
        """Fuente: replay 2026-10-02 (Indeedee gasta Psychic Seed, sale, vuelve y recibe
        Knock Off sin el ×1,5)."""
        from vgc_engine.damage_observation import extract_hits
        log = "\n".join([
            "|player|p1|player|x|1000", "|player|p2|rival|y|1000",
            "|switch|p1a: Tyranitar|Tyranitar, L50, M|100/100", "|switch|p1b: Sceptile|Sceptile, L50, M|100/100",
            "|switch|p2a: Indeedee|Indeedee-F, L50, F|177/177", "|switch|p2b: Pelipper|Pelipper, L50, M|137/137",
            "|-enditem|p2a: Indeedee|Psychic Seed", "|turn|1",
            "|switch|p2a: Incineroar|Incineroar, L50, M|202/202", "|upkeep", "|turn|2",
            "|switch|p2a: Indeedee|Indeedee-F, L50, F|177/177",
            "|move|p1a: Tyranitar|Knock Off|p2a: Indeedee", "|-damage|p2a: Indeedee|80/177", "|upkeep"])
        obs = extract_hits(log, match_id="c2b", engine=ENGINE, my_side="p2")
        hit = next(h for h in obs.hits if h.move == "Knock Off")
        self.assertEqual(hit.defender_item["source"], "consumed_before")



class D2MeganiumMegaTests(unittest.TestCase):
    """Fuente: replay 2026-10-16 T1 (detailschange a «Meganium-Mega» y luego
    «|-mega|p2a: Viola|Meganium|Meganiumite»): «Meganium» contiene «Mega» y deshacía la forma."""

    def test_mega_line_keeps_the_mega_form(self):
        from vgc_engine.replay_state import BattleState
        state = BattleState(engine=ENGINE)
        state.apply_lines(["|switch|p2a: Viola|Meganium, L50, F|100/100",
                           "|detailschange|p2a: Viola|Meganium-Mega, L50, F",
                           "|-mega|p2a: Viola|Meganium|Meganiumite"])
        self.assertEqual(state.active["p2a"].species, "Mega Meganium")



class D1SpeciesAliasTests(unittest.TestCase):
    """Etiquetas de Showdown vistas en los replays (avisos de replay_stats.py en la línea base)."""

    def test_aliases_resolve(self):
        expected = {"Floette": "Eternal Floette", "Aegislash-Blade": "Blade Aegislash (Blade Form)",
                    "Alcremie-Rainbow-Swirl": "Alcremie", "Toxtricity-Low-Key": "Low Key Toxtricity",
                    "Vivillon-Monsoon": "Vivillon"}
        for label, roster in expected.items():
            with self.subTest(label=label):
                self.assertEqual(ENGINE.resolve_species(label), roster)


class D4IllusionTests(unittest.TestCase):
    """Fuente: replay 2026-10-13 (Zoroark «Farigiraf» usa Night Daze, exclusivo de
    Zoroark; luego «|replace|...|Zoroark» y «|-end|...|Illusion»)."""

    LOG = ["|player|p1|rival|x|1000", "|player|p2|player|y|1000",
           "|poke|p1|Zoroark, L50, F|", "|poke|p1|Farigiraf, L50, F|",
           "|switch|p1a: Tasha|Farigiraf, L50, F|100/100", "|switch|p1b: Incineroar|Incineroar, L50, M|100/100",
           "|switch|p2a: Pelipper|Pelipper, L50, F|137/137", "|switch|p2b: Archaludon|Archaludon, L50, M|197/197",
           "|turn|1", "|move|p1a: Tasha|Night Daze|p2a: Pelipper", "|-damage|p2a: Pelipper|60/137",
           "|move|p2b: Archaludon|Flash Cannon|p1a: Tasha", "|-damage|p1a: Tasha|50/100", "|upkeep", "|turn|2"]

    def reconcile(self, lines):
        from vgc_engine.damage_observation import extract_hits
        from vgc_engine.damage_reconcile import OwnSet, reconcile_match
        obs = extract_hits("\n".join(lines), match_id="d4", engine=ENGINE, my_side="p2")
        own = {"Pelipper": OwnSet("Pelipper", "Damp Rock", "Drizzle", "Modest", {"hp": 32, "spa": 32, "spe": 2}),
               "Archaludon": OwnSet("Archaludon", "Leftovers", "Stamina", "Modest", {"hp": 32, "spa": 32, "def": 2})}
        return {h["move"]: h for h in reconcile_match(ENGINE, obs, own)["hits"]}

    def test_move_outside_the_shown_pool_is_possible_illusion(self):
        hits = self.reconcile([*self.LOG, "|upkeep"])
        self.assertEqual((hits["Night Daze"]["status"], hits["Night Daze"]["reason"]), ("excluded", "possible_illusion"))

    def test_broken_illusion_excludes_the_disguised_stint(self):
        hits = self.reconcile([*self.LOG, "|replace|p1a: Tasha|Zoroark, L50, F", "|-end|p1a: Tasha|Illusion",
                               "|upkeep"])
        self.assertEqual(hits["Flash Cannon"]["reason"], "illusion")

    def test_without_zoroark_in_preview_it_stays_an_engine_gap(self):
        lines = [line for line in self.LOG if "Zoroark" not in line]
        self.assertEqual(self.reconcile([*lines, "|upkeep"])["Night Daze"]["status"], "engine_gap")


class EReplayStatsMetricsTests(unittest.TestCase):
    """Métricas nuevas de replay_stats (prioridad E). Protocolo de Showdown: -mega, -enditem, -ability
    [from] ability: Trace, -immune; Elo en |player| y en el mensaje «rating»."""

    LOG = "\n".join([
        "|player|p1|player|x|1000", "|player|p2|rival|y|1100",
        "|poke|p1|Raichu, L50, F|", "|poke|p1|Hawlucha, L50, M|", "|poke|p2|Gardevoir, L50, F|",
        "|poke|p2|Raichu, L50, M|",
        "|switch|p1a: Raichu|Raichu, L50, F|100/100", "|switch|p1b: Hawlucha|Hawlucha, L50, M|100/100",
        "|switch|p2a: Gardevoir|Gardevoir, L50, F|100/100", "|switch|p2b: Raichu|Raichu, L50, M|100/100",
        "|-ability|p2a: Gardevoir|Lightning Rod|Trace|[from] ability: Trace|[of] p2b: Raichu",
        "|turn|1", "|t:|1790000000",
        "|turn|2",
        "|detailschange|p1a: Raichu|Raichu-Mega-X, L50, F", "|-mega|p1a: Raichu|Raichu|Raichunite X",
        "|-fieldstart|move: Electric Terrain|[from] ability: Electric Surge|[of] p1a: Raichu",
        "|-enditem|p1b: Hawlucha|Electric Seed", "|-boost|p1b: Hawlucha|def|1|[from] item: Electric Seed",
        "|move|p1a: Raichu|Thunderbolt|p2b: Raichu", "|-immune|p2b: Raichu",
        "|move|p1b: Hawlucha|Close Combat|p2a: Gardevoir", "|-immune|p2a: Gardevoir",
        "|upkeep", "|win|player"])

    def match(self, team=None):
        import tempfile
        from pathlib import Path
        from tools.replay_stats import run
        folder = Path(tempfile.mkdtemp())
        name = "Gen9ChampionsVGC2026RegMC-2026-10-28-player-rival"
        (folder / f"{name}.log").write_text(self.LOG, encoding="utf-8")
        profile = {"regulation_id": "REG_M_C", "showdown_format": "gen9championsvgc2026regmc",
                   "transformation": "mega", "game_type": "doubles", "replay_dirs": [], "folder": "reg-m-c"}
        return run("player", profile, [str(folder)], team_path=team)

    def test_mega_turn_seeds_trace_and_target_errors(self):
        m = self.match()["matches"][0]
        self.assertEqual(m["my_mega_turn"], 2)
        self.assertEqual(m["seed_consumption"], [{"side": "me", "species": "Hawlucha", "item": "Electric Seed",
                                                  "turn": 2, "unburden_possible": True}])
        self.assertEqual(m["opp_sets"]["Gardevoir"]["trace"],
                         [{"original": "Trace", "copied": "Lightning Rod", "from": "Raichu"}])
        self.assertEqual([e["move"] for e in m["target_errors"]], ["Thunderbolt", "Close Combat"])

    def test_off_paste_moves_with_team(self):
        import tempfile
        from pathlib import Path
        paste = Path(tempfile.mkdtemp()) / "team.md"
        paste.write_text("```\nRaichu @ Raichunite X\nAbility: Lightning Rod\nEVs: 32 SpA\n- Thunderbolt\n\n"
                         "Hawlucha @ Electric Seed\nAbility: Unburden\nEVs: 32 Atk\n- Acrobatics\n```\n", encoding="utf-8")
        m = self.match(str(paste))["matches"][0]
        self.assertEqual(m["off_paste_moves"], {"Hawlucha": ["Close Combat"]})

    def test_elo_gaps(self):
        from tools.replay_stats import elo_gaps
        a = {"id": "a", "date": "2026-10-01", "elo_before": 1080, "elo_after": 1100}
        b = {"id": "b", "date": "2026-10-02", "elo_before": 1120, "elo_after": 1130}
        c = {"id": "c", "date": "2026-10-02", "elo_before": 1130, "elo_after": None}
        self.assertEqual(elo_gaps([a, b, c]), [{"date": "2026-10-02", "after_match": "a", "next_match": "b",
                                                "elo_before": 1100, "elo_after": 1120, "diff": 20}])
        self.assertEqual(self.match()["elo_gaps"], [])


class D3SerebiiSpecialMovesTests(unittest.TestCase):
    """Fuente: https://www.serebii.net/pokedex-champions/rotom/ (tabla «Special Moves», columna Form:
    Overheat «Heat Rotom Only», Hydro Pump «Wash Rotom Only»...). Replays: Heat Rotom usa Overheat."""

    PAGE = """<table class="dextable"><tr><td><h3>Standard Moves</h3></td></tr>
      <tr><td><a href="/attackdex-champions/thunderbolt.shtml">Thunderbolt</a></td>
      <td><img alt="Thunderbolt - Electric-type"></td><td><img alt="Thunderbolt: Special Move"></td>
      <td>90</td><td>100</td><td>16</td><td>10</td></tr>
      <tr><td colspan="6">May paralyze.</td></tr></table>
      <table class="dextable"><thead><tr><td colspan="9" class="fooevo">Special Moves</th></tr>
      <tr><th>Attack Name</th><th>Form</th></tr>
      <tr><td rowspan="2"><a href="/attackdex-champions/overheat.shtml">Overheat</a></td>
      <td><img alt="Overheat - Fire-type"></td><td><img alt="Overheat: Special Move"></td>
      <td>130</td><td>90</td><td>8</td><td>--</td><td rowspan="2"><img alt="Heat Rotom" /></td></tr>
      <tr><td colspan="3">Lowers the user's Sp. Atk stat by 2 stages.</td><td colspan="3">Heat Rotom Only</td></tr>
      </thead></table>"""

    def test_form_only_moves_join_their_form(self):
        from vgc_engine.scrapers.serebii_movesets import choose_moveset, parse_movesets
        tables = parse_movesets(self.PAGE)
        forms = ["Heat Rotom", "Rotom"]
        title, moves, _ = choose_moveset("Heat Rotom", forms, tables)
        self.assertEqual([m["name"] for m in moves], ["Thunderbolt", "Overheat"])
        self.assertEqual(moves[1]["description"], "Lowers the user's Sp. Atk stat by 2 stages.")
        self.assertEqual(choose_moveset("Rotom", forms, tables)[1], tables["Standard Moves"])

    def test_catalog_gives_each_rotom_form_its_move(self):
        signature = {"Heat Rotom": "Overheat", "Wash Rotom": "Hydro Pump", "Frost Rotom": "Blizzard",
                     "Fan Rotom": "Air Slash", "Mow Rotom": "Leaf Storm"}
        for form, move in signature.items():
            with self.subTest(form=form):
                self.assertTrue(move in ENGINE.legal_moves(form), f"{form} sin {move}")
        self.assertNotIn("Overheat", ENGINE.legal_moves("Rotom"))


if __name__ == "__main__":
    unittest.main()
