# ruff: noqa: E501
"""The free-model chain: quota cooldowns, automatic fallback, 24/7 local backup."""

from __future__ import annotations

import io
import json
import urllib.error

import pytest

from openjarvis.core.config import DesktopConfig
from openjarvis.desktop.brain import (
    Brain,
    CloudChatEngine,
    CloudError,
    cooldown_for,
    discover_openrouter_free,
)

GEMINI_DAILY = '{"error": {"code": 429, "message": "You exceeded your current quota, please check your plan and billing details.", "details": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}}'
GEMINI_MINUTE = '{"error": {"code": 429, "message": "You exceeded your current quota.", "details": [{"quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"}, {"retryDelay": "21s"}]}}'


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def ok(text="hi"):
    return _Resp(json.dumps({"choices": [{"message": {"content": text}}]}).encode())


def http_error(code, body):
    return urllib.error.HTTPError(
        "https://x", code, "err", {}, io.BytesIO(body.encode())
    )


class Net:
    """Fake internet: answers per (provider host, model)."""

    def __init__(self, rules):
        self.rules = rules
        self.calls = []

    def __call__(self, req, timeout):
        body = json.loads(req.data)
        host = req.full_url.split("/")[2]
        self.calls.append((host, body["model"]))
        rule = self.rules.get((host, body["model"])) or self.rules.get(host) or ok()
        if isinstance(rule, Exception):
            raise rule
        return rule() if callable(rule) else rule


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


ALL_KEYS = {
    "GROQ_API_KEY": "g",
    "CEREBRAS_API_KEY": "c",
    "GEMINI_API_KEY": "m",
    "GITHUB_MODELS_TOKEN": "h",
    "OPENROUTER_API_KEY": "o",
}


def make(rules, keys=ALL_KEYS, clock=None, cfg=None):
    net = Net(rules)
    brain = Brain(
        cfg or DesktopConfig(),
        local_json=lambda p: "LOCAL",
        local_text=lambda p: "LOCAL",
        env=dict(keys),
        opener=net,
        clock=clock or Clock(),
        discover=lambda name, key: (
            ["meta-llama/llama-3.3-70b-instruct:free"] if name == "openrouter" else []
        ),
    )
    return brain, net


def test_chain_order_and_description():
    brain, _ = make({})
    names = list(dict.fromkeys(m.name for m in brain.cloud))
    assert names == ["groq", "gemini", "github", "cerebras", "openrouter"]
    assert [m.model for m in brain.cloud if m.name == "gemini"][:2] == [
        "gemini-flash-latest",
        "gemini-flash-lite-latest",
    ]
    assert (
        brain.description.endswith("→ local")
        and "gemini (2 models)" in brain.description
    )
    assert (
        "github" not in Brain(DesktopConfig(), env={"GEMINI_API_KEY": "m"}).description
    )


def test_gemini_daily_quota_moves_to_the_next_gemini_model_then_rests():
    clock = Clock()
    rules = {
        ("generativelanguage.googleapis.com", "gemini-flash-latest"): lambda: (
            _ for _ in ()
        ).throw(http_error(429, GEMINI_DAILY))
    }
    brain, net = make(rules, keys={"GEMINI_API_KEY": "m"}, clock=clock)
    assert brain.write("hello") == "hi"
    assert net.calls == [
        ("generativelanguage.googleapis.com", "gemini-flash-latest"),
        ("generativelanguage.googleapis.com", "gemini-flash-lite-latest"),
    ]
    assert brain.last_used == "gemini"
    assert any("used up its free quota" in n for n in brain.notices)
    net.calls.clear()
    brain.write("again")  # the exhausted model is skipped: no wasted request
    assert net.calls == [
        ("generativelanguage.googleapis.com", "gemini-flash-lite-latest")
    ]
    clock.t += 46 * 60  # rest is over: it is tried again
    net.calls.clear()
    brain.write("later")
    assert net.calls[0][1] == "gemini-flash-latest"


