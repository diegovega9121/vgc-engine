"""MCP session endpoints delegate to the bounded session lifecycle."""

from __future__ import annotations

import asyncio
import json
import unittest

from tools import mcp_server
from vgc_engine.session_store import SessionStore


class McpSessionTests(unittest.TestCase):
    def setUp(self) -> None:
        mcp_server._SESSIONS = SessionStore()

    def test_start_snapshot_switch_and_close_session(self) -> None:
        started = json.loads(asyncio.run(mcp_server.vgc_session_start(mcp_server.SessionStartInput(
            left_team=[mcp_server.MonSpec(name="Blastoise"), mcp_server.MonSpec(name="Incineroar")],
            right_team=[mcp_server.MonSpec(name="Archaludon")],
            initial_active_count=1,
        ))))
        session_id = started["session_id"]
        self.assertTrue(started["warnings"])
        switched = json.loads(asyncio.run(mcp_server.vgc_session_switch(mcp_server.SessionSwitchInput(
            session_id=session_id, side=0, active_slot=0, reserve_index=0,
        ))))
        self.assertEqual("Incineroar", switched["session"]["sides"][0]["active"][0])
        snapshot = json.loads(asyncio.run(mcp_server.vgc_session_snapshot(
            mcp_server.SessionIdInput(session_id=session_id)
        )))
        self.assertEqual(session_id, snapshot["session_id"])
        self.assertTrue(snapshot["warnings"])
        resolved = json.loads(asyncio.run(mcp_server.vgc_session_resolve_actions(
            mcp_server.SessionResolveInput(session_id=session_id, actions=[mcp_server.SessionMoveActionInput(
                side=0, active_slot=0, move="Darkest Lariat", target_side=1, target_slot=0,
            )])
        )))
        self.assertEqual("move", resolved["events"][0]["kind"])
        closed = json.loads(asyncio.run(mcp_server.vgc_session_close(
            mcp_server.SessionIdInput(session_id=session_id)
        )))
        self.assertEqual(session_id, closed["closed"])

    def test_initial_trick_room_and_compact_snapshots(self) -> None:
        started = json.loads(asyncio.run(mcp_server.vgc_session_start(mcp_server.SessionStartInput(
            left_team=[mcp_server.MonSpec(name="Incineroar")],
            right_team=[mcp_server.MonSpec(name="Blastoise")],
            trick_room=True, tailwind_sides=[1],
        ))))
        self.assertTrue(started["field"]["trick_room"])
        self.assertTrue(started["field"]["defender_tailwind"])
        self.assertNotIn("events", started)
        self.assertEqual(0, started["event_count"])
        session_id = started["session_id"]
        resolved = json.loads(asyncio.run(mcp_server.vgc_session_resolve_actions(
            mcp_server.SessionResolveInput(session_id=session_id, actions=[
                mcp_server.SessionMoveActionInput(side=0, active_slot=0, move="Darkest Lariat", target_side=1, target_slot=0),
                mcp_server.SessionMoveActionInput(side=1, active_slot=0, move="Hydro Pump", target_side=0, target_slot=0),
            ]))))
        self.assertEqual(0, resolved["events"][0]["side"])
        self.assertNotIn("events", resolved["session"])
        self.assertEqual(len(resolved["events"]), resolved["session"]["event_count"])
        compact = json.loads(asyncio.run(mcp_server.vgc_session_snapshot(
            mcp_server.SessionIdInput(session_id=session_id))))
        self.assertNotIn("events", compact)
        full = json.loads(asyncio.run(mcp_server.vgc_session_snapshot(
            mcp_server.SessionIdInput(session_id=session_id, include_events=True))))
        self.assertEqual(full["event_count"], len(full["events"]))


class ResponseFormattingTests(unittest.TestCase):
    def test_json_helper_matches_the_original_inline_call(self) -> None:
        payload = {"a": 1, "b": [1, 2]}
        self.assertEqual(json.dumps(payload, indent=2, ensure_ascii=False), mcp_server._json(payload))


if __name__ == "__main__":
    unittest.main()
