# ruff: noqa: E501  (phrase lists)
"""Human-like conversation: wake up, stay awake, wait for slow speech, interrupt.

* **Wake / sleep.** Jarvis starts asleep and only reacts to a wake phrase
  ("Hey Jarvis, wake up", "Good morning Jarvis", "Hello Jarvis", ...). Once
  awake you just talk: no "Jarvis" before every sentence. After a few quiet
  minutes, or "go to sleep" / "that's all", it sleeps again.
* **Slow speakers.** If a sentence stops in the middle ("open the folder
  and ..."), Jarvis keeps listening instead of acting on half a request.
* **Barge-in.** While Jarvis talks, a small listener watches the microphone.
  When *your* voice says "Jarvis" (or "stop", "wait"), speech stops at once
  and Jarvis listens. Its own voice coming out of the speakers is ignored
  because it does not match your voiceprint.
"""

from __future__ import annotations

import io
import random
import re
import threading
import time
import wave
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Dict, List, Optional

# How Whisper tends to spell "Jarvis".
_JARVIS = r"(?:jarvis|jervis|javis|jarvas|jarves|jarviz|jarvi|charvis|jaarvis)"
_GREET = r"(?:hey|hi|hello|hallo|helo|ok|okay|yo|oi)"
_DAYPART = (
    r"(?:good ?morning|good ?afternoon|good ?evening|gud ?morning|morning|evening)"
)
_WAKE_TAIL = (
    r"(?:wake up|wakeup|are you (?:there|up|awake|ready)|you there|you up|"
    rf"{_DAYPART}|i'?m (?:back|home|here)|let'?s (?:go|start|begin|work)|time to work|"
    r"rise and shine|get up|come online|online|activate|start up|power up|it'?s me|i need you)"
)

_WAKE_PATTERNS = [
    # "hey jarvis", "hello jarvis, wake up", "ok jarvis open youtube"
    re.compile(rf"^{_GREET}\s+{_JARVIS}\b(?:\s+{_WAKE_TAIL}\b)?(?P<rest>.*)$"),
    # "jarvis wake up", "jarvis good morning", "jarvis are you there"
    re.compile(rf"^{_JARVIS}\s+{_WAKE_TAIL}\b(?P<rest>.*)$"),
    # "good morning jarvis", "wake up jarvis", "rise and shine jarvis"
    re.compile(
        rf"^(?:{_DAYPART}|wake up|wakeup|rise and shine|get up)\s+{_JARVIS}\b(?P<rest>.*)$"
    ),
    # "hey wake up jarvis"
    re.compile(rf"^{_GREET}\s+(?:wake up|{_DAYPART})\s+{_JARVIS}\b(?P<rest>.*)$"),
    # just "jarvis"
    re.compile(rf"^{_JARVIS}$(?P<rest>)"),
    # "jarvis open youtube": wakes up and does it
    re.compile(rf"^(?:{_GREET}\s+)?{_JARVIS}\s+(?P<rest>.+)$"),
]

_SLEEP = re.compile(
    rf"^(?:(?:ok(?:ay)?|thanks|thank you|alright)\s+)?(?:{_JARVIS}\s+)?"
    r"(?:go to sleep|go sleep|sleep now|sleep mode|you can (?:sleep|rest|go now)|take a (?:break|rest|nap)|"
    r"that'?s all(?: for now)?|that will be all|good ?night|bye|bye bye|goodbye|see you(?: later)?|"
    r"stop listening|rest now|go offline)"
    rf"(?:\s+{_JARVIS})?$"
)

_INTERRUPT_WORDS = re.compile(
    rf"\b{_JARVIS}\b|\b(?:stop|wait|hold on|enough|pause|shut up|quiet|listen)\b"
)

_UNFINISHED = re.compile(
    r"(?:\b(?:and|or|but|so|because|then|the|a|an|to|of|for|with|like|um+|uh+|hmm+|er+|which|"
    r"that|is|are|was|my|your|in|on|at|if|when|also|about|into|from|please|can you|could you)|,|\.\.\.|…|-)$"
)


