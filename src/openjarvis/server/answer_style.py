# ruff: noqa: E501
"""How Jarvis answers each kind of question.

Every fast (direct) reply gets the persona below; the question's type adds a
short game plan (a greeting gets two friendly lines, "13 marks" gets an exam
answer sized to the marks, code gets runnable code plus a dry run…).
Feelings are handled by companion.py and take priority.
"""

from __future__ import annotations

import re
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
            r"thanks?|thank you|thank u|tq|ok(?:ay)?|cool|nice|great|bye|see you|how are you|how r u|"
            r"what'?s up|sup|who are you|what can you do)\W*(?:jarvis|bro|buddy|da|dude)?\W*$",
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
            r"\b(?:in detail|detail(?:ed|edly)?|elaborate\w*|in[- ]depth|deep(?:ly)?|thorough\w*|completely|"
            r"step[- ]by[- ]step|with (?:diagrams?|examples?|code)|clearly|full(?:y)? explain|explain (?:everything|all))\b",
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
        re.compile(r"\b(?:difference|differences|differ|vs\.?|versus|compare|comparison|which is better)\b", re.I),
        "This is a comparison. Give a one-line answer first, then a clear Markdown comparison table with the "
        "most important points, then a short 'when to use which' section.",
    ),
    (
        "howto",
        re.compile(r"^\W*(?:how (?:to|do i|can i|should i)|steps to|guide (?:me|to)|install|set ?up|configure)\b", re.I),
        "This is a how-to. Give numbered steps in order, with exact commands or clicks in code blocks, any "
        "prerequisites first, and how to check that it worked at the end.",
    ),
    (
        "summary",
        re.compile(r"\b(?:summari[sz]e|summary|tl;?dr|key points|in short|brief(?:ly)?)\b", re.I),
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
        "that make it clear (a short paragraph or a few bullets). No long essay unless they ask for detail.",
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
]


def persona() -> str:
    """The persona, plus the signed-in user's first name so Jarvis can use it."""
    from openjarvis.server.accounts import current_user

    user = current_user.get()
    first = user.name.split()[0] if user and user.name.strip() else ""
    if not first:
        return PERSONA
    return (
        f"{PERSONA} The user's name is {first}. Use it naturally now and then (for example "
        "when greeting them), not in every message."
    )


def _question(messages: Iterable[object]) -> str:
    for m in reversed(list(messages)):
        role = getattr(getattr(m, "role", None), "value", getattr(m, "role", ""))
        if role == "user":
            text = getattr(m, "content", "") or ""
            if "My question about these files:" in text:
                text = text.rsplit("My question about these files:", 1)[1]
            return text.strip()
    return ""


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
    plan = next((how for name, _, how in TYPES if name == kind), "")
    # a deep or exam question about code also gets the code plan
    code = next(t for t in TYPES if t[0] == "code")
    if kind in ("deep", "exam") and code[1].search(q):
        plan += " " + code[2]
    asked = requested_language(q)
    lang = f"\n\n{language_rule(asked)}" if asked else ""
    return persona() + (f"\n\nHow to answer this message: {plan}" if plan else "") + lang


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
    return question_type(_question(messages)) in ("exam", "deep")
