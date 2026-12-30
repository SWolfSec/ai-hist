from __future__ import annotations

import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from ai_hist.parsers import chatgpt
from ai_hist.parsers.chatgpt import ChatGPTParser
from ai_hist.parsers.codex import CodexParser
from ai_hist.parsers.cursor import CursorParser
from tests.conftest import MAC_CURSOR, MakeCursorDb

TIME = "2026-04-02T01:00:00Z"


def test_cursor_messages_and_tool_calls(tmp_path: Path, make_cursor_db: MakeCursorDb) -> None:
    make_cursor_db(
        tmp_path / MAC_CURSOR,
        {"type": 1, "text": "list pods", "createdAt": TIME},
        {
            "type": 2,
            "text": "",
            "createdAt": TIME,
            "toolFormerData": {
                "name": "run_terminal_cmd",
                "params": '{"command":"kubectl get pods"}',
                "result": "web-1 Running",
                "status": "completed",
                "toolCallId": "c1",
            },
        },
    )
    events = CursorParser(home=tmp_path).parse()
    assert [(e.role, e.content) for e in events] == [
        ("user", "list pods"),
        ("tool_use", '[tool: run_terminal_cmd] {"command":"kubectl get pods"}'),
        ("tool_result", "web-1 Running"),
    ]
    assert events[0].session_id == "chat-1"
    assert events[1].metadata == {"tool_use_id": "c1", "status": "completed"}


@pytest.mark.parametrize("user_dir", [".config/Cursor/User", "AppData/Roaming/Cursor/User"])
def test_cursor_on_linux_and_windows(
    tmp_path: Path, make_cursor_db: MakeCursorDb, user_dir: str
) -> None:
    bubble = {"type": 1, "text": "hi", "createdAt": TIME}
    make_cursor_db(tmp_path / user_dir / "globalStorage/state.vscdb", bubble)
    assert [e.content for e in CursorParser(home=tmp_path).parse()] == ["hi"]


def test_cursor_reads_workspace_databases(
    tmp_path: Path, make_cursor_db: MakeCursorDb, caplog: pytest.LogCaptureFixture
) -> None:
    workspaces = (tmp_path / MAC_CURSOR).parents[1] / "workspaceStorage"
    bubble = {"type": 1, "text": "from a workspace", "createdAt": TIME}
    make_cursor_db(workspaces / "a/state.vscdb", bubble)
    # Many workspace databases have no messages table. That is normal, not an error.
    (workspaces / "b").mkdir()
    with closing(sqlite3.connect(workspaces / "b/state.vscdb")) as conn, conn:
        conn.execute("CREATE TABLE ItemTable (key, value)")

    events = CursorParser(home=tmp_path).parse()
    assert [e.content for e in events] == ["from a workspace"]
    assert caplog.text == ""


def test_cursor_reports_what_it_skips(
    tmp_path: Path, make_cursor_db: MakeCursorDb, caplog: pytest.LogCaptureFixture
) -> None:
    path = make_cursor_db(
        tmp_path / "state.vscdb",
        "{broken",
        "null",
        {"type": 1, "text": "no time"},
        {"type": 1, "text": "good", "createdAt": 1775091600000},
    )
    assert [e.content for e in CursorParser().parse_file(path)] == ["good"]
    assert "skipped 2 damaged messages" in caplog.text
    assert "skipped 1 messages without a valid timestamp" in caplog.text


@pytest.mark.parametrize("with_log", [True, False])
def test_reading_a_database_leaves_the_evidence_alone(
    tmp_path: Path, make_cursor_db: MakeCursorDb, with_log: bool
) -> None:
    """A WAL-mode database makes SQLite create files next to it, even with mode=ro."""
    live = make_cursor_db(tmp_path / "live/state.vscdb")
    evidence = tmp_path / "evidence #1"  # "#" has a meaning in the URI passed to SQLite
    evidence.mkdir()
    with closing(sqlite3.connect(live)) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        bubble = json.dumps({"type": 1, "text": "newest", "createdAt": TIME})
        conn.execute("INSERT INTO cursorDiskKV VALUES ('bubbleId:c:1', ?)", (bubble,))
        conn.commit()
        if not with_log:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        shutil.copy(live, evidence)
        if with_log:
            shutil.copy(f"{live}-wal", evidence)
    before = {p.name: p.read_bytes() for p in evidence.iterdir()}

    events = CursorParser().parse_file(evidence / "state.vscdb")

    assert [e.content for e in events] == ["newest"]
    assert {p.name: p.read_bytes() for p in evidence.iterdir()} == before


def test_a_full_disk_is_reported(
    tmp_path: Path,
    make_cursor_db: MakeCursorDb,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    path = make_cursor_db(tmp_path / "state.vscdb")
    Path(f"{path}-wal").write_bytes(b"log")
    monkeypatch.setattr(shutil, "disk_usage", lambda _: SimpleNamespace(free=0))
    assert CursorParser().parse_file(path) == []
    assert "free space" in caplog.text


def test_codex_database_outside_its_usual_folder(tmp_path: Path) -> None:
    path = tmp_path / "state_5.sqlite"
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("CREATE TABLE threads (id, title, first_user_message, model, cwd, created_at)")
        conn.execute("INSERT INTO threads VALUES ('t', 'x', 'fix it', 'm', '/srv', 1775091600)")
    [event] = CodexParser().parse_file(path)
    assert (event.content, event.metadata) == ("fix it", {"model": "m", "cwd": "/srv"})


def _encrypt(text: str, key: bytes) -> bytes:
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    data = text.encode()
    padding = 16 - len(data) % 16
    encryptor = Cipher(algorithms.AES(key), modes.CBC(b"i" * 16)).encryptor()
    body = encryptor.update(data + bytes([padding]) * padding) + encryptor.finalize()
    return b"v10" + b"i" * 16 + body


def test_chatgpt_uses_the_keychain_for_your_own_files_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = b"k" * 16
    conversation = {
        "mapping": {
            "a": {
                "message": {
                    "author": {"role": "user"},
                    "content": {"parts": ["hello"]},
                    "create_time": 1775091600.5,
                }
            }
        }
    }
    folder = tmp_path / "Library/Application Support/com.openai.chat/conversations-v3-x"
    folder.mkdir(parents=True)
    (folder / "c1.data").write_bytes(_encrypt(json.dumps(conversation), key))
    monkeypatch.setattr(chatgpt, "_get_keychain_key", lambda: key)

    [other] = ChatGPTParser(home=tmp_path).parse()
    assert other.metadata == {"encrypted": True}

    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    [own] = ChatGPTParser().parse()
    assert own.content == "hello"