def clean(text: str) -> str:
    t = text.lower().replace("’", "'")
    t = re.sub(r"[^\w\s']", " ", t)
    return re.sub(r"\s+", " ", t).strip()


@dataclass
class Wake:
    phrase: str  # what was said, cleaned
    rest: str  # a command after the wake phrase ("" if none)


def detect_wake(text: str) -> Optional[Wake]:
    """'Hey Jarvis, wake up and open YouTube' -> Wake(rest='open youtube')."""
    t = clean(text)
    for pattern in _WAKE_PATTERNS:
        m = pattern.match(t)
        if m:
            rest = m.group("rest").strip()
            rest = re.sub(rf"^(?:and|then|please|{_WAKE_TAIL})\b\s*", "", rest).strip()
            rest = re.sub(r"^(?:and|then|please)\b\s*", "", rest).strip()
            return Wake(t, rest)
    return None


_SLEEP_ANYWHERE = re.compile(
    r"\b(?:go (?:back )?to sleep|go and sleep|sleep now|you can sleep|take a (?:break|rest|nap)|stop listening|"
    r"don'?t (?:respond|listen|talk)(?: to me)?(?: until| till|$)|until i (?:wake|call) you|till i (?:wake|call) you|"
    r"i'?ll wake you|i will wake you|that'?s all for (?:now|today)|good ?night jarvis|bye jarvis|"
    r"(?:you can |you may |go and |go )?take (?:some |a )?rest|rest now|you can rest|"
    r"(?:i'?ll|i will|we'?ll|we will) (?:catch|see|talk to) you (?:later|soon|tomorrow|again)|"
    r"(?:catch|see|talk to) you (?:later|soon|tomorrow)|later jarvis|that'?s (?:it|all) (?:for now |for today )?jarvis|"
    r"(?:thanks|thank you)(?: jarvis)?,? that'?s (?:all|it)|that is all|"
    r"you (?:can|may) (?:go|leave|hide|disappear)(?: now)?|(?:go and )?hide now|i'?m done for (?:now|today)|bye bye|goodbye)\b"
)
_PC_WORDS = re.compile(
    r"\b(computer|pc|laptop|system|machine|windows|screen|monitor)\b"
)


def is_sleep(text: str) -> bool:
    """'Can you go to sleep?', 'that's all for now' -> True. 'Put my laptop to sleep' -> False (PC)."""
    t = clean(text)
    if _PC_WORDS.search(t):
        return False
    if re.search(
        r"\b(?:i|we) (?:should |need to |have to |want to |must )?(?:go to |get )?sleep\b|\bwhat time\b|\bwhen should\b|\bhow (?:much|long)\b",
        t,
    ):
        return False  # about the user's own sleep, not Jarvis
    if re.search(
        r"\b(?:i|we) (?:need|want|have|should|will|am going|are going) to (?:take|get) (?:some |a )?rest\b", t
    ):
        return False  # the user resting, not Jarvis
    return bool(_SLEEP.match(t) or _SLEEP_ANYWHERE.search(t))


def wants_interrupt(text: str) -> bool:
    return bool(_INTERRUPT_WORDS.search(clean(text)))


def is_echo(heard: str, spoken: str) -> bool:
    """True if what the mic heard is mostly Jarvis's own words (speaker echo)."""
    words = [
        w
        for w in clean(heard).split()
        if len(w) > 2 and w not in {"jarvis", "stop", "wait"}
    ]
    if not words:
        return False
    said = set(clean(spoken).split())
    return sum(w in said for w in words) / len(words) >= 0.5


def sounds_unfinished(text: str) -> bool:
    """'Open the downloads folder and' -> True: wait for the rest."""
    t = text.strip().lower()
    if not t:
        return False
    if re.search(r"[.!?]$", t) and not t.endswith("..."):
        # Whisper adds a full stop even to cut-off sentences; only trust it
        # when the last word is not a joining word.
        t = t[:-1]
    return bool(_UNFINISHED.search(t.strip()))


