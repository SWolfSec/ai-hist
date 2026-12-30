from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any


@dataclass
class Event:
    """One entry in the timeline. `timestamp` must be timezone-aware."""

    timestamp: datetime
    tool: str
    role: str  # user | assistant | system | tool_use | tool_result
    content: str
    session_id: str
    source_file: Path
    metadata: dict[str, Any] = field(default_factory=dict)

    def short_session(self) -> str:
        return self.session_id[:8]

    def as_dict(self) -> dict[str, Any]:
        # Metadata comes first so a key in the evidence can't replace a core field.
        return {
            **self.metadata,
            "timestamp": self.timestamp.isoformat(),
            "tool": self.tool,
            "role": self.role,
            "content": self.content,
            "session_id": self.session_id,
            "source_file": str(self.source_file),
        }
