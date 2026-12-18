"""Terminal chat on the same engine as the web UI.

Commands inside the chat:
    /model NAME     switch model (context is kept)    /models   list them
    /pin TEXT       pin a fact that survives compaction
    /compact        summarize older turns now
    /tools LEVEL    auto (model decides, default) | off | research (web + read files) | sandbox (also write + run code)
    /route MODE     manual | openrouter | rules | arch   (who picks the model)
    /stats          compare routing modes
    /cost           spend for this session and this month
    /quit
"""
from __future__ import annotations

from .engine import Engine
from .tools import LEVELS


def run_chat(engine: Engine, alias: str | None, session_id: str | None) -> None:
    aliases = engine.router.aliases()
    s = engine.store.get(session_id) if session_id else engine.store.new(alias or aliases[0])
    if alias:
        s.alias = alias
    print(f"Session {s.id} on {s.alias}. /help for commands, /quit to leave.")
    while True:
        try:
            text = input(f"\n[{s.alias}] you> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not text:
            continue
        if text.startswith("/"):
            cmd, _, arg = text[1:].partition(" ")
            if cmd in ("quit", "exit", "q"):
                break
            elif cmd == "help":
                print(__doc__)
            elif cmd == "models":
                print("\n".join(engine.router.aliases()))
            elif cmd == "model" and arg:
                s.alias = arg.strip()
                print(f"Next replies come from {s.alias}; it gets the same history.")
            elif cmd == "pin" and arg:
                s.convo.pin(arg)
                engine.store.save(s)
                print("Pinned.")
            elif cmd == "compact":
                print("Compacted." if engine.compact(s, force=True) else "Nothing to compact yet.")
            elif cmd == "tools":
                if arg.strip() in LEVELS:
                    s.tools = arg.strip()
                    engine.store.save(s)
                print(f"Tools: {s.tools} (workspace: {engine.toolbox.root}; levels: {', '.join(LEVELS)})")
            elif cmd == "route":
                if arg.strip() in engine.model_router.modes():
                    s.routing = arg.strip()
                    engine.store.save(s)
                print(f"Routing: {s.routing} (available: {', '.join(engine.model_router.modes())})")
            elif cmd == "stats":
                for row in engine.routing_log.stats():
                    print(f"{row['mode']:10} {row['turns']:4} turns  avg ${row['avg_cost_usd']:.5f}  "
                          f"router {row['avg_router_ms']:.0f} ms  reply {row['avg_reply_s']:.1f}s  {row['models']}")
            elif cmd == "cost":
                print(f"Session ${s.cost_usd:.4f}   this month ${engine.ledger.month_total():.4f} "
                      f"of ${engine.ledger.monthly_budget:.0f}   context ~{s.context_tokens()} tokens")
            else:
                print("Unknown command. /help")
            continue

        print(f"{s.alias}> ", end="", flush=True)
        for e in engine.run_turn(s, text):
            if e["type"] == "delta":
                print(e["text"], end="", flush=True)
            elif e["type"] == "tool":
                print(f"\n  [tool {e['name']}({e['args']})]", flush=True)
            elif e["type"] == "route":
                print(f"[{e['mode']} -> {e['alias']} {e['route']} {e['router_ms']:.0f} ms] ", end="", flush=True)
            elif e["type"] == "compacted":
                print("\n  [older turns compacted into a summary]")
            elif e["type"] == "usage":
                print(f"\n  ({e['model']}: {e['prompt_tokens']} in, {e['cached_tokens']} cached, "
                      f"{e['completion_tokens']} out, ${e['cost_usd']:.5f})", end="")
            elif e["type"] == "error":
                print(f"\n  ERROR: {e['message']}")
        print()
