# Jarvis Stage 15: builds projects, camera pop-up, fixes

## "Jarvis, build me a portfolio website"

You can say things like:

- "Build me a portfolio website with a dark neon theme"
- "Create a snake game"
- "Make a calculator app"
- "Make a python project for library management"

What Jarvis does:

1. It plans the project with the strongest free model, then tells you what it
   will build and how many files that takes.
2. It creates a new folder in `Desktop\Jarvis Projects\<name>`. It never writes
   into an existing folder.
3. It writes every file and opens the folder in VS Code.
4. It tests the project:
   - A website is loaded in a hidden browser. Jarvis presses its buttons and
     collects JavaScript errors, console errors and missing files.
   - A Python project runs only after Jarvis asks "Shall I run main.py?" and you
     say yes. It runs for up to 20 seconds, and Jarvis reads any error.
5. It fixes the errors itself. The errors and the code go back to the model,
   the fixed files are saved and the test runs again, up to 3 rounds.
6. It shows the result. A website opens in your browser. For a Python program,
   Jarvis tells you what it printed.

Limits for now:

- Websites are plain HTML, CSS and JavaScript (no npm, React builds or
  installs).
- Python projects use the standard library only.
- Nothing is installed on your PC.

## Camera pop-up

When you ask about something you are holding ("what is this?", "can you see the
object in my hand?"), a pop-up opens in the middle of the HUD. It shows the
object, your question and the answer. The pop-up hides by itself about 3
seconds after Jarvis finishes speaking. It does not stay on the right side any
more. If you ask a follow-up question ("what is it used for?", "what are these
used for?"), the pop-up opens again for that answer.

## Fixes from the Stage 14 log

- These now use the camera, where before Jarvis said "I can't see":
  - "Can you see the object in my hand?"
  - "There's this object in my hand"
- Task list:
  - "Add the DBMS task, my task" now adds it.
  - "What tasks are left today?" and "Is the DBMS task pending or completed?"
    now read your list, including what you finished today.
  - Your capitals are kept ("DBMS").
  - The chat brain also knows your list.
- "Check my system status" now gives CPU, memory, battery and disk.
- "Okay Jarvis, go to sleep" works even when the voice check is unsure. Going to
  sleep can't do any harm.
- Swiggy got stuck scrolling to the search box. Now:
  - The web agent clicks or types into an element directly, even when it is just
    off screen.
  - It uses search pages straight away (swiggy.com/search?query=…,
    amazon.in/s?k=…).
  - After 3 scrolls in a row, it is told to stop scrolling.
- **Esc no longer stops tasks.** In the HUD, Esc only leaves full screen. Use
  Shift+Esc or the STOP button to stop. The Swiggy task said "Okay, I stopped"
  because Esc was pressed.
- Speech: Jarvis now gives Whisper extra word hints (DBMS, VS Code, GitHub,
  Swiggy, Zomato, YouTube, phone), so it mishears these less. Add your own in
  `vocabulary = "..."` under `[desktop]`.
- File search: if a file isn't found in Desktop, Downloads, Documents or your
  home folder, Jarvis also searches your other drives (D:, E:…).
- Action requests that reach the chat brain no longer get "just say Jarvis…".
  Jarvis asks you to say it once more.
