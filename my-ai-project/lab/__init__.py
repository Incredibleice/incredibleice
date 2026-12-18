"""The AI lab harness.

Read ARCHITECTURE.md in the project folder first. The short version, one module
per idea:

    context.py   the portable conversation: what every model sees, and compaction
    config.py    settings from environment variables, alias file
    backends.py  talk to a model endpoint (OpenRouter, LiteLLM proxy, Ollama, mock)
    sessions.py  a chat = Conversation + title, model, usage; saved as JSON
    budget.py    spend ledger and the OpenRouter key's remaining limit
    tools.py     functions the model may call: web search, files, running code
    routing.py   who picks the model: manual, OpenRouter auto, rules, Arch-Router
    engine.py    one turn: budget check -> compact -> stream -> tool loop -> save
    server.py    local web UI (phone friendly) on top of the engine
    cli.py       terminal chat on top of the same engine
"""
