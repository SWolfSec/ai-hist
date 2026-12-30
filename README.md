# ai-hist

[![CI](https://github.com/SWolfSec/ai-hist/actions/workflows/ci.yml/badge.svg)](https://github.com/SWolfSec/ai-hist/actions/workflows/ci.yml)

Forensic timeline tool for AI coding assistants. It parses the conversation history that Claude Code and Cursor store on disk and puts it in one timeline: prompts, replies, and the commands the AI ran.

```
2026-05-25 01:15:16  claude_code   tool_use     [a1b2c3d4]  [tool: Bash] cd /Users/alice/Projects/MyApp && xcodegen generate
2026-05-25 01:16:06  claude_code   tool_result  [a1b2c3d4]  ⚙️ Writing project... Created project at /Users/alice/Projects/MyApp
2026-05-25 01:16:09  claude_code   tool_use     [a1b2c3d4]  [tool: Bash] xcodebuild -scheme MyApp build
2026-05-25 01:20:48  claude_code   tool_result  [a1b2c3d4]  ** BUILD SUCCEEDED **
```

The [blog post](https://swolfsec.github.io/2026-06-01-ai-hist-timeline/) walks through a sample insider case. The idea came from [ghosttype](https://github.com/xFreed0m/ghosttype), which hunts for stored credentials in the same files.

## Running it

Needs Python 3.11 or newer and nothing else.

```sh
git clone https://github.com/SWolfSec/ai-hist
cd ai-hist
python3 -m ai_hist --list-tools
```

`pip install .` gives you the `ai-hist` command used below.

```sh
ai-hist                                        # full timeline
ai-hist --role tool_use                        # only what the AI ran
ai-hist --role user                            # only what the user typed
ai-hist --since 2026-04-01 --until 2026-04-30  # UTC, both days included
ai-hist --verbose                              # adds cwd, model, git branch
ai-hist --format json --output ~/timeline.json # or csv
```

The other roles are `assistant`, `tool_result`, and `system`.

For a mounted image, point `--root` at the user's home directory. For loose files, use `--file` as many times as you need.

```sh
ai-hist --root /Volumes/evidence/Users/john --format json --output ~/john.json
ai-hist --file /mnt/case/session.jsonl --file /mnt/case/state.vscdb
```

## What it reads

| Tool | Files | Status |
|---|---|---|
| Claude Code | `~/.claude/projects/**/*.jsonl`, `~/.claude/history.jsonl` | Tested on macOS |
| Cursor | `state.vscdb`, global and per workspace | Messages tested on macOS. Tool calls, Linux, and Windows are untested |
| Codex CLI | `~/.codex/state_5.sqlite`, `logs_2.sqlite` | Incomplete, needs `--tools codex` |
| ChatGPT Desktop | `~/Library/Application Support/com.openai.chat` | Incomplete, needs `--tools chatgpt` |

`history.jsonl` keeps a user's prompts even after the Claude Code session is deleted.

## Before you use it on a case

- Collect `state.vscdb-wal` along with `state.vscdb`. The newest Cursor messages may only be in the `-wal` file.
- Databases with a `-wal` file are copied to a temp folder and read there, because SQLite can write next to the original even in read-only mode. You need enough free space for the copy.
- Records that are damaged or have no timestamp are skipped. The count goes to stderr.
- CSV output adds a `'` in front of anything Excel would run as a formula, and text output escapes control characters. Use JSON for the exact content.
- Timelines can contain passwords and tokens. Treat the output like the evidence.
- Users can edit or delete these files. Check the timeline against EDR or shell history.

## Not done yet

- Codex conversations. They're in `~/.codex/sessions/**/rollout-*.jsonl`, which isn't parsed.
- ChatGPT decryption is written but has never been tested on a real install. It needs `pip install ".[chatgpt-decrypt]"` and only works on the user's own Mac. The key is in their Keychain.
- Claude Desktop.

If a parser breaks on your data, open an issue with the tool's version. Please don't attach real history files.

## Development

```sh
uv sync
uv run pytest
```

New parsers go in `ai_hist/parsers/`. Keep `stable = False` until you've run one against real files.

Apache-2.0
