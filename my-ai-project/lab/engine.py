"""The engine: what happens when you press Send.

    run_turn(session, text, alias)
      1. budget check          refuse early if this month is at the limit
      2. route                 manual pick, OpenRouter auto, or a local classifier (routing.py)
      3. add your message      to the portable conversation
      4. compact if needed     old turns -> short summary, by the cheap model
      5. call the model        stream text back as it arrives
      6. tool loop             if the model asked for tools, run them, go to 5
      7. save                  session file, ledger row per call, routing log row per turn

It yields small dict "events" instead of printing, so the web UI and the
terminal UI can show the same turn in their own way:

    {"type": "delta", "text": "..."}          a piece of the reply
    {"type": "tool", "name", "args", "result"}
    {"type": "route", mode, alias, route, reason, router_ms}
    {"type": "compacted", "summary_tokens"}
    {"type": "usage", ...Usage fields}
    {"type": "error", "message"}
    {"type": "done", "session": {...}}

Switching models is just passing a different alias: the conversation is
stored in a provider-neutral format (context.py), so the next model gets the
same history.
"""
from __future__ import annotations

from typing import Any, Iterator

from .backends import Router, Usage
from .budget import BudgetExceeded, Ledger
from .config import PROJECT_DIR
from .context import estimate_tokens
from .routing import AUTO_ALIAS, ModelRouter, RouteConfig, RoutingLog
from .sessions import Session, SessionStore
from .tools import Toolbox

MAX_TOOL_ROUNDS = 8          # stop a model that keeps calling tools forever
SUMMARY_ALIAS = "lab-cheap"  # compaction is boring work: use the cheapest model


