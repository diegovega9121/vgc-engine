"""Conservative, resumable acquisition of public Showdown replay JSON.

Only replay metadata and raw JSON live here. No battle rules or transformations.
API: https://github.com/smogon/pokemon-showdown-client/blob/master/WEB-API.md
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import os
from pathlib import Path
import re
import tempfile
import time
from typing import Any

import requests

BASE_URL = "https://replay.pokemonshowdown.com"
SEARCH_URL = f"{BASE_URL}/search.json"
USER_AGENT = "VGC-Engine-Replay-Sync/1.0 (+public research; 1 request/second minimum)"
PAGE_SIZE_WITH_LOOKAHEAD = 51
MAX_ATTEMPTS = 3
TIMEOUT = (10, 30)
FORMAT_RE = re.compile(r"[a-z0-9]+\Z")


@dataclass(frozen=True)
class Source:
    regulation_id: str
    formats: tuple[str, ...]
    output: Path


@dataclass(frozen=True)
class ReplayEntry:
    id: str
    uploadtime: int


@dataclass
class FormatResult:
    format_id: str
    found: int = 0
    new: int = 0
    downloaded: int = 0
    existing: int = 0
    problems: list[str] = field(default_factory=list)


@dataclass
class SyncResult:
    source: Source
    formats: list[FormatResult]
    dry_run: bool

    @property
    def errors(self) -> int:
        return sum(len(item.problems) for item in self.formats)

    def render(self, root: Path) -> str:
        lines = [f"Regulation: {self.source.regulation_id}"]
        for item in self.formats:
            lines.extend([
                "", item.format_id,
                f"  encontrados: {item.found}",
                f"  nuevos: {item.new}",
                f"  descargados: {item.downloaded}",
                f"  existentes: {item.existing}",
                f"  errores: {len(item.problems)}",
            ])
            for problem in item.problems:
                lines.append(f"  pendiente: {problem}")
        lines.extend([
            "", f"Total descargados: {sum(item.downloaded for item in self.formats)}",
            f"Destino: {self.source.output.relative_to(root).as_posix()}/",
        ])
        if self.dry_run:
            lines.append(f"Dry-run: {sum(item.new for item in self.formats)} replays por descargar; sin escrituras")
        return "\n".join(lines)


class FetchError(Exception):
    def __init__(self, kind: str, detail: str):
        super().__init__(detail)
        self.kind = kind


def load_source(config_path: Path, regulation_id: str, root: Path) -> Source:
    config = json.loads(config_path.read_text(encoding="utf-8"))
    if config.get("schema_version") != 1:
        raise ValueError("Unsupported Showdown replay configuration version")
    regulation_id = regulation_id.upper()
    entry = config.get("regulations", {}).get(regulation_id)
    if not isinstance(entry, dict):
        raise ValueError(f"No Showdown replay source configured for {regulation_id}")
    formats = entry.get("formats")
    if not isinstance(formats, list) or not formats or any(
        not isinstance(fmt, str) or not FORMAT_RE.fullmatch(fmt) for fmt in formats
    ) or len(set(formats)) != len(formats):
        raise ValueError(f"Invalid Showdown formats for {regulation_id}")
    output_value = entry.get("output")
    if not isinstance(output_value, str) or not output_value:
        raise ValueError(f"Invalid output path for {regulation_id}")
    output = (root / output_value).resolve()
    if not output.is_relative_to(root.resolve()):
        raise ValueError("Replay output must be inside the repository")
    return Source(regulation_id, tuple(formats), output)


def replay_id(value: Any, format_id: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(re.escape(format_id) + r"-[0-9]+", value):
        raise ValueError(f"Invalid replay ID for {format_id}: {value!r}")
    return value


def parse_search(payload: Any, format_id: str) -> list[ReplayEntry]:
    if not isinstance(payload, list) or len(payload) > PAGE_SIZE_WITH_LOOKAHEAD:
        raise ValueError("Invalid Showdown search response")
    entries = []
    previous = None
    for row in payload:
        if not isinstance(row, dict) or row.get("private") not in (0, False):
            raise ValueError("Search response contains an invalid or private replay")
        identity = replay_id(row.get("id"), format_id)
        timestamp = row.get("uploadtime")
        if not isinstance(timestamp, int) or isinstance(timestamp, bool) or timestamp <= 0:
            raise ValueError(f"Invalid uploadtime for {identity}")
        if previous is not None and timestamp > previous:
            raise ValueError("Showdown search results are not newest first")
        entries.append(ReplayEntry(identity, timestamp))
        previous = timestamp
    return entries


def valid_replay(raw: bytes, identity: str, format_id: str) -> bool:
    try:
        payload = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return False
    return (isinstance(payload, dict) and payload.get("id") == identity
            and payload.get("formatid") == format_id and isinstance(payload.get("log"), str)
            and payload.get("private") in (0, False))


def atomic_write(path: Path, raw: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", dir=path.parent, prefix=f".{path.name}.",
                                         suffix=".tmp", delete=False) as file:
            temporary = Path(file.name)
            file.write(raw)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def retry_after_seconds(value: str | None, now: datetime | None = None) -> float | None:
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        try:
            date = parsedate_to_datetime(value)
            if date.tzinfo is None:
                return None
            return max(0.0, (date - (now or datetime.now(timezone.utc))).total_seconds())
        except (TypeError, ValueError, OverflowError):
            return None


class ReplaySynchronizer:
    def __init__(self, source: Source, *, delay: float = 1.0, dry_run: bool = False,
                 session: requests.Session | None = None, sleep=time.sleep, clock=time.monotonic):
        if delay < 1:
            raise ValueError("Delay must be at least one second")
        self.source = source
        self.delay = delay
        self.dry_run = dry_run
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json"})
        self._owns_session = session is None
        self.sleep = sleep
        self.clock = clock
        self.last_request: float | None = None
        self.state_path = source.output / "sync-state.json"
        self.state = self._read_state()

    def __enter__(self) -> ReplaySynchronizer:
        return self

    def __exit__(self, *unused: object) -> None:
        if self._owns_session:
            self.session.close()

    def _read_state(self) -> dict:
        if not self.state_path.exists():
            return {"schema_version": 1, "formats": {}}
        state = json.loads(self.state_path.read_text(encoding="utf-8"))
        if not isinstance(state, dict) or state.get("schema_version") != 1 or not isinstance(state.get("formats"), dict):
            raise ValueError(f"Invalid sync state: {self.state_path}")
        for format_id, info in state["formats"].items():
            if not isinstance(format_id, str) or not FORMAT_RE.fullmatch(format_id) or not isinstance(info, dict):
                raise ValueError(f"Invalid sync state: {self.state_path}")
            identities = info.get("observed_ids")
            watermark = info.get("watermark")
            if (not isinstance(identities, list) or
                    any(not isinstance(identity, str) or not re.fullmatch(
                        re.escape(format_id) + r"-[0-9]+", identity) for identity in identities) or
                    watermark is not None and (not isinstance(watermark, int) or watermark < 1)):
                raise ValueError(f"Invalid sync state: {self.state_path}")
        return state

    def _save_state(self) -> None:
        if not self.dry_run:
            atomic_write(self.state_path, (json.dumps(self.state, separators=(",", ":"),
                                                      sort_keys=True) + "\n").encode("utf-8"))

    def _get(self, url: str, params: dict[str, Any] | None = None) -> bytes:
        for attempt in range(MAX_ATTEMPTS):
            if self.last_request is not None:
                self.sleep(max(0.0, self.delay - (self.clock() - self.last_request)))
            self.last_request = self.clock()
            try:
                response = self.session.get(url, params=params, timeout=TIMEOUT)
            except requests.RequestException as error:
                kind, detail, retry_wait = "error temporal", str(error), 2 ** attempt
            else:
                status = response.status_code
                if status == 200:
                    return response.content
                if status == 404:
                    raise FetchError("no encontrado", f"HTTP 404: {url}")
                if status == 429:
                    kind, detail = "rate limited", f"HTTP 429: {url}"
                    retry_wait = max(2 ** attempt, retry_after_seconds(response.headers.get("Retry-After")) or 0)
                elif 500 <= status < 600:
                    kind, detail, retry_wait = "error temporal", f"HTTP {status}: {url}", 2 ** attempt
                else:
                    raise FetchError("error permanente", f"HTTP {status}: {url}")
            if attempt == MAX_ATTEMPTS - 1:
                raise FetchError(kind, detail)
            self.sleep(retry_wait)
        raise AssertionError("Unreachable retry state")

    def _search(self, format_id: str, before: int | None) -> list[ReplayEntry]:
        params: dict[str, Any] = {"format": format_id}
        if before is not None:
            params["before"] = before
        raw = self._get(SEARCH_URL, params)
        try:
            return parse_search(json.loads(raw), format_id)
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
            raise FetchError("JSON inválido", f"search {format_id}: {error}") from error

    def _path(self, identity: str) -> Path:
        return self.source.output / f"{identity}.json"

    def _stored(self, identity: str, format_id: str) -> bool:
        path = self._path(identity)
        try:
            return valid_replay(path.read_bytes(), identity, format_id)
        except FileNotFoundError:
            return False

    def _handle(self, identity: str, format_id: str, result: FormatResult) -> bool:
        if self._stored(identity, format_id):
            result.existing += 1
            return True
        result.new += 1
        if self.dry_run:
            return True
        try:
            raw = self._get(f"{BASE_URL}/{identity}.json")
            if not valid_replay(raw, identity, format_id):
                raise FetchError("JSON inválido", f"{identity}: mismatched or invalid replay JSON")
            atomic_write(self._path(identity), raw)
        except FetchError as error:
            result.problems.append(f"{identity}: {error.kind} ({error})")
            return False
        except OSError as error:
            result.problems.append(f"{identity}: error de escritura ({error})")
            return False
        result.downloaded += 1
        return True

    def run(self, *, full: bool = False, max_pages: int | None = None,
            max_replays: int | None = None) -> SyncResult:
        if max_pages is not None and max_pages < 1 or max_replays is not None and max_replays < 1:
            raise ValueError("max_pages and max_replays must be positive")
        results = []
        for format_id in self.source.formats:
            result = FormatResult(format_id)
            results.append(result)
            info = self.state["formats"].get(format_id, {"observed_ids": [], "watermark": None})
            observed = set(info.get("observed_ids", []))
            watermark = info.get("watermark")
            if watermark is not None and (not isinstance(watermark, int) or watermark < 1):
                result.problems.append("estado inválido: watermark")
                continue
            # The manifest makes deleted/corrupt files and interrupted page downloads recoverable.
            recovered: set[str] = set()
            for identity in sorted(observed):
                if not self._stored(identity, format_id):
                    recovered.add(identity)
                    self._handle(identity, format_id, result)
            before = None
            pages = 0
            top_timestamp = None
            reached_boundary = False
            capped_replays = False
            seen_this_run: set[str] = recovered.copy()
            try:
                while True:
                    entries = self._search(format_id, before)
                    pages += 1
                    if entries and top_timestamp is None:
                        top_timestamp = entries[0].uploadtime
                    relevant = [entry for entry in entries if full or watermark is None or entry.uploadtime >= watermark]
                    if max_replays is not None:
                        remaining = max_replays - result.found
                        if len(relevant) > remaining:
                            relevant = relevant[:remaining]
                            capped_replays = True
                    result.found += len(relevant)
                    new_ids = {entry.id for entry in relevant} - seen_this_run
                    if new_ids and not self.dry_run:
                        observed.update(new_ids)
                        self.state["formats"][format_id] = {"observed_ids": sorted(observed), "watermark": watermark}
                        self._save_state()  # commit discovery before downloads
                    for entry in relevant:
                        if entry.id in seen_this_run:
                            continue
                        seen_this_run.add(entry.id)
                        if not self._stored(entry.id, format_id) or entry.id not in observed:
                            self._handle(entry.id, format_id, result)
                        else:
                            result.existing += 1
                    if capped_replays or max_replays is not None and result.found >= max_replays:
                        break
                    if not full and watermark is not None and (not entries or entries[-1].uploadtime < watermark):
                        reached_boundary = True
                        break
                    if len(entries) < PAGE_SIZE_WITH_LOOKAHEAD:
                        reached_boundary = True
                        break
                    if max_pages is not None and pages >= max_pages:
                        break
                    if not full and watermark is None and max_pages is None:
                        break  # first normal run intentionally establishes a recent-page baseline
                    next_before = entries[-1].uploadtime
                    if before is not None and next_before >= before:
                        raise FetchError("error temporal", f"Pagination did not advance for {format_id}")
                    before = next_before
            except FetchError as error:
                result.problems.append(f"búsqueda: {error.kind} ({error})")
            # A capped first normal run also establishes a recent-page baseline.
            first_page_baseline = (watermark is None and not full and pages == 1
                                   and not result.problems and not capped_replays)
            if not self.dry_run and not result.problems and top_timestamp is not None and (reached_boundary or first_page_baseline):
                self.state["formats"][format_id] = {
                    "observed_ids": sorted(observed), "watermark": top_timestamp,
                }
                self._save_state()
        return SyncResult(self.source, results, self.dry_run)
