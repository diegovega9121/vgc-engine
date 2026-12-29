import unittest
from pathlib import Path
from tempfile import gettempdir

from vgc_engine import replay_profiles
from tools.replay_stats import load_profile as cli_load_profile


class ReplayProfileDomainTests(unittest.TestCase):
    def test_domain_loader_and_cli_wrapper(self):
        self.assertEqual("REG_M_C", replay_profiles.load_profile("REG_M_C")["regulation_id"])
        absent = Path(gettempdir()) / "vgc_missing_profile_test"
        with self.assertRaises(ValueError):
            replay_profiles.load_profile("MISSING", absent)
        with self.assertRaises(SystemExit):
            cli_load_profile("MISSING", absent)


if __name__ == "__main__":
    unittest.main()
