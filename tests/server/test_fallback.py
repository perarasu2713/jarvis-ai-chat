# ruff: noqa: E501
"""Backup chain: every way a model can fail, the next one answers."""

import asyncio

import pytest

from openjarvis.server import fallback as fb


@pytest.fixture(autouse=True)
def _fresh_cooldown():
    fb.COOLDOWN.until.clear()
    fb.COOLDOWN.reason.clear()
    yield
    fb.COOLDOWN.until.clear()
    fb.COOLDOWN.reason.clear()


AVAIL = fb.Availability(
    local_models=["nomic-embed-text:latest", "qwen2.5vl:3b", "qwen2.5:3b", "llama3.2:latest"],
    gemini_key=True,
    nim_models=["nvidia/nemotron-3.5-lightning-30b-a3b", "z-ai/glm-5.3-flash"],
)


def run(agen):
    async def collect():
        return [t async for t in agen]

    return asyncio.run(collect())


def streams(behaviour):
    """open_stream for fake models: behaviour[model] = list of tokens, or an
    exception, or ("hang",), or tokens then an exception."""
    opened = []

    async def gen(model, msgs):
        opened.append((model, msgs))
        for step in behaviour[model]:
            if isinstance(step, BaseException):
                raise step
            if step == "HANG":
                await asyncio.sleep(10)
            yield step

    return gen, opened


def test_plan_order_and_availability():
    order = fb.plan("qwen2.5:7b", fb.DEFAULT_CHAT_CHAIN, AVAIL)
    assert order == [
        "qwen2.5:7b",
        "gemini-flash-lite-latest",
        "nvidia/nemotron-3.5-lightning-30b-a3b",
        "gemini-3.1-flash-lite",
        "gemini-2.5-flash-lite",
        "qwen2.5:3b",
    ]
    no_cloud = fb.Availability(local_models=["llama3.2:latest"], gemini_key=False, nim_models=[])
    assert fb.plan("gemini-flash-lite-latest", fb.DEFAULT_CHAT_CHAIN, no_cloud) == [
        "gemini-flash-lite-latest",
        "llama3.2:latest",
    ]


def test_private_mode_uses_local_models_only():
    assert fb.plan("gemini-flash-lite-latest", fb.DEFAULT_CHAT_CHAIN, AVAIL, private=True) == ["qwen2.5:3b"]
    assert fb.plan("llama3.2:latest", fb.DEFAULT_CHAT_CHAIN, AVAIL, private=True) == ["llama3.2:latest", "qwen2.5:3b"]


def test_cooled_down_backups_go_last():
    fb.COOLDOWN.put("gemini-flash-lite-latest", 100, "its free daily limit was reached")
    order = fb.plan("qwen2.5:3b", fb.DEFAULT_CHAT_CHAIN, AVAIL)
    assert order[-1] == "gemini-flash-lite-latest" and order[1] == "nvidia/nemotron-3.5-lightning-30b-a3b"


def test_local_backup_is_a_different_local_model():
    order = fb.plan("qwen2.5:3b", fb.DEFAULT_CHAT_CHAIN, AVAIL)
    assert order[0] == "qwen2.5:3b" and order[-1] == "llama3.2:latest"
    everything_cool = fb.plan("qwen2.5:3b", ["gemini-flash-lite-latest", "local"], AVAIL)
    assert everything_cool == ["qwen2.5:3b", "gemini-flash-lite-latest", "llama3.2:latest"]


@pytest.mark.parametrize(
    "error,reason",
    [
        (RuntimeError("HTTP 429 Too Many Requests"), "free limit"),
        (RuntimeError("429 RESOURCE_EXHAUSTED: GenerateRequestsPerDay quota"), "daily limit"),
        (RuntimeError("401 Unauthorized"), "key was refused"),
        (RuntimeError("404 model not found"), "isn't available"),
        (ConnectionError("connection refused"), "couldn't be reached"),
        (RuntimeError("Server error '503 Service Unavailable'"), "server had an error"),
        (asyncio.TimeoutError(), "too long"),
        (fb.EmptyAnswer("x"), "empty answer"),
    ],
)
def test_failure_falls_to_next_model(error, reason):
    gen, opened = streams({"a/model": [error], "b-local:1b": ["Hello", " there"]})
    out = fb.Outcome()
    text = "".join(run(fb.answer(["a/model", "b-local:1b"], [], gen, outcome=out)))
    assert text == "Hello there"  # one clean answer: no notes for the user
    assert reason in out.failures[0][1]
    assert out.model == "b-local:1b" and fb.COOLDOWN.active("a/model")


