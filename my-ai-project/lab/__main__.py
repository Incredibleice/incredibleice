"""Entry point:  python -m lab serve | chat

    python -m lab serve [--host 127.0.0.1] [--port 8765]
    python -m lab chat  [--alias lab-code] [--session ID]
"""
from __future__ import annotations

import argparse
import sys

from .backends import Router
from .budget import Ledger
from .config import Settings
from .engine import Engine
from .routing import ArchRouter, ModelRouter, RouteConfig, RoutingLog
from .sessions import SessionStore
from .tools import SearchMeter, Toolbox


def build_engine(settings: Settings) -> Engine:
    """Wire the pieces together. Each part only knows about the parts it is given."""
    model_router = ModelRouter(RouteConfig.load(settings.routes_file),
                               arch=ArchRouter(settings.classifier_url, settings.classifier_model),
                               openrouter_auto=settings.backend in ("openrouter", "mock"))
    return Engine(router=Router.from_settings(settings),
                  model_router=model_router,
                  routing_log=RoutingLog(settings.home),
                  store=SessionStore(settings.home),
                  ledger=Ledger(settings.home, settings.monthly_budget),
                  toolbox=Toolbox(settings.workspace,
                                  {"tavily": settings.tavily_key, "brave": settings.brave_key},
                                  SearchMeter(settings.home / "search_usage.json", settings.search_monthly_limit,
                                              settings.search_hard_stop)))


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m lab", description="AI lab harness")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sv = sub.add_parser("serve", help="start the web UI")
    sv.add_argument("--host", default="127.0.0.1",
                    help="127.0.0.1 = this computer only (default). Use 'tailscale serve' for your phone.")
    sv.add_argument("--port", type=int, default=8765)
    ch = sub.add_parser("chat", help="chat in the terminal")
    ch.add_argument("--alias")
    ch.add_argument("--session", help="resume a session id")
    args = ap.parse_args(argv)

    settings = Settings.from_env()
    engine = build_engine(settings)

    if args.cmd == "serve":
        if args.host not in ("127.0.0.1", "localhost", "::1") and not settings.ui_token:
            sys.exit("Refusing to listen on the network without LAB_UI_TOKEN. "
                     "Set one, or keep 127.0.0.1 and use 'tailscale serve 8765'.")
        import uvicorn
        from .server import create_app
        print(f"AI lab ({settings.backend}) on http://{args.host}:{args.port}")
        print(f"  sessions:  {settings.home}\n  workspace: {engine.toolbox.root}"
              f"\n  web search: {engine.toolbox.search_provider or 'off (set TAVILY_API_KEY)'}")
        uvicorn.run(create_app(engine, settings), host=args.host, port=args.port, log_level="warning")
    else:
        from .cli import run_chat
        run_chat(engine, args.alias, args.session)


if __name__ == "__main__":
    main()
