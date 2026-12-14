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
| `lab-frontier` | hardest problems only | paid model via OpenRouter, $10/month cap |
| `lab-local` | experiments | Ollama on the laptop |

## Quick start (laptop, about 15 minutes)

1. Get free keys: [Groq](https://console.groq.com/keys),
   [Google AI Studio](https://aistudio.google.com/apikey),
   [NVIDIA](https://build.nvidia.com) (open any model, "Get API Key"),
   [OpenRouter](https://openrouter.ai/keys).
2. `cp .env.example .env`, paste the keys, and replace the `change-me`
   values with `openssl rand -hex 32` output (keep the `sk-` prefix on the
   two LiteLLM keys).
3. `./scripts/list-models.sh` and fix any `VERIFY` model ids in
   `litellm-config.yaml`.
4. `docker compose up -d`, then `./scripts/smoke-test.sh`.
5. Open <http://localhost:4000/ui>, log in with the master key, and create one
   virtual key per project (with its own budget). Use those keys in your
   harness, never the master key or provider keys.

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
