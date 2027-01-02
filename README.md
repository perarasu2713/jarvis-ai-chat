<div align="center">

<img src="docs/screenshots/home-dark.png" alt="Jarvis home screen" width="100%">

# Jarvis AI

### A multilingual personal AI assistant that talks, reads your files and folders, and draws pictures, all from one chat.

<p>
  <img src="https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white" alt="Python 3.11+">
  <img src="https://img.shields.io/badge/FastAPI-backend-009688?logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/React-TypeScript-61DAFB?logo=react&logoColor=black" alt="React + TypeScript">
  <img src="https://img.shields.io/badge/Gemini-free%20tier-8E75B2?logo=googlegemini&logoColor=white" alt="Gemini">
  <img src="https://img.shields.io/badge/Ollama-local%20models-000000?logo=ollama&logoColor=white" alt="Ollama">
  <img src="https://img.shields.io/badge/FLUX.2-pictures-F38020?logo=cloudflare&logoColor=white" alt="FLUX.2 on Cloudflare">
  <img src="https://img.shields.io/badge/tests-800%2B%20passing-2ea44f" alt="800+ tests passing">
  <img src="https://img.shields.io/badge/license-Apache%202.0-blue" alt="Apache 2.0">
</p>

### [▶ Try the live demo](https://jarvis-ai-chat-k4q8.onrender.com)

<sub>Create a free account or continue with Google.</sub>

</div>

---

## Why Jarvis

Most chatbots answer typed questions in English and forget your files the moment the topic changes. Jarvis is built to feel like a real assistant:

- **Speak to it in your language.** Tamil, Hindi, Malayalam, Telugu and five more, and it answers back in the same language, out loud.
- **Give it a whole project folder.** Thousands of files go in as one item, and it remembers exactly which folder or file you're talking about.
- **Ask for a picture.** It writes a detailed prompt, draws the image with FLUX.2, then checks the picture against what you asked for.
- **Never goes down.** When one free model runs out of quota, the next one takes over mid-answer, and you never see the switch.
- **Private by design.** Every user has their own account, chats, files and pictures, and nobody else can open them.

Everything runs on **free** models and services.

---

## Screenshots

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/chat-dark.png" alt="Structured answer with headings, table and code"></td>
    <td width="50%"><img src="docs/screenshots/folder-dark.png" alt="Answering questions about a whole project folder"></td>
  </tr>
  <tr>
    <td align="center"><b>Answers shaped to the question</b><br>headings, tables, code with copy buttons</td>
    <td align="center"><b>Whole folders as one item</b><br>2,500+ files read and understood</td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/screenshots/login.png" alt="Sign in with email or Google"></td>
    <td width="50%"><img src="docs/screenshots/voice-languages.png" alt="Choosing the speaking language"></td>
  </tr>
  <tr>
    <td align="center"><b>Secure accounts</b><br>email and password, or Continue with Google</td>
    <td align="center"><b>Voice in 9 languages</b><br>auto-detects, or pick one</td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/screenshots/chat-light.png" alt="Light theme"></td>
    <td width="50%"><img src="docs/screenshots/register.png" alt="Create an account"></td>
  </tr>
  <tr>
    <td align="center"><b>Light and dark themes</b><br>follows your system</td>
    <td align="center"><b>Create an account</b><br>password confirmation and strength checks</td>
  </tr>
</table>

<!-- Picture generation screenshot: save one as docs/screenshots/pictures.png and uncomment the line below
<p align="center"><img src="docs/screenshots/pictures.png" alt="Generating a picture in the chat" width="80%"><br><b>Pictures from a sentence</b>, then "make it blue" to change them</p>
-->

---

## Features

### Conversation that fits the question
- **Answer shapes:** a greeting gets one warm line; "explain for 13 marks" gets an exam answer with headings, a diagram and a conclusion; a "difference between" question gets a comparison table; code questions get runnable code, an explanation, a dry run and the complexity.
- **Steps only where they belong.** Recipes and "how to install" get numbered steps. Concepts are explained by topic and sub-topic.
- **Replies in your language,** including mixed Tanglish and Hinglish, or pure Tamil, Hindi and others when you ask.
- **Deep Research mode** for longer, sourced answers.
- **Remembers your model choice** across restarts.

### Voice in 9 languages
- English, Tamil, Hindi, Malayalam, Telugu, Kannada, Bengali, Marathi and Gujarati.
- **Speaks only when you speak to it.** Typed questions stay silent; mic questions are answered aloud.
- **Natural pacing:** long answers are spoken in short paragraphs, code is never read aloud, and it never says "it's on your screen" unless something really is.
- Speech-to-text with **Gemini**, so native scripts are written correctly; speech output through **Edge TTS → gTTS → Kokoro → browser voice**, each a backup for the one before.

