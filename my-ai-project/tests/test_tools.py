"""Tool levels, the workspace fence, web search and the code runner."""
import json
import os

import pytest

from lab import tools as tools_mod
from lab.backends import MockBackend, Router
from lab.budget import Ledger
from lab.engine import Engine
from lab.sessions import Session, SessionStore
from lab.tools import Toolbox


@pytest.fixture
def box(tmp_path):
    return Toolbox(tmp_path / "ws", {"tavily": "tvly-test"})


def test_levels_offer_the_right_tools(box):
    names = lambda level: [d["function"]["name"] for d in box.definitions(level) or []]
    assert names("off") == []
    assert "web_search" in names("research") and "write_file" not in names("research")
    assert {"write_file", "run_python", "run_pytest"} <= set(names("sandbox"))


def test_research_level_cannot_write(box):
    out = box.run("write_file", json.dumps({"path": "x.py", "content": "1"}), level="research")
    assert "isn't available" in out and not (box.root / "x.py").exists()


def test_write_then_run_and_test(box):
    box.run("write_file", json.dumps({"path": "calc/add.py", "content": "def add(a, b):\n    return a + b\n"}))
    box.run("write_file", json.dumps({"path": "calc/test_add.py",
                                      "content": "from add import add\n\ndef test_add():\n    assert add(2, 3) == 5\n"}))
    box.run("write_file", json.dumps({"path": "hello.py", "content": "import sys\nprint('hi', *sys.argv[1:])\n"}))
    assert "hi there" in box.run("run_python", json.dumps({"path": "hello.py", "args": ["there"]}))
    report = box.run("run_pytest", json.dumps({"path": "calc"}))
    assert report.startswith("exit code 0") and "1 passed" in report


def test_code_does_not_see_api_keys(box, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-secret")
    box.run("write_file", json.dumps({"path": "env.py", "content": "import os\nprint(os.environ.get('OPENROUTER_API_KEY'))\n"}))
    assert "sk-or-secret" not in box.run("run_python", json.dumps({"path": "env.py"}))


def test_runaway_code_is_stopped(box, monkeypatch):
    monkeypatch.setattr(tools_mod, "RUN_TIMEOUT_S", 1)
    box.run("write_file", json.dumps({"path": "loop.py", "content": "while True: pass\n"}))
    assert "stopped after 1 seconds" in box.run("run_python", json.dumps({"path": "loop.py"}))


def test_files_stay_inside_workspace(box):
    assert "outside the workspace" in box.run("write_file", json.dumps({"path": "../evil.txt", "content": "x"}))
    assert not (box.root.parent / "evil.txt").exists()


def test_fetch_refuses_private_addresses(box):
    for url in ["http://127.0.0.1:8765/api/state", "http://192.168.1.1/", "http://169.254.169.254/", "file:///etc/passwd"]:
        assert box.run("fetch_url", json.dumps({"url": url})).startswith("Error")


def test_html_to_text():
    p = tools_mod._TextExtractor()
    p.feed("<html><head><title>T</title><script>x=1</script></head><body><nav>menu</nav>"
           "<h1>Head</h1><p>Para <b>bold</b>.</p></body></html>")
    assert p.title == "T" and p.text() == "Head\nPara bold ."


def test_web_search_formats_results(box, monkeypatch):
    monkeypatch.setattr(tools_mod, "search_tavily", lambda q, n, key: [
        {"title": "Result", "url": "https://example.com", "snippet": "about " + q}])
    out = box.run("web_search", json.dumps({"query": "lab"}), level="research")
    assert "[1] Result\nhttps://example.com\nabout lab" == out


def test_web_search_without_key_explains(tmp_path):
    assert "TAVILY_API_KEY" in Toolbox(tmp_path).web_search("x")


def test_engine_runs_pytest_in_sandbox(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "test_ok.py").write_text("def test_ok():\n    assert True\n")
    engine = Engine(Router(MockBackend()), SessionStore(tmp_path), Ledger(tmp_path, 1.0), Toolbox(ws))
    s = engine.store.new("lab-code")
    s.tools = "sandbox"
    events = list(engine.run_turn(s, "please run tests"))
    tool = next(e for e in events if e["type"] == "tool")
    assert tool["name"] == "run_pytest" and "1 passed" in tool["result"]


def test_old_session_files_still_load():
    s = Session.from_dict({"id": "abc", "title": "t", "alias": "lab-cheap", "tools_enabled": True,
                           "created": 0, "updated": 0, "steps": [], "transcript": [],
                           "convo": {"instructions": "x"}})
    assert s.tools == "research"


def test_search_meter_counts_and_pauses(tmp_path, monkeypatch):
    from lab.tools import SearchMeter
    calls = []
    monkeypatch.setattr(tools_mod, "search_tavily", lambda q, n, key: calls.append(q) or [
        {"title": "R", "url": "https://e.com", "snippet": "s"}])
    box = Toolbox(tmp_path / "ws", {"tavily": "k"}, SearchMeter(tmp_path / "usage.json", 2, hard_stop=True))
    box.web_search("a"); box.web_search("b")
    out = box.web_search("c")
    assert len(calls) == 2 and box.meter.used() == 2
    assert "paused" in out and "2 searches this month, plan 2" in out
    box.meter.hard_stop = False                      # pay-as-you-go: keeps searching
    box.web_search("d")
    assert len(calls) == 3


def test_provider_limit_becomes_a_clear_message(tmp_path, monkeypatch):
    import urllib.error
    def over(q, n, key):
        raise urllib.error.HTTPError("https://api.tavily.com/search", 432, "limit", {}, None)
    monkeypatch.setattr(tools_mod, "search_tavily", over)
    out = Toolbox(tmp_path / "ws", {"tavily": "k"}).web_search("x")
    assert "paused" in out and "432" in out


def test_auto_offers_search_but_runs_code_only_when_asked(box):
    names = lambda text: [d["function"]["name"] for d in box.definitions("auto", text)]
    assert "web_search" in names("what's the weather in Boston?")
    assert "write_file" in names("draft a script")
    assert "run_python" not in names("what's the latest Python release?")
    assert "run_python" in names("write add.py and run it")
    assert "run_pytest" in names("please test my code")
    refused = box.run("run_python", json.dumps({"path": "x.py"}), "auto", "summarize this page")
    assert "go-ahead" in refused
    assert box.guidance("auto") and box.guidance("research") is None


def test_new_chats_default_to_auto():
    assert Session(convo=None, alias="lab-cheap").tools == "auto"
