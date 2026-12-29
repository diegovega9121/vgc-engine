"""Dependency bounds and MCP import smoke test."""

from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class DependencyContractTests(unittest.TestCase):
    def test_mcp_v1_and_pydantic_v2_are_bounded(self):
        requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
        self.assertIn("mcp[cli]>=1.2,<2", requirements)
        self.assertIn("pydantic>=2,<3", requirements)

    def test_mcp_server_imports(self):
        from tools import mcp_server
        self.assertIsNotNone(mcp_server.mcp)


if __name__ == "__main__":
    unittest.main()
