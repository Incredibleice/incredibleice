"""Settings, read once from environment variables.

Everything that differs between your laptop, a cloud VM and a test run is an
environment variable, so the code never changes and secrets never touch the
repo (Bitwarden injects them: bws run -- python -m lab serve).
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent


@dataclass
class Settings:
    backend: str            # openrouter | proxy | mock
    router_url: str         # base URL of the OpenAI-compatible endpoint
    api_key: str | None
    models_file: Path       # alias -> model ids (OpenRouter mode)
    home: Path              # where sessions and the ledger live (outside the repo)
    workspace: Path         # the only folder tools may read
    ollama_url: str | None  # set to enable local/<model> aliases (experiments only)
    monthly_budget: float   # local guard; the real cap is the OpenRouter key limit
    ui_token: str | None    # required when the web UI listens beyond localhost

    @classmethod
    def from_env(cls) -> "Settings":
        backend = os.environ.get("LAB_BACKEND", "openrouter")
        default_url = {"openrouter": "https://openrouter.ai/api/v1",
                       "proxy": "http://localhost:4000/v1"}.get(backend, "")
        key = os.environ.get("OPENROUTER_API_KEY") if backend == "openrouter" else os.environ.get("LAB_KEY")
        home = Path(os.environ.get("LAB_HOME", Path.home() / ".ailab")).expanduser()
        return cls(
            backend=backend,
            router_url=os.environ.get("LAB_ROUTER", default_url),
            api_key=key,
            models_file=Path(os.environ.get("LAB_MODELS", PROJECT_DIR / "models.openrouter.json")),
            home=home,
            workspace=Path(os.environ.get("LAB_WORKSPACE", home / "workspace")).expanduser(),
            ollama_url=os.environ.get("LAB_OLLAMA_URL") or None,
            monthly_budget=float(os.environ.get("LAB_MONTHLY_BUDGET", "100")),
            ui_token=os.environ.get("LAB_UI_TOKEN") or None,
        )


def load_aliases(path: Path) -> dict[str, list[str]]:
    """Read models.openrouter.json, skipping comment keys that start with '_'."""
    data = json.loads(Path(path).read_text())
    return {k: v for k, v in data.items() if not k.startswith("_")}
