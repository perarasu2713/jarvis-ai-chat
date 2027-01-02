# OpenJarvis web app: progress

Start: Ollama running → `uv run --no-sync jarvis serve --port 8000` → http://127.0.0.1:8000
(port 8000 serves the prebuilt page in `src/openjarvis/server/static`; rebuild it with
`npm run build` in `frontend/` after changing the frontend).

## Feature 1 (2026-12-15): file attachments in chat + faster answers

**Attach** (paperclip / folder button / drag-and-drop / paste a screenshot): PDF, Word,
PowerPoint, Excel, OpenDocument, EPUB, old .doc/.xls/.ppt (best effort), any text or code
file, web pages, JSON, CSV, notebooks, .zip archives and whole folders, and photos.

- Server: `server/chat_files.py` (extraction + storage in `~/.openjarvis/chat_files` +
  retrieval), `server/chat_files_router.py` (`/v1/chat-files`, `/context`, GET/DELETE).
  Office formats are read from their zipped XML with the standard library (no new
  packages); PDF uses the existing pdfplumber dependency (page numbers, tables).
- Photos: a local Ollama vision model (first installed of qwen2.5vl, gemma3,
  llama3.2-vision, minicpm-v, llava, moondream...) transcribes all visible text and
  describes the image. Without one, the chip warns and says which `ollama pull` to run.
- Answering: files ≤ 14,000 characters go whole; bigger ones send the best-matching
  chunks (BM25 + exact phrases/numbers + "page N" mentions); summary questions get chunks
  spread over the whole file. The model is told to answer only from the files and to
  cite file + page/slide/sheet.
- Attachments belong to a chat (kept in the browser across reloads) and every later
  question in that chat uses them.

**Speed**: the chat used to go through the server's orchestrator agent, whose tool
descriptions made ~18,000 input tokens for "hi" (30-40 s on qwen2.5:3b / RTX 3050).
New optional request field `direct` skips the agent. The page sends it when ⚡ Fast is
on (default) and the question doesn't look like it needs tools (web, news, weather,
calculations, code execution, mail/calendar), and always for questions about files.
Old clients and Fast-off behave exactly as before.

Evidence: `tests/server/test_chat_files.py` (11: every format, retrieval, routes,
`direct` skips the agent while old requests still use it); `frontend/src/lib/chatFiles.test.ts`;
all 173 frontend tests and 542 server tests pass (2 connector tests need internet the
sandbox blocks). Real-browser run against the real server and built page: attached a PDF
+ .docx, asked "What is the invoice total?" → answered from page 2 with a 466-character
prompt; a folder upload kept sub-paths; "hello there" went direct, "what is today's news"
still went to the agent.

Not testable here: a real vision model, real Ollama speed on the laptop.

### Fix (2026-12-15): "summarize my resume" → "please provide the text"

Live: EY_RESUME.pdf attached fine, the answer came by the fast path (17 s), but the
model asked for the resume text. Two causes handled:
1. PDFs whose text layer is unusable (designed resumes: `(cid:NN)` font codes, outlined
   fonts, scans). `unreadable()` detects it; then the second reader (pypdfium2, installed
   with pdfplumber), then the pages are rendered and read by the vision model; otherwise
   a clear warning says to `ollama pull qwen2.5vl:3b`.
2. Small models ignore a separate instruction message in a long chat. The file text now
   goes in the same user message as the question, with only the last 4 messages of
   history (also faster).
Clicking a file chip opens `/v1/chat-files/{id}/text`: exactly what was read, page by page.
Verified with the real `jarvis serve` (security on, default config) + a recording fake
Ollama + real Chromium: in a chat with history, "summarize my resume" reached the model
with both PDF pages right above the question; whole request 1,079 characters.
Tests: test_chat_files.py 15 passed; server 546 passed (2 need internet); frontend 173 passed.

### Fix (2026-12-15): images answered "there is no text in the image"

