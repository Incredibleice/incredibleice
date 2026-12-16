"""Rotate the harness's OpenRouter key and store the new one in Infisical.

Dry run by default: it shows what it would do and changes nothing.

    python rotate_openrouter_key.py            # dry run
    python rotate_openrouter_key.py --apply    # rotate for real

What --apply does:
  1. Creates a new key "AI lab harness <date>" with the same budget
     ($100 credit limit, monthly reset) and an expiry (default 120 days).
  2. Checks the new key works with GET /api/v1/key (free, no model call).
  3. Saves it in Infisical as OPENROUTER_API_KEY, and its hash as
     OPENROUTER_API_KEY_HASH, so the next rotation knows which key is current.
  4. Disables the old key (or deletes it with --delete-old). If any step
     before this fails, the old key is left untouched.

Needs, from Infisical or the environment:
  OPENROUTER_MANAGEMENT_KEY  a management key (openrouter.ai/settings/management-keys).
                             It can only manage keys, not call models.
  INFISICAL_*                see labsecrets.py. Rotation needs write access.

Budget note: OpenRouter limits are per key, and a new key starts the month
at $0 used. Rotate on the 1st of the month (the scheduled task does) so the
$100 monthly cap still means $100 a month. Off-schedule rotations warn.

The key value is never printed.
"""
from __future__ import annotations

import argparse
import datetime as dt
import sys
from typing import Optional

from labsecrets import Http, Infisical, SecretError, get_secret, urllib_http

API = "https://openrouter.ai/api/v1"
KEY_NAME = "AI lab harness"


class OpenRouterKeys:
    def __init__(self, management_key: str, http: Http = urllib_http, api: str = API):
        self.h = {"Authorization": f"Bearer {management_key}"}
        self.http, self.api = http, api

    def _call(self, method: str, path: str, body: Optional[dict] = None, headers: Optional[dict] = None) -> dict:
        status, data = self.http(method, f"{self.api}{path}", headers or self.h, body)
        if status not in (200, 201):
            msg = data.get("error", data)
            msg = msg.get("message", msg) if isinstance(msg, dict) else msg
            raise RuntimeError(f"OpenRouter {method} {path} failed ({status}): {msg}")
        return data

    def list(self) -> list:
        out, offset = [], 0
        while True:
            page = self._call("GET", f"/keys?offset={offset}").get("data", [])
            out += page
            if len(page) < 100:
                return out
            offset += len(page)

    def get(self, key_hash: str) -> dict:
        return self._call("GET", f"/keys/{key_hash}")["data"]

    def create(self, name: str, limit: float, limit_reset: str, expires_at: Optional[str]) -> "tuple[str, dict]":
        body = {"name": name, "limit": limit, "limit_reset": limit_reset, "include_byok_in_limit": False}
        if expires_at:
            body["expires_at"] = expires_at
        data = self._call("POST", "/keys", body)
        return data["key"], data["data"]

    def disable(self, key_hash: str) -> None:
        self._call("PATCH", f"/keys/{key_hash}", {"disabled": True})

    def delete(self, key_hash: str) -> None:
        self._call("DELETE", f"/keys/{key_hash}")

    def check(self, api_key: str) -> dict:
        """GET /key with the key itself: proves it works without spending anything."""
        return self._call("GET", "/key", headers={"Authorization": f"Bearer {api_key}"}).get("data", {})


def find_current(keys: OpenRouterKeys, vault: Optional[Infisical], name: str) -> Optional[dict]:
    """The key being replaced: by stored hash, else the one active key named `name`."""
    stored = vault.get("OPENROUTER_API_KEY_HASH") if vault else None
    if stored:
        try:
            return keys.get(stored)
        except RuntimeError:
            pass
    matches = [k for k in keys.list() if not k.get("disabled")
               and (k.get("name") == name or k.get("name", "").startswith(name + " "))]
    if len(matches) > 1:
        raise SystemExit(f"{len(matches)} active keys are named like '{name}'. Pass --old-hash to pick one.")
    return matches[0] if matches else None


def rotate(keys: OpenRouterKeys, vault: Optional[Infisical], *, apply: bool, name: str = KEY_NAME,
           limit: Optional[float] = None, limit_reset: Optional[str] = None, expires_days: int = 120,
           old_hash: Optional[str] = None, delete_old: bool = False, today: Optional[dt.date] = None,
           say=print) -> Optional[str]:
    today = today or dt.datetime.now(dt.timezone.utc).date()
    old = keys.get(old_hash) if old_hash else find_current(keys, vault, name)
    limit = limit if limit is not None else (old or {}).get("limit") or 100.0
    limit_reset = limit_reset or (old or {}).get("limit_reset") or "monthly"
    expires_at = None
    if expires_days > 0:
        expires_at = (dt.datetime.combine(today, dt.time(23, 59, 59), dt.timezone.utc)
                      + dt.timedelta(days=expires_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    new_name = f"{name} {today.isoformat()}"

    say(f"Old key: {old['name']} ({old.get('label', '?')}, hash {old['hash'][:8]}...)" if old
        else "Old key: none found (first rotation creates the key only)")
    say(f"New key: {new_name}, limit ${limit:g} reset {limit_reset}, expires {expires_at or 'never'}")
    say(f"Then: save to Infisical, {'delete' if delete_old else 'disable'} the old key")
    if limit_reset == "monthly" and today.day != 1:
        say("Warning: not the 1st of the month. The new key starts at $0 used, so this month's "
            "cap is effectively reset.")
    if not apply:
        say("Dry run: nothing changed. Re-run with --apply.")
        return None
    if vault is None:
        raise SystemExit("Infisical is not configured (INFISICAL_PROJECT_ID / machine identity), "
                         "so the new key would have nowhere safe to go. Nothing changed.")

    secret, meta = keys.create(new_name, limit, limit_reset, expires_at)
    try:
        keys.check(secret)
        vault.set("OPENROUTER_API_KEY", secret, comment=f"{new_name} (rotated {today})")
        vault.set("OPENROUTER_API_KEY_HASH", meta["hash"], comment="hash of the current harness key")
    except Exception:
        # Do not leave an orphan key around if it could not be stored.
        try:
            keys.delete(meta["hash"])
        except Exception:
            say(f"Also could not delete the new key {meta['hash'][:8]}...; remove it on openrouter.ai/keys.")
        raise
    say(f"Created {new_name} and stored it in Infisical.")
    if old:
        (keys.delete if delete_old else keys.disable)(old["hash"])
        say(f"{'Deleted' if delete_old else 'Disabled'} old key {old['name']}.")
    return meta["hash"]


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--apply", action="store_true", help="actually rotate (default is a dry run)")
    p.add_argument("--name", default=KEY_NAME)
    p.add_argument("--limit", type=float, help="credit limit in USD (default: copy the old key, else 100)")
    p.add_argument("--limit-reset", choices=["daily", "weekly", "monthly"], help="default: copy the old key")
    p.add_argument("--expires-days", type=int, default=120, help="0 for no expiry")
    p.add_argument("--old-hash", help="hash of the key to replace, if it can't be found by name")
    p.add_argument("--delete-old", action="store_true", help="delete instead of disable the old key")
    a = p.parse_args(argv)
    try:
        vault = Infisical.from_env()
        keys = OpenRouterKeys(get_secret("OPENROUTER_MANAGEMENT_KEY", infisical=vault))
        rotate(keys, vault, apply=a.apply, name=a.name, limit=a.limit, limit_reset=a.limit_reset,
               expires_days=a.expires_days, old_hash=a.old_hash, delete_old=a.delete_old)
    except (SecretError, RuntimeError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
