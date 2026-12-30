from __future__ import annotations

from pathlib import Path

import pytest

from ai_hist.parsers.claude_code import ClaudeCodeParser
from tests.conftest import SESSION, WriteJsonl, message


def test_splits_a_session_into_roles(tmp_path: Path, write_jsonl: WriteJsonl) -> None:
    path = write_jsonl(
        tmp_path / "s.jsonl",
        message("user", "list the backups", cwd="/srv"),
        message(
            "assistant",
            [
                {"type": "thinking", "thinking": "look first"},
                {"type": "text", "text": "Sure."},
                {
                    "type": "tool_use",
                    "id": "t1",
                    "name": "Bash",
                    "input": {"command": "ls", "description": "List files"},
                },
            ],
        ),
        message(
            "user",
            [{"type": "tool_result", "tool_use_id": "t1", "is_error": True, "content": "denied"}],
        ),
        {
            "type": "system",
            "subtype": "note",
            "content": "compacted",
            "timestamp": "2026-04-02T01:00:00Z",
        },
        {"type": "file-history-snapshot"},
    )
    events = ClaudeCodeParser().parse_file(path)

    assert [(e.role, e.content) for e in events] == [
        ("user", "list the backups"),
        ("assistant", "[thinking] look first\nSure."),
        ("tool_use", "[tool: Bash] List files: ls"),
        ("tool_result", "denied"),
        ("system", "compacted"),
    ]
    assert events[0].metadata["cwd"] == "/srv"
    assert events[2].metadata["tool_use_id"] == events[3].metadata["tool_use_id"] == "t1"
    assert events[3].metadata["is_error"] is True


def test_tool_arguments_that_are_not_text_are_kept(tmp_path: Path, write_jsonl: WriteJsonl) -> None:
    call = {"type": "tool_use", "name": "Edit", "input": {"path": "a.py", "edits": [{"new": "x"}]}}
    path = write_jsonl(tmp_path / "s.jsonl", message("assistant", [call]))
    [event] = ClaudeCodeParser().parse_file(path)
    assert event.content == '[tool: Edit] path=\'a.py\', edits=[{"new": "x"}]'


def test_subagent_events_belong_to_the_parent_session(
    tmp_path: Path, write_jsonl: WriteJsonl
) -> None:
    path = tmp_path / ".claude/projects/p" / SESSION / "subagents/agent-7.jsonl"
    write_jsonl(path, message("user", "go", isSidechain=True, agentId="7"))
    [event] = ClaudeCodeParser(home=tmp_path).parse()
    assert event.session_id == SESSION
    assert event.metadata["agentId"] == "7"


def test_history_fills_in_deleted_sessions_only(tmp_path: Path, write_jsonl: WriteJsonl) -> None:
    prompt = {"timestamp": 1775091600000, "display": "from history", "project": "/srv"}
    write_jsonl(
        tmp_path / ".claude/history.jsonl",
        {**prompt, "sessionId": SESSION},
        {**prompt, "sessionId": "deleted"},
    )
    parser = ClaudeCodeParser(home=tmp_path)
    assert parser.is_available()  # there is no projects folder at all
    assert {e.session_id for e in parser.parse()} == {SESSION, "deleted"}

    write_jsonl(tmp_path / f".claude/projects/p/{SESSION}.jsonl", message("user", "hi"))
    assert [e.content for e in parser.parse()] == ["hi", "from history"]


def test_history_is_kept_when_the_session_file_is_unreadable(
    tmp_path: Path, write_jsonl: WriteJsonl
) -> None:
    write_jsonl(tmp_path / f".claude/projects/p/{SESSION}.jsonl", "\x00\x00 wiped")
    write_jsonl(
        tmp_path / ".claude/history.jsonl",
        {"timestamp": 1775091600000, "display": "still here", "sessionId": SESSION},
    )
    assert [e.content for e in ClaudeCodeParser(home=tmp_path).parse()] == ["still here"]


def test_bad_records_are_reported_and_skipped(
    tmp_path: Path, write_jsonl: WriteJsonl, caplog: pytest.LogCaptureFixture
) -> None:
    path = write_jsonl(
        tmp_path / "s.jsonl",
        "{broken",
        "[1, 2]",
        message("user", "no time", time="yesterday"),
        message("user", None),
        message("user", "good"),
    )
    assert [e.content for e in ClaudeCodeParser().parse_file(path)] == ["good"]
    assert "skipped 2 damaged lines" in caplog.text
    assert "skipped 1 records without a valid timestamp" in caplog.text


def test_an_image_leaves_a_marker(tmp_path: Path, write_jsonl: WriteJsonl) -> None:
    blocks = [{"type": "text", "text": "see this"}, {"type": "image", "source": {}}]
    path = write_jsonl(tmp_path / "s.jsonl", message("user", blocks))
    [event] = ClaudeCodeParser().parse_file(path)
    assert event.content == "see this\n[image]"
