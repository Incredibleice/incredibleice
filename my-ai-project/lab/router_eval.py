"""Score the local routers against prompts you've labelled yourself.

    python -m lab.router_eval                 # uses router_eval.json in the project folder

Each line of the test set is a prompt plus the route YOU would want. The
script asks the rules and Arch-Router for their route, then prints accuracy
and average time for each. This is how you improve a router: add prompts
from your real chats, see which ones it gets wrong, then fix the route
descriptions in routes.json (or the rules) and run it again.
"""
from __future__ import annotations

import json
import time

from .config import PROJECT_DIR, Settings
from .routing import ArchRouter, RouteConfig, classify_rules


def main() -> None:
    s = Settings.from_env()
    cfg = RouteConfig.load(s.routes_file)
    cases = json.loads((PROJECT_DIR / "router_eval.json").read_text(encoding="utf-8"))["cases"]
    arch = ArchRouter(s.classifier_url, s.classifier_model)
    use_arch = arch.status() == "ready"
    if not use_arch:
        print(f"Arch-Router: {arch.status()} (start Ollama / pull {s.classifier_model}); scoring rules only.\n")

    score = {"rules": [0, 0.0], "arch": [0, 0.0]}
    print(f"{'want':16} {'rules':16} {'arch':16} {'arch s':>6}  prompt")
    for c in cases:
        t = time.perf_counter()
        r = classify_rules(c["prompt"])[0]
        score["rules"][1] += time.perf_counter() - t
        score["rules"][0] += r == c["route"]
        a, secs = "-", 0.0
        if use_arch:
            t = time.perf_counter()
            try:
                a = arch.classify(cfg, [], c["prompt"])[0]
            except Exception as e:
                a = f"error:{type(e).__name__}"
            secs = time.perf_counter() - t
            score["arch"][1] += secs
            score["arch"][0] += a == c["route"]
        mark = lambda got: got + (" " if got == c["route"] else "*")
        print(f"{c['route']:16} {mark(r):16} {mark(a):16} {secs:6.2f}  {c['prompt'][:60]}")

    n = len(cases)
    print("\n* = disagrees with your label")
    for name in ("rules", "arch") if use_arch else ("rules",):
        right, secs = score[name]
        print(f"{name:6} {right}/{n} correct ({100 * right / n:.0f}%), {1000 * secs / n:.1f} ms per prompt")


if __name__ == "__main__":
    main()
