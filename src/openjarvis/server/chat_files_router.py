# ruff: noqa: E501
"""Chat attachments: upload files, then ask questions about them.

POST   /v1/chat-files            multipart "files" (+ optional "paths" for folders)
POST   /v1/chat-files/context    {"ids": [...], "question": "...", "budget_chars": 14000}
GET    /v1/chat-files/{id}       info + the full extracted text
DELETE /v1/chat-files/{id}

Separate from /v1/connectors/upload (the knowledge base): attachments belong
to a chat and are answered from directly, so nothing else changes.
"""

from __future__ import annotations

import asyncio
import re
from typing import List, Optional

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from openjarvis.server.accounts import get_accounts, may_use_file
from openjarvis.server.chat_files import (
    FileStore,
    build_context,
    latest_images_only,
    pick_files,
    system_message,
)

router = APIRouter(prefix="/v1/chat-files", tags=["chat-files"])

_store: Optional[FileStore] = None


class FolderStart(BaseModel):
    name: str


class FolderFinish(BaseModel):
    tree: str = ""
    private: bool = False


def _own_folder(request: Request, folder_id: str) -> None:
    """Only the person who started a folder upload may add to it."""
    user = getattr(request.state, "user", None)
    if user is None:
        return
    owner = get_accounts().file_owner("upload-" + folder_id)
    if owner is not None and owner != user.id:
        raise HTTPException(status_code=404, detail="Unknown folder upload.")


@router.post("/folder/start")
async def folder_start(body: FolderStart, request: Request):
    folder_id = await asyncio.to_thread(get_store().folder_start, body.name)
    user = getattr(request.state, "user", None)
    if user is not None:
        get_accounts().own_file("upload-" + folder_id, user.id)
    return {"folder_id": folder_id}


