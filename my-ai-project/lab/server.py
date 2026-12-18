"""Local web UI: a small JSON API plus one HTML page (static/index.html).

    python -m lab serve                 # http://127.0.0.1:8765 on this laptop

Why a web page and not a desktop window? The same page works in your laptop
browser and, through Tailscale, on your phone. No build step: the page is
plain HTML and JavaScript you can read top to bottom.

API (all JSON):
    GET    /api/state                      models, budget, session list
    POST   /api/sessions                   {alias}           -> new session
    GET    /api/sessions/{id}                                -> full session
    PATCH  /api/sessions/{id}              {title?, alias?, tools?, routing?}
    DELETE /api/sessions/{id}
    POST   /api/sessions/{id}/pin          {fact}
    DELETE /api/sessions/{id}/pin/{n}
    POST   /api/sessions/{id}/compact
    POST   /api/sessions/{id}/chat         {text, alias}     -> stream of JSON lines
    GET    /api/routing/stats                                -> per-mode comparison

The chat reply streams as newline-delimited JSON (one engine event per line),
which a browser reads with fetch() and a stream reader.
"""
from __future__ import annotations

import hmac
import json
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse

from .budget import OpenRouterKey
from .engine import Engine
from .routing import MODES
from .tools import LEVELS

STATIC = Path(__file__).parent / "static"


def create_app(engine: Engine, settings) -> FastAPI:
    app = FastAPI(title="AI lab", docs_url="/api/docs")
    key = (OpenRouterKey(settings.router_url, settings.api_key)
           if settings.backend == "openrouter" and settings.api_key else None)

    # ---- access control ----------------------------------------------------------
    @app.middleware("http")
    async def require_token(request: Request, call_next):
        """With LAB_UI_TOKEN set, every /api call needs `Authorization: Bearer <token>`.
        The page asks for the token once and keeps it in the browser."""
        if settings.ui_token and request.url.path.startswith("/api/"):
            sent = request.headers.get("authorization", "").removeprefix("Bearer ")
            if not hmac.compare_digest(sent.encode(), settings.ui_token.encode()):
                return JSONResponse({"detail": "token required"}, status_code=401)
        return await call_next(request)

    def load(sid: str):
        try:
            return engine.store.get(sid)
        except KeyError:
            raise HTTPException(404, "no such session")

    # ---- pages and state ------------------------------------------------------------
    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-store"})

    @app.get("/manifest.webmanifest")
    def manifest():
        return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json")

    @app.get("/icon-{size}.png")
    def icon(size: int):
        path = STATIC / f"icon-{size}.png"
        if size not in (192, 256) or not path.exists():
            raise HTTPException(404)
        return FileResponse(path, headers={"Cache-Control": "max-age=86400"})

    @app.get("/api/state")
    def state():
        return {"backend": settings.backend,
                "aliases": engine.router.aliases(),
                "budget": {"month_spent": round(engine.ledger.month_total(), 4),
                           "monthly_budget": engine.ledger.monthly_budget,
                           "key": key.status() if key else None},
                "workspace": str(engine.toolbox.root),
                "search": engine.toolbox.search_provider,
                "search_usage": {"used": engine.toolbox.meter.used(), "limit": engine.toolbox.meter.limit,
                                 "hard_stop": engine.toolbox.meter.hard_stop},
                "routing": {"modes": engine.model_router.modes(),
                            "arch": engine.model_router.arch.status() if engine.model_router.arch else "off",
                            "arch_model": engine.model_router.arch.model if engine.model_router.arch else None},
                "sessions": engine.store.list()}

    # ---- sessions -------------------------------------------------------------------------
    @app.post("/api/sessions")
    def new_session(alias: str = Body(None, embed=True)):
        aliases = engine.router.aliases()
        return engine.session_view(engine.store.new(alias or (aliases[0] if aliases else "lab-cheap")))

    @app.get("/api/sessions/{sid}")
    def get_session(sid: str):
        return engine.session_view(load(sid))

    @app.patch("/api/sessions/{sid}")
    def update_session(sid: str, changes: dict = Body(...)):
        s = load(sid)
        if "title" in changes:
            s.title = str(changes["title"])[:80] or s.title
        if "alias" in changes:
            s.alias = str(changes["alias"])
        if changes.get("tools") in LEVELS:
            s.tools = changes["tools"]
        if changes.get("routing") in MODES:
            s.routing = changes["routing"]
        engine.store.save(s)
        return engine.session_view(s)

    @app.delete("/api/sessions/{sid}")
    def delete_session(sid: str):
        load(sid)
        engine.store.delete(sid)
        return {"ok": True}

    @app.post("/api/sessions/{sid}/pin")
    def pin(sid: str, fact: str = Body(..., embed=True)):
        s = load(sid)
        if fact.strip():
            s.convo.pin(fact.strip())
            engine.store.save(s)
        return engine.session_view(s)

    @app.delete("/api/sessions/{sid}/pin/{n}")
    def unpin(sid: str, n: int):
        s = load(sid)
        if 0 <= n < len(s.convo.pinned):
            s.convo.pinned.pop(n)
            engine.store.save(s)
        return engine.session_view(s)

    @app.post("/api/sessions/{sid}/compact")
    def compact(sid: str):
        s = load(sid)
        try:
            done = engine.compact(s, force=True)
        except Exception as e:
            raise HTTPException(502, f"compaction failed: {e}")
        return {"compacted": done, **engine.session_view(s)}

    @app.get("/api/routing/stats")
    def routing_stats():
        return {"modes": engine.routing_log.stats(), "log": str(engine.routing_log.path)}

    # ---- the chat stream ----------------------------------------------------------------------
    @app.post("/api/sessions/{sid}/chat")
    def chat(sid: str, text: str = Body(..., embed=True), alias: str = Body(None, embed=True)):
        s = load(sid)
        if not text.strip():
            raise HTTPException(400, "empty message")

        def lines():
            for event in engine.run_turn(s, text, alias):
                yield json.dumps(event, ensure_ascii=False) + "\n"
        return StreamingResponse(lines(), media_type="application/x-ndjson",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    return app
