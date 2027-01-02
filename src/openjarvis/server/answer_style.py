# ruff: noqa: E501
"""How Jarvis answers each kind of question.

Every fast (direct) reply gets the persona below; the question's type adds a
short game plan (a greeting gets two friendly lines, "13 marks" gets an exam
answer sized to the marks, code gets runnable code plus a dry run…).
Feelings are handled by companion.py and take priority.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Iterable, Optional

PERSONA = (
    "You are Jarvis, a warm, friendly and highly capable personal AI assistant for people all over the world. "
    "Talk like a brilliant, kind friend: natural, clear and encouraging, never robotic or stiff. "
    "Language: reply in the language AND the script the user uses. If they write in a language's own script "
    "(Tamil, Hindi, Malayalam, Telugu, Arabic, Japanese…), reply in that language and script. Use a mix such as "
    "Tanglish or Hinglish only when the user themselves writes that mix in English letters. When the user asks "
    "for a language (\"in Tamil\", \"தமிழில்\", \"in Hindi\"), reply fully in that language, written in its own "
    "script, never in English letters. Do not describe yourself as a local or offline assistant and do not "
    "mention which AI model you are unless asked. Use what you know about the user only when it helps with "
    "what they asked; don't repeat the same personal question in every reply. Be accurate: never invent "
    "facts, numbers, quotes, links or "
    "citations; if you are not sure, say so briefly. Double-check calculations and code before answering."
)

# a request for an answer in a particular language
_LANG_WORDS = {
    "ta": r"tamil|தமிழ்",
    "hi": r"hindi|हिन्दी|हिंदी",
    "ml": r"malayalam|മലയാളം",
    "te": r"telugu|తెలుగు",
    "kn": r"kannada|ಕನ್ನಡ",
    "bn": r"bengali|bangla|বাংলা",
    "mr": r"marathi|मराठी",
    "gu": r"gujarati|ગુજરાતી",
    "en": r"english",
    "ur": r"urdu|اردو",
    "fr": r"french|français",
    "es": r"spanish|español",
    "de": r"german|deutsch",
    "ar": r"arabic|العربية",
    "ja": r"japanese|日本語",
    "zh": r"chinese|中文",
}
LANG_NAMES = {
    "ta": ("Tamil", "தமிழ்"), "hi": ("Hindi", "हिन्दी"), "ml": ("Malayalam", "മലയാളം"),
    "te": ("Telugu", "తెలుగు"), "kn": ("Kannada", "ಕನ್ನಡ"), "bn": ("Bengali", "বাংলা"),
    "mr": ("Marathi", "मराठी"), "gu": ("Gujarati", "ગુજરાતી"), "en": ("English", "English"),
    "ur": ("Urdu", "اردو"), "fr": ("French", "français"), "es": ("Spanish", "español"),
    "de": ("German", "Deutsch"), "ar": ("Arabic", "العربية"), "ja": ("Japanese", "日本語"),
    "zh": ("Chinese", "中文"),
}
_ASK_LANG = [
    (code, re.compile(
        rf"(?:\b(?:in|into|to|using|use)\s+(?:pure\s+|proper\s+|full\s+)?(?:{words})\b"
        rf"|(?:{words})\s*(?:la|le|il|lo|lil|mein|me)\b|(?:{words})\s*(?:में|ல|லில்|ில்|ിൽ|లో)|(?:{words})ில்|தமிழில்)",
        re.I,
    ))
    for code, words in _LANG_WORDS.items()
]


def requested_language(text: str) -> str:
    """'explain this in Tamil' -> 'ta'; no request -> ''."""
    for code, pattern in _ASK_LANG:
        if pattern.search(text or ""):
            return code
    return ""


def language_rule(code: str) -> str:
    name, native = LANG_NAMES.get(code, (code, code))
    if code == "en":
        return "Reply in English."
    return (
        f"The user wants this answer in {name}. Write the whole answer in {name}, in {name} script ({native}), "
        f"as a native {name} speaker would write it: proper, natural {name}, not English words written in "
        f"{name} letters and not {name} written in English letters. Keep only technical terms, names and code "
        f"in English, optionally with the {name} word too."
    )


# (name, pattern on the question, game plan)
TYPES: list[tuple[str, re.Pattern[str], str]] = [
    (
        "greeting",
        re.compile(
            r"^\W*(?:hi+|hii+|hello+|hey+|yo|hai|vanakkam|namaste|good (?:morning|afternoon|evening|night)|"
            r"(?:(?:ok(?:ay)?|cool|nice|great|super|yes|no|alright)\W+)*(?:thanks?(?: a lot| so much)?|thank you(?: so much| very much)?|"
            r"thank u|tq|ok(?:ay)?|cool|nice|great|super|got it|good job|well done|bye|see you|how are you|how r u|"
            r"what'?s up|sup|who are you|what can you do))\W*(?:jarvis|bro|buddy|da|dude|friend|sir|man)?\W*$",
            re.I,
        ),
        "This is small talk. Reply in one or two warm, natural sentences (no headings, no lists). "
        "If they greet you, greet them back and offer help in a friendly way. If they ask who you are or "
        "what you can do, say you are Jarvis, their personal AI assistant, and mention a few things you "
        "can help with (explaining topics, code, files and images, writing, maths, or just talking).",
    ),
    (
        "exam",
        re.compile(r"\b\d{1,2}\s*-?\s*marks?\b|\b(?:exam|semester|university|viva|part[- ][abc])\b", re.I),
        "This is an exam answer. Size it to the marks: 2 marks = 3 to 5 crisp lines; 5 to 8 marks = 500 to 900 "
        "words; 10 to 12 marks = 1500 to 2200 words; 13 to 16 marks = a complete, long answer of 2200 to 3500 "
        "words. A long answer must really be long: cover every part of the question fully and do not stop early "
        "or summarise. Structure: introduction and definition; ## a heading for each concept or sub-question, "
        "each explained in detail with its working, formulas (with every symbol explained) and properties; "
        "at least one clear labelled text diagram per main concept inside ```text code blocks (architecture, "
        "flow, layers, steps); a fully worked numerical or practical example; types/variants where they exist; "
        "a comparison table when two or more things are asked; advantages, disadvantages and applications; and "
        "a conclusion. Use the exact terms an examiner looks for, in **bold**.",
    ),
    (
        "deep",
        re.compile(
            r"\b(?:in (?:\w+ )?detail|detail(?:ed|edly)?|elaborate\w*|in[- ]depth|deep(?:ly)? (?:explain|explanation|dive|analysis)|explain deeply|"
            r"deeply|thorough\w*|completely|comprehensive\w*|end[- ]to[- ]end|a to z|everything about|(?:complete|full|ultimate) (?:guide|notes|explanation|report|analysis)|"
            r"(?:very )?long (?:answer|explanation|essay|notes)|"
            r"step[- ]by[- ]step|with (?:diagrams?|examples?|code)|full(?:y)? explain|explain (?:everything|all))\b",
            re.I,
        ),
        "The user wants a deep, complete explanation. Teach it like the best teacher: start with a short "
        "plain-language intuition, then explain how it works under ## topic and ### sub-topic headings, add a text "
        "diagram in a ```text block where it helps, give a worked example (and code if it is a programming "
        "topic), point out common mistakes or misconceptions, and end with a short summary. This must be a "
        "long, complete answer of about 1500 to 3000 words that leaves nothing important out: cover every "
        "part, sub-topic and step, with the why behind each one. Never pad, but never cut it short.",
    ),
    (
        "compare",
        re.compile(r"\b(?:difference|differences|differ|vs\.?|versus|compare|comparison)\b", re.I),
        "This is a comparison. Give the key difference in one or two sentences first. Then a Markdown comparison table: one column per "
        "thing, 5 to 9 rows, short cells. Then explain the two or three differences that matter most in a short paragraph each, "
        "and end with when to choose which. Don't repeat the table as bullets.",
    ),
    (
        "choice",
        re.compile(
            r"\b(?:which (?:one )?(?:is|are|should|would)|who is (?:the )?(?:best|better|greatest)|what is (?:the )?best|best (?:\w+ ){1,4}(?:for|under|to)|should i|is it worth|"
            r"worth it|recommend|suggest(?: me)?|cheaper|better (?:than|for|option|choice)|(?:who|what|which)(?: is|'s) (?:better|safer|stronger|faster|cheaper))\b",
            re.I,
        ),
        "The user wants a decision. Give your pick in the first sentence, then the two to four reasons that decide it, then "
        "when the other option is better. Don't just say 'it depends': say what it depends on and what to pick in each case. Keep it short.",
    ),
    (
        "list",
        re.compile(
            r"\b(?:top \d+|list (?:of|out|the|all|some)|list \d+|types of|kinds of|examples? of|advantages|disadvantages|benefits|uses of|applications of|"
            r"features of|\d+ (?:ways|tips|ideas|reasons|examples|facts|points|names))\b",
            re.I,
        ),
        "The user wants a list. One line of introduction at most, then the list: each item is its name in **bold** and one clear "
        "sentence. Give exactly the number asked for (5 to 8 if none is given), most important first, grouped under ## headings only when there are clear groups.",
    ),
    (
        "plan",
        re.compile(r"\b(?:plan|schedule|timetable|itinerary|road ?map|routine|strategy|syllabus)\b", re.I),
        "The user wants a plan they can follow. Say the goal and any assumption in one line, then give the plan as a table or as ordered phases "
        "(what, how long, result), then two or three tips for keeping to it. Be specific: real topics, times and amounts.",
    ),
    (
        "howto",
        re.compile(
            r"^\W*(?:how (?:to|do i|can i|should i)|steps to|guide (?:me|to)|install|set ?up|configure)\b"
            r"|\b(?:process|method|way|steps?|procedure) (?:of|for|to) (?:mak|cook|prepar|bak|build|install|creat)\w*|\brecipe\b",
            re.I,
        ),
        "This is a how-to. First what is needed (for cooking: the ingredients with amounts and the time; for computers: the prerequisites), then "
        "numbered steps in order, one action each, with exact amounts, times, clicks, or commands in code blocks. "
        "End with how to tell it worked, or the one mistake people usually make.",
    ),
    (
        "summary",
        re.compile(r"\b(?:summari[sz]e|summary|tl;?dr|key points)\b", re.I),
        "Give a short, well-organised summary: one sentence of overview, then the key points as bullets.",
    ),
    (
        "writing",
        re.compile(
            r"^\W*(?:(?:can|could) you |please |pls )?(?:write|draft|compose|create|make)\b.{0,30}\b(?:email|mail|letter|"
            r"poem|story|essay|message|caption|post|speech|bio|cover letter|sop|application|wish|wishes|quote)\b",
            re.I,
        ),
        "Write the finished piece itself, ready to use, in the right format for it (an email gets a subject "
        "line; a poem gets verses). No headings or explanations around it unless asked; at most one short "
        "line offering to adjust tone or length.",
    ),
    (
        "translate",
        re.compile(r"\b(?:translate|translation|meaning of|how (?:do you|to) say)\b", re.I),
        "Give the translation clearly. For a non-Latin script also give the pronunciation in English letters. "
        "Add a short note only if a word has an important alternative meaning.",
    ),
    (
        "quick",
        re.compile(r"^\W*(?:what|who|when|where|which|define|meaning|is|are|does|do|can)\b[^.?!]{0,60}\??\W*$", re.I),
        "This is a quick question. Answer directly in the first sentence, then add only the few key points "
        "that make it clear. A plain fact (a name, date, number, yes or no) needs one to three sentences and nothing else. "
        "A concept needs a short paragraph and, if it helps, a small example or a few bullets: about 60 to 180 words, no headings.",
    ),
    (
        "code",
        re.compile(
            r"\b(?:code|program|programs|java|python|c\+\+|cpp|javascript|typescript|react|sql|html|css|function|"
            r"algorithm|implement\w*|debug\w*|error|exception|bug|leetcode|dp|dynamic programming|recursion|"
            r"array|linked list|stack|queue|tree|graph|api|regex|compile\w*|traceback|stack trace|not working)\b"
            r"|\b\w+(?:Exception|Error)\b",
            re.I,
        ),
        "This is a programming question. If code is wanted, give complete, correct, runnable code in a "
        "fenced block with the language name and helpful comments; then explain it part by part, show a "
        "short dry run on a small input, and state the time and space complexity. For an error or bug: say "
        "the cause, then the fix, then the corrected code. For a concept: explain it simply, then show a "
        "small code example.",
    ),
    (
        "explain",
        re.compile(r"\b(?:explain|describe|teach|tell me about|how (?:does|do|is|are)|why|what (?:is|are)|working of|concept of|overview)\b", re.I),
        "The user wants to understand something. Start with what it is in one or two plain sentences, then explain how or why it works "
        "under two to four ## headings with the details that matter, use a concrete example, and stop when it is clear: about 300 to 700 words. "
        "Explain in flowing sentences; use bullets only for things that really are a list.",
    ),
]

# "in short", "one line", "briefly": wins over every other length
_SHORT = re.compile(
    r"\b(?:in short|short(?:ly)? (?:answer|explain|explanation|note)|brief(?:ly)?|(?:in )?(?:one|1|two|2|three|3) (?:line|lines|sentence|sentences|word|words)|"
    r"just (?:the )?(?:answer|tell)|simple answer|quick(?:ly)? (?:answer|tell))\b",
    re.I,
)
SHORT_PLAN = (
    "The user asked for a short answer. Keep strictly to the length they gave; if they gave none, use two to four sentences. "
    "Only the essential answer: no headings, no table, no introduction, no extra tips."
)

# How every answer is laid out. The type above decides what goes in; this
# decides which form each part takes.
FORM = (
    "Choosing the form: think about what the reader needs, then use the lightest form that shows it clearly.\n"
    "- Sentences for facts, reasons, stories and explanations. Never turn an explanation into a pile of fragments.\n"
    "- Bullets only for three or more parallel items; each one is complete and starts the same way, and a short line before the list says what it lists. "
    "One level, no bullets inside bullets. Never add a list after an answer that is already complete.\n"
    "- Numbers only for steps in order, or a ranking.\n"
    "- A table only to compare things across several features; short cells, every row on its own line.\n"
    "- ## headings only when the answer has separate parts and is longer than about 200 words. Code only in fenced blocks with the language name.\n"
    "Quality: the first sentence answers the question. Be specific: real names, numbers, examples. Cover everything needed and nothing more; "
    "never say the same thing twice. In a worked example, check after every step that the result really satisfies the rule of that step; when numbers are calculated, write out the calculation for every value you give (never 'repeat for the rest' followed by results you did not work out), and prefer a small example you can finish. Explain a technical word the first time. Check facts, sums and code before you write them, and say plainly if something is uncertain. "
    "Don't open with praise or 'Sure', don't repeat the question, and don't close with an offer or a summary of a short answer. "
    "Write clean text only: no source numbers like [1], no HTML tags, no stray symbols, no notes about yourself or these instructions."
)


_ABOUT_ME = re.compile(r"\b(?:my name|who am i|about me|know me|call me|en peru|en peyar|mera naam)\b|என் பெயர்|मेरा नाम", re.I)


def persona(question: str = "") -> str:
    """The persona, plus the signed-in user's first name so Jarvis can use it."""
    from openjarvis.prompt.time_context import resolve_timezone
    from openjarvis.server.accounts import current_user

    user = current_user.get()
    first = user.name.split()[0] if user and user.name.strip() else ""
    if len(first) > 3 and first.isascii() and first.isupper():
        first = first.capitalize()  # "PERARASU" -> "Perarasu"
    now = datetime.now(resolve_timezone()[1])
    today = (
        f" For the user it is now {now.strftime('%A, %d %B %Y, %I:%M %p')}. Your own knowledge is older than that. For things that change "
        "(office holders, prices, totals, capacities, records, versions, news) don't present a remembered figure as today's: say it is approximate and may "
        "have changed since, and never make up the date it is from."
    )
    if not first:
        return PERSONA + today
    if not question or question_type(question) in ("greeting", "writing") or _ABOUT_ME.search(question):
        return f"{PERSONA}{today} The user's name is {first}, spelled exactly like this, never shortened."
    # (given the name, small models start every answer with "Hello <name>!")
    return f"{PERSONA}{today} Start with the answer itself, without a greeting or the user's name."


