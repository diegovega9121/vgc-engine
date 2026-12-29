"""In-memory session registry has bounded, explicit lifecycle semantics."""

from __future__ import annotations

import unittest

from vgc_engine.battle import BattleEngine
from vgc_engine.session import BattleSession
from vgc_engine.session_store import SessionStore


class SessionStoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = BattleEngine.for_regulation("REG_M_C")

    def _session(self) -> BattleSession:
        return BattleSession.create(
            [self.engine.create_pokemon("Blastoise")], [self.engine.create_pokemon("Archaludon")]
        )

    def test_add_get_and_remove(self) -> None:
        store = SessionStore()
        session = self._session()
        store.add(session)
        self.assertIs(session, store.get(session.session_id))
        store.remove(session.session_id)
        with self.assertRaisesRegex(ValueError, "unknown session"):
            store.get(session.session_id)

    def test_capacity_evicts_the_oldest_session(self) -> None:
        store = SessionStore(capacity=1)
        first, second = self._session(), self._session()
        store.add(first)
        store.add(second)
        with self.assertRaisesRegex(ValueError, "unknown session"):
            store.get(first.session_id)
        self.assertIs(second, store.get(second.session_id))


if __name__ == "__main__":
    unittest.main()
