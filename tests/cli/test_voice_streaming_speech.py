"""Terminal voice mode speaks while the reply is still streaming."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from openjarvis.cli._voice_chat import (
    VoiceSession,
    extract_speech_chunks,
    stream_reply_with_voice,
)
from openjarvis.core.config import JarvisConfig


def test_chunks_start_short_and_skip_code_and_reasoning():
    raw = (
        "<think>plan the answer.</think>Sure! Java has four pillars of OOP.\n"
        "```java\nclass A { int x = 1. }\n```\nThat is all."
    )
    chunks, consumed = extract_speech_chunks(raw, 0, True, True)
    spoken = " ".join(chunks)
    assert spoken.startswith("Sure! Java has four pillars")
    assert "plan the answer" not in spoken
    assert "class A" not in spoken
    assert "code block omitted" in spoken
    assert consumed == len(raw)


def test_incomplete_sentence_waits():
    chunks, consumed = extract_speech_chunks("Encapsulation means hid", 0, False, True)
    assert chunks == [] and consumed == 0


class _SlowEngine:
    """Streams two sentences with a long gap in between."""

    def __init__(self, gap: float) -> None:
        self.gap = gap
        self.second_sentence_sent = threading.Event()

    async def stream(self, messages, *, model, **kwargs):
        import asyncio

        yield "Hello Mahi, I am Jarvis and I am ready. "
        await asyncio.sleep(self.gap)
        self.second_sentence_sent.set()
        yield "Here is the rest of a much longer answer that follows."


def test_first_sentence_is_spoken_before_the_reply_finishes():
    engine = _SlowEngine(gap=0.6)
    tts = MagicMock()
    tts.backend_id = "kokoro"
    synth_times: list[tuple[str, bool]] = []

    def synthesize(text, **kwargs):
        synth_times.append((text, engine.second_sentence_sent.is_set()))
        return SimpleNamespace(audio=b"wav", sample_rate=24000)

    tts.synthesize.side_effect = synthesize
    session = VoiceSession(JarvisConfig())
    session._tts_backend = tts
    played: list[float] = []

    with patch(
        "openjarvis.speech.voice_io.play_wav",
        side_effect=lambda *a, **k: played.append(time.monotonic()),
    ):
        content = stream_reply_with_voice(
            engine,
            [],
            model="qwen2.5:3b",
            gen_kwargs={},
            console=MagicMock(),
            session=session,
        )

    assert content.startswith("Hello Mahi")
    assert [t for t, _ in synth_times] == [
        "Hello Mahi, I am Jarvis and I am ready.",
        "Here is the rest of a much longer answer that follows.",
    ]
    # The first sentence was synthesized while the model was still writing.
    assert synth_times[0][1] is False
    assert len(played) == 2


def test_engine_without_streaming_falls_back():
    engine = SimpleNamespace()  # no .stream
    assert (
        stream_reply_with_voice(
            engine,
            [],
            model="m",
            gen_kwargs={},
            console=MagicMock(),
            session=VoiceSession(JarvisConfig()),
        )
        is None
    )