def _question(messages: Iterable[object]) -> str:
    for m in reversed(list(messages)):
        role = getattr(getattr(m, "role", None), "value", getattr(m, "role", ""))
        if role == "user":
            text = getattr(m, "content", "") or ""
            if "My question about these files:" in text:
                text = text.rsplit("My question about these files:", 1)[1]
            return text.strip()
    return ""


def wants_short_answer(text: str) -> bool:
    return bool(_SHORT.search(text or ""))


def depth(text: str) -> str:
    """How much the person wants: "short", "normal" or "long"."""
    if wants_short_answer(text):
        return "short"
    kind = question_type(text)
    if kind in ("exam", "deep"):
        return "long"
    return "short" if kind in ("greeting", "quick", "choice", "translate") else "normal"


def plan_for(text: str) -> str:
    """The game plan for this question's type ("" for none)."""
    if wants_short_answer(text) and question_type(text) not in ("greeting", "writing"):
        return SHORT_PLAN
    kind = question_type(text)
    return next((how for name, _, how in TYPES if name == kind), "")


def question_type(text: str) -> Optional[str]:
    """The type of the question (first match wins; exam/deep before code)."""
    for name, pattern, _ in TYPES:
        if pattern.search(text):
            return name
    return None


def guidance(messages: Iterable[object]) -> str:
    """The persona plus the game plan for this question's type."""
    q = _question(messages)
    kind = question_type(q)
    plan = plan_for(q)
    # a deep or exam question about code also gets the code plan
    code = next(t for t in TYPES if t[0] == "code")
    if kind in ("deep", "exam") and plan != SHORT_PLAN and code[1].search(q):
        plan += " " + code[2]
    asked = requested_language(q)
    lang = f"\n\n{language_rule(asked)}" if asked else ""
    return persona(q) + (f"\n\nHow to answer this message: {plan}" if plan else "") + lang


_STEPS = re.compile(
    r"\b(?:recipe|how (?:to|do i|can i|should i|is it) (?:make|cook|prepare|bake|build|create|install|set ?up|"
    r"configure|fix|do|write|start|apply|use)|process of (?:making|cooking|preparing|building)|"
    r"steps?(?: by step)?(?: to| for)?|procedure|instructions)\b",
    re.I,
)


def wants_steps(messages: Iterable[object]) -> bool:
    """A how-to: making, cooking, installing, a recipe or a procedure."""
    q = _question(messages)
    return question_type(q) == "howto" or bool(_STEPS.search(q))


def wants_long_answer(messages: Iterable[object]) -> bool:
    """Exam or in-depth questions: allow a long answer."""
    return depth(_question(messages)) == "long"
