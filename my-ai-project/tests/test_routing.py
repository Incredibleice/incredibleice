"""Routing modes: rules, Arch-Router (faked), OpenRouter auto, logging."""
import json

import pytest

from lab.backends import MockBackend, OpenAICompatible, Router
from lab.budget import Ledger
from lab.config import PROJECT_DIR
from lab.engine import Engine
from lab.routing import AUTO_ALIAS, ArchRouter, ModelRouter, RouteConfig, RoutingLog, classify_rules
from lab.sessions import SessionStore
from lab.tools import Toolbox

CFG = RouteConfig.load(PROJECT_DIR / "routes.json")


@pytest.mark.parametrize("text,route", [
    ("what is a GGUF file?", "quick_question"),
    ("I get a Traceback: KeyError 'x' when I run it", "debugging"),
    ("write a python function that parses dates", "code_generation"),
    ("compare Tavily vs Brave with sources", "research"),
    ("design a multi-region architecture and explain the trade-offs", "hard_reasoning"),
])
def test_rules(text, route):
    assert classify_rules(text)[0] == route


def test_every_route_has_a_known_alias():
    for r in CFG.routes:
        assert r["alias"] in MockBackend.ALIASES or r["alias"].startswith("lab-")
    assert CFG.alias_for("other") == CFG.default_alias


class _FakeCompletions:
    def __init__(self, owner):
        self.owner = owner

    def create(self, **kw):
        self.owner.prompts.append(kw["messages"][0]["content"])
        msg = type("M", (), {"content": self.owner.reply})
        return type("R", (), {"choices": [type("C", (), {"message": msg})]})


class FakeArch(ArchRouter):
    """Arch-Router without Ollama: the real classify(), a fake model reply."""
    def __init__(self, reply):
        self.model, self.reply, self.prompts = "fake", reply, []
        chat = type("Chat", (), {})()
        chat.completions = _FakeCompletions(self)
        self.client = type("Client", (), {"chat": chat})()


def test_arch_prompt_uses_the_trained_format():
    arch = FakeArch('{"route": "research"}')
    d = ModelRouter(CFG, arch).decide("arch", "lab-cheap", [], "find recent papers on routers")
    assert d.alias == "lab-research" and d.route == "research" and not d.fallback
    p = arch.prompts[0]
    assert "<routes>" in p and "<conversation>" in p and '"quick_question"' in p and '{"route": "route_name"}' in p


def test_arch_reply_with_single_quotes():
    d = ModelRouter(CFG, FakeArch("{'route': 'debugging'}")).decide("arch", "lab-cheap", [], "x")
    assert d.route == "debugging" and not d.fallback


def test_arch_failure_falls_back_to_rules():
    d = ModelRouter(CFG, FakeArch("I think maybe debugging")).decide("arch", "lab-cheap", [], "fix this error please")
    assert d.fallback and d.route == "debugging" and "rules used" in d.reason


def test_manual_keeps_your_pick_and_unavailable_modes_hide():
    r = ModelRouter(CFG)
    assert r.decide("manual", "lab-frontier", [], "hi").alias == "lab-frontier"
    assert r.modes() == ["manual", "rules"]
    assert ModelRouter(CFG, FakeArch(""), openrouter_auto=True).modes() == ["manual", "openrouter", "rules", "arch"]


def test_openrouter_auto_request_shape():
    b = OpenAICompatible("openrouter", "http://x", "k", {"lab-cheap": ["openrouter/free"]}, ["anthropic/*"])
    req = b.build_request(AUTO_ALIAS, [{"role": "user", "content": "q"}], "s1", None, 100)
    assert req["model"] == "openrouter/auto"
    assert req["extra_body"]["plugins"] == [{"id": "auto-router", "allowed_models": ["anthropic/*"]}]


def test_engine_routes_logs_and_compares(tmp_path):
    engine = Engine(Router(MockBackend()), SessionStore(tmp_path), Ledger(tmp_path, 1.0), Toolbox(tmp_path / "ws"),
                    ModelRouter(CFG, openrouter_auto=True), RoutingLog(tmp_path))
    s = engine.store.new("lab-cheap")
    s.routing = "rules"
    events = list(engine.run_turn(s, "design a system architecture with trade-offs"))
    route = next(e for e in events if e["type"] == "route")
    assert route["alias"] == "lab-frontier"
    assert "[mock/frontier]" in "".join(e["text"] for e in events if e["type"] == "delta")
    assert s.alias == "lab-cheap"                      # your manual pick is untouched
    s.routing = "openrouter"
    list(engine.run_turn(s, "hello"))
    s.routing = "manual"
    list(engine.run_turn(s, "hi again"))
    stats = {row["mode"]: row for row in engine.routing_log.stats()}
    assert set(stats) == {"rules", "openrouter", "manual"}
    assert stats["openrouter"]["models"] == {"mock/auto-picked-code": 1}
    assert stats["rules"]["avg_cost_usd"] > 0          # lab-frontier costs on the mock
