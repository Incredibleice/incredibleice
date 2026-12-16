"""Web API tests with FastAPI's test client and the mock backend."""
import json
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from lab.__main__ import build_engine
from lab.config import Settings
from lab.server import create_app


@pytest.fixture
def make_client(tmp_path, monkeypatch):
    def make(**overrides):
        monkeypatch.setenv("LAB_BACKEND", "mock")
        monkeypatch.setenv("LAB_HOME", str(tmp_path))
        s = replace(Settings.from_env(), **overrides)
        return TestClient(create_app(build_engine(s), s))
    return make


def test_chat_round_trip(make_client):
    c = make_client()
    assert "lab-cheap" in c.get("/api/state").json()["aliases"]
    sid = c.post("/api/sessions", json={"alias": "lab-code"}).json()["id"]
    r = c.post(f"/api/sessions/{sid}/chat", json={"text": "hello", "alias": "lab-code"})
    events = [json.loads(line) for line in r.text.splitlines()]
    assert events[-1]["type"] == "done"
    assert c.get(f"/api/sessions/{sid}").json()["transcript"][0]["text"] == "hello"
    pinned = c.post(f"/api/sessions/{sid}/pin", json={"fact": "Python 3.12"}).json()["pinned"]
    assert pinned == ["Python 3.12"]
    assert c.get("/api/state").json()["sessions"][0]["id"] == sid


def test_token_required_when_set(make_client):
    c = make_client(ui_token="s3cret")
    assert c.get("/api/state").status_code == 401
    assert c.get("/api/state", headers={"Authorization": "Bearer s3cret"}).status_code == 200
    assert c.get("/").status_code == 200              # the page itself loads, then asks


def test_bad_session_id(make_client):
    c = make_client()
    assert c.get("/api/sessions/..%2Fetc").status_code == 404
    assert c.get("/api/sessions/nope").status_code == 404


def test_icons_served(make_client):
    c = make_client()
    assert c.get("/icon-192.png").headers["content-type"] == "image/png"
    assert c.get("/icon-999.png").status_code == 404