def test_per_minute_limit_rests_only_a_minute():
    assert cooldown_for(CloudError("gemini HTTP 429 " + GEMINI_MINUTE, 429)) == 65
    assert cooldown_for(CloudError("gemini HTTP 429 " + GEMINI_DAILY, 429)) == 45 * 60
    assert (
        cooldown_for(
            CloudError(
                "groq HTTP 429 Rate limit reached ... Please try again in 7.5s", 429
            )
        )
        == 65
    )
    assert cooldown_for(CloudError("x HTTP 401 invalid api key", 401)) == float("inf")
    assert cooldown_for(CloudError("x HTTP 404 model not found", 404)) == float("inf")
    assert cooldown_for(CloudError("x unreachable: timed out")) == 30


def test_whole_provider_down_falls_to_the_next_provider():
    rules = {
        "api.groq.com": urllib.error.URLError("no route"),
        "generativelanguage.googleapis.com": lambda: (_ for _ in ()).throw(
            http_error(503, "busy")
        ),
    }
    brain, net = make(rules)
    out = brain.think_json("s", "u")
    assert out == "hi" and brain.last_used == "github"
    hosts = [h for h, _ in net.calls]
    assert hosts == [
        "api.groq.com",
        "api.groq.com",
        "api.groq.com",
        "generativelanguage.googleapis.com",
        "generativelanguage.googleapis.com",
        "models.github.ai",
    ]


def test_everything_resting_uses_local_for_chat_and_tells_the_agent_when():
    rules = {
        h: lambda: (_ for _ in ()).throw(http_error(429, GEMINI_DAILY))
        for h in [
            "api.groq.com",
            "api.cerebras.ai",
            "generativelanguage.googleapis.com",
            "models.github.ai",
            "openrouter.ai",
        ]
    }
    brain, _ = make(rules)
    assert brain.think_json("s", "u") == "LOCAL" and brain.last_used == "local"
    with pytest.raises(CloudError) as err:
        brain.think_json("s", "u", local=False)
    assert "resting" in str(err.value) and err.value.status == 429


def test_bad_key_is_switched_off_with_a_notice():
    brain2, _ = make(
        {
            "models.github.ai": lambda: (_ for _ in ()).throw(
                http_error(401, "Bad credentials")
            )
        },
        keys={"GITHUB_MODELS_TOKEN": "h", "GEMINI_API_KEY": "m"},
        cfg=_cfg(brain_order="github, gemini"),
    )
    assert brain2.write("x") == "hi"
    assert any("switched off" in n for n in brain2.notices)
    assert all(
        s["state"] == "off" for s in brain2.status() if s["model"].startswith("github")
    )


def _cfg(**kw):
    c = DesktopConfig()
    for k, v in kw.items():
        setattr(c, k, v)
    return c


def test_json_mode_dropped_for_models_that_reject_it():
    def reject_json(req, timeout):
        body = json.loads(req.data)
        if "response_format" in body:
            raise http_error(400, "response_format not supported")
        return ok('{"intent": "chat"}')

    brain = Brain(
        _cfg(brain_order="openrouter"),
        env={"OPENROUTER_API_KEY": "o"},
        opener=reject_json,
        discover=lambda name, key: ["qwen/qwen3:free"],
    )
    assert brain.think_json("s", "u", local=False) == '{"intent": "chat"}'
    assert brain.cloud[0].json_ok is False


def test_github_headers_and_openrouter_discovery():
    seen = {}

    def opener(req, timeout):
        seen[req.full_url.split("/")[2]] = dict(req.header_items())
        return ok()

    brain = Brain(
        _cfg(brain_order="github"), env={"GITHUB_MODELS_TOKEN": "h"}, opener=opener
    )
    brain.write("x")
    headers = {k.lower(): v for k, v in seen["models.github.ai"].items()}
    assert (
        headers["x-github-api-version"] == "2022-11-28"
        and headers["authorization"] == "Bearer h"
    )
    models = discover_openrouter_free(
        fetch=lambda url: {
            "data": [
                {"id": "x/vision-model:free"},
                {"id": "meta-llama/llama-3.3-70b-instruct:free"},
                {"id": "paid/model"},
                {"id": "qwen/qwen3-32b:free"},
            ]
        }
    )
    assert models == ["meta-llama/llama-3.3-70b-instruct:free", "qwen/qwen3-32b:free"]
    assert (
        discover_openrouter_free(
            fetch=lambda url: (_ for _ in ()).throw(OSError("offline"))
        )
        == []
    )


