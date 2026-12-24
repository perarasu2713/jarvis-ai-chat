# Jarvis Forge: the autonomous Project Builder (Stage 16)

## 1. Assessment of the Stage 15 builder

What existed: `desktop/builder.py`, one class that did four things:

1. planned 4 to 8 files with one JSON call,
2. wrote each file,
3. tested static pages in a hidden browser or ran `main.py`,
4. asked for fixes as JSON containing whole files.

Its test results came through the voice loop.

What went wrong in your log, and why:

| Symptom | Root cause |
|---|---|
| "Couldn't get a fix: Unterminated string…" | Fixes came back as JSON with whole files inside. Long code broke the JSON or hit the output limit. |
| "JavaScript error: Invalid or unexpected token" with no file name | The error came only from the browser at runtime. There was no static syntax check per file, and no detection of files cut off by the output limit. |
| "Build me a real e-commerce website…" went to chat ("I'm not able to build") | The router didn't accept `e-commerce` (hyphen), and the chat prompt didn't know Jarvis can build. |
| "fix all the errors please" went to chat | There were no commands for working on the last project. |
| A blocked voice assistant during builds | The build ran in the voice loop's thread. |
| Not a real full-stack app | The builder only made static pages and small Python programs: no backend, database, API, auth, real test levels or launch. |
| Camera answers took about 30 s | Gemini, whose quota was used up, was tried first with a 25 s timeout. Groq Llama 4 Scout is now first, with a 12 s timeout. |

Kept and reused: the voice pipeline (router → assistant → CLI), the brain chain
(free cloud models with fallback), the HUD server and its event stream, confirmations,
the web-agent Playwright setup, the action log and the config file.
`builder.py` was replaced by the `forge` package. There is now one builder, not two.

## 2. Architecture

```
voice / HUD ──► router (build_project, project_op) ──► assistant ──► CLI
                                                            │
                                         JobManager (background thread, approvals, cancel, history)
                                                            │
                                                     Forge orchestrator
     ┌──────────────┬──────────────┬────────────┬───────────┼────────────┬─────────────┬──────────────┐
  spec agents    stacks/scaffold  code agents  workspace    testing      repair        CI/git/launch
  requirements   static           frontend     safe paths   static       root cause   git commits
  planning       fullstack        backend      .venv, pip   backend/API  SEARCH/      GitHub Actions
  architecture   python           database     secrets      pytest       REPLACE      server + port
  UI/UX design                    API, tests   servers      browser      re-test      Chrome preview
                                  docs                      workflow
```

Package `src/openjarvis/desktop/forge/`:

- `spec.py`: the requirement, planning, architecture and design agents. They
  produce one JSON spec containing:
  - objective, users and features
  - pages
  - a design system (palette, fonts, effects, motion), different for each product type
  - database tables
  - the API contract and how auth works
  - the file plan, with an owner agent for each file
  - the workflows the tests must prove

  The spec is checked and completed by `normalise()`.
- `stacks.py`: the stacks and their fixed scaffold. Jarvis writes the scaffold
  itself (it is not AI-generated): config, database session, PBKDF2 passwords,
  JWT login dependencies, test fixtures, `run.py` and CI.
- `codegen.py`: the frontend, backend, database, API, tests and docs agents.
  Each one sees the spec, the contract, the design system, the scaffold and the
  files already written. A file cut off by the output limit is continued
  automatically.
- `workspace.py`: the safety rules (see section 5), the project `.venv`, the
  allow-listed installs, git checkpoints and backups, `.env` secrets, log
  masking, free ports, and the server process manager.
- `testing.py`: five test levels with evidence (see section 3).
- `repair.py`: the debugging agent. It writes a root-cause sentence plus targeted
  SEARCH/REPLACE edits in plain text (not JSON). Edits that don't match are reported.
- `orchestrator.py`: the pipelines `build`, `fix`, `improve`, `test` and `run`.
- `jobs.py`: background jobs, the live state for the dashboard, approvals,
  cancellation and build history.

### Stack choice

| Request contains | Stack |
|---|---|
| backend, database, login, accounts, orders, admin, e-commerce, shop, booking, chat app, management system, full-stack, API | **fullstack**: FastAPI + SQLAlchemy 2 + JWT + a no-build JS frontend served by the same server; pytest + Playwright |
| python script, CLI, automation | **python** |
| anything else (portfolio, landing page, game, calculator) | **static**: HTML/CSS/JS modules, CDN libraries only if needed |

