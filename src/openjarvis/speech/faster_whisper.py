"""Faster-Whisper speech-to-text backend (local, CTranslate2-based)."""

from __future__ import annotations

import logging
import os
import tempfile
from inspect import signature
from typing import List, Optional

from openjarvis.core.registry import SpeechRegistry
from openjarvis.speech._stubs import Segment, SpeechBackend, TranscriptionResult

try:
    from faster_whisper import WhisperModel
except ImportError:
    WhisperModel = None  # type: ignore[assignment, misc]

try:
    import ctranslate2
except ImportError:
    ctranslate2 = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

# Spoken questions are short and stand alone, so:
# - beam search (5) instead of greedy decoding: noticeably fewer misheard words
#   on CPU int8 "small" for a small latency cost;
# - no conditioning on previous text: a mistake in one segment cannot snowball
#   into the next, a common cause of repeated/garbled endings;
# - the VAD filter drops silent stretches before decoding, which is what stops
#   Whisper from inventing "You." / "Thank you." on near-silence. Generous
#   padding keeps it from cutting word starts and ends.
_COMMAND_DECODE_OPTIONS: dict = {
    "beam_size": 5,
    "condition_on_previous_text": False,
    "vad_filter": True,
    "vad_parameters": {"min_silence_duration_ms": 700, "speech_pad_ms": 300},
}


_DLL_DIRS_ADDED = False


def _add_cuda_dll_dirs() -> None:
    """Windows: let CTranslate2 find CUDA DLLs installed as pip packages.

    ``uv pip install nvidia-cublas-cu12 nvidia-cudnn-cu12`` puts cuBLAS and
    cuDNN under site-packages/nvidia/*/bin; Windows only searches there if we
    say so. Harmless when the packages are missing.
    """
    global _DLL_DIRS_ADDED
    if _DLL_DIRS_ADDED or os.name != "nt":
        return
    _DLL_DIRS_ADDED = True
    import site
    import sys
    from pathlib import Path

    roots = list(site.getsitepackages()) + [site.getusersitepackages(), sys.prefix]
    for root in roots:
        base = Path(root) / "nvidia"
        if not base.is_dir():
            base = Path(root) / "Lib" / "site-packages" / "nvidia"
        if not base.is_dir():
            continue
        for bin_dir in base.glob("*/bin"):
            try:
                os.add_dll_directory(str(bin_dir))
                os.environ["PATH"] = (
                    str(bin_dir) + os.pathsep + os.environ.get("PATH", "")
                )
            except OSError:
                pass


def _segment_confidence(seg: object) -> Optional[float]:
    """Map Whisper's average log-probability to a 0..1 confidence."""
    import math

    logprob = getattr(seg, "avg_logprob", None)
    if not isinstance(logprob, (int, float)):
        return None
    return round(math.exp(min(0.0, float(logprob))), 3)


