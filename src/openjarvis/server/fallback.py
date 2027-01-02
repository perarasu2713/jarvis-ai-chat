# ruff: noqa: E501
"""Backup chain: whatever fails, the chat still answers.

The model the user picked answers first. If it fails before or while
answering (free-tier limit, no internet, Ollama stopped, a model that hangs or
says nothing), the next available model in the chain takes over, and the reply
says so in one short line. A model that just failed is skipped for a while
(longer for a daily limit) so later questions don't wait on it again.

Default chain (only models that are actually available are tried):

    chosen model -> gemini-flash-lite-latest -> NVIDIA nemotron lightning
    -> NVIDIA glm-5.3-flash -> gemini-flash-latest -> local Ollama model

Private mode (files the user wants kept on this computer) uses local models
only. Override the chain with ``~/.openjarvis/fallbacks.json``:

    {"chat": ["gemini-flash-lite-latest", "local"],
     "vision": ["gemini-flash-latest", "local"]}
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable, Dict, List, Optional

log = logging.getLogger("openjarvis.server.fallback")

LOCAL = "local"  # "the best installed Ollama chat model"

# Fastest first, from real measurements on the user's laptop (Dec 2026):
# Gemini Flash Lite ~1-3 s, NVIDIA Nemotron Lightning ~2 s, then two more
# Gemini Lite models (each has its own free daily quota, so together they keep
# the app fast all day), then the local model (works offline, slower).
# Removed: glm-5.3-flash and gemini-flash-latest (often >25 s to the first
# word), qwen2.5:7b (too slow on a 4 GB GPU).
DEFAULT_CHAT_CHAIN = [
    "gemini-flash-lite-latest",
    "nvidia/nemotron-3.5-lightning-30b-a3b",
    "gemini-3.1-flash-lite",
    "gemini-2.5-flash-lite",
    LOCAL,
]
DEFAULT_VISION_CHAIN = [
    "gemini-flash-lite-latest",
    "nvidia/nemotron-3.5-super-vl-120b-a12b",
    "gemini-3.1-flash-lite",
    LOCAL,
]

# How long to wait for the FIRST word. Cloud models answer in a few seconds;
# a local model may first have to load into memory.
FIRST_TOKEN_TIMEOUT_CLOUD = 25.0
FIRST_TOKEN_TIMEOUT_LOCAL = 120.0
# Longest pause allowed between words once an answer has started.
IDLE_TIMEOUT = 60.0

CONTINUE_PROMPT = (
    "Your previous reply (above) was cut off. Write ONLY what comes next, starting "
    "from the next sentence. Do not repeat any heading, sentence, table header or code "
    "you already wrote, do not restart the section, keep the same format, and never "
    "mention that you are continuing or that anything was cut off."
)

# A model that takes over sometimes announces it: drop such lines.
_SELF_NOTE = re.compile(
    r"^\s*[\(\[_*]*[^\n]{0,80}\b(?:continu\w*|cut[- ]?off|picking up|resum\w*)\b[^\n]{0,60}"
    r"(?:cut[- ]?off|left off|where|point|previous|stopped|from)[^\n]{0,40}[\)\]_*.]*\s*$",
    re.I,
)
_SENTENCE_END = re.compile(r"(?:\n|[.!?:;](?=\s)|[。！？])")

_VISION_LOCAL = (
    "qwen2.5vl",
    "qwen3-vl",
    "llava",
    "moondream",
    "minicpm-v",
    "granite3.2-vision",
    "llama3.2-vision",
    "gemma3",
)


def is_local_name(model: str) -> bool:
    """Ollama names look like 'qwen2.5:3b'; cloud ones like 'gemini-…' or 'org/model'."""
    if not model:
        return False
    if model == LOCAL:
        return True
    if model.startswith(
        ("gemini-", "gpt-", "claude-", "o1-", "o3-", "o4-", "openrouter/")
    ):
        return False
    return "/" not in model


# ── cool-down after failures ─────────────────────────────────────────────────


@dataclass
class _Cooldown:
    until: Dict[str, float] = field(default_factory=dict)
    reason: Dict[str, str] = field(default_factory=dict)

    def active(self, model: str) -> bool:
        return self.until.get(model, 0.0) > time.time()

    def put(self, model: str, seconds: float, reason: str) -> None:
        self.until[model] = time.time() + seconds
        self.reason[model] = reason

    def clear(self, model: str) -> None:
        self.until.pop(model, None)
        self.reason.pop(model, None)


COOLDOWN = _Cooldown()


def classify(exc: BaseException) -> tuple[str, float]:
    """(short reason for the user, seconds to skip the model)."""
    text = f"{type(exc).__name__}: {exc}"
    low = text.lower()
    if isinstance(exc, asyncio.TimeoutError) or "timed out" in low or "timeout" in low:
        return "it took too long to answer", 60
    if isinstance(exc, EmptyAnswer):
        return "it gave an empty answer", 60
    if (
        "429" in low
        or "resource_exhausted" in low
        or "rate limit" in low
        or "quota" in low
    ):
        if re.search(r"per ?day|perday|daily|requests_per_day|rpd", low):
            return "its free daily limit was reached", 3 * 3600
        return "its free limit was reached for now", 90
    if (
        "401" in low
        or "403" in low
        or "unauthorized" in low
        or "permission" in low
        or "api key" in low
        or "api_key" in low
    ):
        return "its key was refused", 30 * 60
    if "404" in low or "not found" in low:
        return "that model isn't available to your account", 3600
    if (
        "connect" in low
        or "unreachable" in low
        or "network" in low
        or "name resolution" in low
    ):
        return "it couldn't be reached (internet or server off)", 60
    if re.search(r"\b5\d\d\b", low):
        return "its server had an error", 60
    return "it failed", 45


class EmptyAnswer(RuntimeError):
    pass


# ── which models can be tried right now ──────────────────────────────────────


@dataclass
class Availability:
    local_models: List[str]
    gemini_key: bool
    nim_models: List[str]

    def can_use(self, model: str) -> bool:
        if model == LOCAL:
            return bool(self.local_chat_models())
        if model.startswith("gemini-"):
            return self.gemini_key
        if is_local_name(model):
            return model in self.local_models
        return model in self.nim_models

    def local_chat_models(self) -> List[str]:
        from openjarvis.server.model_capabilities import is_embed_only_model

        return [
            m
            for m in self.local_models
            if not is_embed_only_model(m)
            and not m.split(":")[0].lower().startswith(_VISION_LOCAL)
        ]

    def local_vision_models(self) -> List[str]:
        return [
            m
            for m in self.local_models
            if m.split(":")[0].lower().startswith(_VISION_LOCAL)
        ]


_nim_cache: Dict[str, Any] = {"at": 0.0, "models": []}


def nim_api_key() -> str:
    """NVIDIA key: environment first, else ~/.openjarvis/cloud-keys.env (saved
    from the Cloud Models tab). Copied into the environment so the NVIDIA
    engine (chosen NVIDIA models) uses it too."""
    key = os.environ.get("NIM_API_KEY", "")
    if key:
        return key
    try:
        from openjarvis.server.cloud_router import _load_keys

        key = _load_keys().get("NIM_API_KEY", "")
    except Exception:
        key = ""
    if key:
        os.environ["NIM_API_KEY"] = key
    return key


def _nim_models_sync(force: bool = False) -> List[str]:
    """NVIDIA models this key can use (cached for 10 minutes)."""
    if not nim_api_key():
        return []
    if not force and time.time() - _nim_cache["at"] < 600:
        return list(_nim_cache["models"])
    try:
        from openjarvis.engine.nim import NIMEngine

        models = NIMEngine(timeout=8.0).list_models()
    except Exception as exc:  # offline, bad key...
        log.warning("Couldn't list NVIDIA models: %s", exc)
        models = []
    _nim_cache.update(at=time.time(), models=models)
    return list(models)


_nim_refreshing = {"busy": False}


def _nim_models_cached() -> List[str]:
    """The cached NVIDIA list; refreshes it in the background when old, so a
    chat never waits for NVIDIA's (slow) model list."""
    if (
        nim_api_key()
        and time.time() - _nim_cache["at"] >= 600
        and not _nim_refreshing["busy"]
    ):
        _nim_refreshing["busy"] = True

        def work() -> None:
            try:
                _nim_models_sync(force=True)
            finally:
                _nim_refreshing["busy"] = False

        import threading

        threading.Thread(target=work, daemon=True, name="nim-models").start()
    return list(_nim_cache["models"])


