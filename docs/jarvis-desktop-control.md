# Jarvis desktop control (Windows)

`jarvis assistant` listens for your voice and controls your PC: apps, websites,
files, volume, media, screenshots, lock and power.

## How Jarvis understands you

1. **Simple commands** ("open YouTube", "volume to 30%") use fast rules, which respond instantly.
2. **Complex or unclear requests** ("open VS Code, make a folder and write a Java program in it") go to the
   **AI planner**: the local model reads the whole sentence and returns steps in JSON mode, chosen only
   from the action list. Each step passes the same safety checks.
3. **Questions and conversation** go to the chat model, which answers like a friend and never pretends it did something.

## The HUD (3D control center)

`jarvis assistant` opens the **J.A.R.V.I.S.** control center (a frameless Chrome/Edge app window):

- a **holographic AI figure** (WebGL, three.js bundled locally): a 3D particle bust with scan lines, halo rings,
  a light beam and a podium. It reacts to your voice and changes colour:
  blue = listening, amber = thinking, cyan = speaking, red = problem
- a **mic button** on the podium: click to turn listening off (privacy) or on, and a live **waveform**
- a **boot sequence** and a spoken greeting by name when Jarvis starts (`greeting = false` to turn it off)
- **System** panel: live CPU, memory, battery, and whether desktop control is active or paused
- **Quick actions**: YouTube, VS Code, Spotify, Downloads, screenshot, desktop, volume, mute, brightness, settings, lock
- **Activity** log, **captions**, a **Yes / No** bar when Jarvis asks to confirm
- a **command box**: type anything you would say. It goes through the same safety checks
  (shutdown/restart still need the keyboard in the terminal)
- **Stop** (or Esc): stops speaking and cancels a question. "Emergency stop" by voice pauses everything.
Keep it on top of other windows with PowerToys "Always on Top" (Win+Ctrl+T). Turn it off with `--no-hud`
or `hud = false` under `[desktop]`.

## Safety model

| Level | Examples | What happens |
|---|---|---|
| Safe | open or close apps, websites and tabs, search, play music, create folders, files and code projects, find files, volume, media, screenshot | Runs immediately (apps close like clicking X, so they still ask to save) |
| Confirm | delete (to the Recycle Bin), move, rename, lock the PC | Jarvis asks "Should I ...?" and you say **yes** or **no** (30 s timeout) |
| Critical | shutdown, restart, sleep | A spoken yes **and** typing `YES` on the keyboard |

- Jarvis only uses a **fixed list of actions**. The AI never runs shell commands.
- Files: only inside your user folder plus `extra_folders`, never AppData, .ssh or Jarvis's own config.
- Jarvis never creates or opens programs and scripts (.exe, .bat, .ps1 ...) by voice.
- **Voice lock**: only the enrolled voice is obeyed. It is a filter, not a password: a recording of
  your voice could pass. That's why risky actions still ask for confirmation.
- **Emergency stop**: say "Jarvis, emergency stop" (works from *any* voice) to cancel and pause
  everything. Say "Jarvis, resume" to continue. "Jarvis, stop" cancels a pending question.
- Every request is logged to `~/.openjarvis/desktop_actions.jsonl`.

## Setup

```powershell
# 1. Speaker model for the voice lock (keeps your current torch)
uv run --no-sync python -c "from openjarvis.desktop.voiceprint import install_hint; print(install_hint())"
#    run the two commands it prints

# 2. Enroll your voice (6 sentences, ~2 minutes)
uv run --no-sync jarvis voice-enroll

# 3. Start
uv run --no-sync jarvis assistant
```

Options: `--push-to-talk` (press Enter before each command), `--typed` (type commands to test,
no mic), `--no-voice-lock`, `--no-wake-word`, `--no-speak`.

## Config (`~/.openjarvis/config.toml`)

```toml
[desktop]
project_path = "C:\\Users\\arasu\\OneDrive\\Desktop\\OpenJarvis-main\\OpenJarvis-main"
browser = "chrome"            # "" = Windows default browser
extra_folders = ""            # e.g. "D:\\Study, E:\\Projects"
always_confirm = ""           # e.g. "create_file, open_app"
user_name = "Mahisha"         # how Jarvis talks to you
github_user = "perarasu2713"  # "open my portfolio repository"
hud = true                    # animated Jarvis window
voice_threshold = 0.0         # 0 = calibrated at enrollment; raise to be stricter

[desktop.apps]                # your own apps
postman = "C:\\Users\\arasu\\AppData\\Local\\Postman\\Postman.exe"

[desktop.websites]            # your own sites
college = "https://example-college.edu"
```

## Things to say

- "Jarvis, open VS Code" / "open my OpenJarvis project" / "open Chrome"
- "Jarvis, open YouTube" / "play lofi music on YouTube" / "open Chrome and search for Python tutorials"
- "Jarvis, create a folder named Java Practice on my desktop"
- "Jarvis, create a text file containing my study plan" (the model writes it)
- "Jarvis, open Notepad and type: ..." (saved in Documents\Jarvis Notes and opened)
- "Jarvis, find my resume PDF", then "open it"
- "Jarvis, open my Downloads folder"
- "Jarvis, volume up" / "mute" / "next song" / "pause the music"
- "Jarvis, battery" / "what's the time" / "take a screenshot" / "how is my PC" (CPU and RAM)
- "Jarvis, show desktop" / "switch window" / "maximize" / "snap left"
- "Jarvis, set brightness to 60" / "make the screen brighter" (laptop screens)
- "Jarvis, open wifi settings" / "bluetooth settings" / "display settings"
- "Jarvis, open VS Code, create a folder and write a Java program to reverse a string"
- "Jarvis, open Chrome and search for movies" (one search, in Chrome)
- "Jarvis, open Downloads and open my resume" (your resume document, not a .zip)
- "Jarvis, open my NeuroDrive AI repository" (finds your repo even when misheard)
- "Jarvis, ask ChatGPT how to reverse a linked list" (opens ChatGPT with the question)
- "Jarvis, close the application I just opened" → "yes"
- "Jarvis, delete old notes.txt from desktop" → "yes"
- "Jarvis, lock my computer" → "yes"
- Anything else, like "Jarvis, what is polymorphism?", is answered by the local model.
