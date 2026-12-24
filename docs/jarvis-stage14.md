# Jarvis Stage 14: welcome, hologram HUD, camera, and fixes

## Starts with Windows and welcomes you

```powershell
uv run --no-sync jarvis autostart on      # off / status
```

This puts `Jarvis.cmd` in your Windows Startup folder. Every time you sign in,
Jarvis does the following:

1. waits a few seconds for Wi-Fi and sound,
2. opens the HUD full screen (press F11 or Esc in the window to leave full screen),
3. says a welcome briefing, for example: *"Hello boss. Good morning, and welcome
   back. All systems are online and running smoothly. It's 8:05 AM on Monday,
   the 14th of December. Chennai is 27 degrees and partly cloudy, with no rain
   expected. Battery is at 92 percent and charging, the processor is at 12
   percent and memory at 61 percent. On today's agenda: finish the DBMS record
   and push Jarvis to GitHub. Where would you like to begin?"*
4. opens your `startup_apps`, if you set any,
5. stays awake and listens.

When you open the lid after sleep, Jarvis says a short "Welcome back" briefing.
The first "Hey Jarvis, good morning" of the day also gives you the briefing.

Settings in `[desktop]` of `~/.openjarvis/config.toml`:

```toml
honorific = "boss"              # "Hello boss"
startup_apps = "vs code, chrome" # opened after the welcome (optional)
hud_fullscreen = true
camera_index = 0
```

## Today's list

You can say:

- "Add finish the DBMS record to my tasks"
- "Remind me to call Amma"
- "What's on my list?"
- "Mark DBMS record as done"
- "I finished the DBMS record"
- "Clear my list"
- "Brief me", or "give me my daily briefing"

The list is saved in `~/.openjarvis/today.json`. Items that aren't done carry
over to the next day.

## The hologram HUD

The new interface fills the whole screen:

- A 3D neural core made of particles, rings and a lattice. It breathes with your
  voice, and its colour changes with the state: cyan when idle, green when
  listening, amber when thinking, red on errors.
- AR viewport brackets, rulers, a scanning beam and callouts linked to the core.
- Panels:
  - System vitals: CPU, RAM, GPU, disk and battery.
  - Network and CPU history.
  - Core link: brain, voice lock and GPU.
  - Today's agenda.
  - Visual analysis.
  - Activity.
- Weather now, plus the next five days.
- Keys: `/` types a command, `M` turns the microphone on or off, `F` switches
  full screen, and `Esc` stops.

The earlier HUDs are still available at `http://127.0.0.1:8765/holo` and `/classic`.

## "Jarvis, what is this?" (camera)

Install the camera library once. `--no-deps` keeps your other packages unchanged:

```powershell
uv pip install opencv-python --no-deps
```

Then hold something up and ask:

- "Jarvis, what is this?"
- "What am I holding?"
- "Which fruit is this?"
- Follow-up questions within 3 minutes: "What is it used for?", "How much does
  it cost?"

Jarvis takes a still picture and shows the object in the HUD, with AR brackets
and a label. It does not open a camera window. A free vision model then names
the object: Gemini first, then Llama 4 Scout on Groq, then GPT-4.1 mini on
GitHub. The picture is not saved anywhere.

Optional: `uv pip install ultralytics` adds local YOLO detection, which crops the
main object before it is sent. It is not needed. Install it only if you're happy
for pip to add torchvision.

## Fixes from the Stage 13 log

- Your answers to Jarvis's questions now continue the request. For example,
  after "Which website?" you can say "Swiggy", and after "What size?" you can
  say "XXL".
- Common mishearings are corrected: "opens wiki" becomes "open Swiggy", and
  "double excel" becomes "XXL".
- "No, no. Search for an XXL shirt on Amazon" is understood as a new request.
- Website tasks never go to the chat model. Jarvis no longer says "I can't
  place orders".
- Web agent changes:
  - It searches first.
  - It ignores side panels that only look like pop-ups.
  - It asks "Should I keep going?" instead of stopping after many steps.
  - It never asks for usernames or passwords. Instead, it asks you to sign in
    yourself in the Jarvis browser window.
  - If you ask something else during a task ("can you check my battery"), it
    leaves the task and does that.
  - "Close the GitHub window" closes the task's browser.
- Online compiler: the code is typed into the editor and run. It is no longer
  only copied to the clipboard.
- "Close the online Java compiler" now finds the tab, whatever the word order.
- Folders:
  - "In my desktop open flutter projects folder" works.
  - "Go to downloads or desktop and open X folder" looks in both.
- Opening files needs every word to match. "Java day 2 pdf" no longer opens
  "Infosys (Day-2).pdf". Jarvis offers the closest names instead.
- "Open my GitHub and create a new repository named python flow" opens
  github.com/new with the name filled in. You press Create.
- "Optimize my CPU usage" lists the apps using the most memory and CPU.
- Questions about recent things are answered from a live web search
  (DuckDuckGo, then Wikipedia). For example: "search and tell me the Avengers
  Doomsday release date", or "latest news about ...".
- "Weather this week" now has a real 7-day forecast.
- Fewer false "(interrupted)":
  - Only "Jarvis …" or "stop/wait" at the start of what you say interrupts.
  - The voice must match.
  - Leftover words like "Rob Jarvis" are not sent to chat.
- Stories and explanations are spoken as flowing sentences, not "First…
  Second…".
