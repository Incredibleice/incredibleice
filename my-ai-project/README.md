# My AI project: a lab harness you build and understand

A small, readable harness for research and coding with cloud models, built
as a learning project. You chat in a web page (laptop or phone), switch
models mid-conversation without losing context, and see what every reply
cost.

What you get today:

- **Web UI** at `http://127.0.0.1:8765`, made for both a desktop browser and an Android phone.
- **Model switching**: pick `lab-cheap`, `lab-code`, `lab-research`, `lab-frontier`
  or `lab-frontier-max` from the menu at any point. The next model gets the same history.
- **Token savings**: older turns are compacted into a summary by the cheap model, pinned
  facts survive it, Claude requests use prompt caching, and every reply shows its
  tokens in, cached and out, and its dollar cost.
- **Budget**: a monthly ledger with a guard (default $100), plus the remaining limit on your OpenRouter key.
- **Tools**, chosen per chat (off by default):
  - *Research*: web search, read web pages, read files in your workspace folder.
  - *Sandbox*: also write files and run Python and pytest there, for code review and testing.
- **Terminal chat** on the same engine: `python -m lab chat`.
- **Mock mode**: a free fake model, so you can try everything offline.

Read [ARCHITECTURE.md](ARCHITECTURE.md) next. It walks through the design one file at a time.

## First run (Windows, about 5 minutes)

1. Open this folder in VS Code (`File > Open Folder...`). Accept the
   recommended Python extension if asked.
2. In the VS Code terminal (`Ctrl+backtick`):

   ```powershell
   .\start.ps1 -Mock
   ```

   The first run creates `.venv` and installs four pinned packages. Then open
   http://127.0.0.1:8765. Everything works on the fake model, at $0.
   (If PowerShell blocks the script: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.)
3. Run the tests: `.\.venv\Scripts\python -m pytest -q` (or the beaker icon in VS Code).

For F5 launch buttons and test discovery in VS Code, rename the
`vscode-setup` folder to `.vscode` once (the installer couldn't write a
`.vscode` folder directly). Then press **F5** and pick a configuration.

## Desktop icon and start at login

Run this once in the VS Code terminal (no admin needed):

```powershell
.\install-shortcuts.ps1
```

You get an **AI Lab** icon on the desktop and in the Start menu, and the lab
starts quietly in the background every time you sign in to Windows. The icon
starts the server if it isn't running and opens the page; if it is already
running, it just opens the page. There is no console window: the server runs
hidden and logs to `%USERPROFILE%\.ailab\server.log`.

| To... | Do |
|---|---|
| Stop the background server | `.\launch.ps1 -Stop` |
| Pause start-at-login | Task Manager > Startup apps > AI Lab > Disable |
| Remove all three shortcuts | `.\install-shortcuts.ps1 -Remove` |

The shortcuts run `launch.ps1` with `-ExecutionPolicy Bypass` for that one
script only, so you don't need to change PowerShell's policy for your whole
account. The logo is in `assets/` (`logo.svg` is the source, `ai-lab.ico` the
Windows icon).

## Use real models (OpenRouter)

1. At [openrouter.ai/keys](https://openrouter.ai/keys) create a key with a
   **$100 credit limit, monthly reset**. That is your hard budget cap.
2. Put it in Bitwarden Secrets Manager as `OPENROUTER_API_KEY` in your
   `ai-lab` project, then set `BWS_ACCESS_TOKEN` and `BWS_PROJECT_ID` in your
   Windows user environment.
3. `.\start.ps1`. The key is injected for that one process; nothing is written to disk.
4. Once: `.\.venv\Scripts\python check_models.py` checks every model id in
   `models.openrouter.json` against OpenRouter's live list. Fix any it flags.

Quick test without Bitwarden: copy `.env.example` to `.env`, paste the key,
run `.\start.ps1`. `.env` is git-ignored.

## Use it from your phone

The server only listens on your laptop (127.0.0.1). To reach it from your
Pixel, install [Tailscale](https://tailscale.com/download) on both, sign in
with the same account, then on the laptop:

```powershell
$env:LAB_UI_TOKEN = "pick-a-long-password"     # the page asks for it once
.\start.ps1
tailscale serve --bg 8765
```

Open the `https://home-laptop.<your-tailnet>.ts.net` address it prints on the
phone, then use Chrome's "Add to Home screen" for an app icon. Only your own
devices can reach it; nothing is exposed to the internet.

## Web search and the sandbox folder

Pick a tool level in the side menu (or `/tools research` in the terminal):

| Level | The model can |
|---|---|
| Off | only talk |
| Research | `web_search`, `fetch_url` (public pages only), `list_files`, `read_file` |
| Sandbox | all of that, plus `write_file`, `run_python`, `run_pytest` |

**Web search** needs one free key. Sign up at [tavily.com](https://tavily.com)
(1,000 searches a month free) and add `TAVILY_API_KEY` to your secrets next
to the OpenRouter key. `BRAVE_API_KEY` works too. Without a key, the model
is told search isn't set up and carries on.

**The workspace** is the `harness` folder on your Desktop. The lab finds the
real Desktop even when OneDrive has moved it, and creates the folder if it's
missing. Point it elsewhere with `LAB_WORKSPACE`. File tools can't reach
outside it. Code runs with that folder as its working directory, a 60-second
limit, and without your API keys in its environment.

To be honest about "sandbox": it's a working folder, not a locked box.
Python the model writes runs as your Windows user. That suits code review and
tests you're watching. For code you don't trust, the next step is Windows
Sandbox or a container (see ARCHITECTURE.md).

## Local models (experiments only)

Install [Ollama](https://ollama.com), pull a small model, and set
`LAB_OLLAMA_URL=http://localhost:11434/v1`. Choices like `local/llama3.2`
then appear in the menu. They are never used as a fallback: only when you pick one.

## Where things live

| What | Where |
|---|---|
| Code | this folder |
| Chats | `%USERPROFILE%\.ailab\sessions\*.json` (outside git; open one to see exactly what models get) |
| Spend ledger | `%USERPROFILE%\.ailab\ledger.jsonl` |
| Server logs (background mode) | `%USERPROFILE%\.ailab\server.log`, `server.err.log` |
| Tool workspace (sandbox) | `Desktop\harness` (change with `LAB_WORKSPACE`) |
| Model aliases | `models.openrouter.json` |
| Keys | Bitwarden only |