def _part_of_day(hour: int) -> str:
    if 5 <= hour < 12:
        return "morning"
    if 12 <= hour < 17:
        return "afternoon"
    if 17 <= hour < 22:
        return "evening"
    return "night"


def wake_reply(
    phrase: str,
    name: str = "",
    now: Optional[datetime] = None,
    rng: Optional[random.Random] = None,
) -> str:
    """A natural, time-aware greeting. Never the same few words every time."""
    now = now or datetime.now()
    rng = rng or random.Random()
    you = f", {name.strip()}" if (name or "").strip() else ""
    part = _part_of_day(now.hour)
    said = re.search(r"(morning|afternoon|evening)", phrase)
    if said and said.group(1) != part and part != "night":
        return rng.choice(
            [
                f"Good {said.group(1)}? It's already {part}{you}, but I'm wide awake. What do you need?",
                f"It's {part} actually{you}, but I'll take it. What can I do for you?",
            ]
        )
    if part == "night":
        return rng.choice(
            [
                f"Up late again{you}? I'm here. What are we working on?",
                f"Burning the midnight oil{you}? I'm online. What do you need?",
            ]
        )
    return rng.choice(
        [
            f"Good {part}{you}. I'm up and ready. What can I do for you?",
            f"Good {part}{you}. All systems online. What's the plan?",
            f"At your service{you}. What do you need this {part}?",
            f"Hello{you}. I'm listening. How can I help?",
            f"I'm here{you}. What are we doing this {part}?",
        ]
    )


def sleep_reply(name: str = "", rng: Optional[random.Random] = None) -> str:
    rng = rng or random.Random()
    you = f", {name.strip()}" if (name or "").strip() else ""
    return rng.choice(
        [
            f"Alright{you}. I'll be here. Just say 'Hey Jarvis' when you need me.",
            f"Going quiet{you}. Say 'Hey Jarvis' to wake me up.",
            f"Okay{you}, standing by. Call me with 'Hey Jarvis'.",
        ]
    )


