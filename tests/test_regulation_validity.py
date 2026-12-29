"""P2-6: regulations declare valid_from/valid_to; the default regulation is the one in force unless VGC_REGULATION is set."""

import json
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from vgc_engine.regulations import DEFAULT_REGULATIONS_DIR, RegulationRepository, default_regulation_id


def at(text):
    return datetime.fromisoformat(text)


class RegulationValidityTests(unittest.TestCase):
    def test_current_by_date_and_handover_hour(self):
        repo = RegulationRepository()
        self.assertEqual(repo.current(at("2026-08-01T00:00:00+00:00")), "REG_M_B")
        self.assertEqual(repo.current(at("2026-12-02T01:00:00+00:00")), "REG_M_C")   # M-D starts 02:00 UTC
        self.assertEqual(repo.current(at("2026-12-02T03:00:00+00:00")), "REG_M_D")

    def test_env_overrides_date(self):
        with mock.patch.dict(os.environ, {"VGC_REGULATION": "REG_M_B"}):
            self.assertEqual(default_regulation_id(), "REG_M_B")

    def test_invalid_date_is_rejected(self):
        raw = json.loads((DEFAULT_REGULATIONS_DIR / "reg_m_d.json").read_text(encoding="utf-8"))
        raw["valid_from"] = "2 dic 2026"
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "reg_m_d.json").write_text(json.dumps(raw), encoding="utf-8")
            with self.assertRaises(ValueError):
                RegulationRepository(Path(tmp)).load("REG_M_D")


if __name__ == "__main__":
    unittest.main()
