import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bench  # noqa: E402


def test_openrouter_request_uses_fallbacks_session_and_caching(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    monkeypatch.delenv("LAB_BACKEND", raising=False)
    monkeypatch.delenv("LAB_MODELS", raising=False)
    lab = bench.Lab(max_cost=0.5)
    req = lab.request("lab-frontier", [{"role": "user", "content": "hi"}], "s1")
    assert req["model"].startswith("anthropic/")
    assert req["extra_body"]["models"] == lab.models["lab-frontier"]
    assert req["extra_body"]["session_id"] == "s1"
    assert req["extra_body"]["cache_control"] == {"type": "ephemeral"}
    free = lab.request("lab-cheap", [], "s1")
    assert free["model"] == "openrouter/free" and "cache_control" not in free["extra_body"]


def test_every_alias_used_by_bench_is_mapped(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "x")
    lab = bench.Lab(max_cost=0.5)
    assert {"lab-cheap", "lab-code", "lab-research", "lab-frontier"} <= set(lab.models)


def test_proxy_request_passes_alias(monkeypatch):
    monkeypatch.setenv("LAB_BACKEND", "proxy")
    monkeypatch.setenv("LAB_KEY", "sk-test")
    req = bench.Lab(max_cost=0.5).request("lab-code", [], "s1")
    assert req["model"] == "lab-code" and req["extra_headers"]["x-litellm-session-id"] == "s1"
