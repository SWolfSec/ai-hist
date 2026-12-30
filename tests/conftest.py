from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

SESSION = "11111111-aaaa-bbbb-cccc-000000000001"
MAC_CURSOR = Path("Library/Application Support/Cursor/User/globalStorage/state.vscdb")

WriteJsonl = Callable[..., Path]
MakeCursorDb = Callable[..., Path]


def message(role: str, content: Any, time: str = "2026-04-02T01:00:00Z", **extra: Any) -> Any:
    return {
        "type": role,
        "timestamp": time,
        "sessionId": SESSION,
        "message": {"role": role, "content": content},
        **extra,
    }


@pytest.fixture
def write_jsonl() -> WriteJsonl:
    def write(path: Path, *records: Any) -> Path:
        """Write each record as one line. A string is written as it is."""
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = (r if isinstance(r, str) else json.dumps(r) for r in records)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    return write


@pytest.fixture
def make_cursor_db() -> MakeCursorDb:
    def make(path: Path, *bubbles: Any) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute("CREATE TABLE cursorDiskKV (key TEXT UNIQUE, value BLOB)")
            for number, bubble in enumerate(bubbles):
                value = bubble if isinstance(bubble, str) else json.dumps(bubble)
                conn.execute(
                    "INSERT INTO cursorDiskKV VALUES (?, ?)", (f"bubbleId:chat-1:{number}", value)
                )
        return path

    return make
