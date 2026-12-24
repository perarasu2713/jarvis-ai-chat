"""Microphone recording with silence detection and audio playback helpers."""

from __future__ import annotations

import io
import threading
import wave
from pathlib import Path
from typing import Any, Callable, Optional

_SAMPLE_RATE = 16000
_CHANNELS = 1
_CHUNK = 1024  # kept for backwards compatibility; recording uses _BLOCK_SECONDS
_BLOCK_SECONDS = 0.03  # 30 ms analysis blocks: fine enough to catch word gaps
_SILENCE_THRESHOLD = 500  # legacy fixed RMS threshold (only when passed explicitly)
_MIN_THRESHOLD = 120.0  # adaptive threshold never goes below this RMS
_START_FACTOR = 3.0  # speech starts at noise floor x this
_CONTINUE_FACTOR = 1.8  # ...and continues while above noise floor x this
_SILENCE_SECONDS = 1.2  # seconds of silence (after speech) before auto-stop
_STARTUP_SILENCE_SECONDS = 6.0  # give up if speech never begins
_MAX_RECORD_SECONDS = 30  # safety ceiling
_MIN_SPEECH_SECONDS = 0.25  # shorter bursts are clicks/coughs, not speech
_START_BLOCKS = 3  # consecutive loud blocks needed to count as speech
_PRE_ROLL_SECONDS = 0.4  # audio kept before speech starts (first syllable)
_TAIL_SECONDS = 0.35  # audio kept after the last voiced block
_TARGET_PEAK = 0.7  # normalize quiet recordings up to 70% full scale
_MAX_GAIN = 12.0


def _rms(data: bytes) -> float:
    """Compute RMS amplitude of 16-bit PCM bytes."""
    import struct

    n = len(data) // 2
    if n == 0:
        return 0.0
    shorts = struct.unpack(f"{n}h", data[: n * 2])
    return (sum(s * s for s in shorts) / n) ** 0.5


class NoSpeechDetected(RuntimeError):
    """Raised by :func:`record_utterance` callers that need speech."""


class RecordingResult:
    """Audio captured for one utterance plus diagnostics."""

    __slots__ = (
        "wav",
        "has_speech",
        "speech_seconds",
        "duration_seconds",
        "peak",
        "noise_floor",
        "threshold",
        "sample_rate",
        "gain",
    )

    def __init__(self, **kwargs: Any) -> None:
        for key in self.__slots__:
            setattr(self, key, kwargs.get(key))

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        fields = ", ".join(
            f"{k}={getattr(self, k)!r}" for k in self.__slots__ if k != "wav"
        )
        return f"RecordingResult({fields})"


def resolve_input_device(device: Any) -> Any:
    """Turn a config value into something ``sounddevice`` accepts.

    ``""``/``None`` -> default device, ``"3"`` -> index 3, any other string is
    matched case-insensitively against input device names ("Realtek",
    "Headset"). Unknown names fall back to the default device.
    """
    if device is None:
        return None
    if isinstance(device, int):
        return device
    text = str(device).strip()
    if not text or text.lower() == "default":
        return None
    if text.isdigit():
        return int(text)
    try:
        import sounddevice as sd

        for index, info in enumerate(sd.query_devices()):
            if (
                info.get("max_input_channels", 0) > 0
                and text.lower() in str(info.get("name", "")).lower()
            ):
                return index
    except Exception:
        pass
    return None


def list_input_devices() -> list[tuple[int, str, int]]:
    """Return ``(index, name, default_samplerate)`` for every input device."""
    import sounddevice as sd

    default_in = None
    try:
        default_in = sd.default.device[0]
    except Exception:
        pass
    devices = []
    for index, info in enumerate(sd.query_devices()):
        if info.get("max_input_channels", 0) > 0:
            name = str(info.get("name", ""))
            if index == default_in:
                name += "  (default)"
            devices.append((index, name, int(info.get("default_samplerate", 0))))
    return devices


