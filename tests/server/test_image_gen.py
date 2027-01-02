"""Picture making: recognising requests, planning, engine fallback, checking, privacy."""

import asyncio
import base64
import io

import pytest

from openjarvis.server import image_gen as ig


def _jpeg(color=(200, 40, 40)) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (32, 32), color).save(buf, "JPEG")
    return buf.getvalue()


@pytest.mark.parametrize("q", [
    "generate an image of a cat wearing sunglasses", "draw a dragon flying over Chennai",
    "create a logo for my startup called Wyntrix", "can you make me a picture of a sunset at the beach",
    "I want a wallpaper of a mountain lake", "image of a red car", "make 3 images of a futuristic city",
    "give me a poster for a tech fest", "Jarvis, draw me a cute puppy", "design an icon for a music app",
    "ஒரு பூனையின் படம் வரைந்து காட்டு", "एक बिल्ली की तस्वीर बनाओ",
])
def test_picture_requests_are_recognised(q):
    assert ig.wants_picture(q)


@pytest.mark.parametrize("q", [
    "what is in this image?", "how to make a logo in figma", "explain the picture",
    "write python code to generate an image", "describe the attached photo", "what is polymorphism",
    "make a list of 5 fruits", "give me a summary of the folder", "which app is best to create posters?",
    "create a table of marks", "explain what is Dynamic programming",
])
def test_other_messages_are_not_picture_requests(q):
    assert not ig.wants_picture(q)


def test_changes_count_only_right_after_a_picture():
    for q in ["make it blue", "add a hat", "again", "now at night", "but with a dog"]:
        assert ig.wants_picture(q, after_picture=True) and not ig.wants_picture(q)
    assert not ig.wants_picture("what is java", after_picture=True)


def test_rules_plan_keeps_the_request():
    p = ig.plan_by_rules("create a logo for my startup called Wyntrix")
    assert "logo for my startup called Wyntrix" in p.prompt
    assert ig.plan_by_rules("make 3 images of a futuristic city").count == 3
    assert ig.plan_by_rules("a phone wallpaper of a lake please").shape == "portrait"
    assert ig.plan_by_rules("make it blue", "a red car").prompt.startswith("a red car. Change: make it blue")


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))
    monkeypatch.setattr(ig, "_cooldown", {})
    monkeypatch.setattr(ig, "_cf_creds", lambda: ("", ""))
    monkeypatch.delenv("JARVIS_IMAGE_ENGINES", raising=False)
    return tmp_path


def _run(coro):
    return asyncio.get_event_loop().run_until_complete(coro) if False else asyncio.run(coro)


def test_whole_job_with_planner_engine_fallback_and_check(home, monkeypatch):
    monkeypatch.setenv("JARVIS_IMAGE_ENGINES", "nim-dev,nim-schnell")
    calls = []

    async def planner(client, system, parts, model=ig.PLANNER_MODEL):
        if system is ig.CHECK_RULES:
            calls.append("check")
            return {"score": 9, "missing": ""}
        calls.append("plan:" + parts[0]["text"])
        return {"image": True, "refuse": "", "prompt": "A photorealistic cat wearing round sunglasses", "shape": "landscape", "count": 2, "title": "Cool cat"}

    async def nim(client, model, prompt, shape, seed):
        calls.append(model)
        if model == "flux.1-dev":
            raise RuntimeError("busy")
        return ig.Drawn(_jpeg(), "NVIDIA FLUX.1-schnell", seed)

    monkeypatch.setattr(ig, "_gemini_json", planner)
    monkeypatch.setattr(ig, "_draw_nim", nim)
    monkeypatch.setattr(ig, "_gemini_key", lambda: "AQ.fake")
    r = _run(ig.make_pictures("draw two cats with sunglasses, wide"))
    assert r.status == "ok" and len(r.pictures) == 2 and r.title == "Cool cat" and r.shape == "landscape"
    assert r.engine == "NVIDIA FLUX.1-schnell" and calls.count("check") == 2
    pid = r.pictures[0]["id"]
    assert ig.picture_path(pid).read_bytes()[:3] == b"\xff\xd8\xff"
    assert ig.load_meta(pid)["prompt"].startswith("A photorealistic cat")
    # a change uses the previous picture's prompt
    checks = calls.count("check")
    _run(ig.make_pictures("make it blue", previous_id=pid))
    assert calls.count("check") == checks  # nothing to count or spell: shown at once
    assert any("PREVIOUS PICTURE PROMPT: A photorealistic cat" in c for c in calls)