def warm_up() -> None:
    """At server start: fetch the NVIDIA model list in the background, so the
    first question can already use NVIDIA backups."""
    _nim_models_cached()


_avail_cache: Dict[str, Any] = {"at": 0.0, "value": None}


async def availability() -> Availability:
    """What can be used right now (cached for 20 s: this runs on every message)."""
    cached = _avail_cache["value"]
    if cached is not None and time.time() - _avail_cache["at"] < 20:
        return cached
    if cached is not None:
        # answer with what we know; refresh in the background (no waiting)
        if not _avail_cache.get("busy"):
            _avail_cache["busy"] = True

            async def refresh() -> None:
                try:
                    _avail_cache.update(at=time.time(), value=await _availability())
                finally:
                    _avail_cache["busy"] = False

            asyncio.get_running_loop().create_task(refresh())
        return cached
    value = await _availability()
    _avail_cache.update(at=time.time(), value=value)
    return value


async def _availability() -> Availability:
    from openjarvis.server.cloud_router import _load_keys, list_local_models

    keys = _load_keys()
    try:
        local = await asyncio.wait_for(list_local_models(), timeout=3.0)
    except Exception:
        local = []
    nim = _nim_models_cached()
    return Availability(
        local_models=list(local),
        gemini_key=bool(keys.get("GEMINI_API_KEY") or keys.get("GOOGLE_API_KEY")),
        nim_models=nim,
    )