def test_streaming_chat_falls_through_the_chain():
    sse = b'data: {"choices":[{"delta":{"content":"Hello"}}]}\n\ndata: [DONE]\n'
    rules = {
        "api.groq.com": lambda: (_ for _ in ()).throw(
            http_error(429, "Rate limit reached, try again in 2s")
        ),
        "api.cerebras.ai": lambda: _Resp(sse),
    }
    brain, net = make(rules, keys={"GROQ_API_KEY": "g", "CEREBRAS_API_KEY": "c"})

    class Local:
        async def stream(self, messages, model, **kw):
            yield "local"

    import asyncio

    async def collect():
        return [
            t
            async for t in CloudChatEngine(brain, Local(), "qwen").stream(
                [{"role": "user", "content": "hi"}]
            )
        ]

    got = asyncio.run(collect())
    why = (
        f"models={[m.label for m in brain.cloud]} calls={net.calls} "
        f"errors={brain.errors} status={brain.status()}"
    )
    assert got == ["Hello"] and brain.last_used == "cerebras", why


def test_local_mode_has_no_cloud():
    assert Brain(_cfg(brain="local"), env=dict(ALL_KEYS)).cloud == []


def test_brain_check_command(tmp_path, monkeypatch):
    from unittest.mock import patch

    from click.testing import CliRunner

    from openjarvis.cli.assistant_cmd import brain_check
    from openjarvis.core.config import JarvisConfig

    sse_ok = ok("OK")

    def opener(req, timeout):
        if "groq" in req.full_url:
            raise http_error(401, "invalid api key")
        return _Resp(sse_ok.getvalue())

    monkeypatch.setenv("GROQ_API_KEY", "g")
    monkeypatch.setenv("GEMINI_API_KEY", "m")
    monkeypatch.setattr("urllib.request.urlopen", opener)
    with patch("openjarvis.core.config.load_config", return_value=JarvisConfig()):
        result = CliRunner().invoke(brain_check, [])
    out = result.output
    assert "groq" in out and "gemini" in out and "✗" in out and "✓" in out, out
    assert "models answered" in out
    assert "g\n" not in out  # key values are never printed


def test_strange_replies_become_clear_one_line_errors():
    import gzip as _gzip

    class Headers(dict):
        def get(self, k, d=None):
            return super().get(k, d)

    class Raw(_Resp):
        def __init__(self, data, headers):
            super().__init__(data)
            self.headers = Headers(headers)

    def empty(req, timeout):
        return Raw(b"", {"Content-Type": "text/html"})

    def plain(req, timeout):
        return Raw(b"OK", {"Content-Type": "text/plain; charset=utf-8"})

    gh = Brain(
        _cfg(brain_order="github"), env={"GITHUB_MODELS_TOKEN": "h"}, opener=plain
    )
    # A plain-text "OK" is a gateway message, not an answer: it once filled whole projects with "OK".
    with pytest.raises(CloudError, match="non-JSON|non-answer"):
        gh.cloud[0].chat([{"role": "user", "content": "write main.py"}])
    with pytest.raises(CloudError, match="non-answer"):
        list(gh.cloud[0].stream_lines([{"role": "user", "content": "hi"}]))

    brain = Brain(
        _cfg(brain_order="github"), env={"GITHUB_MODELS_TOKEN": "h"}, opener=empty
    )
    model = brain.cloud[0]
    with pytest.raises(CloudError) as err:
        model.chat([{"role": "user", "content": "hi"}])
    assert "non-JSON reply (text/html): empty" in str(err.value)
    assert cooldown_for(err.value) == 600
    zipped = _gzip.compress(
        json.dumps({"choices": [{"message": {"content": "OK"}}]}).encode()
    )
    brain = Brain(
        _cfg(brain_order="github"),
        env={"GITHUB_MODELS_TOKEN": "h"},
        opener=lambda r, timeout: Raw(zipped, {"Content-Encoding": "gzip"}),
    )
    assert brain.cloud[0].chat([{"role": "user", "content": "hi"}]) == "OK"


