"""Routing: deciding which model answers each message.

Picking the model by hand works, but the cheapest way to save money is to
send easy messages to cheap models automatically and save the expensive
ones for hard work. That's a router. You can switch between four modes per
chat and compare them (every decision is logged, see RoutingLog):

  manual     you pick the alias from the menu (what the lab did before)
  openrouter OpenRouter's own Auto Router chooses, from models you allow
             (routes.json > openrouter_auto.allowed_models). A black box,
             but a well-tuned one.
  rules      a few lines of keyword and length rules, right here. Instant
             and free. The baseline every smarter router has to beat.
  arch       Arch-Router-1.5B, a small model running on YOUR laptop through
             Ollama. It reads the conversation and picks a route by name.

The local modes don't pick models directly. They pick a ROUTE (a kind of
request: "debugging", "research"...), and routes.json maps each route to an
alias. That split is the key idea from the Arch-Router paper: the
classifier understands requests, you decide which model suits each one, and
you can change that decision without retraining anything.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

MODES = ("manual", "openrouter", "rules", "arch")
AUTO_ALIAS = "openrouter/auto"     # what the openrouter mode sends as the model


@dataclass
class RouteDecision:
    mode: str
    alias: str                 # the alias the engine will call
    route: str = ""            # the route the classifier chose ("" for manual/openrouter)
    reason: str = ""           # one line a human can read
    router_ms: float = 0.0     # how long deciding took
    fallback: bool = False     # True if the chosen classifier failed and rules decided

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class RouteConfig:
    """routes.json: the routes, the alias for each, and the OpenRouter allow-list."""
    routes: list[dict[str, str]]
    default_alias: str
    auto_allowed: list[str] = field(default_factory=list)

    @classmethod
    def load(cls, path: Path) -> "RouteConfig":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(routes=data["routes"], default_alias=data["default_alias"],
                   auto_allowed=data.get("openrouter_auto", {}).get("allowed_models", []))

    def alias_for(self, route: str) -> str:
        for r in self.routes:
            if r["name"] == route:
                return r["alias"]
        return self.default_alias          # "other" or anything unknown


# ---------------------------------------------------------------------------
# Classifier 1: rules. Read this first; it shows what a router has to decide.
# ---------------------------------------------------------------------------
RULES: list[tuple[str, re.Pattern]] = [
    # (route, pattern). First match wins, so order matters: specific first.
    ("debugging", re.compile(r"\b(traceback|exception|error|bug|fails?|failing|broken|crash|doesn'?t work|stack ?trace)\b", re.I)),
    ("code_generation", re.compile(r"\b(write|implement|create|build|generate|refactor)\b.*\b(code|function|class|script|test|api|program|module)\b|```", re.I | re.S)),
    ("research", re.compile(r"\b(research|compare|sources?|cite|citations?|latest|news|paper|survey|pros and cons|vs\.?)\b", re.I)),
    ("hard_reasoning", re.compile(r"\b(architect(ure)?|design a|trade-?offs?|prove|strategy|plan (the|a|my)|step by step|in depth|threat model)\b", re.I)),
]


def classify_rules(text: str) -> tuple[str, str]:
    """Returns (route, reason)."""
    for route, pattern in RULES:
        m = pattern.search(text)
        if m:
            return route, f"keyword '{m.group(0)[:30]}'"
    if len(text) > 1500:                       # long prompts are usually real work
        return "hard_reasoning", f"long message ({len(text)} chars)"
    return "quick_question", "no keyword matched; short message"


# ---------------------------------------------------------------------------
# Classifier 2: Arch-Router-1.5B on Ollama. The prompt below is the one its
# authors trained with (from the model card); it works best word for word.
# ---------------------------------------------------------------------------
ARCH_TASK = """
You are a helpful assistant designed to find the best suited route.
You are provided with route description within <routes></routes> XML tags:
<routes>

{routes}

</routes>

<conversation>

{conversation}

</conversation>
"""

ARCH_FORMAT = """
Your task is to decide which route is best suit with user intent on the conversation in <conversation></conversation> XML tags.  Follow the instruction:
1. If the latest intent from user is irrelevant or user intent is full filled, response with other route {"route": "other"}.
2. You must analyze the route descriptions and find the best match route for user latest intent.
3. You only response the name of the route that best matches the user's request, use the exact name in the <routes></routes>.

