# ruff: noqa: E501
"""Check picture making on this computer (keys are never printed).

    uv run --no-sync python scripts/check_pictures.py

Tries each picture engine with a small test picture and saves what worked to
~/.openjarvis/generated_images. Prints which engines work with your keys.
"""

import asyncio
import time

import httpx

from openjarvis.server import image_gen as ig


async def main() -> None:
    print("Gemini key:", "found" if ig._gemini_key() else "missing")
    print("NVIDIA key:", "found" if ig._nim_key() else "missing")
    acc, tok = ig._cf_creds()
    print("Cloudflare:", "found" if acc and tok else "not set up (optional, best free quality)")
    t = time.time()
    plan = await ig.plan_picture("draw a red apple on a wooden table")
    print(f"Planner: {plan.planned_by} ({time.time() - t:.1f}s) -> {plan.prompt[:90]}...")
    for who, why in ig.planner_errors.items():
        print(f"  planner {who} skipped: {why}")
    async with httpx.AsyncClient(timeout=120) as c:
        for name in ["cf-klein-9b", "cf-klein-4b", "cf-schnell", "nim-dev", "nim-schnell", "pollinations", "gemini"]:
            t = time.time()
            try:
                if name.startswith("cf-"):
                    d = await ig._draw_cloudflare(c, name, plan.prompt, "square", 1)
                elif name.startswith("nim"):
                    d = await ig._draw_nim(c, "flux.1-dev" if name == "nim-dev" else "flux.1-schnell", plan.prompt, "square", 1)
                elif name == "pollinations":
                    d = await ig._draw_pollinations(c, plan.prompt, "square", 1)
                else:
                    d = await ig._draw_gemini(c, plan.prompt, "square", 1)
                pid = ig.save(d.data, {"prompt": plan.prompt, "engine": d.engine})
                print(f"  OK   {name:13} {time.time() - t:5.1f}s  saved {ig.store_dir() / pid}")
            except Exception as exc:
                print(f"  --   {name:13} {time.time() - t:5.1f}s  {ig._why(exc)}")
    async with httpx.AsyncClient(timeout=60) as c:
        ok = [p for p in ig.store_dir().glob("*.jpg")] + [p for p in ig.store_dir().glob("*.png")]
        if ok:
            score, missing = await ig.check(c, "a red apple on a wooden table", plan.prompt, max(ok, key=lambda p: p.stat().st_mtime).read_bytes())
            print("Picture check (Gemini):", f"score {score}/10" if score >= 0 else f"not working - {ig.planner_errors.get('check', '?')}")
    print("Engines Jarvis uses, in order:", ", ".join(ig.engines()))


asyncio.run(main())