def test_http_errors_are_one_line_but_quota_type_is_kept():
    def daily(req, timeout):
        raise http_error(429, "[" + GEMINI_DAILY + "]")

    brain = Brain(_cfg(brain_order="gemini"), env={"GEMINI_API_KEY": "m"}, opener=daily)
    with pytest.raises(CloudError) as err:
        brain.cloud[0].chat([{"role": "user", "content": "hi"}])
    assert (
        str(err.value)
        == "gemini HTTP 429: You exceeded your current quota, please check your plan and billing details."
    )
    assert cooldown_for(err.value) == 45 * 60  # decided from the full reply


def test_cut_off_error_still_gives_a_short_reason():
    from openjarvis.desktop.brain import _short_reason

    cut = '[{ "error": { "code": 429, "message": "You exceeded your current quota, please check your plan and billing details. For more inform'
    assert _short_reason(cut).startswith("You exceeded your current quota")


def test_github_catalog_discovery_picks_free_chat_models():
    from openjarvis.desktop.brain import discover_github_models

    catalog = [
        {
            "id": "openai/gpt-4.1",
            "rate_limit_tier": "high",
            "supported_output_modalities": ["text"],
        },
        {
            "id": "openai/gpt-4o-mini",
            "rate_limit_tier": "low",
            "supported_output_modalities": ["text"],
        },
        {
            "id": "meta/Llama-3.3-70B-Instruct",
            "rate_limit_tier": "low",
            "supported_output_modalities": ["text"],
        },
        {
            "id": "openai/text-embedding-3-small",
            "rate_limit_tier": "embeddings",
            "supported_output_modalities": ["embeddings"],
        },
        {
            "id": "openai/o3-mini",
            "rate_limit_tier": "custom",
            "supported_output_modalities": ["text"],
        },
        {
            "id": "deepseek/DeepSeek-R1",
            "rate_limit_tier": "high",
            "supported_output_modalities": ["text"],
        },
        {
            "id": "microsoft/Phi-4-multimodal-instruct",
            "rate_limit_tier": "low",
            "supported_output_modalities": ["text"],
        },
    ]
    seen = {}

    def fetch(url, headers):
        seen["url"], seen["auth"] = url, headers["Authorization"]
        return catalog

    found = discover_github_models("tok", fetch=fetch)
    assert found == [
        "openai/gpt-4o-mini",
        "meta/Llama-3.3-70B-Instruct",
        "microsoft/Phi-4-multimodal-instruct",
        "openai/gpt-4.1",
    ]
    assert seen == {
        "url": "https://models.github.ai/catalog/models",
        "auth": "Bearer tok",
    }
    assert (
        discover_github_models(
            "tok", fetch=lambda u, h: (_ for _ in ()).throw(OSError("offline"))
        )
        == []
    )


def test_openrouter_discovery_skips_odd_models():
    data = {
        "data": [
            {
                "id": "scaledown/toolcall:free",
                "architecture": {
                    "input_modalities": ["text"],
                    "output_modalities": ["text"],
                },
                "context_length": 32000,
            },
            {"id": "~recursive/flint-latest:free", "context_length": 32000},
            {
                "id": "meta/muse-ember-1.1:free",
                "architecture": {
                    "input_modalities": ["text"],
                    "output_modalities": ["text"],
                },
                "context_length": 4000,
            },
            {
                "id": "openai/gpt-oss-120b:free",
                "architecture": {
                    "input_modalities": ["text"],
                    "output_modalities": ["text"],
                },
                "context_length": 131000,
            },
            {
                "id": "x/painter:free",
                "architecture": {
                    "input_modalities": ["text"],
                    "output_modalities": ["image"],
                },
                "context_length": 32000,
            },
            {
                "id": "qwen/qwen3-235b-a22b:free",
                "architecture": {
                    "input_modalities": ["text"],
                    "output_modalities": ["text"],
                },
                "context_length": 40000,
            },
        ]
    }
    assert discover_openrouter_free(fetch=lambda url: data) == [
        "openai/gpt-oss-120b:free",
        "qwen/qwen3-235b-a22b:free",
    ]


