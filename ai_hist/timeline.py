from __future__ import annotations

import csv
import json
import logging
import re
import shutil
import sys
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Any, TextIO

from ai_hist.models import Event
from ai_hist.parsers import ALL_PARSERS, PARSER_MAP

logger = logging.getLogger(__name__)

_PARSER_BY_FILENAME = {
    "history.jsonl": "claude_code",
    "state.vscdb": "cursor",
    "state.vscdb.backup": "cursor",
    "state_5.sqlite": "codex",
    "logs_2.sqlite": "codex",
}

_ROLE_COLOR = {
    "user": "\033[94m",  # blue
    "assistant": "\033[92m",  # green
    "system": "\033[90m",  # dark gray
    "tool_use": "\033[93m",  # yellow
    "tool_result": "\033[96m",  # cyan
}
_RESET = "\033[0m"
_BOLD = "\033[1m"
_DIM = "\033[2m"

_TOOL_WIDTH = 12
_ROLE_WIDTH = 11  # len("tool_result")
_SESSION_WIDTH = 10  # len("[xxxxxxxx]")

_WHITESPACE = re.compile(r"\s+")
# Control characters, and the Unicode marks that reverse the direction of text.
_UNSAFE = re.compile(r"[\x00-\x1f\x7f-\x9f\u200e\u200f\u202a-\u202e\u2066-\u2069]")
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def detect_parser(path: Path) -> str | None:
    """Return the name of the parser for a file, judging by its filename."""
    if path.name in _PARSER_BY_FILENAME:
        return _PARSER_BY_FILENAME[path.name]
    # Codex sessions are also .jsonl, but their records are different.
    if path.suffix == ".jsonl" and not path.name.startswith("rollout-"):
        return "claude_code"
    return None


def parse_files(paths: Iterable[Path]) -> list[Event]:
    """Parse specific files, choosing the parser for each one from its name."""
    events: list[Event] = []
    for path in paths:
        name = detect_parser(path)
        if name is None:
            logger.warning("No parser for %s", path)
            continue
        events.extend(PARSER_MAP[name]().parse_file(path))
    return events


def collect(
    tools: list[str] | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    roles: set[str] | None = None,
    home: Path | None = None,
    files: list[Path] | None = None,
) -> list[Event]:
    """Return matching events, oldest first. `files` takes the place of `tools` and `home`."""
    if files:
        events = parse_files(files)
    else:
        if tools:
            parsers = [PARSER_MAP[name] for name in tools]
        else:
            parsers = [parser for parser in ALL_PARSERS if parser.stable]
        events = []
        for parser_class in parsers:
            if not parser_class.stable:
                logger.warning(
                    "The %s parser is not validated yet. Results may be incomplete or wrong.",
                    parser_class.display_name,
                )
            parser = parser_class(home=home)
            if parser.is_available():
                events.extend(parser.parse())

    events = [
        event
        for event in events
        if (since is None or event.timestamp >= since)
        and (until is None or event.timestamp <= until)
        and (roles is None or event.role in roles)
    ]
    # The sort is stable, so events with the same time keep the order they were stored in.
    events.sort(key=lambda event: event.timestamp)
    return events


def _printable(value: Any) -> str:
    """Put text on one line and make control characters visible.

    The content comes from the machine under investigation. Printed as it is, an escape
    sequence in it could hide or rewrite lines in the examiner's terminal.
    """
    text = _WHITESPACE.sub(" ", str(value)).strip()
    return _UNSAFE.sub(lambda match: f"\\u{ord(match.group()):04x}", text)


def render_text(
    events: list[Event],
    out: TextIO = sys.stdout,
    verbose: bool = False,
    color: bool = True,
) -> None:
    def style(code: str, text: str) -> str:
        return f"{code}{text}{_RESET}" if color else text

    separator = "─" * min(shutil.get_terminal_size((120, 40)).columns, 80)
    previous_date = None
    for event in events:
        date = event.timestamp.date()
        if date != previous_date:
            out.write(f"\n{style(_BOLD, separator)}\n")
            previous_date = date

        columns = (
            event.timestamp.strftime("%Y-%m-%d %H:%M:%S"),
            style(_BOLD, event.tool.ljust(_TOOL_WIDTH)),
            style(_ROLE_COLOR.get(event.role, ""), _printable(event.role).ljust(_ROLE_WIDTH)),
            style(_DIM, f"[{_printable(event.short_session())}]".ljust(_SESSION_WIDTH)),
            _printable(event.content),
        )
        out.write("  ".join(columns) + "\n")

        if verbose and event.metadata:
            items = (f"{key}={_printable(value)}" for key, value in event.metadata.items())
            out.write(f"           {style(_DIM, '  '.join(items))}\n")
    out.write("\n")


def render_json(events: list[Event], out: TextIO = sys.stdout) -> None:
    json.dump([event.as_dict() for event in events], out, indent=2, default=str)
    out.write("\n")


def render_csv(events: list[Event], out: TextIO = sys.stdout) -> None:
    writer = csv.writer(out)
    writer.writerow(["timestamp", "tool", "role", "session_id", "source_file", "content"])
    for event in events:
        row = [event.tool, event.role, event.session_id, str(event.source_file), event.content]
        writer.writerow([event.timestamp.isoformat(), *map(_csv_safe, row)])


def _csv_safe(value: str) -> str:
    """Stop a spreadsheet from running text in the evidence as a formula."""
    return f"'{value}" if value.startswith(_FORMULA_START) else value
