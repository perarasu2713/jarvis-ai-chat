# Free online brains with automatic fallback (24/7)

Jarvis uses a **chain** of free AI models. When one runs out of its free
quota, Jarvis rests it and uses the next one immediately. You don't do anything.
When every online model is resting, or the internet is down, your local Ollama
model answers, so Jarvis keeps working around the clock.

```
groq → gemini → github (every free model) → mistral → cerebras → openrouter → local Qwen
```

Only providers you have a key for are used. **More keys = more free requests
per day.** All of these are free and need no credit card.

| Provider | Get a free key | Line for `secrets.env` |
|---|---|---|
| Groq (very fast) | <https://console.groq.com/keys> | `GROQ_API_KEY=...` |
| Mistral (phone check, no card; free-plan requests may be used for training) | <https://console.mistral.ai> → API Keys | `MISTRAL_API_KEY=...` |
| Cerebras (now asks for a card: optional) | <https://cloud.cerebras.ai> → API Keys | `CEREBRAS_API_KEY=...` |
| Gemini (you have this) | <https://aistudio.google.com/apikey> | `GEMINI_API_KEY=...` |
| GitHub Models: Jarvis finds every free chat model in GitHub's catalog, each with its own daily quota | <https://github.com/settings/personal-access-tokens/new> → fine-grained token → Account permissions → **Models: Read-only** | `GITHUB_MODELS_TOKEN=...` |
| OpenRouter | <https://openrouter.ai/keys> | `OPENROUTER_API_KEY=...` |

Open the private key file with:

```powershell
notepad $HOME\.openjarvis\secrets.env
```

Put one key per line, then save. This file is outside your project, so it never
goes to GitHub.

## Check which ones work

```powershell
uv run --no-sync jarvis brain-check
```

This tests every model with a one-word question and shows ✓ or ✗ with the
reason (wrong key, quota used up, model renamed…). Key values are never shown.

## What happens when a model fails

| Error | What Jarvis does |
|---|---|
| Daily quota used up | Rests that model for 45 minutes, then tries it again. Gemini's daily quota resets at midnight Pacific time (about 1:30 PM in India). |
| Too many requests this minute | Rests it for about a minute. |
| Wrong key / no permission / model removed | Switches it off and says so once. Run `brain-check`. |
| No internet / server busy | Rests it for 30 seconds. |
| Everything resting | Chat and commands use the local model. Website tasks wait briefly, then tell you when a model will be back. |

The terminal shows a line like `⚠ gemini:gemini-flash-latest used up its free quota; using the next model`.

## Options (`[desktop]` in config.toml)

```toml
brain = "auto"                                     # or "local" for fully offline
brain_order = "groq, gemini, github, mistral, cerebras, openrouter"
gemini_reasoning = "minimal"
# Leave model names empty to use Jarvis's built-in lists.
groq_model = ""
cerebras_model = ""
gemini_model = ""
github_model = ""
openrouter_model = ""
mistral_model = ""
```