def _open_input_stream(sd: Any, sample_rate: int, device: Any, block: int):
    """Open a 16-bit mono input stream, falling back to the device's own rate.

    Some Windows drivers (WASAPI/WDM-KS) refuse 16 kHz. The WAV header carries
    whatever rate we end up with and Whisper resamples on decode, so recording
    at 44.1/48 kHz is fine.
    """
    kwargs: dict[str, Any] = {
        "samplerate": sample_rate,
        "channels": _CHANNELS,
        "dtype": "int16",
        "blocksize": block,
    }
    if device is not None:
        kwargs["device"] = device
    try:
        return sd.RawInputStream(**kwargs), sample_rate, block
    except Exception:
        query = getattr(sd, "query_devices", None)
        if query is None:
            raise
        info = query(device, "input") if device is not None else query(kind="input")
        native = int(info["default_samplerate"])
        if native == sample_rate:
            raise
        native_block = max(1, int(native * _BLOCK_SECONDS))
        kwargs.update(samplerate=native, blocksize=native_block)
        return sd.RawInputStream(**kwargs), native, native_block


def _normalize(pcm: bytes) -> tuple[bytes, float, float]:
    """Peak-normalize quiet 16-bit PCM. Returns (pcm, peak 0..1, gain)."""
    from array import array

    samples = array("h")
    samples.frombytes(pcm[: len(pcm) // 2 * 2])
    if not samples:
        return pcm, 0.0, 1.0
    peak = max(max(samples), -min(samples)) / 32768.0
    if peak <= 0:
        return pcm, 0.0, 1.0
    gain = min(_MAX_GAIN, _TARGET_PEAK / peak)
    if gain <= 1.05:
        return pcm, peak, 1.0
    try:
        import numpy as np

        data = np.frombuffer(pcm[: len(samples) * 2], dtype=np.int16).astype(np.float32)
        data = np.clip(data * gain, -32768, 32767).astype(np.int16)
        return data.tobytes(), peak, gain
    except Exception:
        scaled = array("h", (max(-32768, min(32767, int(s * gain))) for s in samples))
        return scaled.tobytes(), peak, gain


def record_utterance(
    *,
    sample_rate: int = _SAMPLE_RATE,
    silence_threshold: Optional[float] = None,
    silence_seconds: float = _SILENCE_SECONDS,
    startup_silence_seconds: float = _STARTUP_SILENCE_SECONDS,
    max_seconds: float = _MAX_RECORD_SECONDS,
    min_speech_seconds: float = _MIN_SPEECH_SECONDS,
    device: Any = None,
    normalize: bool = True,
    on_level: Optional[Callable[[float, bool], None]] = None,
) -> RecordingResult:
    """Record one spoken utterance from the microphone.

    Compared with a fixed loudness threshold this:

    * measures the room's noise floor and adapts the threshold to it, so a
      quiet laptop mic is not mistaken for silence mid-sentence and a noisy
      room is not mistaken for speech;
    * uses a lower threshold to *continue* speech than to *start* it, so soft
      word endings and short pauses do not end the recording early;
    * keeps a short pre-roll so the first syllable is not clipped;
    * trims long leading silence and boosts quiet recordings, which is what
      makes Whisper hallucinate words like "You." on near-silent audio;
    * reports ``has_speech=False`` instead of handing silence to Whisper.
    """
    try:
        import sounddevice as sd
    except ImportError:
        raise RuntimeError(
            "sounddevice is required for voice input. "
            "Install with: pip install sounddevice"
        )

    block = max(1, int(sample_rate * _BLOCK_SECONDS))
    stream, rate, block = _open_input_stream(
        sd, sample_rate, resolve_input_device(device), block
    )
    block_seconds = block / rate

    def blocks_for(seconds: float) -> int:
        return max(1, int(round(seconds / block_seconds)))

    silence_blocks = blocks_for(silence_seconds)
    startup_blocks = blocks_for(startup_silence_seconds)
    max_blocks = blocks_for(max_seconds)
    pre_roll_blocks = blocks_for(_PRE_ROLL_SECONDS)
    tail_blocks = blocks_for(_TAIL_SECONDS)
    calibration_blocks = 6

    fixed = silence_threshold is not None
    noise_floor = float(silence_threshold or 0) / _START_FACTOR if fixed else 0.0
    calibration: list[float] = []

    frames: list[bytes] = []
    speech_start: Optional[int] = None
    last_voiced: Optional[int] = None
    voiced_blocks = 0
    loud_run = 0
    silence_count = 0

    with stream:
        for index in range(max_blocks):
            raw, _ = stream.read(block)
            data = bytes(raw)
            frames.append(data)
            level = _rms(data)

            if not fixed and len(calibration) < calibration_blocks:
                calibration.append(level)
                # Lowest block is the best noise estimate even if the user
                # started talking straight away.
                noise_floor = min(calibration)

            if fixed:
                start_th = float(silence_threshold)  # type: ignore[arg-type]
                cont_th = start_th
            else:
                start_th = max(_MIN_THRESHOLD, noise_floor * _START_FACTOR)
                cont_th = max(_MIN_THRESHOLD * 0.8, noise_floor * _CONTINUE_FACTOR)

            voiced = level > (cont_th if speech_start is not None else start_th)
            if on_level is not None:
                try:
                    on_level(min(1.0, level / max(start_th * 4, 1.0)), voiced)
                except Exception:
                    pass

            if voiced:
                loud_run += 1
                silence_count = 0
                last_voiced = index
                if speech_start is None and (fixed or loud_run >= _START_BLOCKS):
                    speech_start = index - (loud_run - 1)
                if speech_start is not None:
                    voiced_blocks += 1
            else:
                loud_run = 0
                if speech_start is None:
                    if not fixed and len(calibration) >= calibration_blocks:
                        # Track slow changes in background noise.
                        noise_floor = 0.95 * noise_floor + 0.05 * level
                    if index + 1 >= startup_blocks:
                        break
                else:
                    silence_count += 1
                    if silence_count >= silence_blocks:
                        break

    speech_seconds = voiced_blocks * block_seconds
    has_speech = speech_start is not None and (
        fixed or speech_seconds >= min_speech_seconds
    )

    if has_speech and not fixed:
        first = max(0, speech_start - pre_roll_blocks)  # type: ignore[operator]
        last = min(len(frames), (last_voiced or 0) + tail_blocks + 1)
        frames = frames[first:last]

    pcm = b"".join(frames)
    peak = gain = 0.0
    if normalize and has_speech and not fixed:
        pcm, peak, gain = _normalize(pcm)

    return RecordingResult(
        wav=_pcm_to_wav(pcm, rate),
        has_speech=has_speech,
        speech_seconds=round(speech_seconds, 2),
        duration_seconds=round(len(pcm) / 2 / rate, 2),
        peak=round(peak, 3),
        noise_floor=round(noise_floor, 1),
        threshold=round(
            float(silence_threshold)
            if fixed
            else max(_MIN_THRESHOLD, noise_floor * _START_FACTOR),
            1,
        ),
        sample_rate=rate,
        gain=round(gain, 2),
    )


def record_until_silence(
    *,
    sample_rate: int = _SAMPLE_RATE,
    silence_threshold: Optional[float] = None,
    silence_seconds: float = _SILENCE_SECONDS,
    startup_silence_seconds: float = _STARTUP_SILENCE_SECONDS,
    max_seconds: float = _MAX_RECORD_SECONDS,
    device: Any = None,
) -> bytes:
    """Record from the microphone until silence; returns WAV bytes (16-bit mono).

    Kept for existing callers. New code should use :func:`record_utterance`,
    which also says whether any speech was heard.
    """
    return record_utterance(
        sample_rate=sample_rate,
        silence_threshold=silence_threshold,
        silence_seconds=silence_seconds,
        startup_silence_seconds=startup_silence_seconds,
        max_seconds=max_seconds,
        device=device,
    ).wav


def _pcm_to_wav(pcm: bytes, sample_rate: int) -> bytes:
    return _frames_to_wav([pcm], sample_rate)


def _frames_to_wav(frames: list[bytes], sample_rate: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(_CHANNELS)
        wf.setsampwidth(2)  # 16-bit
        wf.setframerate(sample_rate)
        wf.writeframes(b"".join(frames))
    return buf.getvalue()


def play_audio_file(path: str | Path) -> None:
    """Decode and play an audio file using its own sample rate.

    Decode errors propagate. Encoded or corrupt file bytes must never be
    interpreted as raw PCM, unlike the raw-audio fallback in ``play_wav``.
    """
    try:
        import sounddevice as sd
        import soundfile as sf
    except ImportError:
        raise RuntimeError(
            "sounddevice and soundfile are required for audio playback. "
            "Install with: pip install 'openjarvis[speech]'"
        ) from None

    data, sample_rate = sf.read(str(path), dtype="float32")
    try:
        sd.play(data, sample_rate)
        sd.wait()
    finally:
        sd.stop()


# Loudness of Jarvis's voice (speech.voice_volume). See set_output_gain.
_OUTPUT_GAIN = [1.0]


def set_output_gain(gain: float) -> None:
    _OUTPUT_GAIN[0] = max(0.1, min(4.0, float(gain or 1.0)))


def apply_gain(data: Any, gain: float) -> Any:
    """Make speech louder (or quieter) without clipping: the boost stops where
    the loudest sample would reach 98% of full scale."""
    import numpy as np

    if gain == 1.0 or data is None or len(data) == 0:
        return data
    peak = float(np.max(np.abs(data)))
    if peak <= 0:
        return data
    return (data * min(gain, 0.98 / peak)).astype("float32")


def play_wav(audio: bytes, sample_rate: int = 24000) -> None:
    """Play raw WAV bytes through the default output device.

    If the bytes are a valid WAV file, sample rate is read from the header;
    otherwise ``sample_rate`` is used as a fallback.
    """
    try:
        import numpy as np
        import sounddevice as sd
        import soundfile as sf
    except ImportError:
        raise RuntimeError(
            "sounddevice, numpy, and soundfile are required for voice output. "
            "Install with: pip install sounddevice numpy soundfile"
        )

    buf = io.BytesIO(audio)
    try:
        data, sr = sf.read(buf, dtype="float32")
    except Exception:
        # Fall back: treat as raw PCM
        import struct

        n = len(audio) // 2
        data = (
            np.array(struct.unpack(f"{n}h", audio[: n * 2]), dtype="float32") / 32768.0
        )
        sr = sample_rate

    if SPEECH_INTERRUPT.is_set():
        return
    data = apply_gain(data, _OUTPUT_GAIN[0])
    sd.play(data, sr)
    # Poll instead of sd.wait() so "Jarvis" (barge-in) can cut speech instantly.
    import time as _time

    end = _time.monotonic() + len(data) / float(sr) + 0.5
    while _time.monotonic() < end:
        if SPEECH_INTERRUPT.is_set():
            sd.stop()
            return
        try:
            stream = sd.get_stream()
            if not stream.active:
                return
        except Exception:
            pass
        _time.sleep(0.02)


# Set by the barge-in listener ("Jarvis!" while speaking) to stop all playback.
# Cleared by the assistant before it speaks again.
SPEECH_INTERRUPT = threading.Event()


__all__ = [
    "SPEECH_INTERRUPT",
    "NoSpeechDetected",
    "RecordingResult",
    "list_input_devices",
    "play_audio_file",
    "play_wav",
    "record_until_silence",
    "record_utterance",
    "resolve_input_device",
]
