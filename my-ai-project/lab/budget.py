"""Budget: know what you spend, and stop before you overspend.

Two layers:

1. The hard cap lives at OpenRouter: give your API key a $100 limit with a
   monthly reset. Nothing in this code can spend past it, even with a bug.
2. The ledger (this file) records every call the harness makes in
   LAB_HOME/ledger.jsonl, one JSON line each. It powers the cost numbers in
   the UI and refuses new turns once this month's total reaches
   LAB_MONTHLY_BUDGET, so you hit a friendly message before the hard wall.
"""
from __future__ import annotations

import json
import time
import urllib.request
from pathlib import Path
from typing import Any


class BudgetExceeded(RuntimeError):
    pass


class Ledger:
    def __init__(self, home: Path, monthly_budget: float):
        self.path = Path(home) / "ledger.jsonl"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.monthly_budget = monthly_budget

    def record(self, session_id: str, step: str, usage: dict[str, Any]) -> None:
        row = {"ts": time.time(), "month": time.strftime("%Y-%m"), "session": session_id,
               "step": step, **usage}
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")

    def month_total(self, month: str | None = None) -> float:
        month = month or time.strftime("%Y-%m")
        if not self.path.exists():
            return 0.0
        total = 0.0
        for line in self.path.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("month") == month:
                total += float(row.get("cost_usd") or 0)
        return total

    def check(self) -> None:
        spent = self.month_total()
        if spent >= self.monthly_budget:
            raise BudgetExceeded(f"This month's spend is ${spent:.2f}, at the ${self.monthly_budget:.0f} "
                                 "limit (LAB_MONTHLY_BUDGET). Raise it for a special build, or wait for next month.")


class OpenRouterKey:
    """Reads the key's own limit and usage from OpenRouter (GET /api/v1/key).

    Cached for a minute so the UI can show it on every refresh for free.
    """

    def __init__(self, base_url: str, api_key: str):
        self.url = base_url.rstrip("/") + "/key"
        self.api_key = api_key
        self._cache: tuple[float, dict[str, Any] | None] = (0.0, None)

    def status(self) -> dict[str, Any] | None:
        fetched, data = self._cache
        if time.time() - fetched < 60:
            return data
        try:
            req = urllib.request.Request(self.url, headers={"Authorization": f"Bearer {self.api_key}"})
            with urllib.request.urlopen(req, timeout=5) as r:
                d = json.load(r).get("data", {})
            data = {"limit": d.get("limit"), "remaining": d.get("limit_remaining"),
                    "usage": d.get("usage"), "usage_monthly": d.get("usage_monthly"),
                    "free_tier": d.get("is_free_tier")}
        except Exception:
            data = None
        self._cache = (time.time(), data)
        return data
