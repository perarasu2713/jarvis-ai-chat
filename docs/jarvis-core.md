# Jarvis Core — the planning engine

Jarvis Core makes Jarvis understand requests the way a person would:

1. **Understand with context.** Jarvis remembers the last folder, file, app and
   website, and the last few things you asked. You can say "create a file
   inside it", "close that" or "open it in VS Code".
2. **Plan.** A request is split into steps from Jarvis's fixed, safe action list.
   Jarvis can never run shell commands or invent actions.
3. **Act safely.** Every step is checked by the same safety policy as before.
   Delete, move and lock still ask "yes, do it / no". Shutdown still needs typing.
4. **Verify.** Jarvis only reports what Windows confirmed (folder exists, file
   found, window opened).
5. **Recover.** If a step fails, Jarvis re-plans once and tries another way, or
   asks you one short question.

Clear commands ("volume up", "open YouTube") still use the instant rules.

## The brain (free)

| Setting (`[desktop] brain`) | What it uses |
|---|---|
| `"auto"` (default) | Groq if you have a key → Gemini if you have a key → local Ollama |
| `"local"` | Only your local Ollama model. Fully private, works offline |
| `"groq"` / `"gemini"` | That one first, the local model if it fails |

If the internet is down or a free daily limit is reached, Jarvis automatically
falls back to the local model.

### Get free keys (no credit card)

* **Groq**: <https://console.groq.com/keys> → *Create API key*.
* **Gemini**: <https://aistudio.google.com/apikey> → *Create API key*.

Put them in the private file `C:\Users\<you>\.openjarvis\secrets.env`
(outside the project, so they can never be pushed to GitHub):

```
GROQ_API_KEY=gsk_...
GEMINI_API_KEY=AIza...
```

You only need one. Restart `jarvis assistant`; the first lines show
`Brain: groq (llama-3.3-70b-versatile) → gemini (...) → local`.

**Privacy:** with a key set, the text of your requests (not audio, not files)
is sent to that provider. Set `brain = "local"` to keep everything on your PC.

### Options in `config.toml`

```toml
[desktop]
brain = "auto"                      # auto | local | groq | gemini
groq_model = "llama-3.3-70b-versatile"
gemini_model = "gemini-flash-latest"
cloud_chat = true                   # conversation answers from the cloud brain too
core = true                         # Jarvis Core context + recovery
core_local = false                  # full Jarvis Core planning with only the local model
```

Model names change over time. If a provider reports an unknown model, put a
current name from its model list in `groq_model` / `gemini_model`.

### Better local brain (optional)

`ollama pull qwen2.5:7b`, then set `default_model = "qwen2.5:7b"` under
`[intelligence]` and `core_local = true`. It's smarter than 3B, but slower on
a 4 GB GPU.