The image was described once at upload, text-first, and qwen2.5:3b (which can't see)
answered from that. Now: a structured upload description (SUMMARY / PEOPLE / OBJECTS /
SCENE / TEXT / DETAILS); a JPEG copy is kept (`<id>.jpg`); for every question the vision
model looks at the image again WITH the question (`FileStore.look`, `ASK_IMAGE_PROMPT`)
and its answer is put first in that file's text. People are described fully but not
identified from faces. Without a vision model the context tells the user to
`ollama pull qwen2.5vl:3b`. The page shows "Looking at your image…" meanwhile.
Verified: real `jarvis serve` + fake Ollama with qwen2.5vl:3b + Chromium: upload →
description call; "Can you analyze the image who is in it?" → vision call with the image
and the question → its answer reached the chat model. test_chat_files.py 18 passed;
server 549 passed (2 need internet); frontend 173 passed.

### Fix (2026-12-15): slow image uploads; image "stuck" above the box and re-checked for every question

- Upload: top-level images are no longer described at upload (`Extractor._image(lazy=True)`);
  only a JPEG copy is kept and a quick check warns when no vision model is installed.
  Upload of a photo: 0.2 s (was the vision model's 10-30 s).
- After the first question the chips leave the box (sent files live in the chat, shown on
  the message). `pick_files()` decides per question: files just attached (`force`), files
  the question mentions (image/photo/file/resume/pdf/slide...), files sharing distinctive
  words with the question, or a short follow-up with a pointing word (he/she/it/this/
  wearing/holding...). The vision model runs only for image questions. Unrelated questions
  get no file context (fast chat). The prompt also tells the model to ignore files that
  aren't relevant. The "Looking at your image…" notice only shows if the server takes >0.9 s.
Verified in Chromium with the real server + fake Ollama: upload 0.2 s with 0 vision calls;
"who is in it?" → looked; "what is he wearing?" → looked; "explain object oriented
programming in java" → no files, no vision call; "describe the photo again" → looked.
Tests: test_chat_files.py 28 passed; server 559 passed (2 need internet); frontend 173 passed.

### Fix (2026-12-15): no pop-up, faster image answers, professional formatting

- No pop-up: the "Looking at your image… / Reading your files…" toast is gone. The file
  lookup now runs after the reply bubble appears, so only the chat's normal typing
  indicator shows.
- Faster image answers:
  - Right after upload the vision model describes the picture in a background thread
    (`FileStore._start_describe`), saved into the file (`ChatFile.description`). The upload
    itself still returns at once.
  - General questions ("describe the image", "what is in this photo", "explain me about the
    above image") are answered from that description, with no new vision call
    (`_GENERAL_IMAGE_Q`). If the description is still being made, they wait for it.
  - Specific questions ("what is he wearing?") ask the vision model once.
  - When only pictures are asked about, `/v1/chat-files/context` returns `answer` and the
    page shows the vision model's answer directly, with no second (chat) model. On a 4 GB
    GPU this avoids swapping models in and out.
  - The vision model is kept loaded for 30 min (`keep_alive`).
- Professional answers:
  - The image prompts now ask for Markdown: a direct first line, then ## headings, **bold**,
    bullet points, never inventing details, and no identifying people from faces.
  - Fast (direct) chat answers get `ANSWER_STYLE` added to the existing OpenJarvis identity
    prompt: short answers for simple questions; for explanations, headings, bold key terms,
    lists, tables, code blocks and a summary. Non-direct (agent) requests are unchanged.
- Verified in Chromium with the real server and a fake Ollama (vision answers take 3 s):
  - upload: 0.2 s;
  - "describe the image": 0.7 s, 0 new vision calls;
  - "what is he wearing?": 3.7 s, 1 vision call;
  - "explain OOP in java": chat model with style rules, no vision call;
  - "explain me about the above image": 0.8 s, 0 vision calls;
  - no pop-up at any point; headings and bold render in the chat.
- Tests: test_chat_files.py 39 passed; server 549 passed (connector tests need internet);
  frontend 173 passed; tsc and ruff clean.

### Fix (2026-12-15): speed (two answers per image question, model swaps, free cloud)

The user's log showed image questions taking 38–63 s with two answers each ("multi"):
the chat had two copies of the same screenshot, and both were looked at one after the
other. "ok thank you" took 14.5 s because the 4 GB GPU had to swap the vision model and
the chat model.
- `latest_images_only()`: repeated copies of the same picture are looked at once. With
  several pictures only the newest is used, unless the question asks for more ("both",
  "all images", "compare", "first", a file name...).
- The local vision model gets the picture at 1024 px (`LOCAL_VISION_SIDE`), which is less
  work for the GPU; keep_alive is now 10 min.
- More general questions reuse the description made at upload ("explain clearly what is in
  the image", "give me an overview of the image").
- Free cloud (opt-in), using the Cloud Models tab that already exists:
  - with a Gemini model chosen, images are answered by that Gemini model
    (`gemini_image`, key from the Cloud Models tab, sent in a header, never in the URL);
  - the upload skips the local pre-look;
  - with a local model chosen, pictures stay on the computer as before.
- Backup: if a cloud model fails before its first word (free limit 429, no internet),
  `_cloud_with_local_backup` answers with the local chat model and says so in one line.
  Image looks do the same.
- Verified in Chromium with the real server and a fake Ollama, same picture uploaded twice:
  - "what is in the image": 0.8 s, one answer;
  - "explain clearly…": one answer, one vision call (was two);
  - "ok thank you": 0.9 s.
- Tests: test_chat_files.py 47 passed; server 555 passed (connector tests need internet);
  frontend 173 passed.
- Gemini itself couldn't be reached from the build machine: its request and reply format
  are unit-tested only.

### Reliability (2026-12-15): backup chain for everything, Gemini in the browser, Private mode

What was wrong:
- If any model failed (free limit, no internet, Ollama off, a stuck model), you got an
  error. Only Gemini→local had a backup.
- In the browser, the Cloud Models tab couldn't save keys, so Gemini couldn't be picked.
- The Gemini chat code put the key in the URL and sent instructions as a fake user message.
- "Can you give me a summary of this file" got "no summary provided".

New:
- `server/fallback.py`: one backup chain.
  - **Chat:** chosen model → gemini-flash-lite-latest → nvidia/nemotron-3.5-lightning →
    z-ai/glm-5.3-flash → gemini-flash-latest → best local model.
  - **Images:** gemini-flash-latest → nvidia/nemotron-3.5-super-vl → local qwen2.5vl.
  - Only models that are available are tried (a key is set, NVIDIA lists the model, Ollama
    has the model).
  - It switches on a free-limit error (429), a key error, no internet, a server error, an
    empty answer, no first word within 25 s (cloud) or 120 s (local), or a 60 s silence
    mid-answer.
  - A cut-off answer is continued by the next model.
  - Failed models cool down: a daily limit for 3 h, a per-minute limit for 90 s, a wrong key
    for 30 min. Cool-down moves a model to the end of the line; it never removes it.
  - A provider that times out or can't be reached has its other models moved to the end of
    the line.
  - The reply says in one line which models failed (each with its reason) and which one
    answered.
  - The chain can be changed in `~/.openjarvis/fallbacks.json`.
- The same chain covers fast chat, file questions, image questions, the background image
  description and the tools agent. If the agent fails, the question is answered without
  tools.
- NVIDIA backups and image questions use NIM directly (`NIM_API_KEY`). The NVIDIA model
  list is fetched at start-up and every 10 minutes, so no chat ever waits for it.
- Gemini chat (`cloud_router._stream_google`):
  - the key goes in the `x-goog-api-key` header (works with the new AQ. keys);
  - instructions go in `systemInstruction`;
  - private "thought" parts are skipped;
  - Flash models are asked to think "low", falling back to a 512 budget, then to no setting,
    remembered per model;
  - Google's error text is kept, so a daily limit is told apart from a per-minute limit.
- `server/cloud_keys_router.py`:
  - `GET /v1/cloud-keys/status` and `POST /v1/cloud-keys` save keys only from this computer,
    accept only known key names, and never send a key back;
  - `GET /v1/models/check` tries every chat model in the chain once.
- Page:
  - the Cloud tab works in the browser, with Gemini Flash Lite (latest) and Flash (latest)
    listed first;
  - "Check all models" shows green or red dots with the time or the reason;
  - 🔒 Private switch (default on): attached files and pictures are read only by local
    models;
  - the line under each answer shows the model that really answered.
- File summaries: the instructions now say to write the summary from the file text (short
  overview, then headings).

Verified with stand-ins for Google, NVIDIA and Ollama, against the real server:
- Gemini OK: 0.3 s, key in the header, `systemInstruction` sent.
- Gemini daily limit: NVIDIA answered, and the next question skipped Gemini at once.
- Gemini and NVIDIA down: local answered.
- Ollama off with a local model chosen: Gemini answered.
- Cut off mid-answer: the next model continued it.
- Everything down: one clear message.
- Gemini down and NVIDIA stuck: one 25 s wait, then local answered.

Verified in the browser:
- The Cloud tab lists Gemini, the check shows every model, and picking Gemini works.
- The picture was described by Gemini at upload and answered by Gemini.
- With Gemini's daily limit hit, the picture was answered by NVIDIA vision.
- With Private on, the resume reached only local qwen2.5:3b.

Tests:
- New: test_fallback.py (24), test_gemini_stream.py (3), test_cloud_keys_router.py (3), and
  6 new image-chain and Private-mode tests in test_chat_files.py.
- Server tests: 592 passed. Frontend tests: 173 passed. tsc and ruff are clean.
- Elsewhere in the repo, the only failures are live-internet tests (HuggingFace,
  Oura/Strava/Spotify/Google Tasks, gemma.cpp, skills) plus tests/agents loop_guard and
  native_openhands URL tests. None of those use the changed code.
- Not testable here: the real Google and NVIDIA servers (this build machine can't reach
  them). Check them on the laptop with "Check all models".

### Fix (2026-12-15): NVIDIA "empty answer" / "too long", fair model check

The user's "Check all models" showed:
- nemotron-3.5-lightning: "it gave an empty answer";
- glm-5.3-flash and gemini-flash-latest: "it took too long";
- qwen2.5:3b at 20 s (normally about 8 s).

Causes and fixes:
- NVIDIA reasoning models think privately first. Only the final answer was read, so there
  was a long silence, or an empty answer when the small check budget ran out.
  - `NIMEngine.stream`/`stream_full` (hosted NVIDIA, no tools) now send
    `chat_template_kwargs: {"enable_thinking": false}` (NVIDIA's documented switch). If NVIDIA
    rejects that setting, they retry once without it. Any other 400 behaves exactly as before.
  - `nim_image` does the same.
  - The NVIDIA key is read fresh on each request, so a key saved after start-up works.
- Gemini Flash thinking: tries minimal → low → budget 0 → budget 512 → none, remembered
  per model.
- The model check runs cloud models together but laptop models one at a time (they share the
  GPU), with 64 tokens instead of 16 and a 25 s limit for cloud models.
- Tests: 1,235 server and engine tests pass (gemma.cpp live tests excluded: they need the
  program installed).

### Final tuning (2026-12-15), from the user's full test log

| Log | Cause | Fix |
|---|---|---|
| 234583*12345 = 2,895,827,235 (wrong) | models guess at big arithmetic | `server/quick_math.py`: a message that is only a calculation is computed exactly (safe parser, no eval); label "calculator (exact)" |
| Private resume summary 3876 s / 130 s / 54 s | local vision described the picture while qwen2.5:3b answered, two models fighting over the 4 GB GPU | the local vision model never runs at upload (only cloud vision does); vision keep_alive 2 min; Private sends at most 8000 characters; Private is now **off by default** (the user chose speed first) |
| "Explain OOP in Java" got a note about the resume | a shared-words rule matched general words (java, programming, object) | only words specific to the file count (`_COMMON_WORDS` ignored); stronger instruction: never mention unrelated files |
| "read the text in the image" answered about IMAGE.png | the file name "IMAGE.png" counted as named whenever the question said "image" | `_names_file()` ignores generic names; the page sends `new_ids` and the picture sent with the question is the one read |
| Screenshot read by qwen2.5:3b, muddled, 36 s | a new picture sent every file (resume too) to the chat model | `pick_files(new_ids=…)`: picture questions get pictures only (documents only when named), so the vision model's answer is shown directly |
| "what is he wearing?" with 2 pictures | newest picture used | the newest picture whose description has a person |
| Label "ollama - gemini-flash-lite-latest" | engine taken from the chosen chat model | the engine comes from the model that answered; reused descriptions show the model that wrote them |
| "hi" 4–5 s on Gemini Lite | Ollama/NVIDIA availability checked on every message | cached for 20 s |
| Slow models in the chain | glm-5.3-flash and gemini-flash-latest often over 25 s; qwen2.5:7b slow | **Chat:** gemini-flash-lite-latest → NVIDIA nemotron-3.5-lightning → gemini-3.1-flash-lite → gemini-2.5-flash-lite → local qwen2.5:3b. **Images:** gemini-flash-lite-latest → NVIDIA nemotron VL → gemini-3.1-flash-lite → local. Each Gemini model has its own free daily quota. |

Verified in Chromium against the real server with stand-in Google, NVIDIA and Ollama:
- the calculation is exact (0.15 s);
- the resume summary and projects questions use the resume;
- the OOP question goes without the resume;
- the image description is reused, labelled cloud/Gemini;
- the newest screenshot is read (checked by picture size);
- "what is he wearing?" is answered by vision, without the resume.

Tests: server 616 passed (plus test_quick_math 19 and the new cases), frontend 173 passed.

## UI redesign "Halo" (2026-12-15), frontend only

Goal: a professional interface in the spirit of ChatGPT / Gemini / Claude, with one signature
element. No backend or model code changed.

- **Design system** (`frontend/src/index.css`):
  - new colours: dark slate `#12151C` with halo blue `#8AB4FF`; light `#F7F8FA` with indigo
    `#3B5BDB`;
  - Geist for all text (already installed, now loaded in `main.tsx`), system monospace for
    code;
  - larger corner radii, softer shadows, visible keyboard focus;
  - the animated grid and noise background removed in favour of one faint top light;
  - reduced motion respected.
- **Halo mark** (`components/ui/Halo.tsx`): a ring in the blue → iris → teal gradient (the only
  place a gradient is used). It's the logo, sits beside each answer, and turns and breathes
  while Jarvis works (it replaces the bouncing dots).
- **Sidebar:**
  - halo and "Jarvis" wordmark;
  - "New chat" button and rounded search;
  - chats grouped Today / Yesterday / Previous 7 days / Older;
  - quieter menu and a theme switch at the bottom.
- **Chat:**
  - the model picker is a pill at the top;
  - the welcome screen has the halo, a greeting, the composer in the middle and four
    suggestions (they fill the composer; file ones open the file picker);
  - after the first message the composer sits at the bottom, with answers fading out under
    it.
- **Composer:** one rounded box with the text on top and a toolbar below (attach, folder,
  Deep Research / Fast / Private chips, mic, round send button), and attached files inside
  the box.
- **Answers:**
  - your messages appear in a soft neutral bubble;
  - Jarvis's answers are full width with the halo;
  - headings have hairlines, bullets and inline-code chips are restored;
  - tables are framed and code blocks have a copy header.
- **System panel:** sentence-case labels; on small screens it slides over the chat instead of
  squeezing it.
- **All-caps labels** removed across Agents, Savings, Admin, Data Sources and other pages.
- **Verified:** screenshots in dark, light and phone sizes; frontend tests 173 passed; tsc
  clean; build OK.
- 2026-12-15: removed the System panel from the chat at the user's request (its numbers were
  meant for local-only use and showed 0 / misleading savings with cloud models). Its button
  and the Ctrl+I shortcut are gone. The statistics remain on the Dashboard page, and
  `SystemPanel.tsx` is kept unused. The approval bell stays (safety approvals).

## Typography (2026-12-15), frontend only
- **Fonts**, bundled with the app so they work offline (SIL Open Font License; licences in
  `frontend/src/assets/fonts`):
  - Source Serif 4 with optical sizes (answers, "Classic");
  - Geist Mono (code);
  - Geist stays for the interface;
  - Tamil and Hindi text falls back to Windows' Nirmala UI.
- **Answers:**
  - Classic (default): serif at 17px, line height 1.72, about 70 characters per line, like
    Claude;
  - Modern: Geist at 16px, like ChatGPT;
  - headings use the same family; tables and code stay in the interface/mono fonts for
    scanning; balanced headings and "pretty" paragraph wrapping.
- **Settings → Appearance:**
  - new "Answer font" (Classic / Modern) with a preview of each;
  - "Text size" was saved but never applied; it now scales all text (15 / 16 / 17.5px).
- The welcome greeting uses the answer font.
- **Verified:** screenshots in light and dark with both fonts; frontend tests 173 passed; build
  OK.

## Old files no longer answer new questions; feelings support (2026-12-15)

**Bug from the user's log.** "explain linked list" got "the resume has no information about
linked lists", and "explain each line of the code" got "the PDFs contain no code". Causes:
- `_FILE_WORDS` contained everyday words (code, table, notes, report, page, above…);
- file matching used substrings, so "linked" matched "LinkedIn".

Fixes:
- `_FILE_WORDS` only has real file words (file, pdf, resume, document, attached, page N,
  "the above pdf"…).
- Whole-word matching against each file (`_word_set`).
- General questions ("explain…", "what is…", "how does…") need at least two words specific to
  the file.
- Stronger instruction to the model: an unrelated question is answered from its own knowledge,
  and it never says "the file doesn't contain…".
- Checked: "explain linked list", "explain each line of the code", "give me java code for DP",
  "make a table…" and "what is recursion?" use no file; "what projects are in it?", "the
  certificates in the pdf", "page 2" and "explain the PERCLOS scoring" do.
- The page's "needs tools" rule was too broad: "today", "right now", "currently" and
  "calculate" alone sent messages to the tools agent ("I feel so low today" went there). It
  now matches only live-information requests ("today's news", "current weather", "gold price
  today", "who won").

**Feelings** (`server/companion.py`):
- Messages about the person ("I…", "my…", "we…") that carry feelings get extra guidance for
  that reply: warm plain paragraphs (no headings), name and validate the feeling, one caring
  question or one small step, match their language (English/Tamil/Tanglish), no lectures,
  diagnosis or toxic positivity, and gentle encouragement towards real people.
- 16 feelings are handled differently: low/sad, lonely, stressed/anxious, exam or career
  pressure, tired/burnt out, unmotivated/lazy, angry/frustrated, heartbreak/rejection, grief,
  guilt/shame, overwhelmed, homesick, bored/stuck, happy/proud (celebrate), grateful, and
  feelings in general.
- "Talk to me like my mom/dad/friend/akka/thatha…": Jarvis uses that warm voice but never
  claims to be the real person or invents memories, and says honestly it's an AI if asked.
- Study questions ("explain stress testing") always get the normal structured answer, even
  right after a personal conversation.
- **Crisis** (self-harm / suicidal words): extra safety guidance for the model, and the server
  always adds a help box at the end: Tele-MANAS 14416 / 1-800-891-4416 (free, 24×7) and
  emergency 112.
- **Verified end to end** (browser, real server): the right guidance reached the model and the
  help box appeared only in the crisis message.
- **Tests:** test_companion.py (20), server 637 passed, frontend 173 passed.

## Reliability and accuracy fixes from the user's log (2026-12-15)

**Wrong picture.** "tell about the screenshot of nexus AI application" described the newer
Naruto screenshot, and "the first image i gave you" re-described both pictures.
- `latest_images_only` now picks the picture whose description matches the question's
  specific words ("nexus" → the NEXUS AI screenshot).
- It understands order: first/1st, second, third, "image 2", previous/earlier, last/latest.
- "both / all / compare" still uses every picture; plain "the image" uses the newest.

**Gemini "its server had an error".** This happened four times in one session (free-tier
overload).
- A failure before the first word (server error or empty answer) now gets one quick retry of
  the **same** model after 0.8 s, before switching. Image questions get the same retry.
- A failure mid-answer still continues with the next model.
- Verified against the real server with a stand-in: overloaded once, then the same model
  answered in 1.1 s.

**Answers broken in the middle.** The "X couldn't answer / stopped" note sat inside the
answer ("Of course. *(…)* I am right here…").
- The note is now one small line **after** the answer.
- A continued answer joins with a proper space ("Of course. I am right here.").

**Tests:** server 640 passed (new: picture by content and order, same-model retry, clean
join).

## v8: invisible backups, answers shaped to the question, faster photos (2026-12-16)

**Backup notes are gone from the chat.** When a model fails or stops halfway, the next model carries
on and the reader sees one answer. Notes like "(gemini… stopped… Continued by nvidia/…)" are never
shown; failures go to the server log only (`Model … failed (…)`).
- Text is released a sentence or line at a time, so a cut never leaves half a sentence or broken
  Markdown; the next model is told to write only what comes next, and any repeated opening lines or
  "continuing from…" remarks it adds are removed.
- If every model fails mid-answer: "(The connection was interrupted. Ask again to get the rest of the
  answer.)". If all fail before any text: "Jarvis couldn't reach any AI model just now. Check your
  internet connection…" (no technical "Error during generation:" prefix).

**Jarvis knows what kind of answer each question needs** (`server/answer_style.py`):
greeting/small talk → 1–2 warm sentences; "13 marks"/exam → sized to the marks with headings, text
diagram, example, conclusion; "in detail / with diagrams / step by step" → full teaching answer;
code → runnable code, explanation, dry run, complexity; "difference / vs" → table; how-to → numbered
steps; summary → bullets; write an email/poem → the finished piece; translate → translation +
pronunciation; short what/who questions → direct answer first. Feelings (companion.py) still win.
Persona: Jarvis, warm and friendly, replies in the user's own language (incl. Tanglish/Hinglish),
never calls itself "local", never invents facts.

**Your model choice is remembered** across restarts (localStorage), including cloud models like
gemini-flash-lite-latest that are never in Ollama's list.

**Big photos are shrunk in the browser before upload** (max 1600 px JPEG, only if over 600 KB):
a 36 MB 4000×3000 PNG uploaded as 1.2 MB.

Checks: `pytest tests/server` 665 passed; frontend 176 tests passed; tsc clean; browser test with fake
models: Gemini cut mid-answer → one clean answer, no notes; reload keeps gemini-flash-lite-latest.

## v9: accounts (sign up, sign in, Google, password reset) (2026-12-17)

Only signed-in users can use Jarvis. Flow: sign up (name, email, password, confirm) → sign-in page →
chat. First sign-in each day shows "Good morning, <name>". Forgot password → email with a one-time link
(30 minutes) → choose a new password (signs out every device).

- Backend: `server/accounts.py` (SQLite `~/.openjarvis/accounts.db`, scrypt password hashes, session
  cookie HttpOnly + SameSite=Lax with only its SHA-256 stored, reset tokens hashed and single-use,
  Google token check with Google (`aud` must be our client id, email must be verified), mail by Gmail
  app password or Formspree), `server/accounts_router.py` (`/v1/auth/*`, `/v1/me/data/*`, the
  middleware that answers 401 to anyone not signed in and 403 to requests from other websites,
  WebSocket check). Rate limits on sign-in, sign-up, reset.
- Privacy: each user's chats are stored on the server under their account (`/v1/me/data/conversations`)
  and in the browser under their user id; signing out removes them from the browser. Uploaded files
  belong to the uploader; other users get 404. Only the owner (first account) can change AI keys.
  Chats from before accounts go to the owner's account on their first sign-in.
- Tools on this computer can skip sign-in with `Authorization: Bearer <~/.openjarvis/service.token>`.
- Jarvis knows the user's first name (persona).
- No email set up? `uv run --no-sync python -m openjarvis.server.accounts reset-password you@x.com`.
- Turn accounts off: `$env:OPENJARVIS_LOGIN="off"` before `jarvis serve`.
- Settings: `~/.openjarvis/auth.env` (see `docs/auth.env.example`).

Checks: `tests/server/test_accounts.py` 23 tests; `pytest tests/server` all pass; frontend 181 tests;
browser test (real server, fake Google/Formspree): 18 steps from first sign-up to password reset pass.
Not tested here: the real Google popup and real email delivery (no internet access to Google/Gmail
from the test machine).

## v10: Jarvis speaks 9 languages (2026-12-18)

Jarvis speaks only when you speak to it (mic), when a typed message asks ("read it aloud", "speak",
"பேசு", "बोलो"…), or when you press Speak on an answer. Typed questions stay silent.

- Languages: English, Tamil, Hindi, Malayalam, Telugu, Kannada, Bengali, Marathi, Gujarati.
  Speech-to-text detects the language (or uses the one picked beside the mic / in Settings).
- A spoken question is sent when you stop talking (Settings can switch to "check first"). The
  server is told `voice=<lang>`; Jarvis then replies in that language and script, in short
  natural spoken sentences (no tables/markdown), and the page reads it aloud sentence by sentence
  while it streams.
- Voices (`server/voice.py`, `/v1/speech/speak`): Microsoft neural voices via edge-tts (free) →
  Google gTTS → offline Kokoro (English/Hindi) → the browser's own voice. Each sentence is read in
  the language of its letters; repeats are cached; a failing engine is skipped for 60 s.
- Settings: I speak in, Jarvis's voice (female/male), Send when I stop speaking, Check all voices
  (tests and plays a sample of every language).
- Needs: `uv pip install edge-tts gTTS`.

Checks: `tests/server/test_voice.py` 23 tests; `pytest tests/server` 711 passed; frontend 185 tests;
browser test with a fake microphone: 11 steps pass (spoken Tamil question → Tamil spoken answer,
typed question silent, typed "read it aloud" spoken, Speak button, voice check, review-first mode).
Not tested here: the real Microsoft/Google voices and real Whisper on your laptop (no access from
the test machine).

## v11: faster voice, pure-language answers, long detailed answers (2026-12-20)

- Speech-to-text now goes to Gemini first (`server/cloud_stt.py`): the recording is converted to
  16 kHz WAV (PyAV) and Gemini writes the words in the language's own script. About 1 s, accurate
  for Tamil/Hindi/Malayalam/Telugu…; local Whisper is the backup (no key, error, Private mode, or
  `JARVIS_STT=local`). The mic works even without a local speech engine when a Gemini key exists.
- Memory lookup can no longer slow an answer: it runs in the background with a 1.5 s limit.
- Every answer prints `Jarvis timing: answer by …: first words in X s, done in Y s` and every
  recording `Jarvis timing: speech heard by Gemini in X s`.
- Language: Jarvis replies in the user's language and script; Tanglish/Hinglish only if the user
  writes that way. "in Tamil" / "தமிழில்" / "hindi me" / "हिंदी में" (and Malayalam, Telugu, Kannada,
  Bengali, Marathi, Gujarati, Urdu, French, Spanish, German, Arabic, Japanese, Chinese) → the whole
  answer in that language's own script. Spoken replies forbid Tanglish and never say "details are on
  the screen".
- Long answers: exam answers sized to marks (13–16 marks: 2200–3500 words, a diagram per main
  concept, worked example, comparison table…), "in detail" answers 1500–3000 words, and these
  questions get a 16000-token budget (was 4096). Spoken detailed explanations run 20–40 sentences.
- "speak the answer you gave" / "read that again" replays the previous answer instantly (no new
  AI call). Hindi/Marathi sentence marks (।) now split speech correctly.

Checks: `tests/server/test_voice_v11.py` 19 tests; `pytest tests/server` 730 passed; frontend 187
tests; browser test with fake mic + fake Gemini: 12 steps pass.

## v12: no false "on your screen", fixes from the v11 test log (2026-12-20)

- Spoken replies: sentences like "the full details are on your screen" (any language) are removed
  on the server before they are shown or spoken, since the spoken reply is all that's shown.
- "explain … in tamil" was treated as a translation request and got an English-letters
  "(Pronunciation: …)" line; translation now means only "translate / meaning of / how to say".
- Jarvis no longer repeats the same personal question (e.g. about interview prep) in every reply.
- Footer label matches the question (15-mark answer: very_complex, not trivial).
- Faster: the list of usable models is refreshed in the background, so a message never waits for
  Ollama's model list.

Checks: `pytest tests/server` 733 passed; browser test 13 steps pass.

## v13: folders upload as one item; spoken answers in paragraphs; two v9 bugs fixed (2026-12-20)

- Folder upload (`frontend/src/lib/folderUpload.ts`, server `_folder` in `chat_files.py`): a picked
  or dropped folder is one item. Build output, caches, `.git`, `node_modules`, binaries, lock files
  and pictures are left out (still listed in the tree); each remaining file is read on its own (an
  unreadable OneDrive "online-only" file is skipped, not fatal); the files are packed into one zip
  with a tree and uploaded in one request. The server makes one "folder" item: an overview (tree +
  README/pubspec/package.json… first) and every file in pieces labelled by path. Questions naming
  a file ("explain api_service.dart") get that file; "this project/repo/codebase" questions use the
  folder; cloud models get up to 60,000 characters of it per question.
  Test: a 2,707-file Flutter project (107 MB) uploads in 0.9 s as one request (before: one request
  per 8 files, 340 requests, over 4 minutes); 80 files read, 2,627 skipped.
- Cause of "Failed to fetch" on the user's laptop: most likely OneDrive online-only files (one
  unreadable file failed its whole batch of 8); now handled per file.
- Spoken replies are written in short paragraphs, one idea/step each ("Step one: …").
- Fixed (from v9's security policy): maths fonts (KaTeX, embedded as data: fonts) were blocked, and
  background workers from the page were blocked (the folder zipper would have hung). Added
  `font-src 'self' data:` and `worker-src 'self' blob:`; the zipper also falls back to packing on
  the page if a worker ever fails.

Checks: `pytest tests/server` all pass; frontend 191 tests; browser: folder test 5/5, voice test 13/13.

## v14: big folders in parts, the right folder for each question, spoken paragraphs fixed (2026-12-20)

- Spoken replies came out as one block because the v12 "on your screen" filter re-joined sentences
  with spaces. It now keeps paragraph breaks, starts each step ("Step one:", "First,", "Next,"…) on
  a new paragraph, and breaks paragraphs after 4 sentences.
- Wrong folder answered: a question with the word "folder" used every file ever attached in the
  chat. Now: a question sent with a new upload uses only that upload (plus files it names);
  "the folder / this project" later means the most recent one (of the kind asked: folder, pdf,
  csv…); naming a file or folder uses it; "all / both / compare" uses everything.
- Large folders: sent in parts of about 8 MB (start → parts → finish), each part read and packed
  separately, retried once on failure; no 45 MB limit any more (up to 500 MB of source/documents,
  10 MB per text file, 40 MB per document). Errors show on the chip. The chip says "N files ready";
  hover explains what was left out (build output, caches, .git, binaries, pictures).
- Very large folders: the start of every file is kept fairly (was: whole files dropped at the end
  of the alphabet); up to 60 million characters; search index cached per folder.
- Headings that rendered as literal "## Title" (models writing "## ## Title" or "**## Title**")
  are tidied before display.

Checks: `pytest tests/server` 745 passed; frontend 196 tests; browser: big-folder + right-folder +
spoken-paragraph test 9/9, Flutter folder 5/5, voice 13/13.

## v15: folders read straight from this computer (2026-12-21)

"None of the files in flutter_project_1 could be opened": Chrome can't read OneDrive online-only
files (and some others: very long Windows paths, files changing while uploading).

- New `server/folder_local.py` + `GET/POST /v1/chat-files/folder/local`: when Jarvis runs on this
  computer, the folder button opens the normal Windows "choose a folder" window (PowerShell
  FolderBrowserDialog, on top of other windows; tkinter elsewhere) and the server reads the folder
  from disk with the same rules (build output, caches, .git, binaries, pictures skipped but listed),
  8 files at a time. Windows reads OneDrive files normally (downloading them if needed).
- Only for requests from this computer (127.0.0.1/::1) and signed-in users; reading by typed path
  is owner-only.
- If the browser picker or drag-and-drop can't open files, Jarvis offers "Read it from this
  computer" (one click). If the folder window can't be shown, "Choose in the browser" is offered.

Checks: `tests/server/test_folder_local.py` 7 tests; `pytest tests/server` 752 passed; browser:
disk folder 5/5, big/right folder 9/9, voice 13/13.

## v16 — answers shaped by the question, accurate file memory

- **Steps only for how-to questions.** Recipes, "how to make/install/set up", "process of making", "step by step" get steps. Every other question (concepts like inheritance, abstract classes) is explained by topic and sub-topic, both spoken and written. `answer_style.wants_steps`, `voice.spoken_reply_guidance(steps=)`.
- **Follow-ups mean the files the last answer used.** The context endpoint returns `used_ids`; the page keeps them per chat (also across a reload) and sends them back as `last_ids`. "Just give a summary of what the folder is about" stays on the folder you were just discussing.
- **Several files sent together count as "the folder".** Three or more non-image files uploaded together match folder words, so an older folder (e.g. Resumeora) is no longer picked by mistake.
- **Naming wins.** A loosely named file, folder or image ("the glass shard portfolio", "threeScene.js") goes to that item; when several match, only the best name matches count.
- **No mixing.** When the files change, the earlier chat replies are not sent with the new files, and the model is told never to reuse what was said about a different file, and never to paste whole files or bracketed labels like `[text, lines 41-80]`.
- Tests: server 757 passed; frontend 196 passed; browser e2e memory 7/7, all 9/9, folder 5/5, disk 5/5, voice 13/13.

## v17 — general questions never pull in a folder; exact folder counts

- A big folder contains almost every word, so "what are the protocols in the network layer of the OSI model" matched an attached project and got "the attached files do not contain…". Now folders and very large files are used only when named, when the question uses folder/file words, when just attached, or in a follow-up about the folder being discussed, and never for "what is / define / explain what…" questions unless they say "here / this / in the code".
- The folder overview now states how many files were left out, and the model is told to give exact counts, group similar files ("18 compiled .class files") and never print labels like [skipped: binary].
- Tests: server 759 passed; browser memory 7/7, all 9/9, folder 5/5.

## v18 — picture making

- Ask in any words or language ("draw a dragon over Chennai", "create a logo for Wyntrix", "make 3 wallpapers of…", "ஒரு பூனையின் படம் வரைந்து காட்டு"). Right after a picture, "make it blue", "add a hat", "now at night", "again" change it.
- `image_gen.py`: a planner (Gemini, else NVIDIA, else simple rules) turns the request into a detailed English FLUX prompt keeping every detail, picks square / landscape / portrait and 1–4 pictures, and refuses unsafe pictures. Engines, free, best first: NVIDIA FLUX.1-dev → FLUX.1-schnell (existing NVIDIA key) → Pollinations FLUX. Gemini image models only with `JARVIS_IMAGE_GEMINI=1` (they usually need billing). `JARVIS_IMAGE_ENGINES` changes the order. Gemini then checks the picture against the request; a poor match is redrawn once with the missing details stressed and the better one kept.
- Pictures are saved in `~/.openjarvis/generated_images` and served at `/v1/images/<id>` only to the account that made them. Chat shows them with "Open full size" and "Download"; voice replies speak only the caption.
- Questions about pictures ("what is in this image", "how do I make a logo in Figma", "python code to generate an image") still get normal answers.
- `scripts/check_pictures.py` checks which engines work with your keys.
- Tests: server 794 passed; frontend 200 passed; browser pictures 9/9, memory 7/7, all 9/9, voice 13/13.

## v21: safe public link from a laptop

- `public_access.py`: visitors through a tunnel are never treated as "this computer"; people other than the owner use chat features only, with fair-use limits. `scripts/start-live.ps1` starts Jarvis, opens the link and checks it.

## v22: cloud host (Render + Neon), privacy for guests

- `deploy/render/`: Dockerfile and `start.sh` for a 512 MB host with no local models; settings come from environment variables. `DATABASE_URL` (Postgres) keeps accounts, chats, pictures and uploads, so nothing is lost when the host erases its disk.
- **Privacy:** people other than the owner never get the owner's memory, persona files, tools, traces or connected data, and their chats are never stored in the owner's memory. Their Deep Research searches the public web (`web_research.py`).
- Visitors' chats are saved to their own account (v21 blocked this).
- The owner's email can only be used through Continue with Google on a cloud host.
- NVIDIA models picked directly in the page are sent to NVIDIA.
- Password-reset mail can go through a Gmail relay (`deploy/render/gmail-relay.gs`) where email ports are blocked.

## v24: password reset for everyone

- **Forgot password** now says when an email has no account on that Jarvis and offers sign-up with the email filled in. Before, it always said "check your email", even when nothing was sent.
- The reset limit is 30 requests an hour per network (was 6) and 5 per email, so several people on one Wi-Fi can each reset.
- Tested in a browser on the cloud build: 8 accounts with 8 emails behind one address, each link opened on a different device.

## v25: reset by code on the cloud

- With the Gmail relay (cloud), the reset email carries a 6-digit code and no link, because mail filters can treat "reset your password" plus an onrender.com link as phishing. The person types the code and a new password on the same page. The laptop still sends a link.
- A code works once, for 30 minutes, with at most 10 tries an hour per email. Codes are refused by the link endpoints.
- The server log says what happened to each request ("accepted by gmail-relay", "NOT sent", "no account with that email"), without emails or codes.
- Not proven here: delivery to other people's inboxes through real Gmail.

## v26: Deep Research that reads real websites

Found in the user's log: "live search wasn't available" (DuckDuckGo refuses cloud servers), results about DeepSeek and DeepL for "deep and shallow neural network", an answer cut off half-way, and answers written from search summaries only.

- `web_search.py`: Tavily with a free key (`TAVILY_API_KEY`), then Tavily without a key, DuckDuckGo, Wikipedia. Pages are read over a connection to an address checked to be public, also after each redirect; the HTML reader stays fast on hostile pages.
- `web_research.py`: plan (3 to 5 searches, knows the last messages) -> search in parallel -> drop off-topic results -> read up to 7 pages (2 per website) and keep the passages that bear on the question -> check for gaps, one more round -> write -> check citations.
- A model that drops out, hits its length limit or closes quietly is continued by the next one (`finish_reasons` in `cloud_router.py`).
- Citations: numbers without a source are removed, a figure credited to the wrong source is moved to the right one, and a figure found in no source is pointed out. Claims without figures are not checked.
- The page shows the pages being read and a source list; "Copy answer" includes the sources; `$14` is money, not a formula.
- An owner who connected no data of their own gets web research on the laptop too.
- **All chats:** refreshing within about a second of an answer finishing no longer loses it.
- Tests: server 875 passed (2 need internet), frontend 204, browser run on the cloud build 13/13 with stand-in services. Not proven here: real Tavily and real Gemini.

## v27: research figures are cross-checked

Found in the first live test: the answer said India has 85 GW of solar, from one small website. The ministry's figure is 180.54 GW (30 November 2026).

- Planning: when figures, prices, dates or rules matter, one search names the primary source (for example "MNRE cumulative installed solar and wind capacity").
- A fact-checking step after the first pages: anything important from a single, general or old page needs a confirming search (up to 3 searches, 5 more pages). If the model asks for none and no official page was read, one official search is made anyway.
- Sources are marked official, established or general website for the writer: official and newest wins, outliers are left out, and a figure only a general website gives can't be a headline figure.
- Official websites and newer pages rank higher; a reprint of the same article isn't a second source.

## v28: the right answer in the right form

From the user's second live test: source numbers glued to the text ("237"), a table on one line with a stray character, a web search for "ok, thank you", little-known websites, and every answer in the same shape.

- `answer_style.py`: new question types (choice, list, plan, explain), a size for each question (short, normal, long), "in short" always wins, one set of layout rules (`FORM`) for every answer, and today's date. "compare deep and shallow networks" is no longer read as "explain deeply".
- `fallback.py`: `strongest_first` lets gemini-flash-latest (20 free requests a day) write long answers and research; it waits 12 seconds at most and then rests, so the usual models take over.
- Deep Research: small talk and work on the last answer need no search; short follow-ups keep their subject; more pages for bigger questions; Wikipedia articles join in; trusted websites first. Source numbers are used for the check and then removed. A figure no page confirms is rewritten, or left out.
- Normal chat on the live site looks up things that change (`needsFreshFacts`), and falls back to a normal answer when the search limit is used up. Visitors get 10 web-researched answers a day (was 5).
- The page: no source numbers, search counts, timings or model names under answers (older chats too); flat or slipped tables are repaired; `$14` is money; `\\( \\)` formulas are drawn; no "text" label or guessed language above diagrams.
- Not proven here: real Gemini and real Tavily.

## v29: memory and microphone

From the user's third live test: after a PDF was attached, "what question did I ask at the start?" was answered with "Can you name the 7 certificates?", the microphone said "Speech backend not configured", and a solar answer used old figures without sources.

- Cause of the memory fault: with a file in the chat, the page sent only the last 4 messages (or none). Now the whole chat is always sent; only a small local model still gets a short history.
- `chat_memory.py` (new): a numbered list of everything the person asked in this chat; the oldest part of a very long chat is replaced by that list plus the parts about the new question (90,000 characters in all); search over the person's own saved chats, with periods such as "yesterday" or "2 weeks ago" in their time zone; facts they stated, where the newest wins and "forget ..." removes one. No AI model writes the memory, and there is no second copy: deleting a chat deletes it from memory. Passwords, codes and card numbers are never taken as facts. Answers about files in Private mode are marked and never sent to a cloud model later.
- Two devices: saving joins both copies instead of replacing one with the other; deleted chats stay deleted (`merge_stores`). A browser with full storage no longer loses the newest messages. Export, import and clear in Settings work on the signed-in user's chats again.
- Microphone: the button no longer depends on a status check; a busy Gemini model hands over to two others and then to Whisper on the free Cloudflare account; clear messages when the browser blocks the microphone.
- Answers: no "Hello <name>" in the middle of a chat, no made-up dates for remembered figures, recipes with ingredients and numbered steps, spoken steps shown as 1. 2. 3., figures about countries looked up, research always searches when facts are asked, and pages opened through Google Translate are credited to the real website.
- A chat with 700 questions: 20 seconds per answer before, under 2 seconds now (finished messages are drawn once).
- The original project's giveaway window is switched off on the live site.
- Not proven here: real Gemini, real Whisper on Cloudflare, and why the live status check said no.

## v30 and v31: wrong address, voice, settings and speed

v30: the 405 errors and the "not configured" microphone came from the API URL box in Settings, which the browser's password manager had filled with an email address. The live site now always uses its own server and doesn't show that box.

v31, from "it isn't speaking fast or in the male voice" and "everything is slow":

- Voice: Microsoft's free voices refuse many cloud servers (403), and the backup, Google's voice, has no male version and one speed. The server now says when that happened (`X-Voice-As-Asked`), and the page does the rest (`voiceShape.ts`): a male voice of the device if it has one for the language, else the recording is made deeper; the speed is set on the player. A refused voice is not asked again for 30 minutes. Voice settings are applied in the whole app, so the samples in Settings use them too.
- Settings on the live site: sections that only work on a computer (local models, inference source, API keys, desktop updates, the retrieval engine) are not shown. "Remember my chats" is a real switch, and the green dots show which services are connected.
- Speed: one open connection to the AI services (`http_pool.py`) instead of a new one per message; a cloud model that is silent for 3.5 seconds gets company and the first to speak answers; copies of files and pictures go to the database in the background; saved chats are joined only when another device saved; the recording is converted in the browser; ordinary questions no longer ask the server whether they are about a picture; only pictures with words or numbers are checked after drawing; a plain web question is searched at once without planning.
- Measured with the processor limit of the free host (own work only, stand-in AI services): chat 0.50 to 0.20 s, speech to text 3.2 to 1.6 s the first time and 0.5 to 0.2 s after.
- A short follow-up keeps its subject when the planner is busy ("who wins?" after Iron Man and Doctor Doom). Worked examples must show the calculation for every value.
- On the live site every answer takes the fast path, so the Fast button is not shown there.
