"""Helpers shared by the parsers."""

from __future__ import annotations

import shutil
import sqlite3
import tempfile
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# Seconds since 1970 stay below this until the year 2286. Larger numbers are milliseconds.
_MAX_SECONDS = 1e10


def parse_timestamp(value: Any) -> datetime | None:
    """Read an ISO 8601 string or a Unix time in seconds or milliseconds.

    The result is always timezone-aware. A string without an offset is taken as UTC.
    """
    if isinstance(value, bool):
        return None
    try:
        if isinstance(value, (int, float)):
            seconds = value / 1000 if value > _MAX_SECONDS else value
            return datetime.fromtimestamp(seconds, tz=UTC)
        if isinstance(value, str):
            parsed = datetime.fromisoformat(value)
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    except (ValueError, OverflowError, OSError):
        return None
    return None


@contextmanager
def open_evidence_db(path: Path) -> Iterator[sqlite3.Connection]:
    """Open a SQLite database without writing anything next to it.

    `mode=ro` isn't enough. SQLite still creates -wal and -shm files beside a database in
    WAL mode, which changes the evidence folder and fails on a read-only mount.
    `immutable=1` prevents that but ignores the write-ahead log, where the newest records
    are. So a database with a log is copied to a temporary folder and opened there.
    """
    path = path.resolve()
    logs = [Path(f"{path}{suffix}") for suffix in ("-wal", "-journal")]
    logs = [log for log in logs if log.exists() and log.stat().st_size > 0]

    if not logs:
        with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro&immutable=1", uri=True)) as conn:
            yield conn
        return

    with tempfile.TemporaryDirectory(prefix="ai-hist-") as tmp:
        needed = sum(file.stat().st_size for file in (path, *logs))
        if shutil.disk_usage(tmp).free < needed:
            raise OSError(f"needs {needed / 1e9:.1f} GB of free space in {tmp} for a working copy")
        for file in (path, *logs):
            shutil.copyfile(file, Path(tmp) / file.name)
        with closing(sqlite3.connect(Path(tmp) / path.name)) as conn:
            yield conn
