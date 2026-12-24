# ruff: noqa: E501  (long regexes)
# fmt: off
"""Turn what you said into structured actions (or a chat question).

1. Clean up the transcript: split words Whisper glued together
   ("OpenYouTube" -> "open youtube"), fix common mishearings, drop "Jarvis"
   and polite filler.
2. Split "X and Y" / "X, Y" into separate commands when both halves are
   commands ("volume up and play some music on YouTube").
3. Match each command with fast, predictable rules. Close-enough names are
   accepted ("Lingedin" -> LinkedIn).
4. Only if a sentence looks like a command and no rule matches, the local model
   may pick ONE action from the catalog as JSON. Everything is validated and
   risk-checked by the policy before it runs.
"""

from __future__ import annotations

import difflib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from openjarvis.desktop.catalog import (
    ACTION_SPECS,
    APP_ALIASES,
    APPS,
    LOCATIONS,
    SEARCH_ENGINES,
    WEBSITES,
)
from openjarvis.desktop.models import Action


@dataclass
class Intent:
    kind: str  # action | multi | stop | emergency | resume | yes | no | chat | ask | unknown
    action: Optional[Action] = None
    text: str = ""
    actions: Optional[List[Action]] = None


# ── transcript clean-up ──────────────────────────────────────────────────

_WAKE = r"(?:jarvis|jervis|javis|jarvas|jarves|jarvish|jarviz)"
_FILLER_START = re.compile(
    rf"^(?:(?:hey|hi|hello|ok|okay|yo)\s+)?{_WAKE}[\s,.!:]*|"
    r"^(?:please|kindly|can you|could you|would you|will you|i want you to|"
    r"i want to|i need you to|i'd like you to|go and|just|now)\s+",
)
_FILLER_END = re.compile(r"\s+(?:please|for me|now|right now|jarvis)$")

# Whisper glues and mishears names; fix them before matching.
_SPOKEN_FIXES = [
    (r"\byou tube\b", "youtube"),
    (r"\blin(?:k|g)(?:ed|d)? ?in\b", "linkedin"),
    (r"\bgit hub\b", "github"),
    (r"\bchat ?g ?p ?t\b|\bchar ?g\w*vity\b|\bchat ?gpd\b|\bchat ?gbt\b|\bchad gpt\b|\bchatgbt\b", "chatgpt"),
    (r"\bperplex\w*\b", "perplexity"),
    (r"\binsta ?gram\b|\binsta\b", "instagram"),
    (r"\bwhat'?s ?app\b", "whatsapp"),
    (r"\bface book\b", "facebook"),
    (r"\bnote ?pad\b", "notepad"),
    (r"\bleet ?code\b", "leetcode"),
    (r"\bspot ?ify\b|\bspotifi\b|\bsportify\b|\bfortify\b|\bspotty ?fly\b|\bspot a fly\b", "spotify"),
    (r"\bv\.? ?s\.? ?(?:code|core|cold|coat|cod|court)\b|\bvisual studio\b(?! code)", "vs code"),
    (r"\bopen jarvis(?= project)", "openjarvis"),
    (r"\bcomput\w*\b", "computer"),
    (r"^(?:watch|what|watts?) (?:is )?the time\b", "what's the time"),
    (r"\bin the youtube\b", "on youtube"),
    # "my resume" is often heard as "may receiving", "my resuming", "me resume"
    (r"\b(?:may|my|me|mai) (?:receiving|reseeing|resuming|resumee|re sume|resum[ae]y?|rezoom\w*)\b", "my resume"),
    (r"\br[eé]sum[eé]\b", "resume"),
    # Shopping words Whisper mishears
    (r"^opens? (?:wiki|swiki|swigi|swiggie)\b", "open swiggy"),
    (r"\b(?:swiggie|swigi|swiki|squiggy)\b", "swiggy"),
    (r"\b(?:zomatto|tomato app|zometo)\b", "zomato"),
    (r"\b(?:double|2) ?(?:excel|x ?l|xls)\b", "xxl"),
    (r"\b(?:triple|3) ?(?:excel|x ?l|xls)\b", "xxxl"),
    (r"\bflip ?cart\b", "flipkart"),
    (r"\bplutter\b|\bfluter\b", "flutter"),
    (r"^(?:built|bilt|bild) me\b", "build me"),
    (r"^(?:picks|fixes|fix up|pix) (all|the|every|any)\b", r"fix \1"),
]


# Whisper changes verb forms ("Jarvis opens Spotify", "Jarvis locked my computer").
_VERB_FORMS = [
    (r"(^|\band |, )(?:opens|opened|opening)\b", r"\1open"),
    (r"(^|\band |, )(?:locks|locked|locking)\b", r"\1lock"),
    (r"(^|\band |, )(?:plays|played|playing)\b", r"\1play"),
    (r"(^|\band |, )(?:closes|closed|closing)\b", r"\1close"),
    (r"(^|\band |, )(?:searches|searched|searching)\b", r"\1search"),
    (r"(^|\band |, )(?:creates|created|creating)\b", r"\1create"),
    (r"(^|\band |, )(?:starts|started|starting)\b", r"\1start"),
    (r"(^|\band |, )(?:launches|launched|launching)\b", r"\1launch"),
    (r"(^|\band |, )(?:takes|took|taking)\b", r"\1take"),
    (r"(^|\band |, )(?:writes|wrote|writing)\b", r"\1write"),
    (r"(^|\band |, )(?:reduces|reduced|reducing)\b", r"\1reduce"),
]
_LEAD_NOISE = re.compile(r"^(?:a|are|r|uh+|um+|so|and|okay so|ok so|alright|well|now)\s+")


def _unglue(text: str) -> str:
    """OpenYouTube -> Open You Tube, VolumeUp -> Volume Up."""
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text)


def normalize(text: str) -> str:
    t = _unglue(text.strip()).lower()
    t = re.sub(r"[“”\"]", "", t)
    for pattern, fixed in _SPOKEN_FIXES:
        t = re.sub(pattern, fixed, t)
    t = t.rstrip(" .!?")
    for _ in range(4):
        new = _FILLER_START.sub("", t).strip(" ,")
        if new == t:
            break
        t = new
    t = _FILLER_END.sub("", t)
    t = re.sub(r"\s+", " ", t).strip(" ,.")
    for _ in range(2):
        t = _LEAD_NOISE.sub("", t)
        t = _FILLER_START.sub("", t).strip(" ,")
    for pattern, fixed in _VERB_FORMS:
        t = re.sub(pattern, fixed, t)
    for pattern, fixed in _SPOKEN_FIXES:
        t = re.sub(pattern, fixed, t)
    return t


def folder_name(text: str) -> str:
    """'java folder each edit' -> 'java'; 'java folder you have created earlier' -> 'java'."""
    t = text.strip()
    m = re.match(r"^(.*?)\s*\bfolders?\b", t)
    if m and m.group(1).strip():
        t = m.group(1)
    t = re.sub(r"\s+\b(?:that|which|where|you|i|we)\b.*$", "", t)
    t = re.sub(r"^(?:the|my|our|a)\s+", "", t)
    return t.strip()


# ── helpers ──────────────────────────────────────────────────────────────

_LOC_WORDS = "|".join(sorted(LOCATIONS, key=len, reverse=True))
_LOC_TAIL = re.compile(
    rf"\s+(?:on|in|inside|into|to|at)\s+(?:my\s+|the\s+)?({_LOC_WORDS}|project)(?:\s+folder)?$"
)
_STRONG_VERBS = re.compile(
    r"^(open|launch|start|run|close|quit|exit|kill|create|make|delete|remove|rename|"
    r"move|copy|lock|shut|restart|reboot|turn|increase|decrease|raise|lower|mute|"
    r"unmute|play|pause|take|download|install|uninstall|send|post|upload|click|"
    r"type|write|search|find|set|switch|minimize|maximise|maximize|ask)\b"
)
# Words that suggest a computer command even when the sentence is unclear.
_COMMANDISH = re.compile(
    r"\b(open|launch|play|close|lock|create|folder|file|youtube|spotify|notepad|"
    r"chrome|vs code|volume|mute|screenshot|delete|restart|shut ?down|instagram|"
    r"desktop|downloads|documents)\b"
)
_SOFT_VERBS = re.compile(r"^(show|go to|navigate|look|locate|check|save)\b")
_SEARCHABLE = "youtube|google|github|wikipedia|amazon|stack overflow"
_VSCODE = {"vs code", "visual studio code", "code", "vscode"}


def _a(_action: str, /, **params) -> Intent:
    clean = {k: v for k, v in params.items() if v not in (None, "")}
    return Intent("action", Action(_action, clean))


def _strip_words(name: str) -> str:
    n = re.sub(r"\b(the|my|some|an|a|app|application|website|site|web ?site)\b", " ", name)
    return re.sub(r"\s+", " ", n).strip()


def _closest(name: str, choices) -> Optional[str]:
    """Accept near-misses from speech recognition ("lingedin" -> "linkedin")."""
    choices = list(choices)
    if name in choices:
        return name
    squashed = name.replace(" ", "")
    for c in choices:
        if c.replace(" ", "") == squashed:
            return c
    if len(squashed) < 4:
        return None
    match = difflib.get_close_matches(name, choices, n=1, cutoff=0.8)
    return match[0] if match else None


