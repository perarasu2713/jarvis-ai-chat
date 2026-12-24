# ruff: noqa: E501
"""Feelings: how Jarvis talks with someone who is low, tired, stressed…

When a message carries feelings (or asks Jarvis to talk like a mum, dad or
friend), extra guidance is added to the model's instructions for that reply.
Ordinary questions are unaffected.

Safety: if a message suggests the person may hurt themselves, the reply always
ends with real help (India: Tele-MANAS 14416 / 1-800-891-4416, free and 24x7;
emergency 112), added by the server so it can't be left out.
"""

from __future__ import annotations

import re
from typing import Iterable, Optional

# (label, words that suggest it, how to respond)
FEELINGS: list[tuple[str, str, str]] = [
    ("low or sad", r"\b(?:sad|low|down|depress\w*|unhappy|crying|cry|cried|tears|empty|miserable|heavy heart)\b",
     "be gentle and slow; acknowledge the feeling first, ask what happened, no quick fixes"),
    ("lonely", r"\b(?:lonely|alone|no one (?:cares|understands)|nobody (?:cares|talks|understands)|no friends|left out|ignored)\b",
     "be warm company; show you're listening; later, gently encourage reaching one person they trust"),
    ("stressed or anxious", r"\b(?:stress\w*|anxious|anxiety|panic\w*|worried|worry|tense|pressure|nervous|scared|afraid|fear\w*)\b",
     "calm and steady; slow the pace; offer one grounding step (slow breathing, writing the worry down) and break the problem into small parts"),
    ("exam or career pressure", r"\b(?:exam|exams|marks|arrear|backlog|placement|interview|results?|cgpa|fail(?:ed|ing)?)\b(?=.*\b(?:scared|worried|stress\w*|tension|afraid|nervous|pressure|can't|cannot|failed)\b)",
     "reassure that one exam or interview doesn't define them; help plan the next small, concrete step"),
    ("tired or burnt out", r"\b(?:tired|exhausted|drained|burn(?:t|ed)? ?out|sleepy|no energy|worn out|fatigued)\b",
     "validate that rest is allowed; suggest small recovery (water, food, sleep, a short walk); don't push productivity"),
    ("unmotivated or lazy", r"\b(?:lazy|unmotivated|no motivation|demotivated|procrastinat\w*|can't focus|cannot focus|don't feel like|no mood)\b",
     "no guilt or lectures; suggest starting with a tiny 2-minute step and celebrate starting"),
    ("angry or frustrated", r"\b(?:angry|anger|mad at|furious|frustrat\w*|irritat\w*|annoyed|hate (?:this|my|everything))\b",
     "let them vent without judging; reflect the frustration; only then, if they want, think about options"),
    ("heartbreak or rejection", r"\b(?:break ?up|broke up|heartbroken|heart ?break|rejected|rejection|dumped|cheated)\b",
     "be kind and patient; the pain is real; avoid clichés; remind them of their worth"),
    ("grief", r"\b(?:passed away|died|lost my (?:mom|mother|dad|father|grandma|grandpa|friend|pet)|funeral|grief|grieving|miss (?:him|her) so much)\b",
     "offer condolence sincerely; let them talk about the person; no rushing or silver linings"),
    ("guilt or shame", r"\b(?:guilty|ashamed|shame|embarrass\w*|regret\w*|my fault)\b",
     "separate the person from the mistake; be compassionate; help think about repair if they want"),
    ("overwhelmed", r"\b(?:overwhelm\w*|too much|can't handle|cannot handle|everything at once|drowning)\b",
     "help them breathe and pick just one next thing; make the load feel smaller"),
    ("homesick", r"\b(?:homesick|miss (?:my )?(?:home|family|amma|appa|mom|dad|parents))\b",
     "be warm; suggest a call home or a small comfort ritual"),
    ("bored or stuck", r"\b(?:bored|boring|stuck in life|nothing to do|no purpose|lost in life|confused about (?:my )?(?:life|future|career))\b",
     "be curious with them; ask what they used to enjoy; suggest one small new thing"),
    ("happy or proud", r"\b(?:happy|excited|proud|got (?:placed|selected|the job|an offer)|i passed|cleared|won|achieved)\b",
     "celebrate with real warmth; ask them to tell you more; reflect their effort"),
    ("grateful", r"\b(?:thank you so much|grateful|thanks a lot|you helped me)\b",
     "receive it warmly and briefly"),
    ("feelings in general", r"\b(?:i feel|i'm feeling|im feeling|feeling (?:so|very|really)|my mood|mentally|emotionally)\b",
     "notice the feeling, name it gently, and ask an open question"),
]

ROLE = re.compile(
    r"\b(?:talk|speak|chat|reply|be)\b[^.?!]{0,20}\b(?:like|as)\b[^.?!]{0,10}\b(?:my )?"
    r"(mom|mum|mother|amma|dad|father|appa|friend|best friend|bro|brother|sister|anna|akka|thambi|thangachi|"
    r"grandma|grandmother|paati|grandpa|grandfather|thatha|teacher|mentor|elder)\b"
    r"|\bbe my (mom|mum|mother|amma|dad|father|appa|friend|best friend|brother|sister|mentor)\b",
    re.I,
)