def test_poor_match_is_redrawn_once_and_the_better_kept(home, monkeypatch):
    scores = iter([(3, "the hat is missing"), (8, "")])
    drawn = []

    async def plan(request, previous="", client=None):
        return ig.Plan(prompt="a dog in a red hat", title="Dog")

    async def draw(prompt, shape="square", seed=0, client=None, skip=()):
        drawn.append(prompt)
        return ig.Drawn(_jpeg((0, 0, 255) if len(drawn) == 2 else (255, 0, 0)), "X", seed)

    async def check(client, request, prompt, data):
        return next(scores)

    monkeypatch.setattr(ig, "plan_picture", plan)
    monkeypatch.setattr(ig, "draw", draw)
    monkeypatch.setattr(ig, "check", check)
    r = _run(ig.make_pictures("draw exactly a dog in a red hat"))
    assert len(drawn) == 2 and "IMPORTANT, must be clearly visible: the hat is missing" in drawn[1]
    assert r.pictures[0]["score"] == 8


def test_not_a_picture_and_refusals(home, monkeypatch):
    async def no(request, previous="", client=None):
        return ig.Plan(image=False)

    monkeypatch.setattr(ig, "plan_picture", no)
    assert _run(ig.make_pictures("how do I make a logo")).status == "not_image"

    async def refuse(request, previous="", client=None):
        return ig.Plan(refuse="I can't make that picture.")

    monkeypatch.setattr(ig, "plan_picture", refuse)
    r = _run(ig.make_pictures("x"))
    assert r.status == "refused" and r.message == "I can't make that picture."


def test_engine_safety_filter_is_a_refusal(home, monkeypatch):
    async def plan(request, previous="", client=None):
        return ig.Plan(prompt="p")

    async def draw(*a, **k):
        raise ig.Filtered("NVIDIA's safety filter blocked this picture")

    monkeypatch.setattr(ig, "plan_picture", plan)
    monkeypatch.setattr(ig, "draw", draw)
    assert _run(ig.make_pictures("x")).status == "refused"


def test_all_engines_failing_reports_failure(home, monkeypatch):
    monkeypatch.setenv("JARVIS_IMAGE_ENGINES", "nim-dev,pollinations")

    async def plan(request, previous="", client=None):
        return ig.Plan(prompt="p")

    async def bad(*a, **k):
        raise RuntimeError("down")

    monkeypatch.setattr(ig, "plan_picture", plan)
    monkeypatch.setattr(ig, "_draw_nim", bad)
    monkeypatch.setattr(ig, "_draw_pollinations", bad)
    r = _run(ig.make_pictures("x"))
    assert r.status == "failed" and "down" in r.message


def test_planner_falls_back_to_rules(home, monkeypatch):
    async def bad(*a, **k):
        raise RuntimeError("no key")

    monkeypatch.setattr(ig, "_gemini_json", bad)
    monkeypatch.setattr(ig, "_nim_json", bad)
    p = _run(ig.plan_picture("draw a red car"))
    assert p.planned_by == "rules" and "red car" in p.prompt


def test_gemini_images_only_when_switched_on(monkeypatch):
    monkeypatch.delenv("JARVIS_IMAGE_ENGINES", raising=False)
    monkeypatch.delenv("JARVIS_IMAGE_GEMINI", raising=False)
    assert "gemini" not in ig.engines()
    monkeypatch.setenv("JARVIS_IMAGE_GEMINI", "1")
    assert ig.engines()[0] == "gemini"


def test_pictures_are_private_to_their_owner(home):
    from openjarvis.server.accounts import current_user

    class U:
        def __init__(self, i):
            self.id = i

    tok = current_user.set(U(1))
    pid = ig.save(_jpeg(), {"prompt": "secret"})
    assert ig.picture_path(pid) is not None
    current_user.reset(tok)
    tok = current_user.set(U(2))
    assert ig.picture_path(pid) is None and ig.load_meta(pid) is None
    current_user.reset(tok)
    assert ig.picture_path("../../etc/passwd") is None


