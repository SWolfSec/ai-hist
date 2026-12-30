from __future__ import annotations

import argparse
import io
import logging
import os
import sys
from datetime import UTC, date, datetime, time
from pathlib import Path
from typing import TextIO

from ai_hist import __version__, timeline
from ai_hist.models import Event
from ai_hist.parsers import ALL_PARSERS, PARSER_MAP

_ROLES = ["user", "assistant", "system", "tool_use", "tool_result"]


def _parse_datetime(text: str, day_time: time = time.min) -> datetime:
    """Parse an ISO 8601 date or time. `day_time` applies when only a date is given."""
    try:
        return datetime.combine(date.fromisoformat(text), day_time, tzinfo=UTC)
    except ValueError:
        pass
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"Unrecognised datetime format: {text!r}. Use YYYY-MM-DD or YYYY-MM-DDTHH:MM:SS"
        ) from None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _parse_until(text: str) -> datetime:
    return _parse_datetime(text, day_time=time.max)


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="ai-hist",
        description="Forensic timeline of local AI tool activity.",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    p.add_argument(
        "--tools",
        metavar="TOOL[,TOOL...]",
        help=f"Comma-separated tool names to scan. Available: {', '.join(PARSER_MAP)}",
    )
    p.add_argument(
        "--root",
        metavar="DIR",
        type=Path,
        help=(
            "Use DIR as the home directory. For a forensic image or a copied profile, "
            "such as --root /Volumes/evidence/Users/john."
        ),
    )
    p.add_argument(
        "--file",
        metavar="FILE",
        dest="files",
        action="append",
        type=Path,
        help=(
            "Parse one artifact instead of searching a home directory. Can be repeated. "
            "Accepts Claude Code .jsonl files, state.vscdb (Cursor), and state_5.sqlite "
            "or logs_2.sqlite (Codex)."
        ),
    )
    p.add_argument(
        "--since",
        type=_parse_datetime,
        metavar="DATETIME",
        help="Start of the range, such as 2026-04-01 or 2026-04-01T09:00. UTC unless you add "
        "an offset.",
    )
    p.add_argument(
        "--until",
        type=_parse_until,
        metavar="DATETIME",
        help="End of the range. A date without a time includes that whole day.",
    )
    p.add_argument(
        "--role",
        choices=[*_ROLES, "all"],
        default="all",
        help="Show one kind of event (default: all).",
    )
    p.add_argument(
        "--format",
        choices=["text", "json", "csv"],
        default="text",
        help="Output format (default: text).",
    )
    p.add_argument(
        "--output",
        metavar="FILE",
        type=Path,
        help="Write to a file instead of stdout. A new file is readable only by you.",
    )
    p.add_argument("--no-color", action="store_true", help="Disable colors in text output.")
    p.add_argument(
        "--verbose",
        action="store_true",
        help="Show metadata (cwd, model, branch) under each event in text output.",
    )
    p.add_argument(
        "--list-tools",
        action="store_true",
        help="List the supported tools and whether each one left history here or under --root.",
    )
    return p


def _list_tools(root: Path | None) -> None:
    print(f"{'Tool':<16}  {'Display Name':<22}  {'Available':<10}  Status")
    print("-" * 68)
    for parser_class in ALL_PARSERS:
        available = "yes" if parser_class(home=root).is_available() else "no"
        status = "stable" if parser_class.stable else "incomplete"
        print(
            f"{parser_class.name:<16}  {parser_class.display_name:<22}  {available:<10}  {status}"
        )


def _open_output(path: Path) -> TextIO:
    # The timeline can contain secrets, so a new file is private to the current user.
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    return open(descriptor, "w", encoding="utf-8", errors="backslashreplace", newline="")


def _render(events: list[Event], args: argparse.Namespace, out: TextIO) -> None:
    if args.format == "json":
        timeline.render_json(events, out=out)
    elif args.format == "csv":
        timeline.render_csv(events, out=out)
    else:
        color = not args.no_color and "NO_COLOR" not in os.environ and out.isatty()
        timeline.render_text(events, out=out, verbose=args.verbose, color=color)


def run(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(message)s")

    root: Path | None = args.root.expanduser().resolve() if args.root else None
    if root and not root.is_dir():
        parser.error(f"--root is not a directory: {root}")
    if args.list_tools:
        _list_tools(root)
        return 0

    tools = [name.strip() for name in args.tools.split(",")] if args.tools else None
    unknown = [name for name in tools or [] if name not in PARSER_MAP]
    if unknown:
        parser.error(f"unknown tool: {', '.join(unknown)}. Available: {', '.join(PARSER_MAP)}")

    files = [path.expanduser().resolve() for path in args.files or []]
    if files and (tools or root):
        parser.error("--file cannot be combined with --tools or --root")
    for path in files:
        if not path.is_file():
            parser.error(f"file not found: {path}")
        if timeline.detect_parser(path) is None:
            parser.error(f"unsupported file: {path}")

    output: Path | None = args.output.expanduser().resolve() if args.output else None
    if output in files:
        parser.error("--output would overwrite an input file")

    events = timeline.collect(
        tools=tools,
        since=args.since,
        until=args.until,
        roles=None if args.role == "all" else {args.role},
        home=root,
        files=files or None,
    )
    if not events:
        print("No events found.", file=sys.stderr)

    if output is None:
        # History can hold characters that the terminal's encoding can't represent.
        if isinstance(sys.stdout, io.TextIOWrapper):
            sys.stdout.reconfigure(errors="backslashreplace")
        _render(events, args, sys.stdout)
        return 0
    try:
        with _open_output(output) as out:
            _render(events, args, out)
    except OSError as e:
        print(f"Cannot write {output}: {e.strerror}", file=sys.stderr)
        return 1
    return 0


def main() -> None:
    try:
        code = run()
        sys.stdout.flush()
    except BrokenPipeError:
        # The reader closed early, as in `ai-hist | head`. Python flushes stdout again at
        # exit, so point it somewhere that accepts the write.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        code = 1
    sys.exit(code)


if __name__ == "__main__":
    main()