@router.post("/folder/{folder_id}/part")
async def folder_part(folder_id: str, request: Request, file: UploadFile = File(...)):
    _own_folder(request, folder_id)
    data = await file.read()
    try:
        return await asyncio.to_thread(get_store().folder_part, folder_id, data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Couldn't read this part of the folder: {exc}") from None


@router.post("/folder/{folder_id}/finish")
async def folder_finish(folder_id: str, body: FolderFinish, request: Request):
    _own_folder(request, folder_id)
    try:
        f = await asyncio.to_thread(get_store().folder_finish, folder_id, body.tree[:3_000_000], body.private)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    user = getattr(request.state, "user", None)
    if user is not None:
        get_accounts().own_file(f.id, user.id)
    return f.info()


class LocalFolder(BaseModel):
    path: str = ""


def _from_this_computer(request: Request) -> bool:
    host = request.client.host if request.client else ""
    return host in ("127.0.0.1", "::1", "localhost", "testclient")


@router.get("/folder/local")
async def local_folder_available(request: Request):
    from openjarvis.server import folder_local

    return {"available": _from_this_computer(request) and folder_local.picker_available()}


@router.post("/folder/local")
async def local_folder(body: LocalFolder, request: Request):
    """Read a folder from this computer's disk: the person picks it in the
    system's folder window (or the owner gives its path)."""
    from openjarvis.server import folder_local

    if not _from_this_computer(request):
        raise HTTPException(status_code=403, detail="Folders can be read from disk only on the computer running Jarvis.")
    user = getattr(request.state, "user", None)
    path = body.path.strip().strip('"')
    if path:
        # typing any path could read any folder: only the owner of this Jarvis
        if user is not None and not user.is_owner:
            raise HTTPException(status_code=403, detail="Only the owner of this Jarvis can read a folder by its path.")
    else:
        if not folder_local.picker_available():
            raise HTTPException(status_code=501, detail="This computer can't show a folder window.")
        try:
            path = await asyncio.to_thread(folder_local.pick_folder) or ""
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Couldn't open the folder window: {exc}") from None
        if not path:
            return {"cancelled": True}
    store = get_store()
    try:
        name, files, unread, tree, skipped = await asyncio.to_thread(folder_local.read_folder, path, store.extractor)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if not files and not unread:
        raise HTTPException(status_code=400, detail=f"{name} has no files Jarvis can read (only build output, binaries or pictures).")
    f = await asyncio.to_thread(store.add_folder, name, files, unread, tree)
    if user is not None:
        get_accounts().own_file(f.id, user.id)
    return {**f.info(), "read": len(files), "skipped": skipped, "unreadable": len(unread)}


def _is_local_model(model: str) -> bool:
    from openjarvis.server.fallback import is_local_name

    return not model or is_local_name(model)


def get_store() -> FileStore:
    global _store
    if _store is None:
        from openjarvis.core.config import DEFAULT_CONFIG_DIR

        _store = FileStore(DEFAULT_CONFIG_DIR / "chat_files")
    return _store


def set_store(store: Optional[FileStore]) -> None:
    """Tests use a temporary store."""
    global _store
    _store = store


class ContextRequest(BaseModel):
    ids: List[str]
    question: str = ""
    budget_chars: int = 14000
    # the files were attached with this question (always use them)
    force: bool = False
    # the previous question in this chat used the files (short follow-ups too)
    followup: bool = False
    # the chat model chosen in the page; a Gemini model also looks at images
    model: str = ""
    # Private mode: pictures are looked at on this computer only
    private: bool = False
    # files attached together with this question (newer pages send this)
    new_ids: Optional[List[str]] = None
    # files the previous answer in this chat used (follow-ups mean those)
    last_ids: Optional[List[str]] = None


@router.post("")
async def upload(
    request: Request,
    files: List[UploadFile] = File(...),
    paths: Optional[List[str]] = Form(None),
    model: str = Form(""),
    private: str = Form(""),
):
    store = get_store()
    out = []
    for i, up in enumerate(files):
        name = (
            paths[i] if paths and i < len(paths) and paths[i] else up.filename
        ) or f"file{i + 1}"
        data = await up.read()
        try:
            # extraction (PDF parsing, the vision model) runs off the event loop
            # Pictures are described in the background right away (cloud
            # vision when allowed, else the local model; Private mode: local).
            f = await asyncio.to_thread(
                store.add, name, data, True, private.lower() in ("1", "true", "yes")
            )
            out.append(f.info())
            user = getattr(request.state, "user", None)
            if user is not None:
                get_accounts().own_file(f.id, user.id)
        except ValueError as exc:
            out.append({"name": name, "error": str(exc)})
        except Exception as exc:  # report per file, never fail the batch
            out.append({"name": name, "error": f"Couldn't read {name}: {exc}"})
    return {"files": out}


@router.post("/context")
async def context(body: ContextRequest):
    store = get_store()
    files = [store.get(i) if may_use_file(i) else None for i in body.ids]
    missing = [i for i, f in zip(body.ids, files) if f is None]
    budget = max(2000, min(int(body.budget_chars or 14000), 60000))
    present = [f for f in files if f is not None]
    # only the files this question is about; unrelated questions go to the
    # plain (fast) chat and the vision model isn't woken up for them
    present, look = pick_files(
        present,
        body.question,
        force=body.force,
        followup=body.followup,
        new_ids=body.new_ids,
        last_ids=body.last_ids,
    )
    present = latest_images_only(present, body.question, store.image, body.new_ids)
    if look:
        present = await asyncio.to_thread(
            store.look, present, body.question, 3, body.model, body.private
        )
    # a folder: give cloud models much more of it (they read 1M tokens)
    if any(f.kind == "folder" for f in present) and not body.private and not _is_local_model(body.model):
        budget = max(budget, 60000)
    ctx = build_context(present, body.question, budget)
    # Only pictures and the vision model looked: its answer IS the reply
    # (no second model to load on a small GPU, so much faster).
    answer = ""
    answered_by = ""
    if look and present and all(f.kind == "image" for f in present):
        seen = [
            (f.name, f.chunks[0].text)
            for f in present
            if f.chunks and f.chunks[0].where.startswith("what the vision")
        ]
        names = set()
        for f in present:
            m = re.search(r"\(by (.+)\)$", f.chunks[0].where) if f.chunks else None
            if m:
                names.add(m.group(1))
        answered_by = ", ".join(sorted(names))
        if len(seen) == 1:
            answer = seen[0][1]
        elif seen:
            answer = "\n\n".join(f"## {name}\n\n{text}" for name, text in seen)
    return {
        "answer": answer,
        "answered_by": answered_by if answer else "",
        "relevant": bool(present),
        "looked": look,
        "files": [f.name for f in present],
        "used_ids": [f.id for f in present],
        "system": system_message(ctx) if ctx["context"] else "",
        "full": ctx["full"],
        "used": ctx["used"],
        "total": ctx["total"],
        "missing": missing,
    }


@router.get("/{file_id}")
async def get_file(file_id: str):
    if not may_use_file(file_id):
        raise HTTPException(status_code=404, detail="File not found")
    f = get_store().get(file_id)
    if f is None:
        raise HTTPException(status_code=404, detail="File not found")
    return {**f.info(), "text": f.text()}


@router.get("/{file_id}/text", response_class=PlainTextResponse)
async def get_file_text(file_id: str):
    if not may_use_file(file_id):
        raise HTTPException(status_code=404, detail="File not found")
    """What Jarvis read from the file (opened from the file chip)."""
    f = get_store().get(file_id)
    if f is None:
        raise HTTPException(status_code=404, detail="File not found")
    header = f"{f.name}  ({f.kind}, {f.chars:,} characters read)"
    if f.warning:
        header += f"\nNote: {f.warning}"
    body = "\n\n".join(f"--- {c.where} ---\n{c.text}" for c in f.chunks) or "(no text)"
    return PlainTextResponse(f"{header}\n\n{body}")


@router.delete("/{file_id}")
async def delete_file(file_id: str):
    if not may_use_file(file_id):
        raise HTTPException(status_code=404, detail="File not found")
    if not get_store().delete(file_id):
        raise HTTPException(status_code=404, detail="File not found")
    return {"deleted": file_id}
