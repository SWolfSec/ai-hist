from __future__ import annotations

import hashlib
import json
import logging
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from ai_hist.models import Event
from ai_hist.parsers.base import Parser
from ai_hist.parsers.common import parse_timestamp

logger = logging.getLogger(__name__)

_KEYCHAIN_SERVICES = (
    "ChatGPT Safe Storage",
    "com.openai.chat Safe Storage",
    "Electron Safe Storage",
)

# Assumed layout: Electron safeStorage on macOS. AES-128-CBC with a PBKDF2-SHA1 key, stored
# as b"v10" + 16-byte IV + ciphertext. Not yet checked against a real install.
_PREFIX = b"v10"
_SALT = b"saltysalt"
_ITERATIONS = 1003
_KEY_LENGTH = 16
_BLOCK_SIZE = 16


class ChatGPTParser(Parser):
    name = "chatgpt"
    display_name = "ChatGPT Desktop"
    stable = False

    @property
    def _base(self) -> Path:
        return self.home / "Library" / "Application Support" / "com.openai.chat"

    def is_available(self) -> bool:
        return self._base.exists()

    def parse(self) -> list[Event]:
        # The Keychain belongs to whoever runs this tool. Its key is only right for that
        # person's own files, so don't ask for it when examining another home directory.
        key = _get_keychain_key() if self.home.resolve() == Path.home().resolve() else None

        events: list[Event] = []
        for path in sorted(self._base.rglob("conversations-v3-*/*.data")):
            modified = datetime.fromtimestamp(path.stat().st_mtime, tz=UTC)
            text = _decrypt_file(path, key) if key else None
            messages = self._parse_conversation(text, path, modified) if text else []
            if messages:
                events.extend(messages)
                continue
            # List the file anyway, so the timeline shows that a conversation exists.
            events.append(
                Event(
                    timestamp=modified,
                    tool=self.name,
                    role="system",
                    content="[encrypted: could not be read]",
                    session_id=path.stem,
                    source_file=path,
                    metadata={"encrypted": True},
                )
            )
        return events

    def _parse_conversation(self, text: str, path: Path, modified: datetime) -> list[Event]:
        try:
            mapping = json.loads(text)["mapping"]
            nodes = list(mapping.values())
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            return []

        events: list[Event] = []
        for node in nodes:
            message = node.get("message") if isinstance(node, dict) else None
            if not isinstance(message, dict):
                continue
            author = message.get("author")
            role = author.get("role") if isinstance(author, dict) else None
            content = message.get("content")
            parts = content.get("parts") if isinstance(content, dict) else None
            if role not in ("user", "assistant") or not isinstance(parts, list):
                continue
            body = "\n".join(part for part in parts if isinstance(part, str) and part.strip())
            if not body:
                continue
            events.append(
                Event(
                    timestamp=parse_timestamp(message.get("create_time")) or modified,
                    tool=self.name,
                    role=role,
                    content=body,
                    session_id=path.stem,
                    source_file=path,
                )
            )
        return events


def _get_keychain_key() -> bytes | None:
    for service in _KEYCHAIN_SERVICES:
        try:
            result = subprocess.run(
                ["security", "find-generic-password", "-w", "-s", service],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
        except (subprocess.TimeoutExpired, OSError):
            continue
        password = result.stdout.strip()
        if result.returncode == 0 and password:
            return hashlib.pbkdf2_hmac("sha1", password.encode(), _SALT, _ITERATIONS, _KEY_LENGTH)
    return None


def _decrypt_file(path: Path, key: bytes) -> str | None:
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    except ImportError:
        logger.warning('ChatGPT decryption needs an extra: pip install -e ".[chatgpt-decrypt]"')
        return None

    try:
        raw = path.read_bytes()
        if not raw.startswith(_PREFIX):
            return None
        body = raw[len(_PREFIX) :]
        decryptor = Cipher(algorithms.AES(key), modes.CBC(body[:_BLOCK_SIZE])).decryptor()
        plaintext = decryptor.update(body[_BLOCK_SIZE:]) + decryptor.finalize()
        padding = plaintext[-1] if plaintext else 0
        if not 1 <= padding <= _BLOCK_SIZE or plaintext[-padding:] != bytes([padding]) * padding:
            return None  # wrong key
        return plaintext[:-padding].decode("utf-8")
    except (OSError, ValueError) as e:
        logger.warning("Cannot decrypt %s: %s", path, e)
        return None
