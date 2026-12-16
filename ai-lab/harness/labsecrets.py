"""Where the lab gets its API keys: Infisical first, then local fallbacks.

    from labsecrets import get_secret
    key = get_secret("OPENROUTER_API_KEY")

Lookup order for a name:
  1. The process environment. This covers `infisical run -- ...`, which
     injects every secret as an environment variable.
  2. Infisical, through its REST API, when a machine identity is configured
     (see "Infisical settings" below).
  3. A local .env file (LAB_ENV_FILE, harness/.env or ai-lab/.env), for when you
     are offline or have not set Infisical up yet.

To start any command with all lab secrets in its environment (works on
Windows, macOS and Linux, no Infisical CLI needed):

    python labsecrets.py run -- python bench.py

To see where each key would come from, without showing it:

    python labsecrets.py OPENROUTER_API_KEY

Values are never printed or logged. Only the standard library is used, so
this works without extra installs.

Infisical settings (none of these is a secret except the client secret):
  INFISICAL_PROJECT_ID     project id of "ai-lab" (Project settings)
  INFISICAL_ENV            environment slug, default "dev"
  INFISICAL_PATH           folder, default "/"
  INFISICAL_DOMAIN         default https://us.infisical.com (EU: https://eu.infisical.com)
  INFISICAL_CLIENT_ID      machine identity, universal auth
  INFISICAL_CLIENT_SECRET  the one bootstrap secret. Keep it in the OS keychain:
                           `python labsecrets.py store-identity` saves both
                           client values there if the `keyring` package is installed.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable, Optional

HERE = Path(__file__).parent
KEYRING_SERVICE = "ailab-infisical"

# (method, url, headers, json_body) -> (status, parsed_json)
Http = Callable[[str, str, dict, Optional[dict]], "tuple[int, dict]"]


def urllib_http(method: str, url: str, headers: dict, body: Optional[dict]) -> "tuple[int, dict]":
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw) if raw else {}
        except ValueError:
            return e.code, {"message": raw[:200].decode(errors="replace")}


class SecretError(RuntimeError):
    pass


def _keyring_get(name: str) -> Optional[str]:
    try:
        import keyring  # optional; Windows Credential Manager / macOS Keychain / Secret Service
    except ImportError:
        return None
    try:
        return keyring.get_password(KEYRING_SERVICE, name)
    except Exception:
        return None


class Infisical:
    """Tiny Infisical client: universal-auth login, read and update one secret."""

    def __init__(self, project_id: str, client_id: str, client_secret: str,
                 env: str = "dev", path: str = "/", domain: str = "https://us.infisical.com",
                 http: Http = urllib_http):
        self.project_id, self.env, self.path = project_id, env, path
        self.domain = domain.rstrip("/")
        self._client_id, self._client_secret = client_id, client_secret
        self._token: Optional[str] = None
        self.http = http

    @classmethod
    def from_env(cls, http: Http = urllib_http) -> Optional["Infisical"]:
        """Build a client from INFISICAL_* settings, or None if not configured."""
        project = os.environ.get("INFISICAL_PROJECT_ID")
        cid = os.environ.get("INFISICAL_CLIENT_ID") or _keyring_get("client_id")
        secret = os.environ.get("INFISICAL_CLIENT_SECRET") or _keyring_get("client_secret")
        if not (project and cid and secret):
            return None
        return cls(project, cid, secret,
                   env=os.environ.get("INFISICAL_ENV", "dev"),
                   path=os.environ.get("INFISICAL_PATH", "/"),
                   domain=os.environ.get("INFISICAL_DOMAIN", "https://us.infisical.com"),
                   http=http)

    def _auth(self) -> dict:
        if self._token is None:
            status, body = self.http("POST", f"{self.domain}/api/v1/auth/universal-auth/login", {},
                                     {"clientId": self._client_id, "clientSecret": self._client_secret})
            if status != 200 or "accessToken" not in body:
                raise SecretError(f"Infisical login failed ({status}): {body.get('message', '')}")
            self._token = body["accessToken"]
        return {"Authorization": f"Bearer {self._token}"}

    def get(self, name: str) -> Optional[str]:
        q = urllib.parse.urlencode({"projectId": self.project_id, "environment": self.env,
                                    "secretPath": self.path})
        status, body = self.http("GET", f"{self.domain}/api/v4/secrets/{urllib.parse.quote(name)}?{q}",
                                 self._auth(), None)
        if status == 404:
            return None
        if status != 200:
            raise SecretError(f"Infisical read of {name} failed ({status}): {body.get('message', '')}")
        return body["secret"]["secretValue"]

    def all(self) -> dict:
        """Every secret in the configured environment and folder, as {name: value}."""
        q = urllib.parse.urlencode({"projectId": self.project_id, "environment": self.env,
                                    "secretPath": self.path})
        status, body = self.http("GET", f"{self.domain}/api/v4/secrets?{q}", self._auth(), None)
        if status != 200:
            raise SecretError(f"Infisical list failed ({status}): {body.get('message', '')}")
        return {s["secretKey"]: s["secretValue"] for s in body.get("secrets", [])}

    def set(self, name: str, value: str, comment: str = "") -> None:
        """Update an existing secret, or create it if it does not exist yet."""
        payload = {"projectId": self.project_id, "environment": self.env,
                   "secretPath": self.path, "secretValue": value}
        if comment:
            payload["secretComment"] = comment
        url = f"{self.domain}/api/v4/secrets/{urllib.parse.quote(name)}"
        status, body = self.http("PATCH", url, self._auth(), payload)
        if status == 404:
            status, body = self.http("POST", url, self._auth(), payload)
        if status not in (200, 201):
            raise SecretError(f"Infisical write of {name} failed ({status}): {body.get('message', '')}")


def read_env_file(path: Path) -> dict:
    out = {}
    if not path.is_file():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        out[k.strip()] = v
    return out


def env_file() -> Path:
    """LAB_ENV_FILE, else harness/.env, else ai-lab/.env (the one docker compose reads)."""
    if os.environ.get("LAB_ENV_FILE"):
        return Path(os.environ["LAB_ENV_FILE"])
    for p in (HERE / ".env", HERE.parent / ".env"):
        if p.is_file():
            return p
    return HERE.parent / ".env"


def get_secret(name: str, required: bool = True, infisical: Optional[Infisical] = None) -> Optional[str]:
    """Return the secret called `name` from env, Infisical, or .env (in that order)."""
    if os.environ.get(name):
        return os.environ[name]
    client = infisical if infisical is not None else Infisical.from_env()
    if client is not None:
        value = client.get(name)
        if value:
            return value
    value = read_env_file(env_file()).get(name)
    if value:
        return value
    if required:
        raise SecretError(
            f"{name} not found. Add it to Infisical (project ai-lab), run under "
            f"`infisical run --`, or put it in {env_file()} for local use.")
    return None


def where(name: str) -> str:
    """Say where `name` would come from, without revealing it."""
    if os.environ.get(name):
        return "environment"
    client = Infisical.from_env()
    if client is not None:
        try:
            if client.get(name):
                return "infisical"
        except SecretError as e:
            return f"infisical error: {e}"
    if read_env_file(env_file()).get(name):
        return f".env ({env_file()})"
    return "missing"


def run(cmd: list) -> int:
    """Run `cmd` with .env values, then Infisical secrets, added to its environment.

    Existing environment variables win. Nothing is written to disk.
    """
    import subprocess
    env = dict(read_env_file(env_file()))
    client = Infisical.from_env()
    if client is not None:
        env.update(client.all())
    env.update(os.environ)
    if not cmd:
        print("usage: python labsecrets.py run -- <command> [args...]")
        return 2
    return subprocess.call(cmd, env=env)


def _main(argv: list) -> int:
    if argv[:1] == ["run"]:
        rest = argv[1:]
        return run(rest[1:] if rest[:1] == ["--"] else rest)
    if argv[:1] == ["store-identity"]:
        import getpass
        try:
            import keyring
        except ImportError:
            print("pip install keyring first (it uses Windows Credential Manager on Windows).")
            return 1
        keyring.set_password(KEYRING_SERVICE, "client_id", input("Infisical machine identity client ID: ").strip())
        keyring.set_password(KEYRING_SERVICE, "client_secret", getpass.getpass("Client secret (hidden): ").strip())
        print(f"Saved in the OS keychain under service '{KEYRING_SERVICE}'.")
        return 0
    names = argv or ["OPENROUTER_API_KEY", "OPENROUTER_MANAGEMENT_KEY"]
    for n in names:
        print(f"{n}: {where(n)}")
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
