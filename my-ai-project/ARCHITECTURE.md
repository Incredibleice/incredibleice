# How the harness works

A "harness" is the program between you and the models. Models are
stateless: each request must carry everything the model should know. So the
harness's real job is deciding **what to send, to which model, and what to
do with the answer**. Everything below is a consequence of that.

```
 browser / phone          terminal
   index.html              cli.py
       \                    /
        server.py (JSON API, streaming)
                 |
             engine.py  ---- tools.py (read-only workspace)
            /    |     \
 sessions.py  budget.py  backends.py ---> OpenRouter | LiteLLM proxy | Ollama | mock
      |
  context.py (the portable conversation)
```

Each file has one idea and a docstring at the top explaining it. Suggested
reading order: `context.py`, `backends.py`, `engine.py`, `server.py`, then `index.html`.

## 1. The conversation belongs to the harness (`context.py`)

If you let a provider keep your chat history, switching models means losing
it. So we store every turn ourselves in plain OpenAI chat format and drop
provider-only fields (like a model's private reasoning). Any model can then
read the history.

The request is laid out stable-first:

```
[system: instructions + pinned facts]   rarely changes
[system: summary of older turns]        changes only when we compact
[recent turns]                          append-only
```

Providers cache the start of a prompt. Because the start rarely changes,
repeat requests hit the cache and those tokens cost much less (often 90%
less for Claude). The "cached" number under each reply shows it working.

**Compaction**: when the request would pass `compact_at_tokens` (24k by
default), the older turns go to the cheap model with "summarize for another
AI that will continue". The summary replaces them. Pinned facts sit above
the summary, so they are never lost. Tool calls and their results are never
split, because providers reject a result without its call.

## 2. Aliases, not model names (`backends.py`, `models.openrouter.json`)

The UI offers jobs (`lab-cheap`, `lab-code`, `lab-frontier`...), not models.
`models.openrouter.json` maps each job to a list of model ids. OpenRouter
tries them in order, so a rate-limited free model falls through to a cheap
paid one. When a better model ships, you edit one line of JSON.

OpenRouter, a LiteLLM proxy and Ollama all speak the same API, so one class
(`OpenAICompatible`) covers all three. They differ only in how an alias
becomes a request (`build_request`). `MockBackend` fakes a model so the
whole system can be tested for free. `Router` sends `local/...` aliases to
Ollama and everything else to the cloud backend.

**Streaming**: we ask for the reply in chunks so text appears as it's
written. Tool calls also arrive in pieces and are glued back together by
index. The last chunk carries token counts and, on OpenRouter, the cost.

## 3. One turn (`engine.py`)

```
budget check -> add your message -> compact if needed
   -> stream model reply -> did it ask for tools?
        yes: run them, add results, call the model again (max 8 rounds)
        no:  done -> save session, ledger row per call
```

The engine yields events (`delta`, `tool`, `usage`, `error`, `done`) and
never prints. That is why the web UI and terminal share it. On any error,
the turn is rolled back so the saved conversation never has half a turn.

## 4. Two views of a chat (`sessions.py`)

- `convo`: what the model sees. Shrinks when compacted.
- `transcript`: what you see. Every message, which model wrote it and what it cost.

Sessions are JSON files in `~/.ailab/sessions`. Open one to see exactly what
a model is sent. Nothing personal goes in git.

## 5. Budget, in two layers (`budget.py`)

1. **Hard cap at OpenRouter**: the key's $100/month limit. No bug here can spend past it.
2. **Ledger here**: one line per model call in `~/.ailab/ledger.jsonl`. The UI
   sums it, and the engine refuses new turns at `LAB_MONTHLY_BUDGET`, so you
   get a friendly message before the hard wall.

## 6. Tools (`tools.py`)

Tool calling is what turns a chat into an agent: the model replies "call
`web_search` with `{"query": "..."}`", the harness runs it and sends the
result back, and the model goes again until it answers in plain text.
Errors go back to the model as text so it can recover.

Each chat has a **tool level**, so you decide how much power to hand over:

- `off`: no tools (cheapest; tool definitions cost tokens on every request).
- `research`: `web_search` (Tavily or Brave), `fetch_url` (page to plain
  text), `list_files`, `read_file`. Nothing can change.
- `sandbox`: adds `write_file`, `run_python`, `run_pytest` in the workspace
  (`Desktop\harness`).

The guard rails, each a few lines you can read:

- **Workspace fence**: every path is resolved and must stay under the
  workspace, so `../` can't escape.
- **Public web only**: `fetch_url` refuses private and local addresses (your
  router, `127.0.0.1`, cloud metadata), including through redirects, so a web
  page can't trick the model into poking your network.
- **Clean environment**: code runs with a minimal set of environment
  variables, so it never sees your API keys.
- **Limits**: 60 seconds per run, output and file reads cut to a size that
  won't blow up the context window (or the bill).

What it isn't: an isolated sandbox. Code runs as your Windows user. Real
isolation means running it somewhere else: Windows Sandbox, a Docker
container, or a throwaway cloud VM. That's a good later step.

## 7. Routing (`routing.py`, `routes.json`)

A router answers one question per message: which model should handle this?
Get it right and most messages go to cheap models while hard ones still get
a strong model. There are four modes so you can compare them:

- **manual**: you choose. The baseline for quality.
- **openrouter**: send `openrouter/auto` with an `auto-router` plugin that
  lists the models it may pick. OpenRouter classifies the prompt on their
  side. The `model` field of the reply tells you what it chose.
- **rules**: a handful of regular expressions. Read `RULES` in routing.py:
  it shows exactly what any router must work out from the text.
- **arch**: Arch-Router-1.5B, a 1.5-billion-parameter model fine-tuned only
  to pick routes. It runs on your CPU through Ollama, 4-bit quantized (GGUF
  Q4_K_M, about 1 GB of RAM). We send it the route names with descriptions
  and the last few messages, in the exact prompt format it was trained on,
  and it answers `{"route": "debugging"}`.

The local modes choose a **route**, not a model. `routes.json` maps routes
to aliases, and `models.openrouter.json` maps aliases to models. Three small
layers, each changeable on its own: describe your work, decide the policy,
pick the vendors.

If Arch-Router fails (Ollama off, model not pulled, an odd reply), the
rules decide and the turn is marked `fallback`, so a broken classifier
never stops a chat.

**Measuring**: `RoutingLog` writes one line per turn to `routing.jsonl`
(mode, route, model, tokens, cost, router time, reply time). The "Compare
modes" button averages it per mode. A good experiment: ask the same 20
questions under each mode, then compare cost against how good the answers
were.

## 8. The interface (`server.py`, `static/index.html`)

A local web page because it works on the laptop and, via Tailscale, on the
phone, with no app store and no build step. The API is plain JSON. The
chat reply streams as one JSON object per line, read with `fetch()`.
Security defaults: it listens on 127.0.0.1 only, refuses to listen on the
network without `LAB_UI_TOKEN`, and session ids are checked so a URL can't
reach other files.

## Where to go next (good learning steps, roughly in order)

1. **Run it on real models** and watch the cached-token numbers on a long chat.
2. **Tune the router**: build a small test set of your own prompts with the
   route you'd want, score rules against Arch-Router, and improve the route
   descriptions in `routes.json` until the scores stop climbing.
3. **Safer coding tools**: an "approve this action" prompt in the UI before
   `write_file` or `run_python`, then real isolation (Windows Sandbox or Docker).
4. **Research mode**: a plan, search, read, cite loop with a sources panel.
5. **Your own router**: run the LiteLLM proxy from the `ai-lab/` folder of your GitHub
   repo and set `LAB_BACKEND=proxy` to stack free tiers from NVIDIA, Gemini and Groq.
6. **Evals**: port `bench.py` from that folder to run against this engine, so you
   can compare models on your own tasks before trusting them.