def _config_chain(kind: str) -> Optional[List[str]]:
    from openjarvis.core.config import get_config_dir

    path = Path(get_config_dir()) / "fallbacks.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        chain = data.get(kind)
        if isinstance(chain, list) and all(isinstance(m, str) for m in chain):
            return chain
    except FileNotFoundError:
        return None
    except Exception as exc:
        log.warning("Ignoring %s: %s", path, exc)
    return None


def chat_chain() -> List[str]:
    return _config_chain("chat") or list(DEFAULT_CHAT_CHAIN)


def vision_chain() -> List[str]:
    return _config_chain("vision") or list(DEFAULT_VISION_CHAIN)


def resolve_local(avail: Availability, preferred: str = "") -> str:
    """The local chat model to use for 'local' (the configured one first)."""
    usable = avail.local_chat_models()
    if preferred and preferred in usable:
        return preferred
    for name in ("qwen2.5:3b", "llama3.2:latest", "llama3.2:3b", "qwen2.5:7b"):
        if name in usable:
            return name
    return usable[0] if usable else ""


# Better at long, careful answers, but only 20 free requests a day and
# sometimes slow to start: used for big questions only, with a short wait.
STRONG_MODEL = "gemini-flash-latest"
STRONG_WAIT = 12.0
# A cloud model that says nothing for this long gets company: the next model is
# asked as well, and whichever speaks first gives the answer.
HEDGE_AFTER = 3.5


def strongest_first(order: List[str], avail: Availability) -> List[str]:
    """Put the strongest free model in front, when the user is on the default
    model (a model they picked themselves is respected) and it is rested."""
    if (
        not order
        or not order[0].startswith("gemini-")
        or "lite" not in order[0]
        or not avail.gemini_key
        or COOLDOWN.active(STRONG_MODEL)
    ):
        return order
    return [STRONG_MODEL] + [m for m in order if m != STRONG_MODEL]