def test_stuck_model_times_out(monkeypatch):
    gen, _ = streams({"a/slow": ["HANG"], "b/fast": ["ok"]})
    text = "".join(run(fb.answer(["a/slow", "b/fast"], [], gen, timeouts=lambda m: 0.2)))
    assert text == "ok"


def test_empty_answer_is_a_failure():
    gen, _ = streams({"a/x": ["  "], "b/y": ["real answer"]})
    text = "".join(run(fb.answer(["a/x", "b/y"], [], gen)))
    assert text == "real answer"


def test_cut_off_answer_is_continued_by_next_model():
    gen, opened = streams({"a/x": ["Part one.", RuntimeError("503 Service Unavailable")], "b/y": [" Part two."]})
    def cont(partial):
        return [("assistant", partial), ("user", fb.CONTINUE_PROMPT)]

    text = "".join(run(fb.answer(["a/x", "b/y"], [("user", "q")], gen, continue_message=cont)))
    assert text == "Part one. Part two."
    assert opened[1][1] == [("user", "q"), ("assistant", "Part one."), ("user", fb.CONTINUE_PROMPT)]


def test_everything_down_gives_clear_error():
    gen, _ = streams({"a/x": [RuntimeError("429")], "b/y": [ConnectionError("connect failed")]})
    with pytest.raises(RuntimeError, match="couldn't reach any AI model.*Ollama is running"):
        run(fb.answer(["a/x", "b/y"], [], gen))


def test_single_model_keeps_original_error():
    gen, _ = streams({"a/x": [ValueError("GEMINI_API_KEY not set")]})
    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        run(fb.answer(["a/x"], [], gen))


def test_first_iter_is_used_for_chosen_model():
    async def first():
        yield "from route"

    gen, opened = streams({"b/y": ["no"]})
    assert run(fb.answer(["a/x", "b/y"], [], gen, first_iter=first())) == ["from route"]
    assert opened == []


def test_vision_first_working():
    calls = []

    async def call(model):
        calls.append(model)
        if model == "gemini-flash-latest":
            raise RuntimeError("429 quota")
        return "a red square"

    out = fb.Outcome()
    got = asyncio.run(fb.first_working(["gemini-flash-latest", "qwen2.5vl:3b"], call, outcome=out))
    assert got == "a red square" and out.model == "qwen2.5vl:3b" and calls == ["gemini-flash-latest", "qwen2.5vl:3b"]


def test_config_file_overrides_chain(tmp_path, monkeypatch):
    import openjarvis.core.config as cfg

    (tmp_path / "fallbacks.json").write_text('{"chat": ["gemini-flash-lite-latest", "local"]}')
    monkeypatch.setattr(cfg, "get_config_dir", lambda: tmp_path)
    assert fb.chat_chain() == ["gemini-flash-lite-latest", "local"]
    assert fb.vision_chain() == fb.DEFAULT_VISION_CHAIN


def test_names():
    assert fb.is_local_name("qwen2.5:3b") and fb.is_local_name("llama3.2")
    assert not fb.is_local_name("gemini-flash-latest") and not fb.is_local_name("z-ai/glm-5.3-flash")
    assert fb.engine_label("z-ai/glm-5.3-flash") == "nim" and fb.engine_label("gemini-x") == "cloud"


def test_provider_that_hangs_goes_to_end_of_line():
    gen, opened = streams({"nvidia/a": ["HANG"], "nvidia/b": ["HANG"], "gemini-x": ["from gemini"]})
    text = "".join(run(fb.answer(["nvidia/a", "nvidia/b", "gemini-x"], [], gen, timeouts=lambda m: 0.2)))
    assert text.startswith("from gemini") and [m for m, _ in opened] == ["nvidia/a", "gemini-x"]


def test_failures_are_recorded_not_shown():
    gen, _ = streams({"a/x": [RuntimeError("429 per day quota")], "gemini-y": [RuntimeError("503")], "q:1b": ["ok"]})
    out = fb.Outcome()
    text = "".join(run(fb.answer(["a/x", "gemini-y", "q:1b"], [], gen, outcome=out)))
    assert text == "ok" and out.model == "q:1b"
    assert [m for m, _ in out.failures] == ["a/x", "gemini-y"]