Based on your analysis, provide your response in the following JSON formats if you decide to match any route:
{"route": "route_name"}
"""


class ArchRouter:
    def __init__(self, base_url: str, model: str):
        from openai import OpenAI
        self.model = model
        self.client = OpenAI(base_url=base_url, api_key="ollama", timeout=30)

    def status(self) -> str:
        """'ready', 'model not pulled' or 'Ollama not running'. Cached for 30 s."""
        now = time.time()
        if now - getattr(self, "_checked", 0) > 30:
            try:
                ids = [m.id for m in self.client.with_options(timeout=2).models.list()]
                self._status = "ready" if self.model in ids else "model not pulled"
            except Exception:
                self._status = "Ollama not running"
            self._checked = now
        return self._status

    @staticmethod
    def recent_conversation(turns: list[dict], text: str, keep: int = 4) -> list[dict[str, str]]:
        """The classifier only needs the last few messages, as plain text.
        Fewer tokens in means a faster answer on a laptop CPU."""
        convo = [{"role": t["role"], "content": (t.get("content") or "")[:1500]}
                 for t in turns if t["role"] in ("user", "assistant") and t.get("content")]
        return convo[-keep:] + [{"role": "user", "content": text[:3000]}]

    def prompt(self, cfg: RouteConfig, conversation: list[dict]) -> str:
        routes = [{"name": r["name"], "description": r["description"]} for r in cfg.routes]
        return ARCH_TASK.format(routes=json.dumps(routes), conversation=json.dumps(conversation)) + ARCH_FORMAT

    def classify(self, cfg: RouteConfig, turns: list[dict], text: str) -> tuple[str, str]:
        reply = self.client.chat.completions.create(
            model=self.model, temperature=0, max_tokens=24,
            messages=[{"role": "user", "content": self.prompt(cfg, self.recent_conversation(turns, text))}],
        ).choices[0].message.content or ""
        # It answers {"route": "name"}, sometimes with single quotes; accept both.
        m = re.search(r'["\']route["\']\s*:\s*["\']([^"\']+)["\']', reply)
        if not m:
            raise ValueError(f"unexpected classifier reply: {reply[:80]!r}")
        return m.group(1), f"Arch-Router said {m.group(1)}"


# ---------------------------------------------------------------------------
# The router the engine talks to
# ---------------------------------------------------------------------------
class ModelRouter:
    def __init__(self, cfg: RouteConfig, arch: ArchRouter | None = None, openrouter_auto: bool = False):
        self.cfg = cfg
        self.arch = arch
        self.openrouter_auto = openrouter_auto   # only when the backend is OpenRouter

    def modes(self) -> list[str]:
        """The modes this setup can actually run."""
        return [m for m in MODES
                if m in ("manual", "rules") or (m == "openrouter" and self.openrouter_auto)
                or (m == "arch" and self.arch)]

    def decide(self, mode: str, picked_alias: str, turns: list[dict], text: str) -> RouteDecision:
        started = time.perf_counter()
        ms = lambda: round((time.perf_counter() - started) * 1000, 1)

        if mode == "openrouter" and self.openrouter_auto:
            return RouteDecision(mode, AUTO_ALIAS, reason="OpenRouter Auto Router picks the model", router_ms=ms())
        if mode == "arch" and self.arch:
            try:
                route, reason = self.arch.classify(self.cfg, turns, text)
                return RouteDecision(mode, self.cfg.alias_for(route), route, reason, ms())
            except Exception as e:   # Ollama not running, model missing, odd reply...
                route, reason = classify_rules(text)
                return RouteDecision(mode, self.cfg.alias_for(route), route,
                                     f"Arch-Router failed ({type(e).__name__}), rules used: {reason}", ms(), True)
        if mode == "rules":
            route, reason = classify_rules(text)
            return RouteDecision(mode, self.cfg.alias_for(route), route, reason, ms())
        return RouteDecision("manual", picked_alias, reason="you picked it", router_ms=ms())


class RoutingLog:
    """One JSON line per turn in LAB_HOME/routing.jsonl, so modes can be compared
    on cost, speed and which models they pick. Open it in Excel if you like."""

    def __init__(self, home: Path):
        self.path = Path(home) / "routing.jsonl"

    def record(self, row: dict[str, Any]) -> None:
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": time.time(), **row}) + "\n")

    def rows(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return out

    def stats(self) -> list[dict[str, Any]]:
        """Per mode: turns, average cost, average router time, average reply time,
        and which models it ended up using."""
        by_mode: dict[str, list[dict]] = {}
        for r in self.rows():
            by_mode.setdefault(r["mode"], []).append(r)
        table = []
        for mode in MODES:
            rows = by_mode.get(mode, [])
            if not rows:
                continue
            models: dict[str, int] = {}
            for r in rows:
                models[r.get("model", "?")] = models.get(r.get("model", "?"), 0) + 1
            n = len(rows)
            table.append({
                "mode": mode, "turns": n,
                "avg_cost_usd": round(sum(r.get("cost_usd", 0) for r in rows) / n, 6),
                "total_cost_usd": round(sum(r.get("cost_usd", 0) for r in rows), 5),
                "avg_router_ms": round(sum(r.get("router_ms", 0) for r in rows) / n, 1),
                "avg_reply_s": round(sum(r.get("reply_s", 0) for r in rows) / n, 2),
                "fallbacks": sum(1 for r in rows if r.get("fallback")),
                "models": dict(sorted(models.items(), key=lambda kv: -kv[1])),
            })
        return table
