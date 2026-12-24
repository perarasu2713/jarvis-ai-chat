"""Timing behavior for microphone silence detection."""

from __future__ import annotations

import struct
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from openjarvis.speech.voice_io import play_audio_file, record_until_silence


class _FakeStream:
    def __init__(self, frames: list[bytes]) -> None:
        self.frames = iter(frames)
        self.reads = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return None

    def read(self, chunk: int):
        self.reads += 1
        return next(self.frames), False


def _install_audio(monkeypatch, stream: _FakeStream) -> None:
    fake_sd = SimpleNamespace(RawInputStream=lambda **kwargs: stream)
    monkeypatch.setitem(sys.modules, "numpy", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "sounddevice", fake_sd)


def test_initial_silence_stops_at_startup_timeout(monkeypatch) -> None:
    silence = bytes(1024 * 2)
    stream = _FakeStream([silence] * 300)
    _install_audio(monkeypatch, stream)

    record_until_silence(
        sample_rate=1024,
        silence_threshold=500,
        startup_silence_seconds=2,
        max_seconds=30,
    )

    # 30 ms blocks: 2 s of startup silence is ~67 reads, never all 30 s.
    assert stream.reads < 80


def test_post_speech_uses_normal_silence_window(monkeypatch) -> None:
    speech = struct.pack("1024h", *([1000] * 1024))
    silence = bytes(1024 * 2)
    stream = _FakeStream([speech] + [silence] * 200)
    _install_audio(monkeypatch, stream)

    record_until_silence(
        sample_rate=1024,
        silence_threshold=500,
        silence_seconds=2,
        startup_silence_seconds=1,
        max_seconds=30,
    )

    # one speech block, then ~2 s of 30 ms silence blocks
    assert 60 <= stream.reads <= 70


# ── Adaptive recording (realistic quiet laptop microphone) ──────────────

_RATE = 16000
_BLOCK = int(_RATE * 0.03)


class _LevelStream:
    """Feeds 30 ms blocks with a scripted RMS level per block."""

    def __init__(self, levels: list[int]) -> None:
        self.levels = levels
        self.reads = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return None

    def read(self, n: int):
        level = self.levels[self.reads] if self.reads < len(self.levels) else 0
        self.reads += 1
        # Alternating +/- samples: RMS == level.
        samples = [level if i % 2 else -level for i in range(n)]
        return struct.pack(f"{n}h", *samples), False


def _blocks(seconds: float) -> int:
    return int(round(seconds / 0.03))


def _install_levels(monkeypatch, levels):
    stream = _LevelStream(levels)
    monkeypatch.setitem(
        sys.modules, "sounddevice", SimpleNamespace(RawInputStream=lambda **kw: stream)
    )
    return stream


def test_quiet_mic_with_pause_between_words_is_recorded_whole(monkeypatch):
    """A quiet mic (speech ~350 RMS) with a 0.7 s thinking pause.

    The old fixed threshold of 500 never even detected this speech, and a
    1.5 s window after a loud word cut "Explain ... the four pillars" short.
    """
    from openjarvis.speech.voice_io import record_utterance

    noise, speech, soft = 60, 350, 140
    levels = (
        [noise] * _blocks(0.5)
        + [speech] * _blocks(1.0)  # "Explain"
        + [soft] * _blocks(0.7)  # pause / soft consonants
        + [speech] * _blocks(2.0)  # "the four pillars of OOP in Java"
        + [noise] * _blocks(3.0)
    )
    stream = _install_levels(monkeypatch, levels)

    result = record_utterance(sample_rate=_RATE)

    assert result.has_speech
    assert result.speech_seconds >= 3.0  # both phrases, pause included
    # stopped ~1.2 s after the last word, not at the pause, not at the end
    stopped_at = stream.reads * 0.03
    assert 4.9 <= stopped_at <= 5.6


def test_background_noise_alone_is_not_speech(monkeypatch):
    from openjarvis.speech.voice_io import record_utterance

    levels = [90, 110, 95, 100, 105, 98] * 200  # steady fan / room noise
    _install_levels(monkeypatch, levels)

    result = record_utterance(sample_rate=_RATE, startup_silence_seconds=3)

    assert result.has_speech is False


def test_click_is_not_speech(monkeypatch):
    from openjarvis.speech.voice_io import record_utterance

    levels = [50] * 10 + [3000] * 2 + [50] * 300
    _install_levels(monkeypatch, levels)

    result = record_utterance(sample_rate=_RATE, startup_silence_seconds=3)

    assert result.has_speech is False


def test_quiet_recording_is_normalized_and_trimmed(monkeypatch):
    import io
    import wave

    from openjarvis.speech.voice_io import record_utterance

    levels = [40] * _blocks(2.0) + [300] * _blocks(1.0) + [40] * _blocks(2.0)
    _install_levels(monkeypatch, levels)

    result = record_utterance(sample_rate=_RATE)

    assert result.has_speech
    assert result.gain > 2  # boosted toward 70% full scale
    with wave.open(io.BytesIO(result.wav)) as wf:
        seconds = wf.getnframes() / wf.getframerate()
    # 2 s of leading silence trimmed to a short pre-roll
    assert seconds < 2.2


def test_falls_back_to_device_native_rate(monkeypatch):
    import io
    import wave

    from openjarvis.speech.voice_io import record_utterance

    stream = _LevelStream([50] * 10 + [400] * 40 + [50] * 100)
    calls = []

    def open_stream(**kwargs):
        calls.append(kwargs["samplerate"])
        if kwargs["samplerate"] == 16000:
            raise RuntimeError("Invalid sample rate")
        return stream

    fake = SimpleNamespace(
        RawInputStream=open_stream,
        query_devices=lambda *a, **k: {"default_samplerate": 48000.0},
    )
    monkeypatch.setitem(sys.modules, "sounddevice", fake)

    result = record_utterance()

    assert calls == [16000, 48000]
    assert result.sample_rate == 48000
    with wave.open(io.BytesIO(result.wav)) as wf:
        assert wf.getframerate() == 48000


def _install_playback(monkeypatch, read):
    device = SimpleNamespace(play=Mock(), wait=Mock(), stop=Mock())
    monkeypatch.setitem(sys.modules, "sounddevice", device)
    monkeypatch.setitem(sys.modules, "soundfile", SimpleNamespace(read=read))
    return device


def test_play_audio_file_uses_the_decoded_sample_rate(tmp_path, monkeypatch):
    samples = object()
    read = Mock(return_value=(samples, 44100))
    device = _install_playback(monkeypatch, read)
    path = tmp_path / "digest.mp3"

    play_audio_file(path)

    read.assert_called_once_with(str(path), dtype="float32")
    device.play.assert_called_once_with(samples, 44100)
    device.wait.assert_called_once()
    device.stop.assert_called_once()


def test_play_audio_file_does_not_treat_decode_failures_as_raw_pcm(monkeypatch):
    device = _install_playback(
        monkeypatch, Mock(side_effect=RuntimeError("unsupported audio"))
    )
    with pytest.raises(RuntimeError, match="unsupported audio"):
        play_audio_file("invalid.mp3")
    device.play.assert_not_called()


@pytest.mark.parametrize(
    "failure", [RuntimeError("device failed"), KeyboardInterrupt()]
)
def test_play_audio_file_stops_on_failure_or_interrupt(monkeypatch, failure):
    device = _install_playback(monkeypatch, Mock(return_value=(object(), 16000)))
    device.wait.side_effect = failure
    with pytest.raises(type(failure)):
        play_audio_file("digest.wav")
    device.stop.assert_called_once()