def test_http_endpoints(home, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from openjarvis.server.image_router import router

    async def make(request, previous_id="", check_quality=True):
        pid = ig.save(_jpeg(), {"prompt": "p"})
        return ig.Result("ok", title="Cat", pictures=[{"id": pid, "url": f"/v1/images/{pid}", "width": 1024, "height": 1024, "engine": "X", "score": 9}])

    monkeypatch.setattr(ig, "make_pictures", make)
    app = FastAPI()
    app.include_router(router)
    c = TestClient(app)
    assert c.get("/v1/images/wants", params={"q": "draw a cat"}).json() == {"picture": True}
    assert c.get("/v1/images/wants", params={"q": "make it blue", "after_picture": True}).json() == {"picture": True}
    r = c.post("/v1/images/generate", json={"request": "draw a cat"}).json()
    assert r["status"] == "ok"
    img = c.get(r["pictures"][0]["url"])
    assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg"
    assert c.get("/v1/images/0123456789abcdef").status_code == 404


def test_nim_request_shape(home, monkeypatch):
    import httpx

    seen = {}

    def handler(request):
        import json

        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        seen["auth"] = request.headers["authorization"]
        return httpx.Response(200, json={"artifacts": [{"base64": base64.b64encode(_jpeg()).decode(), "finishReason": "SUCCESS", "seed": 5}]})

    monkeypatch.setattr(ig, "_nim_key", lambda: "nvapi-x")

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await ig._draw_nim(c, "flux.1-dev", "a cat", "portrait", 5)

    d = _run(go())
    assert seen["url"].endswith("/black-forest-labs/flux.1-dev") and seen["auth"] == "Bearer nvapi-x"
    assert (seen["body"]["width"], seen["body"]["height"]) == (768, 1344) and d.seed == 5

    def filtered(request):
        return httpx.Response(200, json={"artifacts": [{"base64": "", "finishReason": "CONTENT_FILTERED", "seed": 1}]})

    async def go2():
        async with httpx.AsyncClient(transport=httpx.MockTransport(filtered)) as c:
            return await ig._draw_nim(c, "flux.1-schnell", "x", "square", 1)

    with pytest.raises(ig.Filtered):
        _run(go2())


def _cf_handler(seen, status=200, payload=None, raw=None, ctype="application/json"):
    import httpx

    def handler(request):
        seen.append({"url": str(request.url), "ctype": request.headers.get("content-type", ""), "body": request.content, "auth": request.headers["authorization"]})
        if raw is not None:
            return httpx.Response(status, content=raw, headers={"content-type": ctype})
        return httpx.Response(status, json=payload if payload is not None else {"success": True, "result": {"image": base64.b64encode(_jpeg()).decode()}})
    return handler


def test_cloudflare_requests(home, monkeypatch):
    import httpx

    monkeypatch.setattr(ig, "_cf_creds", lambda: ("acc123", "cf-token"))
    seen = []

    async def go(name, shape, handler):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await ig._draw_cloudflare(c, name, "a lighthouse", shape, 7)

    d = _run(go("cf-klein-9b", "landscape", _cf_handler(seen)))
    assert seen[0]["url"].endswith("/accounts/acc123/ai/run/@cf/black-forest-labs/flux-2-klein-9b")
    assert seen[0]["auth"] == "Bearer cf-token" and seen[0]["ctype"].startswith("multipart/form-data")
    assert b'name="width"\r\n\r\n1344' in seen[0]["body"] and b'name="prompt"\r\n\r\na lighthouse' in seen[0]["body"]
    assert d.engine == "Cloudflare FLUX.2 [klein] 9B"
    _run(go("cf-schnell", "square", _cf_handler(seen)))
    assert seen[1]["ctype"] == "application/json" and b'"steps": 8' in seen[1]["body"].replace(b'"steps":8', b'"steps": 8')
    # raw image bytes are accepted too
    assert _run(go("cf-klein-4b", "square", _cf_handler(seen, raw=_jpeg(), ctype="image/jpeg"))).data[:3] == b"\xff\xd8\xff"


def test_cloudflare_daily_limit_cools_down_until_tomorrow(home, monkeypatch):
    import httpx

    monkeypatch.setattr(ig, "_cf_creds", lambda: ("a", "t"))
    seen = []
    h = _cf_handler(seen, status=429, payload={"success": False, "errors": [{"code": 4006, "message": "you have used up your daily free allocation of 10,000 neurons"}]})

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(h)) as c:
            return await ig._draw_cloudflare(c, "cf-klein-4b", "x", "square", 1)

    with pytest.raises(RuntimeError, match="daily free limit"):
        _run(go())
    assert not ig._ready("cf-klein-9b") and not ig._ready("cf-schnell") and not ig._ready("cf-klein-4b") and ig._cooldown["cf-klein-4b"] - __import__("time").time() > 60


