from __future__ import annotations

import csv
import json
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from ai_hist import cli
from tests.conftest import WriteJsonl, message

Capture = pytest.CaptureFixture[str]


@pytest.fixture
def home(tmp_path: Path, write_jsonl: WriteJsonl) -> Path:
    write_jsonl(
        tmp_path / ".claude/projects/p/s.jsonl",
        message("user", "second", time="2026-04-30T18:00:00Z"),
        message("assistant", "first", time="2026-04-01T09:30:00Z"),
    )
    return tmp_path


def contents(home: Path, capsys: Capture, *args: str) -> list[str]:
    assert cli.run(["--root", str(home), "--format", "json", *args]) == 0
    return [event["content"] for event in json.loads(capsys.readouterr().out)]


def test_events_are_in_time_order(home: Path, capsys: Capture) -> None:
    assert contents(home, capsys) == ["first", "second"]


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (["--since", "2026-04-01 09:00"], ["first", "second"]),
        (["--since", "2026-04-01T09:31"], ["second"]),
        (["--since", "2026-04-01T09:30:00+02:00"], ["first", "second"]),
        (["--until", "2026-04-30"], ["first", "second"]),
        (["--until", "2026-04-30T12:00"], ["first"]),
        # Both ends of the range are included.
        (["--since", "2026-04-01T09:30", "--until", "2026-04-01T09:30"], ["first"]),
        (["--role", "assistant"], ["first"]),
    ],
)
def test_filters(home: Path, capsys: Capture, args: list[str], expected: list[str]) -> None:
    assert contents(home, capsys, *args) == expected


def test_list_tools_looks_under_root(home: Path, tmp_path: Path, capsys: Capture) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    for root, answer in ((home, "yes"), (empty, "no")):
        assert cli.run(["--list-tools", "--root", str(root)]) == 0
        [row] = [x for x in capsys.readouterr().out.splitlines() if x.startswith("claude_code")]
        assert answer in row.split()


def test_output_file_is_private_and_has_no_color(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True, raising=False)
    out = tmp_path / "timeline.txt"
    assert cli.run(["--root", str(home), "--output", str(out)]) == 0
    assert "\033" not in out.read_text(encoding="utf-8")
    if sys.platform != "win32":
        assert stat.S_IMODE(out.stat().st_mode) == 0o600


def test_text_output_shows_control_characters(
    tmp_path: Path, write_jsonl: WriteJsonl, capsys: Capture
) -> None:
    path = write_jsonl(tmp_path / "s.jsonl", message("user", "a\x1b[2Kb\u202ec\nd"))
    assert cli.run(["--file", str(path)]) == 0
    assert r"a\u001b[2Kb\u202ec d" in capsys.readouterr().out


def test_csv_does_not_contain_formulas(tmp_path: Path, write_jsonl: WriteJsonl) -> None:
    path = write_jsonl(tmp_path / "s.jsonl", message("user", "=HYPERLINK(1)\nnext"))
    out = tmp_path / "out.csv"
    assert cli.run(["--file", str(path), "--format", "csv", "--output", str(out)]) == 0
    with out.open(encoding="utf-8", newline="") as file:
        [row] = csv.DictReader(file)
    assert row["content"] == "'=HYPERLINK(1)\nnext"


def test_broken_unicode_does_not_stop_the_output(tmp_path: Path, write_jsonl: WriteJsonl) -> None:
    path = write_jsonl(tmp_path / "s.jsonl", message("user", "x\ud800y"))
    out = tmp_path / "out.txt"
    assert cli.run(["--file", str(path), "--output", str(out)]) == 0
    assert r"x\ud800y" in out.read_text(encoding="utf-8")


def test_no_events_still_gives_valid_output(tmp_path: Path, capsys: Capture) -> None:
    assert contents(tmp_path, capsys) == []


@pytest.mark.parametrize(
    "args",
    [
        ["--file", "missing.jsonl"],
        ["--file", "rollout-1.jsonl"],
        ["--root", "missing"],
        ["--tools", "nope"],
        ["--since", "soon"],
        ["--file", "s.jsonl", "--output", "s.jsonl"],
        ["--file", "s.jsonl", "--root", "."],
    ],
)
def test_bad_arguments_stop_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, args: list[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    for name in ("s.jsonl", "rollout-1.jsonl"):
        Path(name).write_text("evidence")
    with pytest.raises(SystemExit) as stopped:
        cli.run(args)
    assert stopped.value.code == 2
    assert Path("s.jsonl").read_text() == "evidence"


def test_closed_pipe_is_quiet(tmp_path: Path, write_jsonl: WriteJsonl) -> None:
    path = write_jsonl(tmp_path / "s.jsonl", *[message("user", "x" * 500)] * 2000)
    process = subprocess.Popen(
        [sys.executable, "-m", "ai_hist", "--file", str(path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert process.stdout and process.stderr
    process.stdout.read(10)
    process.stdout.close()
    assert process.stderr.read() == b""
    process.stderr.close()
    process.wait(timeout=10)