def wait_for_first(model: str) -> float:
    """How long to wait for a model's first word."""
    if model == STRONG_MODEL:
        return STRONG_WAIT
    return (
        FIRST_TOKEN_TIMEOUT_LOCAL
        if is_local_name(model)
        else FIRST_TOKEN_TIMEOUT_CLOUD
    )


def plan(
    chosen: str,
    chain: List[str],
    avail: Availability,
    *,
    private: bool = False,
    preferred_local: str = "",
) -> List[str]:
    """Models to try, in order: the chosen one, then the available backups.

    A model that failed recently isn't dropped, only moved to the end (a quick
    "limit reached" costs less than no answer). "local" means the best
    installed local model not already in the list. Private mode keeps
    everything on this computer (local models only).
    """
    out: List[str] = []
    later: List[str] = []

    def pick_local() -> str:
        usable = avail.local_chat_models()
        first = resolve_local(avail, preferred_local)
        for m in [first, *usable]:
            if m and m not in out and m not in later:
                return m
        return ""

    def add(m: str, bucket: List[str]) -> None:
        if m == LOCAL:
            m = pick_local()
        if not m or m in out or m in later:
            return
        if private and not is_local_name(m):
            return
        bucket.append(m)

    if chosen:
        add(chosen, out)
    for m in chain:
        if not avail.can_use(m):
            continue
        if m != LOCAL and COOLDOWN.active(m):
            add(m, later)
        else:
            add(m, out)
    if private and not out and not later:
        add(LOCAL, out)
    return out + later


# ── running the chain ────────────────────────────────────────────────────────


@dataclass
class Outcome:
    """Filled in while the answer streams: who answered and what failed."""

    model: str = ""
    failures: List[tuple[str, str]] = field(default_factory=list)


async def _timed(
    it: AsyncIterator[str], first: float, idle: float
) -> AsyncIterator[str]:
    """Yield from *it*, failing if the first token or a later one is too slow."""
    agen = it.__aiter__()
    wait = first
    try:
        while True:
            try:
                token = await asyncio.wait_for(agen.__anext__(), timeout=wait)
            except StopAsyncIteration:
                return
            wait = idle
            yield token
    finally:
        aclose = getattr(agen, "aclose", None)
        if aclose is not None:
            try:
                await aclose()
            except Exception:
                pass


def provider_of(model: str) -> str:
    if is_local_name(model):
        return "local"
    if model.startswith("gemini-"):
        return "gemini"
    if "/" in model and not model.startswith("openrouter/"):
        return "nvidia"
    return model.split("-")[0]


_SHORT = {
    "it took too long to answer": "too slow",
    "it gave an empty answer": "empty answer",
    "its free daily limit was reached": "daily limit reached",
    "its free limit was reached for now": "limit reached",
    "its key was refused": "key refused",
    "that model isn't available to your account": "not available",
    "it couldn't be reached (internet or server off)": "unreachable",
    "its server had an error": "server error",
}
_DOWN_REASONS = (
    "it took too long to answer",
    "it couldn't be reached (internet or server off)",
)


def _note(failed: List[tuple[str, str]], now: str, cut: bool) -> str:
    """One small line shown AFTER the answer (not in the middle of it)."""
    if not failed:
        return ""
    name, reason = failed[-1]
    if cut:
        return f"\n\n_({name} stopped: {reason}. Continued by {now}.)_"
    if len(failed) == 1:
        return f"\n\n_({name} couldn't answer: {reason}. Answered by {now}.)_"
    tried = "; ".join(f"{n}: {_SHORT.get(r, r)}" for n, r in failed)
    return f"\n\n_(Couldn't answer: {tried}. Answered by {now}.)_"


# A brief "overloaded" (5xx) is often gone a moment later: the same model is
# tried once more before moving on (keeps one voice in the answer).
RETRY_DELAY = 0.8
_RETRY_REASONS = ("its server had an error", "it gave an empty answer")