def _site_key(name: str, user_sites=()) -> Optional[str]:
    n = _strip_words(name)
    if re.match(r"^[a-z0-9-]+(\.[a-z0-9-]+)+(/\S*)?$", n):
        return n
    return _closest(n, list(WEBSITES) + list(user_sites))


def _app_key(name: str, user_apps=()) -> Optional[str]:
    n = _strip_words(name)
    return _closest(n, list(APPS) + list(APP_ALIASES) + list(user_apps))


def _split_location(text: str):
    m = _LOC_TAIL.search(text)
    if m:
        return text[: m.start()].strip(), m.group(1)
    return text.strip(), None


def _restore_case(raw: str, lowered: str) -> str:
    """Recover original capitalisation of a fragment ("Java Practice")."""
    if not lowered:
        return lowered
    source = _unglue(raw)
    idx = source.lower().find(lowered)
    return source[idx : idx + len(lowered)] if idx >= 0 else lowered


def _describes_content(text: str) -> bool:
    """'a simple java program' / '5 lines about you' -> ask the model to write it."""
    return bool(
        re.match(
            r"^(a|an|some|the|my|few|short|simple|sample|small|\d+|one|two|three|four|five|ten)\b|"
            r"^(about|code|program|essay|letter|paragraph|story|poem|list|summary|notes? on)\b",
            text,
        )
    ) or " about " in f" {text} "


def _clean_query(q: str) -> str:
    # "search google or chrome for X" -> "X"
    q = re.sub(r"^(?:or |and )?(?:google |chrome |the internet |the web )*(?:or (?:google|chrome) )?(?:for |about )", "", q)
    return re.sub(r"^(some|a|the|me) ", "", q).strip()


# ── single command rules ─────────────────────────────────────────────────