### Files, photos and whole folders
- **Attach almost anything:** PDF, Word, PowerPoint, Excel, CSV, JSON, notebooks, EPUB, code, web pages, ZIP archives and photos.
- **Photos and screenshots** are read by a local vision model (Qwen2.5-VL via Ollama), so every visible line of text is captured.
- **Whole folders:** read straight from your computer, with no browser upload limits. Big projects are split, `node_modules`, build output and binaries are skipped, and every part of the project gets a fair share of the context.
- **Accurate memory:**
  - follow-up questions stay on the files the last answer used;
  - naming a file or folder ("explain `Main.java`", "now the Resumeora folder") jumps straight to it;
  - general questions ("what is TCP?") never drag your files in.
- **Exact counts:** "what's left in the folder?" gives real numbers and groups similar files ("18 compiled `.class` files").

### Picture generation
- Ask in any words or language: *"draw a dragon flying over Chennai at sunset, wide"*, *"create a logo for my startup"*, *"make 3 phone wallpapers of a mountain lake"*.
- **Prompt planner:** Gemini rewrites the request as a detailed English prompt, keeping every colour, count, position and exact spelling of any text. It also picks square, wide or tall, and 1 to 4 pictures.
- **Best free quality first:** Cloudflare **FLUX.2 [klein] 9B** for the first pictures of the day, then FLUX.2 [klein] 4B, then FLUX.1 [schnell], with Pollinations as the last backup.
- **Self-check:** Gemini looks at the finished picture and scores it against the request. A weak match is redrawn once with the missing details stressed.
- **Edit by talking:** reply "make it blue", "add a hat" or "now at night" and only that changes.
- Unsafe requests are refused, and every picture is private to its owner.

### Accounts and security
- Register with name, email and password (scrypt hashing), or **Continue with Google**.
- **Password reset by email** through Gmail SMTP (Formspree as an option).
- HttpOnly session cookies; every chat, file and picture is tied to one user and checked on every request.
- A warm daily welcome by name on the first sign-in of the day.
- Strict Content-Security-Policy; keys live outside the project and are never sent to the browser.

### Always-on model chain
- **Gemini Flash Lite → NVIDIA NIM models → local Ollama models.**
- When a model fails or runs out of quota mid-answer, the next one continues from the same sentence, and the reader sees one clean answer.
- **Private mode** keeps file questions on local models only.

---

## How it works

```mermaid
flowchart LR
    U([User]) -->|text, mic, files, folders| FE[React + TypeScript<br>chat app]
    FE -->|HttpOnly session| API[FastAPI server]

    API --> AUTH[Accounts<br>SQLite + scrypt<br>Google sign-in]
    API --> STYLE[Answer-style router<br>question type, language,<br>length, spoken or typed]
    API --> FILES[File and folder engine<br>extract, BM25 search,<br>follow-up memory]
    API --> PIC[Picture engine<br>plan, draw, check]
    API --> VOICE[Voice<br>Gemini STT, Edge TTS]

    STYLE --> CHAIN{{Model chain}}
    FILES --> CHAIN
    CHAIN --> G[Gemini Flash Lite]
    CHAIN --> N[NVIDIA NIM]
    CHAIN --> O[Ollama, local]

    PIC --> CF[Cloudflare Workers AI<br>FLUX.2 klein 9B / 4B]
    PIC --> PO[Pollinations backup]
```

---

## Tech stack

| Layer | Technology |
|---|---|
| Frontend | React, TypeScript, Vite, Zustand, Tailwind CSS, React Markdown, KaTeX |
| Backend | Python 3.11, FastAPI, httpx, SQLite |
| Language models | Google Gemini (free tier), NVIDIA NIM, Ollama (Qwen2.5, Llama 3.2) |
| Vision | Qwen2.5-VL (local, Ollama) |
| Voice | Gemini speech-to-text, Edge TTS, gTTS, Kokoro, Web Speech API |
| Pictures | Cloudflare Workers AI (FLUX.2 [klein] 9B / 4B, FLUX.1 [schnell]), Pollinations |
| Auth | scrypt password hashing, Google Identity Services, Gmail SMTP |
| Testing | pytest (800+ server tests), Vitest (200 frontend tests), Playwright end-to-end checks |

---

## Getting started

