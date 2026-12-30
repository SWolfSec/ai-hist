from ai_hist.parsers.base import Parser
from ai_hist.parsers.chatgpt import ChatGPTParser
from ai_hist.parsers.claude_code import ClaudeCodeParser
from ai_hist.parsers.codex import CodexParser
from ai_hist.parsers.cursor import CursorParser

ALL_PARSERS: list[type[Parser]] = [
    ClaudeCodeParser,
    CursorParser,
    CodexParser,
    ChatGPTParser,
]

PARSER_MAP = {parser.name: parser for parser in ALL_PARSERS}

__all__ = ["ALL_PARSERS", "PARSER_MAP", "Parser"]
