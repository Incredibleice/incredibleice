"""Sessions: a saved chat you can come back to, from the laptop or the phone.

A session holds two views of the same chat:

  convo       what the MODEL sees: instructions, pinned facts, the summary of
              old turns, recent turns. Compaction shrinks it.
  transcript  what YOU see: every message, which model wrote it, what it
              cost. Never compacted, never sent to a model.

Plus a little metadata: title, the alias you last used, whether tools are
allowed (tool level), and one usage row per model call. Each session is one JSON file under LAB_HOME/sessions, outside the
repo, so chats never end up in git. Open one in an editor to see exactly
what the models are sent.
"""
from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .context import Conversation, estimate_tokens

DEFAULT_INSTRUCTIONS = (
    "You are a research and coding assistant in a personal AI lab. Be concise and "
    "concrete. Say when you are unsure. For code, give complete runnable snippets. "
    "Several different models may answer in this conversation; treat earlier "
    "assistant turns as your own work."
)


@dataclass
class Session:
    convo: Conversation
    alias: str
    title: str = "New chat"
    tools: str = "auto"           # auto | off | research | sandbox (see tools.py)
    routing: str = "manual"       # manual | openrouter | rules | arch (see routing.py)
    steps: list[dict[str, Any]] = field(default_factory=list)   # Usage rows
    transcript: list[dict[str, Any]] = field(default_factory=list)
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    created: float = field(default_factory=time.time)
    updated: float = field(default_factory=time.time)

    @property
    def cost_usd(self) -> float:
        return sum(s["cost_usd"] for s in self.steps)

    def context_tokens(self) -> int:
        """About how many tokens the next request will send before your new message."""
        return estimate_tokens(self.convo.messages())

    def summary_row(self) -> dict[str, Any]:
        return {"id": self.id, "title": self.title, "alias": self.alias,
                "updated": self.updated, "cost_usd": round(self.cost_usd, 5)}

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "title": self.title, "alias": self.alias,
                "tools": self.tools, "routing": self.routing, "created": self.created,
                "updated": self.updated, "steps": self.steps,
                "transcript": self.transcript, "convo": self.convo.__dict__}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Session":
        d = dict(d)
        if "tools_enabled" in d:                      # files saved by the first version
            d["tools"] = "research" if d.pop("tools_enabled") else "off"
        d["convo"] = Conversation(**d["convo"])
        return cls(**d)


class SessionStore:
    def __init__(self, home: Path):
        self.dir = Path(home) / "sessions"
        self.dir.mkdir(parents=True, exist_ok=True)

    def _path(self, sid: str) -> Path:
        if not sid.isalnum():                 # ids come from URLs: no ../ tricks
            raise KeyError(sid)
        return self.dir / f"{sid}.json"

    def new(self, alias: str, instructions: str = DEFAULT_INSTRUCTIONS) -> Session:
        s = Session(convo=Conversation(instructions), alias=alias)
        self.save(s)
        return s

    def get(self, sid: str) -> Session:
        path = self._path(sid)
        if not path.exists():
            raise KeyError(sid)
        return Session.from_dict(json.loads(path.read_text(encoding="utf-8")))

    def save(self, s: Session) -> None:
        s.updated = time.time()
        tmp = self._path(s.id).with_suffix(".tmp")      # write then rename: no half files
        tmp.write_text(json.dumps(s.to_dict(), indent=1, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self._path(s.id))

    def delete(self, sid: str) -> None:
        self._path(sid).unlink(missing_ok=True)

    def list(self) -> list[dict[str, Any]]:
        rows = []
        for p in self.dir.glob("*.json"):
            try:
                rows.append(Session.from_dict(json.loads(p.read_text(encoding="utf-8"))).summary_row())
            except (ValueError, TypeError, KeyError):
                continue                                  # skip a damaged file
        return sorted(rows, key=lambda r: -r["updated"])
