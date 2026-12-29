"""HitObservation extraction (vgc_engine/damage_observation.py) over real and synthetic logs."""

from __future__ import annotations

import unittest
from pathlib import Path

from vgc_engine.battle import BattleEngine
from vgc_engine.damage_observation import declared_hit, extract_hits, find_my_side
from vgc_engine.replay_state import BattleState

FIXTURES = Path(__file__).parent / "fixtures" / "damage_audit"
PREFIX = "Gen9ChampionsVGC2026RegMC-"
RIVAL12 = PREFIX + "2026-10-06-player-rival12"
RIVAL08 = PREFIX + "2026-09-28-player-rival08"
HEADER = ["|player|p1|player|x|1000", "|player|p2|rival|y|1000",
          "|switch|p1a: Pelipper|Pelipper, L50, F|137/137", "|switch|p1b: Gardevoir|Gardevoir, L50, F|145/145",
          "|switch|p2a: Incineroar|Incineroar, L50, M|100/100", "|switch|p2b: Rillaboom|Rillaboom, L50, M|100/100",
          "|-weather|RainDance|[from] ability: Drizzle|[of] p1a: Pelipper", "|turn|1"]


def synthetic(*lines: str, engine: BattleEngine | None = None):
    log = "\n".join([*HEADER, *lines, "|upkeep"])
    return extract_hits(log, match_id="synthetic", engine=engine, my_side="p1")


class RealLogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = BattleEngine.for_regulation("REG_M_C")

    def load(self, match_id: str):
        log = (FIXTURES / f"{match_id}.log").read_text(encoding="utf-8")
        return extract_hits(log, match_id=match_id, engine=self.engine, my_side=find_my_side(log, "player"))

    def find(self, obs, turn: int, move: str, target: str | None = None):
        return next(h for h in obs.hits if h.turn == turn and h.move == move
                    and (target is None or h.target["species"] == target))

    def test_rival12_flash_cannon_keeps_the_electro_shot_boost(self) -> None:
        hit = self.find(self.load(RIVAL12), 7, "Flash Cannon")
        self.assertEqual(hit.attacker_boosts["spa"], 1)
        self.assertEqual(hit.field_state["weather"], "sun")
        self.assertEqual((hit.hp_before["cur"], hit.hp_after["cur"]), (56, 30))
        self.assertFalse(hit.hp_after["exact"])            # rival: percentage over 100
        self.assertEqual(hit.target["species"], "Mega Charizard Y")
        self.assertEqual(hit.effectiveness, "resisted")

    def test_own_side_hp_is_exact_and_rival_hp_is_a_percentage(self) -> None:
        obs = self.load(RIVAL12)
        own = self.find(obs, 2, "Iron Head")
        self.assertEqual((own.hp_before["cur"], own.hp_before["max"], own.hp_before["exact"]), (137, 137, True))
        self.assertFalse(self.find(obs, 2, "Electro Shot").hp_before["exact"])

    def test_disguise_and_protect_are_exclusions_not_hits(self) -> None:
        obs = self.load(RIVAL12)
        disguise = self.find(obs, 5, "Expanding Force", "Mimikyu")
        self.assertEqual(disguise.exclusion, "disguise")
        self.assertTrue(disguise.spread)
        self.assertEqual(len(disguise.spread_targets), 2)
        self.assertEqual(self.find(obs, 4, "Weather Ball").exclusion, "protect")
        self.assertIn("from:pokemon: Mimikyu-Busted", [row["reason"] for row in obs.ignored])

    def test_knockout_hit_is_a_lower_bound_only(self) -> None:
        obs = self.load(RIVAL12)
        hit = self.find(obs, 5, "Flash Cannon", "Mimikyu")
        self.assertEqual((hit.hp_before["cur"], hit.hp_after["cur"]), (27, 0))
        self.assertTrue(hit.lower_bound_only)
        self.assertEqual(hit.lower_bound_reason, "faint")
        self.assertIsNone(hit.exclusion)

    def test_life_orb_is_revealed_by_its_recoil_after_the_hit(self) -> None:
        hit = self.find(self.load(RIVAL12), 3, "Play Rough")
        self.assertEqual(hit.attacker_item, {"value": "Life Orb", "source": "revealed_in_move"})

    def test_mega_forms_use_the_form_species(self) -> None:
        obs = self.load(RIVAL08)
        hit = self.find(obs, 2, "Hyper Voice", "Mega Raichu Y")
        self.assertTrue(hit.actor["mega"])
        self.assertEqual(hit.actor["species"], "Mega Gardevoir")
        self.assertEqual((hit.hp_before["cur"], hit.hp_after["cur"]), (100, 28))

    def test_spread_reduction_counts_the_targets_when_the_move_is_used_even_if_one_protects(self) -> None:
        hit = self.find(self.load(RIVAL08), 1, "Hyper Voice", "Incineroar")
        self.assertEqual(hit.spread_targets, ["p2b"])      # |move|...|[spread] p2b: only one target was hit
        self.assertTrue(hit.spread)                         # but Raichu was a target (it protected)

    def test_single_foe_left_means_no_spread_reduction(self) -> None:
        obs = synthetic("|move|p2a: Incineroar|Protect|p2a: Incineroar",
                        "|move|p1b: Gardevoir|Hyper Voice|p2b: Rillaboom", "|-damage|p2b: Rillaboom|50/100",
                        engine=self.engine)
        self.assertTrue(obs.hits[0].spread)                  # both foes still alive when Hyper Voice is used
        faint = synthetic("|move|p1a: Pelipper|Hurricane|p2a: Incineroar", "|-damage|p2a: Incineroar|0 fnt",
                          "|faint|p2a: Incineroar", "|move|p1b: Gardevoir|Hyper Voice|p2b: Rillaboom",
                          "|-damage|p2b: Rillaboom|50/100", engine=self.engine)
        self.assertFalse(faint.hits[1].spread)

    def test_mega_command_in_real_logs_keeps_the_mega_species(self) -> None:
        state = BattleState.from_log("\n".join([
            "|switch|p1a: Raichu|Raichu, L50, F|100/100", "|detailschange|p1a: Raichu|Raichu-Mega-Y, L50, F",
            "|-mega|p1a: Raichu|Raichu|Raichunite Y"]), engine=self.engine)
        self.assertEqual(state.active["p1a"].species, "Mega Raichu Y")
        self.assertTrue(state.active["p1a"].mega)


class SyntheticLogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = BattleEngine.for_regulation("REG_M_C")

    def test_damage_is_measured_before_the_sitrus_heal(self) -> None:
        obs = synthetic("|move|p1a: Pelipper|Weather Ball|p2a: Incineroar", "|-damage|p2a: Incineroar|40/100",
                        "|-enditem|p2a: Incineroar|Sitrus Berry|[eat]",
                        "|-heal|p2a: Incineroar|65/100|[from] item: Sitrus Berry", engine=self.engine)
        (hit,) = obs.hits
        self.assertEqual((hit.hp_before["cur"], hit.hp_after["cur"]), (100, 40))
        self.assertEqual(hit.defender_item, {"value": "Sitrus Berry", "source": "revealed_in_move"})

    def test_reducing_berry_consumed_before_the_damage_line_belongs_to_that_hit(self) -> None:
        obs = synthetic("|move|p1a: Pelipper|Weather Ball|p2a: Incineroar", "|-supereffective|p2a: Incineroar|1",
                        "|-enditem|p2a: Incineroar|Passho Berry|[eat]",
                        "|-enditem|p2a: Incineroar|Passho Berry|[weaken]", "|-damage|p2a: Incineroar|55/100",
                        engine=self.engine)
        (hit,) = obs.hits
        self.assertEqual(hit.defender_item, {"value": "Passho Berry", "source": "revealed_in_move"})
        self.assertEqual(hit.effectiveness, "super")

    def test_consumed_item_is_gone_for_later_hits(self) -> None:
        obs = synthetic("|move|p1a: Pelipper|Weather Ball|p2a: Incineroar", "|-damage|p2a: Incineroar|40/100",
                        "|-enditem|p2a: Incineroar|Sitrus Berry|[eat]",
                        "|move|p1b: Gardevoir|Hyper Voice|p2a: Incineroar|[spread] p2a,p2b",
                        "|-damage|p2a: Incineroar|20/100", "|-damage|p2b: Rillaboom|50/100", engine=self.engine)
        self.assertEqual(obs.hits[1].defender_item["source"], "consumed_before")
        self.assertIsNone(obs.hits[1].defender_item["value"])

    def test_critical_helping_hand_and_multi_hit(self) -> None:
        obs = synthetic("|move|p1b: Gardevoir|Helping Hand|p1a: Pelipper",
                        "|-singleturn|p1a: Pelipper|Helping Hand|[of] p1b: Gardevoir",
                        "|move|p1a: Pelipper|Hurricane|p2a: Incineroar", "|-crit|p2a: Incineroar",
                        "|-damage|p2a: Incineroar|30/100",
                        "|move|p2b: Rillaboom|Rock Blast|p1a: Pelipper", "|-damage|p1a: Pelipper|120/137",
                        "|-damage|p1a: Pelipper|100/137", "|-hitcount|p1a: Pelipper|2", engine=self.engine)
        crit, multi = obs.hits
        self.assertTrue(crit.critical)
        self.assertTrue(crit.helping_hand)
        self.assertFalse(multi.helping_hand)
        self.assertEqual((multi.hit_count, multi.hp_before["cur"], multi.hp_after["cur"]), (2, 137, 100))

    def test_substitute_immunity_and_recoil_are_not_hits(self) -> None:
        obs = synthetic("|move|p1a: Pelipper|Weather Ball|p2a: Incineroar", "|-activate|p2a: Incineroar|Substitute|[damage]",
                        "|move|p1b: Gardevoir|Hyper Voice|p2b: Rillaboom|[spread] p2b", "|-immune|p2b: Rillaboom",
                        "|move|p2a: Incineroar|Flare Blitz|p1a: Pelipper", "|-damage|p1a: Pelipper|90/137",
                        "|-damage|p2a: Incineroar|90/100|[from] Recoil", engine=self.engine)
        self.assertEqual([h.exclusion for h in obs.hits], ["substitute", "immune", None])
        self.assertEqual(len(obs.ignored), 1)

    def test_hit_count_without_direct_damage_does_not_crash(self) -> None:
        obs = synthetic("|move|p1a: Pelipper|Rock Blast|p2a: Incineroar",
                        "|-activate|p2a: Incineroar|Substitute|[damage]", "|-hitcount|p2a: Incineroar|2",
                        engine=self.engine)
        self.assertEqual([h.exclusion for h in obs.hits], ["substitute"])

    def test_declared_hit_marks_known_side_exact_and_rival_percentage(self) -> None:
        hit = declared_hit(known_species="Archaludon", rival_species="Mega Raichu X", known_role="defender",
                           move="Focus Blast", hp_before=197, hp_after=11, known_max_hp=197)
        self.assertTrue(hit.hp_after["exact"])
        self.assertEqual(hit.actor["side"], "p2")


if __name__ == "__main__":
    unittest.main()
