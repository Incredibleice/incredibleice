"""The real OpenAI-compatible code path, against a tiny fake server.

The fake speaks just enough of the /chat/completions streaming format
(server-sent events) to check that we assemble text, tool calls that arrive
in pieces, token counts and OpenRouter's usage.cost correctly.
"""
import json
import socket
import threading
import time

import pytest
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse

from lab.backends import OpenAICompatible, ToolCall

seen = []


def chunk(delta=None, usage=None, model="anthropic/claude-sonnet-5.5"):
    c = {"id": "x", "object": "chat.completion.chunk", "created": 0, "model": model,
         "choices": [] if delta is None else [{"index": 0, "delta": delta, "finish_reason": None}]}
    if usage:
        c["usage"] = usage
    return "data: " + json.dumps(c) + "\n\n"


fake = FastAPI()


@fake.post("/v1/chat/completions")
async def completions(request: Request):
    body = await request.json()
    seen.append(body)
    if body.get("tools"):
        parts = [chunk({"role": "assistant", "tool_calls": [
                     {"index": 0, "id": "call_9", "type": "function", "function": {"name": "read_file", "arguments": ""}}]}),
                 chunk({"tool_calls": [{"index": 0, "function": {"arguments": '{"path": '}}]}),
                 chunk({"tool_calls": [{"index": 0, "function": {"arguments": '"a.md"}'}}]})]
    else:
        parts = [chunk({"role": "assistant", "content": "Hel"}), chunk({"content": "lo"})]
    parts.append(chunk(usage={"prompt_tokens": 50, "completion_tokens": 2, "total_tokens": 52,
                              "prompt_tokens_details": {"cached_tokens": 40}, "cost": 0.00123}))
    parts.append("data: [DONE]\n\n")
    return StreamingResponse(iter(parts), media_type="text/event-stream")


@pytest.fixture(scope="module")
def base_url():
    sock = socket.socket(); sock.bind(("127.0.0.1", 0)); port = sock.getsockname()[1]; sock.close()
    server = uvicorn.Server(uvicorn.Config(fake, host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}/v1"
    server.should_exit = True


def test_streams_text_and_usage(base_url):
    b = OpenAICompatible("openrouter", base_url, "k", {"lab-frontier": ["anthropic/claude-sonnet-5.5", "openai/y"]})
    events = list(b.stream("lab-frontier", [{"role": "user", "content": "hi"}], "s1"))
    assert "".join(v for k, v in events if k == "text") == "Hello"
    usage = events[-1][1]
    assert (usage.prompt_tokens, usage.cached_tokens, usage.cost_usd) == (50, 40, 0.00123)
    assert seen[-1]["models"] == ["anthropic/claude-sonnet-5.5", "openai/y"]
    assert seen[-1]["stream_options"] == {"include_usage": True}


def test_assembles_tool_call_pieces(base_url):
    b = OpenAICompatible("proxy", base_url, "k")
    events = list(b.stream("lab-code", [{"role": "user", "content": "read"}], "s1",
                           tools=[{"type": "function", "function": {"name": "read_file", "parameters": {}}}]))
    calls = [v for k, v in events if k == "tool_call"]
    assert calls == [ToolCall("call_9", "read_file", '{"path": "a.md"}')]
    assert seen[-1]["model"] == "lab-code"
