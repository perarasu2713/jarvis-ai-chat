# Website tasks: ordering food, shopping, booking

Say what you want done. Jarvis opens its own Chrome window and does it step
by step, talking with you like a person would:

> **You:** Jarvis, open Swiggy and order some food
> **Jarvis:** On it. Opening Swiggy. … What would you like to order?
> **You:** Chicken biryani
> **Jarvis:** I found Biryani Blues and Paradise. Biryani Blues has chicken biryani for 320 rupees. Which one?
> **You:** Biryani Blues
> **Jarvis:** One chicken biryani from Biryani Blues. The page shows to pay 352 rupees. Shall I go ahead? Say yes to go ahead, or no.
> **You:** Yes, go ahead
> **Jarvis:** Please approve the UPI payment on your phone. Tell me when you're done.

Other things you can say:

* "Order groceries on Blinkit: milk, bread and eggs"
* "Buy a phone case for a Galaxy A54 on Amazon under 300 rupees"
* "Open Amazon and show me new products" / "Compare running shoes on Flipkart"
* "Track my order on Amazon"
* "Book a movie ticket on BookMyShow for tonight"

## One-time setup

1. Install Playwright (the version already listed in the project's lock file):

   ```powershell
   uv pip install "playwright==1.65.1"
   ```

   No extra browser download is needed: Jarvis uses your installed Chrome
   (or Edge).

2. The first time you use a site, Jarvis will ask you to **log in** in its
   window (phone number + OTP) and to set your **delivery address**. Its
   window keeps its own saved profile (`~/.openjarvis/browser`), so you stay
   logged in next time. Your normal Chrome is not touched.

## Safety (enforced in code, not just asked of the AI)

* **Money needs your "yes".** Checkout, place order, pay, buy, book, send,
  delete: Jarvis tells you what and how much, then waits for your spoken yes.
  "No" means nothing is ordered or paid.
* **Jarvis never types secrets.** Passwords, OTPs, card numbers, CVV and UPI
  PINs: it asks you to type them yourself in the window.
* **You approve the payment yourself.** UPI is approved on your phone, and card
  payments need your OTP, so Jarvis can never pay on its own.
* **Websites can't give Jarvis orders.** Page text is treated as data. A page
  saying "ignore your instructions" changes nothing.
* **Stop any time.** Say "cancel" or "stop" when it asks something, or press
  **STOP** in the HUD.

## Good to know

* Website tasks need the online brain (your Gemini key). The local model is
  too small to operate websites reliably.
* Every step is one request to Gemini. On the free tier a long task can hit
  the per-minute limit; Jarvis then waits a few seconds and continues.
* Websites change and some only allow ordering in their phone app. If Jarvis
  can't complete something it says so, and the window stays open for you to
  finish.

## Stage 13: more accurate tasks

- **Sees what a person sees.** Every step reads the page top-to-bottom as it
  appears on screen, including React buttons that are plain `div`s, the
  "- 1 +" stepper that replaces ADD, size pop-ups and the sticky cart bar.
- **Knows whether a click worked.** After each action the agent is told
  "page changed" or "NO visible change". After 4 useless clicks it tries
  another way (mouse click at the centre or a JS click). After 7 it asks you to
  click that one thing yourself, then carries on.
- **Keeps notes (memo)** about what it has already done ("biryani added, ₹249"),
  so it doesn't add the same thing twice.
- **Follow-ups continue.** Within 20 minutes, "add a coke too" works on
  the page that's already open, so the cart is kept. If a question gets the
  answer "open Zomato instead", it switches to that task.
- **Remembers your delivery area** in `~/.openjarvis/web_profile.json`, so
  it asks only once.
- **Money is never spent without you.** Checkout, Place order and Pay buttons always
  ask first and read out the total shown on the page. PINs, OTPs, passwords and
  card numbers are never typed. You type them yourself.
- **Online compilers.** "Write a python program to reverse a string in an
  online compiler" opens Programiz, replaces the editor's code, presses Run,
  and reads out the output.