def _parse_one(t: str, raw: str, user_apps=(), user_sites=()) -> Intent:
    # power
    pc = r"(?:my |the |me )?(?:computer|pc|laptop|system|machine)"
    if re.match(rf"^(shut ?down|turn off|power off|switch off)( {pc})?$", t):
        return _a("shutdown_pc")
    if re.match(rf"^(restart|reboot)( {pc})?$", t):
        return _a("restart_pc")
    # "go to sleep" alone is for Jarvis itself; the PC must be named.
    if re.match(rf"^(put )?{pc} to sleep$|^sleep {pc}$", t):
        return _a("sleep_pc")
    if re.match(rf"^lock( {pc}| (?:the |my )?screen)?$", t):
        return _a("lock_pc")

    # volume / media
    if re.search(r"\bunmute\b", t):
        return _a("volume", direction="unmute")
    if re.match(r"^mute( (the )?(volume|sound|audio|computer|speakers))?$", t):
        return _a("volume", direction="mute")
    if re.search(r"\bvolume\b|\b(louder|quieter)\b|\bsound\b", t):
        level = re.search(r"\b(\d{1,3})\s*(?:%|percent|per cent)?", t)
        if level and re.search(r"\b(to|at|set|make|put)\b", t):
            return _a("volume", direction="set", level=min(100, int(level.group(1))))
        if re.search(r"\b(completely|fully|zero|minimum|lowest|silent)\b", t) and re.search(r"\b(reduce|down|lower|decrease|minimum|zero|silent|lowest)\b", t):
            return _a("volume", direction="set", level=0)
        if re.search(r"\b(max|maximum|full|fully|highest|100)\b", t) and not re.search(r"\b(reduce|down|lower|decrease)\b", t):
            return _a("volume", direction="set", level=100)
        steps = None
        n = re.search(r"\bby (\d{1,3})", t)
        if n:
            steps = max(1, int(n.group(1)) // 2)
        if re.search(r"\b(up|increase|raise|louder|higher|more|full)\b", t):
            return _a("volume", direction="up", steps=steps)
        if re.search(r"\b(down|decrease|lower|reduce|quieter|less)\b", t):
            return _a("volume", direction="down", steps=steps)
    m = re.match(r"^(pause|stop|play|resume) (?:the )?(music|song|video|media|playback|track)$", t)
    if m:
        return _a("media", command=m.group(1))
    m = re.match(r"^(next|previous|skip)( (song|track|video))?$|^(play|pause|resume)$", t)
    if m:
        return _a("media", command=(m.group(1) or m.group(4)))

    # info: "what is my cpu usage and my battery percentage" -> both
    if not re.search(r"\b(settings|open|saver|mode)\b", t):
        topics = []
        if re.search(r"\b(cpu|processor|ram|memory|performance|system status)\b", t):
            topics.append("status")
        if re.search(r"\bbattery\b", t):
            topics.append("battery")
        if re.search(r"\b(disk|storage)\b|\bfree space\b", t):
            topics.append("disk")
        if len(topics) > 1:
            return _a("system_info", topic=",".join(topics))
    if re.search(r"\bbattery\b", t):
        return _a("system_info", topic="battery")
    if re.search(r"\b(disk|storage) space\b|\bhow much (space|storage)\b|\bfree space\b", t):
        return _a("system_info", topic="disk")
    if re.match(r"^(what('s| is) the |tell me the |current )?time( is it)?( right)?( now)?$|^what time is it|^what's the time", t):
        return _a("system_info", topic="time")
    if re.match(r"^(what('s| is) )?(today's |the )?date( today)?$|^what day is (it|today)|^what('s| is) today'?s date", t):
        return _a("system_info", topic="date")
    if re.search(r"\b(take|capture|grab)( a)? screen ?shot\b|^screen ?shot$", t):
        return _a("screenshot")
    if re.search(r"\bwhat (apps|applications|programs) are (open|running)\b", t):
        return _a("list_apps")
    if re.search(
        r"\b(?:optimi[sz]e|speed up|free up|reduce)\b.*\b(?:cpu|ram|memory|pc|computer|laptop|system|usage)\b"
        r"|\bwhat(?:'s| is) (?:using|eating|slowing)\b|\b(?:slow|lagging|hanging)\b.*\b(?:pc|computer|laptop|system)\b",
        t,
    ):
        return _a("system_info", topic="top")
    if re.search(
        r"\bhow(?: is|'s| are)? (?:my |the )?(?:whole |overall |entire )?(?:pc|computer|laptop|system)(?: is)? (?:running|doing|working|performing)\b"
        r"|\bsystem (?:health|level|levels|running|condition|report|check|status)\b|\b(?:pc|computer|laptop) (?:health|status)\b",
        t,
    ):
        return _a("system_info", topic="status,battery,disk")
    if re.search(r"\b(cpu|processor|ram|memory) (usage|status|use)\b|\bsystem status\b|\bhow (is|'s) my (pc|computer|laptop|system)\b", t):
        return _a("system_info", topic="status")

    # windows
    if re.match(r"^(show|go to|take me to) (the |my )?desktop$|^minimi[sz]e (all|everything|all windows)$", t):
        return _a("window", command="show_desktop")
    if re.match(r"^(switch|change) (the )?(window|windows|app|apps|application)$|^next window$|^alt tab$", t):
        return _a("window", command="switch")
    if re.match(r"^(show )?(all )?(open )?windows$|^task view$", t):
        return _a("window", command="task_view")
    m = re.match(r"^(maximi[sz]e|minimi[sz]e)( (the |this |current )?(window|app|screen))?$", t)
    if m:
        return _a("window", command="maximize" if m.group(1).startswith("maxim") else "minimize")
    m = re.match(r"^(?:snap|move)(?: (?:the |this )?window)?(?: to the)? (left|right)$", t)
    if m:
        return _a("window", command=f"snap_{m.group(1)}")

    # brightness
    if re.search(r"\bbrightness\b|\b(brighter|dimmer)\b|\bscreen (light|bright)", t):
        level = re.search(r"\b(\d{1,3})\s*(?:%|percent)?", t)
        if level and re.search(r"\b(to|at|set|make|put)\b", t):
            return _a("brightness", direction="set", level=min(100, int(level.group(1))))
        if re.search(r"\b(max|maximum|full|highest)\b", t):
            return _a("brightness", direction="set", level=100)
        if re.search(r"\b(up|increase|raise|brighter|higher|more)\b", t):
            return _a("brightness", direction="up")
        if re.search(r"\b(down|decrease|lower|reduce|dimmer|dim|less)\b", t):
            return _a("brightness", direction="down")

    # Projects: build a new one, or work on the last one
    project = _project_intent(t, raw)
    if project is not None:
        return project

    # Camera: "what is this?", "what am I holding?", "which fruit is this?"
    if re.search(
        r"^(?:can you )?(?:tell me )?(?:what(?:'s| is) (?:this|that)(?: thing| object| item)?(?: (?:i'?m|i am) (?:holding|showing))?"
        r"|what am i (?:holding|showing(?: you)?)|what(?:'s| is) in my hand|what do you see|what can you see"
        r"|identify (?:this|that|it|the object|what i'?m holding)|scan (?:this|that|it|the object)|look at (?:this|that|my hand|what i'?m holding)"
        r"|can you see (?:this|that|what i'?m holding)|tell me what (?:this|that|it) is"
        r"|(?:what|which) (?:fruit|vegetable|brand|animal|plant|flower|object|product|item|bird|insect|device|book|bottle|thing|colou?r|model|breed) is (?:this|that|it))\b"
        r"|\b(?:in|on) my hand\b|\bi'?m (?:holding|showing)\b|\bi am (?:holding|showing)\b"
        r"|\bcan you see (?:this|that|it|the|my|what)\b|\b(?:this|that|the) object\b|\bthrough (?:the |my )?(?:camera|webcam)\b",
        t,
    ) and not re.search(r"\b(screen|page|website|file|folder|error|code)\b", t):
        return _a("vision", op="identify", question=raw.strip())
    if re.match(r"^(?:turn off|close|stop|switch off) (?:the )?(?:camera|webcam|vision|scanner)$", t):
        return _a("vision", op="close")

    # Today's list: "add finish the DBMS record to my tasks", "what's on my list"
    m = re.match(r"^(?:please )?(?:add|put) (.+?) (?:to|on|in) (?:my |the |today'?s )*(?:to ?do(?: list)?|tasks?(?: list)?|list|agenda|plan|today)(?: for today| today)?$", t)
    if m:
        return _a("todo", op="add", text=_orig(raw, m.group(1)))
    m = re.match(r"^(?:so |ok |okay |please )*(?:add|put|note) (.+?),? (?:to |in |on |into )?(?:my |the )?(?:to ?do(?: list)?|tasks?(?: list)?|agenda)(?: for today| today)?$", t)
    if m and len(m.group(1).split()) <= 12:
        return _a("todo", op="add", text=_orig(raw, re.sub(r"^(?:a |an |the )", "", m.group(1))))
    m = re.match(r"^remind me to (.+?)(?: today)?$", t)
    if m and not re.search(r"\b(at|in|after|tomorrow|tonight)\b \d|\b\d{1,2} ?(am|pm|o'?clock)\b", t):
        return _a("todo", op="add", text=_orig(raw, m.group(1)))
    if re.search(r"^what(?:'s| is| are)(?: there)? (?:on )?(?:my |the |today'?s )+(?:to ?do(?: list)?|tasks?|list|agenda|plan)(?: for| today| for today)*$"
                 r"|^what do i have (?:to do )?today$|^(?:read|tell me|show me) (?:my |the )?(?:to ?do(?: list)?|tasks|list|agenda)(?: for today| today)?$", t):
        return _a("todo", op="list")
    if re.search(r"\b(?:tasks?|to ?dos?|to-do|agenda|my list)\b", t) and re.search(
        r"\b(?:left|pending|remaining|completed|complete|done|finished|status|what|which|show|tell|read|any|how many|still)\b", t
    ) and not re.search(r"\b(?:task manager|scheduler)\b", t) and (
        not re.search(r"\b(?:add|put|remind|mark|tick|clear|delete|remove)\b", t)
        or re.search(r"\b(?:pending|completed|left|status|remaining|is (?:it|that) done)\b", t)
    ):
        return _a("todo", op="list")
    m = re.match(r"^(?:mark|tick|cross off|cross out) (.+?)(?: as)? (?:done|complete|completed|finished|off)$|^i (?:have )?(?:finished|completed|done with) (.+)$|^(?:remove|delete) (.+?) from (?:my |the )?(?:to ?do(?: list)?|tasks?|list|agenda)$", t)
    if m:
        return _a("todo", op="done", text=next(g for g in m.groups() if g))
    if re.match(r"^(?:clear|empty|reset) (?:my |the )?(?:to ?do(?: list)?|tasks?|list|agenda)$", t):
        return _a("todo", op="clear")
    if re.match(r"^(?:give me )?(?:my |the |a )?(?:daily |morning |status )?(?:briefing|brief|status report|report)$|^brief me$|^what'?s my day(?: like)?$|^how does my day look$", t):
        return _a("briefing")

    # Bluetooth / Wi-Fi switches: "turn on bluetooth", "switch wifi off", "disable wi-fi"
    m = re.search(r"\b(blue ?tooth|wi-?fi|wireless)\b", t)
    if m and not re.search(r"\bsettings?\b", t):
        on = re.search(r"\b(on|enable|start|connect)\b", t)
        off = re.search(r"\b(off|disable|stop|disconnect)\b", t)
        if bool(on) != bool(off) and re.search(r"\b(turn|switch|put|enable|disable|start|stop)\b", t):
            kind = "bluetooth" if m.group(1).startswith("blue") else "wifi"
            return _a("radio", kind=kind, state="on" if on else "off")

    # settings pages
    if re.match(r"^(?:open |show )?(?:the )?(?:windows )?settings$", t):
        return _a("open_settings", page="settings")
    m = re.match(r"^(?:open |show |go to )?(?:the )?(?:windows )?(.+?) settings$|^(?:open )?settings (?:for|of) (.+)$", t)
    if m:
        return _a("open_settings", page=(m.group(1) or m.group(2) or "settings"))

    # play music / videos
    if re.match(r"^(?:play|start|resume) (?:my |some )?(?:music |songs? )?(?:on |in )?spotify$", t):
        return _a("play_spotify")
    m = re.match(r"^play (.+?) (?:on|in|using) spotify$", t)
    if m:
        query = _clean_query(m.group(1))
        if query in _GENERIC_MUSIC or re.sub(r"^(?:some|my|a) ", "", query) in _GENERIC_MUSIC:
            return _a("play_spotify")
        return _a("play_spotify", query=query)
    m = re.match(r"^play (.+?) (?:on|in) youtube$", t)
    if m:
        return _a("play_youtube", query=_clean_query(m.group(1)))

    # ask an AI website
    m = re.match(r"^ask (?:(chatgpt|claude|gemini|perplexity) )?(?:it |him |her |them )?(?:about |for |to |that |whether |if )?(.+)$", t)
    if m:
        return _a("ask_ai", question=m.group(2), service=m.group(1) or "chatgpt")

    # GitHub repositories
    m = re.match(r"^(?:open|search|find|show|go to)(?: for)? (?:my |the )?(.+?) (?:repository|repo)(?: on github| in github)?$", t)
    if m and not re.search(r"\b(new|create)\b", m.group(1)):
        return _a("open_github", repo=m.group(1))
    if re.match(r"^(?:create|make|start)(?: a)?(?: new)? (?:github )?(?:repository|repo)(?: on github)?$", t):
        return _a("open_github", page="new")
    # "open my github and create a new repository named python flow",
    # "in my github create an empty repository called notes"
    m = re.search(
        r"\b(?:create|make|start|add)\b(?: me)?(?: an?| one)?(?: new| empty| private| public)* (?:github )?(?:repository|repo)"
        r"(?:\s+(?:named|called|with (?:the )?name|name)\s+(.+?))?(?: on github| in github| in my github)?$",
        t,
    )
    if m and (re.search(r"\bgithub\b", t) or m.group(1)):
        name = re.sub(r"\s+", "-", (m.group(1) or "").strip(" .")) if m.group(1) else ""
        params = {"page": "new"}
        if name:
            params["repo"] = name
        if re.search(r"\bprivate\b", t):
            params["visibility"] = "private"
        return _a("open_github", **params)

    # "search and tell me the release date of X": Jarvis looks it up and answers
    if re.match(r"^(?:search|look up|google|find out|check)(?: for| online| on google| the internet)?(?: and| to)? (?:tell|let|show) me\b", t):
        return Intent("chat", text=raw)

    # web search
    m = re.match(rf"^(?:search for|search|look up|find) (.+?) (?:on|in) ({_SEARCHABLE})$", t)
    if m:
        return _a("search_web", query=_clean_query(m.group(1)), engine=m.group(2))
    m = re.match(rf"^(?:search|look up|google)(?: on| in)? ({_SEARCHABLE})(?: for)? (.+)$", t)
    if m:
        return _a("search_web", query=_clean_query(m.group(2)), engine=m.group(1))
    m = re.match(r"^(?:search )?youtube (?:for )?(.+)$", t)
    if m:
        return _a("search_web", query=m.group(1), engine="youtube")
    m = re.match(r"^google (.+)$", t)
    if m:
        return _a("search_web", query=_clean_query(m.group(1)), engine="google")
    m = re.match(r"^play (?:the )?(?:song |video |music video )?(.+)$", t)
    if m:  # "play believer" -> play it on YouTube
        return _a("play_youtube", query=_clean_query(m.group(1)))

    # files: find
    m = re.match(r"^(?:find|locate|where is|where's|search for|look for) (.+)$", t)
    if m:
        target, loc = _split_location(m.group(1))
        is_file = bool(re.search(r"\b(my|file|files|folder|pdf|document|resume|photo|image|notes?|docx?|pptx?|xlsx?)\b", target))
        if m.group(0).startswith(("find", "locate", "where")) or is_file:
            return _a("find_files", query=re.sub(r"^my ", "", target), location=loc)
        return _a("search_web", query=target, engine="google")
    if t.startswith("search "):
        return _a("search_web", query=re.sub(r"^search (for )?", "", t), engine="google")

    # files: create
    m = re.match(r"^(?:create|make)(?: a| an)?(?: new)? (?:folder|directory)(?: named| called)? (.+)$|^new folder(?: named| called)? (.+)$", t)
    if m:
        body = m.group(1) or m.group(2)
        lead = re.match(rf"^(?:in|on|inside|at) (?:my |the )?({_LOC_WORDS})(?: folder)? (?:named|called|with the name|and name it) (.+)$", body)
        if lead:
            return _a("create_folder", name=_restore_case(raw, lead.group(2)), location=lead.group(1))
        body = re.sub(r"^(?:named|called) ", "", body)
        if re.search(r"\b(?:inside it|in it|in there|inside that)$", body):
            name = re.sub(r"\s*\b(?:inside it|in it|in there|inside that)$", "", body)
            return _a("create_folder", name=_restore_case(raw, name or "New folder"), location="@it")
        name, loc = _split_location(body)
        return _a("create_folder", name=_restore_case(raw, name), location=loc or "desktop")
    m = re.match(r"^(?:create|make)(?: a| an)?(?: new| empty| blank| simple)*(?: (text|txt|word|python|java|notes?))? file(.*)$", t)
    if m:
        return _create_file_intent(raw, m.group(1), m.group(2))

    # notepad: "type ..." = dictation, "write <description>" = model writes it
    m = re.match(r"^(?:open notepad and |in notepad )?(type|write)(?: down)?(?: this| the following| that)?(?: in| into| on)?(?: notepad)?[:,]? (.+)$", t)
    if m and not re.match(r"^(this|the following|that)?\s*(paragraph|text)?$", m.group(2)):
        body = re.sub(r" (?:in|on|into) notepad$", "", m.group(2))
        if m.group(1) == "write" and _describes_content(body):
            return _a("write_note", topic=body)
        return _a("write_note", content=_restore_case(raw, body))

    # files: delete / rename / move / copy
    m = re.match(r"^(?:delete|remove|trash) (?:the )?(?:file |folder )?(.+)$", t)
    if m:
        name, loc = _split_location(re.sub(r"\s+from\s+", " in ", m.group(1)))
        return _a("delete_path", name=_restore_case(raw, name), location=loc or "desktop")
    m = re.match(r"^rename (?:the )?(?:file |folder )?(.+?) to (.+)$", t)
    if m:
        name, loc = _split_location(m.group(1))
        return _a("rename_path", name=_restore_case(raw, name), new_name=_restore_case(raw, m.group(2)), location=loc or "desktop")
    m = re.match(r"^(move|copy) (?:the )?(?:file |folder )?(.+?) (?:to|into) (?:my |the )?(.+?)(?: folder)?$", t)
    if m:
        name, loc = _split_location(re.sub(r"\s+from\s+", " in ", m.group(2)))
        return _a(f"{m.group(1)}_path", name=_restore_case(raw, name), destination=m.group(3), location=loc or "desktop")

    # open in VS Code / Explorer
    m = re.match(r"^(?:open|launch|start) (?:the |my )?(.+?) (?:folders? |project )?(?:in|with|using|on) (vs code|code|file explorer|explorer)$", t)
    if m:
        if m.group(2) in {"file explorer", "explorer"}:
            return _a("open_location", location=folder_name(m.group(1)))
        return _a("open_in_app", target=folder_name(m.group(1)), app="vs code")

    # open / close
    m = re.match(r"^(?:close|quit|exit|kill|shut) (.+)$", t)
    if m:
        return _a("close_app", app=m.group(1))
    m = re.match(r"^(?:open|launch|start|run|go to|navigate to|show me|show|bring up)(?: up)? (.+)$", t)
    if m:
        return _open_intent(m.group(1), user_apps, user_sites)

    if _STRONG_VERBS.match(t) or _SOFT_VERBS.match(t):
        return Intent("ask", text=t)  # looks like a command: let the model try
    return Intent("chat", text=raw)


def _create_file_intent(raw: str, kind: Optional[str], rest: str) -> Intent:
    rest = rest.strip()
    content = topic = ""
    m = re.search(r"\s*\b(?:containing|with the text|with content|that says|saying|with|about)\b\s*(.+)$", rest)
    if m:
        content = m.group(1).strip()
        rest = rest[: m.start()].strip()
    refers_to_it = bool(re.search(r"\b(?:inside it|in it|in there|inside that|in that folder)$", rest))
    rest, loc = _split_location(rest)
    name = re.sub(r"^(?:named|called)\s+", "", rest).strip()
    name = re.sub(r"\s*\b(?:inside it|in it|in there|there|inside|in vs code|in that folder|in that|inside that)$", "", name).strip()
    if refers_to_it and not loc:
        loc = "@it"  # "inside it": the folder mentioned before (filled in later)
    if content and _describes_content(content) and len(content.split()) <= 10:
        topic, content = content, ""
    if not name:
        words = [w for w in (topic or content or "").split()[:4] if w not in {"my", "a", "an", "the", "some", "about"}]
        name = " ".join(words) or "new file"
    ext = {"python": ".py", "java": ".java"}.get(kind or "", "")
    name = _restore_case(raw, name)
    if ext and not re.search(r"\.\w{1,5}$", name):
        name += ext
    return _a("create_file", name=name, location=loc or "desktop", content=_restore_case(raw, content), topic=topic)


def _code_project_intent(t: str) -> Intent:
    lang = _code_language(t)
    name = ""
    m = re.search(r"\b(?:named|called)\s+([\w\- ]+?)(?:\s+(?:and|in|inside|with|to)\b|$)", t)
    if m:
        name = m.group(1).strip()
    topic = ""
    m = re.search(r"\b(?:write|create|make|build)\s+(?:a |an |some |the )?(?:small |simple |sample |basic )?(?:java |python |c\+\+ |javascript |c )?(?:code|program|programme|application)(?:\s+(?:to|for|that|which)\s+(.+?))?(?:\s+(?:in it|inside it|in that|there))?$", t)
    if m and m.group(1):
        topic = f"a {lang} program to {m.group(1)}"
    else:
        topic = f"a simple {lang} program"
    return _a("create_code_project", topic=topic, language=lang, name=name)


def _open_intent(target: str, user_apps, user_sites) -> Intent:
    target = target.strip()
    browser = None
    m = re.match(r"^(.+?) (?:in|on|using|with) (chrome|edge|google chrome|microsoft edge)$", target)
    if m:
        target, browser = m.group(1).strip(), m.group(2)
    clean = re.sub(r"^(?:the|my) ", "", target).strip()
    if clean in {"it", "that", "first one", "the first one", "this", "that file"}:
        return _a("open_file", query="it")
    if re.match(r"^(openjarvis |my )?project$|^openjarvis( project)?$", clean):
        return _a("open_project")
    if re.search(r"\bfolders?\b", clean):
        return _a("open_location", location=folder_name(clean))
    if clean in LOCATIONS:
        return _a("open_location", location=clean)
    # "youtube and on don't stay tyler": the second half was garbled.
    m = re.match(r"^(.+?) and (.+)$", clean)
    if m:
        first = m.group(1).strip()
        rest = re.sub(r"^(?:on|and|play|the|me|song|video)\s+", "", m.group(2).strip())
        if _site_key(first, user_sites) == "youtube" and rest:
            return _a("play_youtube", query=rest)
        if _app_key(first, user_apps) == "spotify" and rest:
            return _a("play_spotify", query=rest)
        if _site_key(first, user_sites) or _app_key(first, user_apps):
            return _open_intent(first, user_apps, user_sites)
    if target.startswith("my ") and re.search(r"\b(pdf|file|document|resume|notes?|photo|image|docx?|pptx?)\b", clean):
        return _a("open_file", query=clean)
    site = _site_key(clean, user_sites)
    if site:
        return _a("open_website", site=site, browser=browser)
    app = _app_key(clean, user_apps)
    if app:
        return _a("open_app", app=app)
    if re.search(r"\.(pdf|docx?|txt|pptx?|xlsx?|png|jpe?g|mp4)$|\b(pdf|file)$", clean):
        return _a("open_file", query=clean)
    # Not in my lists: may still be an installed app (checked when run).
    if 1 <= len(clean.split()) <= 4 and re.match(r"^[\w .+&'-]+$", clean):
        return _a("open_app", app=clean)
    return Intent("unknown", text=clean)


# ── compound commands ────────────────────────────────────────────────────

_VERB_AHEAD = r"(?=(?:open|launch|start|play|search|create|make|close|turn|increase|decrease|raise|lower|volume|mute|unmute|write|type|take|lock|find|show|go to|ask)\b)"
_AND_SPLIT = re.compile(
    r"\s*(?:,|\band then\b|\band also\b|\bthen\b|\band\b)\s*"
    r"(?:(?:you should|you can|can you|could you|please|also|and|then|jarvis|inside it|inside that|in it|in that|in there|there|inside)\s+)*"
    + _VERB_AHEAD
)


_GENERIC_MUSIC = {"music", "songs", "song", "some music", "some songs", "my music", "my songs", "something", "a song", "my playlist", "playlist",
                  "any song", "any songs", "any music", "some song", "a music", "a good song", "something nice", "anything"}
_LANGS = ("javascript", "python", "java", "c++", "cpp", "c")


def _code_language(text: str) -> str:
    for lang in _LANGS:
        if re.search(rf"(^|\s){re.escape(lang)}(\s|$)", text):
            return lang
    return "java"


_AI_SITES = {"chatgpt", "claude", "gemini", "perplexity"}
_FILE_LOOKUPS = {"search_web", "find_files", "open_file"}


_CODE_EXT = {"java": ".java", "python": ".py", "javascript": ".js", "c++": ".cpp", "cpp": ".cpp", "c": ".c"}
_IT_TAIL = re.compile(r"\s+(?:inside|in|into|on) (?:it|that|this|the file|that file|this file)$")


def _code_file(topic: str, name: str) -> tuple:
    """'a java code inside it' -> ('a java code', 'Main.java') when the name is generic."""
    topic = _IT_TAIL.sub("", topic.strip())
    if re.search(r"\b(code|program|programme|class|function|script)\b", topic) or re.search(
        r"(^|\s)(java|python|javascript|c\+\+|cpp)(\s|$)", topic
    ):
        lang = _code_language(topic)
        if not Path(name).suffix or name in {"new file", "file", "new file.txt"}:
            name = "Main.java" if lang == "java" else f"program{_CODE_EXT.get(lang, '.txt')}"
    return topic, name


def _same_file(a: str, b: str) -> bool:
    key = lambda x: re.sub(r"[\s_\-]+", "", Path(str(x)).stem.lower())  # noqa: E731
    return bool(a) and bool(b) and key(a) == key(b)


def _is_known_app(app: str) -> bool:
    return app in APPS or app in APP_ALIASES or app in _VSCODE


_TASK_VERB = re.compile(
    r"\b(?:order(?:s|ed)?|buy|purchase|book|reserve|checkout|check out|shop for|recharge|"
    r"add (?:.{1,40}? )?to (?:my |the )?(?:cart|basket)|track (?:my )?(?:order|delivery|package|parcel)|"
    r"get me .{1,40}? (?:delivered|from)|pay (?:my )?(?:\w+ )?bill)\b"
)
_NOT_A_PURCHASE = re.compile(r"\bin (?:ascending|descending|alphabetical|reverse|sorted|the right|that) order\b|\border of\b|\bin order\b|\bsort\b")
_TASK_THINGS = re.compile(
    r"\b(food|biryani|pizza|burger|coffee|tea|snacks?|meal|dinner|lunch|breakfast|dessert|cake|grocer(?:y|ies)|"
    r"vegetables|milk|online|ticket|tickets|cab|ride|taxi|delivery|deliver|parcel|movie|flight|train|bus|hotel)\b"
)
_BROWSE = re.compile(r"\b(show|find|look for|search for|search|check|compare|browse|see|deals?|offers?)\b")


def _task_goal(raw: str) -> str:
    goal = re.sub(r"^\W*(?:hey |hi |hello |ok |okay )?jarvis\W*", "", raw.strip(), flags=re.I)
    return goal.strip() or raw.strip()


def _compiler_sites() -> set:
    from openjarvis.desktop.web_agent import START_URLS

    return {k for k in START_URLS if k.endswith("compiler")}


_PROJECT_WORDS = r"(?:project|website|web ?site|site|app|application|web app|ui|design|page|homepage|frontend|backend|code|build|shop|store|portfolio|dashboard)"


_BUILD_RE = re.compile(
    r"^(?:(?:can|could|will) you (?:please )?|(?:can|could|shall|should) we |let us |please |jarvis |now |hey jarvis |so,? |ok(?:ay)?,? |i need (?:you )?to |i want (?:you )?to |i'?d like (?:you )?to |we need to |you should |let'?s |lets )*"
    r"(?:help me (?:to )?)?(?:build|built|create|make|develop|code|generate|design)(?: me| us)?(?: now)? (?:a |an |one |my )?(?:new )?"
    r"(?:(?!the |this |that |current |it |its )[\w-]+ ){0,8}?"
    r"(?:website|web ?site|web page|webpage|portfolio|landing page|web app|web application|app|application|game|calculator|to-?do app|"
    r"project|dashboard|tool|stopwatch|timer|quiz|chat ?bot|clock|converter|tracker|system|platform|software|portal|store|shop|blog|clone|crm|erp|lms)\b"
)
_NOT_A_BUILD = re.compile(r"^(?:[\w-]+ ){0,6}?(?:build|create|make|develop|generate) (?:a |an |one |my |the )?(?:new )?(?:folder|file|repository|repo|note|playlist|account|ticket|order|reminder|task)\b")


def _project_intent(t: str, raw: str) -> Optional[Intent]:
    # "Build me X ... fix all errors automatically" is one build request
    if _BUILD_RE.search(t) and not _NOT_A_BUILD.search(t):
        return _a("build_project", goal=raw.strip())
    op = _project_op(t)
    if op is None:
        # normalize() drops words like "are" and "right now"; status questions
        # are also checked on what was really said.
        said = re.sub(r"[^a-z' ]+", " ", raw.lower())
        said = re.sub(r"\s+", " ", said).strip()
        if _project_op(said) == "status":
            op = "status"
    if op is not None:
        return _a("project_op", op=op, request=raw.strip())
    return None


_START_NEW = re.compile(
    r"^(?:(?:ok|okay|so|jarvis|now|please|yes|yeah)[ ,]+)*(?:start|begin) (?:building|coding|making) (?:a |an |my |me |new )*"
    r"(.+?\b(?:website|site|portfolio|page|app|application|game|store|shop|dashboard|blog|portal|platform|tool|clone)s?)\b"
)

_CONTINUE_BUILD = re.compile(
    r"\b(?:don'?t|do not) stop (?:the )?(?:building|build|project|work)\b"
    r"|\b(?:proceed|go ahead|carry on|continue|start) (?:with )?(?:the )?(?:coding|code|building|development)\b"
    r"|\b(?:write|start writing) the code\b|\bcode it\b|\bstart coding\b"
    r"|\bbuild (?:it|that|this|the (?:application|app|website|site|project))(?: now)?(?: (?:as|like) i (?:told|said|asked)(?: you)?(?: now)?)?$"
    r"|\b(?:as|like) i (?:told|said|asked)(?: you)?\b.*\b(?:build|code|create|make)\b|\b(?:build|code|create|make)\b.*\b(?:as|like) i (?:told|said|asked)\b"
    r"|\b(?:continue|keep|carry on|go on) (?:with )?(?:building|the build|the project|this project|working on (?:the |this )?project)\b"
    r"|^(?:ok |okay |yes |yeah |so |jarvis )*(?:go ahead and |please )?(?:start|continue|keep) building\b"
    r"|\bgo ahead (?:and )?(?:build|finish|complete)\b|\b(?:build|finish|complete) (?:it|me the (?:website|project|app)|the (?:website|project|app)|everything) (?:completely|fully|now)\b"
)


def _project_op(t: str) -> Optional[str]:
    """Commands about the project Jarvis is building or just built."""
    if re.search(
        r"\bwhat (?:are|r) you (?:doing|working on|building|up to)\b|\bhow much (?:is |has been |have you )?(?:completed|complete|done|finished|left|remaining)\b"
        r"|\bhow long (?:will (?:it|this|you)|does it|it will)\b|\b(?:how much )?time will (?:it|this) take\b|\bwhere are you building\b"
        r"|\bhow(?:'s| is) the (?:work|build|building|project|progress)(?: going(?: on)?)?\b|\bexplain what you(?:'re| are)(?: currently)? (?:building|doing)\b"
        r"|\b(?:what(?:'s| is) the |show (?:me )?the )?(?:build |project )?progress\b|\bare you (?:done|finished|still building)\b"
        r"|\bare you (?:still )?(?:building|coding|working on (?:it|the project|that))\b|\bhow (?:are |r )?you(?: are|'re)? building\b"
        r"|\b(?:is|are) there any (?:errors?|bugs?|problems?|issues?)\b(?!.*\b(?:laptop|computer|pc|wifi|windows)\b)"
        r"|\b(?:any|the) (?:errors?|bugs?|problems?) (?:you(?:'ve| have)? (?:noticed|found|seen)|so far)\b"
        r"|\bdid you (?:find|notice|get|hit) any (?:errors?|bugs?|problems?)\b",
        t,
    ):
        return "status"
    if re.search(r"^(?:please )?pause (?:the )?(?:build|building|project|work|forge)\b|^(?:wait|hold on),? (?:pause|don'?t continue)\b", t):
        return "pause"
    if re.search(r"^(?:please )?(?:resume|unpause) (?:the )?(?:build|building|project|work)\b", t):
        return "resume"
    if re.search(r"^(?:please )?(?:stop|cancel|abort) (?:the )?(?:building|build|project build|forge)\b", t):
        return "cancel"
    if re.search(r"\b(?:how(?:'s| is) the (?:build|project)(?: going)?|build status|project status|what are you building)\b", t):
        return "status"
    if re.search(
        r"\bopen\b.*\b(?:vs ?code|visual studio(?: code)?)\b.*\b(?:while|when|as|where) (?:you(?:'re| are) )?(?:writ|build|cod|edit)\w*"
        r"|\bopen (?:the |my |this )?(?:project|code|build) in (?:vs ?code|visual studio code)\b"
        r"|\bshow (?:me )?(?:the )?code (?:you(?:'re| are) writing|in vs ?code)\b",
        t,
    ):
        return "open_folder"
    if re.search(
        r"\b(?:the |a )?(?:live|life) (?:preview|view|review)\b|\bshow (?:me )?(?:the )?(?:build|building) (?:page|dashboard|screen|preview)\b"
        r"|\b(?:open|show) (?:me )?(?:the )?(?:project )?builder(?: page| dashboard)?\b",
        t,
    ):
        return "preview"
    if re.search(r"^(?:list|show) (?:me )?(?:all )?(?:my |the )?(?:built |generated |jarvis )?projects\b", t):
        return "list"
    if re.search(r"^(?:please )?(?:stop|close|shut down|kill) (?:the |my )?(?:project |app |application |website |site |dev |development )?server\b", t):
        return "stop_server"
    if re.search(r"\b(?:fix|solve|repair|debug|rectify|clear|resolve) (?:all |the |any |every |those |these |remaining )*(?:errors?|bugs?|issues?|problems?)\b", t) and not re.search(r"\b(?:laptop|computer|pc|wifi|bluetooth|windows)\b", t):
        return "fix"
    if re.search(r"\b(?:run|execute) (?:all |the )*tests?\b|\btest (?:the |my |this )?" + _PROJECT_WORDS, t):
        return "test"
    if re.search(r"^(?:please )?(?:continue|resume) (?:building|the build|the project|working on the project)\b", t):
        return "fix"
    if re.search(r"^(?:please )?(?:open|show) (?:me )?(?:the |my )?(?:last |current )?project (?:folder|files|code)\b", t):
        return "open_folder"
    if re.search(r"\b(?:show|open|run|launch|start) (?:me )?(?:the |my )?(?:working |finished |running |last |current |new )*(?:application|app|project|website|web ?site|shop|store)\b(?! (?:on|in|called|named) )", t) and not re.search(r"\b(?:open|go to) (?:the |my )?(?:website|site) (?:of|for)\b", t):
        if re.search(r"\b(?:working|finished|running|last|current|built|generated)\b", t):
            return "run"
    if re.search(r"\b(?:improve|redesign|enhance|upgrade|polish|restyle|change|update|modify|add|remove|make)\b", t) and re.search(
        r"\b(?:the|this|my|current|that) (?:current |last |new )?" + _PROJECT_WORDS + r"\b|\bin (?:the|this|my) (?:project|website|site|app)\b|\bto (?:the|this|my) (?:project|website|site|app)\b", t
    ) and not re.search(r"\b(?:to (?:my )?(?:cart|list|tasks?|playlist|wishlist)|folder|file called)\b", t):
        return "improve"
    return None


def _orig(raw: str, part: str) -> str:
    """The words as you said them (keeps capitals like DBMS)."""
    m = re.search(re.escape(part).replace(r"\ ", r"[\s,]+"), raw, re.I)
    return m.group(0) if m else part


def _web_task_intent(t: str, raw: str) -> Optional[Intent]:
    from openjarvis.desktop.web_agent import site_from_text

    # "open the online compiler and write a java program for bubble sort"
    if re.search(r"\bcompiler\b", t) and re.search(r"\b(write|code|program|programme|run|type)\b", t):
        lang = _code_language(t)
        lang = {"cpp": "c++"}.get(lang, lang)
        site = f"{lang} compiler" if f"{lang} compiler" in _compiler_sites() else "online compiler"
        goal = (
            f"{_task_goal(raw)}. In the online compiler: write complete, correct {lang} code for this, "
            "select everything in the code editor and replace it with your code, press Run, "
            "then read the output panel and tell me the result (and any error)."
        )
        return Intent("action", Action("web_task", {"goal": goal, "site": site}))
    # "create file todo.txt with buy milk", "remind me to order..." are notes, not shopping.
    if re.match(r"^(?:create|make|write|type|note|save|add (?:a )?note|remember|remind)\b", t):
        return None
    site = site_from_text(t)
    params: Dict[str, Any] = {"goal": _task_goal(raw)}
    if site:
        params["site"] = site
    if _TASK_VERB.search(t) and not _NOT_A_PURCHASE.search(t):
        if site or _TASK_THINGS.search(t):
            return Intent("action", Action("web_task", params))
    # Browsing a shop: "open amazon and show some new products"
    if (
        site
        and site not in {"google", "youtube", "github", "gmail", "whatsapp", "linkedin"}
        and _BROWSE.search(t)
        and re.search(rf"\b(?:open|go to|on|in|from|at|visit)\s+{re.escape(site)}\b|^{re.escape(site)}\b", t)
    ):
        return Intent("action", Action("web_task", params))
    return None


def _repo_name(text: str) -> str:
    text = re.sub(r"\b(my|the|repository|repositories|repo|repos|on github|in github)\b", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _merge_pair(first: Action, second: Action) -> Optional[Action]:
    """'open X and do Y' usually means 'do Y inside X'. Returns the one action, or None."""
    site = first.params.get("site")
    app = first.params.get("app")
    # folders: "open downloads and search for / open my resume"
    if first.name == "open_location" and second.name in _FILE_LOOKUPS:
        query = second.params.get("query", "")
        loc = first.params.get("location")
        if second.name == "open_file":
            return Action("open_file", {"query": query, "location": loc})
        return Action("find_files", {"query": query, "location": loc})
    # "open downloads and open intern resume": a name that is not an app is a file there
    if first.name == "open_location" and (
        (second.name == "open_app" and not _is_known_app(str(second.params.get("app", ""))))
        or (second.name == "open_website" and second.params.get("site") not in WEBSITES)
    ):
        query = second.params.get("app") or second.params.get("site") or ""
        return Action("open_file", {"query": str(query).replace("-", " "), "location": first.params.get("location")})
    # "create a file ... and write a java code inside it" -> one file with that content
    if first.name == "create_file" and second.name == "write_note" and not first.params.get("content"):
        topic = second.params.get("topic") or ""
        params = dict(first.params)
        if topic:
            params["topic"], params["name"] = _code_file(topic, str(params.get("name", "new file")))
        elif second.params.get("content"):
            params["content"] = second.params["content"]
        return Action("create_file", params)
    # planner: "create java program.java" + "open java_program.java (in vs code)"
    if first.name == "create_file" and second.name in {"open_file", "open_in_app"}:
        target = second.params.get("query") or second.params.get("target") or ""
        if _same_file(first.params.get("name", ""), target):
            app = second.params.get("app") or first.params.get("open_with") or "vs code"
            return Action("create_file", dict(first.params, open_with=app))
    # GitHub: "open my github and search for / open X repository"
    if (first.name == "open_github" or (first.name == "open_website" and site == "github")) and (
        second.name in _FILE_LOOKUPS | {"open_github", "open_location", "open_website", "open_app"}
    ):
        target = (
            second.params.get("query")
            or second.params.get("repo")
            or second.params.get("location")
            or second.params.get("site")
            or second.params.get("app")
            or ""
        )
        if second.name == "open_github" and second.params.get("page"):
            return second
        repo = _repo_name(target)
        return Action("open_github", {"repo": repo} if repo else {})
    # AI chats: "open chatgpt and ask for some tutorials"
    if first.name == "open_website" and site in _AI_SITES and second.name in {"ask_ai", "search_web"}:
        question = second.params.get("question") or second.params.get("query", "")
        return Action("ask_ai", {"question": question, "service": site})
    # VS Code: "open vs code and create a file inside it"
    if first.name == "open_app" and app in _VSCODE and second.name == "create_file":
        params = dict(second.params, open_with="vs code")
        if params.get("location") == "@it":  # "inside it" = inside VS Code, not a folder
            params["location"] = "desktop"
        return Action("create_file", params)
    if first.name == "open_website" and site and "compiler" in site and second.name == "write_note":
        topic = second.params.get("topic") or second.params.get("content", "")
        return Action("write_code_online", {"topic": topic, "language": _code_language(f"{site} {topic}")})
    if first.name == "open_app" and app == "spotify" and second.name in {"play_youtube", "play_spotify"}:
        query = second.params.get("query", "")
        return Action("play_spotify", {} if query in _GENERIC_MUSIC else {"query": query})
    if first.name in {"open_website", "open_app"} and second.name == "media" and second.params.get("command") == "play":
        if first.name == "open_app" and first.params.get("app") == "spotify":
            return Action("play_spotify", {})  # open Spotify and resume music
        return first  # "open youtube and play" with no song named
    if first.name == "open_website" and site == "youtube" and second.name in {"play_youtube", "play_spotify"}:
        return Action("play_youtube", dict(second.params))
    if first.name == "open_app" and app == "spotify" and second.name in {"play_youtube", "play_spotify"}:
        return Action("play_spotify", dict(second.params))
    if first.name == "open_app" and app in _VSCODE:
        if second.name == "open_project":
            return second
        if second.name == "open_location":
            return Action("open_in_app", {"target": folder_name(second.params["location"]), "app": "vs code"})
    if first.name == "open_website" and second.name == "search_web":
        engine = site if site in SEARCH_ENGINES else second.params.get("engine", "google")
        params = dict(second.params, engine=engine)
        if site not in SEARCH_ENGINES and first.params.get("browser"):
            params["browser"] = first.params["browser"]
        return Action("search_web", params)
    if first.name == "open_app" and second.name == "search_web":
        if app in {"chrome", "edge", "google chrome", "microsoft edge", "browser"}:
            return Action("search_web", dict(second.params, browser=app))
    if first.name == "open_app" and app == "notepad" and second.name == "write_note":
        return second
    return None


def parse_rules(raw: str, *, user_apps=(), user_sites=()) -> Intent:
    sentences = [x.strip(" .!?") for x in re.split(r"(?<=[.!?])\s+", raw.strip()) if x.strip(" .!?")]
    if len(sentences) > 1 and all(_STRONG_VERBS.match(normalize(x)) for x in sentences):
        # Whisper puts a full stop between the parts of one request.
        raw = " and ".join(sentences)
    intent = _parse_sentence(raw, user_apps, user_sites)
    if intent.kind in {"chat", "unknown", "ask"}:
        # "See carefully, YouTube is running. Close it." -> the command is
        # usually the last sentence.
        sentences = [x for x in re.split(r"(?<=[.!?])\s+", raw.strip()) if x.strip()]
        if len(sentences) > 1:
            for sentence in reversed(sentences):
                part = _parse_sentence(sentence, user_apps, user_sites)
                if part.kind in {"action", "multi"}:
                    # "...YouTube is running. Close it." -> "it" is YouTube
                    act = part.action
                    if act is not None and act.name == "close_app" and act.params.get("app") in {"it", "that", "this"}:
                        mentioned = normalize(raw)
                        for name in sorted(list(WEBSITES) + list(APPS), key=len, reverse=True):
                            if re.search(rf"\b{re.escape(name)}\b", mentioned):
                                return _a("close_app", app=name)
                    return part
    return intent


# ── security pack: public lookup, contacts, breaches, home network ──────

_FIELD = r"(e-?mail(?: address| id)?|mail(?: id)?|phone(?: number)?|mobile(?: number)?|number|company|role|birthday|github|linkedin|city)"
_WHEN_DAYS = {"today": 1, "yesterday": 2, "this week": 7, "last week": 14, "this month": 31, "last month": 62}


def _security_intent(raw: str) -> Optional[Intent]:
    """The security pack's voice commands (see desktop/security.py)."""
    said = re.sub(r"\s+", " ", (raw or "").lower()).strip(" .!?")
    said = re.sub(r"^(?:(?:hey |ok |okay |hi )?jarvis[, ]+|please |can you |could you |will you )+", "", said).strip()
    s = said.replace("’", "'")
    if not s:
        return None
    # "Is the network scan safe?", "how does the breach check work?" are
    # questions ABOUT a feature: chat answers them, nothing is run.
    if re.search(
        r"\b(?:safe|safely|safety|legal|illegal|risky|dangerous|explain|how (?:does|do|is|are|can|will)|works?|working)\b", s
    ) and not re.search(r"^(?:remember|note|save|store|add|what(?:'s| is) [a-z'-]+'s|what did)\b", s):
        return None
    # 3. passwords are never spoken
    if re.search(r"\b(?:check|test)\b.*\bpassword\b.*\b(?:breach\w*|leak\w*|pwned|hacked|safe|compromised)\b|\bhas my password been\b", s):
        return _a("security", op="password_help")
    # 3. breaches
    m = re.match(r"^(?:add|register|save) (?:my )?(?:e-?mail|mail)(?: id| address)?(?: is| as)?[: ]+(.+)$", s) or re.match(
        r"^my (?:e-?mail|mail)(?: id| address)? is (.+)$", s
    )
    if m:
        return _a("security", op="add_email", text=m.group(1))
    m = re.match(r"^(?:remove|delete|stop checking) (?:my )?(?:e-?mail|mail)(?: id| address)?[: ]+(.+)$", s)
    if m:
        return _a("security", op="remove_email", text=m.group(1))
    if re.search(
        r"\b(?:breach\w*|leak\w*|pwned|hacked|compromised)\b", s
    ) and re.search(r"\b(?:e-?mails?|mail|accounts?|check|scan|any|been|my data)\b", s) and not re.search(r"\bpassword\b", s):
        return _a("security", op="breach")
    # 4. home network
    if re.search(
        r"\bscan (?:my |the |our )?(?:home )?(?:wi-?fi|network|lan|router)\b|\bnetwork scan\b"
        r"|\bwho(?:'s| is| are)? (?:connected to|on|using) (?:my |the |our )?(?:wi-?fi|network|internet|router)\b"
        r"|\b(?:devices?|anyone|anybody|someone) (?:connected to|on|using) (?:my |the |our )?(?:wi-?fi|network)\b|\b(?:any )?unknown devices\b",
        s,
    ):
        return _a("security", op="scan")
    m = re.match(r"^(?:call|name|label|mark) (?:the )?(?:device |address )?(\d{1,3}(?:\.\d{1,3}){3}|\d{1,3}) (?:as )?(?:my |the )?(.{2,40})$", s)
    if m:
        return _a("security", op="name_device", ip=m.group(1), name=m.group(2))
    if re.search(r"\b(?:trust|mark) all (?:the |these |those |my )?devices\b|\ball (?:the |these |those )?devices are mine\b", s):
        return _a("security", op="trust_all")
    if re.search(r"^(?:security status|run a security check|security check|how is my security|check my security)$", s):
        return _a("security", op="status")
    # 1. public lookup (companies, public figures, public GitHub profiles)
    m = re.match(
        r"^(?:look ?up|research|osint(?: on)?|find public (?:info|information) (?:about|on)|get public (?:info|information) (?:about|on)) "
        r"((?:the )?(?:company|organi[sz]ation|public figure|github (?:user|profile|account|org\w*)) .+)$",
        s,
    )
    if m:
        return _a("security", op="lookup", query=m.group(1))
    # 2. contact book
    m = re.match(rf"^(?:remember|save|store|note)(?: that)? ([a-z][a-z .'-]{{0,30}}?)'s {_FIELD} is (.+)$", s)
    if m:
        return _a("security", op="contact_set", name=m.group(1), field=m.group(2), value=m.group(3))
    m = re.match(r"^(?:note|remember|log)(?: down)?(?: that)? (?:i|we) (?:talked|spoke) (?:to|with) ([a-z][a-z'-]{1,20}) about (.+)$", s)
    if m:
        return _a("security", op="contact_note", name=m.group(1), text=f"talked about {m.group(2)}")
    m = re.match(
        r"^(?:note|remember|log)(?: down)?(?: that)? (?:i|we) ((?:discussed|talked about|spoke about|agreed|decided|planned|shared) .+?) with ([a-z][a-z'-]{1,20})$",
        s,
    )
    if m:
        return _a("security", op="contact_note", name=m.group(2), text=m.group(1))
    m = re.match(rf"^what(?:'s| is) ([a-z][a-z'-]{{1,20}})'s {_FIELD}$", s)
    if m:
        return _a("security", op="contact_ask", name=m.group(1), field=m.group(2))
    m = re.match(
        r"^what did (?:i|we) (?:discuss|talk about|talk|speak about|decide|agree) with ([a-z][a-z'-]{1,20})"
        r"(?: (today|yesterday|this week|last week|this month|last month))?$",
        s,
    )
    if m:
        return _a("security", op="contact_ask", name=m.group(1), field="notes", days=_WHEN_DAYS.get(m.group(2) or "", 0))
    m = re.match(r"^(?:tell me about|show) my contact ([a-z][a-z'-]{1,20})$", s)
    if m:
        return _a("security", op="contact_ask", name=m.group(1))
    m = re.match(r"^(?:forget|delete|remove) (?:my )?contact ([a-z][a-z'-]{1,20})$|^forget everything about ([a-z][a-z'-]{1,20})$", s)
    if m:
        return _a("security", op="contact_forget", name=m.group(1) or m.group(2))
    return None


def _parse_sentence(raw: str, user_apps=(), user_sites=()) -> Intent:
    t = normalize(raw)
    if not t:
        return Intent("chat", text=raw)

    # Safety and answer words first, always on the whole sentence.
    if re.match(r"^(emergency stop|stop everything|stop all actions|stop all|kill switch|freeze)$", t):
        return Intent("emergency", text=t)
    if re.match(r"^(resume|resume control|resumed|unfreeze|you can continue|continue working|continue|start again|wake up)$", t):
        return Intent("resume", text=t)
    if re.match(r"^(cancel|abort) (the )?(shut ?down|restart)$", t):
        return _a("cancel_shutdown")
    if re.match(r"^(stop|cancel|abort|never ?mind|shut up|be quiet|quiet|silence|enough|stop (it|that|this|talking|speaking|now))$", t):
        return Intent("stop", text=t)
    words = t.split()
    negative = re.search(r"\b(no|nope|nah|not|don't|dont|do not|never|shouldn't|should not|cancel)\b", t)
    # "Start building <a new thing>" is a new project, not "carry on".
    m = _START_NEW.match(t)
    if m and not re.match(r"^(?:it|this|that|again|now|the (?:project|app|application|website|site|build|code))\b", m.group(1)):
        return _a("build_project", goal=raw.strip())
    # "No, no, don't stop building, continue the project" = carry on (not "no")
    if _CONTINUE_BUILD.search(t):
        return _a("project_op", op="continue", request=raw.strip())
    sec = _security_intent(raw)
    if sec is not None:
        return sec
    # "No, no, no. Search for an XXL shirt on Amazon" is a correction plus a new
    # request: drop the "no"s and read the rest.
    m = re.match(r"^(?:(?:no|nope|nah|noo+)[\s,.!]+){1,4}(.+)$", t)
    if m and len(m.group(1).split()) >= 4 and not re.match(r"^(don't|dont|do not|not|stop|cancel)\b", m.group(1)):
        return _parse_sentence(m.group(1).strip(" .!"), user_apps, user_sites)
    if re.match(r"^(no|nope|nah|snow|know|noo+)\b", t) or (
        negative
        and len(words) <= 8
        and re.search(r"\b(do|lock|delete|close|restart|shut|that|it|this|block|remove|move|rename)\b", t)
    ):
        return Intent("no", text=t)
    if not negative and len(words) <= 6 and re.match(
        r"^(yes|yeah|yep|yup|yah|sure|confirm|confirmed|do it|go ahead|ok|okay|proceed|correct|absolutely|of course)\b",
        t,
    ):
        return Intent("yes", text=t)

    # "open vs code, create a folder (inside it) and write a java code (in it)"
    if (
        re.search(r"\b(folder|project)\b", t)
        and re.search(r"\b(code|program|programme|application)\b", t)
        and re.search(r"\b(write|create|make|build)\b", t)
        and (re.search(r"\bvs code\b|\bcode editor\b", t) or re.search(r"\b(java|python|c\+\+|javascript)\b", t))
        and not re.search(r"\bnotepad\b|\bcompiler\b", t)
    ):
        return _code_project_intent(t)

    # "go to downloads or desktop and open my dsa journey folder",
    # "in my desktop open flutter projects folder"
    m = re.match(
        r"^(?:(?:go to|in|inside|check|look in|from) )?(?:my |the )?(desktop|downloads|documents)"
        r"(?: or (?:my |the )?(?:desktop|downloads|documents))?,? (?:and |then )?(?:open|show) (?:me )?(?:my |the )?(.+?)(?: folder| directory)$",
        t,
    )
    if m:
        return _a("open_location", location=f"{m.group(1)}/{m.group(2)}" if " or " not in t else m.group(2))
    # "in my desktop open java day 2 pdf", "from downloads open my resume"
    m = re.match(
        r"^(?:in|inside|from|on) (?:my |the )?(desktop|downloads|documents),? (?:open|show|play) (?:me )?(?:my |the )?(.+)$",
        t,
    )
    if m:
        what = m.group(2)
        if re.search(r"\b(pdf|docx?|word|excel|ppt|powerpoint|presentation|file|video|image|photo|picture|notes?|resume|txt)\b", what):
            return _a("open_file", query=what, location=m.group(1))
        return _a("open_location", location=f"{m.group(1)}/{what}")

    # Jobs on a website: "open swiggy and order biryani", "book a ticket on bookmyshow"
    project = _project_intent(t, raw)
    if project is not None:
        return project
    task = _web_task_intent(t, raw)
    if task is not None:
        return task

    # "write me a java code inside vs code" -> a code file, opened in VS Code
    m = re.search(
        r"\b(?:write|create|make|give)(?: me)?\s+(.+?)\s+(?:in|inside|into|on|using|with)\s+(?:the )?"
        r"(?:vs ?code|visual studio code|code editor)\b(.*)$",
        t,
    )
    if not m:
        # "write a python code opening vs code", "write a java program and open it in vs code"
        m = re.search(
            r"\b(?:write|create|make|give)(?: me)?\s+(.+?)\s+(?:and\s+)?(?:by\s+)?(?:open|opening|opened)(?: it| that)?"
            r"(?:\s+(?:in|inside|with|on|using))?\s+(?:the )?(?:vs ?code|visual studio code|code editor)\b(.*)$",
            t,
        )
    if m and re.search(r"\b(code|program|programme|class|function|script|java|python|c\+\+|javascript)\b", m.group(1)):
        topic, name = _code_file(f"{m.group(1)} {m.group(2)}".strip(), "new file")
        return _a("create_file", name=name, location="desktop", topic=topic, open_with="vs code")

    # Weather questions: Jarvis answers with live data (see the chat prompt).
    if re.search(r"\b(weather|rain|raining|forecast|sunny|humid|humidity|umbrella)\b", t) and not re.search(
        r"\b(open|search|google|settings)\b", t
    ):
        return Intent("chat", text=raw)

    # "open, chrome" -> "open chrome" (Whisper adds commas after verbs)
    t = re.sub(r"\b(open|launch|start|play|search|close)\s*,\s*", r"\1 ", t)
    parts = [p.strip(" ,") for p in _AND_SPLIT.split(t) if p.strip(" ,")]
    if len(parts) > 1:
        intents = [_parse_one(p, raw, user_apps, user_sites) for p in parts]
        # "open vs code and open java practice": a name that isn't an app -> folder
        for i in range(1, len(intents)):
            prev = intents[i - 1]
            if prev.kind == "action" and prev.action.name == "open_app" and prev.action.params.get("app") in _VSCODE:
                cur = intents[i]
                if cur.kind == "unknown":
                    intents[i] = _a("open_location", location=folder_name(cur.text))
                elif cur.kind == "action" and cur.action.name == "open_app" and cur.action.params.get("app") not in APPS:
                    intents[i] = _a("open_location", location=cur.action.params["app"])
        if all(i.kind == "action" for i in intents):
            for i in range(1, len(intents)):
                prev, cur = intents[i - 1].action, intents[i].action
                if cur.params.get("location") == "@it" and prev.name in {"open_location", "create_folder"}:
                    target = prev.params.get("location") if prev.name == "open_location" else prev.params.get("name")
                    intents[i] = Intent("action", Action(cur.name, dict(cur.params, location=target), cur.source))
            merged: List[Action] = []
            for action in (i.action for i in intents):
                if merged:
                    joined = _merge_pair(merged[-1], action)
                    if joined is not None:
                        merged[-1] = joined
                        continue
                merged.append(action)
            if len(merged) == 1:
                return Intent("action", merged[0])
            return Intent("multi", actions=merged, text=t)
    return _parse_one(t, raw, user_apps, user_sites)


# ── model fallback ───────────────────────────────────────────────────────

_LLM_PROMPT = """You turn a user's spoken request into ONE computer action.
The request came from speech recognition, so words may be misheard; guess the
most likely meaning. Reply with JSON only, no other text:
{{"action": "<name>", "params": {{...}}}}
If no action fits, reply {{"action": "none"}}.

Actions and their params:
{actions}

Examples:
"open vs core and the java folder" -> {{"action": "open_in_app", "params": {{"target": "java", "app": "vs code"}}}}
"put on some arijit singh songs" -> {{"action": "play_youtube", "params": {{"query": "arijit singh songs"}}}}
"make the sound louder" -> {{"action": "volume", "params": {{"direction": "up"}}}}
"show me my downloads" -> {{"action": "open_location", "params": {{"location": "downloads"}}}}
"fire up discord" -> {{"action": "open_app", "params": {{"app": "discord"}}}}
"what is recursion" -> {{"action": "none"}}

Request: {request}
JSON:"""


def _actions_help() -> str:
    lines = []
    for name, spec in ACTION_SPECS.items():
        params = list(spec.required) + [f"{p}?" for p in spec.optional]
        lines.append(f"- {name}({', '.join(params)})")
    return "\n".join(lines)


def parse_with_model(text: str, generate: Callable[[str], str]) -> Optional[Action]:
    """Ask the model for a JSON action; None if it gives nothing usable."""
    try:
        reply = generate(_LLM_PROMPT.format(actions=_actions_help(), request=text))
    except Exception:
        return None
    m = re.search(r"\{.*\}", reply or "", re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    name = str(data.get("action", "")).strip()
    params = data.get("params") or {}
    if name not in ACTION_SPECS or not isinstance(params, dict):
        return None
    return Action(name, params, source="llm")


_IDEA_THING = re.compile(
    r"\b(?:web ?sites?|web ?apps?|apps?|applications?|portals?|dashboards?|games?|"
    r"e-? ?commerce|online (?:shop|store)|shopping|landing page|portfolio|api|backend|"
    r"management system|chat ?bot|clone)\b",
    re.I,
)
_IDEA_VERB = re.compile(
    r"\b(?:build|built|create|make|develop|code|need|want|with|should|has|have|include|"
    r"login|users?|admin|cart|payments?|database)\b",
    re.I,
)


def looks_like_project_idea(text: str) -> bool:
    """A spoken description of software to build (not a question about one)."""
    t = (text or "").strip()
    if len(t.split()) < 5 or t.endswith("?") or re.match(r"^(?:what|why|how|who|when|is|are|does|do|can you explain)\b", t, re.I):
        return False
    return bool(_IDEA_THING.search(t) and _IDEA_VERB.search(t))
