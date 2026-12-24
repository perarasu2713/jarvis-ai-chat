"""Speaker verification: respond only to the enrolled voice.

How it works: a speaker model (SpeechBrain ECAPA-TDNN, runs locally on CPU)
turns a recording into a 192-number "voiceprint". At enrollment you record
several sentences; their average is saved. Each later command is compared to
it with cosine similarity, and only scores above a threshold are accepted.

Honest limits: this is a convenience filter, not a password. A good recording
of your voice, or a very similar voice, can pass. That is why risky actions
still need a spoken "yes", and shutdown/restart need typed confirmation.
"""

from __future__ import annotations

import io
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, List, Optional, Sequence, Tuple

ECAPA_SOURCE = "speechbrain/spkrec-ecapa-voxceleb"
MIN_THRESHOLD = 0.40
MAX_THRESHOLD = 0.70
CALIBRATION_MARGIN = 0.15
MIN_ENROLL_SAMPLES = 4


def install_hint() -> str:
    """Install commands that keep the torch build Kokoro already uses.

    SpeechBrain 1.1+ needs torch >= 2.7.1; with an older torch we pin 1.0.x so
    the installer never swaps out torch (which could break Kokoro or CUDA).
    """
    try:
        import torch

        version = torch.__version__
    except ImportError:
        return 'uv pip install "speechbrain>=1.0"'
    base, _, local = version.partition("+")
    index = f" --index-url https://download.pytorch.org/whl/{local}" if local else ""
    try:
        parts = tuple(int(p) for p in base.split(".")[:3])
    except ValueError:
        parts = (0, 0, 0)
    brain = '"speechbrain>=1.0"' if parts >= (2, 7, 1) else '"speechbrain>=1.0,<1.1"'
    return f"uv pip install torchaudio=={base}{index}\nuv pip install {brain}"


def decode_wav(wav: bytes, target_rate: int = 16000):
    """WAV bytes -> mono float32 numpy array at 16 kHz."""
    import numpy as np
    import soundfile as sf

    data, rate = sf.read(io.BytesIO(wav), dtype="float32", always_2d=True)
    mono = data.mean(axis=1)
    if rate != target_rate and len(mono):
        try:
            from math import gcd

            from scipy.signal import resample_poly

            g = gcd(int(rate), target_rate)
            mono = resample_poly(mono, target_rate // g, int(rate) // g).astype(
                "float32"
            )
        except ImportError:
            n = int(len(mono) * target_rate / rate)
            mono = np.interp(
                np.linspace(0, len(mono) - 1, n), np.arange(len(mono)), mono
            ).astype("float32")
    return mono


class EcapaEmbedder:
    """Lazy-loaded SpeechBrain ECAPA speaker encoder."""

    def __init__(self, cache_dir: Path) -> None:
        self.cache_dir = cache_dir
        self._model: Any = None

    def _load(self) -> Any:
        if self._model is not None:
            return self._model
        try:
            try:
                from speechbrain.inference.speaker import EncoderClassifier
            except ImportError:  # speechbrain < 1.0
                from speechbrain.pretrained import EncoderClassifier  # type: ignore
        except ImportError as exc:
            raise RuntimeError(
                "Voice lock needs the 'speechbrain' package. Install it with:\n"
                + install_hint()
            ) from exc
        kwargs: dict = {
            "source": ECAPA_SOURCE,
            "savedir": str(self.cache_dir),
            "run_opts": {"device": "cpu"},
        }
        try:
            # Windows needs copies instead of symlinks unless Developer Mode
            # is on; without this the first download fails with WinError 1314.
            from speechbrain.utils.fetching import LocalStrategy

            kwargs["local_strategy"] = LocalStrategy.COPY
        except ImportError:
            pass
        self._model = EncoderClassifier.from_hparams(**kwargs)
        return self._model

    def embed(self, wav: bytes):
        import numpy as np
        import torch

        audio = decode_wav(wav)
        if len(audio) < 16000 * 0.5:
            raise ValueError("Too short to recognise the voice.")
        model = self._load()
        with torch.no_grad():
            emb = model.encode_batch(torch.from_numpy(audio).unsqueeze(0))
        vec = emb.squeeze().cpu().numpy().astype("float32")
        return vec / (np.linalg.norm(vec) + 1e-9)