def test_best_model_only_a_few_times_a_day_then_the_next(home, monkeypatch):
    monkeypatch.setattr(ig, "BEST_PER_DAY", 2)
    used = []

    async def cf(client, name, prompt, shape, seed):
        used.append(name)
        return ig.Drawn(_jpeg(), name, seed)

    monkeypatch.setattr(ig, "_draw_cloudflare", cf)
    for _ in range(3):
        _run(ig.draw("x"))
    assert used == ["cf-klein-9b", "cf-klein-9b", "cf-klein-4b"]


def test_engines_without_keys_are_skipped_and_reasons_are_readable(home, monkeypatch):
    import httpx

    monkeypatch.setenv("JARVIS_IMAGE_ENGINES", "cf-klein-4b,nim-dev,pollinations")

    def err(code):
        req = httpx.Request("POST", "https://ai.api.nvidia.com/v1/genai/x")
        return httpx.HTTPStatusError("x", request=req, response=httpx.Response(code, request=req))

    async def nim(*a, **k):
        raise err(404)

    async def pol(*a, **k):
        raise httpx.ConnectError("no route")

    monkeypatch.setattr(ig, "_draw_nim", nim)
    monkeypatch.setattr(ig, "_draw_pollinations", pol)
    with pytest.raises(RuntimeError) as e:
        _run(ig.draw("x"))
    msg = str(e.value)
    assert msg == "NVIDIA FLUX.1-dev: not available for this key (404); Pollinations: can't reach it (internet or firewall)"
    assert "Cloudflare" not in msg and "http" not in msg


def test_pollinations_waits_once_when_busy(home, monkeypatch):
    import httpx

    calls = []

    def h(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429)
        return httpx.Response(200, content=_jpeg(), headers={"content-type": "image/jpeg"})

    async def no_sleep(s):
        pass

    monkeypatch.setattr(ig.asyncio, "sleep", no_sleep)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(h)) as c:
            return await ig._draw_pollinations(c, "a cat", "square", 3)

    assert _run(go()).engine == "Pollinations FLUX" and len(calls) == 2


def test_defaults_skip_retired_nvidia_and_cf_schnell_retries_plainly(home, monkeypatch):
    import httpx

    monkeypatch.delenv("JARVIS_IMAGE_ENGINES", raising=False)
    monkeypatch.delenv("JARVIS_IMAGE_GEMINI", raising=False)
    assert ig.engines() == ["cf-klein-9b", "cf-klein-4b", "cf-schnell", "pollinations"]
    monkeypatch.setattr(ig, "_cf_creds", lambda: ("a", "t"))
    bodies = []

    def h(request):
        bodies.append(request.content)
        if len(bodies) == 1:
            return httpx.Response(400, json={"success": False, "errors": [{"message": "bad input"}]})
        return httpx.Response(200, json={"result": {"image": base64.b64encode(_jpeg()).decode()}})

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(h)) as c:
            return await ig._draw_cloudflare(c, "cf-schnell", "x", "square", 1)

    assert _run(go()).engine == "Cloudflare FLUX.1 [schnell]" and b"steps" not in bodies[1]


def test_gemini_planner_turns_thinking_off_and_skips_thought_parts(home, monkeypatch):
    import httpx

    sent = []

    def h(request):
        import json

        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [
            {"text": "thinking...", "thought": True}, {"text": '{"image": true, "prompt": "a red apple"}'}]}}]})

    monkeypatch.setattr(ig, "_gemini_key", lambda: "AQ.x")

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(h)) as c:
            return await ig._gemini_json(c, "rules", [{"text": "hi"}])

    assert _run(go())["prompt"] == "a red apple"
    assert sent[0]["generationConfig"]["thinkingConfig"] == {"thinkingBudget": 0}