### Requirements
- **Python 3.11–3.13** and **[uv](https://docs.astral.sh/uv/)**
- **Node.js 22+**, to build the chat page
- **[Ollama](https://ollama.com/)** (optional but recommended) for local models and photo reading
- A free **[Gemini API key](https://aistudio.google.com/apikey)**

### 1. Clone and install
```bash
git clone https://github.com/perarasu2713/jarvis-ai-chat.git
cd jarvis-ai-chat
uv sync
```

### 2. Build the chat page
```bash
cd frontend
npm install
npm run build
cd ..
```

### 3. Local models (optional)
```bash
ollama pull qwen2.5:3b      # fast local chat
ollama pull qwen2.5vl:3b    # reads photos and screenshots
```

### 4. Add your keys
Keys live in your home folder, never in the project.

**`~/.openjarvis/cloud-keys.env`**
```env
GEMINI_API_KEY=your-gemini-key
NIM_API_KEY=your-nvidia-key                 # optional, backup chat models
CLOUDFLARE_ACCOUNT_ID=your-account-id       # optional, best free pictures
CLOUDFLARE_API_TOKEN=your-workers-ai-token  # optional
POLLINATIONS_API_KEY=your-key               # optional, removes the watermark
```

**`~/.openjarvis/auth.env`** (see [`docs/auth.env.example`](docs/auth.env.example))
```env
GOOGLE_CLIENT_ID=your-client-id.apps.googleusercontent.com
GMAIL_ADDRESS=you@gmail.com
GMAIL_APP_PASSWORD=your-16-character-app-password
JARVIS_PUBLIC_URL=http://localhost:8000
```

### 5. Run
```bash
uv run jarvis serve --port 8000
```
Open **http://localhost:8000**, create an account and start chatting.

### Check picture generation
```bash
uv run python scripts/check_pictures.py
```
It prints which picture services work with your keys, without showing the keys.

---

## Try these

| Ask | What happens |
|---|---|
| `explain polymorphism in java` | Topic-by-topic explanation with an example |
| `explain DBMS normalization for 13 marks` | Full exam-style answer with headings |
| 🎤 `பைத்தான் என்றால் என்ன?` | Pure Tamil answer, spoken in Tamil |
| 📁 attach a project folder → `what is this folder about?` | Structure, purpose and how the code works |
| `now explain the login code` | Stays on the same folder |
| `generate a picture of a lighthouse at night, wide` | FLUX.2 picture with Open and Download |
| `make it look like a watercolour painting` | Same scene, new style |

---

## Project structure

```
src/openjarvis/server/
├── routes.py              # chat endpoint, model chain, answer shaping
├── answer_style.py        # question type, language, length and persona rules
├── fallback.py            # free model chain with mid-answer handover
├── accounts.py            # users, sessions, password reset
├── accounts_router.py     # sign up, sign in, Google, reset routes
├── chat_files.py          # file extraction, folder engine, BM25, follow-up memory
├── chat_files_router.py   # upload, folder and context endpoints
├── folder_local.py        # reads folders straight from disk
├── image_gen.py           # picture planner, engines, quality check
├── image_router.py        # /v1/images endpoints (owner-only)
├── voice.py               # 9-language text-to-speech chain
└── cloud_stt.py           # Gemini speech-to-text
frontend/src/
├── components/Chat/       # chat UI, input, messages, voice picker
├── lib/                   # API clients, folder upload, pictures, voice
└── pages/auth/            # login, register, reset password
tests/server/              # 800+ pytest tests
docs/WEB_APP_PROGRESS.md   # full change log of every version
```

---

## Testing

```bash
uv run pytest tests/server -q     # server tests
cd frontend && npx vitest run     # frontend tests
```
Every feature was also checked end to end in a real browser with Playwright, using stand-in model servers: sign-up and Google sign-in, voice in several languages, folder uploads of 5,900+ files, follow-up memory, model failover and picture generation.

---

## Privacy and security
- Passwords are hashed with **scrypt**; sessions use **HttpOnly** cookies.
- Each user's chats, files and pictures are checked against their account on every request.
- API keys stay in `~/.openjarvis/`, outside the repository, and are never sent to the browser or written to logs.
- Uploaded pages and documents are treated as untrusted content.
- AI-generated text is never run as a shell command.

---

## Roadmap
- [x] Public deployment with a [live demo](https://jarvis-ai-chat-k4q8.onrender.com)
- [ ] Picture editing from your own uploaded photos
- [ ] Shared chats and team workspaces
- [ ] Mobile-friendly install as an app (PWA)

---

## Acknowledgements
- Built on **[OpenJarvis](https://github.com/open-jarvis/OpenJarvis)** from Stanford (Apache License 2.0). The web chat experience, accounts, multilingual voice, folder engine, file memory, answer shaping and picture generation were added in this project.
- Picture models: **FLUX** by [Black Forest Labs](https://bfl.ai/), served by [Cloudflare Workers AI](https://developers.cloudflare.com/workers-ai/).
- Language models: [Google Gemini](https://ai.google.dev/), [NVIDIA NIM](https://build.nvidia.com/), [Ollama](https://ollama.com/).

## License
Released under the **Apache License 2.0**. See [LICENSE](LICENSE).

---

<div align="center">

**Built by [Perarasu M](https://github.com/perarasu2713)**
B.Tech Information Technology, St. Joseph's College of Engineering, Chennai

If you like this project, consider giving it a ⭐

</div>