@dataclass
class Verification:
    accepted: bool
    score: float
    threshold: float
    reason: str = ""


def _cos(a, b) -> float:
    import numpy as np

    return float(np.dot(a, b) / ((np.linalg.norm(a) * np.linalg.norm(b)) + 1e-9))


class SpeakerVerifier:
    def __init__(
        self,
        profile_path: Path,
        embedder: Any = None,
        *,
        threshold_override: float = 0.0,
    ) -> None:
        self.profile_path = profile_path
        self.embedder = embedder or EcapaEmbedder(
            profile_path.parent / "models" / "spkrec-ecapa"
        )
        self.threshold_override = threshold_override
        self._voiceprint = None
        self._threshold: Optional[float] = None

    # ── profile ───────────────────────────────────────────────────────────
    @property
    def enrolled(self) -> bool:
        return self.profile_path.exists()

    def _load(self) -> None:
        if self._voiceprint is not None:
            return
        import numpy as np

        data = json.loads(self.profile_path.read_text(encoding="utf-8"))
        self._voiceprint = np.asarray(data["voiceprint"], dtype="float32")
        self._threshold = float(data["threshold"])

    @property
    def threshold(self) -> float:
        if self.threshold_override and self.threshold_override > 0:
            return float(self.threshold_override)
        self._load()
        return float(self._threshold)  # type: ignore[arg-type]

    def enroll(self, recordings: Sequence[bytes]) -> dict:
        import numpy as np

        if len(recordings) < MIN_ENROLL_SAMPLES:
            raise ValueError(f"Need at least {MIN_ENROLL_SAMPLES} recordings.")
        embs = [self.embedder.embed(r) for r in recordings]
        mean = np.mean(embs, axis=0)
        mean = mean / (np.linalg.norm(mean) + 1e-9)
        # Leave-one-out: how similar is each sample to the others' average?
        loo: List[float] = []
        for i, e in enumerate(embs):
            rest = np.mean([x for j, x in enumerate(embs) if j != i], axis=0)
            loo.append(_cos(e, rest))
        typical = float(np.mean(loo))
        threshold = min(MAX_THRESHOLD, max(MIN_THRESHOLD, typical - CALIBRATION_MARGIN))
        self.profile_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "model": ECAPA_SOURCE,
            "samples": len(embs),
            "self_similarity": [round(x, 4) for x in loo],
            "threshold": round(threshold, 4),
            "voiceprint": [round(float(x), 6) for x in mean],
        }
        self.profile_path.write_text(json.dumps(payload), encoding="utf-8")
        self._voiceprint, self._threshold = mean.astype("float32"), threshold
        return {"threshold": threshold, "self_similarity": loo}

    def delete(self) -> None:
        if self.profile_path.exists():
            self.profile_path.unlink()
        self._voiceprint = self._threshold = None

    # ── verify ────────────────────────────────────────────────────────────
    def verify(self, wav: bytes) -> Verification:
        if not self.enrolled:
            return Verification(False, 0.0, 1.0, "no voice enrolled")
        self._load()
        try:
            emb = self.embedder.embed(wav)
        except ValueError as exc:
            return Verification(False, 0.0, self.threshold, str(exc))
        score = _cos(emb, self._voiceprint)
        ok = score >= self.threshold
        return Verification(
            ok,
            round(score, 3),
            round(self.threshold, 3),
            "" if ok else "voice did not match",
        )


ENROLL_SENTENCES: Tuple[str, ...] = (
    "Hey Jarvis, open Visual Studio Code and my OpenJarvis project.",
    "Jarvis, create a folder named Java Practice on my desktop.",
    "Open YouTube and search for Python tutorials for beginners.",
    "What is the weather like today, and what time is my first class?",
    "Jarvis, increase the volume a little and play some music.",
    "My name is the only voice you should listen to from now on.",
)
