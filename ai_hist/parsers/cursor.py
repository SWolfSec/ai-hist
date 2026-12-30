from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from ai_hist.models import Event
from ai_hist.parsers.base import Parser
from ai_hist.parsers.common import open_evidence_db, parse_timestamp

logger = logging.getLogger(__name__)

# Where Cursor keeps its data under a home directory: macOS, Linux, Windows. All three are
# checked, because the home directory may come from another machine's disk image.
_USER_DIRS = (
    Path("Library/Application Support/Cursor/User"),
    Path(".config/Cursor/User"),
    Path("AppData/Roaming/Cursor/User"),
)

_BUBBLE_ROLE = {1: "user", 2: "assistant"}

# Keys look like bubbleId:<composerId>:<bubbleId>. A range can use the key's index, and ";"
# is the character after ":".
_BUBBLE_QUERY = "SELECT key, value FROM cursorDiskKV WHERE key >= 'bubbleId:' AND key < 'bubbleId;'"


class CursorParser(Parser):
    name = "cursor"
    display_name = "Cursor IDE"

    def _databases(self) -> list[Path]:
        found: list[Path] = []
        for user_dir in (self.home / relative for relative in _USER_DIRS):
            found.extend(user_dir.glob("globalStorage/state.vscdb"))
            found.extend(sorted(user_dir.glob("workspaceStorage/*/state.vscdb")))
        return found

    def is_available(self) -> bool:
        return bool(self._databases())

    def parse(self) -> list[Event]:
        return [event for path in self._databases() for event in self.parse_file(path)]

    def parse_file(self, path: Path) -> list[Event]:
        events: list[Event] = []
        damaged = undated = 0
        try:
            with open_evidence_db(path) as conn:
                if not _has_messages_table(conn):
                    return []
                # Read row by row. These databases can grow to tens of gigabytes.
                for key, value in conn.execute(_BUBBLE_QUERY):
                    try:
                        _, composer_id, _ = key.split(":", 2)
                        bubble = json.loads(value)
                    except (ValueError, TypeError, RecursionError):
                        damaged += 1
                        continue
                    if not isinstance(bubble, dict):
                        damaged += 1
                        continue

                    entries = list(_split_bubble(bubble))
                    if not entries:
                        continue
                    timestamp = parse_timestamp(bubble.get("createdAt"))
                    if timestamp is None:
                        undated += 1
                        continue
                    for role, content, metadata in entries:
                        events.append(
                            Event(
                                timestamp=timestamp,
                                tool=self.name,
                                role=role,
                                content=content,
                                session_id=composer_id,
                                source_file=path,
                                metadata=metadata,
                            )
                        )
        except (sqlite3.Error, OSError) as e:
            logger.warning("Cannot read all of Cursor database %s: %s", path, e)
        if damaged:
            logger.warning("%s: skipped %d damaged messages", path, damaged)
        if undated:
            logger.warning("%s: skipped %d messages without a valid timestamp", path, undated)
        return events


def _has_messages_table(conn: sqlite3.Connection) -> bool:
    query = "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'cursorDiskKV'"
    return conn.execute(query).fetchone() is not None


def _split_bubble(bubble: dict[str, Any]) -> Iterator[tuple[str, str, dict[str, Any]]]:
    """Yield (role, content, metadata) for each event in one Cursor message."""
    role = _BUBBLE_ROLE.get(bubble.get("type"))  # type: ignore[arg-type]
    if role is None:
        return

    thinking = bubble.get("thinking")
    if isinstance(thinking, dict) and isinstance(thinking.get("text"), str) and thinking["text"]:
        yield role, f"[thinking] {thinking['text'].strip()}", {}

    text = bubble.get("text")
    if isinstance(text, str) and text.strip():
        yield role, text.strip(), {}

    call = bubble.get("toolFormerData")
    if isinstance(call, dict) and call.get("name"):
        # The call and its result share one timestamp, because Cursor stores only one.
        names = {"toolCallId": "tool_use_id", "status": "status"}
        metadata = {new: call[old] for old, new in names.items() if old in call}
        arguments = _as_text(call.get("rawArgs") or call.get("params"))
        yield "tool_use", f"[tool: {call['name']}] {arguments}".rstrip(), metadata
        result = _as_text(call.get("result"))
        if result:
            yield "tool_result", result, metadata


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    return value.strip() if isinstance(value, str) else json.dumps(value)
