"""Settings, read once from environment variables.

Everything that differs between your laptop, a cloud VM and a test run is an
environment variable, so the code never changes and secrets never touch the
repo (labsecrets.py injects them from Infisical: python labsecrets.py run -- python -m lab serve).
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
# Arch-Router-1.5B, 4-bit (about 1 GB), pulled by Ollama straight from Hugging Face.
ARCH_ROUTER_MODEL = "hf.co/katanemo/Arch-Router-1.5B.gguf:Q4_K_M"


@dataclass
class Settings:
    backend: str            # openrouter | proxy | mock
    router_url: str         # base URL of the OpenAI-compatible endpoint
    api_key: str | None
    models_file: Path       # alias -> model ids (OpenRouter mode)
    home: Path              # where sessions and the ledger live (outside the repo)
    workspace: Path         # the only folder tools may touch (Desktop/harness by default)
    ollama_url: str | None  # set to enable local/<model> aliases (experiments only)
    monthly_budget: float   # local guard; the real cap is the OpenRouter key limit
    ui_token: str | None    # required when the web UI listens beyond localhost
    routes_file: Path       # routes.json: routes -> aliases, OpenRouter auto allow-list
    classifier_url: str     # Ollama endpoint for the local Arch-Router classifier
    classifier_model: str   # the Ollama model name of the classifier
    tavily_key: str | None  # web search (free 1,000/month at tavily.com)
    brave_key: str | None   # web search alternative
    search_monthly_limit: int  # plan credits a month (shown in the UI)
    search_hard_stop: bool     # stop at the plan credits instead of using pay-as-you-go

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
            workspace=Path(os.environ.get("LAB_WORKSPACE") or desktop_dir() / "harness").expanduser(),
            ollama_url=os.environ.get("LAB_OLLAMA_URL") or None,
            monthly_budget=float(os.environ.get("LAB_MONTHLY_BUDGET", "100")),
            ui_token=os.environ.get("LAB_UI_TOKEN") or None,
            routes_file=Path(os.environ.get("LAB_ROUTES", PROJECT_DIR / "routes.json")),
            classifier_url=os.environ.get("LAB_CLASSIFIER_URL", "http://localhost:11434/v1"),
            classifier_model=os.environ.get("LAB_CLASSIFIER_MODEL", ARCH_ROUTER_MODEL),
            tavily_key=os.environ.get("TAVILY_API_KEY") or None,
            brave_key=os.environ.get("BRAVE_API_KEY") or None,
            search_monthly_limit=int(os.environ.get("LAB_SEARCH_MONTHLY_LIMIT", "1500")),
            search_hard_stop=os.environ.get("LAB_SEARCH_HARD_STOP", "") in ("1", "true", "yes"),
        )


def desktop_dir() -> Path:
    """Your real Desktop folder. On Windows it is often moved into OneDrive,
    so ask Windows (the registry) instead of guessing ~/Desktop."""
    try:
        import winreg  # Windows only
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                             r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders")
        value, _ = winreg.QueryValueEx(key, "Desktop")
        return Path(os.path.expandvars(value))
    except (ImportError, OSError):
        pass
    for candidate in (Path.home() / "OneDrive" / "Desktop", Path.home() / "Desktop"):
        if candidate.is_dir():
            return candidate
    return Path.home() / "Desktop"


def load_aliases(path: Path) -> dict[str, list[str]]:
    """Read models.openrouter.json, skipping comment keys that start with '_'."""
    data = json.loads(Path(path).read_text())
    return {k: v for k, v in data.items() if not k.startswith("_")}
