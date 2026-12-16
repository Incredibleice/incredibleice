"""Portable conversation state for the AI lab.

The harness, not any provider, owns the conversation. Every turn is stored in
plain OpenAI chat format with only portable fields, so the next request can go
to any model behind the router without losing context.

Request layout (stable first, so provider prompt caches keep hitting):

    [system: instructions + pinned facts]   never changes during a task
    [system: summary of older turns]        changes only when we compact
    [recent turns, append-only]             grows each turn
"""
from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# Fields every OpenAI-compatible provider understands. Anything else
# (reasoning_content, thinking_blocks, provider_specific_fields, ...) is tied
# to the model that wrote it and is dropped when we store the turn.
PORTABLE_KEYS = {"role", "content", "name", "tool_calls", "tool_call_id"}

SUMMARY_PROMPT = (
    "Summarize the conversation below for another AI model that will continue "
    "the task. Keep every fact, decision, constraint, name, number, file path "
    "and open question. Drop pleasantries. Use short bullet points."
)


def portable(message: dict[str, Any]) -> dict[str, Any]:
    """Strip a message down to fields any provider accepts."""
    out = {k: v for k, v in message.items() if k in PORTABLE_KEYS and v is not None}
    if out.get("tool_calls"):
        out["tool_calls"] = [
            {"id": c["id"], "type": "function",
             "function": {"name": c["function"]["name"], "arguments": c["function"]["arguments"]}}
            for c in out["tool_calls"]
        ]
    return out


def estimate_tokens(messages: list[dict[str, Any]]) -> int:
    """Rough count (4 characters per token). Good enough to decide when to compact."""
    return sum(len(json.dumps(m)) for m in messages) // 4


@dataclass
class Conversation:
    instructions: str
    pinned: list[str] = field(default_factory=list)   # facts that must survive compaction
    summary: str = ""
    turns: list[dict[str, Any]] = field(default_factory=list)
    session_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    compact_at_tokens: int = 24_000   # compact when the request would exceed this
    keep_recent: int = 6              # turns kept verbatim after compaction

    # ---- building requests -------------------------------------------------
    def system_messages(self) -> list[dict[str, Any]]:
        text = self.instructions
        if self.pinned:
            text += "\n\nPinned facts (always true for this task):\n" + "\n".join(f"- {p}" for p in self.pinned)
        msgs = [{"role": "system", "content": text}]
        if self.summary:
            msgs.append({"role": "system", "content": "Summary of earlier work:\n" + self.summary})
        return msgs

    def messages(self) -> list[dict[str, Any]]:
        return self.system_messages() + self.turns

    def add(self, message: dict[str, Any]) -> None:
        self.turns.append(portable(message))

    def pin(self, fact: str) -> None:
        self.pinned.append(fact)

    # ---- compaction ----------------------------------------------------------
    def needs_compaction(self) -> bool:
        return estimate_tokens(self.messages()) > self.compact_at_tokens

    def _split_point(self) -> int:
        """Index where the kept tail starts. Always a user turn, so a tool call
        and its tool result are never separated."""
        cut = max(0, len(self.turns) - self.keep_recent)
        while 0 < cut < len(self.turns) and self.turns[cut]["role"] != "user":
            cut -= 1
        return cut

    def compact(self, summarize) -> bool:
        """Replace older turns with a summary. `summarize(messages) -> str`
        is any cheap model call (the harness passes lab-cheap)."""
        cut = self._split_point()
        if cut == 0:
            return False
        old = self.turns[:cut]
        transcript = ([{"role": "system", "content": "Earlier summary:\n" + self.summary}] if self.summary else []) + old
        prompt = [
            {"role": "system", "content": SUMMARY_PROMPT},
            {"role": "user", "content": json.dumps(transcript, ensure_ascii=False)},
        ]
        self.summary = summarize(prompt).strip()
        self.turns = self.turns[cut:]
        return True

    # ---- persistence ---------------------------------------------------------
    def save(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps(self.__dict__, indent=2, ensure_ascii=False))

    @classmethod
    def load(cls, path: str | Path) -> "Conversation":
        return cls(**json.loads(Path(path).read_text()))


@dataclass
class StepLog:
    """One row of the per-step usage log."""
    step: str
    alias: str
    model: str
    prompt_tokens: int
    cached_tokens: int
    completion_tokens: int
    cost_usd: float
    seconds: float

    @classmethod
    def from_response(cls, step: str, alias: str, raw, started: float) -> "StepLog":
        resp = raw.parse()
        u = resp.usage
        details = getattr(u, "prompt_tokens_details", None)
        cached = getattr(details, "cached_tokens", 0) or 0
        # LiteLLM proxy reports cost in a header; OpenRouter in usage.cost.
        cost = float(raw.headers.get("x-litellm-response-cost") or getattr(u, "cost", 0) or 0)
        model = raw.headers.get("x-litellm-model-name") or resp.model  # the backing model, not the alias
        return cls(step, alias, model, u.prompt_tokens, cached, u.completion_tokens,
                   cost, round(time.time() - started, 2))
