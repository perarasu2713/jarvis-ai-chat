# ruff: noqa: E501
"""Wake/sleep phrases, slow speech, barge-in listener, latency, Gemini speed, GPU fallback."""

from __future__ import annotations

import io
import json
import random
import sys
import time
import types
from datetime import datetime

import numpy as np
import pytest

from openjarvis.desktop.conversation import (
    AwakeState,
    BargeInMonitor,
    Latency,
    detect_wake,
    is_sleep,
    sleep_reply,
    sounds_unfinished,
    wake_reply,
    wants_interrupt,
)


@pytest.mark.parametrize(
    ("said", "rest"),
    [
        ("Hey Jarvis, wake up.", ""),
        ("Hey Jarvis, good morning!", ""),
        ("Hello Jarvis.", ""),
        ("Hi Jarvis", ""),
        ("Good morning, Jarvis.", ""),
        ("Gud morning Jarvis", ""),
        ("Jarvis, wake up!", ""),
        ("Wake up, Jarvis.", ""),
        ("Jarvis, are you there?", ""),
        ("Jarvis, I'm back.", ""),
        ("Jarvis, rise and shine.", ""),
        ("Okay Jarvis, let's go", ""),
        ("Jarvis", ""),
        ("Javis!", ""),
        ("Hey Jarvis, wake up and open YouTube", "open youtube"),
        ("Hello Jarvis, play some music", "play some music"),
        ("Jarvis, open my downloads", "open my downloads"),
        (
            "Hey Jervis, good evening, what's the weather like",
            "what's the weather like",
        ),
    ],
)
def test_wake_phrases(said, rest):
    wake = detect_wake(said)
    assert wake is not None, said
    assert wake.rest == rest


@pytest.mark.parametrize(
    "said",
    [
        "I told him about the movie",
        "my friend Jarvis is coming",
        "open youtube",
        "hello how are you",
        "",
    ],
)
def test_not_wake_phrases(said):
    assert detect_wake(said) is None


@pytest.mark.parametrize(
    "said",
    [
        "Go to sleep.",
        "Jarvis, go to sleep",
        "That's all for now, Jarvis",
        "Okay, that's all",
        "Good night Jarvis",
        "bye",
        "Thanks Jarvis, you can rest",
    ],
)
def test_sleep_phrases(said):
    assert is_sleep(said)


@pytest.mark.parametrize(
    "said",
    [
        "sleep mode settings on my laptop",
        "what time should I go to sleep tonight",
        "open youtube",
    ],
)
def test_not_sleep_phrases(said):
    assert not is_sleep(said)


@pytest.mark.parametrize(
    ("said", "unfinished"),
    [
        ("Open the downloads folder and", True),
        ("Open the downloads folder and.", True),
        ("Search Google for", True),
        ("I want to prepare for my placement because", True),
        ("Create a file called um", True),
        ("Open the downloads folder.", False),
        ("What is the time?", False),
        ("Play Believer on YouTube", False),
        ("", False),
    ],
)
def test_unfinished_sentences(said, unfinished):
    assert sounds_unfinished(said) is unfinished


def test_interrupt_words():
    assert (
        wants_interrupt("Jarvis!")
        and wants_interrupt("stop stop")
        and wants_interrupt("wait, Jarvis")
    )
    assert not wants_interrupt("so the selling price is five hundred and sixty rupees")


def test_wake_reply_is_time_aware():
    rng = random.Random(1)
    morning = wake_reply(
        "hey jarvis wake up", "Perarasu", now=datetime(2026, 12, 14, 8, 0), rng=rng
    )
    assert "Perarasu" in morning and (
        "morning" in morning or "Hello" in morning or "here" in morning
    )
    late = wake_reply(
        "hey jarvis", "Perarasu", now=datetime(2026, 12, 14, 1, 30), rng=rng
    )
    assert "late" in late.lower() or "midnight" in late.lower()
    joke = wake_reply(
        "good morning jarvis", "Perarasu", now=datetime(2026, 12, 14, 19, 0), rng=rng
    )
    assert "evening" in joke
    assert "Hey Jarvis" in sleep_reply("Perarasu", rng=rng)