def _safe_cut(text: str) -> int:
    """Index after the last complete line or sentence in *text* (0 if none)."""
    last = 0
    for m in _SENTENCE_END.finditer(text):
        last = m.end()
    return last


def _norm(line: str) -> str:
    return re.sub(r"[\s#*_`>|:-]+", " ", line).strip().lower()


async def _first_to_speak(
    runners: Dict[str, AsyncIterator[str]],
    backup: str,
    open_backup: Callable[[], AsyncIterator[str]],
    after: float,
    limit: float,
) -> tuple[str, AsyncIterator[str], List[tuple[str, BaseException]]]:
    """(the model that spoke first, its words, [(model, why it failed)]).

    *runners* holds the chosen model. An error before the backup has started
    is raised, so the usual retry rules apply to it.
    """
    (chosen, stream), = runners.items()
    streams = {chosen: stream.__aiter__()}

    async def words(name: str) -> str:
        async for token in streams[name]:
            if token.strip():
                return token
        raise EmptyAnswer("empty answer")

    async def drop(name: str) -> None:
        close = getattr(streams[name], "aclose", None)
        if close is not None:
            try:
                await close()
            except Exception:
                pass

    async def rest(name: str, first: str) -> AsyncIterator[str]:
        try:
            yield first
            async for token in streams[name]:
                yield token
        finally:
            await drop(name)

    tasks = {asyncio.ensure_future(words(chosen)): chosen}
    failed: List[tuple[str, BaseException]] = []
    started = time.monotonic()
    try:
        done, _ = await asyncio.wait(tasks, timeout=after)
        if done:
            return chosen, rest(chosen, done.pop().result()), failed
        streams[backup] = open_backup().__aiter__()
        tasks[asyncio.ensure_future(words(backup))] = backup
        while tasks:
            left = limit - (time.monotonic() - started)
            done, _ = await asyncio.wait(tasks, timeout=max(0.1, left), return_when=asyncio.FIRST_COMPLETED)
            if not done:
                break
            for task in done:
                name = tasks.pop(task)
                error = task.exception()
                if error is None:
                    for other in tasks.values():
                        log.info("%s was slow; %s answered first", other, name)
                    return name, rest(name, task.result()), failed
                failed.append((name, error))
        failed += [(name, asyncio.TimeoutError("timed out")) for name in tasks.values()]
        return "", rest("", ""), failed
    finally:
        for task, name in tasks.items():
            if not task.done():
                task.cancel()
                try:
                    await task
                except BaseException:  # noqa: BLE001 - it was told to stop
                    pass
                await drop(name)


