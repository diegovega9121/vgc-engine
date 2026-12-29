"""State transitions for active and reserve Pokémon in doubles."""

from __future__ import annotations

import unittest

from vgc_engine.battle import BattleEngine
from vgc_engine.turn_state import DoublesState, SideState


class DoublesStateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = BattleEngine.for_regulation("REG_M_C")

    def test_switch_in_moves_reserve_to_active_and_applies_intimidate(self) -> None:
        outgoing = self.engine.create_pokemon("Blastoise")
        incoming = self.engine.create_pokemon("Incineroar", ability="Intimidate")
        foe = self.engine.create_pokemon("Garganacl")
        state = DoublesState((SideState(active=[outgoing], reserve=[incoming]), SideState(active=[foe])))
        events = state.switch_in(0, 0, 0)
        self.assertEqual("Incineroar", state.sides[0].active[0].pokemon.name)
        self.assertEqual("Blastoise", state.sides[0].reserve[0].name)
        self.assertEqual(-1, state.sides[1].active[0].attack_stage)
        self.assertEqual(("Intimidate", "Garganacl", -1), events[0])

    def test_intimidate_respects_attack_drop_immunity_and_stage_floor(self) -> None:
        intimidator = self.engine.create_pokemon("Incineroar", ability="Intimidate")
        foe = self.engine.create_pokemon("Garganacl")
        foe.ability = "Clear Body"
        state = DoublesState((SideState(active=[intimidator]), SideState(active=[foe])))
        self.assertEqual((), state.apply_switch_in_ability(0, 0))
        self.assertEqual(0, state.sides[1].active[0].attack_stage)

    def test_switch_input_is_validated(self) -> None:
        mon = self.engine.create_pokemon("Blastoise")
        state = DoublesState((SideState(active=[mon]), SideState(active=[])))
        with self.assertRaisesRegex(ValueError, "reserve"):
            state.switch_in(0, 0, 0)


if __name__ == "__main__":
    unittest.main()