def test_awake_state_times_out():
    now = [0.0]
    state = AwakeState(minutes=1, clock=lambda: now[0])
    assert not state.awake
    state.wake()
    now[0] = 59
    assert state.awake
    state.touch()
    now[0] = 59 + 61
    assert not state.awake
    state.wake()
    state.sleep()
    assert not state.awake
    assert AwakeState(minutes=1, start_awake=True, clock=lambda: 0.0).awake


def test_latency_report():
    lat = Latency()
    lat.mark("stop_talking", 10.0)
    lat.mark("heard", 10.4)
    lat.mark("first_voice", 11.6)
    assert lat.report("gemini") == "heard 0.4s · answer 1.2s (gemini) · total 1.6s"


# ── barge-in listener (no microphone needed) ─────────────────────────────


def _frames(level, n, sr=16000):
    rng = np.random.default_rng(0)
    return [
        (rng.standard_normal(int(sr * 0.03)) * level).astype("float32")
        for _ in range(n)
    ]


def _wait(cond, seconds=2.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not cond():
        time.sleep(0.01)
    return cond()


def test_barge_in_ignores_jarvis_own_echo_and_triggers_on_user():
    checked, stopped = [], []

    def check(wav):
        checked.append(wav)
        return "Jarvis"

    mon = BargeInMonitor(check, lambda: stopped.append(1))
    for f in _frames(0.02, 12):  # calibration: echo of Jarvis's voice
        mon.feed(f)
    for f in _frames(0.03, 40):  # echo continues at a similar level
        mon.feed(f)
    assert checked == []  # echo alone never triggers
    for f in _frames(0.15, 20) + _frames(0.02, 14):  # the user says "Jarvis!" over it
        mon.feed(f)
    assert _wait(lambda: mon.triggered.is_set())
    assert stopped == [1] and mon.heard == "Jarvis"
    assert checked[0][:4] == b"RIFF"


def test_barge_in_needs_check_approval():
    mon = BargeInMonitor(lambda wav: None, lambda: None)
    for f in _frames(0.01, 12) + _frames(0.2, 20) + _frames(0.01, 14):
        mon.feed(f)
    time.sleep(0.2)
    assert not mon.triggered.is_set()


# ── Gemini speed setting ─────────────────────────────────────────────────


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_gemini_asks_for_minimal_thinking_and_drops_it_if_rejected():
    import urllib.error

    from openjarvis.core.config import DesktopConfig
    from openjarvis.desktop.brain import Brain

    bodies = []

    def opener(req, timeout):
        body = json.loads(req.data)
        bodies.append(body)
        if "reasoning_effort" in body and len(bodies) == 1:
            raise urllib.error.HTTPError(
                req.full_url,
                400,
                "bad",
                {},
                io.BytesIO(b"unknown field reasoning_effort"),
            )
        return _Resp(json.dumps({"choices": [{"message": {"content": "hi"}}]}).encode())

    brain = Brain(DesktopConfig(), env={"GEMINI_API_KEY": "g"}, opener=opener)
    assert brain.cloud[0].extra == {"reasoning_effort": "minimal"}
    assert brain.write("hello") == "hi"
    assert (
        bodies[0]["reasoning_effort"] == "minimal"
        and "reasoning_effort" not in bodies[1]
    )
    assert brain.cloud[0].extra == {}
    cfg = DesktopConfig()
    cfg.gemini_reasoning = "default"
    assert Brain(cfg, env={"GEMINI_API_KEY": "g"}).cloud[0].extra == {}


# ── speech ───────────────────────────────────────────────────────────────


def test_gpu_failure_falls_back_to_cpu(monkeypatch):
    from openjarvis.speech import faster_whisper as fw

    made = []

    class FakeModel:
        def __init__(self, size, device, compute_type):
            made.append((size, device, compute_type))
            self.device = device

        def transcribe(self, audio, **kw):
            if self.device == "cuda":
                raise RuntimeError("Library cublas64_12.dll is not found")
            return iter([]), types.SimpleNamespace(
                language="en", language_probability=1.0, duration=0.5
            )

    monkeypatch.setattr(fw, "WhisperModel", FakeModel)
    monkeypatch.setattr(fw, "ctranslate2", None)
    backend = fw.FasterWhisperBackend(
        "large-v3-turbo", device="cuda", compute_type="int8_float16"
    )
    backend._ensure_model()
    assert made == [
        ("large-v3-turbo", "cuda", "int8_float16"),
        ("small", "cpu", "int8"),
    ]
    assert "cublas" in backend.fallback_reason and backend.active_device == "cpu"


def test_transcribe_passes_vocabulary_prompt(monkeypatch, tmp_path):
    from openjarvis.speech import faster_whisper as fw

    seen = {}

    class FakeModel:
        def __init__(self, *a, **k):
            pass

        def transcribe(
            self,
            path,
            language=None,
            beam_size=5,
            initial_prompt=None,
            vad_filter=False,
            **kw,
        ):
            seen["prompt"] = initial_prompt
            seg = types.SimpleNamespace(
                text=" placement drive", start=0, end=1, avg_logprob=-0.1
            )
            return iter([seg]), types.SimpleNamespace(
                language="en", language_probability=1.0, duration=1.0
            )

    monkeypatch.setattr(fw, "WhisperModel", FakeModel)
    monkeypatch.setattr(fw, "ctranslate2", None)
    backend = fw.FasterWhisperBackend("small", device="cpu", compute_type="int8")
    out = backend.transcribe(
        b"RIFF....", prompt="Perarasu is talking to Jarvis about placement, DSA."
    )
    assert out.text == "placement drive" and "placement" in seen["prompt"]


def test_playback_stops_when_interrupted(monkeypatch):
    from openjarvis.speech import voice_io

    calls = []
    fake_sd = types.SimpleNamespace(
        play=lambda data, sr: calls.append("play"),
        stop=lambda: calls.append("stop"),
        get_stream=lambda: types.SimpleNamespace(active=True),
    )
    monkeypatch.setitem(sys.modules, "sounddevice", fake_sd)
    fake_sf = types.SimpleNamespace(
        read=lambda buf, dtype=None: (np.zeros(24000 * 5, dtype="float32"), 24000)
    )
    monkeypatch.setitem(sys.modules, "soundfile", fake_sf)
    buf = io.BytesIO(b"RIFF-fake-wav")
    voice_io.SPEECH_INTERRUPT.clear()

    import threading

    threading.Timer(0.1, voice_io.SPEECH_INTERRUPT.set).start()
    t0 = time.monotonic()
    voice_io.play_wav(buf.getvalue())
    assert time.monotonic() - t0 < 1.0  # a 5 s clip stopped almost at once
    assert calls == ["play", "stop"]
    voice_io.play_wav(buf.getvalue())  # still interrupted: nothing plays
    assert calls == ["play", "stop"]
    voice_io.SPEECH_INTERRUPT.clear()


def test_speakable_reads_maths_in_words():
    from openjarvis.cli._voice_chat import _speakable

    said = _speakable(
        r"The price is \( 500 \times 1.40 = 700 \) rupees, profit \frac{60}{500} = 12\%."
    )
    assert (
        "\\" not in said
        and "times" in said
        and "equals" in said
        and "60 over 500" in said
        and "percent" in said
    )


def test_barge_in_waits_until_jarvis_is_actually_speaking():
    playing = [False]
    mon = BargeInMonitor(lambda wav: "Jarvis", lambda: None, armed=lambda: playing[0])
    for f in _frames(0.3, 40):  # loud, but Jarvis hasn't started talking yet
        mon.feed(f)
    assert mon._calib == [] and not mon.triggered.is_set()
    playing[0] = True
    for f in _frames(0.02, 12) + _frames(0.2, 20) + _frames(0.02, 14):
        mon.feed(f)
    assert _wait(lambda: mon.triggered.is_set())


# ── round 11: Mahisha's log ──────────────────────────────────────────────


def test_echo_of_jarvis_own_words_is_not_an_interrupt():
    from openjarvis.desktop.conversation import is_echo

    spoken = "First, master the fundamental linear data structures, specifically arrays, strings and linked lists."
    assert is_echo("master the fundamental data structures arrays", spoken)
    assert not is_echo("Jarvis stop", spoken)
    assert not is_echo("Jarvis, wait, open YouTube", spoken)


@pytest.mark.parametrize(
    ("said", "sleep"),
    [
        ("Can you go to sleep?", True),
        (
            "you can go to sleep and i will wake you again until then don't respond",
            True,
        ),
        ("That's all for today", True),
        ("put my laptop to sleep", False),
        ("what time should I go to sleep tonight", False),
        ("Thank you for your help Jarvis.", False),
    ],
)
def test_round11_sleep_phrases(said, sleep):
    assert is_sleep(said) is sleep


def test_latency_splits_brain_and_voice():
    lat = Latency()
    for k, v in (
        ("stop_talking", 0.0),
        ("heard", 0.4),
        ("first_token", 1.3),
        ("first_voice", 2.0),
    ):
        lat.mark(k, v)
    assert (
        lat.report("gemini")
        == "heard 0.4s · brain 0.9s (gemini) · voice 0.7s · total 2.0s"
    )


def test_weather_sentence_has_real_numbers():
    from openjarvis.desktop.hud_data import LiveData

    def fetch(url):
        if "geocoding" in url:
            return {
                "results": [{"latitude": 13.08, "longitude": 80.27, "name": "Chennai"}]
            }
        return {
            "current": {
                "temperature_2m": 28.4,
                "weather_code": 3,
                "is_day": 1,
                "relative_humidity_2m": 74,
            },
            "daily": {
                "temperature_2m_max": [31.2],
                "temperature_2m_min": [24.6],
                "precipitation_probability_max": [40],
                "weather_code": [61],
            },
        }

    live = LiveData("Chennai", fetch_json=fetch)
    live.weather()
    assert _wait(lambda: bool(live.weather()))
    s = live.weather_sentence()
    assert (
        "28°C now" in s
        and "25 to 31°C" in s
        and "chance of rain today 40%" in s
        and "rain" in s
        and "humidity 74%" in s
    )
    assert LiveData("").weather_sentence() == ""


def test_chat_prompt_never_invents_weather():
    from openjarvis.cli.assistant_cmd import _system_prompt

    assert "never invent the weather" in _system_prompt("Perarasu")
    assert "chance of rain today 40%" in _system_prompt(
        "Perarasu", "Live weather in Chennai: chance of rain today 40%."
    )


def test_whisper_hint_sentence_is_never_taken_as_a_command():
    from openjarvis.cli.assistant_cmd import _drop_prompt_echo

    assert _drop_prompt_echo("Perarasu is talking to Jarvis, their AI assistant.") == ""
    assert _drop_prompt_echo("Perarasu is talking to Jarvis. Open chrome") == "Open chrome"
    assert _drop_prompt_echo("Jarvis open notepad") == "Jarvis open notepad"


def test_first_spoken_chunk_can_end_at_a_comma():
    from openjarvis.cli._voice_chat import extract_speech_chunks

    chunks, _ = extract_speech_chunks(
        "Sure Perarasu, the weather in Chennai is warm, around 30 degrees. Carry water.",
        0,
        True,
        True,
    )
    assert chunks[0].endswith("warm,")


def test_chat_prompt_gets_live_pc_numbers():
    from openjarvis.cli.assistant_cmd import _system_prompt

    assert "CPU 12%" in _system_prompt("Perarasu", "", "Live PC status right now: CPU 12%.")
    assert "never invent CPU" in _system_prompt("Perarasu")