class AwakeState:
    """Asleep until a wake phrase; awake until quiet for ``minutes``."""

    def __init__(
        self,
        minutes: float = 5.0,
        start_awake: bool = False,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.minutes = max(0.5, float(minutes or 5))
        self._clock = clock
        self._until = self._clock() + self.minutes * 60 if start_awake else 0.0

    @property
    def awake(self) -> bool:
        return self._clock() < self._until

    def wake(self) -> None:
        self._until = self._clock() + self.minutes * 60

    touch = wake  # any exchange keeps Jarvis awake

    def sleep(self) -> None:
        self._until = 0.0


@dataclass
class Latency:
    """Where the time goes in one turn: heard → understood → first word."""

    marks: Dict[str, float] = field(default_factory=dict)
    clock: Callable[[], float] = time.monotonic

    def mark(self, name: str, at: Optional[float] = None) -> None:
        self.marks[name] = self.clock() if at is None else at

    def report(self, brain: str = "") -> str:
        m = self.marks
        parts: List[str] = []
        if "stop_talking" in m and "heard" in m:
            parts.append(f"heard {m['heard'] - m['stop_talking']:.1f}s")
        tag = f" ({brain})" if brain else ""
        if "heard" in m and "first_token" in m and "first_voice" in m:
            # thinking (the brain's first word) + voice (speaking that sentence)
            parts.append(f"brain {m['first_token'] - m['heard']:.1f}s{tag}")
            parts.append(f"voice {m['first_voice'] - m['first_token']:.1f}s")
        elif "heard" in m and "first_voice" in m:
            parts.append(f"answer {m['first_voice'] - m['heard']:.1f}s{tag}")
        if "stop_talking" in m and "first_voice" in m:
            parts.append(f"total {m['first_voice'] - m['stop_talking']:.1f}s")
        return " · ".join(parts)


def _wav_bytes(samples, sample_rate: int) -> bytes:
    import numpy as np

    pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2").tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm)
    return buf.getvalue()


class BargeInMonitor:
    """Listens while Jarvis speaks; calls ``check(wav)`` on each burst of speech.

    ``check`` decides (your voice + "Jarvis"/"stop"?). When it returns True,
    ``on_interrupt`` runs (it stops the audio) and ``heard`` keeps the text.

    The loudness threshold adapts to the echo of Jarvis's own voice, measured
    during the first moments of playback, so speakers do not trigger it.
    """

    FRAME = 0.03  # seconds per analysis frame

    def __init__(
        self,
        check: Callable[[bytes], Optional[str]],
        on_interrupt: Callable[[], None],
        *,
        device=None,
        sample_rate: int = 16000,
        min_rms: float = 0.012,
        echo_factor: float = 2.2,
        armed: Optional[Callable[[], bool]] = None,
    ) -> None:
        # Only start measuring once Jarvis's voice is actually playing, so the
        # echo level is learned from real speech, not from the silence before.
        self.armed = armed
        self.check = check
        self.on_interrupt = on_interrupt
        self.device = device
        self.sample_rate = sample_rate
        self.min_rms = min_rms
        self.echo_factor = echo_factor
        self.heard: Optional[str] = None
        self.triggered = threading.Event()
        self._stream = None
        self._lock = threading.Lock()
        self._reset()

    def _reset(self) -> None:
        self._calib: List[float] = []
        self._floor = 0.0
        self._loud = 0
        self._quiet = 0
        self._capturing = False
        self._buf: List = []
        self._pre: List = []
        self._busy = False

    # ── microphone ───────────────────────────────────────────────────────
    def start(self) -> "BargeInMonitor":
        import sounddevice as sd

        self._reset()
        self.heard = None
        self.triggered.clear()
        block = int(self.sample_rate * self.FRAME)

        def callback(indata, frames, t, status):  # noqa: ARG001
            self.feed(indata[:, 0].copy())

        self._stream = sd.InputStream(
            samplerate=self.sample_rate,
            channels=1,
            dtype="float32",
            blocksize=block,
            device=self.device,
            callback=callback,
        )
        self._stream.start()
        return self

    def stop(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass

    def __enter__(self) -> "BargeInMonitor":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()

    # ── analysis (pure: testable without a microphone) ───────────────────
    def feed(self, frame) -> None:
        import numpy as np

        if self.triggered.is_set():
            return
        if self.armed is not None and not self.armed():
            return
        rms = float(np.sqrt(np.mean(np.square(frame)))) if len(frame) else 0.0
        if len(self._calib) < 12:  # first ~0.36 s: learn the echo level
            self._calib.append(rms)
            self._floor = float(np.median(self._calib))
            self._pre = (self._pre + [frame])[-8:]
            return
        threshold = max(self.min_rms, self._floor * self.echo_factor)
        loud = rms > threshold
        if not self._capturing:
            self._pre = (self._pre + [frame])[-8:]
            self._loud = self._loud + 1 if loud else 0
            if not loud:
                # Slowly follow the echo level of Jarvis's own voice.
                self._floor = 0.97 * self._floor + 0.03 * rms
            if self._loud >= 3:  # ~90 ms of sound above the echo
                self._capturing = True
                self._buf = list(self._pre)
                self._quiet = 0
            return
        self._buf.append(frame)
        self._quiet = 0 if loud else self._quiet + 1
        seconds = len(self._buf) * self.FRAME
        if self._quiet >= 12 or seconds >= 2.2:  # 0.36 s pause or 2.2 s max
            chunk = np.concatenate(self._buf)
            self._capturing = False
            self._loud = 0
            self._buf = []
            if not self._busy and seconds >= 0.3:
                self._busy = True
                threading.Thread(
                    target=self._decide, args=(chunk,), daemon=True
                ).start()

    def _decide(self, samples) -> None:
        try:
            text = self.check(_wav_bytes(samples, self.sample_rate))
        except Exception:
            text = None
        finally:
            self._busy = False
        if text is not None and not self.triggered.is_set():
            self.heard = text
            self.triggered.set()
            try:
                self.on_interrupt()
            except Exception:
                pass
