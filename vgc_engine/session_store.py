"""Bounded in-memory storage for transport adapters serving battle sessions."""

from __future__ import annotations

from collections import OrderedDict

from .session import BattleSession


class SessionStore:
    """Process-local LRU store; callers must treat sessions as ephemeral."""

    def __init__(self, capacity: int = 100) -> None:
        if capacity < 1:
            raise ValueError("capacity must be positive")
        self.capacity = capacity
        self._sessions: OrderedDict[str, BattleSession] = OrderedDict()

    def add(self, session: BattleSession) -> None:
        self._sessions[session.session_id] = session
        self._sessions.move_to_end(session.session_id)
        while len(self._sessions) > self.capacity:
            self._sessions.popitem(last=False)

    def get(self, session_id: str) -> BattleSession:
        try:
            session = self._sessions[session_id]
        except KeyError as error:
            raise ValueError(f"unknown session {session_id!r}; create a new session") from error
        self._sessions.move_to_end(session_id)
        return session

    def remove(self, session_id: str) -> None:
        if session_id not in self._sessions:
            raise ValueError(f"unknown session {session_id!r}")
        del self._sessions[session_id]