def test_continuation_drops_repeats_self_notes_and_half_sentences(monkeypatch):
    """From the log: "Promotes **## 3. Inheritance…" (section repeated) and
    "(… continued from the cut-off point.)"."""
    monkeypatch.setattr(fb, "RETRY_DELAY", 0.01)
    gen, _ = streams({
        "a/x": ["## 3. Inheritance\n", "Inheritance reuses code.\n", "Why it matters:\n", "Promotes **", RuntimeError("503")],
        "b/y": ["## 3. Inheritance\n", "Inheritance reuses code.\n", "Why it matters:\n",
                "- **Code reuse**: write once.\n", "(nvidia continued the answer from the cut-off point.)\n"],
    })
    text = "".join(run(fb.answer(["a/x", "b/y"], [], gen, continue_message=lambda p: [])))
    assert text == "## 3. Inheritance\nInheritance reuses code.\nWhy it matters:\n- **Code reuse**: write once.\n"
    assert "Promotes **" not in text and "cut-off" not in text


def test_agent_failure_is_answered_by_the_chain(monkeypatch):
    import json

    from openjarvis.server import routes
    from openjarvis.server.models import ChatCompletionRequest

    async def avail():
        return fb.Availability(local_models=["qwen2.5:3b"], gemini_key=True, nim_models=[])

    async def fake_stream(engine, model, msgs, t, m):
        if model == "qwen2.5:7b":
            raise RuntimeError("HTTP 500 engine error")
        yield f"answer from {model}"

    monkeypatch.setattr(fb, "availability", avail)
    monkeypatch.setattr(fb, "open_model_stream", fake_stream)
    req = ChatCompletionRequest(model="qwen2.5:7b", messages=[{"role": "user", "content": "search the news"}], stream=True)

    async def go():
        return [x async for x in routes._agent_backup_answer(object(), "qwen2.5:7b", req, None, RuntimeError("tool loop crashed"), "id1")]

    lines = asyncio.run(go())
    text = "".join(
        (json.loads(x[6:])["choices"][0]["delta"].get("content") or "")
        for x in lines
        if x.startswith("data: {")
    )
    assert text == "answer from gemini-flash-lite-latest"
    final = json.loads(lines[-2][6:])
    assert final["telemetry"]["model"] == "gemini-flash-lite-latest"


def test_nvidia_hosted_asks_for_direct_answer_and_retries_without(monkeypatch):
    import json

    import httpx

    from openjarvis.core.types import Message, Role
    from openjarvis.engine import nim

    sent = []

    def handler(request):
        body = json.loads(request.content)
        sent.append(body)
        if "chat_template_kwargs" in body and body["model"] == "old/model":
            return httpx.Response(400, json={"error": "Extra inputs are not permitted"})
        data = 'data: {"choices":[{"delta":{"content":"hi"}}]}\n\ndata: [DONE]\n\n'
        return httpx.Response(200, content=data.encode())

    real = httpx.AsyncClient

    def client(*a, **kw):
        kw["transport"] = httpx.MockTransport(handler)
        return real(*a, **kw)

    monkeypatch.setattr(nim.httpx, "AsyncClient", client)
    monkeypatch.setenv("NIM_API_KEY", "nvapi-x")
    eng = nim.NIMEngine()

    async def go(model):
        return [t async for t in eng.stream([Message(role=Role.USER, content="q")], model=model)]

    assert asyncio.run(go("nvidia/nemotron-3.5-lightning-30b-a3b")) == ["hi"]
    assert sent[-1]["chat_template_kwargs"] == {"enable_thinking": False}
    sent.clear()
    assert asyncio.run(go("old/model")) == ["hi"]
    assert "chat_template_kwargs" in sent[0] and "chat_template_kwargs" not in sent[1]


def test_brief_server_error_retries_same_model_once(monkeypatch):
    monkeypatch.setattr(fb, "RETRY_DELAY", 0.01)
    calls = {"n": 0}

    async def gen(model, msgs):
        calls["n"] += 1
        if model == "gemini-x" and calls["n"] == 1:
            raise RuntimeError("Gemini gemini-x returned 503: The model is overloaded")
        yield f"hi from {model}"

    text = "".join(run(fb.answer(["gemini-x", "nvidia/y"], [], gen)))
    assert text == "hi from gemini-x"  # retried, no backup and no note
    assert not fb.COOLDOWN.active("gemini-x")


def test_cut_answer_joins_cleanly(monkeypatch):
    monkeypatch.setattr(fb, "RETRY_DELAY", 0.01)
    gen, _ = streams({"a/x": ["Of course.", RuntimeError("503")], "b/y": ["I am right here."]})
    text = "".join(run(fb.answer(["a/x", "b/y"], [("user", "q")], gen, continue_message=lambda p: [])))
    assert text == "Of course. I am right here."
