"""Engine tests on the mock backend: free, offline, a second or two.

    python -m pytest -q
"""
import json

import pytest

from lab.backends import MockBackend, Router
from lab.budget import Ledger
from lab.engine import Engine
from lab.sessions import SessionStore
from lab.tools import Toolbox


@pytest.fixture
def engine(tmp_path):
    (tmp_path / "ws").mkdir()
    (tmp_path / "ws" / "notes.md").write_text("hello from the workspace")
    return Engine(Router(MockBackend()), SessionStore(tmp_path), Ledger(tmp_path, 1.0), Toolbox(tmp_path / "ws"))


def run(engine, session, text, alias=None):
    return list(engine.run_turn(session, text, alias))


def text_of(events):
    return "".join(e["text"] for e in events if e["type"] == "delta")


def test_reply_streams_and_is_saved(engine):
    s = engine.store.new("lab-cheap")
    events = run(engine, s, "hi there")
    assert "You said: 'hi there'" in text_of(events)
    assert events[-1]["type"] == "done"
    again = engine.store.get(s.id)
    assert [t["role"] for t in again.convo.turns] == ["user", "assistant"]
    assert again.title == "hi there"
    assert again.transcript[-1]["usage"]["model"] == "mock/cheap"


def test_switching_models_keeps_context(engine):
    s = engine.store.new("lab-cheap")
    run(engine, s, "codename BLUE HERON")
    events = run(engine, s, "what was it?", alias="lab-frontier")
    reply = text_of(events)
    assert reply.startswith("[mock/frontier]")
    assert "BLUE HERON" in reply                       # the new model saw the old turn
    assert any(t["role"] == "event" and "Switched" in t["text"] for t in s.transcript)


def test_tool_loop_reads_workspace(engine):
    s = engine.store.new("lab-code")
    s.tools = "research"
    events = run(engine, s, "please list files")
    tools = [e for e in events if e["type"] == "tool"]
    assert tools and "notes.md" in tools[0]["result"]
    roles = [t["role"] for t in s.convo.turns]
    assert roles == ["user", "assistant", "tool", "assistant"]


def test_tools_stay_inside_workspace(tmp_path):
    box = Toolbox(tmp_path / "ws")
    assert "outside the workspace" in box.run("read_file", json.dumps({"path": "../secret"}))
    assert "isn't available" in box.run("rm_rf", "{}")


def test_compaction_when_context_grows(engine):
    s = engine.store.new("lab-cheap")
    s.convo.compact_at_tokens = 200
    s.convo.keep_recent = 2
    for i in range(6):
        events = run(engine, s, f"message number {i} " + "x" * 200)
    assert s.convo.summary.startswith("- (mock summary")
    assert any(t["role"] == "event" and "compacted" in t["text"] for t in s.transcript)
    assert len(s.transcript) > len(s.convo.turns)      # you still see everything


def test_budget_guard_blocks_and_rolls_back(engine):
    s = engine.store.new("lab-frontier")
    engine.ledger.monthly_budget = 0.0001
    run(engine, s, "first")                            # costs $0.0001 on the mock
    events = run(engine, s, "second")
    assert events[0]["type"] == "error" and "limit" in events[0]["message"]
    assert [t["content"] for t in s.convo.turns if t["role"] == "user"] == ["first"]


def test_unknown_local_model_is_an_error_not_a_fallback(engine):
    s = engine.store.new("lab-cheap")
    events = run(engine, s, "hi", alias="local/llama")
    assert events[0]["type"] == "error" and "Local models are off" in events[0]["message"]
    assert s.convo.turns == []


def test_openrouter_request_shape():
    from lab.backends import OpenAICompatible
    b = OpenAICompatible("openrouter", "http://x", "k", {"lab-frontier": ["anthropic/claude-sonnet-5.5", "openai/y"]})
    req = b.build_request("lab-frontier", [{"role": "user", "content": "q"}], "sess1", None, 100)
    assert req["model"] == "anthropic/claude-sonnet-5.5"
    assert req["extra_body"]["models"] == ["anthropic/claude-sonnet-5.5", "openai/y"]
    assert req["extra_body"]["session_id"] == "sess1"
    assert req["extra_body"]["cache_control"] == {"type": "ephemeral"}


def test_auto_tools_tell_the_model_when_to_search(engine):
    s = engine.store.new("lab-code")          # new chats use auto tools
    assert s.tools == "auto"
    seen = []
    backend = engine.router.backend_for("lab-code")
    original = backend.stream
    def spy(alias, messages, *a, **k):
        seen.append(messages)
        return original(alias, messages, *a, **k)
    backend.stream = spy
    events = run(engine, s, "please list files")
    assert [e for e in events if e["type"] == "tool"]
    assert any(m["role"] == "system" and "web_search" in m["content"] for m in seen[0])
    assert not any("web_search" in str(t.get("content")) for t in s.convo.turns if t["role"] == "system")
