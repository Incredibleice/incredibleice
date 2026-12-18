import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import labsecrets  # noqa: E402
from labsecrets import Infisical, SecretError, get_secret  # noqa: E402


class FakeHttp:
    """Records calls and answers like Infisical would."""

    def __init__(self):
        self.calls = []
        self.vault = {}
        self.keys = {}
        self.fail_check = False

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url, body))
        if "infisical" in url:
            if url.endswith("/universal-auth/login"):
                ok = body == {"clientId": "cid", "clientSecret": "csec"}
                return (200, {"accessToken": "tok"}) if ok else (401, {"message": "bad"})
            assert headers["Authorization"] == "Bearer tok"
            name = url.split("/api/v4/secrets/")[1].split("?")[0]
            if method == "GET":
                return (200, {"secret": {"secretValue": self.vault[name]}}) if name in self.vault else (404, {})
            if method == "PATCH" and name not in self.vault:
                return 404, {}
            self.vault[name] = body["secretValue"]
            return 200, {}
        path = url.split("/api/v1")[1]
        if path == "/key":
            live = {k["_secret"] for k in self.keys.values() if not k["disabled"]}
            ok = headers["Authorization"][7:] in live and not self.fail_check
            return (200, {"data": {}}) if ok else (401, {"error": {"message": "invalid"}})
        if path.startswith("/keys?"):
            return 200, {"data": [{k: v for k, v in x.items() if k != "_secret"} for x in self.keys.values()]}
        if method == "POST" and path == "/keys":
            h = f"hash{len(self.keys)}"
            self.keys[h] = {"hash": h, "name": body["name"], "label": "sk-or-v1-x...y", "disabled": False,
                            "limit": body["limit"], "limit_reset": body["limit_reset"], "_secret": f"sk-{h}"}
            return 201, {"key": f"sk-{h}", "data": {"hash": h, "name": body["name"]}}
        h = path.split("/keys/")[1]
        if h not in self.keys:
            return 404, {"error": {"message": "nope"}}
        if method == "GET":
            return 200, {"data": self.keys[h]}
        if method == "PATCH":
            self.keys[h].update(body)
            return 200, {"data": self.keys[h]}
        if method == "DELETE":
            del self.keys[h]
            return 200, {}
        raise AssertionError(url)


@pytest.fixture
def clean_env(monkeypatch, tmp_path):
    for k in ["OPENROUTER_API_KEY", "INFISICAL_PROJECT_ID", "INFISICAL_CLIENT_ID", "INFISICAL_CLIENT_SECRET"]:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(labsecrets, "_keyring_get", lambda name: None)
    monkeypatch.setenv("LAB_ENV_FILE", str(tmp_path / ".env"))
    return tmp_path


def vault_for(http):
    return Infisical("proj", "cid", "csec", http=http)


def test_lookup_order_env_then_infisical_then_dotenv(clean_env, monkeypatch):
    http = FakeHttp()
    (clean_env / ".env").write_text('# c\nOPENROUTER_API_KEY="from-dotenv"\n')
    assert get_secret("OPENROUTER_API_KEY", infisical=vault_for(http)) == "from-dotenv"
    http.vault["OPENROUTER_API_KEY"] = "from-vault"
    assert get_secret("OPENROUTER_API_KEY", infisical=vault_for(http)) == "from-vault"
    monkeypatch.setenv("OPENROUTER_API_KEY", "from-env")
    assert get_secret("OPENROUTER_API_KEY", infisical=vault_for(http)) == "from-env"


def test_missing_secret_names_the_fixes_without_values(clean_env):
    with pytest.raises(SecretError, match="Infisical"):
        get_secret("NOPE")
    assert get_secret("NOPE", required=False) is None


def test_infisical_set_creates_when_missing_and_bad_login_raises():
    http = FakeHttp()
    v = vault_for(http)
    v.set("A", "1")
    v.set("A", "2")
    assert http.vault["A"] == "2"
    assert [c[0] for c in http.calls if "secrets" in c[1]] == ["PATCH", "POST", "PATCH"]
    with pytest.raises(SecretError, match="login failed"):
        Infisical("proj", "cid", "wrong", http=http).get("A")


def test_run_merges_dotenv_vault_and_env(clean_env, monkeypatch):
    http = FakeHttp()
    (clean_env / ".env").write_text("A=dotenv\nB=dotenv\nC=dotenv\n")

    def fake_http(method, url, headers, body):
        if url.split("?")[0].endswith("/api/v4/secrets"):
            return 200, {"secrets": [{"secretKey": "B", "secretValue": "vault"},
                                     {"secretKey": "C", "secretValue": "vault"}]}
        return http(method, url, headers, body)

    monkeypatch.setattr(Infisical, "from_env", classmethod(lambda cls, http=None: vault_for(fake_http)))
    monkeypatch.setenv("C", "env")
    seen = {}
    import subprocess
    monkeypatch.setattr(subprocess, "call", lambda cmd, env: seen.update(env) or 0)
    assert labsecrets.run(["x"]) == 0
    assert (seen["A"], seen["B"], seen["C"]) == ("dotenv", "vault", "env")