CRISIS = re.compile(
    r"\b(?:suicid\w*|kill(?:ing)? my ?self|end (?:my|it all|my life)|want to die|wanna die|don'?t want to (?:live|be alive|wake up)|"
    r"self[- ]?harm|hurt(?:ing)? my ?self|cut(?:ting)? my ?self|no reason to live|better off dead|can'?t go on|"
    r"take my (?:own )?life|disappear forever)\b",
    re.I,
)

HELP_LINE = (
    "\n\n---\n"
    "**You don't have to go through this alone.** If you might hurt yourself, please talk to someone now:\n"
    "- **Tele-MANAS** (India, free, 24×7, many languages): call **14416** or **1-800-891-4416**\n"
    "- **Emergency:** call **112**\n"
    "- Or tell someone you trust (a family member or friend) how you're feeling today.\n\n"
    "If you're outside India, please call your local emergency number."
)

GUIDE_HEAD = (
    "The person is sharing feelings. Talk to them like a caring, emotionally intelligent friend, not a textbook. "
    "Rules for this reply (they override the formatting rules above):\n"
    "- Plain, warm sentences in a few short paragraphs. No headings, no tables, no bullet lists unless they ask for steps.\n"
    "- First acknowledge and gently name what they seem to feel; validate it. Then ask one caring question, or offer one small, doable step if they want help.\n"
    "- Match their language and tone (English, Tamil, Tanglish, casual or formal). Keep it human and specific to what they said; no lectures, no diagnosis, no toxic positivity, no 'as an AI'.\n"
    "- If they ask you to talk like their mom, dad, friend or someone else, take on that warm voice (mom: caring and nurturing; dad: steady and encouraging; friend: casual and supportive), "
    "but never claim to be their real parent or invent shared memories; if they ask, say honestly you're an AI who cares how they feel.\n"
    "- Gently encourage real people and rest in their life when it fits; you support them, you don't replace the people around them.\n"
)

CRISIS_GUIDE = (
    "IMPORTANT: they may be thinking about hurting themselves. Take it seriously and stay calm and warm. "
    "Thank them for telling you, say you're glad they reached out, ask if they are safe right now, and encourage them to contact a helpline or a trusted person now. "
    "Do not give any information that could be used for self-harm. Do not end the conversation; keep talking with them.\n"
)


# Feelings are about the person ("I'm stressed"), not a topic ("explain
# stress testing", "what is anxiety in psychology?").
_ABOUT_ME = re.compile(r"\b(?:i|i'm|im|i am|i've|ive|me|my|myself|we|us|our|feeling|feel)\b", re.I)
_STUDY_QUESTION = re.compile(
    r"^\W*(?:(?:can|could) you |please |pls )*(?:explain|define|what is|what are|how (?:do|does|to)|write|"
    r"give me (?:a |an |the )?(?:code|program|example|notes)|compare|difference|solve)\b",
    re.I,
)


def _feels(text: str) -> list[tuple[str, str]]:
    if not _ABOUT_ME.search(text) or _STUDY_QUESTION.search(text):
        return []
    return [(label, how) for label, pattern, how in FEELINGS if re.search(pattern, text, re.I)]


def _recent_user_text(messages: Iterable[object], last_n: int = 3) -> str:
    """The last few things the user said (a short "yes"/"idk" follows a feeling)."""
    out: list[str] = []
    for m in reversed(list(messages)):
        role = getattr(getattr(m, "role", None), "value", getattr(m, "role", ""))
        if role == "user":
            content = getattr(m, "content", "") or ""
            # file questions: only the question at the end counts
            if "My question about these files:" in content:
                content = content.rsplit("My question about these files:", 1)[1]
            out.append(content[-1500:])
            if len(out) >= last_n:
                break
    return "\n".join(out)


def is_crisis(messages: Iterable[object]) -> bool:
    return bool(CRISIS.search(_recent_user_text(messages, 1)))


def guidance(messages: Iterable[object]) -> Optional[str]:
    """Extra instructions for this reply, or None for an ordinary question."""
    msgs = list(messages)
    latest = _recent_user_text(msgs, 1)
    recent = _recent_user_text(msgs, 3)
    # a study question ("explain stress testing") gets the normal structured
    # answer, even right after a personal conversation
    if _STUDY_QUESTION.search(latest) and not CRISIS.search(latest):
        return None
    crisis = bool(CRISIS.search(recent))
    role = ROLE.search(recent)
    found = _feels(latest)
    if not found and not role and not crisis:
        # a short reply right after sharing feelings ("idk", "yes", "hmm")
        if len(latest.split()) <= 6 and _feels(recent):
            found = [("continuing a personal conversation", "stay warm and keep listening")]
        else:
            return None
    parts = [GUIDE_HEAD]
    if crisis:
        parts.append(CRISIS_GUIDE)
    if found:
        parts.append("What they seem to feel, and how to respond:\n" + "\n".join(f"- {label}: {how}" for label, how in found[:3]))
    if role:
        who = next(g for g in role.groups() if g)
        parts.append(f"They asked you to talk like their {who.lower()}: use that warm, familiar voice throughout.")
    return "\n".join(parts)
