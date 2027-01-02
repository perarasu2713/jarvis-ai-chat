<div align="center">

# Jarvis AI

### A multilingual AI assistant that talks, reads your files and whole project folders, draws pictures and researches the web, all in one chat.

<p>
  <a href="https://jarvis-ai-chat-k4q8.onrender.com"><img src="https://img.shields.io/badge/Open%20the%20live%20demo-3B5BDB?style=for-the-badge" alt="Open the live demo"></a>
  <a href="#-getting-started"><img src="https://img.shields.io/badge/Run%20it%20yourself-0B7285?style=for-the-badge" alt="Run it yourself"></a>
  <a href="#-architecture"><img src="https://img.shields.io/badge/See%20how%20it%20works-5F3DC4?style=for-the-badge" alt="See how it works"></a>
</p>

<p>
  <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.11+">
  <img src="https://img.shields.io/badge/React-19-149ECA?style=flat-square&logo=react&logoColor=white" alt="React 19">
  <img src="https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/PostgreSQL-4169E1?style=flat-square&logo=postgresql&logoColor=white" alt="PostgreSQL">
  <img src="https://img.shields.io/badge/Docker-2496ED?style=flat-square&logo=docker&logoColor=white" alt="Docker">
  <img src="https://img.shields.io/badge/languages-9%20spoken-D6336C?style=flat-square" alt="languages 9 spoken">
  <img src="https://img.shields.io/badge/tests-1000%2B-2F9E44?style=flat-square" alt="tests 1000+">
  <img src="https://img.shields.io/badge/hosting%20cost-free-2F9E44?style=flat-square" alt="hosting cost free">
  <img src="https://img.shields.io/badge/license-Apache%202.0-1971C2?style=flat-square" alt="license Apache 2.0">
</p>

<a href="https://jarvis-ai-chat-k4q8.onrender.com"><img src="docs/screenshots/home-dark.png" alt="Jarvis home screen in the dark theme" width="100%"></a>

<sub>Live at <a href="https://jarvis-ai-chat-k4q8.onrender.com"><b>jarvis-ai-chat-k4q8.onrender.com</b></a>. Create a free account or continue with Google.</sub>

</div>

---

## 📌 Contents

