"""The engine: what happens when you press Send.

    run_turn(session, text, alias)
      1. budget check          refuse early if this month is at the limit
      2. add your message      to the portable conversation
      3. compact if needed     old turns -> short summary, by the cheap model
      4. call the model        stream text back as it arrives
      5. tool loop             if the model asked for tools, run them, go to 4
      6. save                  session file + ledger row per model call

It yields small dict "events" instead of printing, so the web UI and the
terminal UI can show the same turn in their own way:

    {"type": "delta", "text": "..."}          a piece of the reply
    {"type": "tool", "name", "args", "result"}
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
from .context import estimate_tokens
from .sessions import Session, SessionStore
from .tools import Toolbox

MAX_TOOL_ROUNDS = 8          # stop a model that keeps calling tools forever
SUMMARY_ALIAS = "lab-cheap"  # compaction is boring work: use the cheapest model


class Engine:
    def __init__(self, router: Router, store: SessionStore, ledger: Ledger, toolbox: Toolbox,
                 max_tokens: int = 4000):
        self.router, self.store, self.ledger, self.toolbox = router, store, ledger, toolbox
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
        try:
            self.ledger.check()
            backend = self.router.backend_for(alias)
            if alias != session.alias and convo.turns:
                show({"role": "event", "text": f"Switched to {alias}. It gets the same history."})
            session.alias = alias
            if session.title == "New chat":
                session.title = text.strip().splitlines()[0][:60] or "New chat"
            convo.add({"role": "user", "content": text})
            show({"role": "user", "text": text})

            if convo.needs_compaction():
                convo.compact(self._summarize(session))
                event = {"type": "compacted", "summary_tokens": estimate_tokens([{"c": convo.summary}])}
                show({"role": "event", "text": f"Older turns compacted into a ~{event['summary_tokens']}-token summary."})
                yield event

            tools = self.toolbox.definitions() if session.tools_enabled else None
            for round_no in range(MAX_TOOL_ROUNDS):
                reply, calls, used = [], [], None
                for kind, value in backend.stream(alias, convo.messages(), convo.session_id,
                                                  tools, self.max_tokens):
                    if kind == "text":
                        reply.append(value)
                        yield {"type": "delta", "text": value}
                    elif kind == "tool_call":
                        calls.append(value)
                    elif kind == "usage":
                        used = self._record(session, "chat" if round_no == 0 else "tool-round", value)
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
                    result = self.toolbox.run(c.name, c.arguments)
                    convo.add({"role": "tool", "tool_call_id": c.id, "content": result})
                    show({"role": "tool", "name": c.name, "args": c.arguments, "result": result[:2000]})
                    yield {"type": "tool", "name": c.name, "args": c.arguments, "result": result[:2000]}
            else:
                yield {"type": "error", "message": f"Stopped after {MAX_TOOL_ROUNDS} tool rounds."}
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

    # ---- what the UIs show --------------------------------------------------------
    def session_view(self, s: Session) -> dict[str, Any]:
        return {**s.summary_row(), "tools_enabled": s.tools_enabled,
                "pinned": s.convo.pinned, "summary": s.convo.summary,
                "transcript": s.transcript, "steps": s.steps,
                "context_tokens": s.context_tokens(),
                "compact_at_tokens": s.convo.compact_at_tokens}