async def answer(
    models: List[str],
    messages: List[Any],
    open_stream: Callable[[str, List[Any]], AsyncIterator[str]],
    *,
    outcome: Optional[Outcome] = None,
    first_iter: Optional[AsyncIterator[str]] = None,
    continue_message: Callable[[str], List[Any]] | None = None,
    timeouts: Optional[Callable[[str], float]] = None,
) -> AsyncIterator[str]:
    """Stream an answer from the first model that works, as ONE clean answer.

    - Which model answered (and what failed) goes to *outcome* and the log,
      never into the text.
    - Text is released a full sentence/line at a time, so if a model drops out
      mid-sentence its unfinished sentence is never shown.
    - A model that continues a cut answer gets the text so far; lines it
      repeats and "I'm continuing…" remarks are removed.
    """
    outcome = outcome if outcome is not None else Outcome()
    if len(models) == 1:
        # no backup: stream word by word and show the real error, as before
        model = models[0]
        it = (
            first_iter if first_iter is not None else open_stream(model, list(messages))
        )
        wait = (
            timeouts(model)
            if timeouts
            else wait_for_first(model)
        )
        got = False
        async for token in _timed(it, wait, IDLE_TIMEOUT):
            got = got or bool(token.strip())
            yield token
        if not got:
            raise EmptyAnswer("empty answer")
        outcome.model = model
        return
    shown = ""  # text already sent to the user
    convo = list(messages)
    queue = list(models)
    down: set = set()  # providers that timed out / couldn't be reached
    retried: set = set()
    retry_next: Optional[str] = None
    i = -1
    while queue or retry_next:
        i += 1
        if retry_next:
            model, retry_next = retry_next, None
            await asyncio.sleep(RETRY_DELAY)
        else:
            # models of a provider that is down go to the end of the line
            model = next((m for m in queue if provider_of(m) not in down), queue[0])
            queue.remove(model)
        it = (
            first_iter
            if (i == 0 and first_iter is not None)
            else open_stream(model, convo)
        )
        first_wait = (
            timeouts(model)
            if timeouts
            else wait_for_first(model)
        )
        continuing = bool(shown.strip())
        seen_lines = (
            {_norm(ln) for ln in shown.splitlines() if _norm(ln)}
            if continuing
            else set()
        )
        held = ""  # received from this model, not yet shown
        head_checked = not continuing
        got_any = False

        def release(text: str) -> str:
            """Filter what a continuing model sends before showing it."""
            nonlocal head_checked
            if not continuing:
                return text
            lines = text.split("\n")
            out = []
            for ln in lines:
                if _SELF_NOTE.match(ln):
                    continue
                if not head_checked and ln.strip():
                    if _norm(ln) in seen_lines:
                        continue  # a line it already wrote: skip
                    head_checked = True
                out.append(ln)
            return "\n".join(out)

        try:
            company = next(
                (
                    m
                    for m in queue
                    if not is_local_name(m) and not COOLDOWN.active(m)
                ),
                "",
            )
            if company and not timeouts and not continuing and not is_local_name(model):
                asked = model
                model, it, lost = await _first_to_speak(
                    {asked: it},
                    company,
                    lambda c=company: open_stream(c, convo),
                    HEDGE_AFTER,
                    first_wait,
                )
                for name, why in lost:
                    reason, secs = classify(why)
                    COOLDOWN.put(name, max(secs, 1800) if name == STRONG_MODEL else secs, reason)
                    outcome.failures.append((name, reason))
                    if name in queue:
                        queue.remove(name)
                if not model:
                    continue  # neither spoke: the rest of the line is asked
                if model != asked:
                    queue.remove(model)
                    if all(name != asked for name, _ in lost):
                        # slow just now: let the quick one go first for a while
                        COOLDOWN.put(asked, 300 if asked == STRONG_MODEL else 45, "it was slow")
                        queue.append(asked)
            async for token in _timed(it, first_wait, IDLE_TIMEOUT):
                if not got_any and not token.strip():
                    continue  # wait for real text before deciding it works
                got_any = True
                held += token
                cut = _safe_cut(held)
                if cut:
                    piece, held = release(held[:cut]), held[cut:]
                    if piece:
                        if shown and not shown[-1].isspace() and piece[:1].isalnum():
                            piece = " " + piece
                        shown += piece
                        yield piece
            if not got_any:
                raise EmptyAnswer("empty answer")
            rest = release(held) if held else ""
            if rest:
                if shown and not shown[-1].isspace() and rest[:1].isalnum():
                    rest = " " + rest
                shown += rest
                yield rest
            COOLDOWN.clear(model)
            outcome.model = model
            return
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            reason, secs = classify(exc)
            log.warning("Model %s failed (%s): %s", model, reason, exc)
            # a finished sentence is kept; a half sentence is dropped
            if (
                held
                and re.search(r"[.!?。！？)\]`]\s*$", held)
                and not held.rstrip().endswith("**")
            ):
                piece = release(held)
                if piece:
                    if shown and not shown[-1].isspace() and piece[:1].isalnum():
                        piece = " " + piece
                    shown += piece
                    yield piece
            strong = model == STRONG_MODEL
            if (
                reason in _RETRY_REASONS
                and model not in retried
                and not shown.strip()
                and not strong
            ):
                retried.add(model)  # one more try of the same model
                retry_next = model
                continue
            # the strong model is an extra: rest it longer, and don't take its
            # slowness as a sign that all of Gemini is down
            COOLDOWN.put(model, max(secs, 1800) if strong else secs, reason)
            outcome.failures.append((model, reason))
            if reason in _DOWN_REASONS and not strong:
                down.add(provider_of(model))
            if len(models) == 1:
                raise  # nothing to fall back to: show the real error
            if shown.strip() and continue_message is not None:
                convo = list(messages) + continue_message(shown)
    names = (
        ", ".join(f"{m} ({r})" for m, r in outcome.failures) or "no model is available"
    )
    log.warning("No model could finish the answer: %s", names)
    if shown.strip():
        yield "\n\n_(The connection was interrupted. Ask again to get the rest of the answer.)_"
        return
    raise RuntimeError(
        "Jarvis couldn't reach any AI model just now. Check your internet connection "
        "(and that Ollama is running for offline use), then try again."
    )