def test_mistral_provider_and_empty_reply_rest():
    brain = Brain(
        _cfg(brain_order="mistral"),
        env={"MISTRAL_API_KEY": "k"},
        opener=lambda r, timeout: ok(),
    )
    assert brain.cloud[0].url == "https://api.mistral.ai/v1/chat/completions"
    assert brain.cloud[0].model == "mistral-small-latest"
    assert cooldown_for(CloudError("openrouter returned an empty reply")) == 600


def test_groq_uses_its_current_model_list():
    from openjarvis.desktop.brain import DISCOVERY_NOTES, discover_openai_models

    data = {
        "data": [
            {"id": "whisper-large-v3"},
            {"id": "llama-3.3-70b-versatile", "active": False},
            {"id": "openai/gpt-oss-120b"},
            {"id": "meta-llama/llama-guard-4-12b"},
            {"id": "qwen/qwen3-32b"},
            {"id": "groq/compound"},
            {"id": "meta-llama/llama-4-scout-17b-16e-instruct"},
        ]
    }
    found = discover_openai_models(
        "groq", "https://api.groq.com/openai/v1/models", "k", fetch=lambda u, h: data
    )
    assert found == [
        "openai/gpt-oss-120b",
        "meta-llama/llama-4-scout-17b-16e-instruct",
        "qwen/qwen3-32b",
    ]
    assert "3 current chat models" in DISCOVERY_NOTES["groq"]


def test_github_catalog_tolerates_other_shapes_and_explains():
    from openjarvis.desktop.brain import DISCOVERY_NOTES, discover_github_models

    wrapped = {
        "models": [
            {
                "name": "openai/gpt-4.1-nano",
                "rateLimitTier": "Low",
                "outputModalities": ["Text"],
            },
            {"id": "openai/gpt-4.1"},
        ]
    }
    assert discover_github_models("t", fetch=lambda u, h: wrapped) == [
        "openai/gpt-4.1-nano",
        "openai/gpt-4.1",
    ]
    assert "2 free chat models" in DISCOVERY_NOTES["github"]
    discover_github_models(
        "t", fetch=lambda u, h: (_ for _ in ()).throw(OSError("HTTP 404"))
    )
    assert "not reachable" in DISCOVERY_NOTES["github"]


def test_payment_required_switches_the_model_off():
    assert cooldown_for(
        CloudError("mistral HTTP 402: You need a subscription to access this API.", 402)
    ) == float("inf")


def test_search_web_uses_gemini_google_grounding_and_falls_back():
    reply = {
        "candidates": [{
            "content": {"parts": [{"text": "India beat Australia by 5 wickets on Saturday in Perth."}]},
            "groundingMetadata": {"groundingChunks": [
                {"web": {"uri": "https://example.com/match", "title": "example.com"}}]},
        }]
    }
    seen = []

    def net(req, timeout):
        seen.append((req.full_url.split("/models/")[1], req.get_header("X-goog-api-key"),
                     json.loads(req.data)["tools"]))
        if "flash-latest" in req.full_url and "lite" not in req.full_url:
            raise http_error(429, '{"error":{"message":"quota"}}')
        return _Resp(json.dumps(reply).encode())

    brain = Brain(DesktopConfig(), env={"GEMINI_API_KEY": "m"}, opener=net, clock=Clock(),
                  discover=lambda n, k: [])
    out = brain.search_web("latest india cricket news")
    assert out.startswith("India beat Australia") and "Sources: example.com - https://example.com/match" in out
    assert [s[0] for s in seen] == ["gemini-flash-latest:generateContent", "gemini-flash-lite-latest:generateContent"]
    assert seen[0][1] == "m" and seen[0][2] == [{"google_search": {}}]
    assert brain.search_error == ""


def test_search_web_without_gemini_key_is_empty():
    brain, net = make({}, keys={"GROQ_API_KEY": "g"})
    assert brain.searchers == [] and brain.search_web("news") == "" and net.calls == []
    assert brain.search_error == "no Gemini key"
