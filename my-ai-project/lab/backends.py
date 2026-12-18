"""Backends: the only code that talks to a model endpoint.

Every backend has the same two methods, so the engine never cares where a
model lives:

    aliases()                          -> names you can pick in the UI
    stream(alias, messages, ...)       -> yields ("text", str)
                                                 ("tool_call", ToolCall)
                                                 ("usage", Usage)

OpenRouter, the LiteLLM proxy and Ollama all speak the same OpenAI-style
/chat/completions API, so one class (OpenAICompatible) covers all three.
They differ only in how an alias becomes a request. MockBackend fakes a
model for tests and offline UI work, at $0.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, asdict
from typing import Any, Iterator

from .context import SUMMARY_PROMPT, estimate_tokens
from .routing import AUTO_ALIAS


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str          # JSON text, exactly as the model wrote it


@dataclass
class Usage:
    """What one model call cost. One row of the ledger."""
    alias: str
    model: str              # the model that actually answered (after fallbacks)
    prompt_tokens: int = 0
    cached_tokens: int = 0  # prompt tokens served from the provider's cache (cheaper)
    completion_tokens: int = 0
    cost_usd: float = 0.0
    seconds: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class OpenAICompatible:
    """OpenRouter, a LiteLLM proxy, or Ollama.

    kind="openrouter": aliases come from models.openrouter.json. Each alias is
        a list of model ids; OpenRouter tries them in order (`models`), we add
        a session id (keeps one provider, so its prompt cache stays warm) and
        cache_control for Claude models.
    kind="proxy": the proxy already knows the aliases; we just send the name.
    kind="ollama": aliases are "local/<model>" for each model Ollama has pulled.
    """

    def __init__(self, kind: str, base_url: str, api_key: str | None,
                 alias_map: dict[str, list[str]] | None = None, auto_allowed: list[str] | None = None):
        from openai import OpenAI   # imported here so the mock backend needs no SDK
        self.kind = kind
        self.alias_map = alias_map or {}
        self.auto_allowed = auto_allowed or []     # for OpenRouter's Auto Router
        self.client = OpenAI(base_url=base_url, api_key=api_key or "none", timeout=120)
        self._listed: list[str] | None = None

    # ---- which names can the user pick? --------------------------------------
    def aliases(self) -> list[str]:
        if self.kind == "openrouter":
            return list(self.alias_map)
        if self._listed is None:             # ask the server once, then remember
            try:
                ids = [m.id for m in self.client.with_options(timeout=3).models.list()]
            except Exception:
                ids = []
            self._listed = [f"local/{i}" for i in ids] if self.kind == "ollama" else ids
        return self._listed

    # ---- alias -> request arguments ------------------------------------------
    def build_request(self, alias: str, messages: list[dict], session_id: str,
                      tools: list[dict] | None, max_tokens: int) -> dict[str, Any]:
        req: dict[str, Any] = {"messages": messages, "max_tokens": max_tokens}
        if tools:
            req["tools"] = tools
        if self.kind == "openrouter" and alias == AUTO_ALIAS:
            # OpenRouter's Auto Router picks the model; the plugin limits its choices.
            extra = {"session_id": session_id, "usage": {"include": True}}
            if self.auto_allowed:
                extra["plugins"] = [{"id": "auto-router", "allowed_models": self.auto_allowed}]
            req.update(model=AUTO_ALIAS, extra_body=extra)
        elif self.kind == "openrouter":
            ids = self.alias_map[alias]
            extra: dict[str, Any] = {"session_id": session_id, "usage": {"include": True}}
            if len(ids) > 1:
                extra["models"] = ids                       # fallback chain
            if ids[0].startswith("anthropic/"):
                extra["cache_control"] = {"type": "ephemeral"}
            req.update(model=ids[0], extra_body=extra)
        elif self.kind == "proxy":
            req.update(model=alias, extra_headers={"x-litellm-session-id": session_id})
        else:  # ollama
            req.update(model=alias.removeprefix("local/"))
        return req

    # ---- the call itself -------------------------------------------------------
    def stream(self, alias: str, messages: list[dict], session_id: str,
               tools: list[dict] | None = None, max_tokens: int = 4000) -> Iterator[tuple[str, Any]]:
        started = time.time()
        req = self.build_request(alias, messages, session_id, tools, max_tokens)
        raw = self.client.chat.completions.with_raw_response.create(
            stream=True, stream_options={"include_usage": True}, **req)
        usage = Usage(alias=alias, model=req["model"])
        header_cost = raw.headers.get("x-litellm-response-cost")   # proxy reports cost here
        pending: dict[int, dict[str, str]] = {}   # tool calls arrive in pieces, by index

        for chunk in raw.parse():
            if getattr(chunk, "model", None):
                usage.model = chunk.model           # the model that really answered
            if chunk.usage:                         # last chunk: token counts and cost
                u = chunk.usage
                details = getattr(u, "prompt_tokens_details", None)
                usage.prompt_tokens = u.prompt_tokens or 0
                usage.completion_tokens = u.completion_tokens or 0
                usage.cached_tokens = getattr(details, "cached_tokens", 0) or 0
                usage.cost_usd = float(getattr(u, "cost", 0) or 0)   # OpenRouter puts cost here
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta
            if delta.content:
                yield "text", delta.content
            for tc in delta.tool_calls or []:
                slot = pending.setdefault(tc.index, {"id": "", "name": "", "arguments": ""})
                slot["id"] = tc.id or slot["id"]
                if tc.function:
                    slot["name"] += tc.function.name or ""
                    slot["arguments"] += tc.function.arguments or ""

        for slot in pending.values():
            yield "tool_call", ToolCall(slot["id"], slot["name"], slot["arguments"] or "{}")
        if header_cost:
            usage.cost_usd = float(header_cost)
        usage.seconds = round(time.time() - started, 2)
        yield "usage", usage


class MockBackend:
    """A fake model. Free, offline, deterministic: for tests and UI work.

    It echoes what it can see, so you can watch context survive a model
    switch. With tools on, say "list files", "search ..." or "run tests" to
    watch the tool loop.
    """

    ALIASES = {"lab-cheap": "mock/cheap", "lab-code": "mock/code",
               "lab-research": "mock/research", "lab-frontier": "mock/frontier"}

    def aliases(self) -> list[str]:
        return list(self.ALIASES)

    @staticmethod
    def _pick_tool(text: str, tools: list[dict]) -> ToolCall | None:
        """Pretend to decide on a tool, from key phrases in your message."""
        offered = {t["function"]["name"] for t in tools}
        text = text.lower()
        for phrase, name, args in [("list files", "list_files", {"path": "."}),
                                   ("search", "web_search", {"query": text}),
                                   ("run tests", "run_pytest", {"path": "."})]:
            if phrase in text and name in offered:
                return ToolCall("call_1", name, json.dumps(args))
        return None

    def stream(self, alias, messages, session_id, tools=None, max_tokens=4000):
        model = self.ALIASES.get(alias, "mock/auto-picked-code" if alias == AUTO_ALIAS else alias)
        last = messages[-1]
        if messages[0]["content"].startswith(SUMMARY_PROMPT[:40]):
            reply = "- (mock summary of %d earlier messages)" % len(json.loads(last["content"]))
        elif last["role"] == "tool":
            reply = "The tool returned:\n```\n%s\n```" % last["content"][:500]
        elif tools and (call := self._pick_tool(last.get("content") or "", tools)):
            yield "tool_call", call
            reply = ""
        else:
            users = [m["content"] for m in messages if m["role"] == "user"]
            reply = (f"[{model}] You said: {users[-1]!r}. I can see {len(messages)} messages, "
                     f"{len(users)} from you.")
            if len(users) > 1:
                reply += f" Your first message was {users[0]!r}."
        for i, word in enumerate(reply.split(" ") if reply else []):
            yield "text", (" " if i else "") + word        # stream word by word
        cost = 0.0001 if alias == "lab-frontier" else 0.0
        yield "usage", Usage(alias, model, estimate_tokens(messages), 0, len(reply) // 4, cost, 0.01)


class Router:
    """Picks the backend for an alias.

    Cloud aliases go to the main backend. "local/..." aliases go to Ollama,
    and only when you pick them: a local model is never a silent fallback.
    """

    def __init__(self, main, local=None):
        self.main = main
        self.local = local

    @classmethod
    def from_settings(cls, s) -> "Router":
        from .config import load_aliases
        if s.backend == "mock":
            main = MockBackend()
        elif s.backend == "openrouter":
            if not s.api_key:
                raise SystemExit("OPENROUTER_API_KEY is not set. Start through labsecrets "
                                 "(python labsecrets.py run -- python -m lab serve), which reads Infisical "
                                 "and .env, or set LAB_BACKEND=mock to try the UI.")
            from .routing import RouteConfig
            main = OpenAICompatible("openrouter", s.router_url, s.api_key, load_aliases(s.models_file),
                                    RouteConfig.load(s.routes_file).auto_allowed)
        elif s.backend == "proxy":
            main = OpenAICompatible("proxy", s.router_url, s.api_key)
        else:
            raise SystemExit("LAB_BACKEND must be openrouter, proxy or mock")
        local = OpenAICompatible("ollama", s.ollama_url, "ollama") if s.ollama_url else None
        return cls(main, local)

    def aliases(self) -> list[str]:
        return self.main.aliases() + (self.local.aliases() if self.local else [])

    def backend_for(self, alias: str):
        if alias.startswith("local/"):
            if not self.local:
                raise ValueError("Local models are off. Set LAB_OLLAMA_URL=http://localhost:11434/v1")
            return self.local
        return self.main