async def first_working(
    models: List[str],
    call: Callable[[str], Awaitable[str]],
    *,
    outcome: Optional[Outcome] = None,
) -> str:
    """Non-streaming version (image questions): the first model's answer that
    works; failures are cooled down like in :func:`answer`."""
    outcome = outcome if outcome is not None else Outcome()
    for model in models:
        try:
            text = (await call(model) or "").strip()
            if not text:
                raise EmptyAnswer("empty answer")
            COOLDOWN.clear(model)
            outcome.model = model
            return text
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            reason, secs = classify(exc)
            log.warning("Vision model %s failed (%s): %s", model, reason, exc)
            COOLDOWN.put(model, secs, reason)
            outcome.failures.append((model, reason))
    return ""


_nim_engines: Dict[Any, Any] = {}


def _nim_engine() -> Any:
    """One NVIDIA connection, kept open (a new one costs time every message)."""
    from openjarvis.engine.nim import NIMEngine

    which = (NIMEngine, nim_api_key(), os.environ.get("NIM_HOST", ""))
    if which not in _nim_engines:
        _nim_engines.clear()
        _nim_engines[which] = NIMEngine(timeout=180.0)
    return _nim_engines[which]


async def open_model_stream(
    engine: Any,
    model: str,
    messages: List[Any],
    temperature: float,
    max_tokens: int,
) -> AsyncIterator[str]:
    """Stream *model* by name: cloud API, local Ollama, or NVIDIA."""
    from openjarvis.server.cloud_router import (
        is_cloud_model,
        stream_cloud,
        stream_local,
    )

    if is_cloud_model(model) and (
        model.startswith("gemini-")
        or "/" not in model
        or model.startswith("openrouter/")
    ):
        stream = stream_cloud(model, messages, temperature, max_tokens)
    elif is_local_name(model):
        stream = stream_local(model, messages, temperature, max_tokens)
    else:
        stream = _nim_engine().stream(
            messages, model=model, temperature=temperature, max_tokens=max_tokens
        )
    async for token in stream:
        yield token


def engine_label(model: str) -> str:
    if model.startswith("calculator"):
        return "calculator"
    if is_local_name(model):
        return "ollama"
    if model.startswith("gemini-") or "/" not in model:
        return "cloud"
    return "nim"


def first_working_sync(
    models: List[str],
    call: Callable[[str], str],
    *,
    outcome: Optional[Outcome] = None,
) -> str:
    """:func:`first_working` for code that runs in a worker thread. A brief
    server error gets one quick retry of the same model first."""
    outcome = outcome if outcome is not None else Outcome()
    for model in models:
        for attempt in (1, 2):
            try:
                text = (call(model) or "").strip()
                if not text:
                    raise EmptyAnswer("empty answer")
                COOLDOWN.clear(model)
                outcome.model = model
                return text
            except Exception as exc:
                reason, secs = classify(exc)
                log.warning("Vision model %s failed (%s): %s", model, reason, exc)
                if attempt == 1 and reason in _RETRY_REASONS:
                    time.sleep(RETRY_DELAY)
                    continue
                COOLDOWN.put(model, secs, reason)
                outcome.failures.append((model, reason))
                break
    return ""
