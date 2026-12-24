"""/v1/images: make pictures, and serve them back only to their owner."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from openjarvis.server import image_gen

router = APIRouter()

_MEDIA = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}


class GenerateRequest(BaseModel):
    request: str
    previous_id: Optional[str] = None
    check: bool = True


@router.post("/v1/images/generate")
async def generate(body: GenerateRequest):
    text = (body.request or "").strip()
    if not text:
        raise HTTPException(400, "Say what picture to make")
    res = await image_gen.make_pictures(text[:4000], body.previous_id or "", body.check)
    return {
        "status": res.status,
        "message": res.message,
        "title": res.title,
        "prompt": res.prompt,
        "shape": res.shape,
        "engine": res.engine,
        "planned_by": res.planned_by,
        "pictures": res.pictures,
        "seconds": res.seconds,
    }


@router.get("/v1/images/wants")
async def wants(q: str = "", after_picture: bool = False):
    """Would this message be a picture request? (the page checks the same rules)"""
    return {"picture": image_gen.wants_picture(q, after_picture)}


@router.get("/v1/images/{pid}")
async def picture(pid: str):
    path = image_gen.picture_path(pid)
    if path is None:
        raise HTTPException(404, "Picture not found")
    return FileResponse(
        path,
        media_type=_MEDIA.get(path.suffix.lstrip("."), "image/jpeg"),
        headers={"Cache-Control": "private, max-age=31536000, immutable"},
    )
