"""Offline coverage for the public replay synchronizer."""

from __future__ import annotations

from email.utils import format_datetime
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import requests

from tools.scrape_showdown_replays import main
from vgc_engine.scrapers.showdown_replays import (
    FetchError, ReplaySynchronizer, Source, atomic_write, load_source,
    parse_search, replay_id, retry_after_seconds, valid_replay,
)

FMT = "gen9championsvgc2026regmc"
BO3 = FMT + "bo3"


def row(number: int, fmt: str = FMT, stamp: int | None = None) -> dict:
    return {"id": f"{fmt}-{number}", "uploadtime": stamp if stamp is not None else number,
            "format": "VGC", "players": ["a", "b"], "private": 0}


def replay(identity: str, fmt: str = FMT) -> bytes:
    return json.dumps({"id": identity, "formatid": fmt, "log": "|turn|1", "private": 0,
                       "players": ["a", "b"], "extra": {"preserved": True}}).encode()


class Response:
    def __init__(self, status: int, content: bytes = b"", headers: dict | None = None):
        self.status_code = status
        self.content = content
        self.headers = headers or {}


class FakeSession:
    def __init__(self, search: dict[tuple[str, int | None], list[dict]], failures: dict[str, list[Response]] | None = None):
        self.search = search
        self.failures = failures or {}
        self.calls: list[tuple[str, dict | None]] = []
        self.headers = {}

    def get(self, url: str, params: dict | None = None, timeout=None) -> Response:
        self.calls.append((url, params))
        self.last_timeout = timeout
        if self.failures.get(url):
            return self.failures[url].pop(0)
        if url.endswith("search.json"):
            records = self.search[(params["format"], params.get("before"))]
            return Response(200, json.dumps(records).encode())
        identity = url.rsplit("/", 1)[-1].removesuffix(".json")
        fmt = BO3 if identity.startswith(BO3 + "-") else FMT
        return Response(200, replay(identity, fmt))

    def close(self) -> None:
        pass


class ReplaySyncTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = Source("REG_M_C", (FMT,), self.root / "reg-m-c/replays/json")

    def sync(self, session: FakeSession, **kwargs) -> ReplaySynchronizer:
        return ReplaySynchronizer(self.source, session=session, sleep=lambda _: None,
                                  clock=lambda: 10.0, **kwargs)

    def test_search_parse_and_canonical_id(self) -> None:
        self.assertEqual([f"{FMT}-9", f"{FMT}-8"],
                         [x.id for x in parse_search([row(9), row(8)], FMT)])
        self.assertEqual(f"{FMT}-9", replay_id(f"{FMT}-9", FMT))
        with self.assertRaises(ValueError):
            replay_id("../escape", FMT)
        with self.assertRaises(ValueError):
            parse_search([row(8), row(9)], FMT)
        with self.assertRaises(ValueError):
            parse_search([dict(row(9), private=1)], FMT)

    def test_new_existing_and_second_run_are_idempotent(self) -> None:
        identity = f"{FMT}-9"
        self.source.output.mkdir(parents=True)
        (self.source.output / f"{identity}.json").write_bytes(replay(identity))
        search = {(FMT, None): [row(10), row(9)]}
        first_session = FakeSession(search)
        first = self.sync(first_session).run()
        self.assertEqual((1, 1), (first.formats[0].downloaded, first.formats[0].existing))
        self.assertEqual(replay(f"{FMT}-10"), (self.source.output / f"{FMT}-10.json").read_bytes())
        second_session = FakeSession(search)
        second = self.sync(second_session).run()
        self.assertEqual(0, second.formats[0].downloaded)
        self.assertEqual(1, len(second_session.calls))

    def test_missing_manifest_file_is_recovered(self) -> None:
        search = {(FMT, None): [row(10), row(9)]}
        self.sync(FakeSession(search)).run()
        (self.source.output / f"{FMT}-9.json").unlink()
        result = self.sync(FakeSession(search)).run()
        self.assertEqual(1, result.formats[0].downloaded)
        self.assertTrue((self.source.output / f"{FMT}-9.json").exists())

    def test_dry_run_counts_missing_manifest_id_once(self) -> None:
        search = {(FMT, None): [row(10), row(9)]}
        self.sync(FakeSession(search)).run()
        (self.source.output / f"{FMT}-9.json").unlink()
        result = self.sync(FakeSession(search), dry_run=True).run()
        self.assertEqual(1, result.formats[0].new)

    def test_interrupted_download_recovers_from_observed_manifest(self) -> None:
        search = {(FMT, None): [row(10), row(9)]}
        failed_url = f"https://replay.pokemonshowdown.com/{FMT}-9.json"
        first = self.sync(FakeSession(search, {failed_url: [Response(404)]})).run()
        self.assertEqual(1, first.errors)
        state = json.loads((self.source.output / "sync-state.json").read_text())
        self.assertIn(f"{FMT}-9", state["formats"][FMT]["observed_ids"])
        self.assertIsNone(state["formats"][FMT]["watermark"])
        second = self.sync(FakeSession(search)).run()
        self.assertEqual(1, second.formats[0].downloaded)

    def test_full_pagination_and_deduplication(self) -> None:
        first = [row(n) for n in range(101, 50, -1)]  # 51 results
        second = [row(51), row(50)]  # overlap at the cursor is harmless
        search = {(FMT, None): first, (FMT, 51): second}
        session = FakeSession(search)
        result = self.sync(session).run(full=True)
        self.assertEqual(52, result.formats[0].downloaded)
        self.assertEqual(2, len([x for x in session.calls if x[0].endswith("search.json")]))
        self.assertEqual(51, session.calls[52][1]["before"])

    def test_incremental_stops_at_watermark(self) -> None:
        self.sync(FakeSession({(FMT, None): [row(10), row(9)]})).run()
        session = FakeSession({(FMT, None): [row(11), row(10), row(9)]})
        result = self.sync(session).run()
        self.assertEqual(1, result.formats[0].downloaded)
        self.assertEqual(1, len([x for x in session.calls if x[0].endswith("search.json")]))

    def test_capped_window_does_not_advance_existing_watermark(self) -> None:
        self.sync(FakeSession({(FMT, None): [row(10)]})).run()
        first_page = [row(n) for n in range(110, 59, -1)]
        self.sync(FakeSession({(FMT, None): first_page})).run(max_pages=1)
        state = json.loads((self.source.output / "sync-state.json").read_text())
        self.assertEqual(10, state["formats"][FMT]["watermark"])

    def test_429_retry_after_and_5xx_backoff(self) -> None:
        url = "https://replay.pokemonshowdown.com/search.json"
        sleeps = []
        session = FakeSession({(FMT, None): []}, {url: [Response(429, headers={"Retry-After": "7"}), Response(503)]})
        sync = ReplaySynchronizer(self.source, session=session, sleep=sleeps.append, clock=lambda: 0.0)
        self.assertEqual(0, sync.run().errors)
        self.assertIn(7, sleeps)
        self.assertIn(2, sleeps)
        self.assertEqual(3, len(session.calls))

    def test_http_date_retry_after(self) -> None:
        now = datetime(2026, 9, 28, tzinfo=timezone.utc)
        self.assertEqual(5, retry_after_seconds(format_datetime(now + timedelta(seconds=5)), now))

    def test_exhausted_429_and_5xx_are_distinct(self) -> None:
        url = "https://replay.pokemonshowdown.com/search.json"
        for status, kind in ((429, "rate limited"), (503, "error temporal")):
            with self.subTest(status=status):
                session = FakeSession({}, {url: [Response(status) for _ in range(3)]})
                result = self.sync(session).run()
                self.assertIn(kind, result.formats[0].problems[0])
                self.assertEqual(3, len(session.calls))

    def test_invalid_json_does_not_replace_existing_file(self) -> None:
        identity = f"{FMT}-9"
        url = f"https://replay.pokemonshowdown.com/{identity}.json"
        session = FakeSession({(FMT, None): [row(9)]}, {url: [Response(200, b"not-json")]})
        result = self.sync(session).run()
        self.assertIn("JSON inválido", result.formats[0].problems[0])
        self.assertFalse((self.source.output / f"{identity}.json").exists())

    def test_atomic_write_cleans_temporary_file_on_failure(self) -> None:
        path = self.source.output / "example.json"
        atomic_write(path, b"old")
        with patch("vgc_engine.scrapers.showdown_replays.os.replace", side_effect=OSError("interrupted")):
            with self.assertRaises(OSError):
                atomic_write(path, b"new")
        self.assertEqual(b"old", path.read_bytes())
        self.assertEqual(["example.json"], [p.name for p in path.parent.iterdir()])

    def test_config_supports_multiple_formats(self) -> None:
        config = self.root / "sources.json"
        config.write_text(json.dumps({"schema_version": 1, "regulations": {
            "REG_M_C": {"formats": [FMT, BO3], "output": "reg-m-c/replays/json"}}}))
        source = load_source(config, "reg_m_c", self.root)
        self.assertEqual((FMT, BO3), source.formats)
        result = ReplaySynchronizer(source, session=FakeSession({(FMT, None): [], (BO3, None): []}),
                                    sleep=lambda _: None, clock=lambda: 0.0).run()
        self.assertEqual([FMT, BO3], [item.format_id for item in result.formats])

    def test_dry_run_has_no_writes_or_replay_requests(self) -> None:
        session = FakeSession({(FMT, None): [row(9)]})
        result = self.sync(session, dry_run=True).run()
        self.assertEqual((1, 0), (result.formats[0].new, result.formats[0].downloaded))
        self.assertFalse(self.source.output.exists())
        self.assertEqual(1, len(session.calls))

    def test_max_replays_limits_live_smoke_and_preserves_followup(self) -> None:
        search = {(FMT, None): [row(10), row(9)]}
        first = self.sync(FakeSession(search)).run(max_pages=1, max_replays=1)
        self.assertEqual(1, first.formats[0].downloaded)
        state = json.loads((self.source.output / "sync-state.json").read_text())
        self.assertIsNone(state["formats"][FMT]["watermark"])
        second = self.sync(FakeSession(search)).run(max_pages=1, max_replays=1)
        self.assertEqual(0, second.formats[0].downloaded)
        full_recent = self.sync(FakeSession(search)).run()
        self.assertEqual(1, full_recent.formats[0].downloaded)

    def test_cli_argument_validation(self) -> None:
        with self.assertRaises(SystemExit):
            main(["REG_M_C", "--delay", "0"])


if __name__ == "__main__":
    unittest.main()
