# AI lab: model router

One OpenAI-compatible endpoint in front of free hosted open-source models
(Groq, NVIDIA build.nvidia.com, Google AI Studio, OpenRouter free pool), a
capped paid frontier model, and an optional local Ollama model.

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

## Secrets: Bitwarden, never files in this repo

Keys live in [Bitwarden Secrets Manager](https://bitwarden.com/help/secrets-manager-plans)
(free plan: 2 users, 3 projects, 3 machine accounts). Your account logins and
recovery codes live in the regular Bitwarden password manager, same account.

1. Create a Bitwarden account, turn on two-step login, and save the recovery
   code somewhere offline (printed, or on a USB drive with an encrypted export).
2. In Secrets Manager create project `ai-lab` and add one secret per variable
   in `.env.example`, named exactly the same (`GROQ_API_KEY`, ...).
3. Create a machine account with read access to `ai-lab`; store its access
   token in your OS keychain (commands at the top of `scripts/up.sh`).
4. Install the [`bws` CLI](https://bitwarden.com/help/secrets-manager-cli) and
   set `BWS_PROJECT_ID`.

`./scripts/up.sh` then starts the router with the keys injected as environment
variables for that one command. Nothing is written to disk. A local `.env`
still works as a fallback for quick tests, and is git-ignored.

## Quick start (laptop, about 20 minutes)

1. Get free keys: [Groq](https://console.groq.com/keys),
   [Google AI Studio](https://aistudio.google.com/apikey),
   [NVIDIA](https://build.nvidia.com) (open any model, "Get API Key"),
   [OpenRouter](https://openrouter.ai/keys); paid: Anthropic and OpenAI.
   Put them in Bitwarden as above, with `LITELLM_MASTER_KEY`,
   `LITELLM_SALT_KEY` (`sk-` + `openssl rand -hex 32`) and `POSTGRES_PASSWORD`.
2. `./scripts/up.sh ./scripts/list-models.sh` and fix any `VERIFY` model ids
   in `litellm-config.yaml`.
3. `./scripts/up.sh` (starts the router), then
   `./scripts/up.sh ./scripts/smoke-test.sh`.
5. Open <http://localhost:4000/ui>, log in with the master key, and create one
   virtual key per project (with its own budget). Use those keys in your
   harness, never the master key or provider keys.

## Sample run: does the lab work, and what does it cost?

`harness/bench.py` runs three tasks through the router and prints tokens,
cached tokens and dollars per step:

1. **Research**: compare providers from given sources, with citations (`lab-research`).
2. **Coding**: write `parse_duration` plus tests; the script runs the tests (`lab-code`).
3. **Model switch**: plan on `lab-code`, compact the history into a summary
   with `lab-cheap`, then continue on `lab-research` and check it still knows
   the codename, deadline, limits and decisions.

```
cd harness && pip install -r requirements.txt
export LAB_KEY=<a virtual key>        # or run it through ./scripts/up.sh
python bench.py                       # free models only: $0
python bench.py --frontier            # adds one Claude Sonnet 5.5 review step: a few cents
```

A `--max-cost` guard (default $0.50) stops a run that goes over.
`harness/labctx.py` is the portable conversation store the benchmark uses;
it is the seed of your own harness. `python -m pytest harness/tests` runs its
unit tests, and `litellm --config harness/tests/mock-config.yaml` gives you a
free, offline fake router to develop against.

## Moving it to the cloud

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
