# Jarvis: implementation progress (living document)

This file records the audit, the milestones and their test evidence. It is
updated at the end of every milestone. **Read it first when continuing work in
a new session.**

Environment: Windows 11, Python 3.11.8, RTX 3050 4 GB, 15 GB RAM, Ollama
qwen2.5:3b, faster-whisper large-v3-turbo (CUDA), Kokoro TTS. Free cloud models
(Groq, Gemini, GitHub, Mistral, OpenRouter) are reached through
`desktop/brain.py`. The repo is installed by extracting zips over
`C:\Users\arasu\OneDrive\Desktop\OpenJarvis-main\OpenJarvis-main`.

---

## Audit 2026-12-14: why Jarvis doesn't finish tasks reliably

Each item below was traced in code and reproduced from the Stage 16 log.

### A. Lost context: the clarify loop (critical)
- **Where:** `DesktopAssistant._with_answer` (`desktop/assistant.py`).
- **What happens:** after Jarvis asks a question ("What would you like to
  build?"), the next utterance of up to 12 words, and any non-command, is glued
  onto the old request.
  - Most utterances were treated as an answer: the only exception was a
    recognised command of 7+ words.
  - The glued text goes to the AI planner. The planner asks again, and that
    question is remembered with the glued text.
  - Every later command is swallowed. "Fix all the errors and go ahead" got
    "Which project folder?" 3 times.
- **Reproduced:** `/tmp/trace.py`, where 5 commands in a row all came back as
  "Which project folder?".

### B. The chat model knows nothing about running tasks, so it makes things up (critical)
- **Where:** the chat branch in `cli/assistant_cmd.py`. Its system prompt has
  the weather, PC stats and the to-do list, but no task state.
- **What happens:** while Forge was building, these questions went to chat:
  "where are you building / how is the work going / how long / go ahead".
  The model then invented:
  - Node/Express/MongoDB/React work,
  - "deployed to Render and Netlify",
  - "a couple of hours",
  - and dumped Node code by voice.

  None of it happened.
- **Root cause:** there is no single source of truth for "what Jarvis is doing
  / has done", and no rule that tells chat to describe only real work.

### C. Routing gaps while a task runs (high)
These phrases weren't recognised:

- "go ahead", "continue", "start building", "don't stop building, continue…":
  some became `yes`/`no`/`open_app`/chat.
- Status questions ("what are you doing", "how much is completed", "where are
  you building", "how long"): these became chat.
- Changes to the running build ("use MongoDB instead", "make it more
  futuristic"): these were refused ("say 'stop building' first") or became chat.

### D. Forge self-repair never applied a fix (critical for the Project Builder)
- **Where:** `forge/repair.py` and `forge/orchestrator.py`.
- **What happens:** all 4 rounds ended with "The fix didn't match the files".
  The likely cause is that the repair prompt shows the failing files **with line
  numbers** ("  12| code"), and the model copies those prefixes into its SEARCH
  blocks, so nothing matches.
- **Missing safeguards:**
  - the raw model reply wasn't saved, so this couldn't be diagnosed;
  - there was no fallback (asking for the full corrected file) when an edit
    doesn't apply;
  - there was no change of strategy when the same error repeats;
  - the final message said "built **and open**" even though the server never
    started.

### E. Duplicated and truncated progress output (medium)
- **Where:** `forge_notify` prints `job.log[-1]` on every `progress` event.
  `set_stage` and `note` both emit `progress`, so the same line was printed 2 to
  5 times.
- Multi-line notes printed only their last line, a fragment of a path
  ("File "C:\Users\arasu\OneDrive\D").

### F. Live web search returned nothing (medium)
- **Where:** `desktop/web_search.py`. It only uses the DuckDuckGo HTML page,
  which often refuses scripted requests, then falls back to Wikipedia search,
  which is useless for news.
- **What happens:** "today's trending news" showed "checking the internet…" and
  then "I'm not able to fetch live news". The query cleaning also kept noise
  ("search google or chrome for…").

### G. Voice blocking (high, architectural)
- Forge builds already run in a background thread (Stage 16). But **web tasks**
  (`run_task`, the Playwright web agent) still run inside the voice loop:
  - while Jarvis orders on Swiggy, it can only hear answers to its own
    questions;
  - announcements are only spoken between listening windows.
- A real fix needs the web agent's questions to go through the same
  question/answer channel as Forge approvals. That is milestone 2.

### H. No recovery after a restart (medium)
- If Jarvis is closed in the middle of a build, the job is gone: nothing records
  that it was interrupted, and "continue building" restarts tests without first
  writing the files that are still missing.

### What is reliable (verified by tests and the logs)
- Desktop actions through the router, policy and controller: 440 unit tests.
- Wake/sleep, the briefing, the to-do list, the camera (pop-up, Groq vision),
  and the HUD.
- The Forge pipeline mechanics: venv, install, server, API checks, pytest,
  browser and workflow tests, git, launch. Verified end to end with a scripted
  model in Stage 16.

---

## Milestones

| # | Milestone | Status |
|---|---|---|
| M1 | Reliability foundation: fix A–F and H, plus pause/resume | **done (2026-12-14), awaiting the live test on the laptop** |
| M1.1 | Fixes from the M1 live test: "OK" non-answers, misrouted build phrases, long and unfriendly chat, news, visible build on screen | **done (2026-12-14), tests + e2e green; awaiting live test** |
| M2 | Non-blocking voice for every long task: website tasks on a background worker; questions through the shared channel; priority handling (emergency > stop > answer > change > new); explained approvals; dashboard pause/resume | **done in code (2026-12-14), tested in the voice loop with fake agents; awaiting live test** |
| M3 | Persistent memory: conversation history across sessions, project memory, retrieval and summarisation, "what were we doing yesterday" | planned |
| M4 | Visual computer use: screenshot, then vision model, then structured actions, for GUI-only work | planned |
| M5 | Forge: React/Node stack when Node.js is present, visual QA of screenshots, research tool with sources | planned |

## M1 log (2026-12-14): done in code, verified by tests

| Item | Fix | Evidence |
|---|---|---|
| A clarify loop | `_with_answer`: a recognised command of 3+ words, yes/no/stop, or 9+ words is never treated as an answer. One join per question, and `asked` is cleared after a joined request. Long jobs (`web_task`, `build_project`, `project_op`, todo, vision, briefing) skip the planner. (A Stage 16 change meant to do this had silently not applied, because the code had been reformatted.) | `test_core_engine.py::test_a_question_never_swallows_later_commands`, `…short_answers_still_complete…`, `…do_not_chain` |
| B ungrounded chat | `activity_sentence()` in `cli/assistant_cmd.py`: the chat prompt gets the real job summary (`Job.summary()`), queued changes and the actions done this session (`record()`), plus "describe only this; no invented progress, time estimates or code". Applies to voice chat and HUD chat. | `test_assistant_cli.py::test_conversation_during_a_background_build` checks the system prompt |
| C routing during a task | `router._project_op`: `status` ("what are you doing / how much is completed / how long / where are you building"), `pause`, `resume`. `_CONTINUE_BUILD` → `continue` (beats "no, no, don't stop building…"). While busy: "build/continue/fix" says what it's already doing; `improve` is queued (`JobManager.queue_change`) and applied automatically after the build. `Job.paused`: `check()` waits at the next safe point. | same CLI test; `test_forge.py::test_pause_resume_and_queued_change` |
| D repair never applied | `repair._unnumber` strips the copied `  12\| ` prefixes. If no edit applies, `repair.ask_full` returns whole corrected files (up to 3 small focus files). A repeated first problem adds a "reconsider the root cause" instruction. Raw replies are saved to `.jarvis/repairs/roundN-*.md`. The final message says "NOT running" when that's true and lists what was tried. | `test_forge.py::test_repairs_apply_even_when_the_model_formats_them_badly[NumberCopyingBrain/MismatchBrain]`, `…honest_report…`; real FastAPI run `/tmp/forge_e2e/run_bug.py`: the Stage 16 import error was fixed in round 1 with a number-prefixed reply, and all 5 test levels pass |
| E duplicated output | `forge_notify` prints only new lines (`Job.lines_total`), once each; multi-line notes stay intact. | CLI test asserts the line appears once |
| F web search | `web_search`: Google News RSS for news (top stories, or a topic search), then DuckDuckGo HTML → DuckDuckGo Lite → Wikipedia. Query cleaning ("search google or chrome for…"). Why sources failed is printed in the terminal. | `test_web_search.py` (7 tests) |
| H recovery | `JobManager` saves `forge_active.json` (throttled) and clears it at the end. `interrupted()` on start marks the build `interrupted` and Jarvis offers to resume. `Forge.fix` first writes the files a build never wrote. | `test_forge.py::test_interrupted_build_is_offered_and_resumed`, `test_assistant_cli.py::test_restart_offers_to_resume_an_interrupted_build` |

Tests: `tests/desktop`: **454 passed**. Stage 16 acceptance (`/tmp/forge_e2e/run.py`): still green.
`tests/cli` + `tests/speech`: the same 7 failures as before M1 (the Rust memory extension is
missing in the sandbox, not related).

Modified files in M1: `desktop/assistant.py`, `desktop/router.py`, `desktop/web_search.py`,
`desktop/forge/jobs.py`, `desktop/forge/orchestrator.py`, `desktop/forge/repair.py`,
`cli/assistant_cmd.py`, tests (`test_core_engine.py`, `test_forge.py`,
`test_assistant_cli.py`, `test_web_search.py`), this file.

**Not yet verified live:** voice and the real free models on the laptop (the device wasn't
connected to the session). Live test script for the user: see "Next exact steps".

Lesson recorded: some text replacements in earlier stages silently didn't apply, because
the code had been reformatted. From now on, every code change is made with edits
that fail loudly when they don't match, and is covered by a test.

## M1.1 log (2026-12-14): from the user's live M1 log

| Problem seen live | Root cause | Fix | Evidence |
|---|---|---|---|
| Builds failed and the repair agent said files contained only "OK" | GitHub Models or a proxy answered with a text/plain "OK"; `CloudModel.chat`/`stream_lines` accepted it as the answer, so files were filled with "OK" | Plain-text bodies are now a `CloudError` (that model rests, the next one is asked). `Brain.write`/`think_json` take `validate=`; codegen (`looks_like_file`), the spec and repairs validate answers. If no model gives code, the file is left empty and the repair stage *rewrites* placeholder files from the spec (static check flags `PLACEHOLDER`) instead of patching them | `test_brain_chain.py::test_strange_replies…`, `test_forge.py::test_ok_answers_never_become_project_files`; `/tmp/forge_e2e/run.py` done in 38 s, `run_bug.py` done in 1 round |
| "built me an e-commerce website…" went to chat; "proceed with the coding and build the application as I told you", "go ahead write the code and build it" went to chat or the planner; "picks all errors" went to chat | Whisper mishearings and anaphoric phrases were not recognised | `_SPOKEN_FIXES` ("built me", "picks all"), a wider `_BUILD_RE` ("so, I need to build…"), `_CONTINUE_BUILD` covers "proceed with the coding / write the code / build it (as I told you)". `looks_like_project_idea` remembers an app described in chat, and "build it" then builds that exact description | `test_core_engine.py::test_live_m1_misroutes` (7 cases), `test_assistant_cli.py::test_build_it_as_i_told_you_builds_the_described_app` |
| Long, unfriendly answers ("First… Second…", Node/Express plans) | The prompt allowed step lists and 900 tokens | Prompt: about 50 words, warm, "boss" now and then, one sentence when the user says "don't explain", never explain how to build an app (offer "build it"). Max tokens 400 | CLI test checks the prompt |
| News: every source "no results"; Wikipedia SSL error on the laptop | Local HTTPS interception or blocked scraping | `Brain.search_web`: Groq `groq/compound-mini` → `groq/compound` search on Groq's servers and return sources, used when scraping finds nothing | `test_brain_chain.py::test_search_web_*` (live Groq not testable here) |
| "Show the real process on screen" | Files were written in the background; VS Code only opened once | `forge/showcase.py`: VS Code opens the project, then shows each file as it is written and each file a repair edits (`-r`, reuse window). A PowerShell window follows the real `.jarvis/forge.log` (read-only `Get-Content -Wait`). The Builder dashboard opens when a build starts. Chrome opens the app only after a verified HTTP 200. Config `builder_show_work = true` | `test_showcase.py` (5 tests) |
| e2e test failures when Playwright or its browser is missing | Wasted every repair round trying to "fix" the test | `e2e_tests` skips with a reason | `test_forge.py::test_missing_test_browser…` |
| (M2) approvals didn't say why | — | `Job.approve(question, why=, risk=, undo=)`; spoken and shown on the dashboard. `/builder/pause`, `/builder/resume` endpoints and a PAUSE/RESUME button | `test_hud.py::test_builder_pause_and_resume_buttons` |

Honest limits:
- The code is **written by Jarvis to disk, then shown** in VS Code. It is not typed keystroke by keystroke; ULTRON's rule says not to pretend otherwise. Typing into VS Code with real keyboard control is M4 (visual computer use).
- The false "(interrupted) / Yes?" after long answers is not fixed directly; shorter replies should make it rarer. Watch the next log.

Tests: `tests/desktop` **472 passed**; ruff clean.

Modified in M1.1: `desktop/brain.py`, `desktop/router.py`, `desktop/hud.py`, `desktop/hud_builder.html`, `desktop/forge/{codegen,repair,orchestrator,jobs,testing}.py`, new `desktop/forge/showcase.py`, `core/config.py` (`builder_show_work`), `cli/assistant_cmd.py`, tests (`test_brain_chain`, `test_forge`, `test_core_engine`, `test_assistant_cli`, `test_hud`, new `test_showcase`), this file.

## M1.2 log (2026-12-14): from the user's M1.1 live test (ShopSphere)

| Seen live | Root cause | Fix | Evidence |
|---|---|---|---|
| Every build line printed twice in the Jarvis terminal, with garbled `â€¦` | The log window's PowerShell was started in Jarvis's own console (no `CREATE_NEW_CONSOLE`), and read the file as ANSI | `showcase.open_new_console` (new console window); `Get-Content -Encoding UTF8` + UTF-8 console output | `test_showcase.py::test_log_window_uses_its_own_console` |
| "are you building right now" → web search + chat said "nothing's running… say build it" | `normalize()` turns it into "you building"; "right now" triggers web search; the M1.1 prompt line told chat to offer "build it" | Status questions are also checked on the raw words; new status phrases ("are you building", "how you are building", "is there any error", "any errors you noticed"). `needs_web` skips questions about Jarvis unless the user asks for a search or news. Chat offers "build it" only when no build runs; activity says "A BUILD IS IN PROGRESS RIGHT NOW". Status says "no errors found yet; I test once the code is written" while writing | `test_live_m1_misroutes` (+4), `test_questions_about_jarvis_do_not_trigger_web_search` |
| Approval asked while Jarvis was asleep → 4 min → "taking that as no"; later the answered question was spoken again; the final message said "as you asked" | Questions didn't wake Jarvis; announcements weren't checked; timeout too short | A question wakes Jarvis to hear yes/no; it is spoken only while still open; timeout 15 min; the no-answer message says what happened | code review + full suite (live check pending) |
| Repairs: index.html edits never matched in rounds 2–4; round 1 went 12 → 18 problems and was kept | Full-file fallback only ran when *no* edit applied at all; no rollback | Files whose edits failed always get a full-file request (up to 4 files, 40 KB each). A round that increases the problem count is rolled back (files restored, git checkpoint) | `test_a_round_that_makes_it_worse_is_rolled_back`, `test_unmatched_file_gets_a_full_rewrite…`; e2e `run.py` 40 s, `run_bug.py` 1 round |
| News: Groq search 404 | Groq shut down `groq/compound*` on 2026-09-21 | `Brain.search_web` uses Gemini `generateContent` with the `google_search` tool (flash → flash-lite), returns Google sources; `search_error` explains failures. Optional `truststore` (Windows certificate store) fixes `CERTIFICATE_VERIFY_FAILED` | `test_search_web_uses_gemini_google_grounding…` (live quota untested) |

Still open from this log: code writing was slow (17 files in about 22 min) because the fast free models ran out of daily quota; mishearing ("Bildingshaf spil projekta") is Whisper; the false "(interrupted)".

Tests: `tests/desktop` **480 passed**; ruff clean.

## M1.3 log (2026-12-14): build quality + Forge Portfolio live log

Live result first: the M1.2 laptop run built "Forge Portfolio" (static, 6 files), repaired it in 2 rounds (including the round-2 full-file fallback) and opened it. It was the first complete successful build on the laptop.

| Item | Change | Evidence |
|---|---|---|
| UI/UX + interactivity audit | `testing.UX_AUDIT_JS` on every page: title, lang, viewport, img alt, unlabelled fields, nameless buttons, text contrast < 3:1 (3+ elements), text < 11px. **Dead-button detection**: a click that changes nothing (DOM hash, classes, aria state, localStorage, URL, network) is a problem. UX problems are sorted after functional ones | `/tmp/uxcheck/run.py` in real Chromium: the bad page lists all 7 planted issues; the good page passes |
| Missing modules | Static check: JS `import`/`import()`/`fetch('x.json')` of project files that don't exist (the `js/data/projects.js` 404s) | `test_static_check_finds_imports_and_fetches…` |
| Code consistency for bigger sites | Spec files carry `provides` (ids, functions, endpoints); every file prompt gets ALL PROJECT FILES + what each provides and "reference only these paths". Spec asks for more small files, not huge ones, and interactive features | prompt changes; e2e green |
| Frontend quality | Frontend role gets a concrete UI/UX checklist (semantic HTML, labels, feedback on every button, validation, contrast, mobile 375px, focus, reduced motion, defensive JS) | prompt change |
| Repair | Prompt knows about missing-file references and "UX:" problems. UX-only problems get at most 2 rounds; if only UX polish remains, the build is **done** and the message lists the polish left | `test_only_ui_polish_left_counts_as_working`; e2e `run.py` 40 s, `run_bug.py` 16 s |
| Routing | "start building <new thing>" = new build; "can we build…"; "open VS Code while writing the code" → open project in VS Code; "show me the live preview" → Builder page; "yeah, open it" within 30 min of a finished build → run/open it | `test_live_m1_misroutes` (+7), `test_yeah_open_it_opens_the_just_finished_project` |
| Terminal spam | The static server's `log_message` was set on a `functools.partial` (no effect); now a quiet handler subclass | checked: no stderr output |
| VS Code | Prefers the official `code` CLI (`-n`/`-r`), falls back to Code.exe | `test_prefers_the_code_command_when_installed` |

Tests: **491 passed**; ruff clean.

## M2 log (2026-12-14): non-blocking voice + priority handling

| Item | Change | Evidence |
|---|---|---|
| Background website tasks | `desktop/task_runner.py` `WebTaskRunner`: ONE long-lived worker thread ("web-tasks"), because Playwright sync objects belong to their thread. `run_task` only starts or queues; `execute_web_task` runs the agent on the worker | `test_task_runner.py`; CLI test asserts the agent runs on `web-tasks` |
| Questions without blocking | `io.ask`/`io.confirm` post a `Question`; the voice loop speaks it (only while still open, waking Jarvis) and routes the next words back. The old `listen_answer` (which recorded inside the task) is removed | `test_website_task_question_is_answered_while_jarvis_keeps_listening`: "what time is it" answered at once while the order waits, then "the chicken one" reaches the agent |
| Priority handling | `triage()`: **emergency** (stops the website task AND the build, then pauses desktop control) > **stop** ("stop", "cancel the order", "don't order it") > **answer** to an open question > **change** ("add a coke too", "make it large" → `TaskIO.inbox`, read by the agent every step) > **new** (handled normally; a second website task is queued) | `test_priority_triage` (12 cases), `test_changes_reach_the_running_task…`, `test_second_task_is_queued…`, `test_stop_the_task_cancels…` |
| Robustness | A crashing task is reported and the worker keeps going; on exit, a finishing task can still report | `test_a_crashing_task_does_not_kill_the_worker` |
| Status | "what are you doing" covers the website task (step, minutes, open question, queue) as well as the build; chat gets "WEBSITE TASK IN PROGRESS" | code |

Tests: **510 passed** (3 runs stable); CLI tests wait for states, not fixed sleeps, so slow PCs don't make them flaky; ruff clean.

## M2.1 log (2026-12-14): "Done" for a broken page (Neon Portfolio)

The laptop build said "Done. Neon Portfolio works" with "1 pages, 2 buttons and 0 forms tested". The page (user's screenshot) had an empty main area, the nav as a bulleted list and an unstyled Theme button. Root causes: CSS written before the HTML styled other class names; 6 JS modules didn't agree, so nothing rendered and nothing threw; and no check ever looked at the page.

| Fix | Evidence |
|---|---|
| Static `_consistency`: fails when ≥40% of the classes used in HTML/JS have no CSS rule, and when JS looks up ids no page has | `test_css_and_js_that_dont_match_the_html_are_caught`, `test_matching_css_and_js_pass` |
| `RENDER_AUDIT_JS` in the browser: empty main (<120 visible chars outside header/footer), bulleted nav, default grey buttons, browser default font. `expect_form`: a planned form must appear. RENDER problems block "done" (unlike UX polish) | `/tmp/uxcheck/run2.py`: a replica of the user's page fails 7 ways (incl. dead Theme button); a proper page passes |
| Visual review: a full-page screenshot goes to a vision model (`brain.see`) with a strict designer rubric → score 0-10 + defects. 0-4 blocks done, 5-6 = polish; "design review N/10" in the result | `test_visual_review_reply_is_parsed` (live quality depends on the free vision models) |
| Plan: page first (HTML → JS → CSS), so CSS/JS are written to match it. Static sites are 4 files (max 6); content lives in index.html, JS adds behaviour. Prompt: the HTML is the source of truth for classes/ids. (M1.3's "more small files" advice was wrong for small sites) | `test_static_sites_are_planned_small_and_page_first`; e2e both green |
| "Yeah" right after describing an app starts the build (only the very next reply); chat may never claim it's starting a build | `test_yeah_after_describing_an_app_really_starts_the_build`, `test_a_later_unrelated_yes_does_not_start_an_old_idea` |

Tests: **516 passed**; ruff clean.

## Feature 1 (2026-12-14): start with Windows, appear and greet when called

The user now tests one feature at a time. Feature 1: after turning the PC on, saying "Hello / Hey / Good morning Jarvis" should make Jarvis appear immediately and greet naturally, louder.

| Item | Change | Evidence |
|---|---|---|
| Quiet start | `desktop.startup_wait_for_wake = true` (default): with `--startup` (the autostart launcher) Jarvis starts asleep, no HUD window, no speech; prints "Waiting quietly" | `test_started_with_windows_jarvis_waits_silently_then_greets_when_called` |
| Appear + greet | First call: `appear_and_greet()` opens the full-screen HUD, then the full welcome briefing (time, weather, battery/CPU/RAM, today's list) once per day; later calls get the short natural reply. "Hey Jarvis, open YouTube" also shows the HUD | same test (transcript checked) |
| Louder | `speech.voice_volume = 1.5` (default): gain applied in `play_wav`, capped so the loudest sample stays at 98% (no clipping). `desktop.startup_volume` (0 = off) sets the Windows volume when Jarvis greets after startup | `test_voice_volume_boost_never_clips` |
| Name | Wake greetings use the honorific ("boss"), not the config name | `test_wake_greeting_uses_the_honorific…` |

Not verifiable here: the real Windows sign-in timing, Chrome coming to the front from a background process, the loudness on the laptop speakers. These need the user's shutdown/restart test.

Tests: **519 passed**; ruff clean.

### Feature 1, round 2 (2026-12-14): nothing appeared after a restart; add the sleep/hide loop

Live result: after a real restart, no JARVIS window appeared on the taskbar (user screenshot) and calling did nothing. The cause is unknown from here: either autostart was not on, or Jarvis crashed at sign-in. The old launcher used `start ... jarvis.exe`, so a crash closed the window instantly, and nothing was logged.

| Item | Change | Evidence |
|---|---|---|
| Visible failures | New launcher: restarts itself minimized (`start "JARVIS" /min "%~f0" run`), runs Jarvis in that window, and on an error keeps it open (`if errorlevel 1 … pause`) | `test_autostart_script_starts_jarvis_minimised` (updated) |
| Startup log | `--startup` tees all output (UTF-8) to `.openjarvis/logs/startup.log` | `test_startup_output_is_logged_to_a_file` |
| Diagnostics | `jarvis autostart status` shows whether it's on, whether jarvis.exe exists, warns about the old launcher, and prints the last startup log. `jarvis autostart test` runs the launcher exactly as Windows does, so no reboot is needed to test | code |
| Sleep loop | More goodbye phrases ("take rest", "catch you later", "talk to you later", "that is all", "you may leave", "see you tomorrow"…), with guards for the user's own rest. Goodbye → speak, sleep, **close the HUD window**; calling → reopen the HUD + greet. `desktop.hud_hide_when_sleeping = true` | `test_goodbye_hides_jarvis_and_calling_brings_it_back_in_a_loop` (hide, show, hide), `test_goodbye_phrases` (8) |
| Name | Sleep replies use "boss" too | same loop test |

Tests: **529 passed**; ruff clean.

## Feature 2 (2026-12-14): security pack (`desktop/security.py`)

The user asked for four legal tools, voice-controlled and explained. Scope kept to public, own or authorised data.

| Tool | Voice | How / safety | Evidence |
|---|---|---|---|
| Public lookup | "look up the company Infosys", "look up GitHub user torvalds" | Wikipedia opensearch + REST summary; GitHub public users/repos API; names its sources. **Refuses private-person dossiers** (address, phone, family, account hunting) before any request | `test_company_lookup…`, `test_github_lookup…`, `test_private_person_dossiers_are_refused_without_any_request` |
| Contact book | "remember Rahul's email is rahul at gmail dot com", "note that I discussed the internship with Rahul", "what did I discuss with Rahul last week", "forget contact Rahul" | Only what the user says; `~/.openjarvis/contacts.json`; fuzzy names (Whisper's "Rahool"); spoken emails normalised | `test_contact_book_remembers_only_what_you_say`, `test_spoken_emails` |
| Breach monitor | "add my email …", "check if my email has been leaked" | Own registered emails only → XposedOrNot (free, no key). Passwords never by voice: `jarvis security password` (getpass) → HIBP range API, only 5 SHA-1 chars sent | `test_breach_check_for_your_own_email`, `test_password_check_sends_only_five_hash_characters`, `test_password_command_sends_only_the_hash_prefix` |
| Network scan | "scan my wifi", "who is connected to my wifi", "call 192.168.1.5 my phone" / "call device 5 my phone", "trust all devices" | Private /24 of this laptop only (public IPs refused); one ping per host + `arp -a`; no ports; flags private (random) MACs; remembers named devices by MAC | `test_scan_lists_devices_and_learns_names`, `test_public_networks_are_never_scanned`, `test_arp_and_mac_helpers` |

Integration: `security` action (SAFE, not planner); `SECURITY_EXPLAINER` in the chat prompt so "is the network scan safe?" / "how does the breach check work?" get accurate answers. Questions about a feature never run it ("is the network scan safe" used to trigger a scan in testing; fixed). The welcome briefing adds a "Security: …" line. At startup a background `daily_check` (breaches once a day; Wi-Fi scan only after devices are named) announces new problems. `desktop.security_daily_check = true`. CLI: `jarvis security status|password`.

Not testable here: the real XposedOrNot / HIBP / Wikipedia / GitHub responses from the laptop's network, and `ping`/`arp -a` on Windows (parsers tested with real Windows `arp -a` text).

Tests: **569 passed** (34 new in `test_security.py`, 2 in the CLI); ruff clean.

Next milestone: **M3, persistent memory** (conversation history across sessions in SQLite, per-project memory from `.jarvis/`, retrieval into the prompt, "what were we doing yesterday").

## Next exact steps
1. User live test of M1 (in this order):
   - "build me an e-commerce website with login and cart";
   - while it's building: "what are you doing", "go ahead and build it completely",
     "make the background darker", "pause the build", "resume the build";
   - "collect today's trending news";
   - close Jarvis mid-build, start it again, then "continue building".
   - Send the log, plus any `.jarvis/repairs/*.md` files if a repair still fails.
1b. Live test of M1.1: "build me an e-commerce website with login and cart" (watch VS Code, the log window, the dashboard and Chrome); describe an app in chat, then say "build it as I told you"; "fix all errors"; "what's today's top news" (needs GROQ_API_KEY for the fallback).
2. M2 (remaining): non-blocking web tasks. Move `run_task` (the web agent) into a background job,
   like Forge. `io.ask` becomes a question posted to the shared channel (like Forge
   approvals), answered by the main voice loop. Add priority handling: emergency →
   stop → question about the task → change → new task.
3. M3: persistent memory. Save the chat history across sessions (SQLite), and keep a
   per-project memory (`.jarvis/` already holds spec, history and repairs). Retrieve
   the relevant pieces into the prompt. Support "what were we doing yesterday".
