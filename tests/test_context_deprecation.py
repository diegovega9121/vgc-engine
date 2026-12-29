import asyncio
import json
import unittest
import warnings

from tools import mcp_server
from vgc_engine.battle import BattleEngine
from vgc_engine.context import BattleContext
from tools import champcalc


class ContextDeprecationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.for_regulation("REG_M_C")

    def test_nondefault_legacy_kwarg_warns_and_preserves_damage(self):
        attacker = self.engine.create_pokemon("Blastoise")
        defender = self.engine.create_pokemon("Incineroar")
        with self.assertWarns(DeprecationWarning):
            old = self.engine.damage(attacker, defender, "Surf", rain=True)
        new = self.engine.damage(attacker, defender, "Surf", context=BattleContext(weather="rain"))
        self.assertEqual((old["low"], old["high"]), (new["low"], new["high"]))

    def test_mcp_old_and_context_stage_fields_agree(self):
        common = {"attacker": mcp_server.MonSpec(name="Blastoise"),
                  "defender": mcp_server.MonSpec(name="Incineroar"), "move": "Surf"}
        old = json.loads(asyncio.run(mcp_server.vgc_calculate_damage(
            mcp_server.DamageInput(**common, rain=True, attack_boost=2, defense_boost=1))))
        new = json.loads(asyncio.run(mcp_server.vgc_calculate_damage(
            mcp_server.DamageInput(**common, weather="rain", attacker_spa_stage=2,
                                   defender_spd_stage=1))))
        self.assertEqual((old["low"], old["high"]), (new["low"], new["high"]))

    def test_mcp_rejects_conflicting_stages(self):
        common = {"attacker": mcp_server.MonSpec(name="Blastoise"),
                  "defender": mcp_server.MonSpec(name="Incineroar"), "move": "Surf"}
        for fields in ({"attack_boost": 1, "attacker_spa_stage": 1},
                       {"defense_boost": 1, "defender_spd_stage": 1}):
            with self.subTest(fields=fields):
                result = json.loads(asyncio.run(mcp_server.vgc_calculate_damage(
                    mcp_server.DamageInput(**common, **fields))))
                self.assertEqual("invalid_input", result["error"]["code"])

    def test_champcalc_builds_context_without_warning(self):
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", DeprecationWarning)
            champcalc.dmg(champcalc.Mon("Blastoise"), champcalc.Mon("Incineroar"),
                          "Surf", rain=True, boost_a=1)
        self.assertFalse([item for item in caught if issubclass(item.category, DeprecationWarning)])


if __name__ == "__main__":
    unittest.main()
