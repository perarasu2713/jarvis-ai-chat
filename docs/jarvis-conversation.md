# Talking to Jarvis like a person

## Wake up, talk, sleep

Jarvis starts **asleep**. It hears everything but only reacts to a wake phrase
from **your** voice:

* "Hey Jarvis, wake up" · "Hey Jarvis, good morning" · "Hello Jarvis" · "Hi Jarvis"
* "Good morning / afternoon / evening, Jarvis" · "Wake up, Jarvis"
* "Jarvis, are you there?" · "Jarvis, I'm back" · "Jarvis, rise and shine" · "Okay Jarvis, let's go"
* "Jarvis, open YouTube" wakes it **and** does it.

Once awake, just talk. You don't need "Jarvis" before every sentence. After
`awake_minutes` of quiet (default 5), or when you say "go to sleep",
"that's all for now", "good night" or "bye", it sleeps again.

## Interrupt it

While Jarvis is talking, say **"Jarvis"**, "stop" or "wait". It stops at once
and listens. If you say the request straight away ("Jarvis, open YouTube
instead"), it does it. Otherwise it says "Yes?" and listens.

Its own voice from the speakers is ignored because it doesn't match your
voiceprint. **Headphones make interrupting work best.** With laptop speakers,
say "Jarvis" a little louder than Jarvis is talking.

## Slow or fast speech

Jarvis decides you've finished after `end_silence_seconds` of silence
(default 0.7 s, which keeps replies fast). If the sentence clearly isn't
finished ("open the downloads folder and…", "search Google for…"), it keeps
listening for the rest instead of acting on half a request.

## Accent and accuracy: GPU speech recognition (recommended)

Your RTX 3050 can run Whisper **large-v3-turbo**, which is much better with
accents and fast speech than "small" on the CPU, and faster too.

1. Install NVIDIA's CUDA libraries into the project (about 1 GB, one time):

   ```powershell
   uv pip install nvidia-cublas-cu12 "nvidia-cudnn-cu12==9.*"
   ```

   These go into `.venv` only. `uv.lock` is not changed. Note that
   `uv sync` would remove them again; then run the same line once more.

2. In `C:\Users\<you>\.openjarvis\config.toml`, under `[speech]`:

   ```toml
   [speech]
   device = "cuda"
   compute_type = "int8_float16"
   model = "large-v3-turbo"
   language = "en"
   voice_speed = 1.1
   ```

   The first start downloads the model (about 1.6 GB).

If the GPU can't be used, Jarvis says so at start-up and keeps working on
the CPU with "small". To undo: set `device = "cpu"`, `compute_type = "int8"`,
`model = "small"`.

### Teach it your words

```toml
[desktop]
vocabulary = "placement, aptitude, DSA, LeetCode, NeuroDrive, Perarasu"
```

These words are given to Whisper as a hint, so names and subjects are spelled
right more often.

## Speed

Each turn prints where the time went:

```
⏱ heard 0.3s · answer 1.1s (gemini) · total 1.4s
```

* **heard**: speech recognition (GPU ≈ 0.3 s, CPU small ≈ 1–2 s)
* **answer**: until Jarvis's voice starts (the brain plus the first spoken sentence)

`gemini_reasoning = "minimal"` (the default) makes Gemini answer without
thinking first. `voice_speed = 1.1` makes Jarvis talk a bit faster.

## All options (`[desktop]`)

```toml
start_asleep = true        # false = always awake
awake_minutes = 5
barge_in = true            # say "Jarvis" to interrupt
end_silence_seconds = 0.7
vocabulary = ""
show_latency = true
gemini_reasoning = "minimal"   # minimal | low | medium | default
```