@SpeechRegistry.register("faster-whisper")
class FasterWhisperBackend(SpeechBackend):
    """Local speech-to-text using Faster-Whisper (CTranslate2)."""

    backend_id = "faster-whisper"
    supports_hotwords = True

    def __init__(
        self,
        model_size: str = "base",
        device: str = "auto",
        compute_type: str = "float16",
    ) -> None:
        self._model_size = model_size
        self._device = device
        self._compute_type = compute_type
        self._model: Optional[WhisperModel] = None
        self._last_error: Optional[str] = None
        # Set when the GPU could not be used and the CPU took over.
        self.fallback_reason: Optional[str] = None
        self.active_device = device

    def _resolve_compute_type(self) -> str:
        """Pick a CTranslate2 compute type supported by the configured device."""
        if ctranslate2 is None:
            return self._compute_type

        try:
            supported = set(ctranslate2.get_supported_compute_types(self._device))
        except Exception as exc:
            logger.debug(
                "Could not inspect CTranslate2 compute types for %s: %s",
                self._device,
                exc,
            )
            return self._compute_type

        if self._compute_type in supported:
            return self._compute_type

        preferences = (
            ("int8", "float32", "int8_float32", "int16")
            if self._compute_type == "float16"
            else ("float32", "int8", "int8_float32", "int16")
        )
        fallback = next((value for value in preferences if value in supported), None)
        if fallback is None:
            return self._compute_type

        logger.warning(
            "CTranslate2 compute_type=%r is not supported on device=%r; "
            "using %r instead",
            self._compute_type,
            self._device,
            fallback,
        )
        return fallback

    def _ensure_model(self) -> WhisperModel:
        """Lazy-load the Whisper model on first use."""
        if self._model is None:
            if WhisperModel is None:
                self._last_error = (
                    "faster-whisper is not installed. "
                    "Install with: uv sync --extra desktop"
                )
                raise ImportError(self._last_error)
            if self._device in {"cuda", "auto"}:
                _add_cuda_dll_dirs()
            compute_type = self._resolve_compute_type()
            try:
                self._model = WhisperModel(
                    self._model_size,
                    device=self._device,
                    compute_type=compute_type,
                )
                if self._device == "cuda":
                    self._check_cuda(self._model)
            except Exception as exc:
                if self._device != "cuda":
                    raise
                # GPU not usable (no CUDA DLLs, out of memory): keep working
                # on the CPU with a model that is fast enough there.
                self._model = None
                self.fallback_reason = f"GPU speech recognition unavailable ({exc})"
                logger.warning("%s; using CPU", self.fallback_reason)
                cpu_model = (
                    "small"
                    if self._model_size.startswith(("large", "distil-large", "medium"))
                    else self._model_size
                )
                self._device, self._compute_type = "cpu", "int8"
                self.active_device = "cpu"
                self._model = WhisperModel(cpu_model, device="cpu", compute_type="int8")
        self._last_error = None
        return self._model

    @staticmethod
    def _check_cuda(model: WhisperModel) -> None:
        """Decode 0.5 s of silence: missing cuDNN/cuBLAS DLLs only fail here."""
        import numpy as np

        segments, _ = model.transcribe(
            np.zeros(8000, dtype="float32"), language="en", beam_size=1
        )
        list(segments)

    def transcribe(
        self,
        audio: bytes,
        *,
        format: str = "wav",
        language: Optional[str] = None,
        hotwords: Optional[str] = None,
        prompt: Optional[str] = None,
    ) -> TranscriptionResult:
        """Transcribe audio bytes using Faster-Whisper."""
        try:
            model = self._ensure_model()

            # Write audio to a temp file (faster-whisper needs a file path).
            # delete=False + manual unlink: on Windows an open
            # NamedTemporaryFile holds an exclusive handle, so PyAV's reopen
            # of tmp.name inside model.transcribe() fails with EACCES.
            suffix = f".{format}" if not format.startswith(".") else format
            tmp = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)
            try:
                with tmp:
                    tmp.write(audio)

                kwargs: dict = {}
                if language:
                    kwargs["language"] = language
                params = signature(model.transcribe).parameters
                # Decoding settings tuned for short voice commands. Each is
                # passed only if this Faster-Whisper release accepts it.
                for name, value in _COMMAND_DECODE_OPTIONS.items():
                    if name in params:
                        kwargs[name] = value
                # Older supported Faster-Whisper releases lack this keyword.
                if hotwords and "hotwords" in params:
                    # A vocabulary hint fixes names Whisper otherwise
                    # mishears ("Jarvis" -> "Charis", "Service"). On its own
                    # it can make the model "hear" the hinted word in noise,
                    # so it always comes with the VAD filter (#1301).
                    kwargs["hotwords"] = hotwords
                    kwargs["vad_filter"] = True

                if prompt and "initial_prompt" in params:
                    # A natural sentence with the user's own words (names,
                    # subjects) steers spelling without the hallucination
                    # risk of a long hotword list.
                    kwargs["initial_prompt"] = prompt
                segments_iter, info = model.transcribe(tmp.name, **kwargs)
                segments_list = list(segments_iter)
            finally:
                try:
                    os.unlink(tmp.name)
                except OSError as unlink_exc:
                    logger.debug(
                        "Could not remove temp audio file %s: %s",
                        tmp.name,
                        unlink_exc,
                    )
        except Exception as exc:
            self._last_error = str(exc)
            raise

        # Build result
        text = "".join(seg.text for seg in segments_list).strip()
        segments = [
            Segment(
                text=seg.text.strip(),
                start=seg.start,
                end=seg.end,
                confidence=_segment_confidence(seg),
            )
            for seg in segments_list
        ]

        self._last_error = None
        return TranscriptionResult(
            text=text,
            language=getattr(info, "language", None),
            confidence=getattr(info, "language_probability", None),
            duration_seconds=getattr(info, "duration", 0.0),
            segments=segments,
        )

    def health(self) -> bool:
        """Check if model is loaded or loadable."""
        try:
            self._ensure_model()
            return True
        except Exception as exc:
            self._last_error = str(exc)
            logger.debug("Faster-Whisper health check failed: %s", exc)
            return False

    def last_error(self) -> Optional[str]:
        """Return the last model load or transcription error, if any."""
        return self._last_error

    def supported_formats(self) -> List[str]:
        """Supported audio formats (same as ffmpeg/Whisper)."""
        return ["wav", "mp3", "m4a", "ogg", "flac", "webm"]
