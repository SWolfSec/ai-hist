from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from ai_hist.models import Event
from ai_hist.parsers.base import Parser
from ai_hist.parsers.common import parse_timestamp

logger = logging.getLogger(__name__)

_RECORD_TYPES = {"user", "assistant", "system"}
_METADATA_KEYS = ("cwd", "gitBranch", "version", "permissionMode", "isSidechain", "agentId")


class ClaudeCodeParser(Parser):
    name = "claude_code"
    display_name = "Claude Code"

    @property
    def _projects_dir(self) -> Path:
        return self.home / ".claude" / "projects"

    @property
    def _history_file(self) -> Path:
        return self.home / ".claude" / "history.jsonl"

    def is_available(self) -> bool:
        # history.jsonl can outlive the sessions, so either one is enough.
        return self._projects_dir.exists() or self._history_file.exists()

    def parse(self) -> list[Event]:
        events: list[Event] = []
        for path in sorted(self._projects_dir.rglob("*.jsonl")):
            events.extend(self._parse_session(path))

        if self._history_file.exists():
            # A prompt is in both places while its session file exists. Keep the history
            # entry only for sessions that were deleted or can't be read.
            recovered = {event.session_id for event in events}
            history = self._parse_history(self._history_file)
            events.extend(e for e in history if e.session_id not in recovered)
        return events

    def parse_file(self, path: Path) -> list[Event]:
        if path.name == "history.jsonl":
            return self._parse_history(path)
        return self._parse_session(path)

    def _parse_session(self, path: Path) -> list[Event]:
        events: list[Event] = []
        undated = 0
        for record in _read_jsonl(path):
            if record.get("type") not in _RECORD_TYPES:
                continue
            entries = list(_split_record(record))
            if not entries:
                continue
            timestamp = parse_timestamp(record.get("timestamp"))
            if timestamp is None:
                undated += 1
                continue

            metadata = {key: record[key] for key in _METADATA_KEYS if key in record}
            message = record.get("message")
            if isinstance(message, dict) and "model" in message:
                metadata["model"] = message["model"]

            # A subagent has its own file but carries the ID of the session that started it.
            session_id = str(record.get("sessionId") or path.stem)
            for role, content, extra in entries:
                events.append(
                    Event(
                        timestamp=timestamp,
                        tool=self.name,
                        role=role,
                        content=content,
                        session_id=session_id,
                        source_file=path,
                        metadata={**metadata, **extra},
                    )
                )
        if undated:
            logger.warning("%s: skipped %d records without a valid timestamp", path, undated)
        return events

    def _parse_history(self, path: Path) -> list[Event]:
        """Parse history.jsonl, which holds one line per prompt and no replies."""
        events: list[Event] = []
        unusable = 0
        for record in _read_jsonl(path):
            timestamp = parse_timestamp(record.get("timestamp"))
            display = record.get("display")
            if timestamp is None or not isinstance(display, str):
                unusable += 1
                continue
            if not display.strip():
                continue
            events.append(
                Event(
                    timestamp=timestamp,
                    tool=self.name,
                    role="user",
                    content=display.strip(),
                    session_id=str(record.get("sessionId") or ""),
                    source_file=path,
                    metadata={"project": record["project"]} if "project" in record else {},
                )
            )
        if unusable:
            logger.warning("%s: skipped %d records without a prompt or time", path, unusable)
        return events


def _read_jsonl(path: Path) -> Iterator[dict[str, Any]]:
    """Yield the JSON objects in a file. A damaged line is counted, not fatal."""
    damaged = 0
    try:
        with path.open(encoding="utf-8", errors="replace") as file:
            for line in file:
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                except (json.JSONDecodeError, RecursionError):
                    damaged += 1
                    continue
                if isinstance(record, dict):
                    yield record
                else:
                    damaged += 1
    except OSError as e:
        logger.warning("Cannot read %s: %s", path, e)
    if damaged:
        logger.warning("%s: skipped %d damaged lines", path, damaged)


def _split_record(record: dict[str, Any]) -> Iterator[tuple[str, str, dict[str, Any]]]:
    """Yield (role, content, metadata) for each event in one session record.

    Claude Code stores tool results as "user" messages, and puts text and tool calls in the
    same "assistant" message. They are split here so each role can be filtered on its own.
    """
    if record["type"] == "system":
        content = record.get("content")
        if isinstance(content, str) and content.strip():
            yield "system", content.strip(), _pick(record, subtype="subtype")
        return

    message = record.get("message")
    if not isinstance(message, dict):
        return
    role = str(message.get("role") or record["type"])
    content = message.get("content")
    if isinstance(content, str):
        content = [{"type": "text", "text": content}]
    if not isinstance(content, list):
        return
    blocks = [block for block in content if isinstance(block, dict)]

    text = _join_text(blocks)
    if text:
        yield role, text, {}
    for block in blocks:
        if block.get("type") == "tool_use":
            yield "tool_use", _format_tool_use(block), _pick(block, tool_use_id="id")
        elif block.get("type") == "tool_result":
            result = block.get("content")
            output = result.strip() if isinstance(result, str) else _join_text(result)
            if output:
                extra = _pick(block, tool_use_id="tool_use_id", is_error="is_error")
                yield "tool_result", output, extra


def _pick(source: dict[str, Any], **names: str) -> dict[str, Any]:
    """Copy keys that exist in `source`, as output_name="source_name"."""
    return {new: source[old] for new, old in names.items() if old in source}


def _join_text(blocks: Any) -> str:
    """Join text and thinking blocks. Images become a marker, so they aren't lost silently."""
    parts: list[str] = []
    for block in blocks if isinstance(blocks, list) else []:
        if not isinstance(block, dict):
            continue
        kind = block.get("type")
        if kind == "text":
            parts.append(str(block.get("text") or ""))
        elif kind == "thinking" and block.get("thinking"):
            parts.append(f"[thinking] {block['thinking']}")
        elif kind == "image":
            parts.append("[image]")
    return "\n".join(part for part in parts if part).strip()


def _format_tool_use(block: dict[str, Any]) -> str:
    name = block.get("name", "")
    arguments = block.get("input")
    if not isinstance(arguments, dict):
        return f"[tool: {name}]"
    if name == "Bash":
        command = arguments.get("command", "")
        description = arguments.get("description")
        return f"[tool: {name}] " + (f"{description}: {command}" if description else str(command))
    formatted = ", ".join(
        f"{key}={value!r}" if isinstance(value, str) else f"{key}={json.dumps(value)}"
        for key, value in arguments.items()
    )
    return f"[tool: {name}] {formatted}".rstrip()