| Explore | Build | Details |
|---|---|---|
| [Overview](#-overview) | [Architecture](#-architecture) | [Engineering highlights](#-engineering-highlights) |
| [Screenshots](#-screenshots) | [Tech stack](#-tech-stack) | [Security and privacy](#-security-and-privacy) |
| [Features](#-features) | [Getting started](#-getting-started) | [Testing](#-testing) |
| [Try these prompts](#-try-these-prompts) | [Deploy to the cloud](#-deploy-to-the-cloud) | [Build timeline](#-build-timeline) |

---

## 💡 Overview

Most chatbots answer typed questions in English and lose track of your files when the topic changes. Jarvis is a full web app built to behave more like a real assistant.

<table>
  <tr>
    <td width="33%" valign="top"><h3>🎤 Speaks 9 languages</h3>Ask aloud in Tamil, Hindi, Telugu, Malayalam and more. Jarvis answers in the same language, in a natural voice.</td>
    <td width="33%" valign="top"><h3>📁 Understands whole projects</h3>Attach a folder with thousands of files as one item, then ask follow-up questions about it.</td>
    <td width="33%" valign="top"><h3>🎨 Draws and checks pictures</h3>Describe a picture in any words. Jarvis plans it, draws it with FLUX.2, and double-checks the ones with words or exact numbers.</td>
  </tr>
  <tr>
    <td valign="top"><h3>🔎 Researches the web</h3>Deep Research searches the web, reads pages from several websites, and writes a clear answer with its sources.</td>
    <td valign="top"><h3>🔁 Switches models by itself</h3>If one free model fails or runs out of quota, the next continues the same answer.</td>
    <td valign="top"><h3>🔐 Keeps accounts separate</h3>Each person has their own account, chats, files and pictures, saved and restored on any device.</td>
  </tr>
</table>

**The whole live app runs on free plans,** from the language models to the server and database.

---

## 📸 Screenshots

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/chat-dark.png" alt="Structured answer with headings, a table and code"></td>
    <td width="50%"><img src="docs/screenshots/folder-dark.png" alt="Answering questions about a whole project folder"></td>
  </tr>
  <tr>
    <td align="center"><b>Answers shaped to the question</b><br>Headings, tables and code with copy buttons</td>
    <td align="center"><b>Whole folders as one item</b><br>Ask about the project, then go deeper</td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/screenshots/voice-languages.png" alt="Choosing the speaking language"></td>
    <td width="50%"><img src="docs/screenshots/chat-light.png" alt="Chat in the light theme"></td>
  </tr>
  <tr>
    <td align="center"><b>Voice in 9 languages</b><br>Detected automatically, or pick one</td>
    <td align="center"><b>Light and dark themes</b><br>Follows your system setting</td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/screenshots/login.png" alt="Sign in with email or Google"></td>
    <td width="50%"><img src="docs/screenshots/register.png" alt="Create an account"></td>
  </tr>
  <tr>
    <td align="center"><b>Sign in</b><br>Email and password, or Continue with Google</td>
    <td align="center"><b>Create an account</b><br>Live password checks</td>
  </tr>
</table>

---

## ✨ Features

### 💬 Chat that fits the question

- **The answer's shape and length follow the question.** A fact gets one clear line, a choice gets a pick with reasons, "difference between" gets a comparison table, and "explain for 13 marks" gets a full exam answer.
- **Remembers.** Jarvis knows the whole chat, however long it is, and finds what you said in earlier chats ("what did we discuss last week?", "when is my exam?"). It reads your own saved chats, so deleting a chat removes it from memory.
- **Looks up what changes.** Prices, news, results and who holds an office are checked on the web, even in normal chat.
- **The strongest free model** writes the long, detailed answers, with faster models as backup.
- **Code answers are complete:** runnable code, an explanation, a dry run and the complexity.
- **Steps only where they help.** Recipes and installation guides get numbered steps. Concepts are explained by topic.
- **Replies in your language,** including Tanglish and Hinglish.
- **Exact arithmetic.** Plain calculations are computed by the server, because language models get large multiplications wrong.
- **Rich formatting:** Markdown, tables, syntax highlighting and LaTeX maths.

### 🎤 Voice in 9 languages

<p>
  <img src="https://img.shields.io/badge/English-364FC7?style=flat-square" alt="English">
  <img src="https://img.shields.io/badge/%E0%AE%A4%E0%AE%AE%E0%AE%BF%E0%AE%B4%E0%AF%8D%20Tamil-C92A2A?style=flat-square" alt="தமிழ் Tamil">
  <img src="https://img.shields.io/badge/%E0%A4%B9%E0%A4%BF%E0%A4%A8%E0%A5%8D%E0%A4%A6%E0%A5%80%20Hindi-E8590C?style=flat-square" alt="हिन्दी Hindi">
  <img src="https://img.shields.io/badge/%E0%B4%AE%E0%B4%B2%E0%B4%AF%E0%B4%BE%E0%B4%B3%E0%B4%82%20Malayalam-2B8A3E?style=flat-square" alt="മലയാളം Malayalam">
  <img src="https://img.shields.io/badge/%E0%B0%A4%E0%B1%86%E0%B0%B2%E0%B1%81%E0%B0%97%E0%B1%81%20Telugu-0B7285?style=flat-square" alt="తెలుగు Telugu">
  <img src="https://img.shields.io/badge/%E0%B2%95%E0%B2%A8%E0%B3%8D%E0%B2%A8%E0%B2%A1%20Kannada-A61E4D?style=flat-square" alt="ಕನ್ನಡ Kannada">
  <img src="https://img.shields.io/badge/%E0%A6%AC%E0%A6%BE%E0%A6%82%E0%A6%B2%E0%A6%BE%20Bengali-5F3DC4?style=flat-square" alt="বাংলা Bengali">
  <img src="https://img.shields.io/badge/%E0%A4%AE%E0%A4%B0%E0%A4%BE%E0%A4%A0%E0%A5%80%20Marathi-D9480F?style=flat-square" alt="मराठी Marathi">
  <img src="https://img.shields.io/badge/%E0%AA%97%E0%AB%81%E0%AA%9C%E0%AA%B0%E0%AA%BE%E0%AA%A4%E0%AB%80%20Gujarati-1864AB?style=flat-square" alt="ગુજરાતી Gujarati">
</p>

- **Gemini speech-to-text** writes each language in its own script.
- **Natural neural voices** from Edge TTS, with gTTS and the browser's own voice as backups.
- **Speaks only when spoken to.** Typed questions stay silent, and mic questions are answered aloud.
- **Made for listening:** short spoken paragraphs, and code is never read aloud.

### 📁 Files, photos and whole folders

- **Many formats:** PDF, Word, PowerPoint, Excel, OpenDocument, EPUB, CSV, JSON, notebooks, source code, web pages, ZIP archives and photos.
- **Whole folders as one item,** up to 6,000 files. `node_modules`, build output and binaries are skipped.
- **Accurate follow-ups.** Questions stay on the files the last answer used. Naming a file or folder switches to it.
- **General questions stay general.** "What is TCP?" never drags your project into the answer.
- **Real counts.** Jarvis reports exact file numbers and says what was skipped.

### 🎨 Picture generation

- **Ask naturally,** in any language: *"draw a dragon over Chennai at sunset, wide"*.
- **Gemini plans the picture.** It keeps every colour, count, position and piece of text, and picks the shape and number of pictures.
- **FLUX.2 draws it,** with automatic backups when a daily limit runs out.
- **Gemini checks pictures with words or exact numbers.** A weak match is redrawn once, with the missing details stressed.
- **Edit by talking:** "make it blue", "add a hat", "now at night".

### 🔎 Deep Research

- **Plans** three to five precise searches, using the conversation so follow-up questions work.
- **Filters** out results that aren't about the topic, and favours official and trusted websites.
- **Reads the pages,** not just the search summaries, and keeps the passages that matter.
- **Cross-checks** key figures with an official or second source, and searches again for anything missing.
- **Lists its sources** under the answer, so you can open and check them.
- **Checks its figures.** Every cited number is compared with the pages it came from, and one that no page confirms is rewritten or left out.

### 👤 Accounts that follow you

- Sign up with email and password, or use **Continue with Google**.
- **Reset a forgotten password** with a 6-digit code sent by email.
- Chats, files and pictures are kept in the database, so they come back on any device and after a server restart.
- A welcome by name on the first sign-in of each day.

---

## 🪄 Try these prompts

Open the **[live demo](https://jarvis-ai-chat-k4q8.onrender.com)** and paste one in:

| Ask | What you get |
|---|---|
| `explain polymorphism in java` | An explanation by topic, with an example |
| `explain DBMS normalization for 13 marks` | A full exam-style answer with headings |
| 🎤 `பைத்தான் என்றால் என்ன?` | An answer in Tamil, spoken aloud |
| 📁 Attach a project, then `what is this folder about?` | Its purpose, structure and how the code works |
| `now explain the login code` | A follow-up on the same project |
| `generate a picture of a lighthouse at night, wide` | A FLUX.2 picture to open or download |
| `make it look like a watercolour painting` | The same scene in a new style |
| 🔎 Deep Research: `compare solar and wind power in India` | A researched answer with web sources |

---

## 🔭 Architecture

```mermaid
flowchart TB
    U([Visitor on phone or laptop]) -->|HTTPS| FE

    subgraph APP[Docker container on Render]
        FE[React and TypeScript chat page] --> API[FastAPI server]
        API --> SEC[Accounts, sessions and fair-use limits]
        API --> STYLE[Answer shaping and language]
        API --> FILES[File and folder engine with BM25 search]
        API --> PIC[Picture planner and checker]
        API --> VOICE[Speech in and out]
        API --> WEB[Deep Research]
    end

    SEC --> DB[(Neon PostgreSQL)]
    FILES --> DB
    PIC --> DB
    SEC --> MAIL[Gmail through Google Apps Script]
    SEC --> GOOGLE[Google sign-in]
    STYLE --> CHAIN{{Model chain}}
    FILES --> CHAIN
    WEB --> CHAIN
    WEB --> DDG[Tavily web search]
    CHAIN --> G[Google Gemini]
    CHAIN --> N[NVIDIA NIM]
    PIC --> CF[Cloudflare Workers AI, FLUX.2]
    VOICE --> TTS[Gemini speech-to-text, Edge TTS]
```

### How an answer survives a model failure

```mermaid
sequenceDiagram
    actor User
    participant J as Jarvis
    participant G as Gemini
    participant N as NVIDIA NIM
    User->>J: Asks a question
    J->>G: Sends the prompt
    G-->>J: Streams the first half
    G--xJ: Quota runs out
    J->>N: Sends the question and the half-written answer
    N-->>J: Continues from the same sentence
    J-->>User: Shows one continuous answer
```

### How Deep Research works

```mermaid
flowchart LR
    Q[Question and<br>chat so far] --> P[Plan 3 to 5<br>searches]
    P --> S[Search<br>in parallel]
    S --> F[Drop off-topic<br>results]
    F --> R[Read pages from<br>different websites]
    R --> G{Confirmed by an<br>official source?}
    G -->|Not yet| S
    G -->|Yes| W[Write the answer<br>in the right form]
    W --> C[Check figures<br>against the sources]
```

### How a picture is made

```mermaid
flowchart LR
    A[Request in any language] --> B[Gemini plans the prompt, shape and count]
    B --> C[FLUX.2 on Cloudflare draws it]
    C --> D{Gemini checks it<br>against the request}
    D -->|Good match| E[Picture in the chat]
    D -->|Weak match| F[Redraw once, stressing<br>the missing details]
    F --> E
```

---

## 🧩 Tech stack

**Languages**

<p>
  <img src="https://img.shields.io/badge/Python-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python">
  <img src="https://img.shields.io/badge/TypeScript-3178C6?style=for-the-badge&logo=typescript&logoColor=white" alt="TypeScript">
  <img src="https://img.shields.io/badge/HTML5-E34F26?style=for-the-badge&logo=html5&logoColor=white" alt="HTML5">
  <img src="https://img.shields.io/badge/CSS-663399?style=for-the-badge&logo=css&logoColor=white" alt="CSS">
  <img src="https://img.shields.io/badge/PowerShell-5391FE?style=for-the-badge" alt="PowerShell">
  <img src="https://img.shields.io/badge/Shell-2E7D32?style=for-the-badge&logo=gnubash&logoColor=white" alt="Shell">
</p>

**Frontend**

<p>
  <img src="https://img.shields.io/badge/React%2019-149ECA?style=for-the-badge&logo=react&logoColor=white" alt="React 19">
  <img src="https://img.shields.io/badge/Vite-7C3AED?style=for-the-badge&logo=vite&logoColor=white" alt="Vite">
  <img src="https://img.shields.io/badge/Tailwind%20CSS-0891B2?style=for-the-badge&logo=tailwindcss&logoColor=white" alt="Tailwind CSS">
  <img src="https://img.shields.io/badge/React%20Router-CA4245?style=for-the-badge&logo=reactrouter&logoColor=white" alt="React Router">
  <img src="https://img.shields.io/badge/Zustand-5C4033?style=for-the-badge" alt="Zustand">
  <img src="https://img.shields.io/badge/Motion-D6336C?style=for-the-badge" alt="Motion">
  <img src="https://img.shields.io/badge/KaTeX-2F7D32?style=for-the-badge" alt="KaTeX">
  <img src="https://img.shields.io/badge/Markdown-24292F?style=for-the-badge&logo=markdown&logoColor=white" alt="Markdown">
  <img src="https://img.shields.io/badge/Lucide-E0524F?style=for-the-badge&logo=lucide&logoColor=white" alt="Lucide">
  <img src="https://img.shields.io/badge/PWA-5A0FC8?style=for-the-badge&logo=pwa&logoColor=white" alt="PWA">
</p>

**Backend and data**

<p>
  <img src="https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/Uvicorn-2F4858?style=for-the-badge" alt="Uvicorn">
  <img src="https://img.shields.io/badge/Pydantic-E92063?style=for-the-badge&logo=pydantic&logoColor=white" alt="Pydantic">
  <img src="https://img.shields.io/badge/HTTPX-1F6FEB?style=for-the-badge" alt="HTTPX">
  <img src="https://img.shields.io/badge/PostgreSQL-4169E1?style=for-the-badge&logo=postgresql&logoColor=white" alt="PostgreSQL">
  <img src="https://img.shields.io/badge/SQLite-003B57?style=for-the-badge&logo=sqlite&logoColor=white" alt="SQLite">
  <img src="https://img.shields.io/badge/BM25%20search-495057?style=for-the-badge" alt="BM25 search">
</p>

**AI models and services**

<p>
  <img src="https://img.shields.io/badge/Google%20Gemini-8E75B2?style=for-the-badge&logo=googlegemini&logoColor=white" alt="Google Gemini">
  <img src="https://img.shields.io/badge/NVIDIA%20NIM-5E9200?style=for-the-badge&logo=nvidia&logoColor=white" alt="NVIDIA NIM">
  <img src="https://img.shields.io/badge/Ollama-24292F?style=for-the-badge&logo=ollama&logoColor=white" alt="Ollama">
  <img src="https://img.shields.io/badge/Qwen2.5-3B3BFF?style=for-the-badge&logo=qwen&logoColor=white" alt="Qwen2.5">
  <img src="https://img.shields.io/badge/FLUX.2-212529?style=for-the-badge" alt="FLUX.2">
  <img src="https://img.shields.io/badge/Workers%20AI-D9661A?style=for-the-badge&logo=cloudflareworkers&logoColor=white" alt="Workers AI">
  <img src="https://img.shields.io/badge/Pollinations-C2255C?style=for-the-badge" alt="Pollinations">
  <img src="https://img.shields.io/badge/Edge%20TTS-0078D4?style=for-the-badge" alt="Edge TTS">
  <img src="https://img.shields.io/badge/gTTS-4285F4?style=for-the-badge&logo=googletranslate&logoColor=white" alt="gTTS">
  <img src="https://img.shields.io/badge/Kokoro-7048E8?style=for-the-badge" alt="Kokoro">
  <img src="https://img.shields.io/badge/Tavily%20search-C2410C?style=for-the-badge" alt="Tavily search">
</p>

**Cloud and delivery**

<p>
  <img src="https://img.shields.io/badge/Docker-2496ED?style=for-the-badge&logo=docker&logoColor=white" alt="Docker">
  <img src="https://img.shields.io/badge/Render-24292F?style=for-the-badge&logo=render&logoColor=white" alt="Render">
  <img src="https://img.shields.io/badge/Neon-0B7A5B?style=for-the-badge&logo=neon&logoColor=white" alt="Neon">
  <img src="https://img.shields.io/badge/Google%20Cloud-4285F4?style=for-the-badge&logo=googlecloud&logoColor=white" alt="Google Cloud">
  <img src="https://img.shields.io/badge/Apps%20Script-3367D6?style=for-the-badge&logo=googleappsscript&logoColor=white" alt="Apps Script">
  <img src="https://img.shields.io/badge/Gmail-D93025?style=for-the-badge&logo=gmail&logoColor=white" alt="Gmail">
  <img src="https://img.shields.io/badge/UptimeRobot-2B8A3E?style=for-the-badge" alt="UptimeRobot">
  <img src="https://img.shields.io/badge/Tailscale-242424?style=for-the-badge&logo=tailscale&logoColor=white" alt="Tailscale">
  <img src="https://img.shields.io/badge/Git-F03C2E?style=for-the-badge&logo=git&logoColor=white" alt="Git">
  <img src="https://img.shields.io/badge/GitHub-181717?style=for-the-badge&logo=github&logoColor=white" alt="GitHub">
</p>

**Quality**

<p>
  <img src="https://img.shields.io/badge/pytest-0A7BB0?style=for-the-badge&logo=pytest&logoColor=white" alt="pytest">
  <img src="https://img.shields.io/badge/Vitest-3F7D20?style=for-the-badge&logo=vitest&logoColor=white" alt="Vitest">
  <img src="https://img.shields.io/badge/Playwright-2D8A4E?style=for-the-badge" alt="Playwright">
  <img src="https://img.shields.io/badge/Ruff-3A3A3A?style=for-the-badge&logo=ruff&logoColor=D7FF64" alt="Ruff">
  <img src="https://img.shields.io/badge/uv-A83DB0?style=for-the-badge&logo=uv&logoColor=white" alt="uv">
  <img src="https://img.shields.io/badge/Node.js-3C873A?style=for-the-badge&logo=nodedotjs&logoColor=white" alt="Node.js">
  <img src="https://img.shields.io/badge/npm-CB3837?style=for-the-badge&logo=npm&logoColor=white" alt="npm">
</p>

<details>
<summary><b>What each one does</b></summary>

<br>

| Area | Technology | Used for |
|---|---|---|
| **Frontend** | React 19, TypeScript, Vite | The chat app |
| | Tailwind CSS, Motion, Lucide | Design, animation and icons |
| | Zustand, React Router | App state and pages |
| | React Markdown, KaTeX, highlight.js | Formatted answers, maths and code |
| **Backend** | Python, FastAPI, Uvicorn, Pydantic | API and streaming answers |
| | HTTPX | Calls to the AI services |
| | pdfplumber, pypdfium2, python-docx, Pillow | Reading documents and photos |
| | BM25 search | Finding the right part of a file or folder |
| **Data** | Neon PostgreSQL | Accounts, chats, files and pictures online |
| | SQLite | The same data when run on a laptop |
| **Chat models** | Google Gemini Flash Lite | First choice for answers, photos and speech-to-text |
| | NVIDIA NIM (Nemotron) | Backup for chat and photos |
| | Ollama (Qwen2.5, Qwen2.5-VL) | Local and private models on a laptop |
| **Pictures** | Cloudflare Workers AI | FLUX.2 [klein] 9B and 4B, FLUX.1 [schnell] |
| | Pollinations | Last backup |
| **Voice** | Edge TTS, gTTS, Kokoro, Web Speech API | Spoken answers, each backing up the one before |
| **Research** | Tavily | Web search and page text for Deep Research |
| | DuckDuckGo, Wikipedia | Backups when Tavily is unavailable |
| **Accounts** | scrypt, HttpOnly cookies | Passwords and sessions |
| | Google Identity Services | Continue with Google |
| | Google Apps Script, Gmail | Password-reset emails |
| **Cloud** | Docker, Render | Builds and runs the live app on every push |
| | UptimeRobot | Checks the site every 5 minutes and keeps it awake |
| | Tailscale Funnel | Optional public link to a laptop |
| **Testing** | pytest, Vitest, Playwright | Server, frontend and real-browser tests |

</details>

---

## 🏆 Engineering highlights

Real problems that came up while building this, and how they were solved:

| Problem | Solution |
|---|---|
| Free models run out of quota, sometimes mid-answer | A model chain hands the half-written answer to the next model, which continues from the same sentence |
| A large folder contains almost every word, so unrelated questions matched it | Folders are used only when they're named, just attached or already being discussed |
| A 5,900-file project was too big to upload from a browser | On a laptop, folders are read straight from disk. Online, they're trimmed in the browser and sent in parts |
| The free server has 512 MB of memory and erases its disk on restart | Memory-capped caches, no local models online, and everything important kept in PostgreSQL |
| Render's free plan blocks email ports | A small Google Apps Script sends the email over HTTPS |
| Password-reset emails with a link didn't reach other people's inboxes | The email now carries a 6-digit code and no link |
| Research results about "DeepSeek" came back for "deep neural network", and cloud servers were blocked by the search site | A search service made for AI agents, a relevance filter, and a check of every cited figure |
| A public link could have exposed the owner's own data | Visitors get chat features only, with no access to the owner's memory, tools or connected accounts |
| Language models get large multiplications wrong | Plain arithmetic is computed exactly by the server |

---

## 🚀 Getting started

### Requirements

- **Python 3.11 to 3.13** and **[uv](https://docs.astral.sh/uv/)**
- **Node.js 22.22 or newer**
- **[Ollama](https://ollama.com/)** for local models ([or run without it](#run-without-ollama))
- A free **[Gemini API key](https://aistudio.google.com/apikey)**

### 1. Clone and install

```bash
git clone https://github.com/perarasu2713/jarvis-ai-chat.git
cd jarvis-ai-chat
uv sync --extra server --extra inference-google
uv pip install edge-tts gTTS av pillow pypdfium2 pdfplumber python-docx ddgs
```

### 2. Build the chat page

```bash
npm install -g npm@11.19.0
cd frontend
npm ci --ignore-scripts
npm run build
cd ..
```

### 3. Get the local models

```bash
ollama pull qwen2.5:3b      # chat
ollama pull qwen2.5vl:3b    # photos and screenshots
```

### 4. Add your keys

Keys live in your home folder, never in the project. Only the Gemini key is needed to start.

**`~/.openjarvis/cloud-keys.env`**

```env
GEMINI_API_KEY=your-gemini-key

# Optional: backup chat models
NIM_API_KEY=your-nvidia-key

# Optional: best free pictures
CLOUDFLARE_ACCOUNT_ID=your-account-id
CLOUDFLARE_API_TOKEN=your-workers-ai-token

# Optional: 1,000 free web searches a month for Deep Research
TAVILY_API_KEY=your-tavily-key
```

<details>
<summary><b>Optional: Google sign-in and password-reset emails</b></summary>

<br>

Create **`~/.openjarvis/auth.env`** (see [`docs/auth.env.example`](docs/auth.env.example)):

```env
GOOGLE_CLIENT_ID=your-client-id.apps.googleusercontent.com
GMAIL_ADDRESS=you@gmail.com
GMAIL_APP_PASSWORD=your-16-character-app-password
JARVIS_PUBLIC_URL=http://localhost:8000
```

</details>

### 5. Run

```bash
uv run --no-sync jarvis serve --port 8000
```

Open **http://localhost:8000** and create an account. The first account becomes the owner.

<a id="run-without-ollama"></a>
<details>
<summary><b>Run without Ollama</b></summary>

<br>

Create **`~/.openjarvis/config.toml`**:

```toml
[engine]
default = "cloud"

[intelligence]
default_model = "gemini-flash-lite-latest"
```

Then set the key in the same terminal before running step 5:

```bash
export GEMINI_API_KEY=your-gemini-key      # macOS and Linux
$env:GEMINI_API_KEY = "your-gemini-key"    # Windows PowerShell
```

</details>

---

## 🌐 Deploy to the cloud

The live demo runs from this repository on free plans. Every push to `main` is built and deployed automatically.

```mermaid
flowchart LR
    A[git push] --> B[GitHub]
    B --> C[Render builds<br>the Dockerfile]
    C --> D[Health check<br>on /healthz]
    D --> E([Live site])
    E <--> F[(Neon PostgreSQL)]
    M[UptimeRobot] -->|every 5 minutes| E
```

1. Create a free PostgreSQL database on **[Neon](https://neon.com)** and copy its connection string.
2. On **[Render](https://render.com)**, create a **Web Service** from this repository:

   | Setting | Value |
   |---|---|
   | Language | Docker |
   | Dockerfile path | `./deploy/render/Dockerfile` |
   | Health check path | `/healthz` |
   | Instance type | Free |

3. Add the environment variables:

   | Variable | Needed | Purpose |
   |---|---|---|
   | `DATABASE_URL` | Yes | Neon connection string |
   | `GEMINI_API_KEY` | Yes | Chat, photos, speech and picture planning |
   | `JARVIS_OWNER_EMAIL` | Recommended | The Google account that gets owner access |
   | `GOOGLE_CLIENT_ID` | Recommended | Continue with Google, which the owner needs to sign in |
   | `NIM_API_KEY` | Optional | Backup chat models |
   | `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN` | Optional | FLUX.2 pictures |
   | `TAVILY_API_KEY` | Recommended | Web search for Deep Research ([free key](https://app.tavily.com)) |
   | `GMAIL_RELAY_URL`, `GMAIL_RELAY_SECRET` | Optional | Password-reset emails ([script and setup](deploy/render/gmail-relay.gs)) |

4. Deploy, then add the site's address to your Google client's **Authorized JavaScript origins**.

> [!NOTE]
> **Limits of the live demo:** 20 MB per file, and for each visitor 40 messages an hour, 10 pictures a day and 10 web-researched answers a day. Local Ollama models and Private mode are available only when you run Jarvis yourself.

---

## 🔐 Security and privacy

- **Passwords** are hashed with scrypt and never stored as text.
- **Sessions** use HttpOnly cookies, and changing a password signs out every device.
- **Every request** for a chat, file or picture is checked against the signed-in account.
- **Reset codes** work once, expire after 30 minutes and allow a limited number of tries.
- **Memory is private.** Each person's earlier chats are searched only for that person.
- **Visitors are separated from the owner.** They can't reach the owner's memory, settings, tools or connected accounts.
- **Keys stay out of the repository,** and are never sent to the browser.
- **Uploaded files and web pages** are treated as untrusted content, and Deep Research can only open public websites.
- **Fair-use limits** protect the live demo from abuse.
- **Private mode** keeps file questions on local models when you run Jarvis on your own computer.

---

## 🧪 Testing

| Suite | Covers |
|---|---|
| **900+ server tests** (pytest) | Accounts, privacy, files, voice, pictures, model switching |
| **240+ frontend tests** (Vitest) | Chat logic, uploads, pictures, voice |
| **Browser checks** (Playwright) | Sign-up, password reset, voice, folders, pictures and recovery after a server wipe, using stand-in AI services |

```bash
# Server
uv sync --inexact --extra server --extra inference-google --extra dev
uv run --no-sync pytest tests/server -q

# Frontend
cd frontend && npx vitest run
```

A few server tests need internet access.

---

## 📂 Project structure

```text
jarvis-ai-chat/
├── src/openjarvis/server/
│   ├── routes.py             # chat, model chain, answer shaping
│   ├── answer_style.py       # question type, language and length
│   ├── fallback.py           # model switching in the middle of an answer
│   ├── accounts.py           # users, sessions, SQLite and PostgreSQL
│   ├── accounts_router.py    # sign-up, sign-in, Google, password reset
│   ├── public_access.py      # visitor permissions and fair-use limits
│   ├── chat_files.py         # file reading, folder engine, BM25 search
│   ├── folder_local.py       # reads folders straight from disk
│   ├── image_gen.py          # picture planner, engines and checker
│   ├── web_research.py       # Deep Research: plan, read, write, check
│   ├── web_search.py         # web search services and safe page reading
│   ├── voice.py              # speech in 9 languages
│   ├── cloud_stt.py          # Gemini speech-to-text
│   └── quick_math.py         # exact arithmetic
├── frontend/src/
│   ├── components/Chat/      # chat, input, messages, voice picker
│   ├── lib/                  # API clients, uploads, pictures, voice
│   └── pages/auth/           # sign-in, sign-up, password reset
├── deploy/render/            # Dockerfile, start script, email relay
├── scripts/                  # picture check, cloud setup, laptop link
├── tests/server/             # server tests
└── docs/WEB_APP_PROGRESS.md  # the full change log
```

---

## 📅 Build timeline

| Date | Milestone |
|---|---|
| **15 Dec 2026** | File, photo and folder attachments, the model chain, Private mode and the new interface |
| **16 Dec** | Answers shaped to the question, and model switching the reader never notices |
| **17 Dec** | Accounts, Google sign-in and password reset |
| **18 to 20 Dec** | Voice in 9 languages, faster speech and natural spoken paragraphs |
| **20 to 21 Dec** | Large folders in parts, and folders read straight from disk |
| **By 24 Dec** | Accurate file memory, and picture generation with FLUX.2 and self-checking |
| **2 Jan 2027** | Public cloud launch with PostgreSQL, visitor privacy, web research and reset codes |

The full history is in [`docs/WEB_APP_PROGRESS.md`](docs/WEB_APP_PROGRESS.md).

---

## 🎯 Roadmap

- [x] Voice in 9 languages
- [x] Whole-folder understanding with follow-up memory
- [x] Picture generation with self-checking
- [x] Public deployment with a [live demo](https://jarvis-ai-chat-k4q8.onrender.com)
- [ ] Email verification at sign-up
- [ ] Editing your own uploaded photos
- [ ] Shared chats and team workspaces

---

## 🙏 Acknowledgements

Jarvis AI is built on **[OpenJarvis](https://github.com/open-jarvis/OpenJarvis)**, the open-source project from Stanford.

| From OpenJarvis | Added in this project |
|---|---|
| The core server, model engines, agents and the original web interface | Accounts, 9-language voice, the file and folder engine, file memory, answer shaping, model switching mid-answer, picture generation, web research, visitor privacy, the redesigned interface and the cloud deployment |

Thanks also to [Google Gemini](https://ai.google.dev/), [NVIDIA NIM](https://build.nvidia.com/), [Ollama](https://ollama.com/), [Black Forest Labs](https://bfl.ai/) for FLUX, [Cloudflare Workers AI](https://developers.cloudflare.com/workers-ai/), [Render](https://render.com) and [Neon](https://neon.com).

## 📄 License

Released under the **Apache License 2.0**. See [LICENSE](LICENSE).

---

<div align="center">

### Built by Perarasu M

B.Tech Information Technology, St. Joseph's College of Engineering, Chennai

<p>
  <a href="https://jarvis-ai-chat-k4q8.onrender.com"><img src="https://img.shields.io/badge/Live%20demo-3B5BDB?style=for-the-badge" alt="Live demo"></a>
  <a href="https://github.com/perarasu2713"><img src="https://img.shields.io/badge/GitHub-181717?style=for-the-badge&logo=github&logoColor=white" alt="GitHub"></a>
  <a href="https://perarasu-portfolio.vercel.app"><img src="https://img.shields.io/badge/Portfolio-5F3DC4?style=for-the-badge" alt="Portfolio"></a>
</p>

If you like this project, please give it a ⭐

</div>