**PostgreSQL:** the generated code uses SQLAlchemy, so it runs on SQLite with no
setup. To use PostgreSQL, set `builder_database_url` in `config.toml` (or
`DATABASE_URL` in the project's `.env`). Jarvis then adds `psycopg2-binary`.

**React, Vite, Next.js:** these need Node.js and an npm build on your laptop. The
no-build frontend is the default because free models can build and test it
reliably. React can be added later as another stack in `stacks.py`.

## 3. Pipeline (what "done" means)

```
REQUIREMENTS → PLAN/ARCHITECTURE → DESIGN SYSTEM → SCAFFOLD → CODE (file by file)
→ (ask once) DEPENDENCIES in .venv → STATIC CHECKS → BACKEND + API → UNIT TESTS
→ BROWSER TESTS → WORKFLOW TESTS → REPAIR LOOP (re-test after every round)
→ GIT COMMIT + CI FILE → LAUNCH (only after the URL answers 200) → CHROME
```

The test levels:

1. **Static:**
   - `py_compile` of every Python file,
   - `import app.main` (catches import and name errors),
   - JS syntax per file (with `node --check`, or the browser's parser), with
     file and line,
   - local files that the HTML links to but that are missing.
2. **Backend:**
   - start the server from the project's `.venv`,
   - `GET /api/health`,
   - every GET endpoint without parameters, from `/openapi.json`, must not
     return 5xx,
   - the homepage must be served.
3. **Unit:** the project's pytest tests (API, auth, CRUD, 401/403), on a fresh
   SQLite database.
4. **Browser:** Playwright
   - opens every page and follows same-origin links,
   - fills and submits forms with test data, and clicks buttons (not
     delete/logout),
   - collects JavaScript errors, console errors, 5xx responses and missing
     files,
   - takes desktop and phone screenshots, and checks for horizontal overflow on
     phones.
5. **Workflow:** the project's own Playwright test `tests/e2e_test.py`, for
   example "log in → add to cart → place a demo order".

**Repair loop:**

1. All the problems, plus the server log and the earlier attempts, go to the
   debugging agent.
2. The agent returns targeted edits.
3. Jarvis applies them and makes a git commit.
4. Every level runs again.

This repeats up to `builder_max_repairs` rounds (default 4). Jarvis never says
a problem is fixed without that re-run. If problems remain, it says what failed
and what it tried, and the dashboard lists them.

## 4. Voice commands

- "Build me a modern e-commerce website" / "create a complete AI-powered
  healthcare management system" / "develop a real-time chat application" /
  "build me a futuristic portfolio website" / "create an interactive finance
  dashboard". This runs in the background, so you can keep talking to Jarvis.
- "Fix all errors in the project": test, then repair, then launch.
- "Improve the UI of the current project" / "add a wishlist to the website" /
  "make the website dark mode": a targeted change, then test, repair and launch.
- "Run all tests" / "run all tests and show me the working application"
- "Show me the working application" / "open the project folder"
- "How is the build going?" / "list my projects" / "stop building" / "stop the
  project server"
- When Jarvis asks a question during a build, answer with "yes" or "no".

## 5. Safety and control

The following are allowed automatically, but only inside `Desktop\Jarvis Projects\<project>`:

- creating files (only text code types; `..`, absolute paths and Jarvis-owned
  files are refused),
- installing allow-listed packages into the project's own `.venv`,
- git commits,
- starting the app on `127.0.0.1` on a free port.

Jarvis asks before:

- running generated code at all (once per project; set `builder_auto_run = true`
  to skip the question),
- installing any package that isn't on the allow-list.

Never done by the builder:

- deleting or overwriting other folders (a new project always gets a new folder),
- running admin or system commands, or global installs,
- pushing to GitHub or deploying,
- real payments: payments in generated shops are demo/sandbox and labelled as such.

Secrets: the `SECRET_KEY` is random, stored in `.env`, kept out of git by
`.gitignore`, and masked in every log line and in the HUD.

Cancel with "stop building" or the CANCEL button. Recovery: every stage is in
git (`git log` in the project), and "fix all errors" continues an interrupted
build.

## 6. Dashboard

On the main HUD, the PROJECT BUILDER panel shows the live stage, progress and
errors. Click it, or open `http://127.0.0.1:8765/builder`, for the full page:

- the pipeline with the status of each stage and a progress ring,
- a live preview (the running app in a frame), screenshots from the browser
  tests, and the specification (features, design system with colour swatches,
  API contract, workflows),
- the terminal log,
- tests with evidence, current errors, the self-repair history (root cause,
  files changed, re-test result), and the files with their owner agent,
- approval YES/NO, CANCEL, FIX ERRORS, RUN TESTS, OPEN APP, OPEN IN VS CODE, and
  the project history.

Everything on the page comes from the running job (`/builder/state`). Nothing
is hard-coded.

## 7. Acceptance test (run here)

The full e-commerce pipeline was run with a scripted stand-in for the AI model
(the cloud keys are on your PC). That stand-in supplied a real FastAPI shop
with two planted bugs:

- a backend 500 error (sorting by a column that doesn't exist),
- a frontend error (a JavaScript function that doesn't exist).

Real results:

- `uv venv` was created and 8 packages were installed.
- The server started.
- The API check found the 500 error, and pytest failed on it. Repair round 1
  fixed `app/routers/products.py`.
- The browser test found "renderWishlist is not defined". Repair round 2 fixed
  `static/js/app.js`.
- After repair round 2 every level passed:
  - 28 files checked,
  - 8 endpoints,
  - 3 unit tests,
  - 12 buttons and 2 forms clicked in the browser,
  - the workflow test passed: log in → add to cart → demo order.
- Results: 4 git commits, CI file written, the browser opened only after
  checking the URL.

What still depends on your free models: the quality of the specs, the code and
the fixes. For large apps, the free daily quotas can run out partway through.
If that happens, say "fix all errors" later to continue.
