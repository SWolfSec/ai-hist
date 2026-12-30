from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path

from ai_hist.models import Event
from ai_hist.parsers.base import Parser
from ai_hist.parsers.common import open_evidence_db, parse_timestamp

logger = logging.getLogger(__name__)

_THREADS_DB = "state_5.sqlite"
_LOGS_DB = "logs_2.sqlite"


class CodexParser(Parser):
    """Reads Codex CLI's databases, which hold the first prompt of a thread and some logs.

    Full conversations are in ~/.codex/sessions/**/rollout-*.jsonl. This doesn't read them yet.
    """

    name = "codex"
    display_name = "Codex CLI"
    stable = False

    def _databases(self) -> list[Path]:
        paths = (self.home / ".codex" / name for name in (_THREADS_DB, _LOGS_DB))
        return [path for path in paths if path.exists()]

    def is_available(self) -> bool:
        return bool(self._databases())

    def parse(self) -> list[Event]:
        return [event for path in self._databases() for event in self.parse_file(path)]

    def parse_file(self, path: Path) -> list[Event]:
        try:
            if path.name == _THREADS_DB:
                return self._parse_threads(path)
            return self._parse_logs(path)
        except (sqlite3.Error, OSError) as e:
            logger.warning("Cannot read Codex database %s: %s", path, e)
            return []

    def _parse_threads(self, path: Path) -> list[Event]:
        with open_evidence_db(path) as conn:
            rows = conn.execute(
                "SELECT id, title, first_user_message, model, cwd, created_at FROM threads"
            ).fetchall()

        events: list[Event] = []
        for thread_id, title, first_message, model, cwd, created_at in rows:
            timestamp = parse_timestamp(created_at)
            content = str(first_message or title or "").strip()
            if timestamp is None or not content:
                continue
            metadata = {key: value for key, value in (("model", model), ("cwd", cwd)) if value}
            events.append(
                Event(
                    timestamp=timestamp,
                    tool=self.name,
                    role="user",
                    content=content,
                    session_id=str(thread_id),
                    source_file=path,
                    metadata=metadata,
                )
            )
        return events

    def _parse_logs(self, path: Path) -> list[Event]:
        with open_evidence_db(path) as conn:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(logs)")}
            if not {"created_at", "feedback_log_body"} <= columns:
                logger.warning("%s: unknown layout, no logs read", path)
                return []
            rows = conn.execute("SELECT created_at, feedback_log_body FROM logs").fetchall()

        events: list[Event] = []
        for created_at, body in rows:
            timestamp = parse_timestamp(created_at)
            content = _log_text(body)
            if timestamp is None or not content:
                continue
            events.append(
                Event(
                    timestamp=timestamp,
                    tool=self.name,
                    role="system",
                    content=content,
                    session_id="",
                    source_file=path,
                )
            )
        return events


def _log_text(body: object) -> str:
    """Return the message inside a JSON log body, or the body itself."""
    if not isinstance(body, str):
        return ""
    try:
        data = json.loads(body)
    except (json.JSONDecodeError, RecursionError):
        return body.strip()
    if isinstance(data, dict):
        body = data.get("content") or data.get("text") or body
    return str(body).strip()
