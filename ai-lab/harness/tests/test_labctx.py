import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from labctx import Conversation, portable  # noqa: E402


def test_portable_drops_provider_fields():
    m = portable({"role": "assistant", "content": "hi", "reasoning_content": "secret",
                  "thinking_blocks": [{"x": 1}], "provider_specific_fields": {}, "refusal": None})
    assert m == {"role": "assistant", "content": "hi"}


def test_pinned_and_summary_go_in_system_prefix():
    c = Conversation("Be brief.", pinned=["Codename X"], summary="- earlier stuff")
    msgs = c.messages()
    assert msgs[0]["role"] == "system" and "Codename X" in msgs[0]["content"]
    assert "earlier stuff" in msgs[1]["content"]


def test_compaction_never_splits_tool_pairs():
    c = Conversation("x", keep_recent=2)
    c.add({"role": "user", "content": "u1"})
    c.add({"role": "assistant", "content": None, "tool_calls": [
        {"id": "t1", "type": "function", "function": {"name": "f", "arguments": "{}"}}]})
    c.add({"role": "tool", "tool_call_id": "t1", "content": "r"})
    c.add({"role": "assistant", "content": "a1"})
    c.add({"role": "user", "content": "u2"})
    c.add({"role": "assistant", "content": "a2"})
    assert c.compact(lambda msgs: "SUMMARY")
    assert c.summary == "SUMMARY"
    assert c.turns[0] == {"role": "user", "content": "u2"}


def test_compaction_feeds_previous_summary(tmp_path):
    seen = []
    c = Conversation("x", summary="old facts", keep_recent=0)
    c.add({"role": "user", "content": "new"})
    c.add({"role": "assistant", "content": "ok"})
    c.add({"role": "user", "content": "next"})
    c.compact(lambda msgs: seen.append(msgs) or "merged")
    assert "old facts" in seen[0][1]["content"]
    c.save(tmp_path / "s.json")
    assert Conversation.load(tmp_path / "s.json").summary == "merged"
