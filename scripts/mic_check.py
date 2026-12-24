"""Microphone, Whisper and Kokoro check for OpenJarvis voice mode.

Run from the repository root (PowerShell):

    uv run --no-sync python scripts/mic_check.py --list
    uv run --no-sync python scripts/mic_check.py
    uv run --no-sync python scripts/mic_check.py --device 2
    uv run --no-sync python scripts/mic_check.py --tts

What it does:
  --list   show every input device with its index
  (default) record one sentence exactly like `jarvis chat --voice`, print the
           noise floor / speech length / gain, save it to mic_check.wav and
           transcribe it with your configured Faster-Whisper settings
  --tts    synthesize a two-sentence reply with Kokoro and play it, printing
           how long the first audio took (proves real audio is played)
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

SAY = "Explain the four pillars of object-oriented programming in Java."


def list_devices() -> None:
    from openjarvis.speech.voice_io import list_input_devices

    print("Input devices (use the number with --device, or put it in")
    print('[speech] input_device = "<number or part of the name>"):\n')
    for index, name, rate in list_input_devices():
        print(f"  {index:>3}  {name}  ({rate} Hz)")


def check_mic(device: str | None, model: str | None) -> int:
    from openjarvis.core.config import load_config
    from openjarvis.speech._discovery import get_speech_backend
    from openjarvis.speech.voice_io import record_utterance

    config = load_config()
    if model:
        config.speech.model = model
    device = device or config.speech.input_device or None
    print(
        f"Whisper model: {config.speech.model}  device: {config.speech.device}  "
        f"compute: {config.speech.compute_type}  "
        f"language: {config.speech.language or 'auto'}"
    )
    print("Loading speech model...")
    backend = get_speech_backend(config)
    if backend is None:
        print("No speech backend available. Is faster-whisper installed?")
        return 1
    getattr(backend, "_ensure_model", lambda: None)()

    print(f"\nSay this after 'Listening' appears:\n  \"{SAY}\"\n")
    time.sleep(0.5)
    print("Listening...")

    def meter(level: float, voiced: bool) -> None:
        bars = int(level * 30)
        sys.stdout.write(
            f"\r  {'●' if voiced else '○'} [{'█' * bars}{' ' * (30 - bars)}]"
        )
        sys.stdout.flush()

    rec = record_utterance(
        device=device,
        silence_seconds=config.speech.end_silence_seconds,
        on_level=meter,
    )
    print("\n")
    print(f"  speech detected : {rec.has_speech}")
    print(f"  speech length   : {rec.speech_seconds} s (clip {rec.duration_seconds} s)")
    print(f"  noise floor RMS : {rec.noise_floor}   start threshold: {rec.threshold}")
    print(f"  peak level      : {rec.peak}   gain applied: {rec.gain}x")
    print(f"  sample rate     : {rec.sample_rate} Hz")
    out = Path("mic_check.wav")
    out.write_bytes(rec.wav)
    print(f"  saved           : {out.resolve()}  (play it to hear what Whisper hears)")

    if not rec.has_speech and rec.noise_floor < 2:
        print(
            "\nThe microphone sent PURE SILENCE (not even background noise). Usually:"
        )
        print(
            "  - another app has the mic (dashboard tab / Discord / Teams), or"
        )
        print(
            "  - Windows Settings > Privacy & security > Microphone > 'Let desktop apps"
        )
        print("    access your microphone' is Off, or the mic is muted.")
        print("Then retry. You can also try: --device 8, --device 17 or --device 27")
        return 2
    if not rec.has_speech:
        print(
            "\nNo speech detected. Try --list and pick your real mic with --device,"
        )
        print("and check Windows Settings > System > Sound > Input volume (70-90%).")
        return 2
    if rec.peak and rec.peak < 0.05:
        print(
            "\nWarning: the microphone is very quiet. Raise the Windows input volume."
        )

    start = time.monotonic()
    kwargs = {"format": "wav", "language": (config.speech.language or None)}
    if getattr(backend, "supports_hotwords", False) is True:
        kwargs["hotwords"] = config.speech.hotwords or "Jarvis"
    result = backend.transcribe(rec.wav, **kwargs)
    took = time.monotonic() - start
    confs = [s.confidence for s in result.segments if s.confidence is not None]
    conf = sum(confs) / len(confs) if confs else None
    print(f"\nTranscript ({took:.1f} s): {result.text!r}")
    if conf is not None:
        print(f"Confidence: {conf:.2f}")
    return 0


def check_tts() -> int:
    from openjarvis.cli._voice_chat import VoiceSession, extract_speech_chunks
    from openjarvis.core.config import load_config
    from openjarvis.speech.voice_io import play_wav

    reply = (
        "Hello, I am Jarvis. Java has four pillars of object oriented programming: "
        "encapsulation, inheritance, polymorphism and abstraction."
    )
    session = VoiceSession(load_config())
    print("Loading TTS backend...")
    backend = session.get_tts_backend()
    if backend is None:
        print("No TTS backend available. Is kokoro installed?")
        return 1
    kwargs = session.synth_kwargs_for(backend)
    print(
        f"Backend: {backend.backend_id}  voice: {kwargs.get('voice_id')}  "
        f"speed: {kwargs.get('speed')}"
    )
    session._synthesize(backend, "Ok.", kwargs)  # warm up model + voice

    chunks, _ = extract_speech_chunks(reply, 0, True, True)
    start = time.monotonic()
    for i, chunk in enumerate(chunks):
        result = session._synthesize(backend, chunk, kwargs)
        if i == 0:
            print(
                f"First audio ready after {time.monotonic() - start:.2f} s "
                f"({result.duration_seconds:.1f} s of speech)"
            )
        print(f"  playing: {chunk}")
        play_wav(result.audio, sample_rate=result.sample_rate)
    print("Done. If you heard both sentences, Kokoro playback works.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--list", action="store_true", help="list input devices")
    parser.add_argument("--device", help="input device index or part of its name")
    parser.add_argument("--model", help="override Whisper model size for this test")
    parser.add_argument("--tts", action="store_true", help="test Kokoro playback")
    args = parser.parse_args()
    if args.list:
        list_devices()
        return 0
    if args.tts:
        return check_tts()
    return check_mic(args.device, args.model)


if __name__ == "__main__":
    raise SystemExit(main())
