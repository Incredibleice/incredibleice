"""Lab smoke benchmark: research, coding, and a mid-task model switch.

Runs mostly on free models and prints tokens and cost for every step. A
normal run costs $0 to a fraction of a cent; with --frontier a few cents.

Two backends, same task aliases (lab-cheap, lab-code, ...):

  OpenRouter only (default, simplest):
    # key from Infisical, `infisical run`, the environment, or harness/.env
    python bench.py

  Your own LiteLLM router (later):
    export LAB_BACKEND=proxy LAB_ROUTER=http://localhost:4000/v1 LAB_KEY=sk-...
    python bench.py

Add --frontier for one Claude Sonnet 5.5 review step.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict
from pathlib import Path

from openai import OpenAI

from labctx import Conversation, StepLog
from labsecrets import get_secret

HERE = Path(__file__).parent
RUNS = HERE / "runs"


class Lab:
    """Sends requests for task aliases to OpenRouter or to the LiteLLM proxy."""

    def __init__(self, max_cost: float):
        self.backend = os.environ.get("LAB_BACKEND", "openrouter")
        if self.backend == "openrouter":
            self.client = OpenAI(base_url=os.environ.get("LAB_ROUTER", "https://openrouter.ai/api/v1"),
                                 api_key=get_secret("OPENROUTER_API_KEY"))
            models_file = Path(os.environ.get("LAB_MODELS", HERE / "models.openrouter.json"))
            self.models = {k: v for k, v in json.loads(models_file.read_text()).items() if not k.startswith("_")}
        elif self.backend == "proxy":
            self.client = OpenAI(base_url=os.environ.get("LAB_ROUTER", "http://localhost:4000/v1"),
                                 api_key=get_secret("LAB_KEY"))
            self.models = {}
        else:
            raise SystemExit("LAB_BACKEND must be 'openrouter' or 'proxy'")
        self.log: list[StepLog] = []
        self.max_cost = max_cost

    def request(self, alias: str, messages: list, session_id: str) -> dict:
        """Turn a task alias into request arguments for the chosen backend."""
        if self.backend == "proxy":  # the proxy knows the aliases itself
            return {"model": alias, "messages": messages,
                    "extra_headers": {"x-litellm-session-id": session_id}}
        ids = self.models[alias]
        extra = {"session_id": session_id}           # keeps a task on one provider (warm cache)
        if len(ids) > 1:
            extra["models"] = ids                     # OpenRouter tries these in order
        if ids[0].startswith("anthropic/"):
            extra["cache_control"] = {"type": "ephemeral"}   # automatic prompt caching
        return {"model": ids[0], "messages": messages, "extra_body": extra}

    @property
    def spent(self) -> float:
        return sum(s.cost_usd for s in self.log)

    def ask(self, step: str, alias: str, convo: Conversation, max_tokens: int = 2000) -> str:
        """One model call on the shared conversation; the reply is appended."""
        if self.spent >= self.max_cost:
            raise SystemExit(f"Budget guard: ${self.spent:.4f} spent, limit ${self.max_cost}")
        if convo.needs_compaction():
            convo.compact(lambda msgs: self.raw(step + ":compact", "lab-cheap", msgs, convo.session_id))
        started = time.time()
        raw = self.client.chat.completions.with_raw_response.create(
            max_tokens=max_tokens, **self.request(alias, convo.messages(), convo.session_id))
        self.log.append(StepLog.from_response(step, alias, raw, started))
        msg = raw.parse().choices[0].message
        convo.add(msg.model_dump())
        return msg.content or ""

    def raw(self, step: str, alias: str, messages: list, session_id: str) -> str:
        """A one-off call outside the conversation (used for summaries)."""
        started = time.time()
        raw = self.client.chat.completions.with_raw_response.create(
            max_tokens=800, **self.request(alias, messages, session_id + "-aux"))
        self.log.append(StepLog.from_response(step, alias, raw, started))
        return raw.parse().choices[0].message.content or ""


def extract_code(text: str) -> str:
    blocks = re.findall(r"```(?:python)?\n(.*?)```", text, re.S)
    return max(blocks, key=len) if blocks else text


def run_python(code: str) -> tuple[bool, str]:
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "solution.py"
        f.write_text(code)
        p = subprocess.run([sys.executable, "-I", str(f)], capture_output=True, text=True, timeout=30, cwd=d)
        return p.returncode == 0, (p.stdout + p.stderr)[-400:]


# ---------------------------------------------------------------------------
def task_research(lab: Lab) -> bool:
    sources = (HERE / "fixtures" / "provider_notes.md").read_text()
    c = Conversation("You are a careful research assistant. Use only the sources given. "
                     "Cite sources as [S1], [S2] and so on.")
    c.add({"role": "user", "content": sources + "\n\nTask: in a 4-row markdown table compare the "
           "providers on free limits and one caveat each, then recommend which one to use for "
           "long-document reading and why. Cite every claim."})
    answer = lab.ask("research", "lab-research", c)
    ok = "|" in answer and "[S" in answer
    print(f"  research: {'PASS' if ok else 'CHECK'} (table and citations present: {ok})")
    return ok


def task_coding(lab: Lab) -> bool:
    c = Conversation("You are a senior Python engineer. Reply with one python code block only.")
    c.add({"role": "user", "content":
           "Write parse_duration(s: str) -> int that converts strings like '1h30m', '45s', "
           "'2h', '1h2m3s' to seconds and raises ValueError on bad input such as '', '5x', 'h1'. "
           "Below it, add plain assert-based tests for all of those cases and print('ok') at the end. "
           "Standard library only."})
    code = extract_code(lab.ask("coding", "lab-code", c))
    ok, out = run_python(code)
    if not ok:  # one repair turn, same conversation
        c.add({"role": "user", "content": f"The tests failed:\n{out}\nFix it. One code block only."})
        code = extract_code(lab.ask("coding:fix", "lab-code", c))
        ok, out = run_python(code)
    print(f"  coding:   {'PASS' if ok else 'FAIL'} (tests {'passed' if ok else 'failed: ' + out.strip()[-120:]})")
    return ok


def task_switch(lab: Lab, frontier: bool) -> bool:
    """Start on one model, compact, continue on a different one, check recall."""
    c = Conversation("You are a planning assistant for a small software project.",
                     compact_at_tokens=10**9)  # compaction is forced below instead
    c.pin("Project codename: BLUE HERON")
    c.add({"role": "user", "content":
           "We are building a CLI that renames photos by date. Constraints: Python 3.12, no network "
           "access, must run on Windows and Linux, finish 10,000 files in under 60 seconds, and the "
           "deadline is March 3. List the three biggest risks in one line each."})
    lab.ask("switch:1 plan", "lab-code", c, 600)
    c.add({"role": "user", "content": "Decision: we will read EXIF dates with Pillow and fall back to "
           "file modified time. Acknowledge in one sentence."})
    lab.ask("switch:2 decide", "lab-code", c, 200)
    c.keep_recent = 0
    c.compact(lambda msgs: lab.raw("switch:compact", "lab-cheap", msgs, c.session_id))
    c.add({"role": "user", "content":
           "Without asking me anything: what is the codename, the time limit for 10,000 files, the "
           "deadline, and the fallback when EXIF is missing? Answer in four short lines."})
    alias = "lab-research"  # a different alias, so usually a different model
    reply = lab.ask("switch:3 recall", alias, c, 300).lower()
    checks = {"codename": "blue heron" in reply, "60 s": "60" in reply,
              "march 3": "march 3" in reply or "3 march" in reply, "mtime": "modif" in reply or "mtime" in reply}
    ok = all(checks.values())
    print(f"  switch:   {'PASS' if ok else 'FAIL'} (after summary, on a new model: {checks})")
    if frontier:
        c.add({"role": "user", "content": "Review the plan so far in three bullets: what would you change?"})
        lab.ask("switch:4 frontier review", "lab-frontier", c, 500)
    return ok


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--frontier", action="store_true", help="add one paid Claude Sonnet 5.5 step")
    ap.add_argument("--max-cost", type=float, default=0.50, help="stop if a run passes this (USD)")
    ap.add_argument("--only", choices=["research", "coding", "switch"])
    args = ap.parse_args()
    lab = Lab(args.max_cost)
    print(f"Running lab benchmark via {lab.backend}")
    results = {}
    if args.only in (None, "research"):
        results["research"] = task_research(lab)
    if args.only in (None, "coding"):
        results["coding"] = task_coding(lab)
    if args.only in (None, "switch"):
        results["switch"] = task_switch(lab, args.frontier)

    print(f"\n{'step':26} {'alias':14} {'model':34} {'in':>7} {'cached':>7} {'out':>6} {'cost $':>9} {'sec':>6}")
    for s in lab.log:
        print(f"{s.step:26} {s.alias:14} {s.model[:34]:34} {s.prompt_tokens:7} {s.cached_tokens:7} "
              f"{s.completion_tokens:6} {s.cost_usd:9.5f} {s.seconds:6}")
    total_in = sum(s.prompt_tokens for s in lab.log)
    total_out = sum(s.completion_tokens for s in lab.log)
    print(f"{'TOTAL':26} {'':14} {'':34} {total_in:7} {'':7} {total_out:6} {lab.spent:9.5f}")

    RUNS.mkdir(exist_ok=True)
    out = RUNS / time.strftime("bench-%Y%m%d-%H%M%S.json")
    out.write_text(json.dumps({"results": results, "steps": [asdict(s) for s in lab.log]}, indent=2))
    print(f"\nSaved {out.relative_to(HERE)}")
    sys.exit(0 if all(results.values()) else 1)


if __name__ == "__main__":
    main()
