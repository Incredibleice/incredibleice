# AI lab: models, harness, and (later) your own router

Your harness asks for a **task alias** (`lab-cheap`, `lab-code`,
`lab-research`, `lab-frontier`, `lab-frontier-max`) and never names a
provider model. That lets you start simple and change what sits behind the
aliases without touching harness code.

| Stage | Behind the aliases | Server needed |
|---|---|---|
| **1. Start here: OpenRouter only** | OpenRouter: its free pool plus paid Claude and OpenAI, one key | None |
| 2. Later: your own router | LiteLLM proxy (this folder's `docker-compose.yml`): stacks free NVIDIA, Gemini and Groq tiers, direct Claude/OpenAI, Ollama | A laptop or small VM |

## Start here: OpenRouter only (about 10 minutes, no server)

1. Create an [OpenRouter](https://openrouter.ai/keys) key. Give it a credit
   limit of **$100 with a monthly reset**; that is your budget cap. For a
   special build, make a second key with its own limit.
2. Optional but worth it: buy $10 of credits once. That raises the free
   models from 50 to 1,000 requests a day.
3. Store the key in Infisical as `OPENROUTER_API_KEY` (see Secrets below), or
   for a quick test put `OPENROUTER_API_KEY=...` in `harness/.env` (git-ignored).
4. Run the sample:

   ```
   cd harness && pip install -r requirements.txt
   python check_models.py       # confirms the model ids in models.openrouter.json
   python bench.py              # free models; --frontier adds a Claude step
   ```

   `bench.py` finds the key itself (environment, then Infisical, then `.env`).

Aliases live in `harness/models.openrouter.json`. Each alias is a list
tried in order (OpenRouter's fallback feature): free first, then a cheap
paid model if the free pool is rate limited. Claude requests get automatic
prompt caching, and each task sends one session id so OpenRouter keeps it on
the same provider and the cache stays warm.

Any other tool can use the same key: point OpenCode, Aider or Hermes Agent at
`https://openrouter.ai/api/v1`.

## Secrets: Infisical, never files in this repo

All API keys live in one [Infisical Cloud](https://infisical.com/pricing)
project (free tier), so the laptop, scripts and later cloud services read the
same place. Your own logins and recovery codes stay in Bitwarden.

`harness/labsecrets.py` looks a key up in this order: the environment, then
Infisical (REST API, standard library only), then a local `.env`
(`harness/.env` or `ai-lab/.env`) for offline use. It never prints values.

**One-time setup (about 15 minutes):**

1. Sign up at [app.infisical.com](https://app.infisical.com), turn on 2FA,
   and keep the recovery codes in Bitwarden.
2. Create project **ai-lab**. In environment **Development** (slug `dev`)
   add `OPENROUTER_API_KEY`. Add `OPENROUTER_MANAGEMENT_KEY` too if you want
   rotation (below). Later: `ANTHROPIC_API_KEY`, `GEMINI_API_KEY` and so on,
   named as in `.env.example`.
3. Organization settings, Access control, **Identities**: create identity
   `ai-lab-laptop` with **Universal Auth**, create a client secret, and add
   the identity to project ai-lab with a role that can read and write secrets
   (write is only needed for rotation).
4. On the laptop:

   ```
   pip install keyring
   python harness/labsecrets.py store-identity   # client id + secret go to Windows Credential Manager
   setx INFISICAL_PROJECT_ID <project id from Project settings>
   python harness/labsecrets.py                  # shows where each key comes from, not the value
   ```

5. Delete any `.env` copies of keys you moved into Infisical.

To run any command with every lab key in its environment (nothing written to
disk): `python harness/labsecrets.py run -- <command>`, or `./scripts/up.sh <command>`
(no command starts the LiteLLM router).

### Rotating the OpenRouter key

`harness/rotate_openrouter_key.py` replaces the harness key with a fresh one
and stores it in Infisical. It is a dry run unless you pass `--apply`.

1. Creates `AI lab harness <date>` with the same budget ($100 limit,
   monthly reset) and a 120-day expiry.
2. Checks the new key with OpenRouter's free `GET /api/v1/key`.
3. Saves it to Infisical as `OPENROUTER_API_KEY` (and its hash as
   `OPENROUTER_API_KEY_HASH`, so the next run knows which key is current).
4. Disables the old key (`--delete-old` deletes it). If anything fails before
   this, the old key keeps working and the new one is removed.

It needs a **management key** ([openrouter.ai/settings/management-keys](https://openrouter.ai/settings/management-keys)),
stored in Infisical as `OPENROUTER_MANAGEMENT_KEY`. A management key can create
and delete keys but not call models.

On Windows, `.\scripts\rotate-openrouter-key.ps1` runs a dry run, `-Apply`
rotates, and `-Schedule` adds a Task Scheduler job that rotates at 9:00 on the
1st of each month (log in `~\.ailab\rotation.log`). Rotate on the 1st because
OpenRouter limits are per key: a new key starts at $0 used, so a mid-month
rotation lets that month go past $100. The script warns when you do.

## Sample run: does the lab work, and what does it cost?

`harness/bench.py` runs three tasks (through OpenRouter, or your own router) and prints tokens,
cached tokens and dollars per step:

1. **Research**: compare providers from given sources, with citations (`lab-research`).
2. **Coding**: write `parse_duration` plus tests; the script runs the tests (`lab-code`).
3. **Model switch**: plan on `lab-code`, compact the history into a summary
   with `lab-cheap`, then continue on `lab-research` and check it still knows
   the codename, deadline, limits and decisions.

```
cd harness && pip install -r requirements.txt
python bench.py                       # OpenRouter mode (default)
python bench.py --frontier            # adds one Claude Sonnet 5.5 review step: a few cents
LAB_BACKEND=proxy LAB_KEY=sk-... python bench.py   # through your own LiteLLM router
```

A `--max-cost` guard (default $0.50) stops a run that goes over.
`harness/labctx.py` is the portable conversation store the benchmark uses;
it is the seed of your own harness. `python -m pytest harness/tests` runs its
unit tests, and `litellm --config harness/tests/mock-config.yaml` gives you a
free, offline fake router to develop against.

## Later: your own router (LiteLLM proxy)

Any harness (your own code, an agent framework, a coding CLI) points at:

```
base_url: http://localhost:4000/v1      # or http://<router-tailscale-name>:4000/v1
api_key:  <a LiteLLM virtual key>
model:    lab-cheap | lab-code | lab-research | lab-frontier | lab-local
```

| Alias | Use it for | Backed by (free unless noted) |
|---|---|---|
| `lab-cheap` | summaries, classification, glue | Groq gpt-oss-120b, Gemini Flash-Lite |
| `lab-code` | coding, agents | NVIDIA NIM coding models, Groq Qwen |
| `lab-research` | long docs, synthesis | Gemini Flash, NVIDIA Nemotron |
| `lab-free-pool` | automatic safety net | OpenRouter `openrouter/free` |
| `lab-frontier` | hard problems, by choice | Claude Sonnet 5.5 direct (prompt caching on) |
| `lab-frontier-max` | the hardest problems | Claude Opus 5.5 direct |
| `lab-frontier-alt` | second opinion / fallback | OpenAI direct, Claude via OpenRouter |
| `lab-cheap-paid` | last resort for `lab-cheap` | Claude Haiku 5.5 (fractions of a cent) |
| `lab-local` | experiments | Ollama on the laptop |

Total paid spend is capped at **$100 per 30 days** (`max_budget` in
`litellm-config.yaml`). For a special build, raise it or give that build its
own virtual key and budget.

### Router quick start (laptop, about 20 minutes)

1. Get free keys: [Groq](https://console.groq.com/keys),
   [Google AI Studio](https://aistudio.google.com/apikey),
   [NVIDIA](https://build.nvidia.com) (open any model, "Get API Key"),
   [OpenRouter](https://openrouter.ai/keys); paid: Anthropic and OpenAI.
   Put them in Infisical as above, with `LITELLM_MASTER_KEY`,
   `LITELLM_SALT_KEY` (`sk-` + `openssl rand -hex 32`) and `POSTGRES_PASSWORD`.
2. `./scripts/up.sh ./scripts/list-models.sh` and fix any `VERIFY` model ids
   in `litellm-config.yaml`.
3. `./scripts/up.sh` (starts the router), then
   `./scripts/up.sh ./scripts/smoke-test.sh`.
5. Open <http://localhost:4000/ui>, log in with the master key, and create one
   virtual key per project (with its own budget). Use those keys in your
   harness, never the master key or provider keys.

### Moving the router to the cloud

Copy this folder to a small Linux VM (Oracle Cloud Always Free Arm, or a
~$5/month VPS), install Docker and [Tailscale](https://tailscale.com), and run
the same `docker compose up -d`. The port stays bound to localhost; reach it
from the laptop and phone over Tailscale (`tailscale serve 4000`). Do not open
port 4000 to the internet.

## Things to know

- Free tiers change monthly. The rpm numbers in the config are throttles, not
  promises; check each provider's console.
- Google's free tier may use your prompts to improve its products. Keep
  sensitive data on `lab-code` / `lab-cheap`, or use a paid tier.
- NVIDIA's free endpoints are for development and testing, not production.
- LiteLLM is pinned to a specific version because its PyPI package was
  hijacked in March 2026. Upgrade on purpose.