class Engine:
    def __init__(self, router: Router, store: SessionStore, ledger: Ledger, toolbox: Toolbox,
                 model_router: ModelRouter | None = None, routing_log: RoutingLog | None = None,
                 max_tokens: int = 4000):
        self.router, self.store, self.ledger, self.toolbox = router, store, ledger, toolbox
        self.model_router = model_router or ModelRouter(RouteConfig.load(PROJECT_DIR / "routes.json"))
        self.routing_log = routing_log or RoutingLog(store.dir.parent)
        self.max_tokens = max_tokens

    # ---- helpers -------------------------------------------------------------
    def _record(self, session: Session, step: str, usage: Usage) -> dict[str, Any]:
        row = {"step": step, **usage.to_dict()}
        session.steps.append(row)
        self.ledger.record(session.id, step, usage.to_dict())
        return row

    def _summarize(self, session: Session):
        """Returns the `summarize(messages) -> str` function Conversation.compact wants."""
        alias = SUMMARY_ALIAS if SUMMARY_ALIAS in self.router.aliases() else session.alias

        def summarize(messages: list[dict]) -> str:
            text = []
            for kind, value in self.router.backend_for(alias).stream(
                    alias, messages, session.convo.session_id + "-aux", None, 1200):
                if kind == "text":
                    text.append(value)
                elif kind == "usage":
                    self._record(session, "compact", value)
            return "".join(text)
        return summarize

    def compact(self, session: Session, force: bool = False) -> bool:
        """Summarize older turns. force=True keeps only the last couple of turns."""
        if force:
            keep = session.convo.keep_recent
            session.convo.keep_recent = 2
        try:
            done = session.convo.compact(self._summarize(session))
        finally:
            if force:
                session.convo.keep_recent = keep
        self.store.save(session)
        return done

    # ---- one turn ---------------------------------------------------------------
    def run_turn(self, session: Session, text: str, alias: str | None = None) -> Iterator[dict[str, Any]]:
        alias = alias or session.alias
        convo = session.convo
        turns_before, shown_before = len(convo.turns), len(session.transcript)
        show = session.transcript.append
        turn_usage: list[dict[str, Any]] = []
        try:
            self.ledger.check()
            decision = self.model_router.decide(session.routing, alias, convo.turns, text)
            if decision.mode == "manual":
                if alias != session.alias and convo.turns:
                    show({"role": "event", "text": f"Switched to {alias}. It gets the same history."})
                session.alias = alias           # remember your manual pick
            else:
                label = "OpenRouter auto" if decision.alias == AUTO_ALIAS else decision.alias
                show({"role": "event", "text": f"Routed to {label}"
                      + (f" ({decision.route})" if decision.route else "")
                      + f" by {decision.mode} in {decision.router_ms:.0f} ms: {decision.reason}"})
                yield {"type": "route", **decision.to_dict()}
            alias = decision.alias
            backend = self.router.backend_for(alias)
            if session.title == "New chat":
                session.title = text.strip().splitlines()[0][:60] or "New chat"
            convo.add({"role": "user", "content": text})
            show({"role": "user", "text": text})

            if convo.needs_compaction():
                convo.compact(self._summarize(session))
                event = {"type": "compacted", "summary_tokens": estimate_tokens([{"c": convo.summary}])}
                show({"role": "event", "text": f"Older turns compacted into a ~{event['summary_tokens']}-token summary."})
                yield event

            tools = self.toolbox.definitions(session.tools, text)
            guidance = self.toolbox.guidance(session.tools) if tools else None
            for round_no in range(MAX_TOOL_ROUNDS):
                reply, calls, used = [], [], None
                messages = convo.messages()
                if guidance:     # right after the first system message, so the cached prefix stays stable
                    messages = messages[:1] + [{"role": "system", "content": guidance}] + messages[1:]
                for kind, value in backend.stream(alias, messages, convo.session_id,
                                                  tools, self.max_tokens):
                    if kind == "text":
                        reply.append(value)
                        yield {"type": "delta", "text": value}
                    elif kind == "tool_call":
                        calls.append(value)
                    elif kind == "usage":
                        used = self._record(session, "chat" if round_no == 0 else "tool-round", value)
                        turn_usage.append(used)
                        yield {"type": "usage", **used}

                message: dict[str, Any] = {"role": "assistant", "content": "".join(reply) or None}
                if calls:
                    message["tool_calls"] = [{"id": c.id, "type": "function",
                                              "function": {"name": c.name, "arguments": c.arguments}}
                                             for c in calls]
                convo.add(message)
                if reply or not calls:
                    show({"role": "assistant", "text": "".join(reply), "usage": used})
                if not calls:
                    break
                for c in calls:
                    result = self.toolbox.run(c.name, c.arguments, session.tools, text)
                    convo.add({"role": "tool", "tool_call_id": c.id, "content": result})
                    show({"role": "tool", "name": c.name, "args": c.arguments, "result": result[:2000]})
                    yield {"type": "tool", "name": c.name, "args": c.arguments, "result": result[:2000]}
            else:
                yield {"type": "error", "message": f"Stopped after {MAX_TOOL_ROUNDS} tool rounds."}
            self._log_route(session, decision, turn_usage)
        except (BudgetExceeded, ValueError) as e:
            del convo.turns[turns_before:]       # nothing half-done is kept
            del session.transcript[shown_before:]
            yield {"type": "error", "message": str(e)}
        except Exception as e:                   # network, provider, rate limit...
            del convo.turns[turns_before:]
            del session.transcript[shown_before:]
            yield {"type": "error", "message": f"{type(e).__name__}: {e}. Nothing was saved; "
                                               "try again or pick another model."}
        self.store.save(session)
        yield {"type": "done", "session": self.session_view(session)}

    def _log_route(self, session: Session, decision, usage: list[dict[str, Any]]) -> None:
        """One row per turn: what was decided, what answered, what it cost."""
        self.routing_log.record({
            "session": session.id, "mode": decision.mode, "route": decision.route,
            "alias": decision.alias, "model": usage[-1]["model"] if usage else "",
            "router_ms": decision.router_ms, "fallback": decision.fallback, "tools": session.tools,
            "calls": len(usage),
            "prompt_tokens": sum(u["prompt_tokens"] for u in usage),
            "completion_tokens": sum(u["completion_tokens"] for u in usage),
            "cost_usd": round(sum(u["cost_usd"] for u in usage), 6),
            "reply_s": round(sum(u["seconds"] for u in usage), 2),
        })

    # ---- what the UIs show --------------------------------------------------------
    def session_view(self, s: Session) -> dict[str, Any]:
        return {**s.summary_row(), "tools": s.tools, "routing": s.routing,
                "pinned": s.convo.pinned, "summary": s.convo.summary,
                "transcript": s.transcript, "steps": s.steps,
                "context_tokens": s.context_tokens(),
                "compact_at_tokens": s.convo.compact_at_tokens}
